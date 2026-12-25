"""Exact device capabilities and actual context-correlated synthetic observations."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import pytest

from panel_gateway.connected import VIEW_IDS, load_policy, project_view
from panel_gateway.device_controls import (
    KNOWN_SHADE_SCENES,
    TemperatureCall,
    compile_device_controls,
)
from panel_gateway.lan_controls import compile_lan_controls
from panel_gateway.policy import PolicyError
from panel_gateway.room_power import item_key
from tests.harness import async_test, of_type
from tests.test_lan_controls import (
    FIRST,
    READER,
    LanHarness,
    approval,
    identities,
    statuses,
)
from tests.test_room_device_policy import LAMP, OTHER, ROOM, SWITCH, binding, grant

SHADE = "cover.kitchen_shade"
GARAGE = "cover.ratgdov25i_4a0325_door"
THERMOSTAT = "climate.fixture_thermostat"
PLAYER = "media_player.fixture_speaker"
SCENE = "scene.laundry_gateway_kitchen_open"


def device_binding() -> dict[str, Any]:
    data = binding()
    rows = [
        (SHADE, "covers", ["device_class", "current_position"]),
        (GARAGE, "covers", ["device_class", "current_position"]),
        (THERMOSTAT, "climate", ["temperature", "current_temperature"]),
        (PLAYER, "media", ["volume_level", "media_title"]),
        (SCENE, "scenes", []),
    ]
    for entity, group, attrs in rows:
        data["views"][ROOM].append({
            "id": item_key(ROOM, entity), "entity": entity, "label": "Fixture device", "group": group, "attributes": attrs,
        })
    for entity, group, attrs in ((THERMOSTAT, "climate", ["temperature"]), (PLAYER, "music", ["volume_level"])):
        data["views"]["home"].append({
            "id": item_key("home", entity), "entity": entity, "label": "Fixture device", "group": group, "attributes": attrs,
        })
    return data


def device_grant(entity: str, actions: list[str], view: str = ROOM) -> dict[str, Any]:
    return grant(entity, view) | {"actions": actions}


def device_approval() -> dict[str, Any]:
    return approval() | {"device_grants": [
        device_grant(SHADE, ["shade_open", "shade_close", "shade_stop"]),
        device_grant(SWITCH, ["switch_power"]),
        *(device_grant(THERMOSTAT, ["temperature"], view) for view in (ROOM, "home")),
        *(device_grant(PLAYER, ["play", "pause", "volume"], view) for view in (ROOM, "home")),
    ]}


def harness() -> LanHarness:
    h = LanHarness(compile_lan_controls(device_binding(), identities(), device_approval()))
    h.ha.states.update({SHADE: "closed", GARAGE: "closed", THERMOSTAT: "heat", PLAYER: "paused"})
    h.ha.attributes = {
        **h.ha.attributes, SHADE: {"device_class": "shade", "current_position": 0},
        THERMOSTAT: {"temperature": 70, "current_temperature": 69}, PLAYER: {"volume_level": 0.3},
    }
    return h


def intent(epoch: int, entity: str, action: str, args: Any, view: str = ROOM, request: str = "device") -> dict[str, Any]:
    return {
        "type": "command", "requestId": request, "epoch": epoch,
        "actionId": item_key(view, entity) + "." + action, "args": args,
    }


def test_device_capabilities_are_independent_and_do_not_change_read_projections() -> None:
    data = device_binding()
    policy = compile_device_controls(data, device_approval()["device_grants"])
    expected = {
        item_key(ROOM, SHADE) + "." + suffix for suffix in ("shade_open", "shade_close", "shade_stop")
    } | {item_key(ROOM, SWITCH) + ".set"} | {
        item_key(view, THERMOSTAT) + ".temperature" for view in (ROOM, "home")
    } | {item_key(view, PLAYER) + "." + suffix for view in (ROOM, "home") for suffix in ("play", "pause", "volume")}
    assert set(policy.actions) == expected
    assert all(a.require_context and a.reserve_target for a in policy.actions.values())
    assert not policy.features[item_key(ROOM, GARAGE)].actions
    assert not policy.features[item_key(ROOM, LAMP)].actions
    for view in VIEW_IDS:
        assert project_view(policy, view, {}, {}) == project_view(load_policy(data), view, {}, {})
    temperature = policy.actions[item_key(ROOM, THERMOSTAT) + ".temperature"]
    assert temperature.service_call({"step": 21}).service_data() == {"temperature": 70.5}
    with pytest.raises(PolicyError):
        temperature.service_call({"step": 41})
    assert not TemperatureCall("climate", "set_temperature", THERMOSTAT, step=True).well_formed
    assert not TemperatureCall("climate", "set_temperature", THERMOSTAT, step=41).well_formed


@pytest.mark.parametrize("view", [ROOM, "home"])
def test_all_volume_percentages_survive_json_and_integration_truncation_with_fixed_allowlist(view: str) -> None:
    policy = compile_device_controls(device_binding(), [device_grant(PLAYER, ["volume"], view)])
    action = policy.actions[item_key(view, PLAYER) + ".volume"]
    calls = set()
    for percent in range(101):
        call = action.service_call({"percent": percent})
        calls.add(call)
        assert (call.domain, call.service, call.entity_id) == ("media_player", "volume_set", PLAYER)
        assert call.well_formed
        payload = json.loads(json.dumps(call.service_data()))
        assert set(payload) == {"volume_level"}
        level = payload["volume_level"]
        assert isinstance(level, float) and 0 <= level <= 1
        assert int(level * 100) == percent
        baseline = percent / 100
        if int(baseline * 100) == percent:
            assert level == baseline
        else:
            assert level > baseline and math.nextafter(level, -math.inf) == baseline
    assert len(calls) == 101 and calls == action.allowed_calls
    assert action.require_context and action.reserve_target
    assert action.confirm_attributes == frozenset({"volume_level"})


@pytest.mark.parametrize("bad", [
    None, {}, [device_grant(GARAGE, ["shade_open"])],
    [device_grant("cover.fixture_arbitrary", ["shade_open"])],
    [device_grant(SHADE, ["shade_open"], "home")], [device_grant(SWITCH, ["shade_open"])],
    [device_grant(SHADE, ["shade_open", "shade_open"])], [device_grant(SHADE, [])],
    [device_grant(SHADE, ["shade_open"]) | {"service": "open_cover"}],
    [device_grant(SHADE, ["scene"])], [device_grant(THERMOSTAT, ["mode"])],
    [device_grant(THERMOSTAT, ["temperature"]) | {"key": item_key(OTHER, THERMOSTAT)}],
    [device_grant(PLAYER, ["play"]), device_grant(PLAYER, ["pause"])],
])
def test_broadened_malformed_or_cross_domain_device_grants_fail_closed(bad: object) -> None:
    with pytest.raises(PolicyError):
        compile_device_controls(device_binding(), bad)


@pytest.mark.parametrize(("entity", "action", "args", "initial", "attrs", "service", "data", "event"), [
    (SHADE, "shade_open", {}, "closed", {}, "open_cover", None, {"s": "opening"}),
    (SHADE, "shade_close", {}, "open", {}, "close_cover", None, {"s": "closing"}),
    (SHADE, "shade_stop", {}, "opening", {}, "stop_cover", None, {"s": "open"}),
    (SWITCH, "set", {"on": True}, "off", {}, "turn_on", None, {"s": "on"}),
    (THERMOSTAT, "temperature", {"step": 21}, "heat", {"temperature": 70}, "set_temperature", {"temperature": 70.5}, {"s": "heat", "a": {"temperature": 70.5}}),
    (PLAYER, "play", {}, "paused", {}, "media_play", None, {"s": "playing"}),
    (PLAYER, "pause", {}, "playing", {}, "media_pause", None, {"s": "paused"}),
    (PLAYER, "volume", {"percent": 35}, "paused", {"volume_level": 0.3}, "volume_set", {"volume_level": 0.35}, {"s": "paused", "a": {"volume_level": 0.35}}),
])
@async_test
async def test_device_dispatch_is_fixed_and_ack_is_not_confirmation(
    entity: str, action: str, args: dict[str, Any], initial: str, attrs: dict[str, Any],
    service: str, data: dict[str, float] | None, event: dict[str, Any],
) -> None:
    h = harness()
    h.ha.states[entity] = initial
    h.ha.attributes[entity] = attrs
    async with h:
        client = await h.display()
        snap = of_type(client.drain(), "snapshot")[-1]
        assert item_key(ROOM, entity) + "." + action in snap["grants"]
        h.ha.ack_context = "ctx-device-request"
        await client.send(intent(snap["epoch"], entity, action, args))
        await h.clock.advance(0)
        assert statuses(client) == ["accepted"]
        (call,) = h.ha.service_calls
        assert call["domain"] == entity.split(".")[0] and call["service"] == service
        assert call["target"] == {"entity_id": entity} and call.get("service_data") == data
        h.ha.push_raw_event({"c": {entity: {"+": event | {"c": "ctx-unrelated"}}}})
        await h.clock.advance(0)
        assert statuses(client) == []
        h.ha.push_raw_event({"c": {entity: {"+": event | {"c": "ctx-device-request"}}}})
        await h.clock.advance(0)
        assert statuses(client) == ["confirmed"]


@pytest.mark.parametrize(("entity", "action", "args", "answer"), [
    # Its display waits minutes for a report after an "error", so a refusal must not read like one.
    (THERMOSTAT, "temperature", {"step": 21}, "rejected"),
    (SWITCH, "set", {"on": True}, "error"),
])
@async_test
async def test_a_refusal_by_home_assistant_is_no_late_report(entity: str, action: str, args: dict[str, Any], answer: str) -> None:
    h = harness()
    h.ha._ack = lambda conn, msg: conn.push({"id": msg["id"], "type": "result", "success": False})  # type: ignore[method-assign]
    async with h:
        client = await h.display()
        snap = of_type(client.drain(), "snapshot")[-1]
        await client.send(intent(snap["epoch"], entity, action, args))
        await h.clock.advance(0)
        assert statuses(client) == [answer]
        assert len(h.ha.service_calls) == 1


@pytest.mark.parametrize(("view", "mode", "observed", "step"), [
    ("home", "heat", 69.2, 18), ("home", "cool", 69.2, 19),
    (ROOM, "heat", 60.01, 0), (ROOM, "cool", 79.99, 40),
])
@async_test
async def test_off_grid_temperature_observations_dispatch_exact_steps_and_wait_for_exact_confirmation(
    view: str, mode: str, observed: float, step: int,
) -> None:
    h = harness()
    h.ha.states[THERMOSTAT] = mode
    h.ha.attributes[THERMOSTAT] = {"temperature": observed}
    async with h:
        client = await h.display(FIRST, view)
        snap = of_type(client.drain(), "snapshot")[-1]
        assert h.ha.service_calls == []
        h.ha.ack_context = "ctx-off-grid"
        await client.send(intent(snap["epoch"], THERMOSTAT, "temperature", {"step": step}, view))
        await h.clock.advance(0)
        assert statuses(client) == ["accepted"]
        (call,) = h.ha.service_calls
        target = 60 + step / 2
        assert call["service_data"] == {"temperature": target}
        h.ha.push_raw_event({"c": {THERMOSTAT: {"+": {"a": {"temperature": observed}, "c": "ctx-off-grid"}}}})
        await h.clock.advance(0)
        assert statuses(client) == []
        h.ha.push_raw_event({"c": {THERMOSTAT: {"+": {"a": {"temperature": target}, "c": "ctx-unrelated"}}}})
        await h.clock.advance(0)
        assert statuses(client) == []
        h.ha.push_raw_event({"c": {THERMOSTAT: {"+": {"a": {"temperature": target}, "c": "ctx-off-grid"}}}})
        await h.clock.advance(0)
        assert statuses(client) == ["confirmed"]


@pytest.mark.parametrize(("entity", "action", "args", "attributes"), [
    (THERMOSTAT, "temperature", {"step": 21}, {"temperature": 70.5}),
    (PLAYER, "volume", {"percent": 35}, {"volume_level": 0.35}),
])
@async_test
async def test_fresh_device_attribute_delta_inherits_prior_call_context(
    entity: str, action: str, args: dict[str, Any], attributes: dict[str, Any],
) -> None:
    async with harness() as h:
        client = await h.display()
        snap = of_type(client.drain(), "snapshot")[-1]
        h.ha.ack_context = "ctx-compact-device"
        await client.send(intent(snap["epoch"], entity, action, args))
        assert statuses(client) == ["accepted"]
        h.ha.push_raw_event({"c": {entity: {"+": {"c": "ctx-compact-device"}}}})
        await h.clock.advance(0)
        assert statuses(client) == []
        h.ha.push_raw_event({"c": {entity: {"+": {"a": attributes}}}})
        await h.clock.advance(0)
        assert statuses(client) == ["confirmed"]


@async_test
async def test_home_grants_keep_readers_and_other_views_unprivileged() -> None:
    async with harness() as h:
        granted, reader = await h.display(FIRST, "home"), await h.display(READER, "home")
        snap, ro = of_type(granted.drain(), "snapshot")[-1], of_type(reader.drain(), "snapshot")[-1]
        assert snap["grants"] == sorted(
            {item_key("home", THERMOSTAT) + ".temperature"} | {item_key("home", PLAYER) + "." + suffix for suffix in ("play", "pause", "volume")}
        )
        assert "grants" not in ro
        await reader.send(intent(ro["epoch"], THERMOSTAT, "temperature", {"step": 21}, "home"))
        assert statuses(reader) == ["rejected"]
        await granted.send(intent(snap["epoch"], THERMOSTAT, "temperature", {"step": 21}))
        assert statuses(granted) == ["rejected"]
        assert h.ha.service_calls == []


@pytest.mark.parametrize(("entity", "action", "args", "state", "attrs"), [
    (SHADE, "shade_open", {}, "open", {}), (SHADE, "shade_stop", {}, "unknown", {}), (SHADE, "shade_stop", {}, "unavailable", {}),
    (SHADE, "shade_open", {}, "closed", {"device_class": "garage"}),
    *((SHADE, "shade_stop", {}, state, {"device_class": entry}) for entry in ("garage", "door", "gate") for state in ("open", "closed", "opening")),
    (THERMOSTAT, "temperature", {"step": 21}, "off", {"temperature": 70}),
    (THERMOSTAT, "temperature", {"step": 21}, "heat_cool", {"temperature": 70}),
    (THERMOSTAT, "temperature", {"step": 21}, "heat", {"temperature": 20}),
    (THERMOSTAT, "temperature", {"step": 21}, "cool", {"temperature": 59.9}),
    (THERMOSTAT, "temperature", {"step": 21}, "heat", {"temperature": 80.1}),
    (THERMOSTAT, "temperature", {"step": 21}, "cool", {"temperature": math.nan}),
    (THERMOSTAT, "temperature", {"step": 21}, "heat", {"temperature": math.inf}),
    (THERMOSTAT, "temperature", {"step": 21}, "heat", {"temperature": True}),
    (THERMOSTAT, "temperature", {"step": 21}, "heat", {}),
    (THERMOSTAT, "temperature", {"step": 41}, "heat", {"temperature": 70}),
    (THERMOSTAT, "temperature", {"step": True}, "heat", {"temperature": 70}),
    (THERMOSTAT, "temperature", {"step": 20.5}, "heat", {"temperature": 69.2}),
    (THERMOSTAT, "temperature", {"step": -1}, "cool", {"temperature": 69.2}),
    (THERMOSTAT, "temperature", {"step": 20}, "heat", {"temperature": 70}),
    (PLAYER, "play", {}, "buffering", {}), (PLAYER, "pause", {}, "paused", {}),
    (PLAYER, "volume", {"percent": 35}, "buffering", {"volume_level": 0.3}),
    (PLAYER, "volume", {"percent": 35}, "paused", {}),
    (PLAYER, "volume", {"percent": 30}, "paused", {"volume_level": 0.3}),
])
@async_test
async def test_unsafe_unknown_unchanged_or_malformed_intents_have_no_side_effects(
    entity: str, action: str, args: dict[str, Any], state: str, attrs: dict[str, Any],
) -> None:
    h = harness()
    h.ha.states[entity], h.ha.attributes[entity] = state, attrs
    async with h:
        client = await h.display()
        snap = of_type(client.drain(), "snapshot")[-1]
        await client.send(intent(snap["epoch"], entity, action, args))
        assert statuses(client) == ["rejected"]
        assert h.ha.service_calls == []


@async_test
async def test_scene_timestamp_and_other_entity_cannot_confirm_shade_motion() -> None:
    async with harness() as h:
        client = await h.display()
        snap = of_type(client.drain(), "snapshot")[-1]
        h.ha.ack_context = "ctx-shade"
        await client.send(intent(snap["epoch"], SHADE, "shade_open", {}))
        assert statuses(client) == ["accepted"]
        h.ha.push_raw_event({"a": {"scene.fixture_shade": {"s": "2026-12-22T12:00:00+00:00", "c": "ctx-shade"}}})
        h.ha.push_raw_event({"c": {GARAGE: {"+": {"s": "opening", "c": "ctx-shade"}}}})
        await h.clock.advance(0)
        assert statuses(client) == []
        timeout = h.config.policy.actions[item_key(ROOM, SHADE) + ".shade_open"].confirm_timeout
        assert timeout == 25
        results = of_type(await h.tick(client, timeout + 0.1), "result")
        assert [message["status"] for message in results] == ["error"]


@async_test
async def test_stop_on_a_shade_that_reports_its_movement_ends_the_move_only_with_its_own_observation() -> None:
    async with harness() as h:
        client = await h.display()
        snap = of_type(client.drain(), "snapshot")[-1]
        h.ha.ack_context = "ctx-opening"
        await client.send(intent(snap["epoch"], SHADE, "shade_open", {}, request="open"))
        assert statuses(client) == ["accepted"]
        # Its remote moves it too: HA says opening, but nothing shows that this Open did it.
        h.ha.push_raw_event({"c": {SHADE: {"+": {"s": "opening", "c": "ctx-unrelated"}}}})
        await h.clock.advance(0)
        assert statuses(client) == []
        h.ha.ack_context = "ctx-stopping"
        await client.send(intent(snap["epoch"], SHADE, "shade_stop", {}, request="stop"))
        assert statuses(client) == ["accepted"]
        await client.send(intent(snap["epoch"], SHADE, "shade_close", {}, request="reverse"))
        await client.send(intent(snap["epoch"], SHADE, "shade_stop", {}, request="again"))
        assert statuses(client) == ["rejected", "rejected"]
        h.ha.push_raw_event({"c": {SHADE: {"+": {"s": "open", "c": "ctx-unrelated"}}}})
        await h.clock.advance(0)
        assert statuses(client) == []
        h.ha.push_raw_event({"c": {SHADE: {"+": {"s": "open", "c": "ctx-stopping"}}}})
        await h.clock.advance(0)
        assert sorted(statuses(client)) == ["confirmed", "interrupted"]
        assert [call["service"] for call in h.ha.service_calls] == ["open_cover", "stop_cover"]


@async_test
async def test_observed_movement_frees_the_shade_before_stop() -> None:
    async with harness() as h:
        client = await h.display()
        snap = of_type(client.drain(), "snapshot")[-1]
        h.ha.ack_context = "ctx-opening"
        await client.send(intent(snap["epoch"], SHADE, "shade_open", {}, request="open"))
        h.ha.push_raw_event({"c": {SHADE: {"+": {"s": "opening", "c": "ctx-opening"}}}})
        await h.clock.advance(0)
        assert statuses(client) == ["accepted", "confirmed"]
        h.ha.ack_context = "ctx-stopping"
        await client.send(intent(snap["epoch"], SHADE, "shade_stop", {}, request="stop"))
        assert statuses(client) == ["accepted"]
        h.ha.push_raw_event({"c": {SHADE: {"+": {"s": "open", "c": "ctx-stopping"}}}})
        await h.clock.advance(0)
        assert statuses(client) == ["confirmed"]


@pytest.mark.parametrize("state", ["open", "closed"])
@async_test
async def test_shade_stop_works_while_ha_reports_only_an_end_state(state: str) -> None:
    h = harness()
    h.ha.states[SHADE] = state
    async with h:
        client = await h.display()
        snap = of_type(client.drain(), "snapshot")[-1]
        h.ha.apply_service_calls = False  # HA has nothing new to report about a shade at rest
        await client.send(intent(snap["epoch"], SHADE, "shade_stop", {}))
        assert statuses(client) == ["accepted", "confirmed"]
        assert [call["service"] for call in h.ha.service_calls] == ["stop_cover"]
        # The target is free again at once, so the shade can be moved straight away.
        await client.send(intent(snap["epoch"], SHADE, "shade_close" if state == "open" else "shade_open", {}, request="next"))
        assert statuses(client) == ["accepted"]


@async_test
async def test_a_shades_stop_keeps_its_place_in_the_line() -> None:
    h = harness()
    h.ha.states[SHADE] = "closing"
    async with h:
        client = await h.display()
        snap = of_type(client.drain(), "snapshot")[-1]
        h.ha.hold_acks = True
        await client.send(intent(snap["epoch"], PLAYER, "play", {}, request="play"))
        await client.send(intent(snap["epoch"], SHADE, "shade_stop", {}, request="stop"))
        await h.clock.advance(1)
        assert [call["service"] for call in h.ha.service_calls] == ["media_play"]
        h.ha.release_acks()
        await h.clock.advance(0)
        assert [call["service"] for call in h.ha.service_calls] == ["media_play", "stop_cover"]


@async_test
async def test_stop_on_a_moving_shade_still_waits_for_its_own_observation() -> None:
    h = harness()
    h.ha.states[SHADE] = "closing"
    async with h:
        client = await h.display()
        snap = of_type(client.drain(), "snapshot")[-1]
        h.ha.ack_context, h.ha.apply_service_calls = "ctx-stop", False
        await client.send(intent(snap["epoch"], SHADE, "shade_stop", {}))
        assert statuses(client) == ["accepted"]
        h.ha.push_raw_event({"c": {SHADE: {"+": {"s": "open", "c": "ctx-unrelated"}}}})
        await h.clock.advance(0)
        assert statuses(client) == []


def test_shade_scene_provenance_preserves_verified_study_replacements() -> None:
    root = Path(__file__).resolve().parents[3] / "home-assistant/cards/unifi-connect/dock-bar"
    pages = {
        "rooms/kitchen-dining": "kitchen", "rooms/living-room": "livingroom", "rooms/study-foyer": "study-foyer",
        "rooms/primary": "primary", "rooms/kids-bedrooms": "kids", "rooms/bed-bath-beyond": "bbb",
        "rooms/entrance": "entrance", "rooms/cloffice": "cloffice",
    }
    assert len(KNOWN_SHADE_SCENES) == 37
    study_replacements = {
        ("rooms/study-foyer", "scene.laundry_gateway_office_open"),
        ("rooms/study-foyer", "scene.laundry_gateway_office_tilt_open"),
        ("rooms/study-foyer", "scene.laundry_gateway_office_close"),
    }
    assert {(view, entity) for view, entity in KNOWN_SHADE_SCENES if view == "rooms/study-foyer"} == study_replacements
    for view, entity in KNOWN_SHADE_SCENES:
        if view == "rooms/study-foyer":
            continue  # Verified Office replacements supersede the copied Study dashboard IDs.
        assert f"entity: {entity}\n" in (root / f"{pages[view]}-page-card.yaml").read_text()
    policy = compile_device_controls(device_binding(), [device_grant(SCENE, ["scene_activate"])])
    (action,) = policy.actions.values()
    assert action.action_id == item_key(ROOM, SCENE) + ".activate"
    (call,) = action.allowed_calls
    assert (call.domain, call.service, call.entity_id) == ("scene", "turn_on", SCENE)
    assert call.service_data() is None
    assert policy.unknown_calls == frozenset({call})
    assert policy.confirm_state_entities == frozenset({SCENE})
    assert not load_policy(device_binding()).actions


def test_verified_study_replacements_compile_exact_calls_and_allow_never_fired_scenes() -> None:
    data = device_binding()
    view = "rooms/study-foyer"
    entities = (
        "scene.laundry_gateway_office_open",
        "scene.laundry_gateway_office_tilt_open",
        "scene.laundry_gateway_office_close",
    )
    for entity in entities:
        data["views"][view].append({
            "id": item_key(view, entity), "entity": entity, "label": "Study shade scene", "group": "scenes", "attributes": [],
        })
    policy = compile_device_controls(data, [device_grant(entity, ["scene_activate"], view) for entity in entities])
    assert len(policy.actions) == 3
    assert {call.entity_id for call in policy.unknown_calls} == set(entities)
    for entity in entities:
        action = policy.actions[item_key(view, entity) + ".activate"]
        assert action.allow_unknown and action.permits({}, "unknown")
        assert action.require_context and action.confirm_state
        call = action.service_call({})
        assert (call.domain, call.service, call.entity_id) == ("scene", "turn_on", entity)
        assert not action.confirm({}, {"state": None, "unknown": True})
    stale = "scene.laundry_gateway_study_open"
    data["views"][view].append({
        "id": item_key(view, stale), "entity": stale, "label": "Stale Study scene", "group": "scenes", "attributes": [],
    })
    with pytest.raises(PolicyError, match="^device_kind$"):
        compile_device_controls(data, [device_grant(stale, ["scene_activate"], view)])


@pytest.mark.parametrize("view", [ROOM, OTHER])
def test_scene_grants_refuse_unlisted_scene_or_wrong_room_even_when_bound(view: str) -> None:
    data = device_binding()
    entity = "scene.fixture_arbitrary" if view == ROOM else SCENE
    data["views"][view].append({
        "id": item_key(view, entity), "entity": entity, "label": "Fixture scene", "group": "scenes", "attributes": [],
    })
    with pytest.raises(PolicyError, match="^device_kind$"):
        compile_device_controls(data, [device_grant(entity, ["scene_activate"], view)])


@async_test
async def test_scene_confirms_only_its_own_correlated_activation_timestamp_without_position_claim() -> None:
    private = device_approval()
    private["device_grants"].append(device_grant(SCENE, ["scene_activate"]))
    h = LanHarness(compile_lan_controls(device_binding(), identities(), private))
    h.ha.states.update({SCENE: "2026-12-22T12:00:00+00:00", SHADE: "closed"})
    async with h:
        client = await h.display()
        snap = of_type(client.drain(), "snapshot")[-1]
        assert item_key(ROOM, SCENE) + ".activate" in snap["grants"]
        h.ha.ack_context = "ctx-scene-activation"
        await client.send(intent(snap["epoch"], SCENE, "activate", {}))
        await h.clock.advance(0)
        assert statuses(client) == ["accepted"]
        (call,) = h.ha.service_calls
        assert call["target"] == {"entity_id": SCENE} and call["service"] == "turn_on"
        for delta in ({"c": "ctx-scene-activation"}, {"a": {"friendly_name": "Fixture"}, "c": "ctx-scene-activation"}):
            h.ha.push_raw_event({"c": {SCENE: {"+": delta}}})
            await h.clock.advance(0)
            assert statuses(client) == []  # no newly reported activation timestamp
        h.ha.push_raw_event({"c": {SHADE: {"+": {"s": "opening", "c": "ctx-scene-activation"}}}})
        h.ha.push_raw_event({"c": {SCENE: {"+": {"s": "2026-12-22T12:01:00+00:00", "c": "ctx-unrelated"}}}})
        await h.clock.advance(0)
        assert statuses(client) == []
        h.ha.push_raw_event({"c": {SCENE: {"+": {"s": "not-a-time", "c": "ctx-scene-activation"}}}})
        await h.clock.advance(0)
        assert statuses(client) == []
        h.ha.push_raw_event({"c": {SCENE: {"+": {"s": "2026-12-22T12:02:00+00:00", "c": "ctx-scene-activation"}}}})
        await h.clock.advance(0)
        assert statuses(client) == ["confirmed"]
        session = next(s for s in h.gateway._sessions if s.identity.display_id == identities()[FIRST].display_id)
        assert session.model[item_key(ROOM, SHADE)]["state"] == "opening"
        assert session.model[item_key(ROOM, SCENE)]["kind"] == "scene"


@pytest.mark.parametrize("initial", ["unknown", "unavailable", "invalid", None])
@async_test
async def test_only_explicit_never_fired_scene_unknown_can_activate(initial: str | None) -> None:
    private = device_approval()
    private["device_grants"].append(device_grant(SCENE, ["scene_activate"]))
    h = LanHarness(compile_lan_controls(device_binding(), identities(), private))
    if initial is not None:
        h.ha.states[SCENE] = initial
    async with h:
        client = await h.display()
        snap = of_type(client.drain(), "snapshot")[-1]
        h.ha.ack_context = "ctx-first-activation"
        await client.send(intent(snap["epoch"], SCENE, "activate", {}))
        if initial != "unknown":
            assert statuses(client) == ["rejected"]
            assert h.ha.service_calls == []
            return
        assert statuses(client) == ["accepted"]
        assert h.ha.service_calls[0]["target"] == {"entity_id": SCENE}
        h.ha.push_raw_event({"c": {SCENE: {"+": {"s": "2026-12-22T12:02:00+00:00", "c": "ctx-first-activation"}}}})
        await h.clock.advance(0)
        assert statuses(client) == ["confirmed"]


@async_test
async def test_unknown_power_target_still_refuses_even_with_never_fired_scene_grant() -> None:
    private = device_approval()
    private["device_grants"].append(device_grant(SCENE, ["scene_activate"]))
    h = LanHarness(compile_lan_controls(device_binding(), identities(), private))
    h.ha.states.update({SCENE: "unknown", LAMP: "unknown"})
    async with h:
        client = await h.display()
        snap = of_type(client.drain(), "snapshot")[-1]
        await client.send(intent(snap["epoch"], LAMP, "set", {"on": True}))
        assert statuses(client) == ["rejected"]
        assert h.ha.service_calls == []


@pytest.mark.parametrize("position", [1, 50, 99.5])
def test_partial_open_shade_can_request_fully_open_without_confirming_unchanged_position(position: float) -> None:
    action = compile_device_controls(device_binding(), [device_grant(SHADE, ["shade_open"])]).actions[
        item_key(ROOM, SHADE) + ".shade_open"
    ]
    value = {"state": "open", "attributes": {"current_position": position}}
    assert action.permits({}, "open") and action.admits({}, value)
    assert not action.confirm({}, value)
    assert not action.confirm({}, {"state": "open", "attributes": {}})
    assert action.confirm({}, {"state": "open", "attributes": {"current_position": 100}})
    assert action.confirm({}, {"state": "opening", "attributes": {}})


@pytest.mark.parametrize("position", [None, True, False, 0, 100, -1, 101, "50", float("nan"), float("inf")])
def test_shade_open_rejects_invalid_or_nonpartial_open_position(position: object) -> None:
    action = compile_device_controls(device_binding(), [device_grant(SHADE, ["shade_open"])]).actions[
        item_key(ROOM, SHADE) + ".shade_open"
    ]
    assert not action.admits({}, {"state": "open", "attributes": {"current_position": position}})


@async_test
async def test_partial_open_dispatch_needs_actual_progress_or_fully_open_position() -> None:
    h = harness()
    h.ha.states[SHADE] = "open"
    h.ha.attributes[SHADE] = {"device_class": "shade", "current_position": 50}
    async with h:
        client = await h.display()
        snap = of_type(client.drain(), "snapshot")[-1]
        h.ha.ack_context = "ctx-partial-open"
        await client.send(intent(snap["epoch"], SHADE, "shade_open", {}))
        assert statuses(client) == ["accepted"]
        (call,) = h.ha.service_calls
        assert call["target"] == {"entity_id": SHADE} and call["service"] == "open_cover"
        for delta in (
            {"s": "open", "a": {"current_position": 50}, "c": "ctx-partial-open"},
            {"c": "ctx-partial-open"},
            {"a": {"current_position": 75}, "c": "ctx-partial-open"},
        ):
            h.ha.push_raw_event({"c": {SHADE: {"+": delta}}})
            await h.clock.advance(0)
            assert statuses(client) == []
        # Attribute-only progress can reach 100 without changing HA's 'open' state.
        h.ha.push_raw_event({"c": {SHADE: {"+": {"a": {"current_position": 100}, "c": "ctx-partial-open"}}}})
        await h.clock.advance(0)
        assert statuses(client) == ["confirmed"]


@async_test
async def test_closed_shade_can_confirm_fresh_open_without_position_but_never_cached_open() -> None:
    async with harness() as h:
        client = await h.display()
        snap = of_type(client.drain(), "snapshot")[-1]
        h.ha.ack_context = "ctx-bare-open"
        await client.send(intent(snap["epoch"], SHADE, "shade_open", {}))
        assert statuses(client) == ["accepted"]
        h.ha.push_raw_event({"c": {SHADE: {"+": {"s": "open", "c": "ctx-unrelated"}}}})
        await h.clock.advance(0)
        assert statuses(client) == []
        h.ha.push_raw_event({"c": {SHADE: {"+": {"c": "ctx-bare-open"}}}})
        await h.clock.advance(0)
        assert statuses(client) == []
        h.ha.push_raw_event({"c": {SHADE: {"+": {"s": "open", "c": "ctx-bare-open"}}}})
        await h.clock.advance(0)
        assert statuses(client) == ["confirmed"]
        assert len(h.ha.service_calls) == 1


@async_test
async def test_partial_shade_never_confirms_bare_or_cached_open_even_after_wrong_context_completion() -> None:
    h = harness()
    h.ha.states[SHADE] = "open"
    h.ha.attributes[SHADE] = {"current_position": 50, "device_class": "shade"}
    async with h:
        client = await h.display()
        snap = of_type(client.drain(), "snapshot")[-1]
        h.ha.ack_context = "ctx-strict-partial"
        await client.send(intent(snap["epoch"], SHADE, "shade_open", {}))
        assert statuses(client) == ["accepted"]
        h.ha.push_raw_event({"c": {SHADE: {"+": {"s": "open", "a": {"current_position": 100}, "c": "ctx-other"}}}})
        await h.clock.advance(0)
        assert statuses(client) == []
        for delta in ({"c": "ctx-strict-partial"}, {"s": "open", "c": "ctx-strict-partial"}):
            h.ha.push_raw_event({"c": {SHADE: {"+": delta}}})
            await h.clock.advance(0)
            assert statuses(client) == []
        h.ha.push_raw_event({"c": {SHADE: {"+": {"a": {"current_position": 100}, "c": "ctx-strict-partial"}}}})
        await h.clock.advance(0)
        assert statuses(client) == ["confirmed"]


@async_test
async def test_closed_shade_confirms_on_first_correlated_open_position_without_another_context() -> None:
    async with harness() as h:
        client = await h.display()
        snap = of_type(client.drain(), "snapshot")[-1]
        h.ha.ack_context = "ctx-climbing"
        await client.send(intent(snap["epoch"], SHADE, "shade_open", {}))
        assert statuses(client) == ["accepted"]
        delta = {"s": "open", "a": {"current_position": 10}, "c": "ctx-climbing"}
        h.ha.push_raw_event({"c": {SHADE: {"+": delta}}})
        await h.clock.advance(0)
        assert statuses(client) == ["confirmed"]
        h.ha.push_raw_event({"c": {SHADE: {"+": {"a": {"current_position": 100}}}}})
        await h.clock.advance(0)
        assert not statuses(client)
        assert len(h.ha.service_calls) == 1


@async_test
async def test_partial_shade_can_climb_for_twenty_seconds_without_claiming_early_arrival() -> None:
    h = harness()
    h.ha.states[SHADE] = "open"
    h.ha.attributes[SHADE] = {"device_class": "shade", "current_position": 5}
    async with h:
        client = await h.display()
        snap = of_type(client.drain(), "snapshot")[-1]
        action = h.config.policy.actions[item_key(ROOM, SHADE) + ".shade_open"]
        assert action.confirm_timeout == 25
        assert h.config.policy.actions[item_key(ROOM, SHADE) + ".shade_close"].confirm_timeout == 25
        h.ha.ack_context = "ctx-slow-open"
        await client.send(intent(snap["epoch"], SHADE, "shade_open", {}))
        assert statuses(client) == ["accepted"]
        for position in (10, 25, 50, 75, 100):
            assert not of_type(await h.tick(client, 4), "result")
            delta = {"a": {"current_position": position}, "c": "ctx-slow-open"}
            if position == 10:
                delta["s"] = "open"
            h.ha.push_raw_event({"c": {SHADE: {"+": delta}}})
            await h.clock.advance(0)
            assert statuses(client) == (["confirmed"] if position == 100 else [])
        assert len(h.ha.service_calls) == 1


@pytest.mark.parametrize(("state", "after", "context", "answer"), [
    ("playing", 4.5, "ctx-play", "confirmed"),
    ("buffering", 1, "ctx-play", "confirmed"),
    ("idle", 1, "ctx-play", "error"),
    # HA gives a report a context of its own once the call is more than 5 s old.
    ("playing", 5.5, "ctx-new", "error"),
    ("buffering", 1, "ctx-other", "error"),
])
@async_test
async def test_play_waits_five_seconds_for_a_player_that_starts_slowly(state: str, after: float, context: str, answer: str) -> None:
    h = harness()
    h.ha.states[PLAYER] = "paused"
    waits = {name: h.config.policy.actions[f"{item_key(ROOM, entity)}.{name}"].confirm_timeout for entity, name in (
        (PLAYER, "play"), (PLAYER, "pause"), (PLAYER, "volume"), (THERMOSTAT, "temperature"),
    )}
    assert waits == {"play": 5, "pause": None, "volume": None, "temperature": None}
    async with h:
        client = await h.display()
        snap = of_type(client.drain(), "snapshot")[-1]
        h.ha.ack_context = "ctx-play"
        await client.send(intent(snap["epoch"], PLAYER, "play", {}))
        assert statuses(client) == ["accepted"]
        frames = await h.tick(client, after)
        h.ha.push_raw_event({"c": {PLAYER: {"+": {"s": state, "c": context}}}})
        frames += await h.tick(client, 5.1)
        assert [message["status"] for message in of_type(frames, "result")] == [answer]
        # The report itself is shown in every case.
        changes = [m["changes"][item_key(ROOM, PLAYER)]["state"] for m in of_type(frames, "diff")]
        assert changes == [state]
        assert len(h.ha.service_calls) == 1


@async_test
async def test_a_target_reported_at_the_next_poll_is_shown_but_no_longer_confirms() -> None:
    h = harness()
    h.ha.states[THERMOSTAT], h.ha.attributes[THERMOSTAT] = "heat", {"temperature": 70}
    async with h:
        client = await h.display()
        snap = of_type(client.drain(), "snapshot")[-1]
        h.ha.ack_context = "ctx-late"
        await client.send(intent(snap["epoch"], THERMOSTAT, "temperature", {"step": 21}))
        assert statuses(client) == ["accepted"]
        results = of_type(await h.tick(client, h.config.limits.confirm_timeout + 0.1), "result")
        assert [message["status"] for message in results] == ["error"]
        # The same target again is not a step further, and is allowed while the old one is reported.
        await client.send(intent(snap["epoch"], THERMOSTAT, "temperature", {"step": 21}, request="again"))
        assert statuses(client) == ["accepted"]
        assert [call["service_data"] for call in h.ha.service_calls] == [{"temperature": 70.5}] * 2
        await h.tick(client, 180)
        h.ha.push_raw_event({"c": {THERMOSTAT: {"+": {"a": {"temperature": 70.5}, "c": "ctx-poll"}}}})
        await h.clock.advance(0)
        frames = client.drain()
        assert not of_type(frames, "result")
        changes = [m["changes"][item_key(ROOM, THERMOSTAT)] for m in of_type(frames, "diff")]
        assert [change["attributes"]["temperature"] for change in changes] == [70.5]
