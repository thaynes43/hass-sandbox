"""Same-origin live video for one Home camera or the nine-camera wall (OP1335, OP1353).

Source-only and not mounted by default: the coordinator runtime calls
:func:`mount_camera_video` only when live video is explicitly enabled, after
:func:`~panel_gateway.camera_http.mount_camera_http`. The routes are inserted ahead of
that module's ``/media/{rest:path}`` catch-all.

``GET /media/cameras/{key}/live`` with exactly one ``Sec-Fetch-Site: same-origin``,
exactly one canonical ``X-Panel-Epoch``, no query string and no body. Admission is
delegated to ``camera_http.authorize_camera(request, gateway, views, key)``, which
returns a grant (``entity_id``, ``valid()``) or raises ``CameraRefused(status)``.
The optional ``GET /media/cameras/wall/mosaic`` additionally requires a single
``X-Panel-Keys`` listing all nine opaque Home keys in ascending ASCII order,
comma-separated. This matches the tile order produced by the client's ``readView``.
Only policy keys go to the authorizer, each with the same request and epoch.

On success the reply is ``200 application/octet-stream``, ``no-store``, ``nosniff``,
and the body is the reader's output unchanged and in order: one ASCII LF-terminated
codec list (at most 96 bytes, e.g. ``avc1.64001F,mp4a.40.2``), then the fMP4 init
segment (it must begin with an ``ftyp`` box), then fMP4 media segments. There is no
length framing. Nothing is buffered beyond the bytes needed to validate that prefix.
A reader's stream can have a ``skip``: the seconds at its start that are already old.
They come as ``X-Panel-Skip``, so that a display begins near the present.

Bounds, all fail closed:

* ``MAX_STREAMS`` streams per process, so a wall left open on one display takes nothing
  from another; one more is refused with ``503``. Every open wall shares one composite;
* every grant is rechecked before the reader is opened, before every chunk is read and
  relayed, and by a watcher every ``REVOKE_POLL`` seconds, which cancels a pump that
  is blocked on the reader or on a slow client;
* deadlines for the first bytes, each later chunk and each send. A stream has no age
  limit: it runs while the display takes it, and each delivery renews that display's demand;
* a per-chunk size cap and a byte-rate cap (``BURST`` plus ``RATE`` per second);
* the reader's iterator is closed on every path, within ``CLOSE_TIMEOUT``.

Refusals and failures carry an empty body and fixed status: no entity, URL, key,
credential, log text or exception detail reaches the client. A failure after the
``200`` was sent ends the body early; it cannot change the status.
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib
import inspect
import logging
import re
from collections.abc import AsyncIterator, Callable, MutableMapping
from typing import Any, Final, Protocol, cast

from fastapi import FastAPI
from starlette.requests import Request
from starlette.routing import Route
from starlette.types import Receive, Scope, Send

from panel_gateway.camera_stills import home_cameras
from panel_gateway.camera_views import CameraViews
from panel_gateway.gateway import Gateway

log = logging.getLogger(__name__)

LIVE_PATH: Final = "/media/cameras/{key}/live"
WALL_PATH: Final = "/media/cameras/wall/mosaic"
_WALL_SIZE: Final = 9

# Tunable bounds (module attributes so a test can shrink them).
FIRST_TIMEOUT = 60.0  # codec line plus the start of the init segment
CHUNK_TIMEOUT = 30.0  # gap between later chunks; covers a long HLS target duration
SEND_TIMEOUT = 15.0  # one write to the client
CLOSE_TIMEOUT = 5.0  # cancelling the pump and closing the reader
REVOKE_POLL = 0.25  # grant recheck interval while blocked
MAX_STREAMS = 4  # each display plays one; a selected feed is relayed, never decoded here
MAX_CHUNK = 8 * 1024 * 1024
RATE = 3_000_000  # bytes per second, sustained (24 Mbit/s)
BURST = MAX_CHUNK + 512 * 1024  # init segment plus the first media segments

MAX_HEAD: Final = 96  # codec line including its LF
_CODECS = re.compile(rb"[A-Za-z0-9]{4}(?:\.[A-Za-z0-9]+)*(?:,[A-Za-z0-9]{4}(?:\.[A-Za-z0-9]+)*){0,3}\n")
_DECIMAL = re.compile(r"[1-9][0-9]{0,15}")
_KEY = re.compile(r"[A-Za-z0-9_-]{1,64}")
_HEADERS: Final = [(b"cache-control", b"no-store"), (b"x-content-type-options", b"nosniff")]
_STREAM_HEADERS: Final = [(b"content-type", b"application/octet-stream"), *_HEADERS]


class VideoReader(Protocol):
    """Source of one camera's live feed; the sibling ``CameraVideoReader`` satisfies it.

    ``stream`` yields the codec line, then the init segment, then media segments, as
    bytes. It raises (with nothing secret in the error) or ends to stop, and it must
    release its upstream when its iterator is closed or cancelled.
    """

    def stream(self, entity: str) -> AsyncIterator[bytes]: ...


class WallReader(Protocol):
    """One composite in VideoReader format, with tiles ordered by ASCII camera key."""

    def stream(self, entities: tuple[str, ...]) -> AsyncIterator[bytes]: ...


class _Grant(Protocol):
    @property
    def entity_id(self) -> str: ...

    def valid(self) -> bool: ...

    def keep(self) -> None: ...


_Grants = tuple[_Grant, ...]


class _Refused(Exception):
    def __init__(self, status: int) -> None:
        super().__init__(status)
        self.status = status


class _Ended(Exception):
    """The pump stopped; ``reason`` is a fixed word, ``status`` applies only before 200."""

    def __init__(self, reason: str, status: int = 502) -> None:
        super().__init__(reason)
        self.reason = reason
        self.status = status


class _Streams:
    """The live streams open in this process, over every mount."""

    open = 0


_STREAMS = _Streams()


def _resolve_authorizer() -> tuple[Callable[..., Any], type[Exception]]:
    module = importlib.import_module("panel_gateway.camera_http")
    authorize = getattr(module, "authorize_camera", None)
    refused = getattr(module, "CameraRefused", None)
    if authorize is None or refused is None:
        raise RuntimeError("camera video requires camera_http.authorize_camera and CameraRefused")
    if not callable(authorize) or not (isinstance(refused, type) and issubclass(refused, Exception)):
        raise TypeError("camera_http.authorize_camera or CameraRefused has the wrong type")
    return authorize, refused


def _one(scope: Scope, name: bytes) -> bytes | None:
    values = [v for k, v in scope.get("headers", []) if k.lower() == name]
    if len(values) > 1:
        raise _Refused(400)
    return values[0] if values else None


def _still_valid(grants: _Grants) -> bool:
    try:
        return all(grant.valid() is True for grant in grants)
    except Exception:  # noqa: BLE001 - a failing check is a revocation
        return False


async def _respond(send: Send, status: int, allow: bytes | None = None) -> None:
    headers = list(_HEADERS)
    if allow is not None:
        headers.append((b"allow", allow))
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": b"", "more_body": False})


class _Live:
    """Raw ASGI endpoint: Starlette routes every method here, so no reply bypasses it."""

    def __init__(
        self, gateway: Gateway, views: CameraViews, reader: VideoReader, *, wall: WallReader | None = None,
    ) -> None:
        self._gateway = gateway
        self._views = views
        self._reader = reader
        self._wall = wall
        self._authorize, self._refused = _resolve_authorizer()
        self._origins = {o.encode("latin-1") for o in gateway.config.allowed_origins}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            return
        try:
            grants = await self._admit(scope, receive)
        except _Refused as refused:
            await _respond(send, refused.status, b"GET" if refused.status == 405 else None)
            return
        except Exception:  # noqa: BLE001 - an unexpected fault still answers no-store, no bytes
            await _respond(send, 500)
            return
        if _STREAMS.open >= MAX_STREAMS:  # no await between this check and the claim below
            await _respond(send, 503)
            return
        _STREAMS.open += 1
        try:
            finish = await self._serve(grants, receive, send)
        finally:
            _STREAMS.open -= 1  # the reader is closed by now; the last write below is bounded
        if finish is None:
            return
        started, status = finish
        with contextlib.suppress(Exception):
            async with asyncio.timeout(SEND_TIMEOUT):
                if not started:
                    await _respond(send, status)
                else:
                    await send({"type": "http.response.body", "body": b"", "more_body": False})

    async def _admit(self, scope: Scope, receive: Receive) -> _Grants:
        if scope.get("method") != "GET":
            raise _Refused(405)
        if scope.get("query_string"):
            raise _Refused(400)
        if _one(scope, b"sec-fetch-site") != b"same-origin":
            raise _Refused(403)
        origin = _one(scope, b"origin")
        if origin is not None and origin not in self._origins:
            raise _Refused(403)
        if _one(scope, b"content-length") not in (None, b"0") or _one(scope, b"transfer-encoding") is not None:
            raise _Refused(400)
        epoch = _one(scope, b"x-panel-epoch")
        if epoch is None or not _DECIMAL.fullmatch(epoch.decode("latin-1")):
            raise _Refused(403)
        request = Request(scope, receive)
        if self._wall is None:
            key = scope.get("path_params", {}).get("key")
            if not isinstance(key, str) or not _KEY.fullmatch(key):
                raise _Refused(404)
            return (await self._grant(request, key),)

        # Compare directly against the bounded policy mapping. Never parse client
        # text into reader inputs or allow the client to rearrange the tiles.
        supplied = _one(scope, b"x-panel-keys")
        cameras = home_cameras(self._gateway.config.policy)
        if len(cameras) != _WALL_SIZE or not all(_KEY.fullmatch(k) for k in cameras):
            raise _Refused(403)
        keys = sorted(cameras)  # readView sorts ASCII keys independently of binding order
        if supplied != ",".join(keys).encode("ascii"):
            raise _Refused(400)
        # A camera that is off keeps its tile. It must not take the other eight along.
        grants = [await self._grant(request, key, offline=True) for key in keys]
        if tuple(g.entity_id for g in grants) != tuple(cameras[key] for key in keys):
            raise _Refused(403)
        return tuple(grants)

    async def _grant(self, request: Request, key: str, **wall: bool) -> _Grant:
        try:
            result = self._authorize(request, self._gateway, self._views, key, **wall)
            grant = await result if inspect.isawaitable(result) else result
        except self._refused as refused:
            status = getattr(refused, "status", 403)
            raise _Refused(status if type(status) is int and 400 <= status <= 599 else 403) from None
        entity = getattr(grant, "entity_id", None)
        if not isinstance(entity, str) or not 0 < len(entity) <= 255 or not all(
            callable(getattr(grant, name, None)) for name in ("valid", "keep")
        ):
            raise _Refused(500)
        return cast(_Grant, grant)

    async def _serve(self, grants: _Grants, receive: Receive, send: Send) -> tuple[bool, int] | None:
        """Run one stream; returns what is left to write (headers sent?, status), or None."""
        if not _still_valid(grants):
            return False, 403
        state: dict[str, bool] = {"started": False}
        try:
            if self._wall is None:
                stream = self._reader.stream(grants[0].entity_id)
            else:
                stream = self._wall.stream(tuple(g.entity_id for g in grants))
        except Exception:  # noqa: BLE001 - nothing opened, nothing to close
            return False, 502
        pump = asyncio.create_task(self._pump(grants, stream, send, state))
        revoked = asyncio.create_task(self._revocation(grants))
        gone = asyncio.create_task(self._disconnect(receive))
        reason, status = "fault", 502
        try:
            done, _ = await asyncio.wait({pump, revoked, gone}, return_when=asyncio.FIRST_COMPLETED)
            if pump in done:
                err = pump.exception()
                if err is None:
                    reason, status = "ended", 200
                elif isinstance(err, _Ended):
                    reason, status = err.reason, err.status
            elif revoked in done:
                reason, status = "revoked", 403
            elif gone in done:
                reason, status = "disconnected", 499
        finally:
            for task in (revoked, gone, pump):
                task.cancel()
            await asyncio.wait({revoked, gone, pump}, timeout=CLOSE_TIMEOUT)
            for task in (revoked, gone, pump):
                if task.done() and not task.cancelled():
                    task.exception()  # retrieved: no unhandled-exception report with its text
            await self._close(stream)
        log.info("camera video stream stopped (%s)", reason)
        if reason == "disconnected":
            return None
        return state["started"], status if status != 200 else 502

    async def _pump(self, grants: _Grants, stream: AsyncIterator[bytes], send: Send, state: dict[str, bool]) -> None:
        loop = asyncio.get_running_loop()
        began = loop.time()
        sent = 0

        async def next_chunk(timeout: float) -> bytes | None:
            if not _still_valid(grants):
                raise _Ended("revoked", 403)
            try:
                async with asyncio.timeout(timeout):
                    chunk = await anext(stream)
            except StopAsyncIteration:
                return None
            except TimeoutError:
                raise _Ended("timeout", 504) from None
            except Exception:  # noqa: BLE001 - the reader's error text is not relayed
                raise _Ended("reader", 502) from None
            if not isinstance(chunk, bytes | bytearray | memoryview):
                raise _Ended("content")
            data = bytes(chunk)
            if len(data) > MAX_CHUNK:
                raise _Ended("size")
            return data

        async def relay(data: bytes) -> None:
            nonlocal sent
            if not _still_valid(grants):
                raise _Ended("revoked", 403)
            sent += len(data)
            if sent > BURST + RATE * (loop.time() - began):
                raise _Ended("rate")
            try:
                async with asyncio.timeout(SEND_TIMEOUT):
                    await send({"type": "http.response.body", "body": data, "more_body": True})
            except TimeoutError:
                raise _Ended("slow client") from None
            grants[0].keep()  # all of a wall's grants stand on the one demand of its display

        # Prefix: the codec line and the first 8 bytes of the init segment, nothing more.
        head = bytearray()
        deadline = loop.time() + FIRST_TIMEOUT
        while True:
            newline = head.find(b"\n")
            if newline < 0 and len(head) >= MAX_HEAD:
                raise _Ended("content")
            if newline >= 0:
                if newline + 1 > MAX_HEAD or not _CODECS.fullmatch(bytes(head[: newline + 1])):
                    raise _Ended("content")
                if len(head) - (newline + 1) >= 8:
                    box = head[newline + 1 : newline + 9]
                    if int.from_bytes(box[:4], "big") < 8 or box[4:8] != b"ftyp":
                        raise _Ended("content")
                    break
            chunk = await next_chunk(max(0.0, deadline - loop.time()))
            if chunk is None:
                raise _Ended("content")
            head += chunk
        if not _still_valid(grants):
            raise _Ended("revoked", 403)
        async with asyncio.timeout(SEND_TIMEOUT):
            skip = getattr(stream, "skip", 0)
            fresh = [(b"x-panel-skip", b"%.1f" % skip)] if skip else []
            await send({"type": "http.response.start", "status": 200, "headers": [*_STREAM_HEADERS, *fresh]})
        state["started"] = True
        await relay(bytes(head))
        del head
        while (chunk := await next_chunk(CHUNK_TIMEOUT)) is not None:
            if chunk:
                await relay(chunk)

    @staticmethod
    async def _revocation(grants: _Grants) -> None:
        while _still_valid(grants):
            await asyncio.sleep(REVOKE_POLL)

    @staticmethod
    async def _disconnect(receive: Receive) -> None:
        while True:
            message: MutableMapping[str, Any] = await receive()
            if message.get("type") == "http.disconnect":
                return

    @staticmethod
    async def _close(stream: AsyncIterator[bytes]) -> None:
        aclose = getattr(stream, "aclose", None)
        if aclose is None:
            return
        try:
            async with asyncio.timeout(CLOSE_TIMEOUT):
                await aclose()
        except Exception:  # noqa: BLE001 - close failures are not relayed
            log.warning("camera video reader did not close cleanly")


def mount_camera_video(
    app: FastAPI, gateway: Gateway, views: CameraViews, reader: VideoReader, *, wall: WallReader | None = None,
) -> None:
    """Add live video and optionally the mosaic ahead of any ``/media`` catch-all.

    Refuses a gateway without LAN ingress admission, views of another gateway, or a
    base whose ``camera_http`` does not yet provide ``authorize_camera``.
    """
    if not gateway.config.lan_displays:
        raise ValueError("camera video requires the gateway's LAN ingress admission")
    if views._gw is not gateway:
        raise ValueError("camera views must belong to this gateway")
    if not callable(getattr(reader, "stream", None)):
        raise TypeError("camera video requires a reader with stream(entity)")
    if wall is not None and not callable(getattr(wall, "stream", None)):
        raise TypeError("camera wall requires a reader with stream(entities)")
    endpoint = _Live(gateway, views, reader)
    app.router.routes.insert(0, Route(LIVE_PATH, endpoint, include_in_schema=False))
    if wall is not None:
        mosaic = _Live(gateway, views, reader, wall=wall)
        app.router.routes.insert(0, Route(WALL_PATH, mosaic, include_in_schema=False))
