"""Serve the camera browser check over loopback with synthetic HA state and JPEGs."""

from __future__ import annotations

import asyncio
import json
import socket
import sys
from contextlib import suppress
from typing import Any

import uvicorn
from fastapi.responses import HTMLResponse
from frames import item, synthetic_source
from panel_gateway.camera_http import mount_camera_http
from panel_gateway.camera_reader import CameraReader
from panel_gateway.camera_stills import CameraStills
from panel_gateway.camera_views import CameraViews
from panel_gateway.config import DisplayIdentity, GatewayConfig
from panel_gateway.connected import PROFILE_ID, VIEW_IDS, load_policy
from panel_gateway.gateway import Gateway
from panel_gateway.server import create_app
from panel_gateway.stills import StillCache
from starlette.types import Message, Receive, Scope, Send
from tests.fakes import SYNTHETIC_HA_TOKEN, MockHA

LOOPBACK = "127.0.0.1"
DISPLAY_ADDRESS = b"10.254.123.10"
SOURCE_AUTH = f"Authorization: Bearer {SYNTHETIC_HA_TOKEN}".encode("ascii")


class PeerGateway(Gateway):
    """Add the camera lifecycle to the real gateway in this test process."""

    def __init__(self, config: GatewayConfig, ha: MockHA, stills: CameraStills) -> None:
        super().__init__(config, transport=ha)
        self.stills = stills
        self.views = CameraViews(self, stills)

    async def start(self) -> None:
        await super().start()
        self.views.attach()

    async def stop(self) -> None:
        self.views.close()
        try:
            await self.stills.close()
        finally:
            await super().stop()

    async def refresh_scope(self, needed: frozenset[str] | None = None) -> None:
        # The session has cleared the old epoch before the subscription can await I/O.
        self.views.refresh()
        await super().refresh_scope(needed)

    def project(self, view_id: str) -> dict[str, Any]:
        # The session projects under the new epoch before sending a fresh snapshot.
        self.views.refresh()
        return super().project(view_id)

    def disconnected(self, scope: Scope) -> None:
        for session in self._sessions:
            if session.ws.scope is scope:
                # Revoke at ASGI disconnect, before the session awaits task cleanup.
                session._closed = True
                self.views.leave(session)
                return


async def main() -> None:
    cameras = [f"camera.synthetic_{i}" for i in range(9)]
    lamp = "light.synthetic_lamp"
    policy = load_policy({
        "version": 1,
        "views": {
            "home": [
                item(f"feed{i}", entity, "C" * 80 if i == 0 else f"Camera {i + 1}", "cameras")
                for i, entity in enumerate(cameras)
            ],
            **{
                view: [item(f"room_{i}", lamp, "Lamp", "lights")]
                for i, view in enumerate(VIEW_IDS[1:])
            },
        },
    })
    ha = MockHA({lamp: "off", **dict.fromkeys(cameras, "idle")})
    sources = {
        f"GET /api/camera_proxy/{entity} HTTP/1.1".encode("ascii"): synthetic_source(i)
        for i, entity in enumerate(cameras)
    }
    reads = 0

    async def synthetic_proxy(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        nonlocal reads
        try:
            async with asyncio.timeout(3):
                request, *headers = (await reader.readuntil(b"\r\n\r\n")).split(b"\r\n")
                reads += 1
                source = sources.get(request)
                if source is None or SOURCE_AUTH not in headers:
                    response = b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\n\r\n"
                else:
                    response = (
                        b"HTTP/1.1 200 OK\r\nContent-Type: image/jpeg\r\n"
                        + f"Content-Length: {len(source)}\r\n\r\n".encode("ascii")
                        + source
                    )
                writer.write(response)
                await writer.drain()
        except (OSError, EOFError, asyncio.LimitOverrunError):
            pass
        finally:
            writer.close()
            with suppress(OSError):
                await writer.wait_closed()

    async with await asyncio.start_server(synthetic_proxy, LOOPBACK, 0, limit=4096) as source_server:
        ha_url = f"ws://{LOOPBACK}:{source_server.sockets[0].getsockname()[1]}/api/websocket"
        with socket.socket() as sock:
            sock.bind((LOOPBACK, 0))
            origin = f"http://{LOOPBACK}:{sock.getsockname()[1]}"
            config = GatewayConfig(
                policy=policy,
                displays={},
                allowed_origins=frozenset({origin}),
                ha_url=ha_url,
                ha_token=lambda: SYNTHETIC_HA_TOKEN,
                lan_displays={DISPLAY_ADDRESS.decode("ascii"): DisplayIdentity("test-display", PROFILE_ID)},
            )
            reader = CameraReader(ha_url, config.ha_token, frozenset(cameras))
            gateway = PeerGateway(config, ha, CameraStills(policy, reader, StillCache()))
            app = create_app(gateway)
            mount_camera_http(app, gateway, gateway.views)

            @app.get("/")
            async def root() -> HTMLResponse:
                return HTMLResponse("<!doctype html><meta charset=utf-8><title>Camera test peer</title>")

            async def ingress(scope: Scope, receive: Receive, send: Send) -> None:
                if scope["type"] not in ("http", "websocket"):
                    await app(scope, receive, send)
                    return
                headers = [
                    (name, value) for name, value in scope["headers"]
                    if name.lower() != b"forwarded" and not name.lower().startswith(b"x-forwarded-")
                ]
                scope = {**scope, "headers": [*headers, (b"x-forwarded-for", DISPLAY_ADDRESS)]}
                if scope["type"] == "http":
                    await app(scope, receive, send)
                    return

                async def receive_frame() -> Message:
                    message = await receive()
                    if message["type"] == "websocket.disconnect":
                        gateway.disconnected(scope)
                    return message

                async def send_frame(message: Message) -> None:
                    if message["type"] == "websocket.close":
                        gateway.disconnected(scope)
                    try:
                        await send(message)
                    except OSError:
                        gateway.disconnected(scope)
                        raise

                await app(scope, receive_frame, send_frame)

            server = uvicorn.Server(uvicorn.Config(
                ingress, log_level="error", access_log=False, proxy_headers=False, lifespan="on",
                ws="websockets-sansio", ws_max_size=config.limits.max_message_bytes,
                timeout_graceful_shutdown=3,
            ))
            task = asyncio.create_task(server.serve(sockets=[sock]))
            try:
                async with asyncio.timeout(8):
                    while not (server.started and gateway.upstream.available):
                        if task.done():
                            await task
                            raise RuntimeError("camera test peer stopped during startup")
                        await asyncio.sleep(0.01)
                print(json.dumps({"origin": origin}), flush=True)
                while line := await asyncio.to_thread(sys.stdin.readline):
                    match line.strip():
                        case "audit":
                            print(json.dumps({
                                "commands": len(ha.service_calls),
                                "reads": reads,
                                "scope": len(gateway.stills.scope),
                                "sessions": gateway.session_count,
                            }), flush=True)
                        case "finish":
                            break
                        case _:
                            raise ValueError("unknown camera test peer command")
            finally:
                server.should_exit = True
                await task


if __name__ == "__main__":
    asyncio.run(main())
