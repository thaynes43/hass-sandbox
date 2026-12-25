"""Two-speaker bounded volume steps through the real gateway against the synthetic HA (OP1228).

Two fixed synthetic players from ``tests.volume_controls``. The mock HA never applies a
volume call itself: each test forges the player's observation, with the call's context
or another one, carrying a ``volume_level`` or not, so what confirms is explicit.
Everything is in-process: mock HA, fake clock and ASGI panel client. No network,
device or real data.
"""

from __future__ import annotations

from typing import Any

import pytest

from panel_gateway.connected import load_policy
from panel_gateway.fixture import fixture_policy
from panel_gateway.policy import (
    ActionSpec,
    FeatureSpec,
    Policy,
    PolicyError,
    ServiceCall,
)
from tests.harness import SESSION_RO, Harness, async_test, of_type
from tests.test_connected import binding
from tests.transport_controls import transport_policy
from tests.volume_controls import (
    ACTION_IDS,
    DEN_PLAYER,
    KITCHEN_PLAYER,
    PLAYERS,
    READ_ONLY_VIEW,
    VOLUME_ATTRIBUTE,
    VOLUME_ENTITIES,
    VOLUME_VIEW,
    allowed_levels,
    volume_attributes,
    volume_call,
    volume_policy,
    volume_states,
)

CONFIRM_WINDOW = 3.0  # Limits.confirm_timeout default
CTX = "ctx-volume-call"
INITIAL_MODEL = {"kitchen": {"state": "paused", "volume": 35}, "den": {"state": "playing", "volume": 45}}
VOLUME = {"kitchen": 35, "den": 45}
OTHER = {"kitchen": "den", "den": "kitchen"}
_ABSENT = object()


def volume(
    states: dict[str, str] | None = None, attributes: dict[str, dict[str, object]] | None = None
) -> Harness:
    h = Harness(states=volume_states() if states is None else states, policy=volume_policy())
    h.ha.attributes = volume_attributes() if attributes is None else attributes
    h.ha.apply_service_calls = False  # the mock only knows turn_on/turn_off; tests forge observations
    h.ha.ack_context = CTX
    return h


def cmd(epoch: int, action: str, args: Any, request_id: str = "c1") -> dict[str, Any]:
    return {"type": "command", "requestId": request_id, "epoch": epoch, "actionId": action, "args": args}


def step(key: str, level: int, request_id: str = "c1", epoch: int = 0, start: int | None = None) -> dict[str, Any]:
    return cmd(epoch, f"{key}.volume", {"from": VOLUME[key] if start is None else start, "level": level}, request_id)


def calls(h: Harness) -> list[tuple[str, str, str, float]]:
    out = []
    for call in h.ha.service_calls:
        # Exactly the fixed call: one fixed data key, no extra target keys, nothing else a display chose.
        assert set(call) == {"id", "type", "domain", "service", "service_data", "target"}
        assert set(call["target"]) == {"entity_id"} and set(call["service_data"]) == {VOLUME_ATTRIBUTE}
        out.append((call["domain"], call["service"], call["target"]["entity_id"], call["service_data"][VOLUME_ATTRIBUTE]))
    return out


def expected(key: str, level: int) -> tuple[str, str, str, float]:
    return ("media_player", "volume_set", PLAYERS[key], level / 100)


def results(msgs: list[dict[str, Any]]) -> list[tuple[str, str]]:
    return [(m["requestId"], m["status"]) for m in of_type(msgs, "result")]


def report(
    h: Harness,
    key: str,
    *,
    level: object = _ABSENT,
    state: str | None = None,
    context: str | None = None,
    attributes: dict[str, object] | None = None,
    removed: list[str] | None = None,
) -> None:
    """Forge one compact HA change for a player: optional state, attributes and context."""
    plus: dict[str, Any] = {}
    if state is not None:
        plus["s"] = state
    attrs = dict(attributes or {})
    if level is not _ABSENT:
        attrs[VOLUME_ATTRIBUTE] = level
    if attrs:
        plus["a"] = attrs
    if context is not None:
        plus["c"] = context
    change: dict[str, Any] = {"+": plus}
    if removed:
        change["-"] = {"a": removed}
    h.ha.push_raw_event({"c": {PLAYERS[key]: change}})


async def open_view(h: Harness, **kw: Any) -> tuple[Any, int]:
    c = await h.client(view=VOLUME_VIEW, **kw)
    (snap,) = c.drain()
    return c, snap["epoch"]


async def send_step(h: Harness, key: str, level: int, request_id: str = "c1", start: int | None = None) -> Any:
    c, epoch = await open_view(h)
    await c.send(step(key, level, request_id, epoch, start))
    await h.clock.advance(0)
    return c


# --- the policy itself -------------------------------------------------------------------------


def test_policy_declares_two_players_and_one_fixed_call_per_level() -> None:
    policy = volume_policy()
    assert policy.entity_ids == VOLUME_ENTITIES == {KITCHEN_PLAYER, DEN_PLAYER}
    assert set(policy.actions) == set(ACTION_IDS)
    assert policy.allowed_calls == {volume_call(e, level) for e in VOLUME_ENTITIES for level in range(101)}
    assert all(c.well_formed and c.service_data() == {VOLUME_ATTRIBUTE: c.volume_level} for c in policy.allowed_calls)
    for action in policy.actions.values():  # an action reaches only its own player
        assert {c.entity_id for c in action.allowed_calls} == {PLAYERS[action.feature]}
    assert policy.entity_attributes == {e: {VOLUME_ATTRIBUTE} for e in VOLUME_ENTITIES}
    assert policy.confirm_attributes == {e: {VOLUME_ATTRIBUTE} for e in VOLUME_ENTITIES}
    assert policy.view_entities(READ_ONLY_VIEW) == frozenset()
    assert policy.profiles["readonly"].actions == frozenset()


@pytest.mark.parametrize("key", list(PLAYERS))
@pytest.mark.parametrize("level", [0, 7, 40, 100])
def test_each_action_resolves_to_its_exact_call(key: str, level: int) -> None:
    spec = volume_policy().actions[f"{key}.volume"]
    call = spec.service_call(spec.validate_args({"from": 50, "level": level}))
    assert call == ServiceCall("media_player", "volume_set", PLAYERS[key], volume_level=level / 100)


@pytest.mark.parametrize(
    ("args", "reason"),
    [
        ({}, "args_shape"),
        ({"level": 40}, "args_shape"),
        ({"from": 35, "level": 40, "entity_id": DEN_PLAYER}, "args_shape"),
        ({"from": 35, "level": 40, "volume_level": 0.4}, "args_shape"),
        ({"from": True, "level": 40}, "args_type"),
        ({"from": 35, "level": False}, "args_type"),
        ({"from": 35, "level": 40.0}, "args_type"),
        ({"from": 35, "level": "40"}, "args_type"),
        ({"from": 35, "level": None}, "args_type"),
        ({"from": 35, "level": 101}, "args_type"),
        ({"from": -1, "level": 4}, "args_type"),
    ],
)
def test_malformed_args_fail_policy(args: object, reason: str) -> None:
    with pytest.raises(PolicyError, match=reason):
        volume_policy().actions["kitchen.volume"].validate_args(args)


def _one_action_policy(*calls: ServiceCall, confirm_attributes: frozenset[str] = frozenset()) -> Policy:
    action = ActionSpec(
        "x.set", "x", {"on": "bool"}, lambda _a: calls[0], lambda _a, _v: False, frozenset(calls),
        confirm_attributes=confirm_attributes,
    )
    feature = FeatureSpec("x", frozenset({KITCHEN_PLAYER}), lambda _s: None, (action,))
    return Policy({"x": feature}, {}, {})


@pytest.mark.parametrize(
    ("call", "reason"),
    [
        (ServiceCall("media_player", "volume_set", KITCHEN_PLAYER), "action_declaration"),
        (ServiceCall("media_player", "media_play", KITCHEN_PLAYER, volume_level=0.5), "action_declaration"),
        (ServiceCall("media_player", "volume_set", KITCHEN_PLAYER, volume_level=1.01), "action_declaration"),
        (ServiceCall("media_player", "volume_set", KITCHEN_PLAYER, volume_level=-0.0001), "action_declaration"),
        (ServiceCall("media_player", "volume_set", KITCHEN_PLAYER, volume_level=float("nan")), "action_declaration"),
        (ServiceCall("media_player", "volume_set", KITCHEN_PLAYER, volume_level=True), "action_declaration"),
        (ServiceCall("media_player", "volume_set", KITCHEN_PLAYER, volume_level=1), "action_declaration"),
    ],
)
def test_only_volume_set_carries_only_a_bounded_level(call: ServiceCall, reason: str) -> None:
    with pytest.raises(PolicyError, match=reason):
        _one_action_policy(call)


def test_confirmation_attributes_must_be_declared_by_the_feature() -> None:
    with pytest.raises(PolicyError, match="action_attributes_undeclared"):
        _one_action_policy(volume_call(KITCHEN_PLAYER, 40), confirm_attributes=frozenset({VOLUME_ATTRIBUTE}))


def test_no_production_or_legacy_policy_declares_data_or_confirmation_attributes() -> None:
    for policy in (fixture_policy(), load_policy(binding()), transport_policy()):
        assert all(c.volume_level is None and c.service_data() is None for c in policy.allowed_calls)
        assert policy.confirm_attributes == {}
        assert all(a.admit is None for a in policy.actions.values())
    assert load_policy(binding()).actions == {}


@pytest.mark.parametrize(
    ("volume", "levels"), [(0, {5}), (2, {0, 7}), (35, {30, 40}), (98, {93, 100}), (100, {95})]
)
def test_allowed_levels_are_one_clipped_step(volume: int, levels: set[int]) -> None:
    assert allowed_levels(volume) == levels


# --- views and projection -----------------------------------------------------------------------


@async_test
async def test_view_snapshot_shows_whole_percent_volume_and_home_is_read_only() -> None:
    async with volume() as h:
        c = await h.client(view=VOLUME_VIEW)
        (snap,) = c.drain()
        assert snap["model"] == INITIAL_MODEL
        assert [sorted(s) for s in h.ha.active_scopes()] == [sorted(VOLUME_ENTITIES)]
        # Only the allowlisted key is cached, never the rest of HA's attributes.
        assert h.gateway.upstream.attributes == {KITCHEN_PLAYER: {VOLUME_ATTRIBUTE: 0.35}, DEN_PLAYER: {VOLUME_ATTRIBUTE: 0.45}}

        home = await h.client(view=READ_ONLY_VIEW)
        (hs,) = home.drain()
        assert hs["model"] == {}
        for i, action in enumerate(ACTION_IDS):
            await home.send(cmd(hs["epoch"], action, {"from": 35, "level": 40}, f"h{i}"))
        assert results(home.drain()) == [("h0", "rejected"), ("h1", "rejected")]
        assert h.ha.service_calls == []
        assert h.gateway.denials == {"action_not_in_view": 2}


@pytest.mark.parametrize("bad", [None, True, False, "0.4", 1.5, -0.1, float("inf"), [0.4]])
def test_missing_or_invalid_volume_is_omitted_and_refused(bad: object) -> None:
    @async_test
    async def run() -> None:
        async with volume(attributes=volume_attributes(den=bad)) as h:
            c, epoch = await open_view(h)
            assert c is not None
            assert h.gateway.project(VOLUME_VIEW) == {**INITIAL_MODEL, "den": {"state": "playing"}}
            await c.send(step("den", 50, epoch=epoch))
            await h.clock.advance(0)
            assert results(c.drain()) == [("c1", "rejected")]
            assert h.ha.service_calls == []
            assert h.gateway.denials == {"target_ineligible": 1}

    run()


@async_test
async def test_integer_volume_level_is_accepted_as_a_level() -> None:
    async with volume(attributes=volume_attributes(kitchen=0, den=1)) as h:
        c = await h.client(view=VOLUME_VIEW)
        assert c.drain()[0]["model"] == {"kitchen": {"state": "paused", "volume": 0}, "den": {"state": "playing", "volume": 100}}


# --- exact calls, isolation and confirmation ---------------------------------------------------


@pytest.mark.parametrize("up", [True, False])
@pytest.mark.parametrize("key", list(PLAYERS))
def test_step_sends_exact_call_and_confirms_only_on_own_reported_volume(key: str, up: bool) -> None:
    @async_test
    async def run() -> None:
        async with volume() as h:
            level = VOLUME[key] + (5 if up else -5)
            c = await send_step(h, key, level)
            assert results(c.drain()) == [("c1", "accepted")]
            assert calls(h) == [expected(key, level)]
            report(h, OTHER[key], level=level / 100, context=CTX)  # the other speaker, this call's context
            report(h, key, state="playing", context=CTX)  # own speaker, own context, state only
            report(h, key, attributes={"media_title": "x"}, context=CTX)  # own context, unrelated attribute
            report(h, key, level=level / 100, context="ctx-someone-else")  # own speaker, foreign context
            await h.clock.advance(0)
            assert results(c.drain()) == []
            report(h, key, level=level / 100, context=CTX)
            await h.clock.advance(0)
            msgs = c.drain()
            assert results(msgs) == [("c1", "confirmed")]
            assert calls(h) == [expected(key, level)]
            assert h.gateway.denials == {}

    run()


@async_test
async def test_cached_matching_volume_never_confirms_a_later_state_only_observation() -> None:
    async with volume() as h:
        c = await send_step(h, "kitchen", 40)
        report(h, "kitchen", level=0.4, context="ctx-another-screen")  # cache now shows 40
        await h.clock.advance(0)
        report(h, "kitchen", state="playing", context=CTX)  # own context, no volume reported
        report(h, "kitchen", attributes={"media_title": "x"}, context=CTX)
        await h.clock.advance(0)
        msgs = c.drain()
        assert results(msgs) == [("c1", "accepted")]
        assert h.gateway.project(VOLUME_VIEW)["kitchen"] == {"state": "playing", "volume": 40}
        await h.clock.advance(CONFIRM_WINDOW)
        assert results(c.drain()) == [("c1", "error")]


@async_test
async def test_matching_observation_from_before_the_call_never_confirms() -> None:
    async with volume() as h:
        c, epoch = await open_view(h)
        report(h, "kitchen", level=0.4, context=CTX)  # 40 under the very context HA will return
        report(h, "kitchen", level=0.35, context="ctx-back")  # and back to 35 before the step
        await h.clock.advance(0)
        c.drain()
        await c.send(step("kitchen", 40, epoch=epoch))
        await h.clock.advance(0)
        assert results(c.drain()) == [("c1", "accepted")]
        assert any(seen.reported == {VOLUME_ATTRIBUTE: 0.4} for seen in h.gateway.upstream._observations[KITCHEN_PLAYER])
        await h.clock.advance(CONFIRM_WINDOW)
        assert results(c.drain()) == [("c1", "error")]


@async_test
async def test_volume_reported_after_send_but_before_the_ack_confirms() -> None:
    async with volume() as h:
        h.ha.event_before_ack = True  # HA may emit the state change before the call's result
        h.ha.hold_acks = True
        c = await send_step(h, "kitchen", 40)
        report(h, "kitchen", level=0.4, context=CTX)
        await h.clock.advance(0)
        h.ha.release_acks()
        await h.clock.advance(0)
        assert results(c.drain()) == [("c1", "accepted"), ("c1", "confirmed")]


@pytest.mark.parametrize(
    "observation",
    [
        {"level": 0.45, "context": CTX},  # wrong volume
        {"level": 0.4, "state": "buffering", "context": CTX},  # right volume, not settled
        {"level": True, "context": CTX},  # invalid value
        {"removed": [VOLUME_ATTRIBUTE], "context": CTX},  # volume attribute removed
        {"level": 0.4},  # no context
    ],
)
def test_non_matching_observations_never_confirm(observation: dict[str, Any]) -> None:
    @async_test
    async def run() -> None:
        async with volume() as h:
            c = await send_step(h, "kitchen", 40)
            report(h, "kitchen", **observation)
            await h.clock.advance(0)
            assert results(c.drain()) == [("c1", "accepted")]
            await h.clock.advance(CONFIRM_WINDOW)
            assert results(c.drain()) == [("c1", "error")]
            assert calls(h) == [expected("kitchen", 40)]

    run()


@async_test
async def test_removed_player_never_confirms_and_then_refuses() -> None:
    async with volume() as h:
        c = await send_step(h, "den", 50)
        h.ha.push_raw_event({"r": [DEN_PLAYER]})
        await h.clock.advance(CONFIRM_WINDOW)
        msgs = c.drain()
        assert results(msgs) == [("c1", "accepted"), ("c1", "error")]
        assert [d["removed"] for d in of_type(msgs, "diff")] == [["den"]]
        c2, epoch2 = await open_view(h)
        await c2.send(step("den", 50, "c2", epoch2))
        assert results(c2.drain()) == [("c2", "rejected")]
        assert h.gateway.denials == {"target_unavailable": 1}
        assert len(calls(h)) == 1


@async_test
async def test_missing_call_context_never_confirms() -> None:
    async with volume() as h:
        h.ha.ack_has_context = False
        c = await send_step(h, "kitchen", 40)
        report(h, "kitchen", level=0.4)  # contextless, matching volume
        report(h, "kitchen", level=0.4, context="ctx-unrelated")
        await h.clock.advance(CONFIRM_WINDOW + 0.1)
        assert results(c.drain()) == [("c1", "accepted"), ("c1", "error")]
        assert len(calls(h)) == 1


@async_test
async def test_reconnect_after_dispatch_never_confirms() -> None:
    async with volume() as h:
        c = await send_step(h, "kitchen", 40)
        h.ha.attributes = volume_attributes(kitchen=0.4)
        h.ha.contexts[KITCHEN_PLAYER] = CTX  # the new connection's first event even carries the context
        for conn in list(h.ha.connections):
            conn.drop()
        msgs = await h.tick(c, CONFIRM_WINDOW + 2)
        assert results(msgs) == [("c1", "accepted"), ("c1", "error")]
        assert h.gateway.upstream.generation == 2
        assert len(calls(h)) == 1


# --- rejection and refusal at intake -----------------------------------------------------------


@pytest.mark.parametrize(
    ("args", "reason"),
    [
        ({"from": 35, "level": 35}, "target_ineligible"),  # duplicate level
        ({"from": 30, "level": 35}, "target_ineligible"),  # stale baseline
        ({"from": 40, "level": 45}, "target_ineligible"),  # stale baseline
        ({"from": 35, "level": 45}, "target_ineligible"),  # two steps
        ({"from": 35, "level": 36}, "target_ineligible"),  # not a step
        ({"from": 35, "level": 0}, "target_ineligible"),
        ({"from": 35, "level": True}, "args_type"),
        ({"from": 35, "level": 40.0}, "args_type"),
        ({"from": 35, "level": 140}, "args_type"),
        ({"from": 35}, "args_shape"),
        ({"from": 35, "level": 40, "entity_id": DEN_PLAYER}, "args_shape"),
        ({"from": 35, "level": 40, "service_data": {"volume_level": 1}}, "args_shape"),
    ],
)
def test_invalid_steps_rejected_without_calls(args: dict[str, Any], reason: str) -> None:
    @async_test
    async def run() -> None:
        async with volume() as h:
            c, epoch = await open_view(h)
            await c.send(cmd(epoch, "kitchen.volume", args))
            assert results(c.drain()) == [("c1", "rejected")]
            assert h.ha.service_calls == []
            assert h.gateway.denials == {reason: 1}

    run()


@pytest.mark.parametrize(
    ("level", "start", "ok", "bad"),
    [(1.0, 100, 95, 100), (0.98, 98, 100, 103), (0.98, 98, 93, 88), (0.0, 0, 5, 0), (0.02, 2, 0, 3)],
)
def test_steps_clip_to_the_range(level: float, start: int, ok: int, bad: int) -> None:
    @async_test
    async def run() -> None:
        async with volume(attributes=volume_attributes(den=level)) as h:
            c, epoch = await open_view(h)
            await c.send(step("den", bad, "c-bad", epoch, start))
            await c.send(step("den", ok, "c-ok", epoch, start))
            await h.clock.advance(0)
            assert results(c.drain()) == [("c-bad", "rejected"), ("c-ok", "accepted")]
            assert calls(h) == [expected("den", ok)]

    run()


@pytest.mark.parametrize(("state", "reason"), [("buffering", "target_ineligible"), ("unavailable", "target_unavailable")])
def test_unsettled_or_unavailable_player_is_refused(state: str, reason: str) -> None:
    @async_test
    async def run() -> None:
        async with volume(volume_states(den=state)) as h:
            c, epoch = await open_view(h)
            await c.send(step("den", 50, epoch=epoch))
            assert results(c.drain()) == [("c1", "rejected")]
            assert h.gateway.denials == {reason: 1}
            assert h.ha.service_calls == []

    run()


@async_test
async def test_readonly_profile_is_denied_every_action() -> None:
    async with volume() as h:
        ro = await h.client(token=SESSION_RO, view=READ_ONLY_VIEW)
        (snap,) = ro.drain()
        for i, action in enumerate(ACTION_IDS):
            await ro.send(cmd(snap["epoch"], action, {"from": 35, "level": 40}, f"ro{i}"))
        assert results(ro.drain()) == [("ro0", "rejected"), ("ro1", "rejected")]
        assert h.gateway.denials == {"action_not_allowed": 2}
        assert h.ha.service_calls == []


@async_test
async def test_second_step_on_a_stale_baseline_after_confirmation_is_refused() -> None:
    async with volume() as h:
        c, epoch = await open_view(h)
        await c.send(step("kitchen", 40, "c1", epoch))
        report(h, "kitchen", level=0.4, context=CTX)
        await h.clock.advance(0)
        assert results(c.drain()) == [("c1", "accepted"), ("c1", "confirmed")]
        await c.send(step("kitchen", 40, "c2", epoch))  # from 35 again: stale
        h.ha.ack_context = "ctx-volume-second"
        await c.send(step("kitchen", 45, "c3", epoch, start=40))
        await h.clock.advance(0)
        assert results(c.drain()) == [("c2", "rejected"), ("c3", "accepted")]
        assert calls(h) == [expected("kitchen", 40), expected("kitchen", 45)]


# --- the queue race: judged again just before dispatch -----------------------------------------


async def _queue_den_behind_held_kitchen(h: Harness) -> Any:
    h.ha.make_group(PLAYERS["kitchen"], "group_members")
    h.ha.hold_acks = True
    c, epoch = await open_view(h)
    await c.send(step("kitchen", 40, "c-kitchen", epoch))
    await c.send(step("den", 50, "c-den", epoch))
    await h.clock.advance(0)
    assert c.drain() == [] and len(h.ha.service_calls) == 1  # den passed intake and waits
    return c


@pytest.mark.parametrize(
    "change",
    [
        {"level": 0.5},  # another actor already moved it: duplicate
        {"level": 0.4},  # stale baseline
        {"state": "buffering"},
        {"removed": [VOLUME_ATTRIBUTE]},
        {"level": "loud"},
    ],
)
def test_queued_step_rejected_when_the_player_changes_before_dispatch(change: dict[str, Any]) -> None:
    @async_test
    async def run() -> None:
        async with volume() as h:
            c = await _queue_den_behind_held_kitchen(h)
            report(h, "den", context="ctx-other-actor", **change)
            await h.clock.advance(0)
            h.ha.hold_acks = False
            h.ha.release_acks()
            await h.clock.advance(0)
            assert results(c.drain()) == [("c-kitchen", "accepted"), ("c-den", "rejected")]
            assert calls(h) == [expected("kitchen", 40)]
            assert h.gateway.denials == {"target_ineligible_at_dispatch": 1}

    run()


@async_test
async def test_queued_step_dispatches_when_the_player_is_unchanged() -> None:
    async with volume() as h:
        c = await _queue_den_behind_held_kitchen(h)
        report(h, "den", attributes={"media_title": "x"}, context="ctx-other-actor")  # unrelated change
        await h.clock.advance(0)
        h.ha.hold_acks = False
        h.ha.release_acks()
        await h.clock.advance(0)
        assert results(c.drain()) == [("c-kitchen", "accepted"), ("c-den", "accepted")]
        assert calls(h) == [expected("kitchen", 40), expected("den", 50)]


# --- retained history --------------------------------------------------------------------------


@async_test
async def test_observations_keep_only_the_volume_each_event_reported() -> None:
    async with volume() as h:
        c, _ = await open_view(h)
        report(h, "kitchen", attributes={"media_title": "x", "entity_picture": "/p"}, context="ctx-a")
        report(h, "kitchen", level=0.4, attributes={"media_title": "y"}, context="ctx-b")
        report(h, "kitchen", state="playing", context="ctx-c")
        await h.clock.advance(0)
        ring = h.gateway.upstream._observations[KITCHEN_PLAYER]
        reported = [(seen.context, dict(seen.reported)) for seen in ring if (seen.context or "")[:5] in ("ctx-a", "ctx-b", "ctx-c")]
        assert reported == [("ctx-a", {}), ("ctx-b", {VOLUME_ATTRIBUTE: 0.4}), ("ctx-c", {})]
        assert all(set(seen.states) <= VOLUME_ENTITIES for seen in ring)
        assert h.gateway.upstream.attributes[KITCHEN_PLAYER] == {VOLUME_ATTRIBUTE: 0.4}
        assert c is not None


@async_test
async def test_legacy_policy_observations_carry_no_attributes() -> None:
    async with Harness(states=volume_states(), policy=transport_policy()) as h:
        h.ha.attributes = volume_attributes()
        c = await h.client(view=VOLUME_VIEW)
        c.drain()
        report(h, "kitchen", level=0.4, state="playing", context="ctx-a")
        await h.clock.advance(0)
        assert h.gateway.upstream._observed_keys == {}
        assert all(seen.reported == {} for ring in h.gateway.upstream._observations.values() for seen in ring)
        assert h.gateway.upstream.attributes == {}


@async_test
async def test_pending_step_reserves_the_player_across_clients_until_timeout() -> None:
    async with volume() as h:
        c, epoch = await open_view(h)
        d, other_epoch = await open_view(h, request_id="hello-2")
        await c.send(step("kitchen", 40, "one", epoch))
        await h.clock.advance(0)
        assert results(c.drain()) == [("one", "accepted")]
        await c.send(step("kitchen", 40, "again", epoch))
        await d.send(step("kitchen", 30, "opposite", other_epoch))
        await d.send(step("den", 50, "another", other_epoch))
        await h.clock.advance(0)
        assert results(c.drain()) == [("again", "rejected")]
        assert results(d.drain()) == [("opposite", "rejected"), ("another", "accepted")]
        assert calls(h) == [expected("kitchen", 40), expected("den", 50)]
        await h.clock.advance(CONFIRM_WINDOW + 0.1)
        assert results(c.drain()) == [("one", "error")]
        assert results(d.drain()) == [("another", "error")]
        await d.send(step("kitchen", 30, "retry", other_epoch))
        await h.clock.advance(0)
        assert results(d.drain()) == [("retry", "accepted")]


@async_test
async def test_disconnect_releases_the_player_for_the_other_session() -> None:
    async with volume() as h:
        c, epoch = await open_view(h)
        d, other_epoch = await open_view(h, request_id="hello-2")
        await c.send(step("kitchen", 40, "one", epoch))
        await h.clock.advance(0)
        assert results(c.drain()) == [("one", "accepted")]
        await c.disconnect()
        await d.send(step("kitchen", 30, "two", other_epoch))
        await h.clock.advance(0)
        assert results(d.drain()) == [("two", "accepted")]


@async_test
async def test_resubscription_snapshot_cannot_prove_a_volume_change() -> None:
    async with volume() as h:
        c = await send_step(h, "kitchen", 40)
        assert results(c.drain()) == [("c1", "accepted")]
        # The latest state and the latest volume came from different events. A new
        # subscription includes both fields and the context of only the last event.
        report(h, "kitchen", level=0.4, context="elsewhere")
        report(h, "kitchen", state="playing", context=CTX)
        await h.clock.advance(0)
        h.ha.attributes = volume_attributes(kitchen=0.4)
        h.ha.states[KITCHEN_PLAYER] = "playing"
        h.ha.contexts[KITCHEN_PLAYER] = CTX
        for request, view in (("away", READ_ONLY_VIEW), ("back", VOLUME_VIEW)):
            await c.send({"type": "view", "requestId": request, "viewId": view})
            await h.clock.advance(0)
        await h.clock.advance(CONFIRM_WINDOW + 0.1)
        frames = c.drain()
        assert [m["viewId"] for m in of_type(frames, "snapshot")] == [READ_ONLY_VIEW, VOLUME_VIEW]
        assert results(frames) == [("c1", "error")]
        assert len(calls(h)) == 1
