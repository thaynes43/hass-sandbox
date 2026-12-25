"""Opt-in guards on an action: live eligibility and strict context correlation (OP1189).

``ActionSpec.eligible`` judges the target's latest raw HA state at command intake and
again immediately before dispatch. ``ActionSpec.require_context`` confirms only on an
observation carrying the non-empty, well-formed context HA returned for the call.
Neither is set by any production policy; actions that leave both at their defaults
keep the legacy behaviour, including the contextless fallback (OP1115).

Everything is in-process: the synthetic room policy, the mock HA, the fake clock and
the ASGI panel client. No network, device or real data.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Mapping
from typing import Any

import pytest

from panel_gateway.policy import ActionSpec, Policy, ServiceCall
from tests.harness import Harness, async_test, of_type
from tests.room_controls import (
    ROOM_LAMP,
    ROOM_SWITCH,
    ROOM_VIEW,
    room_policy,
    room_states,
)

CONFIRM_WINDOW = 3.0  # Limits.confirm_timeout default
Eligible = Callable[[Mapping[str, Any], str], bool]


def _opposite(args: Mapping[str, Any], state: str) -> bool:
    """Synthetic rule: only switch a lamp that is currently in the other state."""
    return state == ("off" if args["on"] else "on")


def guarded_policy(eligible: Eligible | None = _opposite, require_context: bool = False) -> Policy:
    """The offline room policy with only ``lamp.set`` opted in to the guards."""
    base = room_policy()
    lamp = base.features["lamp"]
    (action,) = lamp.actions
    guarded = dataclasses.replace(action, eligible=eligible, require_context=require_context)
    features = {**base.features, "lamp": dataclasses.replace(lamp, actions=(guarded,))}
    return Policy(features=features, views=base.views, profiles=base.profiles)


def room(policy: Policy, **overrides: str) -> Harness:
    return Harness(states=room_states(**overrides), policy=policy)


def cmd(epoch: int, action: str, on: bool, request_id: str = "c1") -> dict[str, Any]:
    return {"type": "command", "requestId": request_id, "epoch": epoch, "actionId": action, "args": {"on": on}}


def results(msgs: list[dict[str, Any]]) -> list[tuple[str, str]]:
    return [(m["requestId"], m["status"]) for m in of_type(msgs, "result")]


def lamp_calls(h: Harness) -> list[str]:
    return [c["service"] for c in h.ha.service_calls if c["target"]["entity_id"] == ROOM_LAMP]


async def open_room(h: Harness) -> tuple[Any, int]:
    c = await h.client(view=ROOM_VIEW)
    (snap,) = c.drain()
    return c, snap["epoch"]


def release_with_result(h: Harness, result: object) -> None:
    """Answer each held call with a forged success ``result`` (the mock's own ACK is well formed)."""
    held, h.ha._held = h.ha._held, []
    for conn, msg in held:
        conn.push({"id": msg["id"], "type": "result", "success": True, "result": result})


# --- the declaration -----------------------------------------------------------------


def test_fields_default_off_for_existing_callers() -> None:
    call = ServiceCall("light", "turn_on", ROOM_LAMP)
    spec = ActionSpec(
        action_id="x.set",
        feature="x",
        args={"on": "bool"},
        resolve=lambda _: call,
        confirm=lambda _a, _v: True,
        allowed_calls=frozenset({call}),
    )
    assert spec.eligible is None and spec.require_context is False
    for state in ("on", "off", "unavailable", "unknown", "", None):
        assert spec.permits({"on": True}, state) is True  # no guard: legacy checks decide alone


@pytest.mark.parametrize("state", ["unavailable", "unknown", "", None])
def test_no_usable_state_is_never_eligible_and_the_rule_is_not_consulted(state: str | None) -> None:
    seen: list[str] = []

    def anything(_: Mapping[str, Any], raw: str) -> bool:
        seen.append(raw)
        return True

    (action,) = guarded_policy(eligible=anything).features["lamp"].actions
    assert action.permits({"on": True}, state) is False
    assert seen == []


def test_a_failing_rule_is_ineligible() -> None:
    def broken(_: Mapping[str, Any], __: str) -> bool:
        raise KeyError("boom")

    (action,) = guarded_policy(eligible=broken).features["lamp"].actions
    assert action.permits({"on": True}, "off") is False


def test_a_truthy_non_bool_is_ineligible() -> None:
    (action,) = guarded_policy(eligible=lambda _a, _s: "yes").features["lamp"].actions  # type: ignore[arg-type,return-value]
    assert action.permits({"on": True}, "off") is False


# --- eligibility at intake -----------------------------------------------------------


@async_test
async def test_intake_rejects_an_ineligible_live_state_without_any_call() -> None:
    async with room(guarded_policy(), lamp="on") as h:
        c, epoch = await open_room(h)
        await c.send(cmd(epoch, "lamp.set", True))
        await h.clock.advance(0)
        assert results(c.drain()) == [("c1", "rejected")]
        assert h.ha.service_calls == []
        assert h.gateway.denials.get("target_ineligible") == 1


@async_test
async def test_intake_judges_the_latest_ha_state_not_the_displayed_snapshot() -> None:
    async with room(guarded_policy(), lamp="off") as h:
        c, epoch = await open_room(h)
        h.ha.set_state(ROOM_LAMP, "on")  # another actor; the display has not acted on the diff
        await h.clock.advance(0)
        c.drain()
        await c.send(cmd(epoch, "lamp.set", True))
        await h.clock.advance(0)
        assert results(c.drain()) == [("c1", "rejected")]
        assert h.ha.service_calls == []


@async_test
async def test_intake_denies_unavailable_even_when_the_rule_allows_everything() -> None:
    seen: list[str] = []

    def anything(_: Mapping[str, Any], raw: str) -> bool:
        seen.append(raw)
        return True

    async with room(guarded_policy(eligible=anything), lamp="unavailable") as h:
        c, epoch = await open_room(h)
        await c.send(cmd(epoch, "lamp.set", True))
        await h.clock.advance(0)
        assert results(c.drain()) == [("c1", "rejected")]
        assert h.ha.service_calls == [] and seen == []


@async_test
async def test_eligible_command_dispatches_and_confirms() -> None:
    seen: list[str] = []

    def rule(args: Mapping[str, Any], raw: str) -> bool:
        seen.append(raw)
        return _opposite(args, raw)

    async with room(guarded_policy(eligible=rule), lamp="off") as h:
        c, epoch = await open_room(h)
        await c.send(cmd(epoch, "lamp.set", True))
        await h.clock.advance(0)
        assert results(c.drain()) == [("c1", "accepted"), ("c1", "confirmed")]
        assert lamp_calls(h) == ["turn_on"]
        assert seen == ["off", "off"]  # intake and dispatch, each on the raw target state only


# --- eligibility again before dispatch ---------------------------------------------------


async def _queue_behind_held_switch(h: Harness) -> Any:
    """An unguarded call for a group without an answer yet, and an eligible lamp command that waits for it."""
    h.ha.make_group(ROOM_SWITCH)
    h.ha.hold_acks = True
    c, epoch = await open_room(h)
    await c.send(cmd(epoch, "switch.set", True, "c-switch"))
    await c.send(cmd(epoch, "lamp.set", True, "c-lamp"))
    await h.clock.advance(0)
    assert c.drain() == [] and len(h.ha.service_calls) == 1  # lamp passed intake and waits
    return c


@async_test
async def test_queued_command_rejected_when_the_target_changes_before_dispatch() -> None:
    async with room(guarded_policy(), lamp="off") as h:
        c = await _queue_behind_held_switch(h)
        h.ha.set_state(ROOM_LAMP, "on")  # another actor, after intake and before dispatch
        await h.clock.advance(0)
        h.ha.release_acks()
        await h.clock.advance(0)
        assert ("c-lamp", "rejected") in results(c.drain())
        assert lamp_calls(h) == []
        assert h.gateway.denials.get("target_ineligible_at_dispatch") == 1


@async_test
async def test_queued_command_rejected_when_the_target_goes_unavailable_before_dispatch() -> None:
    async with room(guarded_policy(eligible=lambda _a, _s: True), lamp="off") as h:
        c = await _queue_behind_held_switch(h)
        h.ha.set_state(ROOM_LAMP, "unavailable")
        await h.clock.advance(0)
        h.ha.release_acks()
        await h.clock.advance(0)
        assert ("c-lamp", "rejected") in results(c.drain())
        assert lamp_calls(h) == []


@async_test
async def test_queued_command_still_dispatches_when_the_target_stays_eligible() -> None:
    async with room(guarded_policy(), lamp="off") as h:
        c = await _queue_behind_held_switch(h)
        h.ha.release_acks()
        await h.clock.advance(0)
        h.ha.release_acks()  # the lamp call, now sent
        await h.clock.advance(0)
        assert sorted(results(c.drain())) == [
            ("c-lamp", "accepted"),
            ("c-lamp", "confirmed"),
            ("c-switch", "accepted"),
            ("c-switch", "confirmed"),
        ]
        assert lamp_calls(h) == ["turn_on"]


# --- strict context correlation ---------------------------------------------------------

MALFORMED_RESULTS: list[object] = [
    {},  # no context
    None,
    {"context": None},
    {"context": {}},
    {"context": {"id": ""}},
    {"context": {"id": 7}},
    {"context": {"id": "x" * 65}},
    {"context": ""},
    "not-an-object",
]


async def _held_lamp_on(h: Harness) -> Any:
    h.ha.apply_service_calls = False
    h.ha.hold_acks = True
    c, epoch = await open_room(h)
    await c.send(cmd(epoch, "lamp.set", True))
    assert c.drain() == [] and lamp_calls(h) == ["turn_on"]
    return c


@pytest.mark.parametrize("result", MALFORMED_RESULTS)
def test_require_context_never_confirms_without_a_usable_service_context(result: object) -> None:
    @async_test
    async def run() -> None:
        async with room(guarded_policy(eligible=None, require_context=True), lamp="off") as h:
            c = await _held_lamp_on(h)
            h.ha.set_state(ROOM_LAMP, "on")  # a correct, post-dispatch observation
            release_with_result(h, result)
            await h.clock.advance(0)
            h.ha.set_state(ROOM_LAMP, "off")
            h.ha.set_state(ROOM_LAMP, "on")  # and another after the ACK
            await h.clock.advance(CONFIRM_WINDOW + 0.1)
            assert results(c.drain()) == [("c1", "accepted"), ("c1", "error")]

    run()


@pytest.mark.parametrize("result", MALFORMED_RESULTS)
def test_without_require_context_the_contextless_fallback_is_unchanged(result: object) -> None:
    @async_test
    async def run() -> None:
        async with room(guarded_policy(eligible=None, require_context=False), lamp="off") as h:
            c = await _held_lamp_on(h)
            h.ha.set_state(ROOM_LAMP, "on")
            release_with_result(h, result)
            await h.clock.advance(0)
            assert results(c.drain()) == [("c1", "accepted"), ("c1", "confirmed")]

    run()


@async_test
async def test_require_context_rejects_a_correct_state_under_another_context() -> None:
    async with room(guarded_policy(eligible=None, require_context=True), lamp="off") as h:
        c = await _held_lamp_on(h)
        h.ha.set_state(ROOM_LAMP, "on", "ctx-other-actor")
        release_with_result(h, {"context": {"id": "ctx-call"}})
        await h.clock.advance(CONFIRM_WINDOW + 0.1)
        assert results(c.drain()) == [("c1", "accepted"), ("c1", "error")]


@async_test
async def test_require_context_rejects_a_correct_contextless_observation() -> None:
    async with room(guarded_policy(eligible=None, require_context=True), lamp="off") as h:
        c = await _held_lamp_on(h)
        h.ha.push_raw_event({"c": {ROOM_LAMP: {"+": {"s": "on"}}}})  # right state, no context
        h.ha.push_raw_event({"c": {ROOM_LAMP: {"+": {"s": "on", "c": ""}}}})  # right state, empty context
        release_with_result(h, {"context": {"id": "ctx-call"}})
        await h.clock.advance(CONFIRM_WINDOW + 0.1)
        assert results(c.drain()) == [("c1", "accepted"), ("c1", "error")]


@async_test
async def test_require_context_confirms_on_its_own_context() -> None:
    async with room(guarded_policy(eligible=None, require_context=True), lamp="off") as h:
        c = await _held_lamp_on(h)
        h.ha.set_state(ROOM_LAMP, "on", "ctx-call")
        release_with_result(h, {"context": {"id": "ctx-call"}})
        await h.clock.advance(0)
        assert results(c.drain()) == [("c1", "accepted"), ("c1", "confirmed")]


@async_test
async def test_guards_are_per_action_and_leave_an_unguarded_sibling_unchanged() -> None:
    """Only ``lamp.set`` opted in: ``switch.set`` keeps legacy intake and the contextless fallback."""
    async with room(guarded_policy(require_context=True), lamp="on", switch="on") as h:
        h.ha.ack_has_context = False
        c, epoch = await open_room(h)
        await c.send(cmd(epoch, "switch.set", True, "c-switch"))  # already on: legacy allows it
        await h.clock.advance(0)
        assert results(c.drain())[0] == ("c-switch", "accepted")
        assert [s["target"]["entity_id"] for s in h.ha.service_calls] == [ROOM_SWITCH]
        await h.clock.advance(CONFIRM_WINDOW + 0.1)  # no change observed: the first one ends in error
        assert results(c.drain()) == [("c-switch", "error")]
        h.ha.set_state(ROOM_SWITCH, "off")
        await h.clock.advance(0)
        c.drain()
        await c.send(cmd(epoch, "switch.set", True, "c-switch-2"))
        await h.clock.advance(0)  # contextless ACK, matching post-dispatch observation
        assert results(c.drain()) == [("c-switch-2", "accepted"), ("c-switch-2", "confirmed")]


@pytest.mark.parametrize("invalid", [" ", "\t", "ctx\n", "a b", "ctx\x00", "\u200b"])
def test_strict_action_cannot_match_repeated_invalid_context(invalid: str) -> None:
    @async_test
    async def run() -> None:
        async with room(guarded_policy(eligible=None, require_context=True), lamp="off") as h:
            c = await _held_lamp_on(h)
            h.ha.set_state(ROOM_LAMP, "on", invalid)
            release_with_result(h, {"context": {"id": invalid}})
            await h.clock.advance(0)
            await h.clock.advance(CONFIRM_WINDOW + 0.1)
            assert results(c.drain()) == [("c1", "accepted"), ("c1", "error")]

    run()
