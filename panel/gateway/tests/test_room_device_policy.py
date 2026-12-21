"""Exact, independent room power/level grants; synthetic HA and ASGI only (OP1344)."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

import pytest

from panel_gateway.connected import PROFILE_ID, VIEW_IDS, load_policy, project_view
from panel_gateway.policy import Policy, PolicyError
from panel_gateway.room_levels import LevelCall, compile_room_devices
from panel_gateway.room_power import item_key
from tests.harness import SESSION_RO, Harness, async_test, of_type

_SPEC = importlib.util.spec_from_file_location(
    "op1344_bindings_compile", Path(__file__).resolve().parents[2] / "bindings" / "compile.py"
)
assert _SPEC is not None and _SPEC.loader is not None
_COMPILE: Any = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_COMPILE)

ROOM = "rooms/kitchen-dining"
OTHER = "rooms/living-room"
# Fictional IDs deliberately lack the older adapter's synthetic_ prefix.
LAMP = "light.fixture_room_lamp"
FAN = "fan.fixture_room_fan"
SPARE = "light.fixture_room_spare"
SWITCH = "switch.fixture_room_outlet"
MISGROUPED = "light.fixture_room_strip"
STATES = {LAMP: "on", FAN: "on", SPARE: "off", SWITCH: "off", MISGROUPED: "off"}
ATTRS: dict[str, dict[str, Any]] = {LAMP: {"brightness": 128}, FAN: {"percentage": 30}}


def binding() -> dict[str, Any]:
    source = {view: {f"sensor.fixture_{i}": "sensors"} for i, view in enumerate(VIEW_IDS[1:])}
    source["home"] = {"weather.fixture_home": "weather", LAMP: "music"}
    source[ROOM] = {LAMP: "lights", FAN: "fans", SPARE: "lights", SWITCH: "switches", MISGROUPED: "switches"}
    source[OTHER] = {LAMP: "lights"}
    result: dict[str, Any] = _COMPILE.compile_views({"source": source, "labels": {}})
    return result


def grant(entity: str = LAMP, view: str = ROOM) -> dict[str, str]:
    return {"view": view, "key": item_key(view, entity), "entity": entity}


def policy() -> Policy:
    grants = [grant(), grant(FAN)]
    return compile_room_devices(binding(), grants, grants)


def command(epoch: int, suffix: str, args: Any, request: str = "first") -> dict[str, Any]:
    return {
        "type": "command", "requestId": request, "epoch": epoch,
        "actionId": item_key(ROOM, LAMP) + suffix, "args": args,
    }


def results(messages: list[dict[str, Any]]) -> list[tuple[str, str]]:
    return [(m["requestId"], m["status"]) for m in of_type(messages, "result")]


def test_composed_policy_has_only_exact_independent_grants_and_unchanged_projection() -> None:
    declared, plain = policy(), load_policy(binding())
    expected = {item_key(ROOM, entity) + suffix for entity in (LAMP, FAN) for suffix in (".set", ".level")}
    assert set(declared.actions) == expected
    assert declared.profiles[PROFILE_ID].actions == expected
    assert dict(declared.views) == dict(plain.views)
    assert declared.entity_ids == plain.entity_ids
    for view in VIEW_IDS:
        assert project_view(declared, view, STATES, ATTRS) == project_view(plain, view, STATES, ATTRS)
    for entity in (LAMP, FAN):
        key = item_key(ROOM, entity)
        power, level = declared.actions[key + ".set"], declared.actions[key + ".level"]
        assert dict(power.args) == {"on": "bool"} and dict(level.args) == {"percent": "percent"}
        assert power.reserve_target and level.reserve_target
        assert power.require_context and level.require_context
        assert all(call.entity_id == entity for action in (power, level) for call in action.allowed_calls)
        assert len(level.allowed_calls) == 101
        assert all(call.well_formed for call in level.allowed_calls)
    assert declared.features[item_key(OTHER, LAMP)].actions == ()
    assert declared.features[item_key("home", LAMP)].actions == ()
    assert item_key(ROOM, LAMP) != item_key(OTHER, LAMP)
    assert all(not declared.features[item_key(ROOM, e)].actions for e in (SPARE, SWITCH, MISGROUPED))
    assert declared.actions[item_key(ROOM, LAMP) + ".level"].service_call({"percent": 50}) == LevelCall(
        "light", "turn_on", LAMP, level=128,
    )
    assert declared.actions[item_key(ROOM, FAN) + ".level"].service_call({"percent": 40}).service_data() == {
        "percentage": 40,
    }


@pytest.mark.parametrize(("power", "level"), [(False, False), (True, False), (False, True), (True, True)])
def test_one_action_never_implies_the_other(power: bool, level: bool) -> None:
    declared = compile_room_devices(binding(), [grant()] if power else [], [grant()] if level else [])
    assert set(declared.actions) == {
        item_key(ROOM, LAMP) + suffix for enabled, suffix in ((power, ".set"), (level, ".level")) if enabled
    }
    with pytest.raises(TypeError):
        declared.actions["injected"] = next(iter(policy().actions.values()))  # type: ignore[index]


@pytest.mark.parametrize("side", ["power", "level"])
@pytest.mark.parametrize(
    ("grants", "reason"),
    [
        (None, "grant_shape"),
        ((grant(),), "grant_shape"),
        ([grant() | {"action": "*"}], "grant_shape"),
        ([grant() | {"entity": "light.*"}], "grant_entity"),
        ([grant() | {"key": item_key(OTHER, LAMP)}], "grant_key"),
        ([grant(view="home")], "grant_view"),
        ([grant("light.fixture_absent")], "grant_unbound"),
        ([grant(SWITCH)], "grant_kind"),
        ([grant(MISGROUPED)], "grant_kind"),
        ([grant(), grant()], "grant_duplicate"),
    ],
)
def test_invalid_or_broadened_grants_fail_closed(side: str, grants: Any, reason: str) -> None:
    with pytest.raises(PolicyError, match=f"^{reason}$"):
        compile_room_devices(binding(), grants if side == "power" else [], grants if side == "level" else [])


def test_stale_grant_is_rejected_when_binding_removes_its_exact_entity() -> None:
    data = binding()
    data["views"][ROOM] = [item for item in data["views"][ROOM] if item["entity"] != LAMP]
    with pytest.raises(PolicyError, match="^grant_unbound$"):
        compile_room_devices(data, [grant()], [grant()])


@pytest.mark.parametrize("suffix", [".set", ".level"])
@pytest.mark.parametrize("state", [None, "", "unknown", "unavailable", "dimmed"])
def test_unknown_raw_state_never_admits_an_action(suffix: str, state: str | None) -> None:
    action = policy().actions[item_key(ROOM, LAMP) + suffix]
    args = {"on": False} if suffix == ".set" else {"percent": 25}
    assert not action.permits(args, state)


@pytest.mark.parametrize("bad", [True, False, -1, 101, 25.0, "25", None])
def test_level_arguments_never_coerce_client_input(bad: Any) -> None:
    action = policy().actions[item_key(ROOM, LAMP) + ".level"]
    with pytest.raises(PolicyError, match="^args_type$"):
        action.validate_args({"percent": bad})


@pytest.mark.parametrize("first", [".set", ".level"])
@async_test
async def test_power_and_level_reserve_the_same_exact_target_across_displays(first: str) -> None:
    h = Harness(states=STATES, policy=policy(), command_burst=10)
    h.ha.attributes = ATTRS
    h.ha.apply_service_calls = False
    h.ha.ack_context = "ctx-room-device"
    h.ha.hold_acks = True
    async with h:
        a, b = await h.client(view=ROOM), await h.client(view=ROOM)
        snap, other = a.drain()[0], b.drain()[0]
        args = {"on": False} if first == ".set" else {"percent": 25}
        second = ".level" if first == ".set" else ".set"
        opposite = {"percent": 25} if second == ".level" else {"on": False}
        await a.send(command(snap["epoch"], first, args))
        await b.send(command(other["epoch"], second, opposite, "conflict"))
        await h.clock.advance(0)
        assert results(b.drain()) == [("conflict", "rejected")]
        assert len(h.ha.service_calls) == 1
        assert h.gateway.denials == {"target_pending": 1}
        h.ha.hold_acks = False
        h.ha.release_acks()
        await h.clock.advance(0)
        assert results(a.drain()) == [("first", "accepted")]
        # A wrong context can update the model but cannot confirm or free the target.
        reading = {"s": "off"} if first == ".set" else {"s": "on", "a": {"brightness": 64}}
        h.ha.push_raw_event({"c": {LAMP: {"+": reading | {"c": "ctx-unrelated"}}}})
        await h.clock.advance(0)
        assert results(a.drain()) == []
        h.ha.push_raw_event({"c": {LAMP: {"+": reading | {"c": "ctx-room-device"}}}})
        await h.clock.advance(0)
        assert results(a.drain()) == [("first", "confirmed")]


@async_test
async def test_stale_view_ungranted_action_and_readonly_identity_make_no_calls() -> None:
    async with Harness(states=STATES, policy=policy()) as h:
        c = await h.client(view=ROOM)
        snap = c.drain()[0]
        await c.send(command(snap["epoch"] + 1, ".set", {"on": False}, "stale"))
        await c.send(command(snap["epoch"], ".missing", {"on": False}, "ungranted"))
        assert results(c.drain()) == [("stale", "rejected"), ("ungranted", "rejected")]
        ro = await h.client(token=SESSION_RO, view=ROOM)
        assert of_type(ro.drain(), "snapshot") == []
        assert h.ha.service_calls == []
