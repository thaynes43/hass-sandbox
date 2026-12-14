"""Two-speaker play/pause through the real gateway against the synthetic HA (OP1191).

Two fixed synthetic players from ``tests.transport_controls``. The mock HA never
applies a media call itself: each test forges the player's observation, with the
call's context or another one, so what confirms is explicit. Everything is
in-process: mock HA, fake clock and ASGI panel client. No network, device or real data.
"""

from __future__ import annotations

from typing import Any

import pytest

from panel_gateway.policy import PolicyError
from tests.harness import SESSION_RO, Harness, async_test, of_type
from tests.transport_controls import (
    ACTION_IDS,
    DEN_PLAYER,
    EXPECTED_CALLS,
    KITCHEN_PLAYER,
    PLAYERS,
    READ_ONLY_VIEW,
    TRANSPORT_ENTITIES,
    TRANSPORT_VIEW,
    transport_policy,
    transport_states,
)

CONFIRM_WINDOW = 3.0  # Limits.confirm_timeout default
CTX = "ctx-transport-call"
INITIAL_MODEL = {"kitchen": {"state": "paused"}, "den": {"state": "playing"}}
OTHER = {"kitchen": "den", "den": "kitchen"}


def transport(states: dict[str, str] | None = None) -> Harness:
    h = Harness(states=transport_states() if states is None else states, policy=transport_policy())
    h.ha.apply_service_calls = False  # the mock only knows turn_on/turn_off; tests forge observations
    h.ha.ack_context = CTX
    return h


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


def rejected(request_id: str = "c1") -> list[dict[str, Any]]:
    return [{"type": "result", "requestId": request_id, "status": "rejected"}]


async def open_view(h: Harness, **kw: Any) -> tuple[Any, int]:
    c = await h.client(view=TRANSPORT_VIEW, **kw)
    (snap,) = c.drain()
    return c, snap["epoch"]


# --- the policy itself -----------------------------------------------------------------


def test_policy_declares_two_players_and_four_calls() -> None:
    policy = transport_policy()
    assert policy.entity_ids == TRANSPORT_ENTITIES == {KITCHEN_PLAYER, DEN_PLAYER}
    assert set(policy.actions) == set(ACTION_IDS)
    assert {(c.domain, c.service, c.entity_id) for c in policy.allowed_calls} == set(EXPECTED_CALLS.values())
    for action in policy.actions.values():  # an action reaches only its own player
        assert {c.entity_id for c in action.allowed_calls} == {PLAYERS[action.feature]}
    assert policy.view_entities(READ_ONLY_VIEW) == frozenset()
    assert policy.view_entities(TRANSPORT_VIEW) == TRANSPORT_ENTITIES
    assert policy.profiles["readonly"].actions == frozenset()


@pytest.mark.parametrize(("action", "playing"), list(EXPECTED_CALLS))
def test_each_action_resolves_to_its_exact_call(action: str, playing: bool) -> None:
    spec = transport_policy().actions[action]
    call = spec.service_call(spec.validate_args({"playing": playing}))
    assert (call.domain, call.service, call.entity_id) == EXPECTED_CALLS[(action, playing)]


@pytest.mark.parametrize(
    ("args", "reason"),
    [({}, "args_shape"), ({"playing": 1}, "args_type"), ({"playing": True, "entity_id": DEN_PLAYER}, "args_shape")],
)
def test_malformed_args_fail_policy(args: object, reason: str) -> None:
    with pytest.raises(PolicyError, match=reason):
        transport_policy().actions["kitchen.playback"].validate_args(args)


# --- views and availability -------------------------------------------------------------


@async_test
async def test_view_snapshot_scope_and_read_only_home() -> None:
    async with transport() as h:
        c = await h.client(view=TRANSPORT_VIEW)
        (snap,) = c.drain()
        assert snap["model"] == INITIAL_MODEL
        assert [sorted(s) for s in h.ha.active_scopes()] == [sorted(TRANSPORT_ENTITIES)]

        home = await h.client(view=READ_ONLY_VIEW)
        (hs,) = home.drain()
        assert hs["model"] == {}
        for i, action in enumerate(ACTION_IDS):
            await home.send(cmd(hs["epoch"], action, {"playing": True}, f"h{i}"))
        assert results(home.drain()) == [("h0", "rejected"), ("h1", "rejected")]
        assert h.ha.service_calls == []
        assert h.gateway.denials == {"action_not_in_view": 2}


@pytest.mark.parametrize("state", ["idle", "buffering"])
def test_idle_and_buffering_are_shown(state: str) -> None:
    @async_test
    async def run() -> None:
        async with transport(transport_states(den=state)) as h:
            c = await h.client(view=TRANSPORT_VIEW)
            assert c.drain()[0]["model"] == {"kitchen": {"state": "paused"}, "den": {"state": state}}

    run()


@pytest.mark.parametrize("state", ["unavailable", "unknown", "off"])
@pytest.mark.parametrize("key", list(PLAYERS))
def test_unusable_player_is_absent_and_refused(key: str, state: str) -> None:
    @async_test
    async def run() -> None:
        async with transport(transport_states(**{key: state})) as h:
            c = await h.client(view=TRANSPORT_VIEW)
            (snap,) = c.drain()
            assert snap["model"] == {k: v for k, v in INITIAL_MODEL.items() if k != key}
            await c.send(cmd(snap["epoch"], f"{key}.playback", {"playing": True}))
            assert c.drain() == rejected()
            assert h.ha.service_calls == []
            assert h.gateway.denials == {"target_unavailable": 1}

    run()


# --- exact calls, isolation and confirmation ------------------------------------------------


@pytest.mark.parametrize("playing", [True, False])
@pytest.mark.parametrize("key", list(PLAYERS))
def test_playback_sends_exact_call_and_confirms_only_on_own_player(key: str, playing: bool) -> None:
    @async_test
    async def run() -> None:
        before = "paused" if playing else "playing"
        async with transport(transport_states(kitchen=before, den=before)) as h:
            c, epoch = await open_view(h)
            await c.send(cmd(epoch, f"{key}.playback", {"playing": playing}))
            assert results(c.drain()) == [("c1", "accepted")]
            after = "playing" if playing else "paused"
            h.ha.set_state(PLAYERS[OTHER[key]], after, CTX)  # the other speaker, under this call's context
            await h.clock.advance(0)
            msgs = c.drain()
            assert results(msgs) == []
            h.ha.set_state(PLAYERS[key], after, CTX)
            await h.clock.advance(0)
            msgs = c.drain()
            assert results(msgs) == [("c1", "confirmed")]
            assert [d["changes"] for d in of_type(msgs, "diff")] == [{key: {"state": after}}]
            assert calls(h) == [EXPECTED_CALLS[(f"{key}.playback", playing)]]
            assert h.gateway.denials == {}

    run()


@pytest.mark.parametrize("key", list(PLAYERS))
def test_wrong_context_and_other_player_never_confirm(key: str) -> None:
    @async_test
    async def run() -> None:
        async with transport(transport_states(kitchen="paused", den="paused")) as h:
            c, epoch = await open_view(h)
            await c.send(cmd(epoch, f"{key}.playback", {"playing": True}))
            assert results(c.drain()) == [("c1", "accepted")]
            h.ha.set_state(PLAYERS[OTHER[key]], "playing", CTX)  # other player, own context
            h.ha.set_state(PLAYERS[key], "buffering", CTX)  # own player, own context, not yet playing
            h.ha.set_state(PLAYERS[key], "playing", "ctx-someone-else")  # own player, foreign context
            h.ha.push_raw_event({"c": {"media_player.not_declared": {"+": {"s": "playing", "c": CTX}}}})
            await h.clock.advance(0)
            msgs = c.drain()
            assert results(msgs) == []
            changes = {k: v for d in of_type(msgs, "diff") for k, v in d["changes"].items()}
            assert changes == {"kitchen": {"state": "playing"}, "den": {"state": "playing"}}  # shown, not proof
            assert "media_player.not_declared" not in h.gateway.upstream.states
            await h.clock.advance(CONFIRM_WINDOW)
            assert results(c.drain()) == [("c1", "error")]
            assert calls(h) == [EXPECTED_CALLS[(f"{key}.playback", True)]]

    run()


@pytest.mark.parametrize("action", ACTION_IDS)
def test_confirmation_timeout_is_error_without_retry(action: str) -> None:
    @async_test
    async def run() -> None:
        async with transport() as h:
            c, epoch = await open_view(h)
            playing = action == "kitchen.playback"  # each player toward the state it is not in
            await c.send(cmd(epoch, action, {"playing": playing}))
            assert results(c.drain()) == [("c1", "accepted")]
            await h.clock.advance(CONFIRM_WINDOW - 0.1)
            assert c.drain() == []
            await h.clock.advance(0.2)
            assert results(c.drain()) == [("c1", "error")]
            assert results(await h.tick(c, 30)) == []
            assert calls(h) == [EXPECTED_CALLS[(action, playing)]]
            assert h.ha.states == transport_states()

    run()


# --- rejection, refusal and duplicates ---------------------------------------------------------


@async_test
async def test_readonly_profile_is_denied_every_action_and_the_view() -> None:
    async with transport() as h:
        ro = await h.client(token=SESSION_RO, view=READ_ONLY_VIEW)
        (snap,) = ro.drain()
        for i, action in enumerate(ACTION_IDS):
            await ro.send(cmd(snap["epoch"], action, {"playing": False}, f"ro{i}"))
        assert results(ro.drain()) == [("ro0", "rejected"), ("ro1", "rejected")]
        assert h.gateway.denials == {"action_not_allowed": 2}
        blocked = await h.client(token=SESSION_RO, view=TRANSPORT_VIEW)
        assert of_type(blocked.drain(), "snapshot") == []
        assert blocked.close_code == 4403
        assert h.ha.service_calls == []


@pytest.mark.parametrize(
    ("action", "args", "reason"),
    [
        ("kitchen.playback", {}, "args_shape"),
        ("den.playback", {"playing": "yes"}, "args_type"),
        ("kitchen.playback", {"playing": True, "entity_id": DEN_PLAYER}, "args_shape"),
        ("media_player.media_play", {"playing": True}, "action_not_allowed"),
        ("den.play", {}, "action_not_allowed"),
    ],
)
def test_malformed_commands_rejected_without_calls(action: str, args: dict[str, Any], reason: str) -> None:
    @async_test
    async def run() -> None:
        async with transport() as h:
            c, epoch = await open_view(h)
            await c.send(cmd(epoch, action, args))
            assert c.drain() == rejected()
            assert h.ha.service_calls == []
            assert h.gateway.denials == {reason: 1}

    run()


@async_test
async def test_ha_refusal_is_error_and_never_resent() -> None:
    async with transport() as h:
        refuse = lambda conn, msg: conn.push({"id": msg["id"], "type": "result", "success": False})
        h.ha._ack = refuse  # type: ignore[method-assign]
        c, epoch = await open_view(h)
        await c.send(cmd(epoch, "den.playback", {"playing": False}))
        await h.clock.advance(0)
        assert results(c.drain()) == [("c1", "error")]
        assert results(await h.tick(c, 30)) == []
        assert calls(h) == [EXPECTED_CALLS[("den.playback", False)]]
        assert h.ha.states == transport_states()


@pytest.mark.parametrize("action", ACTION_IDS)
def test_repeated_request_id_dispatches_once(action: str) -> None:
    @async_test
    async def run() -> None:
        async with transport(transport_states(den="paused")) as h:
            c, epoch = await open_view(h)
            await c.send(cmd(epoch, action, {"playing": True}))
            assert results(c.drain()) == [("c1", "accepted")]
            other = OTHER[action.split(".")[0]]
            await c.send(cmd(epoch, f"{other}.playback", {"playing": True}))  # same id, other player
            assert c.drain() == rejected()
            await c.disconnect()
            again, epoch2 = await open_view(h)
            await again.send(cmd(epoch2, action, {"playing": True}))
            assert again.drain() == rejected()
            assert calls(h) == [EXPECTED_CALLS[(action, True)]]
            assert h.gateway.denials == {"duplicate_request": 2}

    run()


@pytest.mark.parametrize(("state", "playing"), [
    ("buffering", True), ("buffering", False), ("idle", False), ("paused", False), ("playing", True),
])
def test_playback_requires_a_meaningful_transition(state: str, playing: bool) -> None:
    @async_test
    async def run() -> None:
        async with transport(transport_states(den=state)) as h:
            c, epoch = await open_view(h)
            await c.send(cmd(epoch, "den.playback", {"playing": playing}))
            assert c.drain() == rejected()
            assert calls(h) == []

    run()


@async_test
async def test_playback_missing_context_cannot_match_an_unrelated_resume() -> None:
    async with transport() as h:
        h.ha.ack_has_context = False
        c, epoch = await open_view(h)
        await c.send(cmd(epoch, "kitchen.playback", {"playing": True}))
        h.ha.set_state(PLAYERS["kitchen"], "playing", "ctx-unrelated")
        await h.clock.advance(CONFIRM_WINDOW + 0.1)
        assert results(c.drain()) == [("c1", "accepted"), ("c1", "error")]
        assert len(calls(h)) == 1
