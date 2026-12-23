"""Camera wall scheduling and teardown with synthetic sources and fake codecs."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import AsyncGenerator, AsyncIterator, Sequence
from contextlib import aclosing

import pytest

from panel_gateway import camera_wall
from panel_gateway.wall_codec import FPS
from tests.harness import async_test

CAMERAS = tuple(f"camera.synthetic_{i}" for i in range(9))


class Feeds:
    def __init__(self) -> None:
        self.segments = {entity: asyncio.Queue[bytes | None]() for entity in CAMERAS}
        self.started = asyncio.Event()
        self.opened: set[str] = set()
        self.closed: set[str] = set()
        self.log: list[str] = []
        self.consumed: asyncio.Queue[bytes] = asyncio.Queue()

    async def source(self, entity: str) -> AsyncIterator[bytes]:
        self.opened.add(entity)
        self.log.append(entity)
        if self.opened == set(CAMERAS):
            self.started.set()
        try:
            yield b"codec\n"
            yield b"init"
            while True:
                segment = await self.segments[entity].get()
                if segment is None:
                    raise OSError("source failed")
                yield segment
                self.consumed.put_nowait(segment)  # decoder requested the next segment
        finally:
            self.closed.add(entity)

    def assert_stopped(self) -> None:
        assert self.closed == self.opened == set(CAMERAS)
        # async_test gives each test its own loop. No reader or watcher can remain.
        assert asyncio.all_tasks() == {asyncio.current_task()}


class Encoder:
    def __init__(self) -> None:
        self.outputs = 0
        self.closed = 0
        self.writer: int | None = None

    def encode(self, tiles: Sequence[bytes | None]) -> bytes:
        self.writer = threading.get_ident()
        self.outputs += 1
        return b"".join(tile or b"-" for tile in tiles)

    def close(self) -> None:
        if self.writer is not None:
            assert self.writer == threading.get_ident()
        self.closed += 1


@pytest.fixture
def encoder(monkeypatch: pytest.MonkeyPatch) -> Encoder:
    fake = Encoder()
    main_thread = threading.get_ident()

    def decode(init: bytes, segment: bytes) -> list[bytes]:
        assert init == b"init" and threading.get_ident() != main_thread
        return [segment]

    monkeypatch.setattr(camera_wall, "WallEncoder", lambda: fake)
    monkeypatch.setattr(camera_wall, "decode", decode)
    return fake


@pytest.mark.parametrize("entities", [CAMERAS[:-1], CAMERAS + ("other",), CAMERAS[:-1] + CAMERAS[:1]])
@async_test
async def test_only_nine_distinct_sources_can_open(entities: tuple[str, ...], encoder: Encoder) -> None:
    feeds = Feeds()
    with pytest.raises(ValueError):
        await anext(camera_wall.CameraWall(feeds.source).stream(entities))
    assert not feeds.opened and not encoder.outputs


def test_tile_plays_then_holds_last_frame_and_discards_stale_data() -> None:
    tile = camera_wall._Tile(frames=[b"a", b"b"], start=10)
    interval = 1 / FPS
    expires = tile.start + 2 * interval + camera_wall._HOLD
    assert tile.sample(tile.start) == b"a"
    assert tile.sample(tile.start + 1.5 * interval) == b"b"
    assert tile.sample(expires - interval / 2) == b"b"
    assert tile.sample(expires + interval / 2) is None
    assert tile.frames is None


@async_test
async def test_one_ready_tile_starts_wall_despite_failed_and_stalled_sources(encoder: Encoder) -> None:
    feeds = Feeds()
    feeds.segments[CAMERAS[1]].put_nowait(None)
    feeds.segments[CAMERAS[6]].put_nowait(b"a")
    wall = camera_wall.CameraWall(feeds.source)
    async with asyncio.timeout(3), aclosing(wall.stream(CAMERAS)) as stream:
        assert await anext(stream) == b"------a--"
        assert feeds.started.is_set() and feeds.closed == {CAMERAS[1]}
        assert await feeds.consumed.get() == b"a"
        # Readers keep up with bursty input while the display pauses between chunks.
        feeds.segments[CAMERAS[6]].put_nowait(b"b")
        feeds.segments[CAMERAS[6]].put_nowait(b"c")
        assert await feeds.consumed.get() == b"b"
        assert await feeds.consumed.get() == b"c"
        assert await anext(stream) == b"------c--"
    assert encoder.outputs == 2 and encoder.closed == 1
    assert encoder.writer != threading.get_ident()
    feeds.assert_stopped()


def viewer(wall: camera_wall.CameraWall) -> AsyncGenerator[bytes, None]:
    return wall.stream(CAMERAS)


@async_test
async def test_displays_share_one_wall_and_a_late_one_starts_with_the_head(encoder: Encoder) -> None:
    feeds = Feeds()
    wall = camera_wall.CameraWall(feeds.source)
    async with asyncio.timeout(3), aclosing(viewer(wall)) as first:
        feeds.segments[CAMERAS[0]].put_nowait(b"a")
        head = await anext(first)
        async with aclosing(viewer(wall)) as second:
            assert await anext(second) == head
            feeds.segments[CAMERAS[0]].put_nowait(b"b")
            assert (await anext(first))[1:] == (await anext(second))[1:] == b"-" * 8
            async with aclosing(viewer(wall)) as third:
                assert await anext(third) == head
        assert len(feeds.log) == len(CAMERAS) and not feeds.closed  # nobody else opened or closed a camera
        assert (await anext(first))[1:] == b"-" * 8
    assert encoder.closed == 1
    feeds.assert_stopped()


@async_test
async def test_the_first_display_can_leave_and_the_wall_reopens_after_the_last(encoder: Encoder) -> None:
    feeds = Feeds()
    wall = camera_wall.CameraWall(feeds.source)
    async with asyncio.timeout(3):
        first, second = viewer(wall), viewer(wall)
        feeds.segments[CAMERAS[0]].put_nowait(b"a")
        await anext(first)
        await anext(second)
        await first.aclose()
        assert not feeds.closed
        assert await anext(second)
        await second.aclose()
        feeds.assert_stopped()
        feeds.closed.clear()
        feeds.segments[CAMERAS[0]].put_nowait(b"b")
        async with aclosing(viewer(wall)) as again:
            assert await anext(again) == b"b--------"
    assert encoder.closed == 2 and len(feeds.log) == 2 * len(CAMERAS)
    feeds.assert_stopped()


@async_test
async def test_a_display_that_cannot_follow_is_dropped_alone(encoder: Encoder, monkeypatch: pytest.MonkeyPatch) -> None:
    assert 0 < camera_wall._BEHIND <= 30  # a queue of zero would never end
    monkeypatch.setattr(camera_wall, "_BEHIND", 2)
    feeds = Feeds()
    wall = camera_wall.CameraWall(feeds.source)
    async with asyncio.timeout(4), aclosing(viewer(wall)) as good, aclosing(viewer(wall)) as slow:
        feeds.segments[CAMERAS[0]].put_nowait(b"a")
        await anext(good)
        await anext(slow)
        for _ in range(4):
            await anext(good)
        with pytest.raises(StopAsyncIteration):
            await anext(slow)
        assert await anext(good) and not feeds.closed
    feeds.assert_stopped()


@async_test
async def test_a_camera_that_dropped_out_returns_to_the_open_wall(encoder: Encoder, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(camera_wall, "_RETRY", (0.01, 0.05))
    feeds = Feeds()
    wall = camera_wall.CameraWall(feeds.source)
    async with asyncio.timeout(4), aclosing(viewer(wall)) as stream:
        feeds.segments[CAMERAS[0]].put_nowait(b"a")
        assert (await anext(stream))[:1] == b"a"
        for _ in range(3):
            feeds.segments[CAMERAS[4]].put_nowait(None)
        feeds.segments[CAMERAS[4]].put_nowait(b"x")
        while (await anext(stream))[4:5] != b"x":
            pass
        assert feeds.log.count(CAMERAS[4]) == 4 and feeds.log.count(CAMERAS[0]) == 1
    assert encoder.closed == 1
    feeds.assert_stopped()


@async_test
async def test_lost_feeds_wait_longer_each_time_and_start_over_after_a_steady_run(monkeypatch: pytest.MonkeyPatch) -> None:
    clock, waits, runs = [0.0], list[float](), iter([0, 0, 0, 0, 0, 0, 90, 0])
    real = asyncio.sleep

    class Loop:
        def time(self) -> float:
            return clock[0]

    async def sleep(seconds: float) -> None:
        waits.append(seconds)
        await real(0)

    async def source(entity: str) -> AsyncIterator[bytes]:
        lasted = next(runs, None)
        if lasted is None:
            await real(3600)
        clock[0] += lasted or 0
        raise OSError
        yield b""

    monkeypatch.setattr("panel_gateway.camera_wall.asyncio.get_running_loop", Loop)
    monkeypatch.setattr("panel_gateway.camera_wall.asyncio.sleep", sleep)
    tile, ready = camera_wall._Tile(), asyncio.Event()
    task = asyncio.create_task(camera_wall.CameraWall(source)._read(CAMERAS[0], tile, ready))
    while len(waits) < 8:
        await real(0)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert waits == [5, 10, 20, 40, 60, 60, 5, 10] and tile.tried and ready.is_set()


@async_test
async def test_a_wall_without_any_picture_ends_for_everyone_and_closes_its_encoder(
    encoder: Encoder, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(camera_wall, "_HOLD", 0.0)
    monkeypatch.setattr(camera_wall, "_SILENT", 0.3)
    feeds = Feeds()
    wall = camera_wall.CameraWall(feeds.source)
    async with asyncio.timeout(3), aclosing(viewer(wall)) as first, aclosing(viewer(wall)) as second:
        feeds.segments[CAMERAS[0]].put_nowait(b"a")
        assert await anext(first) == await anext(second) == b"a--------"
        for stream in (first, second):
            async for _ in stream:
                pass
    assert encoder.closed == 1 and len(feeds.log) == len(CAMERAS)
    feeds.assert_stopped()


@async_test
async def test_no_signal_ends_without_waiting_for_startup_deadline(encoder: Encoder) -> None:
    feeds = Feeds()
    for queue in feeds.segments.values():
        queue.put_nowait(None)
    async with asyncio.timeout(2):
        with pytest.raises(StopAsyncIteration):
            await anext(camera_wall.CameraWall(feeds.source).stream(CAMERAS))
    assert encoder.outputs == 0
    feeds.assert_stopped()


@async_test
async def test_cancel_during_startup_closes_every_blocked_reader(encoder: Encoder) -> None:
    feeds = Feeds()
    wall = camera_wall.CameraWall(feeds.source)
    async with asyncio.timeout(2), aclosing(wall.stream(CAMERAS)) as stream:
        async def first() -> bytes:
            return await anext(stream)

        pending = asyncio.create_task(first())
        await feeds.started.wait()
        pending.cancel()
        with pytest.raises(asyncio.CancelledError):
            await pending
    assert not encoder.outputs
    feeds.assert_stopped()
