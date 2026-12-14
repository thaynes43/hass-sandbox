"""One-at-a-time H264 camera stream broker with idle cleanup (OP1200, slice of #1030).

Offline component: nothing in the gateway imports it yet. The broker hands an
injected, trusted source an allowlisted opaque camera id and gets back an opaque
handle. It never sees a URL or credential and never touches media, so a live lease
means only "the source reported a stream open", not that frames reach a display.

Invariant: at most one stream is opening, live, closing or faulted at any time.

- ``acquire`` while anything holds the slot raises ``StreamBusy``. Nothing retries.
- A lease is bound to its owner and generation. ``touch``/``release`` with a stale
  lease return ``False`` and never affect a newer holder.
- A live lease closes after ``idle_timeout`` seconds without ``touch`` (on the
  injected clock), or on ``release`` when its view is left or its session drops.
- Opening and closing run in shielded tasks. Cancelling ``acquire`` mid-open keeps
  the slot until the opener returns, then closes the handle it produced.
- A failed close leaves the slot ``faulted`` (the old handle may still be live) and
  blocks every ``acquire`` until an explicit ``recover`` closes it.

Source contract: ``open_stream`` either returns a handle or raises having left
nothing open; ``close_stream`` returns only once the handle is closed. The broker
gives the opener no timeout, so it must bound its own wait.
"""

from __future__ import annotations

import asyncio
import logging
import math
import re
from collections.abc import Awaitable, Callable, Coroutine, Iterable
from dataclasses import dataclass, field
from typing import Any, Literal

from panel_gateway.clock import Clock

log = logging.getLogger(__name__)

IDLE_TIMEOUT = 60.0
_OPAQUE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")

Phase = Literal["idle", "opening", "live", "closing", "faulted"]


class StreamLeaseError(Exception):
    """Base for every broker refusal or failure."""


class UnknownCamera(StreamLeaseError):
    """The camera id is not on the allowlist."""


class StreamBusy(StreamLeaseError):
    """Another stream is opening, live or closing."""


class StreamFaulted(StreamBusy):
    """A close failed; the previous handle may still be live until ``recover``."""


class StreamOpenFailed(StreamLeaseError):
    """The source failed to open the stream."""


class StreamCloseFailed(StreamLeaseError):
    """The source failed to close the stream; the broker is now faulted."""


class LeaseLost(StreamLeaseError):
    """The open was abandoned before the lease could be handed over."""


def _opaque(value: object, what: str) -> str:
    if not isinstance(value, str) or not _OPAQUE_ID.fullmatch(value):
        raise ValueError(f"{what} must be an opaque id ([A-Za-z0-9_.-], max 64)")
    return value


@dataclass(frozen=True, slots=True)
class Lease[H]:
    owner: str
    camera_id: str
    generation: int
    handle: H = field(repr=False, compare=False)


@dataclass(eq=False, slots=True)
class _Slot[H]:
    owner: str
    camera_id: str
    generation: int
    phase: Phase = "opening"
    lease: Lease[H] | None = None
    deadline: float = 0.0
    abandoned: bool = False
    opening: asyncio.Task[Lease[H] | StreamLeaseError] | None = None
    closing: asyncio.Task[bool] | None = None
    watchdog: asyncio.Task[None] | None = None


class StreamBroker[H]:
    def __init__(
        self,
        cameras: Iterable[str],
        open_stream: Callable[[str], Awaitable[H]],
        close_stream: Callable[[H], Awaitable[None]],
        clock: Clock,
        idle_timeout: float = IDLE_TIMEOUT,
    ) -> None:
        if not math.isfinite(idle_timeout) or idle_timeout <= 0:
            raise ValueError("idle_timeout must be positive and finite")
        self._cameras = frozenset(_opaque(c, "camera id") for c in cameras)
        self._open_stream = open_stream
        self._close_stream = close_stream
        self._clock = clock
        self._idle_timeout = idle_timeout
        self._slot: _Slot[H] | None = None
        self._generation = 0
        self._tasks: set[asyncio.Task[Any]] = set()

    @property
    def phase(self) -> Phase:
        return "idle" if self._slot is None else self._slot.phase

    @property
    def current(self) -> Lease[H] | None:
        """The live lease, if any."""
        slot = self._slot
        return slot.lease if slot is not None and slot.phase == "live" else None

    async def acquire(self, owner: str, camera_id: str) -> Lease[H]:
        _opaque(owner, "owner")
        if not isinstance(camera_id, str) or camera_id not in self._cameras:
            raise UnknownCamera("camera is not allowlisted")
        if self._slot is not None:
            if self._slot.phase == "faulted":
                raise StreamFaulted("a previous stream failed to close")
            raise StreamBusy(f"stream slot is {self._slot.phase}")
        self._generation += 1
        slot: _Slot[H] = _Slot(owner, camera_id, self._generation)
        self._slot = slot
        slot.opening = self._spawn(self._open(slot))
        try:
            result = await asyncio.shield(slot.opening)
        except asyncio.CancelledError:
            self._abandon(slot)
            raise
        if isinstance(result, StreamLeaseError):
            raise result
        if slot.abandoned or self.current is not result:
            raise LeaseLost("lease ended during handover")
        return result

    def touch(self, lease: Lease[H]) -> bool:
        """Holder activity: push the idle deadline out. ``False`` if not the live lease."""
        slot = self._match(lease)
        if slot is None or slot.phase != "live":
            return False
        now = self._clock.now()
        # Activity may run before a watchdog whose deadline has already passed.
        if now >= slot.deadline:
            self._begin_close(slot)
            return False
        slot.deadline = now + self._idle_timeout
        return True

    async def release(self, lease: Lease[H]) -> bool:
        """Close the lease's stream. ``False`` if stale; raises ``StreamCloseFailed``."""
        slot = self._match(lease)
        if slot is None:
            return False
        if slot.phase == "faulted" or not await asyncio.shield(self._begin_close(slot)):
            raise StreamCloseFailed("stream close failed")
        return True

    async def recover(self) -> bool:
        """Explicitly retry closing a faulted stream once. ``True`` when the slot is free."""
        slot = self._slot
        if slot is None or slot.phase != "faulted":
            return slot is None
        slot.closing = None
        return await asyncio.shield(self._begin_close(slot))

    async def aclose(self) -> bool:
        """Shutdown: abandon or close whatever holds the slot. ``True`` when free."""
        slot = self._slot
        if slot is not None:
            self._abandon(slot)
            if slot.opening is not None:
                await asyncio.shield(slot.opening)
            if slot.closing is not None:
                await asyncio.shield(slot.closing)
        return self._slot is None

    def _match(self, lease: Lease[H]) -> _Slot[H] | None:
        slot = self._slot
        # A broker restart can reuse every field, including the generation.
        if slot is None or slot.lease is not lease:
            return None
        return slot

    def _spawn[T](self, coro: Coroutine[Any, Any, T]) -> asyncio.Task[T]:
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    def _clear(self, slot: _Slot[H]) -> None:
        if self._slot is slot:
            self._slot = None

    def _abandon(self, slot: _Slot[H]) -> None:
        slot.abandoned = True
        if slot.phase == "live":
            self._begin_close(slot)

    async def _open(self, slot: _Slot[H]) -> Lease[H] | StreamLeaseError:
        try:
            handle = await self._open_stream(slot.camera_id)
        except (Exception, asyncio.CancelledError):  # noqa: BLE001 - any failure is handled conservatively
            log.warning("stream open failed for camera %s (generation %d)", slot.camera_id, slot.generation)
            self._clear(slot)
            return StreamOpenFailed("stream open failed")
        slot.lease = Lease(slot.owner, slot.camera_id, slot.generation, handle)
        if slot.abandoned:
            closed = await self._begin_close(slot)
            return LeaseLost("open abandoned") if closed else StreamCloseFailed("stream close failed")
        slot.phase = "live"
        slot.deadline = self._clock.now() + self._idle_timeout
        slot.watchdog = self._spawn(self._watch(slot))
        return slot.lease

    async def _watch(self, slot: _Slot[H]) -> None:
        while slot.phase == "live":
            remaining = slot.deadline - self._clock.now()
            if remaining <= 0:
                log.info("stream for camera %s idle; closing (generation %d)", slot.camera_id, slot.generation)
                self._begin_close(slot)
                return
            await self._clock.sleep(remaining)

    def _begin_close(self, slot: _Slot[H]) -> asyncio.Task[bool]:
        if slot.closing is None:
            slot.phase = "closing"
            if slot.watchdog is not None and slot.watchdog is not asyncio.current_task():
                slot.watchdog.cancel()
            slot.closing = self._spawn(self._close(slot))
        return slot.closing

    async def _close(self, slot: _Slot[H]) -> bool:
        assert slot.lease is not None
        try:
            await self._close_stream(slot.lease.handle)
        except (Exception, asyncio.CancelledError):  # noqa: BLE001 - any failure is handled conservatively
            slot.phase = "faulted"
            log.error("stream close failed for camera %s (generation %d); faulted until recover()", slot.camera_id, slot.generation)
            return False
        self._clear(slot)
        return True
