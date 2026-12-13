"""Production WebSocketsTransport against the synthetic mock HA on 127.0.0.1 only."""

from __future__ import annotations

import asyncio
import contextlib
import random

import pytest
from websockets.asyncio.server import ServerConnection, serve

from panel_gateway.clock import MonotonicClock
from panel_gateway.config import Limits
from panel_gateway.fixture import fixture_policy
from panel_gateway.policy import ServiceCall
from panel_gateway.transport import WebSocketsTransport
from panel_gateway.upstream import Upstream
from tests.fakes import SYNTHETIC_HA_TOKEN, MockHA
from tests.harness import async_test


@async_test
async def test_real_transport_over_loopback() -> None:
    ha = MockHA()

    async def bridge(ws: ServerConnection) -> None:
        assert ws.request is not None
        conn = await ha.connect(f"ws://127.0.0.1{ws.request.path}")

        async def down() -> None:
            while True:
                await ws.send(await conn.recv())

        pump = asyncio.ensure_future(down())
        try:
            async for frame in ws:
                await conn.send(str(frame))
        finally:
            pump.cancel()
            conn.drop()

    async with serve(bridge, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        policy = fixture_policy()
        up = Upstream(
            transport=WebSocketsTransport(max_size=1 << 16, open_timeout=2.0),
            url=f"ws://127.0.0.1:{port}/api/websocket",
            token=lambda: SYNTHETIC_HA_TOKEN,
            entity_ids=policy.entity_ids,
            allowed_calls=policy.allowed_calls,
            clock=MonotonicClock(),
            rng=random.Random(1),
            limits=Limits(),
        )
        await up.set_scope(policy.entity_ids)
        await up.start()
        try:
            for _ in range(200):
                if up.available:
                    break
                await asyncio.sleep(0.01)
            assert up.available
            assert ha.subscriptions == [["light.fixture_lamp"]]
            await up.call_service(ServiceCall("light", "turn_on", "light.fixture_lamp"), up.generation)
            for _ in range(200):
                if up.states.get("light.fixture_lamp") == "on":
                    break
                await asyncio.sleep(0.01)
            assert up.states == {"light.fixture_lamp": "on"}
        finally:
            with contextlib.suppress(Exception):
                await up.stop()


@async_test
async def test_native_close_surfaces_as_connection_error() -> None:
    async def closer(ws: ServerConnection) -> None:
        await ws.close(1012, "synthetic restart")

    async with serve(closer, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        conn = await WebSocketsTransport(max_size=1 << 16, open_timeout=2.0).connect(
            f"ws://127.0.0.1:{port}/api/websocket"
        )
        with pytest.raises(ConnectionError):
            await conn.recv()
        with pytest.raises(ConnectionError):
            await conn.send("{}")
        await conn.close()
