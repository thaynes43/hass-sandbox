"""Private LAN opt-in, real admission/command guards and synthetic HA dispatch."""

from __future__ import annotations

import random
from dataclasses import FrozenInstanceError, replace
from typing import Any

import pytest

from panel_gateway.config import (
    ConfigError,
    DisplayIdentity,
    GatewayConfig,
    token_digest,
)
from panel_gateway.connected import PROFILE_ID, VIEW_IDS, load_policy, project_view
from panel_gateway.gateway import Gateway
from panel_gateway.lan_controls import (
    CONTROL_PROFILE_ID,
    LanControls,
    compile_lan_controls,
    fan_percentages,
)
from panel_gateway.policy import PolicyError
from panel_gateway.room_power import item_key
from panel_gateway.server import create_app
from tests.fakes import PanelClient
from tests.harness import ORIGIN, SESSION_A, Harness, async_test, of_type
from tests.test_room_device_policy import (
    ATTRS,
    FAN,
    LAMP,
    MISGROUPED,
    OTHER,
    ROOM,
    SPARE,
    STATES,
    SWITCH,
    binding,
    grant,
)

FIRST, SECOND, READER = "192.168.77.11", "192.168.77.12", "192.168.77.13"


def identities() -> dict[str, DisplayIdentity]:
    return {address: DisplayIdentity(f"fixture-{i}", PROFILE_ID) for i, address in enumerate((FIRST, SECOND, READER))}


def approval() -> dict[str, Any]:
    return {
        "enabled": True, "display_addresses": [FIRST, SECOND],
        "power_grants": [grant(), grant(FAN)], "level_grants": [grant(), grant(FAN)],
    }


def compiled() -> LanControls:
    return compile_lan_controls(binding(), identities(), approval())


def config(result: LanControls, **over: object) -> GatewayConfig:
    args: dict[str, object] = {
        "policy": result.policy, "displays": {}, "lan_displays": result.lan_displays, "lan_controls": result,
        "allowed_origins": frozenset({ORIGIN}), "ha_url": "ws://ha.invalid/api/websocket",
        "ha_token": lambda: "synthetic-test-token",
    }
    args.update(over)
    return GatewayConfig(**args)  # type: ignore[arg-type]


class LanHarness(Harness):
    def __init__(self, result: LanControls | None = None, **over: object) -> None:
        result = result or compiled()
        super().__init__(states=STATES, policy=result.policy, command_burst=20)
        self.config = replace(config(result, **over), limits=self.config.limits)
        self.gateway = Gateway(self.config, transport=self.ha, clock=self.clock, rng=random.Random(7))
        self.app = create_app(self.gateway)
        self.ha.attributes = {**ATTRS, FAN: {"percentage": 33, "percentage_step": 16.66666667}}
        self.ha.apply_service_calls = False

    async def display(
        self, address: str | None = FIRST, view: str | None = ROOM, *, origin: str | None = ORIGIN,
    ) -> PanelClient:
        headers = {"cookie": f"panel_session={SESSION_A}"}
        if origin is not None:
            headers["origin"] = origin
        if address is not None:
            headers["x-forwarded-for"] = address
        client = PanelClient(self.app, headers)
        self.clients.append(client)
        if await client.connect() and view is not None:
            await client.send({"type": "hello", "version": 1, "viewId": view, "requestId": "hello"})
        return client


@async_test
async def test_the_log_tells_a_control_display_from_a_viewer(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level("INFO", "uvicorn.error")
    async with LanHarness() as h:
        await h.display()
        await h.display(READER)
    assert [record.getMessage() for record in caplog.records if record.name == "uvicorn.error"] == [
        "Panel connected: build not named, control display", "Panel connected: build not named, viewer",
    ]


def command(epoch: int, entity: str = LAMP, suffix: str = ".set", args: Any = None, request: str = "first") -> dict[str, Any]:
    return {
        "type": "command", "requestId": request, "epoch": epoch,
        "actionId": item_key(ROOM, entity) + suffix, "args": {"on": False} if args is None else args,
    }


def statuses(client: PanelClient) -> list[str]:
    return [m["status"] for m in of_type(client.drain(), "result")]


def test_only_selected_existing_addresses_gain_exact_independent_room_actions() -> None:
    data, displays, private = binding(), identities(), approval()
    private["power_grants"] = [grant(), grant(LAMP, OTHER)]
    private["level_grants"] = [grant(FAN)]
    result = compile_lan_controls(data, displays, private)
    expected = {item_key(ROOM, LAMP) + ".set", item_key(OTHER, LAMP) + ".set", item_key(ROOM, FAN) + ".level"}
    assert set(result.policy.actions) == expected
    assert result.policy.profiles[PROFILE_ID].actions == frozenset()
    assert result.policy.profiles[CONTROL_PROFILE_ID].actions == expected
    for address, original in displays.items():
        identity = result.lan_displays[address]
        assert identity.display_id == original.display_id
        assert identity.profile_id == (CONTROL_PROFILE_ID if address in (FIRST, SECOND) else PROFILE_ID)
    assert displays == identities()
    assert result.lan_displays.get("192.168.77.99") is None
    plain = load_policy(data)
    assert result.policy.entity_ids == plain.entity_ids
    for view in VIEW_IDS:
        assert project_view(result.policy, view, STATES, ATTRS) == project_view(plain, view, STATES, ATTRS)
    assert all(a.require_context and a.reserve_target for a in result.policy.actions.values())
    assert {c.entity_id for c in result.policy.allowed_calls} == {LAMP, FAN}
    assert config(result).policy is result.policy


def test_absent_opt_in_is_readonly_and_does_not_need_exception_to_lan_guard() -> None:
    result = compile_lan_controls(binding(), identities())
    assert not result.policy.actions
    assert all(i.profile_id == PROFILE_ID for i in result.lan_displays.values())
    assert config(result, lan_controls=None).policy is result.policy


@pytest.mark.parametrize("patch", [
    {"enabled": False}, {"enabled": 1}, {"extra": "*"},
    {"display_addresses": []}, {"display_addresses": None}, {"display_addresses": [FIRST, FIRST]},
    {"display_addresses": ["192.168.77.99"]}, {"display_addresses": ["192.168.077.11"]},
    {"display_addresses": ["127.0.0.1"]}, {"display_addresses": ["8.8.8.8"]},
    {"display_addresses": ["::ffff:192.168.77.11"]}, {"display_addresses": ["fixture-0"]},
    {"display_addresses": [FIRST + ", " + SECOND]}, {"display_addresses": [[FIRST]]},
    {"power_grants": [grant(), grant()]}, {"level_grants": [grant(), grant()]},
    {"power_grants": [] , "level_grants": []}, {"power_grants": None}, {"level_grants": {}},
    {"power_grants": [grant(SWITCH)]}, {"power_grants": [grant(MISGROUPED)]},
    {"level_grants": [grant(SWITCH)]}, {"level_grants": [grant(view="home")]},
    {"power_grants": [grant("lock.fixture_lock")]}, {"power_grants": [grant("cover.fixture_garage")]},
    {"power_grants": [grant() | {"entity": "light.*"}]},
    {"power_grants": [grant() | {"key": item_key(OTHER, LAMP)}]},
    {"power_grants": [grant() | {"target": "*"}]},
])
def test_malformed_broadened_or_unadmitted_opt_ins_fail_closed(patch: dict[str, Any]) -> None:
    with pytest.raises(PolicyError):
        compile_lan_controls(binding(), identities(), approval() | patch)


@pytest.mark.parametrize("bad", [
    [], {}, {FIRST: "fixture-0"}, {FIRST: DisplayIdentity("", PROFILE_ID)},
    {FIRST: DisplayIdentity("fixture-0", CONTROL_PROFILE_ID)},
    {FIRST: DisplayIdentity("fixture-0", PROFILE_ID), SECOND: DisplayIdentity("fixture-0", PROFILE_ID)},
    {FIRST + " ": DisplayIdentity("fixture-0", PROFILE_ID)},
])
def test_malformed_or_aliased_existing_identity_maps_fail_closed(bad: object) -> None:
    with pytest.raises(PolicyError):
        compile_lan_controls(binding(), bad, approval())


def test_duplicate_entity_alias_in_granted_room_is_ambiguous() -> None:
    data = binding()
    item = next(row for row in data["views"][ROOM] if row["entity"] == LAMP)
    data["views"][ROOM].append(item | {"id": "duplicate_alias"})
    with pytest.raises(PolicyError, match="^controls_target_alias$"):
        compile_lan_controls(data, identities(), approval())


def test_compiled_result_snapshots_inputs_and_rejects_mutation_or_reconstruction() -> None:
    data, displays, private = binding(), identities(), approval()
    result = compile_lan_controls(data, displays, private)
    private["power_grants"].clear()
    private["level_grants"].clear()
    private["display_addresses"].append(READER)
    data["views"][ROOM].clear()
    displays.clear()
    assert len(result.policy.actions) == 4 and len(result.lan_displays) == 3
    with pytest.raises(TypeError):
        result.policy.profiles[PROFILE_ID] = result.policy.profiles[CONTROL_PROFILE_ID]  # type: ignore[index]
    with pytest.raises(TypeError):
        result.lan_displays[READER] = result.lan_displays[FIRST]  # type: ignore[index]
    with pytest.raises(FrozenInstanceError):
        result.lan_displays[READER].profile_id = CONTROL_PROFILE_ID  # type: ignore[misc]
    with pytest.raises(TypeError):
        LanControls()


def test_config_still_rejects_arbitrary_action_policies_and_mismatched_compiler_pairs() -> None:
    result, other = compiled(), compiled()
    for over in (
        {"lan_controls": None}, {"lan_controls": object()}, {"policy": other.policy},
        {"lan_displays": dict(result.lan_displays)}, {"lan_displays": other.lan_displays},
        {"lan_controls": object.__new__(LanControls)},
        {"displays": {token_digest(SESSION_A): DisplayIdentity("token", CONTROL_PROFILE_ID)}},
    ):
        with pytest.raises(ConfigError):
            config(result, **over)


@pytest.mark.parametrize(("address", "origin"), [
    (None, ORIGIN), ("192.168.77.99", ORIGIN), (FIRST + ", " + READER, ORIGIN),
    (FIRST, None), (FIRST, "https://foreign.invalid"),
])
@async_test
async def test_lan_auth_refuses_missing_spoofed_or_unadmitted_headers_without_side_effects(
    address: str | None, origin: str | None,
) -> None:
    async with LanHarness() as h:
        client = await h.display(address, origin=origin)
        assert not client.accepted
        assert h.ha.subscriptions == [] and h.ha.service_calls == []
        assert h.gateway._sessions == set()


@async_test
async def test_session_limit_preserves_identity_and_reader_has_no_command_authority() -> None:
    async with LanHarness() as h:
        a, b, excess = await h.display(), await h.display(), await h.display(view=None)
        assert a.accepted and b.accepted and not excess.accepted
        reader = await h.display(READER)
        snap = of_type(reader.drain(), "snapshot")[-1]
        assert snap["available"] and "grants" not in snap
        await reader.send(command(snap["epoch"]))
        assert statuses(reader) == ["rejected"]
        assert h.ha.service_calls == []


@async_test
async def test_grants_follow_room_epochs_and_cannot_follow_a_shared_entity_or_home() -> None:
    async with LanHarness() as h:
        client = await h.display()
        first = of_type(client.drain(), "snapshot")[-1]
        assert first["grants"] == sorted(h.config.policy.actions)
        for i, view in enumerate((OTHER, "home", ROOM)):
            await client.send({"type": "view", "requestId": f"view-{i}", "viewId": view})
            snap = of_type(client.drain(), "snapshot")[-1]
            assert snap["epoch"] > first["epoch"]
            if view == ROOM:
                assert snap["grants"] == first["grants"]
            else:
                assert "grants" not in snap
                await client.send(command(snap["epoch"], request=f"wrong-room-{i}"))
                assert statuses(client) == ["rejected"]
        await client.send(command(first["epoch"], request="stale"))
        assert statuses(client) == ["rejected"]
        assert h.ha.service_calls == []


@pytest.mark.parametrize(("entity", "suffix", "args", "domain", "service", "data", "event"), [
    (LAMP, ".set", {"on": False}, "light", "turn_off", None, {"s": "off"}),
    (FAN, ".set", {"on": False}, "fan", "turn_off", None, {"s": "off"}),
    (LAMP, ".level", {"percent": 25}, "light", "turn_on", {"brightness": 64}, {"s": "on", "a": {"brightness": 64}}),
    (FAN, ".level", {"percent": 50}, "fan", "set_percentage", {"percentage": 50}, {"s": "on", "a": {"percentage": 50}}),
])
@async_test
async def test_fixed_ha_dispatch_requires_actual_context_correlated_confirmation(
    entity: str, suffix: str, args: dict[str, Any], domain: str, service: str,
    data: dict[str, int] | None, event: dict[str, Any],
) -> None:
    async with LanHarness() as h:
        client = await h.display()
        snap = of_type(client.drain(), "snapshot")[-1]
        h.ha.ack_context = "ctx-lan-approved"
        await client.send(command(snap["epoch"], entity, suffix, args))
        await h.clock.advance(0)
        assert statuses(client) == ["accepted"]
        (call,) = h.ha.service_calls
        assert call["domain"] == domain and call["service"] == service
        assert call["target"] == {"entity_id": entity}
        assert call.get("service_data") == data
        h.ha.push_raw_event({"c": {entity: {"+": event | {"c": "ctx-unrelated"}}}})
        await h.clock.advance(0)
        assert statuses(client) == []
        h.ha.push_raw_event({"c": {entity: {"+": event | {"c": "ctx-lan-approved"}}}})
        await h.clock.advance(0)
        assert statuses(client) == ["confirmed"]


@pytest.mark.parametrize(("entity", "suffix", "args"), [
    (SPARE, ".set", {"on": True}), (SWITCH, ".set", {"on": True}),
    (LAMP, ".set", {"on": False, "entity": SPARE}), (LAMP, ".set", {"on": 0}),
    (LAMP, ".level", {"percent": True}), (LAMP, ".level", {"percent": 101}),
    (LAMP, ".level", {"percent": 50}),  # unchanged 128/255 reading
])
@async_test
async def test_ungranted_targets_and_malformed_or_unchanged_intents_have_no_side_effects(
    entity: str, suffix: str, args: Any,
) -> None:
    async with LanHarness() as h:
        client = await h.display()
        snap = of_type(client.drain(), "snapshot")[-1]
        await client.send(command(snap["epoch"], entity, suffix, args))
        assert statuses(client) == ["rejected"]
        assert h.ha.service_calls == []


@async_test
async def test_uninitialized_and_disconnected_sessions_omit_grants_and_refuse_commands() -> None:
    async with LanHarness() as h:
        h.ha.hold_sub_events = True
        client = await h.display()
        for snap in of_type(client.drain(), "snapshot"):
            assert not snap["available"] and "grants" not in snap
            await client.send(command(snap["epoch"], request="not-ready"))
            assert statuses(client) == ["error"]
        assert h.ha.service_calls == []
        h.ha.hold_sub_events = False
        h.ha.release_sub_events()
        await h.clock.advance(0)
        ready = of_type(client.drain(), "snapshot")[-1]
        assert ready["grants"]
        h.ha.go_down()
        await h.clock.advance(0)
        await client.send(command(ready["epoch"], request="disconnected"))
        assert "error" in statuses(client)
        assert h.ha.service_calls == []


def test_lan_fan_levels_use_live_discrete_steps_without_changing_isolated_compilers() -> None:
    assert fan_percentages(16.66666667) == (0, 16, 33, 50, 66, 83, 100)
    assert fan_percentages(16.6667) == (0, 16, 33, 50, 66, 83, 100)
    assert fan_percentages(25) == (0, 25, 50, 75, 100)
    action = compiled().policy.actions[item_key(ROOM, FAN) + ".level"]
    value = {"state": "on", "attributes": {"percentage": 33, "percentage_step": 16.66666667}}
    assert {percent for percent in range(101) if action.admits({"percent": percent}, value)} == {0, 16, 50, 66, 83, 100}
    assert "percentage_step" in compiled().policy.features[item_key(ROOM, FAN)].attributes


@pytest.mark.parametrize("raw", [None, True, "16.6667", 0, -1, 101, 0.5, 13, float("inf"), float("nan")])
def test_invalid_fan_step_metadata_never_guesses_setpoints(raw: object) -> None:
    assert fan_percentages(raw) is None


@pytest.mark.parametrize(("percent", "attrs"), [
    (40, {"percentage": 33, "percentage_step": 16.66666667}),
    (50, {"percentage": 33}), (50, {"percentage": 33, "percentage_step": True}),
    (50, {"percentage": 30, "percentage_step": 16.66666667}),
])
@async_test
async def test_unsupported_fan_setpoints_or_missing_metadata_dispatch_nothing(percent: int, attrs: dict[str, Any]) -> None:
    h = LanHarness()
    h.ha.attributes[FAN] = attrs
    async with h:
        client = await h.display()
        snap = of_type(client.drain(), "snapshot")[-1]
        await client.send(command(snap["epoch"], FAN, ".level", {"percent": percent}))
        assert statuses(client) == ["rejected"]
        assert h.ha.service_calls == []


def test_refreshed_bindings_keep_exact_scope_and_require_corrected_grants() -> None:
    data = binding()
    room = "rooms/study-foyer"
    old = "scene.laundry_gateway_study_open"
    new = "scene.laundry_gateway_office_open"
    spa = "binary_sensor.westford_spa_transport_connection"
    current = "binary_sensor.back_yard_westford_spa_transport_connection"
    for view, entity in (("rooms/back-yard", spa), *((room, old.removesuffix("open") + op)
                                                   for op in ("open", "tilt_open", "close"))):
        data["views"][view].append({
            "id": item_key(view, entity), "entity": entity, "label": "Reading",
            "group": "sensors" if view != room else "scenes", "attributes": [],
        })
    doc = approval() | {"refresh_room_sources": True, "device_grants": [
        grant(new, room) | {"actions": ["scene_activate"]},
    ]}
    policy = compile_lan_controls(data, identities(), doc).policy
    assert new in policy.entity_ids and current in policy.entity_ids
    assert old not in policy.entity_ids and spa not in policy.entity_ids
    assert old in load_policy(data).entity_ids
    assert item_key(room, new) + ".activate" in policy.actions
    assert project_view(policy, room, {new: "unknown"}, {})[item_key(room, new)]["label"] == "Study · Open"
    with pytest.raises(PolicyError):
        compile_lan_controls(data, identities(), doc | {"refresh_room_sources": 1})
    with pytest.raises(PolicyError):
        compile_lan_controls(data, identities(), doc | {"device_grants": [
            grant(old, room) | {"actions": ["scene_activate"]},
        ]})
    data["views"][room].pop()
    with pytest.raises(PolicyError):
        compile_lan_controls(data, identities(), doc)
