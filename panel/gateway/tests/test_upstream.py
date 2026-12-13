"""Upstream HA connection: auth, subscription scope, backoff, stall and liveness."""

from __future__ import annotations

import random

import pytest

from panel_gateway.config import Limits
from panel_gateway.policy import PolicyError, ServiceCall
from panel_gateway.upstream import Upstream, backoff_delay
from tests.fakes import SYNTHETIC_HA_TOKEN, FakeClock, MockHA
from tests.harness import Harness, async_test


def make(ha: MockHA, clock: FakeClock, token: str = SYNTHETIC_HA_TOKEN) -> Upstream:
    return Upstream(
        transport=ha,
        url="ws://ha.invalid/api/websocket",
        token=lambda: token,
        entity_ids=frozenset({"light.fixture_lamp"}),
        allowed_calls=frozenset({ServiceCall("light", "turn_on", "light.fixture_lamp")}),
        clock=clock,
        rng=random.Random(1),
        limits=Limits(),
    )


def test_backoff_capped_at_two_seconds_including_jitter() -> None:
    rng = random.Random(3)
    delays = [backoff_delay(n, rng, 2.0) for n in range(50)]
    assert all(0 <= d <= 2.0 for d in delays)
    assert max(delays) > 1.0


@async_test
async def test_auth_and_explicit_subscription() -> None:
    clock, ha = FakeClock(), MockHA()
    up = make(ha, clock)
    await up.set_scope(frozenset({"light.fixture_lamp", "light.not_allowlisted"}))
    await up.start()
    await clock.advance(0)
    assert up.available
    assert ha.connected_paths == ["/api/websocket"]
    assert ha.received[0] == {"type": "auth", "access_token": SYNTHETIC_HA_TOKEN}
    assert ha.subscriptions == [["light.fixture_lamp"]]
    assert up.states == {"light.fixture_lamp": "off"}
    await up.stop()


@async_test
async def test_bad_token_never_available() -> None:
    clock, ha = FakeClock(), MockHA()
    up = make(ha, clock, token="synthetic-wrong")
    await up.start()
    await clock.advance(5)
    assert not up.available
    assert ha.connect_attempts >= 2
    assert ha.subscriptions == []
    await up.stop()


@async_test
async def test_stalled_attempt_times_out_and_retries() -> None:
    clock, ha = FakeClock(), MockHA()
    ha.stall = True
    up = make(ha, clock)
    await up.start()
    await clock.advance(4.9)
    assert ha.connect_attempts == 1
    ha.stall = False
    await clock.advance(2.2)  # attempt timeout 5 s + backoff <= 2 s
    assert up.available
    assert ha.connect_attempts == 2
    await up.stop()


@async_test
async def test_missing_pong_drops_and_reconnects() -> None:
    clock, ha = FakeClock(), MockHA()
    up = make(ha, clock)
    await up.start()
    await clock.advance(0)
    ha.answer_pings = False
    await clock.advance(10.5)  # ping 5 s + pong timeout 5 s + backoff <= 0.25 s
    assert ha.connect_attempts >= 2
    ha.answer_pings = True
    await clock.advance(2.5)
    assert up.available
    await up.stop()


@async_test
async def test_service_allowlist_enforced_before_send() -> None:
    clock, ha = FakeClock(), MockHA()
    up = make(ha, clock)
    await up.start()
    await clock.advance(0)
    with pytest.raises(PolicyError):
        await up.call_service(ServiceCall("light", "turn_on", "light.ambient"), up.generation)
    with pytest.raises(PolicyError):
        await up.call_service(ServiceCall("homeassistant", "restart", "light.fixture_lamp"), up.generation)
    assert ha.service_calls == []
    await up.stop()


@async_test
async def test_health_and_metrics_are_sanitized() -> None:
    from tests.fakes import asgi_get

    async with Harness() as h:
        status, body = await asgi_get(h.app, "/healthz")
        assert (status, body) == (200, {"status": "ok", "upstream": "available"})
        status, metrics = await asgi_get(h.app, "/metrics")
        assert status == 200
        text = str(metrics)
        assert "light." not in text and "synthetic" not in text and "display-" not in text
        h.ha.go_down()
        await h.clock.advance(0)
        status, body = await asgi_get(h.app, "/healthz")
        assert (status, body) == (
            503,
            {"status": "degraded", "upstream": "unavailable"},
        )
