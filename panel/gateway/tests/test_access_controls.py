"""Lock and garage commands through the real gateway against the synthetic HA (OP1185).

Two fixed synthetic targets (``lock.synthetic_entry``, ``cover.synthetic_garage``)
from ``tests.access_controls``. Everything is in-process: the mock HA, the fake clock
and the ASGI panel client. No network, device or real data.

The mock HA only knows on/off, so every test here turns off its automatic state
change and reports lock and cover states itself, under the call's context or another.
"""

from __future__ import annotations

from typing import Any

import pytest

from panel_gateway.policy import PolicyError
from tests.access_controls import (
    ACCESS_ENTITIES,
    ACCESS_VIEW,
    ACTION_IDS,
    CONFIRMING_STATE,
    ENTRY_LOCK,
    EXPECTED_CALLS,
    GARAGE_DOOR,
    GARAGE_STATES,
    GATEWAY_GAPS,
    LOCK_STATES,
    READ_ONLY_VIEW,
    access_policy,
    access_states,
)
from tests.harness import SESSION_RO, Harness, async_test, of_type

CONFIRM_WINDOW = 3.0  # Limits.confirm_timeout default
INITIAL_MODEL = {"lock": {"state": "locked"}, "garage": {"state": "closed"}}
KEY = {"lock.set": "lock", "garage.set": "garage"}
ARG = {"lock.set": "locked", "garage.set": "open"}
TARGET = {"lock.set": ENTRY_LOCK, "garage.set": GARAGE_DOOR}
# (actionId, arg) -> the state HA passes through on the way to the confirming state.
TRANSITION = {
    ("lock.set", True): "locking",
    ("lock.set", False): "unlocking",
    ("garage.set", True): "opening",
    ("garage.set", False): "closing",
}
# A starting state that differs from the command's confirming state.
START = {
    ("lock.set", True): "unlocked",
    ("lock.set", False): "locked",
    ("garage.set", True): "closed",
    ("garage.set", False): "open",
}


def access(states: dict[str, str] | None = None) -> Harness:
    h = Harness(states=access_states() if states is None else states, policy=access_policy())
    h.ha.apply_service_calls = False  # the mock would write on/off; tests report real lock/cover states
    return h


def start_states(action: str, value: bool) -> dict[str, str]:
    return access_states(**{KEY[action]: START[(action, value)]})


def cmd(epoch: int, action: str, args: Any, request_id: str = "c1") -> dict[str, Any]:
    return {"type": "command", "requestId": request_id, "epoch": epoch, "actionId": action, "args": args}


def args_for(action: str, value: bool = True) -> dict[str, bool]:
    return {ARG[action]: value}


def calls(h: Harness) -> list[tuple[str, str, str]]:
    out = []
    for call in h.ha.service_calls:
        # Exactly the fixed call: no service_data, no code, no extra target keys.
        assert set(call) == {"id", "type", "domain", "service", "target"}
        assert set(call["target"]) == {"entity_id"}
        out.append((call["domain"], call["service"], call["target"]["entity_id"]))
    return out


def results(msgs: list[dict[str, Any]]) -> list[tuple[str, str]]:
    return [(m["requestId"], m["status"]) for m in of_type(msgs, "result")]


async def open_view(h: Harness, **kw: Any) -> tuple[Any, int]:
    c = await h.client(view=ACCESS_VIEW, **kw)
    (snap,) = c.drain()
    return c, snap["epoch"]


ALL_COMMANDS = list(EXPECTED_CALLS)


# --- the policy itself -----------------------------------------------------------------


def test_policy_declares_exactly_two_targets_and_four_calls() -> None:
    policy = access_policy()
    assert policy.entity_ids == ACCESS_ENTITIES == frozenset({ENTRY_LOCK, GARAGE_DOOR})
    assert set(policy.actions) == set(ACTION_IDS)
    assert {(c.domain, c.service, c.entity_id) for c in policy.allowed_calls} == set(EXPECTED_CALLS.values())
    for action in policy.actions.values():  # an action can only reach its own feature's target
        assert {c.entity_id for c in action.allowed_calls} == policy.features[action.feature].entities
    assert policy.view_entities(READ_ONLY_VIEW) == frozenset()
    assert policy.view_entities(ACCESS_VIEW) == ACCESS_ENTITIES
    assert policy.profiles["readonly"].actions == frozenset()
    assert policy.profiles["readonly"].views == frozenset({READ_ONLY_VIEW})
    assert policy.profiles["everyday"].actions == frozenset(ACTION_IDS)


def test_initial_states_are_locked_and_closed() -> None:
    assert access_states() == {ENTRY_LOCK: "locked", GARAGE_DOOR: "closed"}


@pytest.mark.parametrize(("action", "value"), ALL_COMMANDS)
def test_each_action_resolves_to_its_exact_call(action: str, value: bool) -> None:
    spec = access_policy().actions[action]
    call = spec.service_call(spec.validate_args(args_for(action, value)))
    assert (call.domain, call.service, call.entity_id) == EXPECTED_CALLS[(action, value)]


@pytest.mark.parametrize(("action", "value"), ALL_COMMANDS)
def test_only_the_final_state_confirms(action: str, value: bool) -> None:
    spec = access_policy().actions[action]
    known = LOCK_STATES if KEY[action] == "lock" else GARAGE_STATES
    confirming = [s for s in known if spec.confirm(args_for(action, value), {"state": s})]
    assert confirming == [CONFIRMING_STATE[(action, value)]]
    assert not spec.confirm(args_for(action, value), None)  # absent target never confirms


@pytest.mark.parametrize(
    ("action", "args", "reason"),
    [
        ("lock.set", {}, "args_shape"),
        ("lock.set", {"on": True}, "args_shape"),
        ("lock.set", {"locked": True, "code": "1234"}, "args_shape"),
        ("lock.set", {"locked": "true"}, "args_type"),
        ("lock.set", {"locked": 0}, "args_type"),
        ("garage.set", {"open": None}, "args_type"),
        ("garage.set", {"open": True, "entity_id": ENTRY_LOCK}, "args_shape"),
        ("garage.set", {"locked": True}, "args_shape"),
        ("garage.set", [True], "args_shape"),
    ],
)
def test_malformed_args_fail_policy(action: str, args: object, reason: str) -> None:
    with pytest.raises(PolicyError, match=reason):
        access_policy().actions[action].validate_args(args)


# --- views, scope and availability --------------------------------------------------------


@async_test
async def test_access_view_snapshot_and_scope() -> None:
    async with access() as h:
        c = await h.client(view=ACCESS_VIEW)
        (snap,) = c.drain()
        assert snap["model"] == INITIAL_MODEL
        assert [sorted(s) for s in h.ha.active_scopes()] == [sorted(ACCESS_ENTITIES)]


@pytest.mark.parametrize(
    ("key", "state"), [("lock", s) for s in LOCK_STATES] + [("garage", s) for s in GARAGE_STATES]
)
def test_every_known_state_is_shown_exactly(key: str, state: str) -> None:
    @async_test
    async def run() -> None:
        async with access(access_states(**{key: state})) as h:
            c = await h.client(view=ACCESS_VIEW)
            (snap,) = c.drain()
            assert snap["model"][key] == {"state": state}

    run()


@pytest.mark.parametrize(
    ("key", "state"),
    [(k, s) for k in ("lock", "garage") for s in ("unavailable", "unknown")]
    + [("lock", "open"), ("lock", "on"), ("garage", "stopped"), ("garage", "locked")],
)
def test_unavailable_or_unrecognised_target_is_absent_and_refused(key: str, state: str) -> None:
    action = f"{key}.set"

    @async_test
    async def run() -> None:
        async with access(access_states(**{key: state})) as h:
            c = await h.client(view=ACCESS_VIEW)
            (snap,) = c.drain()
            assert key not in snap["model"]
            assert {k: v for k, v in INITIAL_MODEL.items() if k != key} == snap["model"]
            await c.send(cmd(snap["epoch"], action, args_for(action)))
            assert c.drain() == [{"type": "result", "requestId": "c1", "status": "rejected"}]
            assert h.ha.service_calls == []
            assert h.gateway.denials == {"target_unavailable": 1}

    run()


@async_test
async def test_target_missing_from_ha_is_absent() -> None:
    async with access({GARAGE_DOOR: "closed"}) as h:
        c, epoch = await open_view(h)
        await c.send(cmd(epoch, "lock.set", {"locked": True}))
        assert c.drain() == [{"type": "result", "requestId": "c1", "status": "rejected"}]
        assert h.ha.service_calls == []


@async_test
async def test_home_is_read_only_and_reads_no_access_targets() -> None:
    async with access() as h:
        c = await h.client(view=READ_ONLY_VIEW)
        (snap,) = c.drain()
        assert snap["model"] == {}
        assert h.ha.active_scopes() == []
        for i, (action, value) in enumerate(ALL_COMMANDS):
            await c.send(cmd(snap["epoch"], action, args_for(action, value), f"h{i}"))
        assert results(c.drain()) == [(f"h{i}", "rejected") for i in range(4)]
        assert h.ha.service_calls == []
        assert h.gateway.denials == {"action_not_in_view": 4}


@async_test
async def test_readonly_profile_is_denied_every_action_and_the_access_view() -> None:
    async with access() as h:
        ro = await h.client(token=SESSION_RO, view=READ_ONLY_VIEW)
        (snap,) = ro.drain()
        for i, (action, value) in enumerate(ALL_COMMANDS):
            await ro.send(cmd(snap["epoch"], action, args_for(action, value), f"ro{i}"))
        assert results(ro.drain()) == [(f"ro{i}", "rejected") for i in range(4)]
        assert h.gateway.denials == {"action_not_allowed": 4}
        blocked = await h.client(token=SESSION_RO, view=ACCESS_VIEW)
        assert of_type(blocked.drain(), "snapshot") == []
        assert blocked.close_code == 4403
        assert h.ha.service_calls == []


@async_test
async def test_command_after_leaving_the_access_view_is_out_of_scope() -> None:
    async with access() as h:
        c, _ = await open_view(h)
        await c.send({"type": "view", "viewId": READ_ONLY_VIEW, "requestId": "r-home"})
        (home,) = c.drain()
        await c.send(cmd(home["epoch"], "lock.set", {"locked": False}))
        assert c.drain() == [{"type": "result", "requestId": "c1", "status": "rejected"}]
        assert h.ha.service_calls == []
        assert h.gateway.denials == {"action_not_in_view": 1}


# --- exact calls and confirmation ----------------------------------------------------------


@pytest.mark.parametrize(("action", "value"), ALL_COMMANDS)
def test_exact_call_then_confirms_only_on_final_state_under_own_context(action: str, value: bool) -> None:
    key, entity, final = KEY[action], TARGET[action], CONFIRMING_STATE[(action, value)]

    @async_test
    async def run() -> None:
        async with access(start_states(action, value)) as h:
            h.ha.ack_context = "ctx-own-call"
            c, epoch = await open_view(h)
            await c.send(cmd(epoch, action, args_for(action, value)))
            assert results(c.drain()) == [("c1", "accepted")]
            assert calls(h) == [EXPECTED_CALLS[(action, value)]]

            h.ha.set_state(entity, TRANSITION[(action, value)], "ctx-own-call")
            await h.clock.advance(0)
            msgs = c.drain()
            assert results(msgs) == []  # mid-transition is shown, never confirming
            assert [d["changes"] for d in of_type(msgs, "diff")] == [{key: {"state": TRANSITION[(action, value)]}}]

            h.ha.set_state(entity, final, "ctx-own-call")
            await h.clock.advance(0)
            msgs = c.drain()
            assert results(msgs) == [("c1", "confirmed")]
            assert [d["changes"] for d in of_type(msgs, "diff")] == [{key: {"state": final}}]
            assert len(h.ha.service_calls) == 1
            assert h.gateway.denials == {}

    run()


@pytest.mark.parametrize(("action", "value"), ALL_COMMANDS)
def test_ack_alone_never_confirms_and_times_out_without_retry(action: str, value: bool) -> None:
    @async_test
    async def run() -> None:
        async with access(start_states(action, value)) as h:
            c, epoch = await open_view(h)
            await c.send(cmd(epoch, action, args_for(action, value)))
            assert results(c.drain()) == [("c1", "accepted")]
            await h.clock.advance(CONFIRM_WINDOW - 0.1)
            assert c.drain() == []
            await h.clock.advance(0.2)
            assert results(c.drain()) == [("c1", "error")]
            assert results(await h.tick(c, 30)) == []
            assert calls(h) == [EXPECTED_CALLS[(action, value)]]
            assert h.ha.states[TARGET[action]] == START[(action, value)]

    run()


@pytest.mark.parametrize(
    ("action", "value", "observed"),
    [
        ("lock.set", True, "locking"),
        ("lock.set", True, "jammed"),
        ("lock.set", True, "unavailable"),
        ("lock.set", False, "unlocking"),
        ("lock.set", False, "jammed"),
        ("garage.set", True, "opening"),
        ("garage.set", True, "unknown"),
        ("garage.set", False, "closing"),
        ("garage.set", False, "stopped"),
    ],
)
def test_non_final_state_under_own_context_is_error_at_timeout(action: str, value: bool, observed: str) -> None:
    @async_test
    async def run() -> None:
        async with access(start_states(action, value)) as h:
            h.ha.ack_context = "ctx-own-call"
            c, epoch = await open_view(h)
            await c.send(cmd(epoch, action, args_for(action, value)))
            h.ha.set_state(TARGET[action], observed, "ctx-own-call")
            await h.clock.advance(0)
            assert results(c.drain()) == [("c1", "accepted")]
            await h.clock.advance(CONFIRM_WINDOW)
            assert results(c.drain()) == [("c1", "error")]
            assert len(h.ha.service_calls) == 1

    run()


# --- correlation: unrelated changes never confirm ------------------------------------------------


@pytest.mark.parametrize(("action", "value"), ALL_COMMANDS)
def test_final_state_from_another_context_does_not_confirm(action: str, value: bool) -> None:
    @async_test
    async def run() -> None:
        async with access(start_states(action, value)) as h:
            h.ha.ack_context = "ctx-own-call"
            c, epoch = await open_view(h)
            await c.send(cmd(epoch, action, args_for(action, value)))
            h.ha.set_state(TARGET[action], CONFIRMING_STATE[(action, value)], "ctx-someone-else")
            await h.clock.advance(0)
            msgs = c.drain()
            assert results(msgs) == [("c1", "accepted")]
            assert of_type(msgs, "diff")  # the change is shown
            await h.clock.advance(CONFIRM_WINDOW)
            assert results(c.drain()) == [("c1", "error")]

    run()


@async_test
async def test_unrelated_targets_and_undeclared_entities_never_confirm() -> None:
    async with access() as h:
        h.ha.ack_context = "ctx-unlock-call"
        c, epoch = await open_view(h)
        await c.send(cmd(epoch, "lock.set", {"locked": False}))
        assert results(c.drain()) == [("c1", "accepted")]

        # The other declared target changes under the unlock call's own context.
        h.ha.set_state(GARAGE_DOOR, "open", "ctx-unlock-call")
        # An undeclared lock reaches the requested state under the call's context.
        h.ha.push_raw_event({"c": {"lock.not_declared": {"+": {"s": "unlocked", "c": "ctx-unlock-call"}}}})
        # A raw event that names the target with a context from nobody.
        h.ha.push_raw_event({"c": {ENTRY_LOCK: {"+": {"s": "unlocked", "c": "ctx-forged"}}}})
        await h.clock.advance(0)
        msgs = c.drain()
        assert results(msgs) == []
        changes = {k: v for d in of_type(msgs, "diff") for k, v in d["changes"].items()}
        assert changes == {"garage": {"state": "open"}, "lock": {"state": "unlocked"}}  # shown, never confirming
        assert "lock.not_declared" not in h.gateway.upstream.states

        await h.clock.advance(CONFIRM_WINDOW)
        assert results(c.drain()) == [("c1", "error")]
        assert calls(h) == [EXPECTED_CALLS[("lock.set", False)]]


@async_test
async def test_two_commands_confirm_only_their_own_targets() -> None:
    async with access() as h:
        c, epoch = await open_view(h)
        h.ha.ack_context = "ctx-lock"
        await c.send(cmd(epoch, "lock.set", {"locked": False}, "lk"))
        h.ha.ack_context = "ctx-garage"
        await c.send(cmd(epoch, "garage.set", {"open": True}, "gd"))
        assert results(c.drain()) == [("lk", "accepted"), ("gd", "accepted")]
        # Each target reaches the other command's context: neither may confirm from it.
        h.ha.set_state(GARAGE_DOOR, "open", "ctx-lock")
        h.ha.set_state(ENTRY_LOCK, "unlocked", "ctx-garage")
        await h.clock.advance(0)
        assert results(c.drain()) == []
        h.ha.set_state(GARAGE_DOOR, "closing", "ctx-x")
        h.ha.set_state(GARAGE_DOOR, "open", "ctx-garage")
        await h.clock.advance(0)
        assert results(c.drain()) == [("gd", "confirmed")]
        await h.clock.advance(CONFIRM_WINDOW)
        assert results(c.drain()) == [("lk", "error")]
        assert calls(h) == [EXPECTED_CALLS[("lock.set", False)], EXPECTED_CALLS[("garage.set", True)]]


@async_test
async def test_contextless_ack_falls_back_to_any_post_dispatch_observation() -> None:
    """Pinned gateway limit: with no context in HA's ACK, another actor's change confirms."""
    async with access(access_states(lock="locked")) as h:
        h.ha.ack_has_context = False
        c, epoch = await open_view(h)
        await c.send(cmd(epoch, "lock.set", {"locked": False}))
        h.ha.set_state(ENTRY_LOCK, "unlocked", "ctx-someone-else")
        await h.clock.advance(0)
        assert results(c.drain()) == [("c1", "accepted"), ("c1", "confirmed")]


# --- scope, epoch, permission, repeats and invalid commands -----------------------------------


@pytest.mark.parametrize("action", ACTION_IDS)
def test_stale_epoch_rejected(action: str) -> None:
    @async_test
    async def run() -> None:
        async with access() as h:
            c, old = await open_view(h)
            await c.send({"type": "view", "viewId": ACCESS_VIEW, "requestId": "r-again"})
            (snap,) = c.drain()
            assert snap["epoch"] != old
            await c.send(cmd(old, action, args_for(action, False)))
            assert c.drain() == [{"type": "result", "requestId": "c1", "status": "rejected"}]
            assert h.ha.service_calls == []
            assert h.gateway.denials == {"stale_epoch": 1}

    run()


@pytest.mark.parametrize("action", ACTION_IDS)
def test_repeated_request_id_dispatches_once(action: str) -> None:
    @async_test
    async def run() -> None:
        async with access() as h:
            c, epoch = await open_view(h)
            await c.send(cmd(epoch, action, args_for(action, False)))
            assert results(c.drain()) == [("c1", "accepted")]
            await c.send(cmd(epoch, action, args_for(action, True)))
            assert c.drain() == [{"type": "result", "requestId": "c1", "status": "rejected"}]
            assert len(h.ha.service_calls) == 1
            assert h.gateway.denials == {"duplicate_request": 1}

    run()


@pytest.mark.parametrize(
    ("action", "args", "reason"),
    [
        ("lock.set", {}, "args_shape"),
        ("lock.set", {"on": False}, "args_shape"),
        ("lock.set", {"locked": False, "code": "0000"}, "args_shape"),
        ("lock.set", {"locked": "false"}, "args_type"),
        ("garage.set", {"open": 1}, "args_type"),
        ("garage.set", {"open": True, "entity_id": ENTRY_LOCK}, "args_shape"),
        ("lock.unlock", {}, "action_not_allowed"),
        ("lock.open", {"locked": False}, "action_not_allowed"),
        ("cover.open_cover", {}, "action_not_allowed"),
        ("garage.toggle", {"open": True}, "action_not_allowed"),
    ],
)
def test_invalid_commands_rejected_without_calls(action: str, args: dict[str, Any], reason: str) -> None:
    @async_test
    async def run() -> None:
        async with access() as h:
            c, epoch = await open_view(h)
            await c.send(cmd(epoch, action, args))
            assert c.drain() == [{"type": "result", "requestId": "c1", "status": "rejected"}]
            assert h.ha.service_calls == []
            assert h.gateway.denials == {reason: 1}

    run()


@pytest.mark.parametrize("extra", [{"confirmed": True}, {"gesture": "hold"}, {"pin": "1234"}])
def test_frame_has_no_confirmation_gesture_field(extra: dict[str, Any]) -> None:
    """Protocol v1 has no field to carry a gesture: such a frame is malformed, not honoured."""

    @async_test
    async def run() -> None:
        async with access() as h:
            c, epoch = await open_view(h)
            await c.send({**cmd(epoch, "lock.set", {"locked": False}), **extra})
            assert c.drain() == [{"type": "result", "requestId": "c1", "status": "rejected"}]
            assert h.ha.service_calls == []

    run()


# --- what the gateway does not enforce (pinned) --------------------------------------------------


@pytest.mark.parametrize(
    ("key", "state", "action", "value"),
    [
        ("lock", "jammed", "lock.set", False),
        ("lock", "locking", "lock.set", False),
        ("lock", "locked", "lock.set", True),
        ("garage", "closing", "garage.set", True),
        ("garage", "opening", "garage.set", False),
        ("garage", "closed", "garage.set", False),
    ],
)
def test_no_state_eligibility_check_before_dispatch(key: str, state: str, action: str, value: bool) -> None:
    """Gap: any shown state is controllable, so jammed, moving or already-there targets are sent."""

    @async_test
    async def run() -> None:
        async with access(access_states(**{key: state})) as h:
            c, epoch = await open_view(h)
            await c.send(cmd(epoch, action, args_for(action, value)))
            assert results(c.drain()) == [("c1", "accepted")]
            assert calls(h) == [EXPECTED_CALLS[(action, value)]]
            await h.clock.advance(CONFIRM_WINDOW + 0.1)
            # Already in the target state: HA sends no state_changed, so even that is an error.
            assert results(c.drain()) == [("c1", "error")]

    run()


def test_gateway_gaps_are_reported() -> None:
    joined = " ".join(GATEWAY_GAPS)
    for topic in ("eligibility", "confirmation gesture", "read-only display", "per-action audience", "physical"):
        assert topic in joined


# --- failures stay visible, nothing is retried blindly -------------------------------------------


@pytest.mark.parametrize("action", ACTION_IDS)
def test_upstream_loss_mid_call_is_error_and_never_resent(action: str) -> None:
    @async_test
    async def run() -> None:
        async with access() as h:
            h.ha.hold_acks = True  # the call reaches HA; its result never comes back
            c, epoch = await open_view(h)
            await c.send(cmd(epoch, action, args_for(action, False)))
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
    async with access() as h:
        c, epoch = await open_view(h)
        h.ha.go_down()
        await h.clock.advance(0)
        c.drain()
        await c.send(cmd(epoch, "garage.set", {"open": True}))
        assert results(c.drain()) == [("c1", "error")]
        assert h.ha.service_calls == []
