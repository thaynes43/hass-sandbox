"""Home camera stills: policy-bound, scope-gated, throttled and serial (OP1273, H6).

Source-only and not wired into the gateway. A :class:`CameraStills` connects the Home
``cameras`` group of a trusted connected policy to an injected async loader
``(entity_id) -> bytes`` and a :class:`~panel_gateway.stills.StillCache`. Callers only
ever name opaque, immutable policy feature keys; entity IDs go to the loader and nowhere
else. There is no HTTP transport, endpoint or dependency here.

Rules, all fail closed:

* Cameras are the Home view features of a profile that allows Home, in group
  ``cameras`` with kind ``camera``; at most nine, one key per entity. Anything else is
  rejected when the service is built, and any other key is ``unknown_camera``.
* Output is gated on the explicit current scope from :meth:`CameraStills.set_scope`.
  Removing a key, :meth:`reset` (reconnect) and :meth:`close` drop its frame and
  revoke its epoch, so a late result is ignored even after the key is re-added.
* Concurrent calls for one camera share one attempt; a waiter that is cancelled does
  not cancel the attempt for the others. Attempts per camera start at least
  ``min_interval`` (>= 5 s) apart, counting failures and remove/re-add. A success is
  reused within ``reuse_seconds`` for any caller while the key stays in scope; a
  failure never returns an earlier frame.
* One upstream read plus render runs at a time (a single slot), renders run on one
  dedicated worker thread, at most ``max_pending`` attempts exist at once, and the
  upstream read has a ``timeout`` deadline. The loader must cooperate with
  cancellation to release the slot promptly. Late responses are discarded.

Cancellation boundary: the upstream read is an ordinary coroutine and is cancelled on
revoke, reset, close or timeout. A render already handed to the worker thread cannot be
interrupted. Its attempt ends at once and its result is discarded, but the slot stays
held until the thread job returns, so a cancelled render never overlaps the next read.
That job is bounded by :class:`~panel_gateway.stills.StillLimits` (input bytes and
pixels), not by ``timeout``. :meth:`close` does not wait for it; the owned worker is
shut down without waiting and the job finishes in the background.

Errors carry one fixed reason from :data:`REASONS` and never an entity ID, URL,
upstream message or image metadata.
"""

from __future__ import annotations

import asyncio
import math
import time
from collections.abc import Awaitable, Callable, Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from types import MappingProxyType
from typing import Final, Literal

from panel_gateway.connected import PROFILE_ID, ConnectedFeature
from panel_gateway.policy import Policy, PolicyError
from panel_gateway.stills import StillCache

StillLoader = Callable[[str], Awaitable[bytes]]
Reason = Literal["unknown_camera", "not_in_scope", "throttled", "busy", "unavailable", "closed"]
REASONS: Final[frozenset[str]] = frozenset(
    {"unknown_camera", "not_in_scope", "throttled", "busy", "unavailable", "closed"}
)

HOME_VIEW: Final = "home"
CAMERA_GROUP: Final = "cameras"
CAMERA_KIND: Final = "camera"
MAX_CAMERAS: Final = 9
MIN_INTERVAL_FLOOR: Final = 5.0


class StillError(Exception):
    """A still is not available; ``reason`` is one fixed value from :data:`REASONS`."""

    def __init__(self, reason: Reason) -> None:
        super().__init__(reason)
        self.reason: Reason = reason


def home_cameras(policy: Policy, profile_id: str = PROFILE_ID) -> Mapping[str, str]:
    """Opaque Home camera key -> entity ID, in Home view order (read-only).

    Raises :class:`PolicyError` with a fixed reason when the profile does not allow Home,
    when there are more than nine cameras, or when two keys name one entity.
    """
    profile = policy.profiles.get(profile_id)
    view = policy.views.get(HOME_VIEW)
    if profile is None or view is None or HOME_VIEW not in profile.views:
        raise PolicyError("camera_profile")
    cameras: dict[str, str] = {}
    for key in view.features:
        feature = policy.features[key]
        if not isinstance(feature, ConnectedFeature) or feature.group != CAMERA_GROUP:
            continue
        if feature.kind != CAMERA_KIND or feature.entities != frozenset({feature.entity}):
            continue  # a non-camera item in the cameras group is never fetched
        cameras[key] = feature.entity
    if len(cameras) > MAX_CAMERAS:
        raise PolicyError("camera_limit")
    if len(set(cameras.values())) != len(cameras):
        raise PolicyError("camera_duplicate")
    return MappingProxyType(cameras)


@dataclass(frozen=True, slots=True)
class _Frame:
    data: bytes
    at: float


class CameraStills:
    """Serve bounded stills for the Home cameras of one trusted policy profile."""

    def __init__(
        self,
        policy: Policy,
        loader: StillLoader,
        cache: StillCache,
        *,
        profile_id: str = PROFILE_ID,
        clock: Callable[[], float] = time.monotonic,
        min_interval: float = MIN_INTERVAL_FLOOR,
        reuse_seconds: float = MIN_INTERVAL_FLOOR,
        timeout: float = 10.0,
        max_pending: int = MAX_CAMERAS,
    ) -> None:
        if not math.isfinite(min_interval) or min_interval < MIN_INTERVAL_FLOOR:
            raise ValueError("min_interval must be finite and at least five seconds")
        if not math.isfinite(reuse_seconds) or reuse_seconds < 0:
            raise ValueError("reuse_seconds must be finite and not negative")
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("timeout must be positive and finite")
        if not 1 <= max_pending <= MAX_CAMERAS:
            raise ValueError("max_pending must be between one and nine")
        self._profile_id = profile_id
        self._cameras = home_cameras(policy, profile_id)
        self._loader = loader
        self._cache = cache
        self._clock = clock
        self._min_interval = float(min_interval)
        self._reuse = float(reuse_seconds)
        self._timeout = float(timeout)
        self._max_pending = max_pending
        self._scope: frozenset[str] = frozenset()
        self._epoch: dict[str, int] = dict.fromkeys(self._cameras, 0)
        self._frames: dict[str, _Frame] = {}
        self._last_attempt: dict[str, float] = {}
        self._inflight: dict[str, asyncio.Task[bytes]] = {}
        self._revoked: set[asyncio.Task[bytes]] = set()
        self._slot = asyncio.Semaphore(1)
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="camera-stills")
        self._closed = False

    def matches(self, policy: Policy, profile_id: str) -> bool:
        """Require the same profile and every key-to-entity binding, without exposing IDs."""
        return self._profile_id == profile_id and self._cameras == home_cameras(policy, profile_id)

    @property
    def cameras(self) -> frozenset[str]:
        """Every Home camera key the policy declares (not the current scope)."""
        return frozenset(self._cameras)

    @property
    def scope(self) -> frozenset[str]:
        return self._scope

    @property
    def closed(self) -> bool:
        return self._closed

    def set_scope(self, keys: Iterable[str]) -> frozenset[str]:
        """Replace the eligible, available keys; anything not a Home camera is dropped.

        Keys that leave the scope lose their frame and in-flight attempt at once.
        Returns the scope actually applied.
        """
        if self._closed:
            raise StillError("closed")
        if isinstance(keys, (str, bytes)):
            raise TypeError("keys must be an iterable of keys, not one string")
        scope = frozenset(k for k in keys if isinstance(k, str) and k in self._cameras)
        for key in self._scope - scope:
            self._revoke(key)
        self._scope = scope
        return scope

    def reset(self) -> None:
        """Reconnect: empty the scope and revoke every frame and attempt."""
        for key in self._cameras:
            self._revoke(key)
        self._scope = frozenset()

    async def close(self) -> None:
        """Revoke everything, wait for attempts to end and stop the worker. Idempotent."""
        if self._closed:
            return
        self._closed = True
        self.reset()
        pending = list(self._revoked)
        try:
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
        finally:
            self._worker.shutdown(wait=False, cancel_futures=True)

    async def get(self, key: str) -> bytes:
        """The current still for ``key``, or :class:`StillError` with a fixed reason."""
        if self._closed:
            raise StillError("closed")
        if not isinstance(key, str) or key not in self._cameras:
            raise StillError("unknown_camera")
        if key not in self._scope:
            raise StillError("not_in_scope")
        now = self._clock()
        frame = self._frames.get(key)
        if frame is not None and 0 <= now - frame.at < self._reuse:
            return frame.data
        epoch = self._epoch[key]
        task = self._inflight.get(key)
        if task is None:
            last = self._last_attempt.get(key)
            if last is not None and not now - last >= self._min_interval:
                raise StillError("throttled")
            if len(self._inflight) + len(self._revoked) >= self._max_pending:
                raise StillError("busy")
            self._frames.pop(key, None)  # once a new attempt starts, the old frame is gone
            task = asyncio.create_task(self._attempt(key, self._cameras[key], epoch))
            self._inflight[key] = task
            task.add_done_callback(self._settled)
        await asyncio.wait({task})  # cancelling this waiter leaves the shared attempt alone
        if self._closed:
            raise StillError("closed")
        if self._epoch[key] != epoch or key not in self._scope:
            raise StillError("not_in_scope")
        if task.cancelled():
            raise StillError("unavailable")
        error = task.exception()
        if error is not None:
            raise StillError(error.reason if isinstance(error, StillError) else "unavailable") from None
        return task.result()

    # --- internals ------------------------------------------------------------------

    def _current(self, key: str, epoch: int) -> bool:
        return not self._closed and key in self._scope and self._epoch[key] == epoch

    def _revoke(self, key: str) -> None:
        self._epoch[key] += 1
        self._frames.pop(key, None)
        task = self._inflight.pop(key, None)
        if task is not None and not task.done():
            self._revoked.add(task)
            task.cancel()

    def _settled(self, task: asyncio.Task[bytes]) -> None:
        self._revoked.discard(task)
        for key, running in list(self._inflight.items()):
            if running is task:
                del self._inflight[key]
        if not task.cancelled():
            task.exception()  # retrieved: a failure with no waiter is not logged by asyncio

    def _release_after(self, job: asyncio.Future[bytes]) -> None:
        self._slot.release()
        if not job.cancelled():
            job.exception()

    async def _attempt(self, key: str, entity_id: str, epoch: int) -> bytes:
        await self._slot.acquire()
        handed_off = False
        try:
            if not self._current(key, epoch):
                raise StillError("not_in_scope")
            # Time in the shared queue must not consume the five-second
            # refresh window. Only a read that actually starts counts.
            self._last_attempt[key] = self._clock()
            try:
                loop = asyncio.get_running_loop()
                deadline = loop.time() + self._timeout
                async with asyncio.timeout_at(deadline):
                    source = await self._loader(entity_id)
                # A loader may catch cancellation during cleanup and return
                # a response. It is still too late to display or cache.
                if loop.time() >= deadline:
                    raise TimeoutError
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - every upstream fault is the same opaque reason
                raise StillError("unavailable") from None
            if type(source) is not bytes or not source or len(source) > self._cache.limits.max_input_bytes:
                raise StillError("unavailable")
            if not self._current(key, epoch):
                raise StillError("not_in_scope")
            try:
                job = asyncio.get_running_loop().run_in_executor(self._worker, self._cache.get, source)
            except RuntimeError:
                raise StillError("closed") from None
            handed_off = True
            job.add_done_callback(self._release_after)  # the slot is held until the thread returns
            try:
                data = await asyncio.shield(job)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - render faults carry no input detail outward
                raise StillError("unavailable") from None
            if not self._current(key, epoch):
                raise StillError("not_in_scope")
            self._frames[key] = _Frame(data, self._clock())
            return data
        finally:
            if not handed_off:
                self._slot.release()
