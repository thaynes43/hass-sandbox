"""On-demand CCTV, with one admission slot and one video decoder on the display."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, AsyncIterator, Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from panel_gateway.wall_codec import FPS, WallEncoder, decode

# Do not run codec operations on the gateway event loop. Run at most one decode
# and one encode, even across a quick disconnect and reopen. A cancelled worker
# can finish its current in-memory clip, but never fetches the next one.
_DECODE = ThreadPoolExecutor(max_workers=1, thread_name_prefix="wall-decode")
_ENCODE = ThreadPoolExecutor(max_workers=1, thread_name_prefix="wall-encode")
_FIRST_FRAME = 35.0
_HOLD = 2.0
_COUNT = 9


@dataclass(slots=True)
class _Tile:
    frames: list[bytes] | None = None
    start: float = 0

    def sample(self, now: float) -> bytes | None:
        if not self.frames:
            return None
        # The HA reader delivers complete segments in bursts. Play each at
        # native speed, briefly hold the last sample, then mark a lost signal.
        index = max(0, int((now - self.start) * FPS))
        if index >= len(self.frames) + FPS * _HOLD:
            self.frames = None
            return None
        return self.frames[min(index, len(self.frames) - 1)]


class CameraWall:
    """Only the HTTP layer supplies identities, in the exact order of the Home grid."""

    def __init__(self, source: Callable[[str], AsyncIterator[bytes]]) -> None:
        self._source = source

    async def _read(self, entity: str, tile: _Tile, ready: asyncio.Event) -> None:
        loop = asyncio.get_running_loop()
        stream = None
        try:
            stream = self._source(entity)
            await anext(stream)  # codec header, validated upstream
            init = await anext(stream)
            async for segment in stream:
                frames = await loop.run_in_executor(_DECODE, decode, init, segment)
                tile.frames = frames
                tile.start = loop.time()
                ready.set()
                del frames, segment
        except Exception:  # noqa: BLE001 - never expose a source error through the stream
            return
        finally:
            close = getattr(stream, "aclose", None)
            if close is not None:
                await close()

    async def stream(self, entities: tuple[str, ...]) -> AsyncGenerator[bytes, None]:
        if len(entities) != _COUNT or len(set(entities)) != _COUNT:
            raise ValueError("expected nine distinct cameras")
        loop = asyncio.get_running_loop()
        ready = asyncio.Event()
        tiles = [_Tile() for _ in entities]
        tasks = [asyncio.create_task(self._read(entity, tile, ready))
                 for entity, tile in zip(entities, tiles, strict=True)]
        encoder: WallEncoder | None = None
        try:
            # No signal on any input should return to snapshots immediately.
            def all_stopped(_: asyncio.Task[None]) -> None:
                if all(task.done() for task in tasks):
                    ready.set()

            for task in tasks:
                task.add_done_callback(all_stopped)
            async with asyncio.timeout(_FIRST_FRAME):
                await ready.wait()
            if not any(tile.frames for tile in tiles):
                return
            encoder = WallEncoder()
            tick = last_signal = loop.time()
            while True:
                now = loop.time()
                samples = [tile.sample(now) for tile in tiles]
                if any(samples):
                    last_signal = now
                elif now - last_signal > 5 or all(task.done() for task in tasks):
                    return
                data = await loop.run_in_executor(_ENCODE, encoder.encode, samples)
                if data:
                    yield data
                # Slow client or CPU pressure: sample the newest input instead of
                # accumulating a backlog of missed ticks.
                tick = max(tick + 1 / FPS, loop.time())
                await asyncio.sleep(tick - loop.time())
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            if encoder is not None:
                # Use the same executor: never close a muxer during encode().
                await loop.run_in_executor(_ENCODE, encoder.close)
