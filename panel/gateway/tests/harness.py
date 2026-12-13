"""Explicit synthetic test configuration shared by the gateway tests."""

from __future__ import annotations

import asyncio
import functools
import random
from collections.abc import Callable, Coroutine
from typing import Any

from panel_gateway.app import create_app
from panel_gateway.config import DisplayIdentity, GatewayConfig, Limits, token_digest
from panel_gateway.fixture import fixture_policy
from panel_gateway.gateway import Gateway
from tests.fakes import SYNTHETIC_HA_TOKEN, FakeClock, MockHA, PanelClient

ORIGIN = "http://panel.test"
SESSION_A = "synthetic-session-display-a"
SESSION_RO = "synthetic-session-display-ro"
SESSION_GHOST = "synthetic-session-no-profile"


def make_config(**limits: Any) -> GatewayConfig:
    return GatewayConfig(
        policy=fixture_policy(),
        displays={
            token_digest(SESSION_A): DisplayIdentity("display-a", "everyday"),
            token_digest(SESSION_RO): DisplayIdentity("display-ro", "readonly"),
            token_digest(SESSION_GHOST): DisplayIdentity("display-ghost", "missing-profile"),
        },
        allowed_origins=frozenset({ORIGIN}),
        ha_url="ws://ha.invalid/api/websocket",
        ha_token=lambda: SYNTHETIC_HA_TOKEN,
        limits=Limits(**limits),
    )


def async_test(fn: Callable[..., Coroutine[Any, Any, None]]) -> Callable[..., None]:
    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> None:
        asyncio.run(fn(*args, **kwargs))

    return wrapper


class Harness:
    def __init__(self, states: dict[str, str] | None = None, **limits: Any) -> None:
        self.clock = FakeClock()
        self.ha = MockHA(states)
        self.config = make_config(**limits)
        self.gateway = Gateway(self.config, transport=self.ha, clock=self.clock, rng=random.Random(7))
        self.app = create_app(self.gateway)
        self.clients: list[PanelClient] = []

    async def __aenter__(self) -> Harness:
        await self.gateway.start()
        await self.clock.advance(0)
        assert self.gateway.upstream.available
        return self

    async def __aexit__(self, *exc: object) -> None:
        for c in self.clients:
            if c.task is not None and not c.task.done():
                await c.disconnect()
        await self.gateway.stop()
        await self.clock.advance(0)

    async def client(
        self,
        token: str | None = SESSION_A,
        origin: str | None = ORIGIN,
        view: str | None = "home",
        request_id: str = "r-hello",
    ) -> PanelClient:
        headers: dict[str, str] = {}
        if origin is not None:
            headers["origin"] = origin
        if token is not None:
            headers["cookie"] = f"panel_session={token}"
        client = PanelClient(self.app, headers)
        self.clients.append(client)
        if await client.connect() and view is not None:
            await client.send({"type": "hello", "version": 1, "viewId": view, "requestId": request_id})
        return client


def of_type(msgs: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
    return [m for m in msgs if m["type"] == kind]
