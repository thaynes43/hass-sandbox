"""On-demand CCTV: one composite for every open wall, and one video decoder on each display."""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from panel_gateway.wall_codec import FPS, TileDecoder, WallEncoder, still_tile

# Do not run codec operations on the gateway event loop. Run at most one decode
# and one encode, even across a quick disconnect and reopen. A cancelled worker
# can finish its current piece, but never fetches the next one.
_DECODE = ThreadPoolExecutor(max_workers=1, thread_name_prefix="wall-decode")
_ENCODE = ThreadPoolExecutor(max_workers=1, thread_name_prefix="wall-encode")
_FIRST_FRAME = 35.0
_HOLD = 2.0
# How long before it is due a piece may arrive. It grows with a late piece, so that the next
# late one is not seen, and a camera that has fallen further behind jumps to its newest one.
_SPARE = 1.0
_SILENT = 5.0  # no picture from any camera for this long ends the wall
_COUNT = 9
# Home Assistant needs up to seven seconds for a camera that nobody has watched. For this long its tile
# shows a still. After that, or once an attempt has failed, it gets the mark of a lost camera.
_OPENS = 10.0
# A wall stays open for as long as somebody leaves it on, so a camera that drops out
# (its stream restarts, the recorder is updated) has to come back without a new wall.
_RETRY = (5.0, 10.0, 20.0, 30.0)
_LOOK = 1.0  # how often a tile compares itself with what Home Assistant reports of its camera
_STEADY = 60.0  # a feed that ran this long starts over with the shortest wait
_BEHIND = 15  # chunks, about a second each, that one display may lag before it is dropped


@dataclass(slots=True)
class _Tile:
    """One camera's next pictures, each with its time on the camera's clock."""

    frames: deque[tuple[float, bytes]] = field(default_factory=deque)
    shift: float = 0  # from the camera's clock to ours
    tried: bool = False  # one attempt has ended
    still: bytes | None = None  # until the first live picture
    live: bool = False  # it has come: a still that arrives later is older than what was shown

    def add(self, frames: list[tuple[float, bytes]], now: float, *, fresh: bool) -> None:
        """Pictures play at their own speed: the first of a piece follows the last of the one before."""
        if not frames:
            return
        self.still, self.live = None, True
        if fresh:
            self.frames.clear()
        if fresh or not 0 <= frames[0][0] + self.shift - now <= _SPARE:
            self.shift = now - frames[0][0]
        self.frames.extend(frames)

    def sample(self, now: float) -> bytes | None:
        now -= self.shift
        while len(self.frames) > 1 and self.frames[1][0] <= now:
            self.frames.popleft()
        # Briefly hold the last picture, then mark a lost signal.
        if len(self.frames) == 1 and now >= self.frames[0][0] + 1 / FPS + _HOLD:
            self.frames.clear()
        return self.frames[0][1] if self.frames else None if self.tried else self.still


@dataclass(slots=True, eq=False)
class _Show:
    """One running composite and a bounded queue for each display that watches it."""

    entities: tuple[str, ...]
    head: bytes = b""  # codec line and init segment: what a display needs before any fragment
    over: bool = False
    viewers: set[asyncio.Queue[bytes | None]] = field(default_factory=set)
    task: asyncio.Task[None] | None = None

    def send(self, data: bytes) -> None:
        self.head = self.head or data
        for viewer in list(self.viewers):
            if viewer.full():
                self._drop(viewer)  # a display that cannot follow never holds up the others
            else:
                viewer.put_nowait(data)

    def done(self, task: asyncio.Task[None]) -> None:
        """A cancelled task keeps its frames, and with them nine decoders and the encoder. If the show kept the task in
        turn, only the garbage collector could free the two, and it does not see the 100 MiB behind these few objects."""
        if not task.cancelled():
            task.exception()
        self.task = None

    def end(self) -> None:
        self.over = True
        for viewer in list(self.viewers):
            self._drop(viewer)

    def _drop(self, viewer: asyncio.Queue[bytes | None]) -> None:
        self.viewers.discard(viewer)
        while not viewer.empty():
            viewer.get_nowait()
        viewer.put_nowait(None)


class CameraWall:
    """Only the HTTP layer supplies identities, in the exact order of the Home grid."""

    def __init__(
        self, source: Callable[[str], AsyncIterator[bytes]], online: Callable[[str], bool] = lambda _: True,
        still: Callable[[str], Awaitable[bytes]] | None = None,
    ) -> None:
        self._source = source
        self._online = online
        self._still = still
        self._show: _Show | None = None

    async def _open(self, entity: str, tile: _Tile) -> None:
        """A camera that is only still opening shows its last still, as it does on the display until the wall starts."""
        assert self._still is not None
        try:
            async with asyncio.timeout(_OPENS):
                still = await asyncio.get_running_loop().run_in_executor(_DECODE, still_tile, await self._still(entity))
                if not tile.live:
                    tile.still = still
                await asyncio.Event().wait()
        except Exception:  # noqa: BLE001, S110 - without a still the tile keeps its mark
            pass
        finally:
            tile.still = None

    async def _tend(self, entity: str, tile: _Tile, ready: asyncio.Event) -> None:
        """Read a camera only while it is reported. One that is back starts at once, without the wait of a retry."""
        while True:
            while not self._online(entity):
                tile.tried = True
                ready.set()
                await asyncio.sleep(_LOOK)
            reader = asyncio.create_task(self._read(entity, tile, ready))
            try:
                while self._online(entity):
                    await asyncio.sleep(_LOOK)
            finally:
                reader.cancel()
                await asyncio.wait({reader})
            tile.frames.clear()

    async def _read(self, entity: str, tile: _Tile, ready: asyncio.Event) -> None:
        loop = asyncio.get_running_loop()
        failures = 0
        while True:
            stream = decoder = None
            began = loop.time()
            try:
                stream = self._source(entity)
                await anext(stream)  # codec header, validated upstream
                init = await anext(stream)
                decoder, fresh = TileDecoder(init, getattr(stream, "skip", 0.0)), True
                async for piece in stream:
                    frames = await loop.run_in_executor(_DECODE, decoder.decode, piece)
                    tile.add(frames, loop.time(), fresh=fresh)
                    fresh = fresh and not frames
                    ready.set()
                    del frames, piece
            except Exception:  # noqa: BLE001, S110 - never expose a source error through the stream
                pass
            finally:
                decoder = None  # a retry can wait for half a minute, and a decoder holds many large pictures
                close = getattr(stream, "aclose", None)
                if close is not None:
                    await close()
            tile.tried = True
            ready.set()
            failures = 0 if loop.time() - began >= _STEADY else failures
            await asyncio.sleep(_RETRY[min(failures, len(_RETRY) - 1)])
            failures += 1

    async def stream(self, entities: tuple[str, ...]) -> AsyncGenerator[bytes, None]:
        """One display's view of the wall. The first opens the cameras, the last closes them."""
        if len(entities) != _COUNT or len(set(entities)) != _COUNT:
            raise ValueError("expected nine distinct cameras")
        show = self._show
        if show is None or show.over or show.entities != entities:
            show = self._show = _Show(entities)
            show.task = asyncio.create_task(self._run(show))
            show.task.add_done_callback(show.done)
        viewer: asyncio.Queue[bytes | None] = asyncio.Queue(_BEHIND)
        show.viewers.add(viewer)
        try:
            if show.head:
                yield show.head  # every later chunk is a whole fragment that opens on a keyframe
            while (data := await viewer.get()) is not None:
                yield data
        finally:
            show.viewers.discard(viewer)
            if not show.viewers and show.task is not None:
                if not show.over:
                    show.over = True
                    show.task.cancel()
                # A wall that ended by itself is already closing its cameras and encoder.
                # wait() lets it finish even if this display's own cleanup is cut short.
                await asyncio.wait({show.task})

    async def _run(self, show: _Show) -> None:
        loop = asyncio.get_running_loop()
        ready = asyncio.Event()
        tiles = [_Tile() for _ in show.entities]
        tasks = [asyncio.create_task(self._tend(entity, tile, ready))
                 for entity, tile in zip(show.entities, tiles, strict=True)]
        if self._still is not None:
            tasks += [asyncio.create_task(self._open(entity, tile))
                      for entity, tile in zip(show.entities, tiles, strict=True) if self._online(entity)]
        encoder: WallEncoder | None = None
        try:
            async with asyncio.timeout(_FIRST_FRAME):
                while not any(tile.frames for tile in tiles):
                    # No signal on any input should return to snapshots immediately.
                    if all(tile.tried for tile in tiles):
                        return
                    ready.clear()
                    await ready.wait()
            encoder = WallEncoder()
            tick = last_signal = loop.time()
            while True:
                now = loop.time()
                samples = [tile.sample(now) for tile in tiles]
                if any(samples):
                    last_signal = now
                elif now - last_signal > _SILENT:
                    return
                data = await loop.run_in_executor(_ENCODE, encoder.encode, samples)
                if data:
                    show.send(data)
                # CPU pressure: sample the newest input instead of accumulating
                # a backlog of missed ticks.
                tick = max(tick + 1 / FPS, loop.time())
                await asyncio.sleep(tick - loop.time())
        finally:
            show.end()
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            if encoder is not None:
                # Use the same executor: never close a muxer during encode().
                await loop.run_in_executor(_ENCODE, encoder.close)
