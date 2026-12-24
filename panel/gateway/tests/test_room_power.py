"""Granted room power actions over the connected binding, through the real gateway (OP1298).

The binding comes from the real, unmodified ``panel/bindings/compile.py``
``compile_views`` on a synthetic inventory; the policy from ``room_power.compile_power``
over the unmodified ``connected.load_policy``. Everything is in-process: mock HA, fake
clock and ASGI panel client. No network, device, HA or real data.
"""

from __future__ import annotations

import dataclasses
import importlib.util
import json
from pathlib import Path
from typing import Any

import pytest

from panel_gateway.connected import PROFILE_ID, VIEW_IDS, load_policy, project_view
from panel_gateway.policy import Policy, PolicyError
from panel_gateway.room_power import ELIGIBLE, ROOM_VIEW_IDS, compile_power, item_key
from tests.harness import SESSION_RO, Harness, async_test, of_type

_SPEC = importlib.util.spec_from_file_location(
    "op1298_bindings_compile", Path(__file__).resolve().parents[2] / "bindings" / "compile.py"
)
assert _SPEC is not None and _SPEC.loader is not None
_COMPILE: Any = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_COMPILE)

KITCHEN = "rooms/kitchen-dining"
LIVING = "rooms/living-room"
LAMP = "light.synthetic_kitchen_lamp"
OUTLET = "switch.synthetic_kitchen_outlet"
FAN = "fan.synthetic_kitchen_fan"
SPARE = "light.synthetic_kitchen_spare"  # eligible but never granted
STRIP = "light.synthetic_kitchen_strip"  # a light filed under switches
TEMP = "sensor.synthetic_kitchen_temp"
LIVING_LAMP = "light.synthetic_living_lamp"
GRANTED = {LAMP: KITCHEN, OUTLET: KITCHEN, FAN: KITCHEN, LIVING_LAMP: LIVING}
CTX = "ctx-power-call"
CONFIRM_WINDOW = 3.0  # Limits.confirm_timeout default


def inventory() -> dict[str, Any]:
    # The same lamp also appears on home, where it can never be granted.
    source: dict[str, dict[str, str]] = {"home": {"weather.synthetic_home": "weather", LAMP: "music"}}
    for view in VIEW_IDS[1:]:
        source[view] = {f"sensor.synthetic_{view[6:].replace('-', '_')}_temp": "sensors"}
    source[KITCHEN] = {LAMP: "lights", OUTLET: "switches", FAN: "fans", SPARE: "lights", STRIP: "switches", TEMP: "sensors"}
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


def power_policy() -> Policy:
    return compile_power(binding(), grants())


def k(entity: str, view: str = KITCHEN) -> str:
    return item_key(view, entity)


def states(**overrides: str) -> dict[str, str]:
    base = {LAMP: "off", OUTLET: "on", FAN: "off", SPARE: "off", STRIP: "off", TEMP: "21", LIVING_LAMP: "off"}
    return base | {getattr_entity(name): state for name, state in overrides.items()}


def getattr_entity(name: str) -> str:
    return {"lamp": LAMP, "outlet": OUTLET, "fan": FAN, "spare": SPARE, "living": LIVING_LAMP}[name]


def cmd(epoch: int, action: str, args: Any, request_id: str = "c1") -> dict[str, Any]:
    return {"type": "command", "requestId": request_id, "epoch": epoch, "actionId": action, "args": args}


def results(msgs: list[dict[str, Any]]) -> list[tuple[str, str]]:
    return [(m["requestId"], m["status"]) for m in of_type(msgs, "result")]


def calls(h: Harness) -> list[tuple[str, str, str]]:
    out = []
    for call in h.ha.service_calls:
        assert set(call) == {"id", "type", "domain", "service", "target"}  # no service data, ever
        assert set(call["target"]) == {"entity_id"}
        out.append((call["domain"], call["service"], call["target"]["entity_id"]))
    return out


def harness(initial: dict[str, str] | None = None, **limits: Any) -> Harness:
    return Harness(states=states() if initial is None else initial, policy=power_policy(), **limits)


async def open_view(h: Harness, view: str = KITCHEN) -> tuple[Any, dict[str, Any]]:
    c = await h.client(view=view)
    (snap,) = c.drain()
    return c, snap


# --- compile_power: exact, explicit, immutable ------------------------------------------------


def test_plain_load_policy_grants_nothing() -> None:
    plain = load_policy(binding())
    assert plain.actions == {} and plain.allowed_calls == frozenset()
    assert set(plain.profiles) == {PROFILE_ID} and plain.profiles[PROFILE_ID].actions == frozenset()
    assert all(not f.actions for f in plain.features.values())


def test_grants_become_exactly_the_declared_actions_and_calls() -> None:
    policy = power_policy()
    plain = load_policy(binding())
    expected = {k(e, v) + ".set": e for e, v in GRANTED.items()}
    assert set(policy.actions) == set(expected)
    assert policy.profiles[PROFILE_ID].actions == frozenset(expected)
    assert set(policy.profiles) == {PROFILE_ID}
    assert policy.profiles[PROFILE_ID].views == plain.profiles[PROFILE_ID].views
    assert dict(policy.views) == dict(plain.views)
    assert policy.entity_ids == plain.entity_ids
    for action_id, entity in expected.items():
        spec = policy.actions[action_id]
        domain = entity.split(".")[0]
        assert {(c.domain, c.service, c.entity_id, c.volume_level) for c in spec.allowed_calls} == {
            (domain, "turn_on", entity, None), (domain, "turn_off", entity, None),
        }
        assert spec.require_context and spec.eligible is not None and spec.admit is None
        assert dict(spec.args) == {"on": "bool"}
        assert spec.service_call({"on": True}).service == "turn_on"
        assert spec.service_call({"on": False}).service == "turn_off"
        assert entity not in action_id
    # The same entity on home, an ungranted eligible light and a mis-grouped light hold nothing.
    for key in (item_key("home", LAMP), k(SPARE), k(STRIP), k(TEMP)):
        assert policy.features[key].actions == ()
    assert ELIGIBLE == {("light", "lights"), ("switch", "switches"), ("fan", "fans")}


def test_projection_is_unchanged_in_every_view() -> None:
    policy, plain = power_policy(), load_policy(binding())
    attrs: dict[str, dict[str, object]] = {LAMP: {"brightness": 200, "secret": "x"}, FAN: {"percentage": 50}}
    for view in VIEW_IDS:
        assert project_view(policy, view, states(), attrs) == project_view(plain, view, states(), attrs)
    model = project_view(policy, KITCHEN, states(), attrs)
    assert model[k(LAMP)] == {
        "label": "Synthetic Kitchen Lamp", "group": "lights", "kind": "light", "state": "off",
        "attributes": {"brightness": 200}, "said": {"value": "Off", "detail": "", "tone": "idle"}, "facts": [["Brightness", "78%"]],
    }


def test_policy_is_immutable() -> None:
    policy = power_policy()
    action = policy.actions[k(LAMP) + ".set"]
    with pytest.raises(TypeError):
        policy.features[k(SPARE)] = policy.features[k(LAMP)]  # type: ignore[index]
    with pytest.raises(TypeError):
        policy.actions[k(SPARE) + ".set"] = action  # type: ignore[index]
    with pytest.raises(TypeError):
        policy.profiles["admin"] = policy.profiles[PROFILE_ID]  # type: ignore[index]
    with pytest.raises(TypeError):
        policy.views[KITCHEN] = policy.views[LIVING]  # type: ignore[index]
    with pytest.raises(TypeError):
        action.args["entity_id"] = "bool"  # type: ignore[index]
    with pytest.raises(dataclasses.FrozenInstanceError):
        policy.profiles[PROFILE_ID].actions = frozenset()  # type: ignore[misc]
    with pytest.raises(dataclasses.FrozenInstanceError):
        action.eligible = None  # type: ignore[misc]


def test_caller_inputs_do_not_alias_the_policy() -> None:
    data, granted = binding(), grants()
    policy = compile_power(data, granted)
    granted.append(grant(SPARE, KITCHEN))
    data["views"][KITCHEN].clear()
    assert k(SPARE) + ".set" not in policy.actions
    assert len(policy.views[KITCHEN].features) == 6


def _bad_grants() -> list[tuple[str, Any, str]]:
    def one(**fields: Any) -> list[Any]:
        return [grant(LAMP) | fields]

    return [
        ("not_a_list", tuple(grants()), "grant_shape"),
        ("mapping", {"grants": grants()}, "grant_shape"),
        ("none", None, "grant_shape"),
        ("entry_not_dict", [[KITCHEN, k(LAMP), LAMP]], "grant_shape"),
        ("extra_key", one(service="turn_on"), "grant_shape"),
        ("missing_key", [{"view": KITCHEN, "key": k(LAMP)}], "grant_shape"),
        ("non_string", one(entity=None), "grant_shape"),
        ("bytes", one(entity=LAMP.encode()), "grant_shape"),
        ("home", [grant(LAMP, "home")], "grant_view"),
        ("unknown_view", [grant(LAMP, "rooms/attic")], "grant_view"),
        ("view_prefix_only", [grant(LAMP, "rooms")], "grant_view"),
        ("partial_entity", one(entity="synthetic_kitchen_lamp"), "grant_entity"),
        ("uppercase_entity", one(entity=LAMP.upper()), "grant_entity"),
        ("entity_from_key_view", one(key=item_key(LIVING, LAMP)), "grant_key"),
        ("key_for_other_entity", one(key=k(OUTLET)), "grant_key"),
        ("key_truncated", one(key=k(LAMP)[:-1]), "grant_key"),
        ("wrong_room", [grant(LIVING_LAMP, KITCHEN)], "grant_unbound"),
        ("not_bound", [grant("light.synthetic_unbound", KITCHEN)], "grant_unbound"),
        ("sensor", [grant(TEMP, KITCHEN)], "grant_kind"),
        ("light_in_switches", [grant(STRIP, KITCHEN)], "grant_kind"),
        ("duplicate", [grant(LAMP), grant(LAMP)], "grant_duplicate"),
    ]


@pytest.mark.parametrize(("name", "bad", "reason"), _bad_grants(), ids=[c[0] for c in _bad_grants()])
def test_malformed_or_out_of_scope_grants_are_rejected(name: str, bad: Any, reason: str) -> None:
    with pytest.raises(PolicyError) as exc:
        compile_power(binding(), bad)
    assert str(exc.value) == reason  # a fixed reason: no entity, key or view echoed


def test_mismatched_entity_for_a_bound_key_is_rejected() -> None:
    """A binding whose item under the grant's key holds another entity fails closed."""
    data = binding()
    item = next(i for i in data["views"][KITCHEN] if i["entity"] == LAMP)
    item["entity"] = SPARE.replace("spare", "other")  # same key, different entity
    with pytest.raises(PolicyError, match="^grant_entity$"):
        compile_power(data, [grant(LAMP)])


def test_stale_grants_fail_closed_after_the_binding_changes() -> None:
    old = grants()
    renamed = inventory()
    renamed["source"][KITCHEN] = {
        "light.synthetic_kitchen_lamp_2": "lights", OUTLET: "switches", FAN: "fans",
    }
    with pytest.raises(PolicyError, match="^grant_unbound$"):
        compile_power(_COMPILE.compile_views(renamed), old)
    regrouped = inventory()
    regrouped["source"][KITCHEN][LAMP] = "switches"  # same key, group no longer eligible
    with pytest.raises(PolicyError, match="^grant_kind$"):
        compile_power(_COMPILE.compile_views(regrouped), [grant(LAMP)])


def test_invalid_binding_is_rejected_before_any_grant() -> None:
    data = binding()
    del data["views"][KITCHEN]
    with pytest.raises(PolicyError, match="^policy_views$"):
        compile_power(data, grants())


def test_empty_grants_equal_the_plain_policy() -> None:
    policy = compile_power(binding(), [])
    assert dict(policy.actions) == {} and policy.profiles[PROFILE_ID].actions == frozenset()


# --- through the gateway ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("entity", "on", "service"),
    [(LAMP, True, "turn_on"), (OUTLET, False, "turn_off"), (FAN, True, "turn_on")],
)
def test_opposite_state_request_sends_one_exact_call_and_confirms(entity: str, on: bool, service: str) -> None:
    @async_test
    async def run() -> None:
        async with harness() as h:
            c, snap = await open_view(h)
            await c.send(cmd(snap["epoch"], k(entity) + ".set", {"on": on}))
            msgs = await h.tick(c, 1.0)
            assert results(msgs) == [("c1", "accepted"), ("c1", "confirmed")]
            assert calls(h) == [(entity.split(".")[0], service, entity)]
            assert entity not in json.dumps(msgs)
            assert h.gateway.denials == {}

    run()


@pytest.mark.parametrize(("entity", "on"), [(LAMP, False), (OUTLET, True), (FAN, False)])
def test_request_for_the_current_state_is_refused(entity: str, on: bool) -> None:
    @async_test
    async def run() -> None:
        async with harness() as h:
            c, snap = await open_view(h)
            await c.send(cmd(snap["epoch"], k(entity) + ".set", {"on": on}))
            assert results(c.drain()) == [("c1", "rejected")]
            assert h.ha.service_calls == []
            assert h.gateway.denials == {"target_ineligible": 1}

    run()


@pytest.mark.parametrize("state", ["unavailable", "unknown", "", "dimmed"])
def test_unknown_or_unusable_state_never_commands(state: str) -> None:
    @async_test
    async def run() -> None:
        async with harness(states(lamp=state)) as h:
            c, snap = await open_view(h)
            for i, on in enumerate((True, False)):
                await c.send(cmd(snap["epoch"], k(LAMP) + ".set", {"on": on}, f"c{i}"))
            assert {s for _, s in results(c.drain())} == {"rejected"}
            assert h.ha.service_calls == []
            assert set(h.gateway.denials) <= {"target_unavailable", "target_ineligible"}

    run()


@async_test
async def test_external_changes_move_eligibility() -> None:
    async with harness() as h:
        c, snap = await open_view(h)
        h.ha.set_state(LAMP, "on")  # someone else turned it on
        await h.tick(c, 1.0)
        await c.send(cmd(snap["epoch"], k(LAMP) + ".set", {"on": True}, "same"))
        await c.send(cmd(snap["epoch"], k(LAMP) + ".set", {"on": False}, "opposite"))
        msgs = await h.tick(c, 1.0)
        assert results(msgs) == [("same", "rejected"), ("opposite", "accepted"), ("opposite", "confirmed")]
        assert calls(h) == [("light", "turn_off", LAMP)]


@async_test
async def test_a_queued_duplicate_is_refused_at_dispatch_on_hass_latest_state() -> None:
    async with harness() as h:
        c, snap = await open_view(h)
        h.ha.hold_acks = True
        await c.send(cmd(snap["epoch"], k(LAMP) + ".set", {"on": True}, "first"))
        await c.send(cmd(snap["epoch"], k(LAMP) + ".set", {"on": True}, "second"))
        await h.clock.advance(0)
        h.ha.hold_acks = False
        h.ha.release_acks()
        msgs = await h.tick(c, 1.0)
        assert results(msgs) == [("first", "accepted"), ("second", "rejected"), ("first", "confirmed")] or results(
            msgs
        ) == [("first", "accepted"), ("first", "confirmed"), ("second", "rejected")]
        assert calls(h) == [("light", "turn_on", LAMP)]
        assert h.gateway.denials == {"target_ineligible_at_dispatch": 1}


@pytest.mark.parametrize(("context", "status"), [(CTX, "confirmed"), ("ctx-someone-else", "error")])
def test_confirmation_needs_the_calls_own_context(context: str, status: str) -> None:
    @async_test
    async def run() -> None:
        async with harness() as h:
            h.ha.apply_service_calls = False
            h.ha.ack_context = CTX
            c, snap = await open_view(h)
            await c.send(cmd(snap["epoch"], k(FAN) + ".set", {"on": True}))
            await h.clock.advance(0)
            h.ha.set_state(FAN, "on", context)
            msgs = await h.tick(c, CONFIRM_WINDOW + 1)
            assert [s for _, s in results(c.drain() + msgs)][-1] == status
            assert calls(h) == [("fan", "turn_on", FAN)]

    run()


@async_test
async def test_confirmation_needs_the_requested_state() -> None:
    async with harness() as h:
        h.ha.apply_service_calls = False
        h.ha.ack_context = CTX
        c, snap = await open_view(h)
        await c.send(cmd(snap["epoch"], k(LAMP) + ".set", {"on": True}))
        await h.clock.advance(0)
        h.ha.set_state(LAMP, "unavailable", CTX)  # the call's context, but not the requested state
        msgs = await h.tick(c, CONFIRM_WINDOW + 1)
        assert results(msgs)[-1] == ("c1", "error")


@async_test
async def test_wrong_room_home_and_ungranted_items_are_refused() -> None:
    async with harness(command_burst=10) as h:
        living, ls = await open_view(h, LIVING)
        await living.send(cmd(ls["epoch"], k(LAMP) + ".set", {"on": True}, "kitchen-from-living"))
        home, hs = await open_view(h, "home")
        await home.send(cmd(hs["epoch"], k(LAMP) + ".set", {"on": True}, "kitchen-from-home"))
        await home.send(cmd(hs["epoch"], item_key("home", LAMP) + ".set", {"on": True}, "home-item"))
        for m in (living, home):
            assert {s for _, s in results(m.drain())} == {"rejected"}
            await m.disconnect()
        kitchen, ks = await open_view(h)
        for i, key in enumerate((k(SPARE), k(STRIP), k(TEMP))):
            await kitchen.send(cmd(ks["epoch"], key + ".set", {"on": True}, f"ungranted{i}"))
        assert {s for _, s in results(kitchen.drain())} == {"rejected"}
        assert h.ha.service_calls == []
        assert h.gateway.denials == {"action_not_in_view": 2, "action_not_allowed": 4}


@pytest.mark.parametrize(
    ("action", "args", "reason"),
    [
        ("LAMP.set", {"on": True}, "action_not_allowed"),
        (LAMP, {"on": True}, "action_not_allowed"),
        (LAMP + ".set", {"on": True}, "action_not_allowed"),
        ("light.turn_on", {"on": True}, "action_not_allowed"),
        ("KEY", {"on": True}, "action_not_allowed"),
        ("KEY.toggle", {"on": True}, "action_not_allowed"),
        ("KEY.set", {"on": "true"}, "args_type"),
        ("KEY.set", {"on": 1}, "args_type"),
        ("KEY.set", {"on": None}, "args_type"),
        ("KEY.set", {}, "args_shape"),
        ("KEY.set", {"on": True, "entity_id": OUTLET}, "args_shape"),
        ("KEY.set", {"on": True, "brightness": 255}, "args_shape"),
        ("KEY.set", [True], "command_command_fields"),  # refused by the protocol layer first
    ],
)
def test_malicious_commands_make_no_call(action: str, args: Any, reason: str) -> None:
    @async_test
    async def run() -> None:
        async with harness() as h:
            c, snap = await open_view(h)
            action_id = k(LAMP) + action[3:] if action.startswith("KEY") else action
            await c.send(cmd(snap["epoch"], action_id, args))
            assert results(c.drain()) == [("c1", "rejected")]
            assert h.ha.service_calls == []
            assert h.gateway.denials == {reason: 1}

    run()


@async_test
async def test_stale_epoch_is_refused() -> None:
    async with harness() as h:
        c, snap = await open_view(h)
        await c.send(cmd(snap["epoch"] + 1, k(LAMP) + ".set", {"on": True}))
        assert results(c.drain()) == [("c1", "rejected")]
        assert h.ha.service_calls == []
        assert h.gateway.denials == {"stale_epoch": 1}


@async_test
async def test_no_entity_ids_reach_the_client_and_only_the_view_is_subscribed() -> None:
    async with harness() as h:
        c, snap = await open_view(h)
        h.ha.set_state(OUTLET, "off")
        msgs = await h.tick(c, 1.0)
        wire = json.dumps([snap, *msgs])
        for entity in (LAMP, OUTLET, FAN, SPARE, STRIP, TEMP, LIVING_LAMP):
            assert entity not in wire and entity.split(".")[1] not in wire
        assert set(snap["model"]) == {k(e) for e in (LAMP, OUTLET, FAN, SPARE, STRIP, TEMP)}
        assert h.ha.subscriptions[-1] == sorted([LAMP, OUTLET, FAN, SPARE, STRIP, TEMP])


@async_test
async def test_a_display_without_the_everyday_profile_gets_nothing() -> None:
    async with harness() as h:
        ro = await h.client(token=SESSION_RO, view=KITCHEN)
        assert of_type(ro.drain(), "snapshot") == []
        assert h.ha.service_calls == []


def test_grant_lists_are_room_scoped_only() -> None:
    assert ROOM_VIEW_IDS == frozenset(VIEW_IDS[1:]) and len(ROOM_VIEW_IDS) == 12


def test_shipped_power_compiler_keeps_the_default_connected_policy_readonly() -> None:
    from panel_gateway.config import DisplayIdentity
    from panel_gateway.lan_controls import compile_lan_controls

    root = Path(__file__).resolve().parents[1]
    ignore = (root.parents[0] / "docker" / "Dockerfile.dockerignore").read_text()
    allowed = {line[1:] for line in ignore.splitlines() if line.startswith("!")}
    for name in ("room_power", "room_levels", "lan_controls"):
        assert f"panel/gateway/panel_gateway/{name}.py" in allowed
    assert "panel/gateway/panel_gateway/room_pilot.py" not in allowed
    assert not load_policy(binding()).actions
    readonly = compile_lan_controls(binding(), {"192.168.77.2": DisplayIdentity("fixture", "everyday")})
    assert not readonly.policy.actions
    assert not readonly.policy.profiles["everyday"].actions


@async_test
async def test_a_matching_reading_without_a_call_context_cannot_confirm() -> None:
    async with harness() as h:
        h.ha.apply_service_calls = False
        h.ha.ack_has_context = False
        c, snap = await open_view(h)
        await c.send(cmd(snap["epoch"], k(FAN) + ".set", {"on": True}))
        await h.clock.advance(0)
        h.ha.set_state(FAN, "on", CTX)
        await h.clock.advance(0)
        assert [s for _, s in results(c.drain())] == ["accepted"]
        assert [s for _, s in results(await h.tick(c, CONFIRM_WINDOW + 1))] == ["error"]
        assert calls(h) == [("fan", "turn_on", FAN)]
