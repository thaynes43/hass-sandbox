"""Exercise the two camera components together against a loopback HA substitute."""

from __future__ import annotations

import asyncio
import io

from PIL import Image

from panel_gateway.camera_reader import CameraReader
from panel_gateway.camera_stills import CameraStills, home_cameras
from panel_gateway.connected import load_policy
from panel_gateway.stills import StillCache, StillLimits
from tests.harness import async_test
from tests.test_camera_stills import FRONT, Clock, binding, png, reason


@async_test
async def test_home_key_to_resized_still_without_a_live_camera() -> None:
    requests: list[bytes] = []
    source = png(size=64)
    clock = Clock()

    async def respond(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            requests.append(await reader.readuntil(b"\r\n\r\n"))
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: image/png\r\n"
                         + f"Content-Length: {len(source)}\r\n\r\n".encode() + source)
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    policy = load_policy(binding())
    entities = frozenset(home_cameras(policy).values())
    async with await asyncio.start_server(respond, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        reader = CameraReader(f"ws://127.0.0.1:{port}/api/websocket", lambda: "fixture", entities)
        broker = CameraStills(policy, reader, StillCache(limits=StillLimits(max_width=32)), clock=clock)
        try:
            assert await reason(broker.get("cam_front")) == "not_in_scope"
            broker.set_scope(["cam_front"])
            assert await reason(broker.get("cam_back")) == "not_in_scope"
            assert await reason(broker.get(FRONT)) == "unknown_camera"
            assert not requests
            one, two = await asyncio.gather(broker.get("cam_front"), broker.get("cam_front"))
            assert one == two
            assert len(requests) == 1
            assert requests[0].startswith(f"GET /api/camera_proxy/{FRONT} HTTP/1.1\r\n".encode())
            with Image.open(io.BytesIO(one)) as picture:
                assert picture.format == "JPEG" and picture.size == (32, 32)
                picture.load()
            broker.reset()
            assert await reason(broker.get("cam_front")) == "not_in_scope"
            broker.set_scope(["cam_front"])
            assert await reason(broker.get("cam_front")) == "throttled"
            clock.now += 5
            source = b"not an image"
            assert await reason(broker.get("cam_front")) == "unavailable"
            assert len(requests) == 2
        finally:
            await broker.close()
