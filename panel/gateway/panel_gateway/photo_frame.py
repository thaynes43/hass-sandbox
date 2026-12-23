"""The wall photo frame's stills for admitted Home displays (OP1310, OP1441).

Read-only. :class:`PhotoFrame` serves the photo the bound PhotoFrameViewerApp publisher
reports *now* and the few on either side of it, so a swipe has its picture before the
finger moves. Each is a JPEG of exactly the size the card asked for, composed here by
:func:`~panel_gateway.stills.compose_frame`: a photo of another shape lies over a blurred
copy of itself, colors are sRGB and every metadata block is dropped. It uses the
gateway's existing upstream cache, so it adds no HA subscription: the publisher is
eligible as a still source only while an admitted display has Home open.

A request names a revision (:func:`~panel_gateway.photo_reference.photo_revision`) and a
size, ``<revision>-<width>x<height>``, never a path. It is served only while that photo is
within ``PHOTO_REACH`` places of the current one and HA is available with the publisher in
live scope, checked before the read and again after the fetch and render. The upstream
read is one unauthenticated GET of the sanitized ``/local/...`` path on the HA origin
derived from the configured WebSocket URL: no token, no cookies, no redirect (only 200),
JPEG only, bounded size and time.

A small cache keeps recent stills; it is only consulted for a photo still in reach.
Concurrent reads of one still share a fetch, with at most three fetches in flight. Failed
stills can be fetched again after a five-second cooldown. Fetches and refusals (wrong,
stale, denied) draw on separate token buckets so refusals cannot delay a valid read.
Errors carry a fixed reason only and nothing here logs a path, URL or upstream error text.
"""

from __future__ import annotations

import asyncio
import re
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from typing import TYPE_CHECKING, Final, Protocol

from panel_gateway.camera_reader import MAX_CAMERA_BYTES, CameraReader, CameraReadError
from panel_gateway.clock import Clock, MonotonicClock
from panel_gateway.connected import _PHOTO_STATES, PROFILE_ID, ConnectedFeature
from panel_gateway.photo_reference import (
    PHOTO_PUBLISHER,
    PHOTO_REACH,
    nearby_photo,
    photo_album,
    photo_reference,
)
from panel_gateway.stills import StillLimits, compose_frame

if TYPE_CHECKING:
    from panel_gateway.gateway import Gateway

_JPEG: Final = b"\xff\xd8\xff"
_MAX_INFLIGHT: Final = 3
_FAILURE_COOLDOWN: Final = 5.0
_REQUEST: Final = re.compile(r"([0-9a-f]{24})-([1-9][0-9]{1,3})x([1-9][0-9]{1,3})", re.ASCII)
_MAX_PIXELS: Final = 800_000
# Home may load 150,000 bytes in all. At the wall display's size this leaves the photo about
# 44,000: quality 77 to 84 for most, 60 or 50 for a very detailed one (8 of 20 in a real
# album). A larger view keeps the same bytes per pixel, up to what a display accepts for one
# picture (Carousel.svelte).
_BYTES_PER_PIXEL: Final = 0.184
_MAX_BYTES: Final = 96_000
_CACHE_ENTRIES: Final = 24
_CACHE_BYTES: Final = 3_000_000
REASONS: Final = frozenset({"not_found", "unavailable", "throttled"})


class FrameError(Exception):
    """No frame; ``reason`` is one fixed value from :data:`REASONS`."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class FrameReader(CameraReader):
    """One unauthenticated GET of a sanitized publisher path on the HA origin."""

    def __init__(self, ws_url: str, *, timeout: float = 5.0, max_bytes: int = MAX_CAMERA_BYTES) -> None:
        super().__init__(ws_url, lambda: "", frozenset(), timeout=timeout, max_bytes=max_bytes)

    async def __call__(self, entity_id: str) -> bytes:
        path = photo_reference(entity_id)
        if path is None:
            raise CameraReadError("path")
        try:
            async with asyncio.timeout(self._timeout):
                body = await self._fetch(self._frame_request(path))
        except TimeoutError:
            reason = "timeout"
        except (OSError, EOFError, UnicodeError, asyncio.LimitOverrunError):
            reason = "transport"
        except CameraReadError as exc:
            reason = str(exc)
        else:
            if body.startswith(_JPEG):
                return body
            reason = "image"
        raise CameraReadError(reason)

    def _frame_request(self, path: str) -> bytes:
        # No Authorization and no cookies: /local is HA's public static path.
        return (
            f"GET {path} HTTP/1.1\r\nHost: {self._authority}\r\n"
            "Accept: image/jpeg\r\nAccept-Encoding: identity\r\n"
            "Cache-Control: no-cache, no-store\r\nConnection: close\r\n\r\n"
        ).encode("ascii")


class _Bucket:
    def __init__(self, clock: Clock, burst: int, per_second: float) -> None:
        self._clock, self._burst, self._rate = clock, float(burst), per_second
        self._tokens, self._at = float(burst), clock.now()

    def _refill(self) -> None:
        now = self._clock.now()
        self._tokens = min(self._burst, self._tokens + (now - self._at) * self._rate)
        self._at = now

    def take(self) -> bool:
        self._refill()
        if self._tokens >= 1.0:
            self._tokens -= 1.0
            return True
        return False


class Reader(Protocol):
    def __call__(self, path: str, /) -> Awaitable[bytes]: ...


def frame_limits(width: int, height: int) -> StillLimits:
    return StillLimits(
        max_input_bytes=MAX_CAMERA_BYTES, max_width=width, max_height=height,
        max_output_bytes=min(_MAX_BYTES, max(8_000, round(width * height * _BYTES_PER_PIXEL))),
        quality=84, fallback_quality=77, floor_quality=70,
    )


def _render(source: bytes, limits: StillLimits) -> bytes:
    return compose_frame(source, limits.max_width, limits.max_height, limits)


class PhotoFrame:
    def __init__(
        self,
        gateway: Gateway,
        reader: Reader,
        *,
        clock: Clock | None = None,
        render: Callable[[bytes, StillLimits], bytes] = _render,
    ) -> None:
        self._gw = gateway
        self._reader = reader
        self._render = render
        policy = gateway.config.policy
        home = policy.views.get("home")
        bound = any(
            isinstance(f := policy.features[key], ConnectedFeature) and f.entity == PHOTO_PUBLISHER and f.group == "photos"
            for key in (home.features if home is not None else ())
        )
        self._entity: str | None = PHOTO_PUBLISHER if bound else None
        self._clock = clock or MonotonicClock()
        # The publisher can change photos every second, and each change needs one new neighbor.
        self._fetches = _Bucket(self._clock, burst=8, per_second=1.0)
        self._misses = _Bucket(self._clock, burst=20, per_second=0.5)
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="photo-frame")
        self._cache: OrderedDict[str, bytes] = OrderedDict()
        self._failed_until: dict[str, float] = {}
        self._inflight: dict[str, asyncio.Task[bytes]] = {}
        self._closed = False

    def permits(self, profile_id: str) -> bool:
        """Only the read-only everyday profile, and only when it may open Home."""
        profile = self._gw.config.policy.profiles.get(profile_id)
        return (
            self._entity is not None and profile_id == PROFILE_ID and profile is not None
            and "home" in profile.views and not profile.actions
        )

    def deny(self) -> str:
        """Count a refused request; the reason to answer with (``throttled`` once clamped)."""
        return "not_found" if self._misses.take() else "throttled"

    def album(self) -> tuple[tuple[str, ...], int] | None:
        """The paths on rotation and the current one's place, or ``None`` (fail closed)."""
        entity = self._entity
        # Room bindings and an outgoing HA subscription can keep the same entity ready.
        if entity is None or self._closed or not self._gw.home_active:
            return None
        upstream = self._gw.upstream
        if not upstream.scope_ready(frozenset({entity})) or upstream.states.get(entity) not in _PHOTO_STATES:
            return None
        return photo_album(upstream.attributes)

    def _path(self, revision: str) -> str | None:
        album = self.album()
        return None if album is None else nearby_photo(album, revision, PHOTO_REACH)

    async def get(self, name: str) -> bytes:
        match = _REQUEST.fullmatch(name)
        size = (int(match[2]), int(match[3])) if match else (0, 0)
        path = self._path(match[1]) if match and size[0] * size[1] <= _MAX_PIXELS else None
        if match is None or path is None:
            if self.album() is None:
                self._cache.clear()
            raise FrameError(self.deny())
        if (cached := self._cache.get(name)) is not None:
            self._cache.move_to_end(name)
            return cached
        if (retry_at := self._failed_until.get(name)) is not None:
            if self._clock.now() < retry_at:
                raise FrameError("unavailable")
            del self._failed_until[name]
        task = self._inflight.get(name)
        if task is None:
            if len(self._inflight) >= _MAX_INFLIGHT or not self._fetches.take():
                raise FrameError("throttled")
            task = asyncio.create_task(self._load(name, path, frame_limits(*size)))
            self._inflight[name] = task
            task.add_done_callback(partial(self._load_finished, name))
        try:
            data = await asyncio.shield(task)
        except FrameError:
            raise
        except Exception:  # noqa: BLE001 - every fault is the same opaque refusal
            raise FrameError("unavailable") from None
        if self._path(match[1]) != path:
            raise FrameError("not_found")  # moved out of reach while this caller waited
        return data

    def _load_finished(self, name: str, task: asyncio.Task[bytes]) -> None:
        if self._inflight.get(name) is task:
            del self._inflight[name]
        # A waiting HTTP request can be canceled while the shared task finishes.
        if not task.cancelled():
            task.exception()

    async def _load(self, name: str, path: str, limits: StillLimits) -> bytes:
        revision = name[:24]
        try:
            raw = await self._reader(path)
            data = None
            if self._path(revision) == path:
                loop = asyncio.get_running_loop()
                data = await loop.run_in_executor(self._worker, self._render, raw, limits)
        except Exception:  # noqa: BLE001 - reader and decoder faults are not logged or exposed
            data = None
        if self._path(revision) != path:
            raise FrameError("not_found")  # stale after the fetch or render: drop it
        if not data or len(data) > limits.max_output_bytes or not data.startswith(_JPEG):
            now = self._clock.now()
            self._failed_until = {key: until for key, until in self._failed_until.items() if now < until}
            self._failed_until[name] = now + _FAILURE_COOLDOWN
            raise FrameError("unavailable")
        self._cache[name] = data
        while len(self._cache) > _CACHE_ENTRIES or sum(map(len, self._cache.values())) > _CACHE_BYTES:
            self._cache.popitem(last=False)
        return data

    def close(self) -> None:
        self._closed = True
        self._cache.clear()
        self._failed_until.clear()
        for task in self._inflight.values():
            task.cancel()
        self._inflight.clear()
        self._worker.shutdown(wait=False, cancel_futures=True)
