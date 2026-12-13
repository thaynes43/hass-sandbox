"""Configuration and declaration validation fail closed; the default app stays inert."""

from __future__ import annotations

import pytest

import panel_gateway
from panel_gateway.config import (
    ConfigError,
    DisplayIdentity,
    GatewayConfig,
    env_token,
    token_digest,
)
from panel_gateway.fixture import LAMP_SET, fixture_policy
from panel_gateway.policy import FeatureSpec, Policy, PolicyError, Profile, ViewSpec
from tests.harness import SESSION_A, Harness, async_test


def _cfg(**over: object) -> GatewayConfig:
    base: dict[str, object] = {
        "policy": fixture_policy(),
        "displays": {token_digest(SESSION_A): DisplayIdentity("display-a", "everyday")},
        "allowed_origins": frozenset({"http://panel.test"}),
        "ha_url": "ws://ha.invalid/api/websocket",
        "ha_token": lambda: "synthetic",
    }
    base.update(over)
    return GatewayConfig(**base)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "over",
    [
        {"ha_url": "http://ha.invalid/api/websocket"},
        {"ha_url": "ws://ha.invalid/other"},
        {"ha_url": "ws://user:pw@ha.invalid/api/websocket"},
        {"ha_url": "ws://ha.invalid/api/websocket?access_token=x"},
        {"allowed_origins": frozenset()},
        {"allowed_origins": frozenset({"*"})},
        {"displays": {}},
        {"displays": {"plaintext-token": DisplayIdentity("d", "everyday")}},
    ],
)
def test_config_rejects_unsafe_values(over: dict[str, object]) -> None:
    with pytest.raises(ConfigError):
        _cfg(**over)


def test_env_token_requires_named_non_empty_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ConfigError):
        env_token("lower-case")
    read = env_token("PANEL_TEST_ONLY_HA_TOKEN")
    monkeypatch.delenv("PANEL_TEST_ONLY_HA_TOKEN", raising=False)
    with pytest.raises(ConfigError):
        read()
    monkeypatch.setenv("PANEL_TEST_ONLY_HA_TOKEN", "synthetic-env")
    assert read() == "synthetic-env"


def test_policy_rejects_undeclared_references() -> None:
    lamp = fixture_policy().features["lamp"]
    with pytest.raises(PolicyError):
        Policy({"lamp": lamp}, {"home": ViewSpec("home", ("ghost",))}, {})
    with pytest.raises(PolicyError):
        Policy({"lamp": lamp}, {"home": ViewSpec("home", ("lamp",))}, {"p": Profile("p", frozenset({"x"}))})
    with pytest.raises(PolicyError):
        Policy({"lamp": lamp}, {}, {"p": Profile("p", frozenset(), frozenset({"scene.party"}))})
    other = FeatureSpec("other", frozenset({"light.other"}), lambda s: None, (LAMP_SET,))
    with pytest.raises(PolicyError):
        Policy({"other": other}, {}, {})


def test_fixture_policy_scope() -> None:
    policy = fixture_policy()
    assert policy.entity_ids == frozenset({"light.fixture_lamp"})
    assert set(policy.views) == {"home", "rooms", "rooms/kitchen"}
    assert set(policy.actions) == {"lamp.set"}
    assert {(c.domain, c.service, c.entity_id) for c in policy.allowed_calls} == {
        ("light", "turn_on", "light.fixture_lamp"),
        ("light", "turn_off", "light.fixture_lamp"),
    }


def test_default_app_is_inert() -> None:
    assert [r for r in panel_gateway.app.routes if getattr(r, "path", "").startswith(("/ws", "/healthz"))] == []


@async_test
async def test_session_limit_per_display() -> None:
    async with Harness() as h:
        a = await h.client()
        b = await h.client()
        c = await h.client(view=None)
        assert a.accepted and b.accepted and not c.accepted
        assert c.close_code == 1013
