"""The Front Yard artwork for admitted displays with that room open (OP1328).

Read-only. :class:`YardFrame` serves exactly two images, named ``day`` and ``dusk``:
the ``image`` and ``dark_mode_image`` uploads of the checked-in wall-display card
``home-assistant/cards/wall-display/dock-bar/front-yard-popup.yaml``. A request names
one of those two words, never a path or an upload ID.

A name is served only while the read-only everyday profile may open
``rooms/front-yard``, that view binds at least one feature, and an admitted display has
it open with a ready snapshot on the current HA connection. That is checked before the
read, after the fetch, after the render and again before returning bytes.

The upstream read is one unauthenticated GET of ``/api/image/serve/<id>/original`` on
the HA origin derived from the configured WebSocket URL: no token, no cookies, no
redirect (only 200), JPEG or PNG only, bounded time and at most 5 MiB. That byte limit
belongs to :class:`YardReader` alone; camera, photo and art reads keep theirs. The
bytes are decoded within fixed limits and re-encoded by ``render_still`` as a JPEG of
at most 1600x900 and 275000 bytes with every metadata block dropped, on one worker
thread, off the event loop.

Both renders are cached for every display and tab (two entries at most) and outlive a
session, but are returned only while a session qualifies. An entry older than a day
is never returned; it is read again. Reads of one name share a fetch. A failed name
can be tried again after a cooldown. Fetches and refusals draw on separate token
buckets. Errors carry a fixed reason only, nothing here logs, and no HA service is
ever called.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from types import MappingProxyType
from typing import TYPE_CHECKING, ClassVar, Final

from panel_gateway.camera_reader import CameraReader, CameraReadError
from panel_gateway.clock import Clock, MonotonicClock
from panel_gateway.connected import PROFILE_ID
from panel_gateway.photo_frame import FrameError, Reader, _Bucket
from panel_gateway.stills import StillLimits, render_still

if TYPE_CHECKING:
    from panel_gateway.gateway import Gateway

YARD_VIEW: Final = "rooms/front-yard"
MAX_YARD_BYTES: Final = 5 * 1024 * 1024
# Public HA upload IDs, pinned from the checked-in card (``image`` and ``dark_mode_image``).
YARD_SOURCES: Final[Mapping[str, str]] = MappingProxyType(
    {
        "day": "84e59d2652f1bc7c3d0a0eb0c9e89c19",
        "dusk": "5b5acd0cd32e9520aeadaea44cce1eb8",
    }
)
YARD_LIMITS: Final = StillLimits(
    max_input_bytes=MAX_YARD_BYTES,
    max_width=1600,
    max_height=900,
    max_output_bytes=275_000,
    quality=80,
)
_JPEG: Final = b"\xff\xd8\xff"
_PNG: Final = b"\x89PNG\r\n\x1a\n"
# Photo.svelte makes one retry after six seconds, within an 18-second total budget.
_FAILURE_COOLDOWN: Final = 5.0
# An upload ID names one fixed file, so only a new ID in the card changes the picture.
_MAX_AGE: Final = 86_400.0


class YardReader(CameraReader):
    """One unauthenticated GET of one pinned upload on the HA origin."""

    _max_bytes_ceiling: ClassVar[int] = MAX_YARD_BYTES

    def __init__(self, ws_url: str, *, timeout: float = 5.0, max_bytes: int = MAX_YARD_BYTES) -> None:
        super().__init__(ws_url, lambda: "", frozenset(), timeout=timeout, max_bytes=max_bytes)

    async def __call__(self, entity_id: str) -> bytes:
        upload = YARD_SOURCES.get(entity_id) if isinstance(entity_id, str) else None
        if upload is None:
            raise CameraReadError("path")
        try:
            async with asyncio.timeout(self._timeout):
                body = await self._fetch(self._yard_request(upload))
        except TimeoutError:
            reason = "timeout"
        except (OSError, EOFError, UnicodeError, asyncio.LimitOverrunError):
            reason = "transport"
        except CameraReadError as exc:
            reason = str(exc)
        else:
            if body.startswith((_JPEG, _PNG)):
                return body
            reason = "image"
        raise CameraReadError(reason)

    def _yard_request(self, upload: str) -> bytes:
        # No Authorization and no cookies: HA serves an uploaded image by its ID alone.
        return (
            f"GET /api/image/serve/{upload}/original HTTP/1.1\r\nHost: {self._authority}\r\n"
            "Accept: image/png, image/jpeg\r\nAccept-Encoding: identity\r\n"
            "Cache-Control: no-cache, no-store\r\nConnection: close\r\n\r\n"
        ).encode("ascii")


class YardFrame:
    def __init__(
        self,
        gateway: Gateway,
        reader: Reader,
        *,
        clock: Clock | None = None,
        render: Callable[[bytes, StillLimits], bytes] = render_still,
        limits: StillLimits = YARD_LIMITS,
    ) -> None:
        self._gw = gateway
        self._reader = reader
        self._render = render
        self._limits = limits
        self._clock = clock or MonotonicClock()
        # Two names, each read about once a day: a small burst covers a cold start and a retry.
        self._fetches = _Bucket(self._clock, burst=4, per_second=0.1)
        self._misses = _Bucket(self._clock, burst=20, per_second=0.5)
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="yard-frame")
        self._cache: dict[str, tuple[float, bytes]] = {}
        self._failed_until: dict[str, float] = {}
        self._inflight: dict[str, asyncio.Task[bytes]] = {}
        self._closed = False

    def permits(self, profile_id: str) -> bool:
        """Only the read-only everyday profile, and only when it may open a bound Front Yard."""
        policy = self._gw.config.policy
        profile = policy.profiles.get(profile_id)
        view = policy.views.get(YARD_VIEW)
        return (
            profile_id == PROFILE_ID and profile is not None and not profile.actions
            and YARD_VIEW in profile.views and view is not None and len(view.features) > 0
        )

    def deny(self) -> str:
        """Count a refused request; the reason to answer with (``throttled`` once clamped)."""
        return "not_found" if self._misses.take() else "throttled"

    def active(self) -> bool:
        """Whether a display has a ready Front Yard open right now (fail closed)."""
        if self._closed or not self.permits(PROFILE_ID):
            return False
        try:
            return self._gw.view_active(YARD_VIEW) is True
        except Exception:  # noqa: BLE001 - an unreadable session table serves nothing
            return False

    async def get(self, name: str) -> bytes:
        if not isinstance(name, str) or name not in YARD_SOURCES or not self.active():
            raise FrameError(self.deny())
        hit = self._cache.get(name)
        if hit is not None:
            if self._clock.now() - hit[0] < _MAX_AGE:
                return hit[1]
            del self._cache[name]  # stale: never returned again
        if (retry_at := self._failed_until.get(name)) is not None:
            if self._clock.now() < retry_at:
                raise FrameError("unavailable")
            del self._failed_until[name]
        task = self._inflight.get(name)
        if task is None:
            if not self._fetches.take():
                raise FrameError("throttled")
            task = asyncio.create_task(self._load(name))
            self._inflight[name] = task
            task.add_done_callback(partial(self._load_finished, name))
        try:
            data = await asyncio.shield(task)
        except FrameError:
            raise
        except Exception:  # noqa: BLE001 - every fault is the same opaque refusal
            raise FrameError("unavailable") from None
        if not self.active():
            raise FrameError("not_found")  # the room closed while this caller waited
        return data

    def _load_finished(self, name: str, task: asyncio.Task[bytes]) -> None:
        if self._inflight.get(name) is task:
            del self._inflight[name]
        # A waiting HTTP request can be canceled while the shared task finishes.
        if not task.cancelled():
            task.exception()

    async def _load(self, name: str) -> bytes:
        data: bytes | None = None
        try:
            raw = await self._reader(name) if self.active() else None
            if raw is not None and self.active():
                loop = asyncio.get_running_loop()
                # One worker: images are transformed strictly one at a time.
                data = await loop.run_in_executor(self._worker, self._render, bytes(raw), self._limits)
        except Exception:  # noqa: BLE001 - reader and decoder faults are not logged or exposed
            data = None
        if not self.active():
            raise FrameError("not_found")  # stale after the fetch or render: drop it
        if not data or len(data) > self._limits.max_output_bytes or not data.startswith(_JPEG):
            self._failed_until[name] = self._clock.now() + _FAILURE_COOLDOWN
            raise FrameError("unavailable")
        self._cache[name] = (self._clock.now(), data)
        return data

    def close(self) -> None:
        self._closed = True
        self._cache.clear()
        self._failed_until.clear()
        for task in self._inflight.values():
            task.cancel()
        self._inflight.clear()
        self._worker.shutdown(wait=False, cancel_futures=True)
