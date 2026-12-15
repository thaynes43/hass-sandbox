"""Generate camera-grid JPEGs through a synthetic loopback camera proxy."""

import asyncio
import base64
import io
import json
import resource
import time
from collections.abc import Awaitable

from panel_gateway.camera_reader import CameraReader
from panel_gateway.camera_stills import CameraStills, StillError, home_cameras
from panel_gateway.connected import VIEW_IDS, load_policy
from panel_gateway.stills import StillCache
from PIL import Image, ImageDraw


def item(key: str, entity: str, label: str, group: str) -> dict[str, object]:
    return {"id": key, "entity": entity, "label": label, "group": group, "attributes": []}


def synthetic_source(number: int) -> bytes:
    with Image.new("RGB", (2048, 1152), (20 + number * 10, 60, 94)) as art:
        draw = ImageDraw.Draw(art)
        draw.rectangle((110, 115, 510 + number * 140, 940), fill="white")
        exif = art.getexif()
        exif[270] = "Synthetic source"
        source = io.BytesIO()
        art.save(source, format="JPEG", exif=exif)
        return source.getvalue()


async def assert_refused(request: Awaitable[bytes], reason: str) -> None:
    try:
        await request
    except StillError as exc:
        assert exc.reason == reason, (exc.reason, reason)
    else:
        raise AssertionError(f"expected still request to fail with {reason}")


async def render_frames() -> list[bytes]:
    cameras = {f"feed{i}": f"camera.synthetic_{i}" for i in range(9)}
    views = {
        "home": [
            item(key, entity, f"Camera {i + 1}", "cameras")
            for i, (key, entity) in enumerate(cameras.items())
        ],
        **{
            view: [item(f"room_{i}", "light.synthetic_lamp", "Lamp", "lights")]
            for i, view in enumerate(VIEW_IDS[1:])
        },
    }
    policy = load_policy({"version": 1, "views": views})
    sources = {
        f"GET /api/camera_proxy/{entity} HTTP/1.1".encode("ascii"): synthetic_source(i)
        for i, entity in enumerate(cameras.values())
    }
    requests: list[bytes] = []

    async def respond(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            request, *headers = (await reader.readuntil(b"\r\n\r\n")).split(b"\r\n")
            requests.append(request)
            source = sources.get(request)
            if source is None or b"Authorization: Bearer synthetic" not in headers:
                writer.write(b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\n\r\n")
            else:
                writer.write(
                    b"HTTP/1.1 200 OK\r\nContent-Type: image/jpeg\r\n"
                    + f"Content-Length: {len(source)}\r\n\r\n".encode("ascii") + source
                )
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    first, *rest = cameras
    first_request = next(iter(sources))
    now = 1000.0
    async with await asyncio.start_server(respond, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        reader = CameraReader(
            f"ws://127.0.0.1:{port}/api/websocket", lambda: "synthetic",
            frozenset(home_cameras(policy).values()),
        )
        cache = StillCache()
        broker = CameraStills(policy, reader, cache, clock=lambda: now)
        try:
            await assert_refused(broker.get(first), "not_in_scope")
            scope = broker.set_scope([first, cameras[first], "room_0"])
            assert scope == {first}
            await assert_refused(broker.get(cameras[first]), "unknown_camera")
            await assert_refused(broker.get("room_0"), "unknown_camera")
            await assert_refused(broker.get(rest[0]), "not_in_scope")
            assert not requests

            one, shared = await asyncio.gather(broker.get(first), broker.get(first))
            assert one is shared
            assert await broker.get(first) is one
            assert requests == [first_request]

            scope = broker.set_scope(cameras)
            assert scope == set(cameras)
            remaining = await asyncio.gather(*(broker.get(key) for key in rest))
            frames = [one, *remaining]
            assert sorted(requests) == sorted(sources)
            assert len(cache) == len(cameras)

            broker.reset()
            assert not broker.scope
            await assert_refused(broker.get(first), "not_in_scope")
            broker.set_scope([first])
            await assert_refused(broker.get(first), "throttled")
            assert sorted(requests) == sorted(sources)
            now += 5.0
            assert await broker.get(first) is one  # The new read reuses the rendered cache entry.
            assert requests[-1] == first_request
            assert sorted(requests[:-1]) == sorted(sources)
        finally:
            await broker.close()
            cache.clear()
        await assert_refused(broker.get(first), "closed")
    return frames


def main():
    started = time.process_time()
    frames = []
    for data in asyncio.run(render_frames()):
        assert len(data) <= 300_000
        with Image.open(io.BytesIO(data)) as image:
            assert image.format == "JPEG" and image.size == (1920, 1080)
            assert not image.getexif()
        frames.append(base64.b64encode(data).decode("ascii"))
    print(json.dumps({
        "frames": frames,
        "cpuMs": round(1000 * (time.process_time() - started)),
        "peakKiB": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
    }))


if __name__ == "__main__":
    main()
