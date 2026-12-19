"""The wall photo frame's current still for admitted Home displays (OP1310).

Read-only. :class:`PhotoFrame` serves exactly one image: the frame the bound
PhotoFrameViewerApp publisher reports *now*, as a bounded portrait JPEG (at most
600x800 and 24000 bytes, upright, every metadata block dropped). It uses the
gateway's existing upstream cache, so it adds no HA subscription: the publisher is
eligible as a still source only while an admitted display has Home open.

A request names a revision (:func:`~panel_gateway.photo_reference.photo_revision`),
never a path. It is served only while that revision is the current one and HA is
available with the publisher in live scope, checked before the read and again after
the fetch and render. The upstream read is one unauthenticated GET of the sanitized
``/local/...`` path on the HA origin derived from the configured WebSocket URL: no
token, no cookies, no redirect (only 200), JPEG only, bounded size and time.

Only the current frame is cached (one entry); a newer frame replaces it and an
older one is never returned. Concurrent reads of a revision share a fetch, with at
most three fetches in flight. Failed revisions can be fetched again after a
five-second cooldown. Fetches and refusals (wrong, stale, denied)
draw on separate token buckets so refusals cannot delay a valid current read.
Errors carry a fixed reason only and nothing here logs a path, URL or upstream error text.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from typing import TYPE_CHECKING, Final, Protocol

from panel_gateway.camera_reader import MAX_CAMERA_BYTES, CameraReader, CameraReadError
from panel_gateway.clock import Clock, MonotonicClock
from panel_gateway.connected import (
    _PHOTO_PUBLISHER,
    _PHOTO_STATES,
    PROFILE_ID,
    ConnectedFeature,
)
from panel_gateway.photo_reference import (
    PHOTO_URL_KEY,
    REVISION,
    photo_reference,
    photo_revision,
)
from panel_gateway.stills import StillLimits, render_still

if TYPE_CHECKING:
    from panel_gateway.gateway import Gateway

_JPEG: Final = b"\xff\xd8\xff"
_MAX_INFLIGHT: Final = 3
_FAILURE_COOLDOWN: Final = 5.0
FRAME_LIMITS: Final = StillLimits(
    max_input_bytes=MAX_CAMERA_BYTES,
    max_width=600,
    max_height=800,
    max_output_bytes=24_000,
    quality=77,
    fallback_quality=68,
)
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


class PhotoFrame:
    def __init__(
        self,
        gateway: Gateway,
        reader: Reader,
        *,
        clock: Clock | None = None,
        render: Callable[[bytes, StillLimits], bytes] = render_still,
        limits: StillLimits = FRAME_LIMITS,
    ) -> None:
        self._gw = gateway
        self._reader = reader
        self._render = render
        self._limits = limits
        policy = gateway.config.policy
        home = policy.views.get("home")
        bound = any(
            isinstance(f := policy.features[key], ConnectedFeature) and f.entity == _PHOTO_PUBLISHER and f.group == "photos"
            for key in (home.features if home is not None else ())
        )
        self._entity: str | None = _PHOTO_PUBLISHER if bound else None
        self._clock = clock or MonotonicClock()
        self._fetches = _Bucket(self._clock, burst=3, per_second=0.2)
        self._misses = _Bucket(self._clock, burst=20, per_second=0.5)
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="photo-frame")
        self._cached: tuple[str, bytes] | None = None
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

    def current(self) -> tuple[str, str] | None:
        """``(revision, path)`` of the frame published now, or ``None`` (fail closed)."""
        entity = self._entity
        # Room bindings and an outgoing HA subscription can keep the same entity ready.
        if entity is None or self._closed or not self._gw.home_active:
            return None
        upstream = self._gw.upstream
        if not upstream.scope_ready(frozenset({entity})) or upstream.states.get(entity) not in _PHOTO_STATES:
            return None
        path = photo_reference(upstream.attributes.get(entity, {}).get(PHOTO_URL_KEY))
        return None if path is None else (photo_revision(path), path)

    async def get(self, revision: str) -> bytes:
        now = self.current()
        if now is None or not REVISION.fullmatch(revision) or revision != now[0]:
            if self._cached is not None and (now is None or self._cached[0] != now[0]):
                self._cached = None
            raise FrameError(self.deny())
        path = now[1]
        if self._cached is not None:
            if self._cached[0] == revision:
                return self._cached[1]
            self._cached = None  # obsolete: never returned again
        if (retry_at := self._failed_until.get(revision)) is not None:
            if self._clock.now() < retry_at:
                raise FrameError("unavailable")
            del self._failed_until[revision]
        task = self._inflight.get(revision)
        if task is None:
            if len(self._inflight) >= _MAX_INFLIGHT or not self._fetches.take():
                raise FrameError("throttled")
            task = asyncio.create_task(self._load(revision, path))
            self._inflight[revision] = task
            task.add_done_callback(partial(self._load_finished, revision))
        try:
            data = await asyncio.shield(task)
        except FrameError:
            raise
        except Exception:  # noqa: BLE001 - every fault is the same opaque refusal
            raise FrameError("unavailable") from None
        if self.current() != (revision, path):
            raise FrameError("not_found")  # changed while this caller waited
        return data

    def _load_finished(self, revision: str, task: asyncio.Task[bytes]) -> None:
        if self._inflight.get(revision) is task:
            del self._inflight[revision]
        # A waiting HTTP request can be canceled while the shared task finishes.
        if not task.cancelled():
            task.exception()

    async def _load(self, revision: str, path: str) -> bytes:
        try:
            raw = await self._reader(path)
            data = None
            if self.current() == (revision, path):
                loop = asyncio.get_running_loop()
                data = await loop.run_in_executor(self._worker, self._render, raw, self._limits)
        except Exception:  # noqa: BLE001 - reader and decoder faults are not logged or exposed
            data = None
        if self.current() != (revision, path):
            raise FrameError("not_found")  # stale after the fetch or render: drop it
        if not data or len(data) > self._limits.max_output_bytes or not data.startswith(_JPEG):
            now = self._clock.now()
            self._failed_until = {key: until for key, until in self._failed_until.items() if now < until}
            self._failed_until[revision] = now + _FAILURE_COOLDOWN
            raise FrameError("unavailable")
        self._cached = (revision, data)
        return data

    def close(self) -> None:
        self._closed = True
        self._cached = None
        self._failed_until.clear()
        for task in self._inflight.values():
            task.cancel()
        self._inflight.clear()
        self._worker.shutdown(wait=False, cancel_futures=True)
