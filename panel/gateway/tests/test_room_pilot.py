"""Offline-only pilot scope and admission decisions; no live HA or network."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from typing import Any

import pytest

from panel_gateway.config import (
    ConfigError,
    DisplayIdentity,
    GatewayConfig,
    token_digest,
)
from panel_gateway.connected import PROFILE_ID, VIEW_IDS, load_policy, project_view
from panel_gateway.policy import PolicyError
from panel_gateway.room_pilot import PILOT_PROFILE_ID, ROOM, compile_room_pilot
from panel_gateway.room_power import item_key
from tests.harness import SESSION_A, SESSION_RO, Harness, async_test, of_type
from tests.test_room_device_policy import (
    ATTRS,
    FAN,
    LAMP,
    OTHER,
    SPARE,
    STATES,
    binding,
    grant,
)

FIRST, SECOND, UNLISTED = "192.168.77.11", "192.168.77.12", "192.168.77.13"


def identities() -> dict[str, DisplayIdentity]:
    return {address: DisplayIdentity(f"fixture-{i}", PROFILE_ID) for i, address in enumerate((FIRST, SECOND, UNLISTED))}


def approval() -> dict[str, Any]:
    return {
        "enabled": True, "target": grant(), "power_grants": [grant()],
        "level_grants": [grant()], "display_addresses": [FIRST, SECOND],
    }


def test_only_two_exact_addresses_hold_actions_and_stable_ids_are_preserved() -> None:
    original = identities()
    result = compile_room_pilot(binding(), original, approval())
    expected = {item_key(ROOM, LAMP) + suffix for suffix in (".set", ".level")}
    assert result.policy.profiles[PROFILE_ID].actions == frozenset()
    assert result.policy.profiles[PILOT_PROFILE_ID].actions == expected
    for address in (FIRST, SECOND, UNLISTED):
        identity = result.lan_displays[address]
        assert identity.display_id == original[address].display_id
        permitted = result.policy.profiles[identity.profile_id].actions
        assert permitted == (expected if address in (FIRST, SECOND) else frozenset())
    assert original == identities()
    assert result.lan_displays.get("192.168.77.99") is None
    assert {call.entity_id for call in result.policy.allowed_calls} == {LAMP}
    assert all(action.require_context and action.reserve_target for action in result.policy.actions.values())
    for view in VIEW_IDS:
        assert project_view(result.policy, view, STATES, ATTRS) == project_view(load_policy(binding()), view, STATES, ATTRS)
    for view in ("home", OTHER):
        assert not result.policy.features[item_key(view, LAMP)].actions


def test_absent_private_approval_keeps_every_identity_readonly() -> None:
    result = compile_room_pilot(binding(), identities())
    assert not result.policy.actions
    assert set(result.policy.profiles) == {PROFILE_ID}
    assert all(identity.profile_id == PROFILE_ID for identity in result.lan_displays.values())


@pytest.mark.parametrize("address", [FIRST, SECOND])
@async_test
async def test_real_gateway_grants_selected_identity_and_refuses_unlisted_identity(address: str) -> None:
    """Exercise the profile decision using synthetic token admission, never enabling LAN actions."""
    result = compile_room_pilot(binding(), identities(), approval())
    h = Harness(states=STATES, policy=result.policy)
    h.ha.attributes = ATTRS
    h.ha.apply_service_calls = False
    h.ha.ack_context = "ctx-fixture-pilot"
    # Keep the existing LAN prohibition intact; only the in-process token test map
    # uses the compiler's identities to exercise the unchanged command guard.
    h.config.displays[token_digest(SESSION_A)] = result.lan_displays[address]  # type: ignore[index]
    h.config.displays[token_digest(SESSION_RO)] = result.lan_displays[UNLISTED]  # type: ignore[index]
    async with h:
        unlisted = await h.client(token=SESSION_RO, view=ROOM)
        snap = of_type(unlisted.drain(), "snapshot")[0]
        command = {"type": "command", "requestId": "fixture-command", "epoch": snap["epoch"],
                   "actionId": item_key(ROOM, LAMP) + ".set", "args": {"on": False}}
        await unlisted.send(command)
        assert [m["status"] for m in of_type(unlisted.drain(), "result")] == ["rejected"]
        assert h.ha.service_calls == []
        granted = await h.client(view=ROOM)
        snap = of_type(granted.drain(), "snapshot")[0]
        await granted.send(command | {"epoch": snap["epoch"]})
        await h.clock.advance(0)
        assert [m["status"] for m in of_type(granted.drain(), "result")] == ["accepted"]
        assert len(h.ha.service_calls) == 1
        assert h.ha.service_calls[0]["target"] == {"entity_id": LAMP}
        assert h.gateway.denials == {"action_not_allowed": 1}


@pytest.mark.parametrize(("power", "level"), [(True, False), (False, True), (True, True)])
def test_power_and_level_require_independent_exact_approvals(power: bool, level: bool) -> None:
    private = approval() | {"power_grants": [grant()] if power else [], "level_grants": [grant()] if level else []}
    result = compile_room_pilot(binding(), identities(), private)
    assert set(result.policy.actions) == {
        item_key(ROOM, LAMP) + suffix for enabled, suffix in ((power, ".set"), (level, ".level")) if enabled
    }


@pytest.mark.parametrize("patch", [
    {"enabled": False}, {"enabled": 1}, {"extra": "*"},
    {"target": grant(view="home")}, {"target": grant(view=OTHER)},
    {"target": grant(FAN)}, {"target": grant("light.fixture_absent")},
    {"target": grant() | {"entity": "light.*"}},
    {"target": grant() | {"key": item_key(ROOM, SPARE)}},
    {"power_grants": [grant(), grant()]}, {"level_grants": [grant(SPARE)]},
    {"power_grants": [], "level_grants": []}, {"level_grants": None},
    {"display_addresses": [FIRST, FIRST]}, {"display_addresses": [FIRST]},
    {"display_addresses": [FIRST, SECOND, UNLISTED]},
    {"display_addresses": [FIRST, "192.168.77.99"]},
    {"display_addresses": [FIRST, "fixture-1"]},
    {"display_addresses": [FIRST, "home"]},
    {"display_addresses": [FIRST, "192.168.077.12"]},
    {"display_addresses": [FIRST, "192.168.77.12, 192.168.77.13"]},
    {"display_addresses": [FIRST, "127.0.0.1"]},
    {"display_addresses": [FIRST, "8.8.8.8"]},
    {"display_addresses": [FIRST, "::ffff:192.168.77.12"]},
    {"display_addresses": [FIRST, [SECOND]]},
])
def test_broadened_or_malformed_private_data_fails_closed(patch: dict[str, Any]) -> None:
    with pytest.raises(PolicyError):
        compile_room_pilot(binding(), identities(), approval() | patch)


@pytest.mark.parametrize("bad", [None, [], {}, {FIRST: "fixture-0"},
    {FIRST: DisplayIdentity("", PROFILE_ID)},
    {FIRST: DisplayIdentity("fixture-0", PILOT_PROFILE_ID)},
    {FIRST: DisplayIdentity("fixture-0", PROFILE_ID), SECOND: DisplayIdentity("fixture-0", PROFILE_ID)},
    {"192.168.77.12 ": DisplayIdentity("fixture-0", PROFILE_ID)},
])
def test_bad_identity_maps_and_ambiguous_aliases_are_rejected(bad: object) -> None:
    with pytest.raises(PolicyError):
        compile_room_pilot(binding(), bad, approval())


def test_duplicate_entity_alias_in_selected_room_is_rejected() -> None:
    data = binding()
    item = next(item for item in data["views"][ROOM] if item["entity"] == LAMP)
    data["views"][ROOM].append(item | {"id": "fixture_light_alias"})
    with pytest.raises(PolicyError, match="^pilot_target_alias$"):
        compile_room_pilot(data, identities(), approval())


def test_compiler_snapshots_inputs_and_result_is_immutable() -> None:
    data, private, displays = binding(), approval(), identities()
    result = compile_room_pilot(data, displays, private)
    private["power_grants"].clear()
    private["target"]["entity"] = SPARE
    private["display_addresses"].append(UNLISTED)
    data["views"][ROOM].clear()
    displays.clear()
    assert len(result.policy.actions) == 2
    assert len(result.lan_displays) == 3
    with pytest.raises(TypeError):
        result.lan_displays[UNLISTED] = DisplayIdentity("injected", PILOT_PROFILE_ID)  # type: ignore[index]
    with pytest.raises(TypeError):
        result.policy.profiles[PROFILE_ID] = result.policy.profiles[PILOT_PROFILE_ID]  # type: ignore[index]
    with pytest.raises(FrozenInstanceError):
        result.lan_displays[FIRST].profile_id = PROFILE_ID  # type: ignore[misc]


def test_existing_lan_runtime_guard_still_rejects_pilot_actions() -> None:
    result = compile_room_pilot(binding(), identities(), approval())
    with pytest.raises(ConfigError, match="exclusively read-only"):
        GatewayConfig(result.policy, {}, frozenset({"https://fixture.invalid"}),
                      "ws://fixture.invalid/api/websocket", lambda: "fixture-only", lan_displays=result.lan_displays)
