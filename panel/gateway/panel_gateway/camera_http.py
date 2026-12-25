"""Same-origin HTTP surface for Home camera stills (OP1279).

Nothing in the gateway imports this module. The LAN runtime calls
:func:`mount_camera_http` on its app only behind its explicit camera opt-in
(``panel/runtime/serve.py``); a test peer does the same on the app it built with
:func:`~panel_gateway.server.create_app`.

Two routes, both fail closed with an empty ``no-store`` body and never redirect:

* ``POST /media/cameras`` with ``Content-Type: application/json`` and body
  ``{"epoch": <positive int>, "keys": [<key>, ...]}`` replaces one display's
  demand through :meth:`CameraViews.demand`; an empty ``keys`` list releases it.
  Success is ``204``. The body is bounded by ``Content-Length`` before any decode.
  An accepted nonempty demand includes ``X-Panel-Camera-Video: 1`` when the
  runtime has live video enabled.
* ``GET /media/cameras/{key}`` with ``X-Panel-Epoch: <canonical decimal>`` returns
  one ``image/jpeg`` still (``<= 300000`` bytes) from :meth:`CameraViews.get`.

Every request must carry exactly one ``Sec-Fetch-Site: same-origin`` and no query
string. POST must carry exactly one allowed ``Origin``; GET may omit it, but one
present must be allowed. The caller is identified only by the gateway's existing
LAN ingress identity (:meth:`GatewayConfig.via_ingress`, the ingress overwrites
``X-Forwarded-For``) and must match one live, admitted ``/ws`` session whose
current epoch is the one named. Several browsers may share one address: each has
its own session and epoch, and a request that does not match exactly one of them
is refused. Nothing here acts on a device, changes gateway state other than camera
demand, or reveals why a request was refused.

:func:`authorize_camera` applies the still route's checks for another same-origin
reader of one Home camera (a selected stream) and returns a
:class:`~panel_gateway.camera_views.CameraGrant`. Its only caller-chosen input is
the opaque camera key: there is no URL, host, path or entity parameter.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Awaitable, Callable
from typing import Final

from fastapi import FastAPI
from starlette.requests import ClientDisconnect, Request
from starlette.responses import Response
from starlette.routing import Route
from starlette.types import Receive, Scope, Send

from panel_gateway.camera_stills import MAX_CAMERAS
from panel_gateway.camera_views import CameraGrant, CameraViewError, CameraViews
from panel_gateway.gateway import Gateway, Session

DEMAND_PATH: Final = "/media/cameras"
STILL_PATH: Final = "/media/cameras/{key}"
BODY_TIMEOUT: Final = 3.0
MAX_BODY: Final = 512  # nine short keys and an epoch fit with room to spare
MAX_STILL: Final = 300_000
_JPEG: Final = b"\xff\xd8\xff"
_DECIMAL = re.compile(r"[1-9][0-9]{0,15}")
_KEY = re.compile(r"[A-Za-z0-9_-]{1,64}")
_HEADERS: Final = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}

_STATUS: Final[dict[str, int]] = {
    "not_authorized": 403, "invalid_request": 400, "unknown_camera": 404, "not_in_scope": 403,
    "throttled": 429, "busy": 503, "unavailable": 503, "closed": 503,
}


class CameraRefused(Exception):
    """A request is refused; ``status`` is the HTTP status for an empty ``no-store`` reply."""

    def __init__(self, status: int) -> None:
        super().__init__(status)
        self.status = status


_Refused = CameraRefused


def _deny(status: int, allow: str | None = None) -> Response:
    headers = dict(_HEADERS)
    if status == 405 and allow:
        headers["Allow"] = allow
    return Response(status_code=status, headers=headers)


def _one(request: Request, name: str) -> str | None:
    """The header's single value; None when absent. Repeated values are refused."""
    values = request.headers.getlist(name)
    if len(values) > 1:
        raise _Refused(400)
    return values[0] if values else None


def _no_dupes(pairs: list[tuple[str, object]]) -> dict[str, object]:
    out = dict(pairs)
    if len(out) != len(pairs):
        raise ValueError("duplicate key")
    return out


def _reject_constant(_: str) -> object:
    raise ValueError("non-finite number")


class _Endpoint:
    """A raw ASGI endpoint: Starlette routes it for every method, so no reply bypasses us."""

    def __init__(self, handler: Callable[[Request], Awaitable[Response]]) -> None:
        self._handler = handler

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            response = await self._handler(Request(scope, receive))
        except Exception:  # noqa: BLE001 - an unexpected fault still answers no-store, no bytes
            response = _deny(500)
        await response(scope, receive, send)


def _same_origin(request: Request, gateway: Gateway, *, origin_required: bool) -> None:
    if request.scope.get("query_string"):
        raise _Refused(400)
    if _one(request, "sec-fetch-site") != "same-origin":
        raise _Refused(403)
    origin = _one(request, "origin")
    if (origin is None and origin_required) or (origin is not None and origin not in gateway.config.allowed_origins):
        raise _Refused(403)
    if request.headers.getlist("transfer-encoding"):
        raise _Refused(400)


def _named_epoch(request: Request) -> int:
    raw = _one(request, "x-panel-epoch")
    if raw is None or not _DECIMAL.fullmatch(raw):
        raise _Refused(403)
    return int(raw)


def _session_for(request: Request, gateway: Gateway, epoch: int, given: int | None = None) -> Session:
    """The one live session of the caller's ingress identity at ``epoch``.

    Epochs come from one gateway-wide counter, so browsers behind one address never
    share one. Anything but exactly one match (none, or a collision) is refused. ``given`` names a command of a card
    that was begun before the display left the view of that epoch.
    """
    identity = gateway.config.via_ingress(request.headers.getlist("x-forwarded-for"))
    if identity is None:
        raise _Refused(403)
    live = [
        s for s in gateway._sessions
        if s.identity == identity and s.takes(epoch, given) and not s._closed
    ]
    if len(live) != 1:
        raise _Refused(403)
    return live[0]


def authorize_camera(
    request: Request,
    gateway: Gateway,
    views: CameraViews,
    key: object,
    *,
    epoch: int | None = None,
    origin_required: bool = False,
    offline: bool = False,
) -> CameraGrant:
    """Authorize one same-origin read of the Home camera ``key`` for the caller's display.

    The checks are the still route's: no query string, exactly one
    ``Sec-Fetch-Site: same-origin``, an allowed ``Origin`` when present (required with
    ``origin_required``, for a request that is not a GET), the LAN ingress identity,
    exactly one live session of that identity at the named epoch, an open Home view and
    the display's standing demand for ``key``. The epoch is the ``X-Panel-Epoch`` header
    unless the caller already took a positive integer from a bounded body. ``offline``
    also admits a camera that HA reports unavailable, for the wall. Nothing is read from a
    camera. Raises :class:`CameraRefused` with the status to answer.

    Re-check :meth:`CameraGrant.valid` before opening and while serving. Method,
    body and stream limits stay the caller's to enforce.
    """
    if not gateway.config.lan_displays or views._gw is not gateway:
        raise _Refused(403)
    _same_origin(request, gateway, origin_required=origin_required)
    if not isinstance(key, str) or not _KEY.fullmatch(key):
        raise _Refused(404)
    if epoch is None:
        epoch = _named_epoch(request)
    elif type(epoch) is not int or epoch < 1:
        raise _Refused(403)
    try:
        return views.grant(_session_for(request, gateway, epoch), epoch, key, offline=offline)
    except CameraViewError as err:
        raise _Refused(_STATUS.get(err.reason, 403)) from None


def mount_camera_http(app: FastAPI, gateway: Gateway, views: CameraViews, *, video_enabled: bool = False, wall_enabled: bool = False) -> None:
    """Add the camera routes to ``app``. Refuses a gateway without LAN ingress admission."""
    if not gateway.config.lan_displays:
        raise ValueError("camera HTTP requires the gateway's LAN ingress admission")
    if views._gw is not gateway:
        raise ValueError("camera views must belong to this gateway")

    def common(request: Request, *, origin_required: bool) -> None:
        _same_origin(request, gateway, origin_required=origin_required)

    def session_for(request: Request, epoch: int) -> Session:
        return _session_for(request, gateway, epoch)

    async def body(request: Request) -> bytes:
        declared = _one(request, "content-length")
        if declared is None or not (declared == "0" or _DECIMAL.fullmatch(declared)):
            raise _Refused(411 if declared is None else 400)
        size = int(declared)
        if size > MAX_BODY:
            raise _Refused(413)
        data = bytearray()
        try:
            async with asyncio.timeout(BODY_TIMEOUT):
                async for chunk in request.stream():
                    if len(chunk) > size - len(data):
                        raise _Refused(400)
                    data += chunk
        except TimeoutError:
            raise _Refused(408) from None
        except ClientDisconnect:
            raise _Refused(400) from None
        if len(data) != size:
            raise _Refused(400)
        return bytes(data)

    def parse_demand(raw: bytes) -> tuple[int, list[str]]:
        try:
            msg = json.loads(raw.decode("utf-8"), object_pairs_hook=_no_dupes, parse_constant=_reject_constant)
        except (UnicodeDecodeError, ValueError, RecursionError):
            raise _Refused(400) from None
        if not isinstance(msg, dict) or msg.keys() != {"epoch", "keys"}:
            raise _Refused(400)
        epoch, keys = msg["epoch"], msg["keys"]
        if type(epoch) is not int or epoch < 1 or not isinstance(keys, list) or len(keys) > MAX_CAMERAS:
            raise _Refused(400)
        if not all(isinstance(k, str) and _KEY.fullmatch(k) for k in keys) or len(set(keys)) != len(keys):
            raise _Refused(400)
        return epoch, keys

    async def demand(request: Request) -> Response:
        try:
            if request.method != "POST":
                raise _Refused(405)
            common(request, origin_required=True)
            if gateway.config.via_ingress(request.headers.getlist("x-forwarded-for")) is None:
                raise _Refused(403)
            ctype = _one(request, "content-type")
            if ctype is None or ctype.strip().lower() not in ("application/json", "application/json; charset=utf-8"):
                raise _Refused(415)
            epoch, keys = parse_demand(await body(request))
            views.demand(session_for(request, epoch), epoch, keys)
        except _Refused as refused:
            return _deny(refused.status, "POST")
        except CameraViewError as err:
            return _deny(_STATUS.get(err.reason, 403))
        headers = dict(_HEADERS)
        if video_enabled and keys:
            headers["X-Panel-Camera-Video"] = "1"
            if wall_enabled:
                headers["X-Panel-Camera-Wall"] = "1"
        return Response(status_code=204, headers=headers)

    async def still(request: Request) -> Response:
        try:
            if request.method != "GET":
                raise _Refused(405)
            common(request, origin_required=False)
            if request.headers.getlist("content-length") not in ([], ["0"]):
                raise _Refused(400)
            key = request.path_params.get("key")
            if len(request.headers.getlist("x-panel-epoch")) > 1:
                raise _Refused(400)
            if not isinstance(key, str) or not _KEY.fullmatch(key):
                raise _Refused(404)
            epoch = _named_epoch(request)
            data = await views.get(session_for(request, epoch), epoch, key)
        except _Refused as refused:
            return _deny(refused.status, "GET")
        except CameraViewError as err:
            return _deny(_STATUS.get(err.reason, 403))
        if not 0 < len(data) <= MAX_STILL or not data.startswith(_JPEG):
            return _deny(502)
        return Response(content=data, status_code=200, media_type="image/jpeg", headers=dict(_HEADERS))

    async def elsewhere(_: Request) -> Response:
        return _deny(404)  # anything else under /media: no redirect, no bytes

    for path, handler in (
        (DEMAND_PATH, demand), (STILL_PATH, still), ("/media", elsewhere), ("/media/{rest:path}", elsewhere),
    ):
        app.router.routes.append(Route(path, _Endpoint(handler), include_in_schema=False))
