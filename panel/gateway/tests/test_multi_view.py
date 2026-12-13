"""Regression tests for OP1117: missing targets, concurrent views, multi-entity confirmation.

1. A view whose target HA never reported (or reports unavailable) must not
   accept commands for it, and must recover once HA reports the entity.
2. Two displays on different views: opening, changing or closing one view must
   not drop the other view's initialised subscription, and a view is never
   advertised ready before its own subscription has been initialised.
3. A confirmation predicate that reads several entities is judged on the
   states as HA held them at the correlated observation, never on a hybrid of
   that observation and later, unrelated changes.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from panel_gateway.policy import (
    ActionSpec,
    FeatureSpec,
    Policy,
    Profile,
    ServiceCall,
    ViewSpec,
)
from tests.harness import Harness, async_test, of_type
from tests.test_protocol import command
from tests.test_recovery_races import FAN, LAMP, _event, result, two_view_policy


def _available(msgs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [m for m in of_type(msgs, "snapshot") if m["available"]]


# --- 1. missing or unavailable target -------------------------------------------------


@async_test
async def test_missing_target_rejects_commands_and_recovers_when_reported() -> None:
    async with Harness(states={LAMP: "off"}, policy=two_view_policy()) as h:  # HA has no FAN
        c = await h.client(view="b")
        (snap,) = c.drain()
        assert snap["viewId"] == "b" and snap["model"] == {}  # nothing shown as controllable
        await c.send(command(snap["epoch"], "missing", True, "fan.set"))
        assert of_type(c.drain(), "result") == [result("missing", "rejected")]
        assert h.ha.service_calls == []
        h.ha.states[FAN] = "off"  # the entity appears later in HA
        h.ha.push_raw_event({"a": {FAN: {"s": "off", "c": "ctx-new"}}})
        await h.clock.advance(0)
        (diff,) = of_type(c.drain(), "diff")
        assert diff["changes"] == {"fan": {"on": False}}
        await c.send(command(snap["epoch"], "found", True, "fan.set"))
        assert of_type(c.drain(), "result") == [result("found", "accepted"), result("found", "confirmed")]


@async_test
async def test_unavailable_target_rejects_commands_until_it_returns() -> None:
    async with Harness(states={LAMP: "off", FAN: "off"}, policy=two_view_policy()) as h:
        c = await h.client(view="b")
        (snap,) = c.drain()
        h.ha.set_state(FAN, "unavailable")
        await h.clock.advance(0)
        (diff,) = of_type(c.drain(), "diff")
        assert diff["removed"] == ["fan"]
        await c.send(command(snap["epoch"], "gone", True, "fan.set"))
        assert of_type(c.drain(), "result") == [result("gone", "rejected")]
        assert h.ha.service_calls == []
        h.ha.set_state(FAN, "off")
        await h.clock.advance(0)
        c.drain()
        await c.send(command(snap["epoch"], "back", True, "fan.set"))
        assert of_type(c.drain(), "result") == [result("back", "accepted"), result("back", "confirmed")]


@async_test
async def test_upstream_refuses_a_call_to_a_missing_target() -> None:
    async with Harness(states={LAMP: "off"}, policy=two_view_policy()) as h:
        c = await h.client(view="b")
        c.drain()
        upstream = h.gateway.upstream
        assert upstream.scope_ready(frozenset({FAN})) and not upstream.controllable(FAN)
        try:
            await upstream.call_service(ServiceCall("switch", "turn_on", FAN), upstream.generation)
        except Exception as exc:  # noqa: BLE001 - the type is asserted below
            assert type(exc).__name__ == "UpstreamError" and str(exc) == "target_unavailable"
        else:
            raise AssertionError("a call to a missing target was sent")
        assert h.ha.service_calls == []


# --- 2. two displays on different views -----------------------------------------------


@async_test
async def test_opening_a_second_view_keeps_the_first_views_subscription_ready() -> None:
    async with Harness(states={LAMP: "off", FAN: "on"}, policy=two_view_policy()) as h:
        x = await h.client(view="a", request_id="x-hello")
        (x_snap,) = _available(x.drain())
        h.ha.hold_sub_events = True
        y = await h.client(view="b", request_id="y-hello")  # B's first event is held
        await h.clock.advance(0)
        assert _available(y.drain()) == []  # never ready before B is initialised
        assert of_type(x.drain(), "snapshot") == []  # A stays initialised: no readiness change
        await x.send(command(x_snap["epoch"], "x1", True, "lamp.set"))
        assert of_type(x.drain(), "result") == [result("x1", "accepted"), result("x1", "confirmed")]
        h.ha.hold_sub_events = False
        h.ha.release_sub_events()
        await h.clock.advance(0)
        (y_snap,) = _available(y.drain())
        assert y_snap["model"] == {"fan": {"on": True}}
        assert sorted(sorted(s) for s in h.ha.active_scopes()) == [sorted([FAN, LAMP])]
        await y.send(command(y_snap["epoch"], "y1", False, "fan.set"))
        assert of_type(y.drain(), "result") == [result("y1", "accepted"), result("y1", "confirmed")]
        assert of_type(x.drain(), "snapshot") == []


@async_test
async def test_closing_one_view_keeps_the_other_views_subscription_ready() -> None:
    async with Harness(states={LAMP: "off", FAN: "on"}, policy=two_view_policy()) as h:
        x = await h.client(view="a", request_id="x-hello")
        y = await h.client(view="b", request_id="y-hello")
        (x_snap,) = _available(x.drain())
        y.drain()
        h.ha.hold_sub_events = True
        await y.disconnect()  # scope shrinks to A; the new subscription's first event is held
        await h.clock.advance(0)
        await x.send(command(x_snap["epoch"], "x1", True, "lamp.set"))
        assert of_type(x.drain(), "result") == [result("x1", "accepted"), result("x1", "confirmed")]
        h.ha.hold_sub_events = False
        h.ha.release_sub_events()
        await h.clock.advance(0)
        assert h.ha.active_scopes() == [[LAMP]]
        assert of_type(x.drain(), "snapshot") == []
        h.ha.set_state(LAMP, "off")
        await h.clock.advance(0)
        assert of_type(x.drain(), "diff")[-1]["changes"] == {"lamp": {"on": False}}


@async_test
async def test_view_swap_is_ready_only_after_its_own_first_event() -> None:
    async with Harness(states={LAMP: "off", FAN: "on"}, policy=two_view_policy()) as h:
        x = await h.client(view="a", request_id="x-hello")
        y = await h.client(view="a", request_id="y-hello")
        x.drain(), y.drain()
        h.ha.hold_sub_events = True
        await y.send({"type": "view", "viewId": "b", "requestId": "y-b"})
        await h.clock.advance(0)
        assert _available(y.drain()) == []
        h.ha.set_state(FAN, "off")  # a change on the not-yet-initialised subscription's entity
        await h.clock.advance(0)
        assert of_type(y.drain(), "diff") == []
        h.ha.hold_sub_events = False
        h.ha.release_sub_events()
        await h.clock.advance(0)
        (ready,) = _available(y.drain())
        assert ready["viewId"] == "b" and ready["model"] == {"fan": {"on": False}}
        assert of_type(x.drain(), "snapshot") == []


# --- 3. multi-entity confirmation -----------------------------------------------------


def _both_policy() -> Policy:
    """Feature ``both`` reads lamp and fan; ``both.lamp`` switches the lamp and confirms on both."""
    on, off = ServiceCall("light", "turn_on", LAMP), ServiceCall("light", "turn_off", LAMP)

    def project(states: Mapping[str, str]) -> dict[str, bool] | None:
        lamp, fan = states.get(LAMP), states.get(FAN)
        if lamp not in ("on", "off") or fan not in ("on", "off"):
            return None
        return {"on": lamp == "on" and fan == "on"}

    def resolve(args: Mapping[str, Any]) -> ServiceCall:
        return on if args["on"] else off

    def confirm(args: Mapping[str, Any], value: Any) -> bool:
        return bool(value == {"on": args["on"]})

    action = ActionSpec("both.lamp", "both", {"on": "bool"}, resolve, confirm, frozenset({on, off}))
    both = FeatureSpec("both", frozenset({LAMP, FAN}), project, (action,))
    views = {"a": ViewSpec("a", ("both",))}
    profiles = {
        "everyday": Profile("everyday", frozenset(views), frozenset({"both.lamp"})),
        "readonly": Profile("readonly", frozenset(views)),
    }
    return Policy(features={"both": both}, views=views, profiles=profiles)


async def _held_both(h: Harness) -> Any:
    h.ha.apply_service_calls = False
    h.ha.hold_acks = True
    h.ha.ack_context = "ctx-A"
    c = await h.client(view="a")
    (snap,) = c.drain()
    await c.send(command(snap["epoch"], "c1", True, "both.lamp"))
    assert len(h.ha.service_calls) == 1
    return c


@async_test
async def test_multi_entity_confirmation_never_combines_an_observation_with_later_states() -> None:
    async with Harness(states={LAMP: "off", FAN: "off"}, policy=_both_policy()) as h:
        c = await _held_both(h)
        h.ha.push_raw_event(_event(LAMP, "on", "ctx-A"))  # our call: lamp on, fan still off
        h.ha.push_raw_event(_event(LAMP, "off", "ctx-B"))  # someone turns the lamp off
        h.ha.push_raw_event(_event(FAN, "on", "ctx-C"))  # an unrelated actor turns the fan on
        h.ha.release_acks()
        await h.clock.advance(0)
        assert of_type(c.drain(), "result") == [result("c1", "accepted")]
        await h.clock.advance(3.1)
        assert of_type(c.drain(), "result") == [result("c1", "error")]


@async_test
async def test_multi_entity_confirmation_keeps_a_legitimate_historical_match() -> None:
    async with Harness(states={LAMP: "off", FAN: "on"}, policy=_both_policy()) as h:
        c = await _held_both(h)
        h.ha.push_raw_event(_event(LAMP, "on", "ctx-A"))  # both on at this observation
        h.ha.push_raw_event(_event(FAN, "off", "ctx-C"))  # then the fan goes off
        h.ha.release_acks()
        await h.clock.advance(0)
        assert of_type(c.drain(), "result") == [result("c1", "accepted"), result("c1", "confirmed")]
