"""Camera wall scheduling and teardown with synthetic sources and fake codecs."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import AsyncIterator, Sequence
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
        self.consumed: asyncio.Queue[bytes] = asyncio.Queue()

    async def source(self, entity: str) -> AsyncIterator[bytes]:
        self.opened.add(entity)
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
