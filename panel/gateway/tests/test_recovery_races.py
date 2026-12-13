"""Regression tests for two recovery races (OP1115).

1. A confirmation must be judged on the state HA reported with the correlated
   observation, never on the current cache another actor may have changed.
2. After an HA restart, a display whose view changed during the handshake must
   not get an available snapshot, or have commands accepted, before HA has sent
   the first event for that view's scope.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from panel_gateway.fixture import fixture_policy
from panel_gateway.policy import (
    ActionSpec,
    FeatureSpec,
    Policy,
    Profile,
    ServiceCall,
    ViewSpec,
)
from tests.fakes import PanelClient
from tests.harness import Harness, async_test, of_type
from tests.test_protocol import command

LAMP = "light.fixture_lamp"
FAN = "switch.fixture_fan"


def _event(entity_id: str, state: str, context: str) -> dict[str, Any]:
    return {"c": {entity_id: {"+": {"s": state, "c": context}}}}


def result(request_id: str, status: str) -> dict[str, str]:
    return {"type": "result", "requestId": request_id, "status": status}


# --- 1. confirmation is bound to the correlated observation's own state ---------------


async def _held_command(h: Harness) -> PanelClient:
    h.ha.apply_service_calls = False  # the test forges every state event itself
    h.ha.hold_acks = True
    c = await h.client()
    (snap,) = c.drain()
    assert snap["model"] == {"lamp": {"on": False}}
    await c.send(command(snap["epoch"], on=True))
    assert len(h.ha.service_calls) == 1 and c.drain() == []
    return c


@async_test
async def test_own_context_with_other_state_does_not_confirm_via_another_actors_state() -> None:
    async with Harness() as h:
        h.ha.ack_context = "ctx-A"
        c = await _held_command(h)
        h.ha.push_raw_event(_event(LAMP, "off", "ctx-A"))  # our call, but not the requested value
        h.ha.set_state(LAMP, "on", "ctx-B")  # another actor turns it on
        h.ha.release_acks()
        await h.clock.advance(0)
        msgs = c.drain()
        assert of_type(msgs, "result") == [result("c1", "accepted")]
        assert of_type(msgs, "diff")[-1]["changes"] == {"lamp": {"on": True}}
        await h.clock.advance(3.1)
        assert of_type(c.drain(), "result") == [result("c1", "error")]


@async_test
async def test_own_context_with_requested_state_confirms_after_another_actor_reverts() -> None:
    async with Harness() as h:
        h.ha.ack_context = "ctx-A"
        c = await _held_command(h)
        h.ha.set_state(LAMP, "on", "ctx-A")  # our call took effect
        h.ha.set_state(LAMP, "off", "ctx-B")  # then someone else turned it off
        h.ha.release_acks()
        await h.clock.advance(0)
        assert of_type(c.drain(), "result") == [result("c1", "accepted"), result("c1", "confirmed")]


@async_test
async def test_correlated_observation_pushed_out_of_bounded_history_does_not_confirm() -> None:
    async with Harness() as h:
        h.ha.ack_context = "ctx-A"
        c = await _held_command(h)
        h.ha.set_state(LAMP, "on", "ctx-A")
        for i in range(8):  # the per-entity history keeps 8 observations
            h.ha.push_raw_event(_event(LAMP, "on", f"ctx-B{i}"))
        h.ha.release_acks()
        await h.clock.advance(0)
        assert of_type(c.drain(), "result") == [result("c1", "accepted")]
        await h.clock.advance(3.1)
        assert of_type(c.drain(), "result") == [result("c1", "error")]


@async_test
async def test_contextless_fallback_uses_each_observations_own_state() -> None:
    async with Harness() as h:
        h.ha.ack_has_context = False
        c = await _held_command(h)
        h.ha.push_raw_event(_event(LAMP, "off", "ctx-X"))  # observed after dispatch, wrong value
        h.ha.states[LAMP] = "on"  # cache-only: no event carries this value
        h.ha.release_acks()
        await h.clock.advance(0)
        assert of_type(c.drain(), "result") == [result("c1", "accepted")]
        h.ha.push_raw_event({"c": {LAMP: {"+": {"c": "ctx-Y"}}}})  # attribute-only, state still off
        await h.clock.advance(3.1)
        assert of_type(c.drain(), "result") == [result("c1", "error")]


@async_test
async def test_contextless_fallback_confirms_on_a_post_dispatch_matching_observation() -> None:
    async with Harness() as h:
        h.ha.ack_has_context = False
        c = await _held_command(h)
        h.ha.set_state(LAMP, "on")
        h.ha.release_acks()
        await h.clock.advance(0)
        assert of_type(c.drain(), "result") == [result("c1", "accepted"), result("c1", "confirmed")]


# --- 2. snapshots and writes wait for the current view's scope ------------------------


def _bool_action(action_id: str, feature: str, domain: str, entity_id: str) -> ActionSpec:
    on, off = ServiceCall(domain, "turn_on", entity_id), ServiceCall(domain, "turn_off", entity_id)

    def resolve(args: Mapping[str, Any]) -> ServiceCall:
        return on if args["on"] else off

    def confirm(args: Mapping[str, Any], value: Any) -> bool:
        return bool(value == {"on": args["on"]})

    return ActionSpec(action_id, feature, {"on": "bool"}, resolve, confirm, frozenset({on, off}))


def _on_off(entity_id: str) -> Any:
    def project(states: Mapping[str, str]) -> dict[str, bool] | None:
        state = states.get(entity_id)
        return {"on": state == "on"} if state in ("on", "off") else None

    return project


def two_view_policy() -> Policy:
    """View ``a`` reads the lamp and view ``b`` the fan: disjoint, non-empty scopes."""
    lamp = FeatureSpec("lamp", frozenset({LAMP}), _on_off(LAMP), (_bool_action("lamp.set", "lamp", "light", LAMP),))
    fan = FeatureSpec("fan", frozenset({FAN}), _on_off(FAN), (_bool_action("fan.set", "fan", "switch", FAN),))
    views = {"a": ViewSpec("a", ("lamp",)), "b": ViewSpec("b", ("fan",))}
    everyday = Profile("everyday", frozenset(views), frozenset({"lamp.set", "fan.set"}))
    base = fixture_policy()
    profiles = {"everyday": everyday, "readonly": Profile("readonly", frozenset({"a"}))}
    assert set(base.profiles) == set(profiles)  # the harness identities map to these profile IDs
    return Policy(features={"lamp": lamp, "fan": fan}, views=views, profiles=profiles)


async def _restart_holding_first_event(h: Harness, clients: list[PanelClient]) -> None:
    """Restart HA and stop once the gateway has sent its handshake subscribe, event held."""
    h.ha.go_down()
    await h.clock.advance(0)
    for c in clients:
        await h.tick(c, 3)
    h.ha.hold_sub_events = True
    h.ha.up = True
    before = len(h.ha.subscriptions)
    while len(h.ha.subscriptions) == before:
        for c in clients:
            await h.tick(c, 0.25, step=0.25)
    assert h.ha.subscriptions[-1] == [LAMP] and not h.gateway.upstream.available


def _available_snapshots(msgs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [m for m in of_type(msgs, "snapshot") if m["available"]]


@async_test
async def test_view_change_during_handshake_waits_for_new_scope() -> None:
    async with Harness(states={LAMP: "off", FAN: "on"}, policy=two_view_policy()) as h:
        c = await h.client(view="a")
        c.drain()
        await _restart_holding_first_event(h, [c])
        await c.send({"type": "view", "viewId": "b", "requestId": "r-b"})
        (pending,) = of_type(c.drain(), "snapshot")
        assert pending["viewId"] == "b" and pending["available"] is False
        h.ha.release_sub_events()  # A's first event arrives; B's is held
        await h.clock.advance(0)
        assert h.gateway.upstream.available
        assert h.ha.subscriptions[-1] == [FAN]  # B requested, its first event still held
        msgs = c.drain()
        assert _available_snapshots(msgs) == []  # no available snapshot before B is initialised
        assert of_type(msgs, "diff") == []
        assert of_type(msgs, "snapshot") == []
        await c.send(command(pending["epoch"], "early", False, "fan.set"))
        assert of_type(c.drain(), "result") == [result("early", "rejected")]  # taken before recovery
        assert h.ha.service_calls == []  # no write before B is subscribed
        h.ha.hold_sub_events = False
        h.ha.release_sub_events()
        await h.clock.advance(0)
        (ready,) = _available_snapshots(c.drain())
        assert ready["viewId"] == "b" and ready["requestId"] == "r-b"
        assert ready["model"] == {"fan": {"on": True}} and ready["epoch"] > pending["epoch"]
        assert h.ha.active_scopes() == [[FAN]] and all(ids for ids in h.ha.subscriptions)
        await c.send(command(pending["epoch"], "stale", False, "fan.set"))
        assert of_type(c.drain(), "result") == [result("stale", "rejected")]
        await c.send(command(ready["epoch"], "c-fan", False, "fan.set"))
        assert of_type(c.drain(), "result") == [result("c-fan", "accepted"), result("c-fan", "confirmed")]


@async_test
async def test_active_displays_converge_when_one_changes_view_during_handshake() -> None:
    async with Harness(states={LAMP: "off", FAN: "on"}, policy=two_view_policy()) as h:
        x = await h.client(view="a", request_id="x-hello")
        y = await h.client(view="a", request_id="y-hello")
        x.drain(), y.drain()
        await _restart_holding_first_event(h, [x, y])
        await x.send({"type": "view", "viewId": "b", "requestId": "x-b"})
        x.drain()
        h.ha.release_sub_events()
        await h.clock.advance(0)
        (y_ready,) = _available_snapshots(y.drain())  # Y's scope was initialised by the handshake
        assert y_ready["model"] == {"lamp": {"on": False}}
        assert _available_snapshots(x.drain()) == []
        # The scope is moving to A+B, but A's subscription keeps serving until B+A's first
        # event (make before break, OP1117), so Y's lamp stays initialised and controllable.
        await y.send(command(y_ready["epoch"], "y0", True, "lamp.set"))
        assert of_type(y.drain(), "result") == [result("y0", "accepted"), result("y0", "confirmed")]
        assert [c["target"]["entity_id"] for c in h.ha.service_calls] == [LAMP]  # no write to B
        h.ha.hold_sub_events = False
        h.ha.release_sub_events()
        await h.clock.advance(0)
        (x_ready,) = _available_snapshots(x.drain())
        assert x_ready["viewId"] == "b" and x_ready["model"] == {"fan": {"on": True}}
        assert _available_snapshots(y.drain()) == []
        assert sorted(sorted(s) for s in h.ha.active_scopes()) == [sorted([FAN, LAMP])]
        await x.send(command(x_ready["epoch"], "x1", False, "fan.set"))
        await y.send(command(y_ready["epoch"], "y1", False, "lamp.set"))
        await h.clock.advance(0)
        assert of_type(x.drain(), "result") == [result("x1", "accepted"), result("x1", "confirmed")]
        assert of_type(y.drain(), "result") == [result("y1", "accepted"), result("y1", "confirmed")]


@async_test
async def test_call_service_refuses_entity_outside_initialised_scope() -> None:
    async with Harness(states={LAMP: "off", FAN: "on"}, policy=two_view_policy()) as h:
        c = await h.client(view="a")
        c.drain()
        upstream = h.gateway.upstream
        assert upstream.scope_ready(frozenset({LAMP})) and not upstream.scope_ready(frozenset({FAN}))
        try:
            await upstream.call_service(ServiceCall("switch", "turn_off", FAN), upstream.generation)
        except Exception as exc:  # noqa: BLE001 - the type is asserted below
            assert type(exc).__name__ == "UpstreamError" and str(exc) == "scope_not_ready"
        else:
            raise AssertionError("an unscoped call was sent")
        assert h.ha.service_calls == []
