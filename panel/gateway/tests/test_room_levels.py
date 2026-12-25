"""Granted room level actions through the real gateway, test-only (OP1318).

The binding comes from the real, unmodified ``panel/bindings/compile.py``
``compile_views`` on a synthetic inventory; the policy from ``tests.room_levels``
over the unmodified ``connected.load_policy``. In-process only: mock HA, fake clock,
ASGI panel client. No network, device, HA, grant or real data.
"""

from __future__ import annotations

import dataclasses
import importlib.util
import json
from pathlib import Path
from typing import Any

import pytest

from panel_gateway.connected import PROFILE_ID, VIEW_IDS, load_policy, project_view
from panel_gateway.policy import Policy, PolicyError, ServiceCall
from panel_gateway.room_power import item_key
from tests.harness import SESSION_RO, Harness, async_test, of_type
from tests.room_levels import (
    ELIGIBLE,
    LevelCall,
    brightness_to_percent,
    compile_levels,
    display_percent,
    percent_to_brightness,
)

_SPEC = importlib.util.spec_from_file_location(
    "op1318_bindings_compile", Path(__file__).resolve().parents[2] / "bindings" / "compile.py"
)
assert _SPEC is not None and _SPEC.loader is not None
_COMPILE: Any = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_COMPILE)

KITCHEN = "rooms/kitchen-dining"
LIVING = "rooms/living-room"
LAMP = "light.synthetic_kitchen_lamp"
FAN = "fan.synthetic_kitchen_fan"
OUTLET = "switch.synthetic_kitchen_outlet"
SPARE = "light.synthetic_kitchen_spare"  # eligible but never granted
STRIP = "light.synthetic_kitchen_strip"  # a light filed under switches
TEMP = "sensor.synthetic_kitchen_temp"
REAL = "light.kitchen_lamp"  # bound, eligible, but not synthetic
LIVING_LAMP = "light.synthetic_living_lamp"
GRANTED = {LAMP: KITCHEN, FAN: KITCHEN, LIVING_LAMP: LIVING}
CTX = "ctx-level-call"
CONFIRM_WINDOW = 3.0


def inventory() -> dict[str, Any]:
    source: dict[str, dict[str, str]] = {"home": {"weather.synthetic_home": "weather", LAMP: "music"}}
    for view in VIEW_IDS[1:]:
        source[view] = {f"sensor.synthetic_{view[6:].replace('-', '_')}_temp": "sensors"}
    source[KITCHEN] = {
        LAMP: "lights", FAN: "fans", OUTLET: "switches", SPARE: "lights", STRIP: "switches",
        TEMP: "sensors", REAL: "lights",
    }
    source[LIVING] = {LIVING_LAMP: "lights"}
    return {"source": source, "labels": {}}


def binding() -> dict[str, Any]:
    result: dict[str, Any] = _COMPILE.compile_views(inventory())
    return result


def grant(entity: str, view: str | None = None, key: str | None = None) -> dict[str, str]:
    view = view or GRANTED[entity]
    return {"view": view, "key": key or item_key(view, entity), "entity": entity}


def grants() -> list[dict[str, str]]:
    return [grant(e) for e in GRANTED]


def level_policy() -> Policy:
    return compile_levels(binding(), grants())


def k(entity: str, view: str = KITCHEN) -> str:
    return item_key(view, entity)


def act(entity: str) -> str:
    return k(entity) + ".level"


STATES = {LAMP: "on", FAN: "on", OUTLET: "on", SPARE: "on", STRIP: "off", TEMP: "21", REAL: "off", LIVING_LAMP: "off"}
ATTRS: dict[str, dict[str, Any]] = {LAMP: {"brightness": 128}, FAN: {"percentage": 30}, SPARE: {"brightness": 10}}


def harness(states: dict[str, str] | None = None, attrs: dict[str, dict[str, Any]] | None = None, **limits: Any) -> Harness:
    h = Harness(states=dict(STATES if states is None else states), policy=level_policy(), **limits)
    h.ha.attributes = dict(ATTRS if attrs is None else attrs)
    h.ha.apply_service_calls = False  # the tests report HA's resulting state themselves
    return h


def cmd(epoch: int, action: str, args: Any, request_id: str = "c1") -> dict[str, Any]:
    return {"type": "command", "requestId": request_id, "epoch": epoch, "actionId": action, "args": args}


def results(msgs: list[dict[str, Any]]) -> list[tuple[str, str]]:
    return [(m["requestId"], m["status"]) for m in of_type(msgs, "result")]


def sent(h: Harness) -> list[tuple[str, str, str, dict[str, Any] | None]]:
    out = []
    for call in h.ha.service_calls:
        assert set(call) <= {"id", "type", "domain", "service", "target", "service_data"}
        assert set(call["target"]) == {"entity_id"}
        out.append((call["domain"], call["service"], call["target"]["entity_id"], call.get("service_data")))
    return out


def report(h: Harness, entity: str, context: str, state: str | None = None, **attrs: Any) -> None:
    """HA reports a change of ``entity``: state and/or attributes, under ``context``."""
    plus: dict[str, Any] = {"c": context}
    if state is not None:
        plus["s"] = state
    if attrs:
        plus["a"] = attrs
    h.ha.push_raw_event({"c": {entity: {"+": plus}}})


async def open_view(h: Harness, view: str = KITCHEN) -> tuple[Any, dict[str, Any]]:
    c = await h.client(view=view)
    (snap,) = c.drain()
    return c, snap


# --- conversion and the bounded call ----------------------------------------------------------


def test_conversions_match_math_round() -> None:
    import math

    def js_round(x: float) -> int:
        return math.floor(x + 0.5)

    for b in range(1, 256):
        assert brightness_to_percent(b) == max(1, js_round(b * 100 / 255))
    for p in range(101):
        assert percent_to_brightness(p) == js_round(p * 255 / 100)
    assert brightness_to_percent(1) == 1 and brightness_to_percent(255) == 100 and percent_to_brightness(1) == 3


@pytest.mark.parametrize(
    ("kind", "value", "shown"),
    [
        ("light", {"state": "off", "attributes": {"brightness": 200}}, 0),  # retained brightness ignored
        ("light", {"state": "off"}, 0),
        ("light", {"state": "on", "attributes": {"brightness": 128}}, 50),
        ("light", {"state": "on", "attributes": {"brightness": 1}}, 1),
        ("light", {"state": "on", "attributes": {"brightness": 255}}, 100),
        ("light", {"state": "on", "attributes": {}}, None),
        ("light", {"state": "on", "attributes": {"brightness": 0}}, None),
        ("light", {"state": "on", "attributes": {"brightness": 256}}, None),
        ("light", {"state": "on", "attributes": {"brightness": 128.0}}, None),
        ("light", {"state": "on", "attributes": {"brightness": True}}, None),
        ("light", {"state": "on", "attributes": {"brightness": "128"}}, None),
        ("light", {"state": None}, None),
        ("light", None, None),
        ("fan", {"state": "off", "attributes": {"percentage": 40}}, 0),
        ("fan", {"state": "on", "attributes": {"percentage": 40}}, 40),
        ("fan", {"state": "on", "attributes": {"percentage": 0}}, None),
        ("fan", {"state": "on", "attributes": {"percentage": 101}}, None),
        ("fan", {"state": "on"}, None),
        ("fan", {"state": "dimmed", "attributes": {"percentage": 40}}, None),
        ("switch", {"state": "on"}, None),
    ],
)
def test_display_percent(kind: str, value: Any, shown: int | None) -> None:
    assert display_percent(kind, value) == shown


@pytest.mark.parametrize(
    ("call", "ok"),
    [
        (LevelCall("light", "turn_on", LAMP, level=1), True),
        (LevelCall("light", "turn_on", LAMP, level=255), True),
        (LevelCall("light", "turn_off", LAMP), True),
        (LevelCall("fan", "set_percentage", FAN, level=100), True),
        (LevelCall("fan", "turn_off", FAN), True),
        (LevelCall("light", "turn_on", LAMP, level=0), False),
        (LevelCall("light", "turn_on", LAMP, level=256), False),
        (LevelCall("light", "turn_on", LAMP, level=True), False),
        (LevelCall("light", "turn_on", LAMP), False),
        (LevelCall("light", "turn_off", LAMP, level=10), False),
        (LevelCall("fan", "set_percentage", FAN, level=101), False),
        (LevelCall("fan", "set_percentage", FAN, level=0), False),
        (LevelCall("fan", "turn_on", FAN, level=50), False),
        (LevelCall("light", "turn_on", REAL, level=10), False),
        (LevelCall("switch", "turn_on", OUTLET, level=10), False),
        (LevelCall("fan", "set_percentage", LAMP, level=10), False),
        (LevelCall("light", "turn_on", LAMP, volume_level=0.5, level=10), False),
    ],
)
def test_level_call_is_bounded_and_synthetic_only(call: LevelCall, ok: bool) -> None:
    assert call.well_formed is ok
    with pytest.raises(dataclasses.FrozenInstanceError):
        call.level = 5  # type: ignore[misc]


def test_level_call_data() -> None:
    assert LevelCall("light", "turn_on", LAMP, level=128).service_data() == {"brightness": 128}
    assert LevelCall("fan", "set_percentage", FAN, level=40).service_data() == {"percentage": 40}
    assert LevelCall("fan", "turn_off", FAN).service_data() is None
    assert LevelCall("light", "turn_off", LAMP) != ServiceCall("light", "turn_off", LAMP)


# --- compile_levels: exact, explicit, immutable -----------------------------------------------


def test_grants_become_exactly_the_declared_level_actions() -> None:
    policy, plain = level_policy(), load_policy(binding())
    expected = {act(LAMP): LAMP, act(FAN): FAN, k(LIVING_LAMP, LIVING) + ".level": LIVING_LAMP}
    assert set(policy.actions) == set(expected)
    assert policy.profiles[PROFILE_ID].actions == frozenset(expected)
    assert set(policy.profiles) == {PROFILE_ID}
    assert dict(policy.views) == dict(plain.views) and policy.entity_ids == plain.entity_ids
    for action_id, entity in expected.items():
        spec = policy.actions[action_id]
        assert dict(spec.args) == {"percent": "percent"}
        assert spec.require_context and spec.eligible is not None and spec.admit is not None
        assert len(spec.allowed_calls) == 101 and all(c.entity_id == entity for c in spec.allowed_calls)
        assert all(type(c) is LevelCall and c.well_formed for c in spec.allowed_calls)
        assert entity not in action_id
    lamp = policy.actions[act(LAMP)]
    assert lamp.service_call({"percent": 0}) == LevelCall("light", "turn_off", LAMP)
    assert lamp.service_call({"percent": 50}) == LevelCall("light", "turn_on", LAMP, level=128)
    assert lamp.confirm_attributes == {"brightness"}
    fan = policy.actions[act(FAN)]
    assert fan.service_call({"percent": 0}) == LevelCall("fan", "turn_off", FAN)
    assert fan.service_call({"percent": 37}) == LevelCall("fan", "set_percentage", FAN, level=37)
    assert fan.confirm_attributes == {"percentage"}
    for key in (item_key("home", LAMP), k(SPARE), k(STRIP), k(TEMP), k(OUTLET), k(REAL)):
        assert policy.features[key].actions == ()
    assert ELIGIBLE == {("light", "lights"), ("fan", "fans")}


def test_projection_is_unchanged_in_every_view() -> None:
    policy, plain = level_policy(), load_policy(binding())
    attrs: dict[str, dict[str, object]] = {LAMP: {"brightness": 200, "secret": "x"}, FAN: {"percentage": 50}}
    for view in VIEW_IDS:
        assert project_view(policy, view, STATES, attrs) == project_view(plain, view, STATES, attrs)


def test_policy_is_immutable_and_inputs_do_not_alias() -> None:
    data, granted = binding(), grants()
    policy = compile_levels(data, granted)
    with pytest.raises(TypeError):
        policy.actions[k(SPARE) + ".level"] = policy.actions[act(LAMP)]  # type: ignore[index]
    with pytest.raises(TypeError):
        policy.actions[act(LAMP)].args["entity_id"] = "percent"  # type: ignore[index]
    granted.append(grant(SPARE, KITCHEN))
    data["views"][KITCHEN].clear()
    assert k(SPARE) + ".level" not in policy.actions


def _bad_grants() -> list[tuple[str, Any, str]]:
    def one(**fields: Any) -> list[Any]:
        return [grant(LAMP) | fields]

    return [
        ("not_a_list", tuple(grants()), "grant_shape"),
        ("mapping", {"grants": grants()}, "grant_shape"),
        ("none", None, "grant_shape"),
        ("entry_not_dict", [[KITCHEN, k(LAMP), LAMP]], "grant_shape"),
        ("extra_key", one(percent=50), "grant_shape"),
        ("missing_key", [{"view": KITCHEN, "key": k(LAMP)}], "grant_shape"),
        ("non_string", one(entity=None), "grant_shape"),
        ("int_view", one(view=1), "grant_shape"),
        ("home", [grant(LAMP, "home")], "grant_view"),
        ("unknown_view", [grant(LAMP, "rooms/attic")], "grant_view"),
        ("uppercase_entity", one(entity=LAMP.upper()), "grant_entity"),
        ("key_for_other_entity", one(key=k(FAN)), "grant_key"),
        ("key_truncated", one(key=k(LAMP)[:-1]), "grant_key"),
        ("not_synthetic", [grant(REAL, KITCHEN)], "grant_entity"),
        ("wrong_room", [grant(LIVING_LAMP, KITCHEN)], "grant_unbound"),
        ("not_bound", [grant("light.synthetic_unbound", KITCHEN)], "grant_unbound"),
        ("switch", [grant(OUTLET, KITCHEN)], "grant_entity"),  # not light/fan: never synthetic-level
        ("sensor", [grant(TEMP, KITCHEN)], "grant_entity"),
        ("light_in_switches", [grant(STRIP, KITCHEN)], "grant_kind"),
        ("duplicate", [grant(LAMP), grant(LAMP)], "grant_duplicate"),
    ]


@pytest.mark.parametrize(("name", "bad", "reason"), _bad_grants(), ids=[c[0] for c in _bad_grants()])
def test_malformed_or_out_of_scope_grants_are_rejected(name: str, bad: Any, reason: str) -> None:
    with pytest.raises(PolicyError) as exc:
        compile_levels(binding(), bad)
    assert str(exc.value) == reason


def test_mismatched_entity_for_a_bound_key_is_rejected() -> None:
    data = binding()
    item = next(i for i in data["views"][KITCHEN] if i["entity"] == LAMP)
    item["entity"] = "light.synthetic_kitchen_other"
    with pytest.raises(PolicyError, match="^grant_entity$"):
        compile_levels(data, [grant(LAMP)])


def test_empty_grants_equal_the_plain_policy() -> None:
    policy = compile_levels(binding(), [])
    assert dict(policy.actions) == {} and policy.profiles[PROFILE_ID].actions == frozenset()


# --- through the gateway ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("entity", "percent", "call", "event"),
    [
        (LAMP, 75, ("light", "turn_on", LAMP, {"brightness": 191}), {"state": "on", "brightness": 191}),
        (LAMP, 0, ("light", "turn_off", LAMP, None), {"state": "off"}),
        (FAN, 80, ("fan", "set_percentage", FAN, {"percentage": 80}), {"percentage": 80}),  # attribute-only change
        (FAN, 0, ("fan", "turn_off", FAN, None), {"state": "off", "percentage": 0}),
    ],
)
def test_level_sends_one_exact_call_and_confirms_on_context_and_value(
    entity: str, percent: int, call: tuple[Any, ...], event: dict[str, Any]
) -> None:
    @async_test
    async def run() -> None:
        async with harness() as h:
            h.ha.ack_context = CTX
            c, snap = await open_view(h)
            await c.send(cmd(snap["epoch"], act(entity), {"percent": percent}))
            await h.clock.advance(0)
            ev = dict(event)
            report(h, entity, CTX, ev.pop("state", None), **ev)
            msgs = c.drain() + await h.tick(c, 1.0)
            assert results(msgs) == [("c1", "accepted"), ("c1", "confirmed")]
            assert sent(h) == [call]
            assert entity not in json.dumps(msgs)
            assert h.gateway.denials == {}

    run()


@async_test
async def test_from_known_off_a_positive_target_turns_on_and_ignores_retained_brightness() -> None:
    async with harness(STATES | {LAMP: "off"}, ATTRS | {LAMP: {"brightness": 128}}) as h:
        h.ha.ack_context = CTX
        c, snap = await open_view(h)
        await c.send(cmd(snap["epoch"], act(LAMP), {"percent": 50}))  # same as the retained brightness
        await h.clock.advance(0)
        report(h, LAMP, CTX, "on", brightness=128)
        msgs = c.drain() + await h.tick(c, 1.0)
        assert results(msgs) == [("c1", "accepted"), ("c1", "confirmed")]
        assert sent(h) == [("light", "turn_on", LAMP, {"brightness": 128})]


@pytest.mark.parametrize(("entity", "percent"), [(LAMP, 50), (FAN, 30)])
def test_no_change_is_refused(entity: str, percent: int) -> None:
    @async_test
    async def run() -> None:
        async with harness(STATES | {LAMP: "on"}) as h:
            c, snap = await open_view(h)
            await c.send(cmd(snap["epoch"], act(entity), {"percent": percent}))
            assert results(c.drain()) == [("c1", "rejected")]
            assert h.ha.service_calls == []
            assert h.gateway.denials == {"target_ineligible": 1}

    run()


@async_test
async def test_zero_on_known_off_is_no_change() -> None:
    async with harness(STATES | {FAN: "off"}) as h:
        c, snap = await open_view(h)
        await c.send(cmd(snap["epoch"], act(FAN), {"percent": 0}))
        assert results(c.drain()) == [("c1", "rejected")]
        assert h.ha.service_calls == []


@pytest.mark.parametrize(
    ("state", "attrs"),
    [
        ("on", {}),  # on without a reading
        ("on", {"brightness": 0}),
        ("on", {"brightness": 300}),
        ("unavailable", {"brightness": 128}),
        ("unknown", {}),
        ("dimmed", {"brightness": 128}),
    ],
)
def test_unavailable_level_never_commands(state: str, attrs: dict[str, Any]) -> None:
    @async_test
    async def run() -> None:
        async with harness(STATES | {LAMP: state}, ATTRS | {LAMP: attrs}) as h:
            c, snap = await open_view(h)
            for i, percent in enumerate((0, 1, 60, 100)):
                await c.send(cmd(snap["epoch"], act(LAMP), {"percent": percent}, f"c{i}"))
            assert {s for _, s in results(c.drain())} == {"rejected"}
            assert h.ha.service_calls == []
            assert set(h.gateway.denials) <= {"target_unavailable", "target_ineligible"}

    run()


@pytest.mark.parametrize(
    ("event", "status"),
    [
        ((CTX, "on", {"brightness": 191}), "confirmed"),
        (("ctx-someone-else", "on", {"brightness": 191}), "error"),  # wrong context
        ((CTX, "on", {}), "error"),  # right context, no fresh reading: never the cache
        ((CTX, "on", {"brightness": 128}), "error"),  # right context, another level
        ((CTX, "unavailable", {"brightness": 191}), "error"),
    ],
)
def test_confirmation_needs_context_and_the_fresh_requested_value(event: tuple[Any, ...], status: str) -> None:
    @async_test
    async def run() -> None:
        async with harness() as h:
            h.ha.ack_context = CTX
            c, snap = await open_view(h)
            await c.send(cmd(snap["epoch"], act(LAMP), {"percent": 75}))
            await h.clock.advance(0)
            context, state, attrs = event
            report(h, LAMP, context, state, **attrs)
            msgs = c.drain() + await h.tick(c, CONFIRM_WINDOW + 1)
            assert [s for _, s in results(msgs)] == ["accepted", status]
            assert sent(h) == [("light", "turn_on", LAMP, {"brightness": 191})]

    run()


@async_test
async def test_cached_brightness_cannot_confirm_a_state_only_observation() -> None:
    """An earlier uncorrelated report put the target level in the cache; it never confirms."""
    async with harness() as h:
        h.ha.ack_context = CTX
        c, snap = await open_view(h)
        await c.send(cmd(snap["epoch"], act(FAN), {"percent": 80}))
        await h.clock.advance(0)
        report(h, FAN, "ctx-other", percentage=80)
        report(h, FAN, CTX, "on")  # the call's context, but without a reading of its own
        msgs = c.drain() + await h.tick(c, CONFIRM_WINDOW + 1)
        assert [s for _, s in results(msgs)] == ["accepted", "error"]


@async_test
async def test_a_contextless_ack_cannot_confirm() -> None:
    async with harness() as h:
        h.ha.ack_has_context = False
        c, snap = await open_view(h)
        await c.send(cmd(snap["epoch"], act(FAN), {"percent": 80}))
        await h.clock.advance(0)
        report(h, FAN, CTX, "on", percentage=80)
        msgs = c.drain() + await h.tick(c, CONFIRM_WINDOW + 1)
        assert [s for _, s in results(msgs)] == ["accepted", "error"]


@async_test
async def test_duplicate_and_conflicting_levels_refused_before_ack_and_until_observation() -> None:
    async with harness(command_burst=10) as h:
        h.ha.ack_context = CTX
        h.ha.hold_acks = True
        a, first = await open_view(h)
        b, other = await open_view(h)
        await a.send(cmd(first["epoch"], act(FAN), {"percent": 80}, "first"))
        await a.send(cmd(first["epoch"], act(FAN), {"percent": 80}, "same"))
        await b.send(cmd(other["epoch"], act(FAN), {"percent": 0}, "opposite"))
        await h.clock.advance(0)
        assert results(a.drain()) == [("same", "rejected")]
        assert results(b.drain()) == [("opposite", "rejected")]
        h.ha.hold_acks = False
        h.ha.release_acks()
        await h.clock.advance(0)
        assert results(a.drain()) == [("first", "accepted")]
        await b.send(cmd(other["epoch"], act(FAN), {"percent": 80}, "second"))
        await b.send(cmd(other["epoch"], act(LAMP), {"percent": 0}, "another"))
        await h.clock.advance(0)
        assert results(b.drain()) == [("second", "rejected"), ("another", "accepted")]
        assert h.gateway.denials == {"target_pending": 3}
        assert sent(h) == [
            ("fan", "set_percentage", FAN, {"percentage": 80}),
            ("light", "turn_off", LAMP, None),
        ]
        report(h, FAN, CTX, percentage=80)
        await h.clock.advance(0)
        assert results(a.drain()) == [("first", "confirmed")]
        await b.send(cmd(other["epoch"], act(FAN), {"percent": 0}, "after"))
        await h.clock.advance(0)
        assert results(b.drain()) == [("after", "accepted")]
        assert sent(h)[-1] == ("fan", "turn_off", FAN, None)


@pytest.mark.parametrize("ending", ["timeout", "disconnect"])
@async_test
async def test_unconfirmed_off_releases_the_target_for_the_other_display(ending: str) -> None:
    async with harness() as h:
        a, first = await open_view(h)
        b, other = await open_view(h)
        await a.send(cmd(first["epoch"], act(LAMP), {"percent": 0}, "off"))
        await h.clock.advance(0)
        assert results(a.drain()) == [("off", "accepted")]
        await b.send(cmd(other["epoch"], act(LAMP), {"percent": 70}, "early"))
        assert results(b.drain()) == [("early", "rejected")]
        assert len(sent(h)) == 1
        if ending == "timeout":
            await h.clock.advance(CONFIRM_WINDOW + 0.1)
            assert results(a.drain()) == [("off", "error")]
        else:
            await a.disconnect()
        await b.send(cmd(other["epoch"], act(LAMP), {"percent": 70}, "later"))
        await h.clock.advance(0)
        assert results(b.drain()) == [("later", "accepted")]
        assert len(sent(h)) == 2


@async_test
async def test_level_send_error_frees_target_for_another_session_after_reconnect() -> None:
    async with harness() as h:
        a, first = await open_view(h)
        b, _ = await open_view(h)
        h.ha.fail_send_on_call = ConnectionError("closed")
        await a.send(cmd(first["epoch"], act(FAN), {"percent": 80}, "failed"))
        await h.clock.advance(0)
        assert results(a.drain()) == [("failed", "error")]
        assert sent(h) == []
        (fresh,) = of_type(await h.tick(b, 5, step=0.25), "snapshot")
        assert a.close_code is None
        await b.send(cmd(fresh["epoch"], act(FAN), {"percent": 80}, "retry"))
        await h.clock.advance(0)
        assert results(b.drain()) == [("retry", "accepted")]
        assert sent(h) == [("fan", "set_percentage", FAN, {"percentage": 80})]


@async_test
async def test_queued_level_is_reserved_then_released_if_its_reading_changes() -> None:
    async with harness() as h:
        h.ha.make_group(LAMP)
        a, first = await open_view(h)
        b, other = await open_view(h)
        h.ha.hold_acks = True
        await a.send(cmd(first["epoch"], act(LAMP), {"percent": 10}, "blocking"))
        await a.send(cmd(first["epoch"], act(FAN), {"percent": 80}, "queued"))
        await b.send(cmd(other["epoch"], act(FAN), {"percent": 60}, "early"))
        await h.clock.advance(0)
        assert results(b.drain()) == [("early", "rejected")]
        report(h, FAN, "outside", percentage=80)
        await h.clock.advance(0)
        h.ha.hold_acks = False
        h.ha.release_acks()
        await h.clock.advance(0)
        assert results(a.drain()) == [("blocking", "accepted"), ("queued", "rejected")]
        assert len(sent(h)) == 1
        await b.send(cmd(other["epoch"], act(FAN), {"percent": 60}, "after"))
        await h.clock.advance(0)
        assert results(b.drain()) == [("after", "accepted")]
        assert sent(h)[-1] == ("fan", "set_percentage", FAN, {"percentage": 60})


@async_test
async def test_wrong_room_home_and_ungranted_items_are_refused() -> None:
    async with harness(command_burst=10) as h:
        living, ls = await open_view(h, LIVING)
        await living.send(cmd(ls["epoch"], act(LAMP), {"percent": 10}, "kitchen-from-living"))
        home, hs = await open_view(h, "home")
        await home.send(cmd(hs["epoch"], item_key("home", LAMP) + ".level", {"percent": 10}, "home-item"))
        for m in (living, home):
            assert {s for _, s in results(m.drain())} == {"rejected"}
            await m.disconnect()
        kitchen, ks = await open_view(h)
        for i, key in enumerate((k(SPARE), k(STRIP), k(OUTLET), k(REAL), k(TEMP))):
            await kitchen.send(cmd(ks["epoch"], key + ".level", {"percent": 10}, f"ungranted{i}"))
        await kitchen.send(cmd(ks["epoch"], k(LAMP) + ".set", {"on": False}, "power"))
        assert {s for _, s in results(kitchen.drain())} == {"rejected"}
        assert h.ha.service_calls == []
        assert h.gateway.denials == {"action_not_in_view": 1, "action_not_allowed": 7}


@pytest.mark.parametrize(
    ("args", "reason"),
    [
        ({"percent": 101}, "args_type"),
        ({"percent": -1}, "args_type"),
        ({"percent": 50.0}, "args_type"),
        ({"percent": "50"}, "args_type"),
        ({"percent": True}, "args_type"),
        ({"percent": None}, "args_type"),
        ({}, "args_shape"),
        ({"percent": 50, "brightness": 128}, "args_shape"),
        ({"percent": 50, "entity_id": FAN}, "args_shape"),
        ({"brightness": 128}, "args_shape"),
        ([50], "command_command_fields"),
    ],
)
def test_malformed_args_make_no_call(args: Any, reason: str) -> None:
    @async_test
    async def run() -> None:
        async with harness() as h:
            c, snap = await open_view(h)
            await c.send(cmd(snap["epoch"], act(LAMP), args))
            assert results(c.drain()) == [("c1", "rejected")]
            assert h.ha.service_calls == []
            assert h.gateway.denials == {reason: 1}

    run()


@async_test
async def test_stale_epoch_and_read_only_display_are_refused() -> None:
    async with harness() as h:
        c, snap = await open_view(h)
        await c.send(cmd(snap["epoch"] + 1, act(LAMP), {"percent": 10}))
        assert results(c.drain()) == [("c1", "rejected")]
        ro = await h.client(token=SESSION_RO, view=KITCHEN)
        assert of_type(ro.drain(), "snapshot") == []
        assert h.ha.service_calls == []
        assert h.gateway.denials == {"stale_epoch": 1, "profile": 1}


@async_test
async def test_no_entity_ids_reach_the_client() -> None:
    async with harness() as h:
        h.ha.ack_context = CTX
        c, snap = await open_view(h)
        await c.send(cmd(snap["epoch"], act(LAMP), {"percent": 20}))
        await h.clock.advance(0)
        report(h, LAMP, CTX, "on", brightness=51)
        wire = json.dumps([snap, *c.drain(), *await h.tick(c, 1.0)])
        for entity in (LAMP, FAN, OUTLET, SPARE, STRIP, TEMP, REAL):
            assert entity not in wire and entity.split(".")[1] not in wire
        assert snap["model"][k(LAMP)]["attributes"] == {"brightness": 128}


def test_shipped_compilers_preserve_readonly_defaults_and_exclude_isolated_pilot() -> None:
    from panel_gateway.config import DisplayIdentity
    from panel_gateway.lan_controls import compile_lan_controls

    root = Path(__file__).resolve().parents[1]
    ignore = (root.parents[0] / "docker" / "Dockerfile.dockerignore").read_text()
    allowed = {line[1:] for line in ignore.splitlines() if line.startswith("!")}
    assert all(f"panel/gateway/panel_gateway/{name}.py" in allowed for name in ("room_levels", "room_power", "lan_controls"))
    assert "panel/gateway/panel_gateway/room_pilot.py" not in allowed
    assert not any("tests" in Path(path).parts for path in allowed)
    assert not load_policy(binding()).actions
    readonly = compile_lan_controls(binding(), {"192.168.77.2": DisplayIdentity("fixture", "everyday")})
    assert not readonly.policy.actions
    assert not readonly.policy.profiles["everyday"].actions
    for module in (root / "panel_gateway").glob("*.py"):
        if module.stem != "room_pilot":
            assert "room_pilot" not in module.read_text()
    runtime = root.parents[0] / "runtime" / "serve.py"
    assert "room_pilot" not in runtime.read_text()
