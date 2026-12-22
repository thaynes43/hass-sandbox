"""Real HA compact context deltas preserve identity, never cached value evidence."""

from __future__ import annotations

import random
from typing import Any

import pytest

from panel_gateway.config import Limits
from panel_gateway.policy import ServiceCall
from panel_gateway.upstream import Dispatch, Upstream
from tests.fakes import FakeClock, MockHA
from tests.harness import async_test
from tests.room_controls import ROOM_LAMP
from tests.test_guarded_actions import (
    cmd,
    guarded_policy,
    open_room,
    results,
    room,
)

LAMP = "light.fixture_lamp"
CTX = "ctx-request"


def upstream(*, explicit_state: bool = False) -> Upstream:
    up = Upstream(
        transport=MockHA(), url="ws://ha.invalid/api/websocket", token=lambda: "synthetic",
        entity_ids=frozenset({LAMP}),
        allowed_calls=frozenset({ServiceCall("light", "turn_on", LAMP)}),
        clock=FakeClock(), rng=random.Random(1), limits=Limits(),
        attribute_keys={LAMP: frozenset({"brightness"})},
        observed_attributes={LAMP: frozenset({"brightness"})},
        observed_states=frozenset({LAMP}) if explicit_state else frozenset(),
    )
    up.desired = up.subscribed = frozenset({LAMP})
    up.available = True
    up.generation = 1
    up._replace({"a": {LAMP: {"s": "off", "a": {"brightness": 10}, "c": "ctx-before"}}})
    return up


def delta(up: Upstream, plus: dict[str, Any]) -> None:
    up._apply({"c": {LAMP: {"+": plus}}})


def dispatch(up: Upstream) -> Dispatch:
    return Dispatch(up.generation, up._obs_seq, CTX)


def test_fresh_state_inherits_explicit_context_across_context_metadata_deltas() -> None:
    up = upstream()
    call = dispatch(up)
    delta(up, {"c": {"id": CTX, "user_id": "synthetic-user"}})
    delta(up, {"c": {"parent_id": None}})
    delta(up, {"s": "on", "c": {"user_id": None}})
    assert up.correlated_states(LAMP, call, True)[-1][LAMP] == "on"
    delta(up, {"s": "off"})
    assert up.correlated_states(LAMP, call, True)[-1][LAMP] == "off"


def test_fresh_attributes_inherit_context_but_never_other_cached_attributes() -> None:
    up = upstream()
    delta(up, {"c": CTX})
    call = dispatch(up)
    delta(up, {"a": {"brightness": 200}})
    assert up.correlated_observations(LAMP, call, True) == [({LAMP: "off"}, {"brightness": 200})]
    assert up.correlated_states(LAMP, call, True) == []  # attributes cannot prove a state-only action
    call = dispatch(up)
    delta(up, {"lu": 123.0})
    delta(up, {"a": {"unrelated": 200}})
    delta(up, {"c": {"parent_id": None}})
    assert up.correlated_observations(LAMP, call, True) == []


def test_inherited_context_does_not_replace_explicit_state_proof() -> None:
    up = upstream(explicit_state=True)
    delta(up, {"c": CTX})
    call = dispatch(up)
    delta(up, {"a": {"brightness": 200}})
    assert up.correlated_observations(LAMP, call, True) == [({}, {"brightness": 200})]


@pytest.mark.parametrize("context", ["ctx-other", {"id": "ctx-other"}, None, "", {}, {"id": None}, {"id": 4}])
def test_unrelated_or_invalid_context_replaces_prior_identity(context: object) -> None:
    up = upstream()
    delta(up, {"c": CTX})
    call = dispatch(up)
    delta(up, {"c": context})
    delta(up, {"s": "on", "a": {"brightness": 200}})
    assert up.correlated_observations(LAMP, call, True) == []


@pytest.mark.parametrize("reset", ["remove", "replace", "clear", "add", "unavailable"])
def test_context_never_survives_entity_or_subscription_reset(reset: str) -> None:
    up = upstream()
    delta(up, {"c": CTX})
    if reset == "remove":
        up._apply({"r": [LAMP]})
    elif reset == "replace":
        up._replace({"a": {LAMP: {"s": "off"}}})
    elif reset == "clear":
        up._clear_state()
    elif reset == "unavailable":
        up._set_available(False)
        up._set_available(True)
    else:
        up._apply({"a": {LAMP: {"s": "off"}}})
    call = dispatch(up)
    delta(up, {"s": "on", "a": {"brightness": 200}})
    assert up.correlated_observations(LAMP, call, True) == []


def test_prior_observation_wrong_generation_and_missing_ack_context_stay_unconfirmed() -> None:
    up = upstream()
    delta(up, {"s": "on", "c": CTX})
    call = dispatch(up)
    assert up.correlated_observations(LAMP, call, True) == []
    delta(up, {"s": "off"})
    assert up.correlated_observations(LAMP, Dispatch(0, call.mark, CTX), True) == []
    assert up.correlated_observations(LAMP, Dispatch(1, call.mark, None), True) == []


@pytest.mark.parametrize("plus", [{"c": CTX}, {"lu": 123.0}, {"a": {"unrelated": 1}}])
def test_strict_context_never_confirms_cached_state_but_legacy_behavior_remains(plus: dict[str, Any]) -> None:
    up = upstream()
    delta(up, {"s": "on", "c": CTX})
    call = dispatch(up)
    delta(up, plus)
    assert up.correlated_observations(LAMP, call, True) == []
    assert up.correlated_states(LAMP, call, False) == [{LAMP: "on"}]


@async_test
async def test_strict_action_needs_fresh_state_after_explicit_call_context() -> None:
    async with room(guarded_policy(require_context=True), lamp="off") as h:
        h.ha.apply_service_calls = False
        h.ha.ack_context = CTX
        client, epoch = await open_room(h)
        await client.send(cmd(epoch, "lamp.set", True))
        await h.clock.advance(0)
        assert results(client.drain()) == [("c1", "accepted")]
        # ACK does not seed the subscription context; this keeps its old identity.
        h.ha.push_raw_event({"c": {ROOM_LAMP: {"+": {"s": "off"}}}})
        # Explicit context alone cannot prove the requested transition from off.
        h.ha.push_raw_event({"c": {ROOM_LAMP: {"+": {"c": CTX}}}})
        await h.clock.advance(0)
        assert results(client.drain()) == []
        h.ha.push_raw_event({"c": {ROOM_LAMP: {"+": {"s": "on"}}}})
        await h.clock.advance(0)
        assert results(client.drain()) == [("c1", "confirmed")]


@async_test
async def test_context_only_delta_cannot_claim_another_actors_cached_state() -> None:
    async with room(guarded_policy(require_context=True), lamp="off") as h:
        h.ha.apply_service_calls = False
        h.ha.ack_context = CTX
        client, epoch = await open_room(h)
        await client.send(cmd(epoch, "lamp.set", True))
        await h.clock.advance(0)
        assert results(client.drain()) == [("c1", "accepted")]
        h.ha.set_state(ROOM_LAMP, "on", "ctx-other")
        h.ha.push_raw_event({"c": {ROOM_LAMP: {"+": {"c": CTX}}}})
        h.ha.push_raw_event({"c": {ROOM_LAMP: {"+": {"lu": 123.0}}}})
        await h.clock.advance(3.1)
        assert results(client.drain()) == [("c1", "error")]
