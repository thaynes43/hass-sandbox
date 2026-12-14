"""OP1200: one camera stream at a time, bound to its holder, closed on leave or idle.

The source is a synthetic in-process fake; no URL, credential, process or socket.
It asserts on every open that no other handle is live, so a second live stream
fails the test where it happens. Time is the fake clock; nothing sleeps.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

import pytest

from panel_gateway.stream_lease import (
    Lease,
    LeaseLost,
    Phase,
    StreamBroker,
    StreamBusy,
    StreamCloseFailed,
    StreamFaulted,
    StreamOpenFailed,
    UnknownCamera,
)
from tests.fakes import FakeClock, settle
from tests.harness import async_test

CAMERAS = ("front_door", "driveway")


@dataclass(frozen=True)
class Handle:
    camera_id: str
    serial: int


class FakeSource:
    def __init__(self) -> None:
        self.opens: list[str] = []
        self.closes: list[Handle] = []
        self.live: set[Handle] = set()
        self.hold_open = False
        self.hold_close = False
        self.fail_open = False
        self.fail_close = 0
        self.gates: list[asyncio.Future[None]] = []

    async def _gate(self) -> None:
        gate: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self.gates.append(gate)
        await gate

    def release_gates(self) -> None:
        for gate in self.gates:
            if not gate.done():
                gate.set_result(None)
        self.gates.clear()

    async def open(self, camera_id: str) -> Handle:
        self.opens.append(camera_id)
        if self.hold_open:
            await self._gate()
        if self.fail_open:
            raise RuntimeError("synthetic open failure")
        assert not self.live, "second live stream"
        handle = Handle(camera_id, len(self.opens))
        self.live.add(handle)
        return handle

    async def close(self, handle: Handle) -> None:
        self.closes.append(handle)
        if self.hold_close:
            await self._gate()
        if self.fail_close:
            self.fail_close -= 1
            raise RuntimeError("synthetic close failure")
        self.live.discard(handle)


def make(idle: float = 60.0) -> tuple[StreamBroker[Handle], FakeSource, FakeClock]:
    clock = FakeClock()
    source = FakeSource()
    return StreamBroker(CAMERAS, source.open, source.close, clock, idle_timeout=idle), source, clock


def phase(broker: StreamBroker[Handle]) -> Phase:
    """Read the phase afresh so mypy does not narrow it across awaits."""
    return broker.phase


def spawn(broker: StreamBroker[Handle], owner: str, camera: str = "front_door") -> asyncio.Task[Lease[Handle]]:
    return asyncio.ensure_future(broker.acquire(owner, camera))


@async_test
async def test_acquire_and_release_one_stream() -> None:
    broker, source, _ = make()
    lease = await broker.acquire("session-a", "front_door")
    assert (lease.owner, lease.camera_id, lease.generation) == ("session-a", "front_door", 1)
    assert lease.handle in source.live and broker.current is lease and phase(broker) == "live"
    assert await broker.release(lease) is True
    assert phase(broker) == "idle" and broker.current is None and not source.live
    second = await broker.acquire("session-b", "driveway")
    assert second.generation == 2 and source.opens == ["front_door", "driveway"]


def test_only_allowlisted_opaque_ids() -> None:
    for bad in ("rtsp://cam.local/live", "user:secret@cam", "cam/1", "", "a" * 65):
        with pytest.raises(ValueError):
            StreamBroker([bad], FakeSource().open, FakeSource().close, FakeClock())
    with pytest.raises(ValueError):
        StreamBroker(CAMERAS, FakeSource().open, FakeSource().close, FakeClock(), idle_timeout=0)


@async_test
async def test_unknown_camera_and_bad_owner_never_reach_the_source() -> None:
    broker, source, _ = make()
    for camera in ("back_yard", "rtsp://user:secret@cam/live"):
        with pytest.raises(UnknownCamera):
            await broker.acquire("session-a", camera)
    with pytest.raises(ValueError):
        await broker.acquire("https://evil", "front_door")
    assert source.opens == [] and phase(broker) == "idle"


@async_test
async def test_concurrent_acquire_is_rejected_while_opening_and_live() -> None:
    broker, source, _ = make()
    source.hold_open = True
    first = spawn(broker, "session-a")
    await settle()
    assert phase(broker) == "opening"
    for owner, camera in (("session-b", "driveway"), ("session-a", "front_door")):
        with pytest.raises(StreamBusy):
            await broker.acquire(owner, camera)
    source.release_gates()
    lease = await first
    with pytest.raises(StreamBusy):
        await broker.acquire("session-b", "driveway")
    assert source.opens == ["front_door"] and broker.current is lease


@async_test
async def test_idle_timeout_is_extended_by_holder_activity() -> None:
    broker, source, clock = make()
    lease = await broker.acquire("session-a", "front_door")
    await clock.advance(30)
    assert broker.touch(lease) is True
    await clock.advance(59.9)
    assert phase(broker) == "live" and source.closes == []
    await clock.advance(0.1)
    assert phase(broker) == "idle" and source.closes == [lease.handle] and not source.live
    assert broker.touch(lease) is False


@async_test
async def test_stale_release_and_touch_do_not_affect_new_holder() -> None:
    broker, source, clock = make()
    old = await broker.acquire("session-a", "front_door")
    await clock.advance(60)  # idle expiry closes the old lease
    new = await broker.acquire("session-b", "front_door")
    assert old.generation != new.generation
    await clock.advance(50)
    assert broker.touch(old) is False  # does not extend the new holder
    assert await broker.release(old) is False
    forged = Lease("session-b", "front_door", old.generation, new.handle)
    assert broker.touch(forged) is False and await broker.release(forged) is False
    assert broker.current is new and source.closes == [old.handle]
    await clock.advance(10)
    assert phase(broker) == "idle" and source.closes == [old.handle, new.handle]


@async_test
async def test_same_owner_reacquire_gets_fresh_generation() -> None:
    broker, _, _ = make()
    first = await broker.acquire("session-a", "front_door")
    await broker.release(first)
    second = await broker.acquire("session-a", "front_door")
    assert await broker.release(first) is False and broker.current is second


@async_test
async def test_cancel_during_open_holds_slot_then_closes_the_handle() -> None:
    broker, source, _ = make()
    source.hold_open = True
    task = spawn(broker, "session-a")
    await settle()
    task.cancel()
    await settle()
    assert task.cancelled() and phase(broker) == "opening"
    with pytest.raises(StreamBusy):  # still occupied: the source may yet produce a handle
        await broker.acquire("session-b", "driveway")
    source.release_gates()
    await settle()
    assert phase(broker) == "idle" and len(source.closes) == 1 and not source.live
    source.hold_open = False
    await broker.acquire("session-b", "driveway")


@async_test
async def test_cancel_after_open_completes_but_before_handover_closes_the_handle() -> None:
    broker, source, _ = make()
    source.hold_open = True
    task = spawn(broker, "session-a")
    await settle()
    source.release_gates()
    # Give the gated opener its next event-loop turn, before acquire resumes.
    await asyncio.sleep(0)
    assert phase(broker) == "live"
    assert not task.done()
    task.cancel()
    await settle()
    assert task.cancelled() and phase(broker) == "idle" and len(source.closes) == 1 and not source.live


@async_test
async def test_open_failure_frees_slot_without_retry() -> None:
    broker, source, _ = make()
    source.fail_open = True
    with pytest.raises(StreamOpenFailed):
        await broker.acquire("session-a", "front_door")
    assert phase(broker) == "idle" and source.opens == ["front_door"]
    source.fail_open = False
    await broker.acquire("session-a", "front_door")


@async_test
async def test_close_failure_faults_until_explicit_recover() -> None:
    broker, source, _ = make()
    lease = await broker.acquire("session-a", "front_door")
    source.fail_close = 2
    with pytest.raises(StreamCloseFailed):
        await broker.release(lease)
    assert phase(broker) == "faulted" and lease.handle in source.live
    with pytest.raises(StreamFaulted):
        await broker.acquire("session-b", "driveway")
    with pytest.raises(StreamCloseFailed):
        await broker.release(lease)  # does not silently retry
    assert broker.touch(lease) is False and len(source.closes) == 1 and source.opens == ["front_door"]
    assert await broker.recover() is False and phase(broker) == "faulted"
    assert await broker.recover() is True and phase(broker) == "idle" and not source.live
    assert len(source.closes) == 3
    await broker.acquire("session-b", "driveway")


@async_test
async def test_idle_close_failure_faults() -> None:
    broker, source, clock = make()
    await broker.acquire("session-a", "front_door")
    source.fail_close = 1
    await clock.advance(60)
    assert phase(broker) == "faulted" and len(source.live) == 1
    with pytest.raises(StreamFaulted):
        await broker.acquire("session-b", "front_door")


@async_test
async def test_abandoned_open_whose_close_fails_faults() -> None:
    broker, source, _ = make()
    source.hold_open = True
    source.fail_close = 1
    task = spawn(broker, "session-a")
    await settle()
    task.cancel()
    source.release_gates()
    await settle()
    assert phase(broker) == "faulted" and len(source.live) == 1
    assert await broker.recover() is True and not source.live


@async_test
async def test_cancelled_release_still_finishes_the_close() -> None:
    broker, source, clock = make()
    lease = await broker.acquire("session-a", "front_door")
    source.hold_close = True
    releasing = asyncio.ensure_future(broker.release(lease))
    await settle()
    releasing.cancel()
    await settle()
    assert phase(broker) == "closing"
    with pytest.raises(StreamBusy):
        await broker.acquire("session-b", "driveway")
    await clock.advance(120)  # the idle watchdog does not race a second close
    source.release_gates()
    await settle()
    assert phase(broker) == "idle" and source.closes == [lease.handle] and not source.live


@async_test
async def test_release_during_idle_close_joins_the_same_close() -> None:
    broker, source, clock = make()
    lease = await broker.acquire("session-a", "front_door")
    source.hold_close = True
    await clock.advance(60)
    assert phase(broker) == "closing"
    releasing = asyncio.ensure_future(broker.release(lease))
    await settle()
    source.release_gates()
    assert await releasing is True
    assert source.closes == [lease.handle] and phase(broker) == "idle"


@async_test
async def test_aclose_closes_live_and_abandons_opening() -> None:
    broker, source, _ = make()
    await broker.acquire("session-a", "front_door")
    assert await broker.aclose() is True and not source.live
    source.hold_open = True
    task = spawn(broker, "session-b")
    await settle()
    closing = asyncio.ensure_future(broker.aclose())
    await settle()
    source.release_gates()
    assert await closing is True and not source.live
    with pytest.raises(LeaseLost):
        await task


@async_test
async def test_lease_from_another_broker_cannot_release_or_extend() -> None:
    first, _, _ = make()
    second, _, _ = make()
    original = await first.acquire("display", "front_door")
    live = await second.acquire("display", "front_door")
    assert not second.touch(original)
    assert not await second.release(original)
    assert second.current is live
    assert await second.release(live)
    assert await first.release(original)


@pytest.mark.parametrize("timeout", [float("nan"), float("inf")])
def test_deadline_must_be_finite(timeout: float) -> None:
    with pytest.raises(ValueError):
        make(idle=timeout)


@async_test
async def test_touch_at_expiry_cannot_beat_waiting_watchdog() -> None:
    broker, source, clock = make()
    live = await broker.acquire("display", "driveway")
    clock._now = 60.0  # Advance time without yielding to the overdue watchdog.
    assert not broker.touch(live)
    assert broker.current is None
    await settle()
    assert source.closes == [live.handle] and broker.phase == "idle"
