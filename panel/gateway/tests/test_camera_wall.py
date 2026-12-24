"""Camera wall scheduling and teardown with synthetic sources and fake codecs."""

from __future__ import annotations

import asyncio
import gc
import threading
import weakref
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

    async def source(self, entity: str) -> AsyncGenerator[bytes]:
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

    class Decoder:
        """Each piece is one picture, a second after the one before."""

        def __init__(self, init: bytes, skip: float) -> None:
            assert (init, skip) == (b"init", 0.0)
            self.count = 0

        def decode(self, piece: bytes) -> list[tuple[float, bytes]]:
            assert threading.get_ident() != main_thread
            self.count += 1
            return [(100.0 + self.count, piece)]

    monkeypatch.setattr(camera_wall, "WallEncoder", lambda: fake)
    monkeypatch.setattr(camera_wall, "TileDecoder", Decoder)
    return fake


@pytest.mark.parametrize("entities", [CAMERAS[:-1], CAMERAS + ("other",), CAMERAS[:-1] + CAMERAS[:1]])
@async_test
async def test_only_nine_distinct_sources_can_open(entities: tuple[str, ...], encoder: Encoder) -> None:
    feeds = Feeds()
    with pytest.raises(ValueError):
        await anext(camera_wall.CameraWall(feeds.source).stream(entities))
    assert not feeds.opened and not encoder.outputs


STEP = 0.2  # between two pictures of a made-up piece, which has a second of them


def piece(name: str, at: float, count: int = 5) -> list[tuple[float, bytes]]:
    return [(at + index * STEP, f"{name}{index}".encode()) for index in range(count)]


def test_tile_plays_at_its_own_speed_then_holds_the_last_picture_and_marks_a_lost_signal() -> None:
    tile = camera_wall._Tile()
    assert tile.sample(10) is None
    tile.add(piece("a", 700, 2), 10, fresh=True)
    expires = 10 + STEP + 1 / FPS + camera_wall._HOLD
    assert [tile.sample(10 + at) for at in (0, 0.9 * STEP, 1.1 * STEP, 1)] == [b"a0", b"a0", b"a1", b"a1"]
    assert tile.sample(expires - STEP / 2) == b"a1"
    assert tile.sample(expires + STEP / 2) is None and not tile.frames


def test_a_piece_follows_the_one_before_and_a_late_one_makes_room_for_the_next() -> None:
    tile = camera_wall._Tile()
    tile.add(piece("a", 700), 10, fresh=True)
    tile.add(piece("b", 701), 10.7, fresh=False)  # early: it waits until it is due
    assert [tile.sample(at) for at in (10.75, 10.95, 11.05)] == [b"a3", b"a4", b"b0"]
    tile.add(piece("c", 702), 12.5, fresh=False)  # half a second late: shown at once
    assert tile.sample(12.45) == b"b4" and tile.sample(12.51) == b"c0"
    tile.add(piece("d", 703), 13.5, fresh=False)  # as late as the one before, and nothing is missing
    assert [tile.sample(at) for at in (13.45, 13.55)] == [b"c4", b"d0"]


def test_a_camera_that_has_fallen_behind_or_starts_again_shows_its_newest_piece() -> None:
    tile = camera_wall._Tile()
    for index in range(10):  # the parts since the last keyframe come at once
        tile.add(piece(f"p{index}", 700 + index), 10 + index * 0.01, fresh=not index)
        assert tile.sample(10.09) is not None
    assert tile.sample(10.1) in (b"p80", b"p90") and tile.frames[-1][0] + tile.shift - 10.1 < 2 * camera_wall._SPARE
    tile.add(piece("new", 3), 11, fresh=True)  # its clock starts anywhere
    assert tile.sample(11) == b"new0"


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
async def test_a_camera_that_is_still_opening_shows_its_still_and_a_lost_one_its_mark(
    encoder: Encoder, monkeypatch: pytest.MonkeyPatch,
) -> None:
    feeds, asked = Feeds(), []

    async def still(entity: str) -> bytes:
        asked.append(entity)
        if entity == CAMERAS[2]:
            raise OSError("no still")
        return entity[-1].encode()

    monkeypatch.setattr(camera_wall, "still_tile", lambda data: data)
    monkeypatch.setattr(camera_wall, "_OPENS", 0.6)
    feeds.segments[CAMERAS[1]].put_nowait(None)
    wall = camera_wall.CameraWall(feeds.source, lambda entity: entity != CAMERAS[8], still)
    async with asyncio.timeout(5), aclosing(wall.stream(CAMERAS)) as stream:
        first = asyncio.create_task(anext(stream))
        while len(asked) < 8 or CAMERAS[1] not in feeds.closed:
            await asyncio.sleep(0.01)
        assert not first.done()  # stills alone do not start the wall: the display has them already
        feeds.segments[CAMERAS[6]].put_nowait(b"a")
        assert await first == b"0--345a7-"
        feeds.segments[CAMERAS[0]].put_nowait(b"b")
        while (tiles := await anext(stream)) != b"b--345a7-":
            assert tiles == b"0--345a7-"
        while (tiles := await anext(stream)) != b"b-----a--":
            assert tiles.startswith(b"b--") and tiles[6:7] == b"a"
    assert sorted(asked) == sorted(set(CAMERAS) - {CAMERAS[8]})
    assert feeds.closed == feeds.opened and asyncio.all_tasks() == {asyncio.current_task()}


@async_test
async def test_a_still_that_comes_after_the_live_picture_is_not_shown(encoder: Encoder, monkeypatch: pytest.MonkeyPatch) -> None:
    feeds, late = Feeds(), asyncio.Event()

    async def still(entity: str) -> bytes:
        await late.wait()
        return entity[-1].encode()

    monkeypatch.setattr(camera_wall, "still_tile", lambda data: data)
    monkeypatch.setattr(camera_wall, "_HOLD", 0.0)
    feeds.segments[CAMERAS[0]].put_nowait(b"a")
    async with asyncio.timeout(5), aclosing(camera_wall.CameraWall(feeds.source, still=still).stream(CAMERAS)) as stream:
        while await anext(stream) != b"-" * 9:  # the camera has played, and then its pictures ran out
            pass
        late.set()
        while (tiles := await anext(stream)) != b"-12345678":
            assert tiles[:1] == b"-"
        for _ in range(3):
            assert await anext(stream) == b"-12345678"


@pytest.mark.parametrize("left", ["playing", "opening", "by itself"])
@async_test
async def test_a_wall_that_is_over_leaves_nothing_to_the_garbage_collector(left: str, monkeypatch: pytest.MonkeyPatch) -> None:
    # Nine decoders hold about 100 MiB in a handful of objects. The collector counts only the objects, so it comes late.
    made: list[weakref.ref[object]] = []

    class Codec:
        def __init__(self, *_: object) -> None:
            made.append(weakref.ref(self))

        def decode(self, piece: bytes) -> list[tuple[float, bytes]]:
            return [(100.0, piece)] if left != "opening" else []

        def encode(self, tiles: Sequence[bytes | None]) -> bytes:
            return b"".join(tile or b"-" for tile in tiles)

        def close(self) -> None:
            pass

    monkeypatch.setattr(camera_wall, "TileDecoder", Codec)
    monkeypatch.setattr(camera_wall, "WallEncoder", Codec)
    if left == "by itself":
        monkeypatch.setattr(camera_wall, "_HOLD", 0.0)
        monkeypatch.setattr(camera_wall, "_SILENT", 0.05)

    async def open_and_leave(wall: camera_wall.CameraWall, feeds: Feeds) -> None:
        for queue in feeds.segments.values():
            queue.put_nowait(b"a")
        async with aclosing(wall.stream(CAMERAS)) as stream:
            if left == "opening":
                first = asyncio.create_task(anext(stream, None))
                while feeds.consumed.qsize() < len(CAMERAS):
                    await asyncio.sleep(0.01)
                first.cancel()
                await asyncio.wait({first})
                return
            async for tiles in stream:
                if left == "playing" and tiles == b"a" * 9:
                    return

    feeds = Feeds()
    wall = camera_wall.CameraWall(feeds.source)
    gc.collect()
    gc.disable()
    try:
        async with asyncio.timeout(20):
            for opening in range(1, 13):
                feeds.consumed = asyncio.Queue()
                await open_and_leave(wall, feeds)
                for worker in (camera_wall._DECODE, camera_wall._ENCODE):  # each lets go of its last job
                    await asyncio.get_running_loop().run_in_executor(worker, int)
                assert len(made) == opening * (9 + (left != "opening"))
                assert not [ref for ref in made if ref() is not None], f"after opening {opening}"
    finally:
        gc.enable()


@async_test
async def test_a_failed_camera_frees_its_decoder_before_the_wait_for_the_next_attempt(
    encoder: Encoder, monkeypatch: pytest.MonkeyPatch,
) -> None:
    made: list[weakref.ref[object]] = []

    class Decoder:
        def __init__(self, *_: object) -> None:
            made.append(weakref.ref(self))

        def decode(self, piece: bytes) -> list[tuple[float, bytes]]:
            return [(100.0, piece)]

    monkeypatch.setattr(camera_wall, "TileDecoder", Decoder)
    monkeypatch.setattr(camera_wall, "_RETRY", (60.0,))
    feeds = Feeds()
    async with asyncio.timeout(5), aclosing(camera_wall.CameraWall(feeds.source).stream(CAMERAS)) as stream:
        for queue in feeds.segments.values():
            queue.put_nowait(b"a")
        while await anext(stream) != b"a" * 9:
            pass
        assert len(made) == 9 and all(ref() is not None for ref in made)
        feeds.segments[CAMERAS[0]].put_nowait(None)
        while CAMERAS[0] not in feeds.closed:
            await anext(stream)
        await asyncio.get_running_loop().run_in_executor(camera_wall._DECODE, int)  # the worker lets go of its last job
        # The failed camera waits a minute. Only the eight that still play have a decoder.
        assert len(made) == 9 and sum(ref() is not None for ref in made) == 8


@async_test
async def test_the_old_start_of_a_stream_neither_starts_the_wall_nor_shows(encoder: Encoder, monkeypatch: pytest.MonkeyPatch) -> None:
    feeds, asked, told = Feeds(), [], asyncio.Event()

    class Late:
        """The gateway's reader says once the init segment is out how much of what follows is old."""

        def __init__(self, entity: str) -> None:
            self.items, self.skip = feeds.source(entity), 0.0

        def __aiter__(self) -> Late:
            return self

        async def __anext__(self) -> bytes:
            item = await anext(self.items)
            self.skip = 7.5 if item == b"init" else self.skip
            return item

        async def aclose(self) -> None:
            await self.items.aclose()

    class Decoder:
        def __init__(self, init: bytes, skip: float) -> None:
            asked.append(skip)

        def decode(self, piece: bytes) -> list[tuple[float, bytes]]:
            return [] if piece == b"old" else [(107.5, piece)]

    monkeypatch.setattr(camera_wall, "TileDecoder", Decoder)
    add = camera_wall._Tile.add

    def heard(tile: camera_wall._Tile, frames: list[tuple[float, bytes]], now: float, *, fresh: bool) -> None:
        assert fresh
        add(tile, frames, now, fresh=fresh)
        told.set()

    monkeypatch.setattr(camera_wall._Tile, "add", heard)
    async with asyncio.timeout(3), aclosing(camera_wall.CameraWall(Late).stream(CAMERAS)) as stream:
        first = asyncio.create_task(anext(stream))
        feeds.segments[CAMERAS[4]].put_nowait(b"old")
        await told.wait()
        await asyncio.sleep(0.05)
        assert not first.done() and not encoder.outputs
        feeds.segments[CAMERAS[4]].put_nowait(b"n")
        assert await first == b"----n----"
    assert asked == [7.5] * 9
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


@pytest.mark.parametrize("off", [1, 8, 9])
@async_test
async def test_cameras_that_home_assistant_reports_off_leave_the_others_playing(encoder: Encoder, off: int) -> None:
    feeds, gone = Feeds(), set(CAMERAS[:off])
    for entity in CAMERAS[off:]:
        feeds.segments[entity].put_nowait(b"a")
    wall = camera_wall.CameraWall(feeds.source, lambda entity: entity not in gone)
    async with asyncio.timeout(4), aclosing(viewer(wall)) as stream:
        if off == 9:  # nothing to wait for
            with pytest.raises(StopAsyncIteration):
                await anext(stream)
        else:
            while await anext(stream) != b"-" * off + b"a" * (9 - off):
                pass
    assert feeds.opened == feeds.closed == set(CAMERAS[off:]), "nobody asks for a camera that is off"
    assert asyncio.all_tasks() == {asyncio.current_task()} and encoder.closed == (off < 9)


@async_test
async def test_a_camera_that_is_reported_again_plays_at_once_and_the_others_never_stop(
    encoder: Encoder, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(camera_wall, "_LOOK", 0.01)
    monkeypatch.setattr(camera_wall, "_RETRY", (60.0,))  # the wait of a retry must not count
    monkeypatch.setattr(camera_wall, "_HOLD", 60.0)
    feeds, gone = Feeds(), set[str]()
    wall = camera_wall.CameraWall(feeds.source, lambda entity: entity not in gone)

    async def shows(stream: AsyncGenerator[bytes, None], tile: bytes) -> None:
        while (picture := await anext(stream))[4:5] != tile:
            assert picture[:1] == b"a"

    async with asyncio.timeout(4), aclosing(viewer(wall)) as stream:
        feeds.segments[CAMERAS[0]].put_nowait(b"a")
        while (await anext(stream))[:1] != b"a":
            pass
        for picture in (b"x", b"y"):
            feeds.segments[CAMERAS[4]].put_nowait(picture)
            await shows(stream, picture)
            if picture == b"y":
                feeds.segments[CAMERAS[4]].put_nowait(None)  # this time its stream breaks before the report
            gone.add(CAMERAS[4])
            await shows(stream, b"-")
            assert CAMERAS[4] in feeds.closed
            gone.clear()
        feeds.segments[CAMERAS[4]].put_nowait(b"z")
        await shows(stream, b"z")
    assert feeds.log.count(CAMERAS[4]) == 3 and len(feeds.log) == len(CAMERAS) + 2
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
    assert waits == [5, 10, 20, 30, 30, 30, 5, 10] and tile.tried and ready.is_set()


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
