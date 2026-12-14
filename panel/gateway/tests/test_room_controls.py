"""Room control actions through the real gateway against the synthetic HA (OP1179).

Four fixed synthetic targets (light, switch, fan power and one scene) from
``tests.room_controls``. Everything is in-process: the mock HA, the fake clock and
the ASGI panel client. No network, device or real data.
"""

from __future__ import annotations

from typing import Any

import pytest

from panel_gateway.policy import PolicyError
from tests.harness import SESSION_RO, Harness, async_test, of_type
from tests.room_controls import (
    ACTION_IDS,
    EXPECTED_CALLS,
    READ_ONLY_VIEW,
    ROOM_ENTITIES,
    ROOM_FAN,
    ROOM_LAMP,
    ROOM_SCENE,
    ROOM_SWITCH,
    ROOM_VIEW,
    room_policy,
    room_states,
)

POWER = [("lamp.set", "lamp", ROOM_LAMP), ("switch.set", "switch", ROOM_SWITCH), ("fan.set", "fan", ROOM_FAN)]
FULL_MODEL = {"lamp": {"on": False}, "switch": {"on": False}, "fan": {"on": False}, "scene": {"available": True}}
CONFIRM_WINDOW = 3.0  # Limits.confirm_timeout default


def room(states: dict[str, str] | None = None) -> Harness:
    return Harness(states=room_states() if states is None else states, policy=room_policy())


def args_for(action: str, on: bool | None = True) -> dict[str, Any]:
    return {} if action == "scene.activate" else {"on": on}


def cmd(epoch: int, action: str, args: Any, request_id: str = "c1") -> dict[str, Any]:
    return {"type": "command", "requestId": request_id, "epoch": epoch, "actionId": action, "args": args}


def calls(h: Harness) -> list[tuple[str, str, str]]:
    out = []
    for call in h.ha.service_calls:
        # Exactly the fixed call: no service_data, no extra target keys, nothing a display chose.
        assert set(call) == {"id", "type", "domain", "service", "target"}
        assert set(call["target"]) == {"entity_id"}
        out.append((call["domain"], call["service"], call["target"]["entity_id"]))
    return out


def results(msgs: list[dict[str, Any]]) -> list[tuple[str, str]]:
    return [(m["requestId"], m["status"]) for m in of_type(msgs, "result")]


async def open_room(h: Harness, **kw: Any) -> tuple[Any, int]:
    c = await h.client(view=ROOM_VIEW, **kw)
    (snap,) = c.drain()
    return c, snap["epoch"]


# --- the policy itself -----------------------------------------------------------------


def test_policy_declares_exactly_four_targets_and_seven_calls() -> None:
    policy = room_policy()
    assert policy.entity_ids == ROOM_ENTITIES
    assert len(ROOM_ENTITIES) == 4
    assert set(policy.actions) == set(ACTION_IDS)
    assert {(c.domain, c.service, c.entity_id) for c in policy.allowed_calls} == set(EXPECTED_CALLS.values())
    for action in policy.actions.values():  # an action can only reach its own feature's target
        assert {c.entity_id for c in action.allowed_calls} == policy.features[action.feature].entities
    assert policy.view_entities(READ_ONLY_VIEW) == frozenset()
    assert policy.view_entities(ROOM_VIEW) == ROOM_ENTITIES
    assert policy.profiles["readonly"].actions == frozenset()
    assert policy.profiles["readonly"].views == frozenset({READ_ONLY_VIEW})


@pytest.mark.parametrize(("action", "on"), list(EXPECTED_CALLS))
def test_each_action_resolves_to_its_exact_call(action: str, on: bool | None) -> None:
    spec = room_policy().actions[action]
    call = spec.service_call(spec.validate_args(args_for(action, on)))
    assert (call.domain, call.service, call.entity_id) == EXPECTED_CALLS[(action, on)]


@pytest.mark.parametrize(
    ("action", "args", "reason"),
    [
        ("scene.activate", {"on": True}, "args_shape"),
        ("lamp.set", {}, "args_shape"),
        ("switch.set", {"on": True, "entity_id": ROOM_LAMP}, "args_shape"),
        ("fan.set", {"on": 1}, "args_type"),
        ("fan.set", {"on": "on"}, "args_type"),
        ("lamp.set", [True], "args_shape"),
    ],
)
def test_malformed_args_fail_policy(action: str, args: object, reason: str) -> None:
    with pytest.raises(PolicyError, match=reason):
        room_policy().actions[action].validate_args(args)


# --- views and availability -------------------------------------------------------------


@async_test
async def test_room_view_snapshot_and_scope() -> None:
    async with room() as h:
        c = await h.client(view=ROOM_VIEW)
        (snap,) = c.drain()
        assert snap["model"] == FULL_MODEL
        assert [sorted(s) for s in h.ha.active_scopes()] == [sorted(ROOM_ENTITIES)]


@async_test
async def test_home_is_read_only_and_reads_no_room_targets() -> None:
    async with room() as h:
        c = await h.client(view=READ_ONLY_VIEW)
        (snap,) = c.drain()
        assert snap["model"] == {}
        for i, action in enumerate(ACTION_IDS):
            await c.send(cmd(snap["epoch"], action, args_for(action), f"h{i}"))
        assert results(c.drain()) == [(f"h{i}", "rejected") for i in range(4)]
        assert h.ha.service_calls == []
        assert h.gateway.denials["action_not_in_view"] == 4


@pytest.mark.parametrize(
    ("key", "state"),
    [(k, s) for k in ("lamp", "switch", "fan", "scene") for s in ("unavailable", "unknown")],
)
def test_unavailable_target_is_absent_and_refused(key: str, state: str) -> None:
    action = {"lamp": "lamp.set", "switch": "switch.set", "fan": "fan.set", "scene": "scene.activate"}[key]

    @async_test
    async def run() -> None:
        async with room(room_states(**{key: state})) as h:
            c = await h.client(view=ROOM_VIEW)
            (snap,) = c.drain()
            assert key not in snap["model"]
            assert {k: v for k, v in FULL_MODEL.items() if k != key} == snap["model"]
            await c.send(cmd(snap["epoch"], action, args_for(action)))
            assert c.drain() == [{"type": "result", "requestId": "c1", "status": "rejected"}]
            assert h.ha.service_calls == []
            assert h.gateway.denials == {"target_unavailable": 1}

    run()


# --- exact calls and confirmation ----------------------------------------------------------


@pytest.mark.parametrize("on", [True, False])
@pytest.mark.parametrize(("action", "key", "entity"), POWER)
def test_power_action_sends_exact_call_and_confirms_on_observation(
    action: str, key: str, entity: str, on: bool
) -> None:
    @async_test
    async def run() -> None:
        async with room(room_states(**{key: "off" if on else "on"})) as h:
            c, epoch = await open_room(h)
            await c.send(cmd(epoch, action, {"on": on}))
            await h.clock.advance(0)
            msgs = c.drain()
            assert results(msgs) == [("c1", "accepted"), ("c1", "confirmed")]
            assert [d["changes"] for d in of_type(msgs, "diff")] == [{key: {"on": on}}]
            assert calls(h) == [EXPECTED_CALLS[(action, on)]]
            assert h.ha.states[entity] == ("on" if on else "off")
            assert h.gateway.denials == {}

    run()


@async_test
async def test_scene_is_sent_once_and_never_confirmed_from_ack() -> None:
    async with room() as h:
        c, epoch = await open_room(h)
        await c.send(cmd(epoch, "scene.activate", {}))
        await h.clock.advance(0)
        # HA acknowledged and (in the mock) changed the scene entity under the call's own
        # context. Neither is proof the scene's devices reached their target states.
        assert results(c.drain()) == [("c1", "accepted")]
        assert calls(h) == [EXPECTED_CALLS[("scene.activate", None)]]
        await h.clock.advance(CONFIRM_WINDOW + 0.1)
        assert results(c.drain()) == [("c1", "error")]
        assert results(await h.tick(c, 30)) == []  # display stays connected, echoing heartbeats
        assert len(h.ha.service_calls) == 1  # no retry after the failed confirmation


@async_test
async def test_scene_timestamp_under_its_own_context_still_not_confirmed() -> None:
    async with room() as h:
        h.ha.apply_service_calls = False
        h.ha.ack_context = "ctx-scene-call"
        c, epoch = await open_room(h)
        await c.send(cmd(epoch, "scene.activate", {}))
        h.ha.set_state(ROOM_SCENE, "2026-12-14T12:00:00+00:00", "ctx-scene-call")
        await h.clock.advance(0)
        msgs = c.drain()
        assert results(msgs) == [("c1", "accepted")]
        assert of_type(msgs, "diff") == []  # still {"available": True}
        await h.clock.advance(CONFIRM_WINDOW + 0.1)
        assert results(c.drain()) == [("c1", "error")]


@pytest.mark.parametrize(("action", "key", "entity"), POWER)
def test_confirmation_timeout_is_error_without_retry(action: str, key: str, entity: str) -> None:
    @async_test
    async def run() -> None:
        async with room() as h:
            h.ha.apply_service_calls = False  # HA acks; the device never reports the change
            c, epoch = await open_room(h)
            await c.send(cmd(epoch, action, {"on": True}))
            assert results(c.drain()) == [("c1", "accepted")]
            await h.clock.advance(CONFIRM_WINDOW - 0.1)
            assert c.drain() == []
            await h.clock.advance(0.2)
            assert results(c.drain()) == [("c1", "error")]
            assert results(await h.tick(c, 30)) == []
            assert calls(h) == [EXPECTED_CALLS[(action, True)]]
            assert h.ha.states[entity] == "off"

    run()


# --- unrelated state does not confirm ---------------------------------------------------------


@async_test
async def test_unrelated_changes_never_confirm_a_command() -> None:
    async with room() as h:
        h.ha.apply_service_calls = False
        h.ha.ack_context = "ctx-fan-call"
        c, epoch = await open_room(h)
        await c.send(cmd(epoch, "fan.set", {"on": True}))
        assert results(c.drain()) == [("c1", "accepted")]

        # Another target changes under the fan call's own context.
        h.ha.set_state(ROOM_LAMP, "on", "ctx-fan-call")
        # The fan target changes, but by someone else's context.
        h.ha.set_state(ROOM_FAN, "on", "ctx-someone-else")
        # An entity outside the policy changes.
        h.ha.push_raw_event({"c": {"fan.not_declared": {"+": {"s": "on", "c": "ctx-fan-call"}}}})
        await h.clock.advance(0)
        msgs = c.drain()
        assert results(msgs) == []
        changes = {k: v for d in of_type(msgs, "diff") for k, v in d["changes"].items()}
        assert changes == {"lamp": {"on": True}, "fan": {"on": True}}  # shown, never confirming
        assert "fan.not_declared" not in h.gateway.upstream.states

        await h.clock.advance(CONFIRM_WINDOW)
        assert results(c.drain()) == [("c1", "error")]
        assert calls(h) == [EXPECTED_CALLS[("fan.set", True)]]


@async_test
async def test_target_observed_in_wrong_state_under_own_context_does_not_confirm() -> None:
    async with room() as h:
        h.ha.apply_service_calls = False
        h.ha.ack_context = "ctx-switch-call"
        c, epoch = await open_room(h)
        await c.send(cmd(epoch, "switch.set", {"on": True}))
        h.ha.set_state(ROOM_SWITCH, "unavailable", "ctx-switch-call")
        await h.clock.advance(0)
        msgs = c.drain()
        assert results(msgs) == [("c1", "accepted")]
        assert of_type(msgs, "diff")[0]["removed"] == ["switch"]
        await h.clock.advance(CONFIRM_WINDOW)
        assert results(c.drain()) == [("c1", "error")]


# --- scope, epoch, permission, repeats and malformed commands ----------------------------------


@pytest.mark.parametrize("action", ACTION_IDS)
def test_stale_epoch_rejected(action: str) -> None:
    @async_test
    async def run() -> None:
        async with room() as h:
            c, old = await open_room(h)
            await c.send({"type": "view", "viewId": ROOM_VIEW, "requestId": "r-again"})
            (snap,) = c.drain()
            assert snap["epoch"] != old
            await c.send(cmd(old, action, args_for(action)))
            assert c.drain() == [{"type": "result", "requestId": "c1", "status": "rejected"}]
            await c.send(cmd(snap["epoch"] + 1, action, args_for(action), "c2"))
            assert c.drain() == [{"type": "result", "requestId": "c2", "status": "rejected"}]
            assert h.ha.service_calls == []
            assert h.gateway.denials == {"stale_epoch": 2}

    run()


@async_test
async def test_readonly_profile_is_denied_every_action_and_the_room_view() -> None:
    async with room() as h:
        ro = await h.client(token=SESSION_RO, view=READ_ONLY_VIEW)
        (snap,) = ro.drain()
        for i, action in enumerate(ACTION_IDS):
            await ro.send(cmd(snap["epoch"], action, args_for(action), f"ro{i}"))
        assert results(ro.drain()) == [(f"ro{i}", "rejected") for i in range(4)]
        assert h.gateway.denials["action_not_allowed"] == 4
        blocked = await h.client(token=SESSION_RO, view=ROOM_VIEW)
        assert of_type(blocked.drain(), "snapshot") == []
        assert blocked.close_code == 4403
        assert h.ha.service_calls == []


@async_test
async def test_command_after_leaving_the_room_view_is_out_of_scope() -> None:
    async with room() as h:
        c, _ = await open_room(h)
        await c.send({"type": "view", "viewId": READ_ONLY_VIEW, "requestId": "r-home"})
        (home,) = c.drain()
        await c.send(cmd(home["epoch"], "lamp.set", {"on": True}))
        assert c.drain() == [{"type": "result", "requestId": "c1", "status": "rejected"}]
        assert h.ha.service_calls == []
        assert h.gateway.denials == {"action_not_in_view": 1}


@pytest.mark.parametrize("action", ACTION_IDS)
def test_repeated_request_id_dispatches_once(action: str) -> None:
    @async_test
    async def run() -> None:
        async with room() as h:
            h.ha.apply_service_calls = False
            c, epoch = await open_room(h)
            await c.send(cmd(epoch, action, args_for(action)))
            assert results(c.drain()) == [("c1", "accepted")]
            await c.send(cmd(epoch, action, args_for(action)))
            assert c.drain() == [{"type": "result", "requestId": "c1", "status": "rejected"}]
            await c.disconnect()
            again, epoch2 = await open_room(h)
            await again.send(cmd(epoch2, action, args_for(action)))
            assert again.drain() == [{"type": "result", "requestId": "c1", "status": "rejected"}]
            assert len(h.ha.service_calls) == 1
            assert h.gateway.denials == {"duplicate_request": 2}

    run()


@pytest.mark.parametrize(
    ("action", "args", "reason"),
    [
        ("scene.activate", {"on": True}, "args_shape"),
        ("lamp.set", {}, "args_shape"),
        ("switch.set", {"on": True, "entity_id": ROOM_LAMP}, "args_shape"),
        ("fan.set", {"on": 1}, "args_type"),
        ("fan.set", {"on": None}, "args_type"),
        ("fan.toggle", {"on": True}, "action_not_allowed"),
        ("light.turn_on", {"on": True}, "action_not_allowed"),
        ("scene.turn_on", {}, "action_not_allowed"),
    ],
)
def test_malformed_commands_rejected_without_calls(action: str, args: dict[str, Any], reason: str) -> None:
    @async_test
    async def run() -> None:
        async with room() as h:
            c, epoch = await open_room(h)
            await c.send(cmd(epoch, action, args))
            assert c.drain() == [{"type": "result", "requestId": "c1", "status": "rejected"}]
            assert h.ha.service_calls == []
            assert h.gateway.denials == {reason: 1}

    run()


@pytest.mark.parametrize(
    "raw",
    [
        {"type": "command", "requestId": "c1", "epoch": 1, "actionId": "fan.set", "args": [True]},
        {"type": "command", "requestId": "c1", "epoch": 0, "actionId": "fan.set", "args": {"on": True}},
        {"type": "command", "requestId": "c1", "epoch": 1, "actionId": "fan.set", "args": {"on": True}, "x": 1},
    ],
)
def test_malformed_command_frames_rejected_without_calls(raw: dict[str, Any]) -> None:
    @async_test
    async def run() -> None:
        async with room() as h:
            c, _ = await open_room(h)
            await c.send(raw)
            assert c.drain() == [{"type": "result", "requestId": "c1", "status": "rejected"}]
            assert h.ha.service_calls == []

    run()


# --- failures stay visible, nothing is retried blindly -------------------------------------------


@pytest.mark.parametrize("action", ACTION_IDS)
def test_upstream_loss_mid_call_is_error_and_never_resent(action: str) -> None:
    @async_test
    async def run() -> None:
        async with room() as h:
            h.ha.hold_acks = True  # the call reaches HA; its result never comes back
            c, epoch = await open_room(h)
            await c.send(cmd(epoch, action, args_for(action)))
            assert len(h.ha.service_calls) == 1
            h.ha.go_down()
            await h.clock.advance(0)
            assert ("c1", "error") in results(c.drain())
            h.ha.up = True
            await h.tick(c, 30)
            assert h.gateway.upstream.available
            assert len(h.ha.service_calls) == 1  # the reconnect did not replay it

    run()


@async_test
async def test_command_while_upstream_down_is_error_without_call() -> None:
    async with room() as h:
        c, epoch = await open_room(h)
        h.ha.go_down()
        await h.clock.advance(0)
        c.drain()
        await c.send(cmd(epoch, "lamp.set", {"on": True}))
        assert results(c.drain()) == [("c1", "error")]
        assert h.ha.service_calls == []
