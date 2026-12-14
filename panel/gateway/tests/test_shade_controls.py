"""Group scenes and individual covers through the real gateway against the synthetic HA (OP1202).

Fixed synthetic covers and scenes from ``tests.shade_controls``. The mock HA never
applies a cover or scene call itself: each test forges the observation, with the
call's context or another one, so what confirms is explicit. Everything is
in-process: mock HA, fake clock and ASGI panel client. No network, device or real data.
"""

from __future__ import annotations

from typing import Any

import pytest

from panel_gateway.policy import PolicyError
from tests.harness import SESSION_RO, Harness, async_test, of_type
from tests.shade_controls import (
    ACTION_IDS,
    COVERS,
    EXPECTED_CALLS,
    GROUP_ACTIONS,
    READ_ONLY_VIEW,
    SCENES,
    SHADE_ENTITIES,
    SHADE_VIEW,
    shade_policy,
    shade_states,
)

CONFIRM_WINDOW = 3.0  # Limits.confirm_timeout default
CTX = "ctx-shade-call"
LATER = "2026-06-01T12:00:00+00:00"
INITIAL_MODEL = {
    "kitchen": {"state": "closed"},
    "dining": {"state": "closed"},
    "one": {"state": "closed"},
    "two": {"state": "open"},
}
STABLE = {True: "open", False: "closed"}


def shades(states: dict[str, str] | None = None, **limits: Any) -> Harness:
    h = Harness(states=shade_states() if states is None else states, policy=shade_policy(), **limits)
    h.ha.apply_service_calls = False  # tests forge every observation
    h.ha.ack_context = CTX
    return h


def cmd(epoch: int, action: str, args: Any, request_id: str = "c1") -> dict[str, Any]:
    return {"type": "command", "requestId": request_id, "epoch": epoch, "actionId": action, "args": args}


def args_for(is_open: bool | None) -> dict[str, bool]:
    return {} if is_open is None else {"open": is_open}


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


async def open_view(h: Harness, **kw: Any) -> tuple[Any, int]:
    c = await h.client(view=SHADE_VIEW, **kw)
    (snap,) = c.drain()
    return c, snap["epoch"]


async def refused(h: Harness, action: str, args: Any, reason: str) -> None:
    c, epoch = await open_view(h)
    await c.send(cmd(epoch, action, args))
    assert results(c.drain()) == [("c1", "rejected")]
    assert h.ha.service_calls == []
    assert h.gateway.denials == {reason: 1}


# --- the policy itself -----------------------------------------------------------------


def test_policy_declares_fixed_entities_and_calls() -> None:
    policy = shade_policy()
    assert policy.entity_ids == SHADE_ENTITIES
    assert set(policy.actions) == set(ACTION_IDS)
    assert {(c.domain, c.service, c.entity_id) for c in policy.allowed_calls} == set(EXPECTED_CALLS.values())
    for (action, _), (_, _, entity) in EXPECTED_CALLS.items():  # an action reaches only its own target
        assert entity in {c.entity_id for c in policy.actions[action].allowed_calls}
        assert len({c.entity_id for c in policy.actions[action].allowed_calls}) == 1
    assert all(a.require_context and a.eligible is not None for a in policy.actions.values())
    assert policy.view_entities(READ_ONLY_VIEW) == frozenset()
    assert policy.view_entities(SHADE_VIEW) == SHADE_ENTITIES
    assert policy.profiles["readonly"].actions == frozenset()


@pytest.mark.parametrize(("action", "is_open"), list(EXPECTED_CALLS))
def test_each_action_resolves_to_its_exact_call(action: str, is_open: bool | None) -> None:
    spec = shade_policy().actions[action]
    call = spec.service_call(spec.validate_args(args_for(is_open)))
    assert (call.domain, call.service, call.entity_id) == EXPECTED_CALLS[(action, is_open)]


@pytest.mark.parametrize(
    ("action", "args", "reason"),
    [
        ("kitchen.open", {"open": True}, "args_shape"),
        ("one.set", {}, "args_shape"),
        ("one.set", {"open": "yes"}, "args_type"),
        ("two.set", {"open": True, "entity_id": COVERS["one"]}, "args_shape"),
    ],
)
def test_malformed_args_fail_policy(action: str, args: object, reason: str) -> None:
    with pytest.raises(PolicyError, match=reason):
        shade_policy().actions[action].validate_args(args)


# --- views, grants and availability ---------------------------------------------------------


@async_test
async def test_snapshot_scope_and_read_only_home() -> None:
    async with shades(command_burst=len(EXPECTED_CALLS)) as h:
        c = await h.client(view=SHADE_VIEW)
        assert c.drain()[0]["model"] == INITIAL_MODEL
        assert [sorted(s) for s in h.ha.active_scopes()] == [sorted(SHADE_ENTITIES)]
        home = await h.client(view=READ_ONLY_VIEW)
        (hs,) = home.drain()
        assert hs["model"] == {}
        for i, (action, is_open) in enumerate(EXPECTED_CALLS):
            await home.send(cmd(hs["epoch"], action, args_for(is_open), f"h{i}"))
        assert {status for _, status in results(home.drain())} == {"rejected"}
        assert h.ha.service_calls == []
        assert h.gateway.denials == {"action_not_in_view": len(EXPECTED_CALLS)}


@async_test
async def test_readonly_profile_is_denied_every_action_and_the_view() -> None:
    async with shades(command_burst=len(ACTION_IDS)) as h:
        ro = await h.client(token=SESSION_RO, view=READ_ONLY_VIEW)
        (snap,) = ro.drain()
        for i, action in enumerate(ACTION_IDS):
            await ro.send(cmd(snap["epoch"], action, args_for(None if action in GROUP_ACTIONS else True), f"r{i}"))
        assert {status for _, status in results(ro.drain())} == {"rejected"}
        assert h.gateway.denials == {"action_not_allowed": len(ACTION_IDS)}
        blocked = await h.client(token=SESSION_RO, view=SHADE_VIEW)
        assert of_type(blocked.drain(), "snapshot") == []
        assert blocked.close_code == 4403
        assert h.ha.service_calls == []


@pytest.mark.parametrize("state", ["unavailable", "unknown", "stopped"])
@pytest.mark.parametrize(("key", "action", "args"), [("kitchen", "kitchen.open", {}), ("one", "one.set", {"open": True})])
def test_unusable_cover_is_absent_and_refused(key: str, action: str, args: dict[str, bool], state: str) -> None:
    @async_test
    async def run() -> None:
        async with shades(shade_states(**{key: state})) as h:
            c = await h.client(view=SHADE_VIEW)
            assert c.drain()[0]["model"] == {k: v for k, v in INITIAL_MODEL.items() if k != key}
            await refused(h, action, args, "target_unavailable")

    run()


@pytest.mark.parametrize(("state", "reason"), [
    ("unavailable", "target_unavailable"), ("unknown", "target_unavailable"), ("on", "target_ineligible"),
])
def test_unusable_scene_is_refused_while_the_cover_shows(state: str, reason: str) -> None:
    @async_test
    async def run() -> None:
        async with shades(shade_states(dining_close=state)) as h:
            c = await h.client(view=SHADE_VIEW)
            assert c.drain()[0]["model"] == INITIAL_MODEL
            await refused(h, "dining.close", {}, reason)

    run()


# --- group scenes: exact call, never confirmed ------------------------------------------------


@pytest.mark.parametrize("action", GROUP_ACTIONS)
def test_scene_sends_exact_call_and_never_confirms(action: str) -> None:
    @async_test
    async def run() -> None:
        group, kind = action.split(".")
        async with shades() as h:
            c, epoch = await open_view(h)
            await c.send(cmd(epoch, action, {}))
            assert results(c.drain()) == [("c1", "accepted")]
            h.ha.set_state(SCENES[(group, kind)], LATER, CTX)  # own scene, own context: still not proof
            h.ha.set_state(COVERS[group], "opening", CTX)
            h.ha.set_state(COVERS[group], "open", CTX)
            await h.clock.advance(0)
            assert results(c.drain()) == []
            await h.clock.advance(CONFIRM_WINDOW)
            assert results(c.drain()) == [("c1", "error")]
            assert results(await h.tick(c, 30)) == []
            assert calls(h) == [EXPECTED_CALLS[(action, None)]]

    run()


@pytest.mark.parametrize("moving", ["opening", "closing"])
def test_group_movement_is_not_gated_by_the_server(moving: str) -> None:
    """``eligible`` sees the scene's state, not the cover's: movement gating lives in the UI."""

    @async_test
    async def run() -> None:
        async with shades(shade_states(kitchen=moving)) as h:
            c, epoch = await open_view(h)
            await c.send(cmd(epoch, "kitchen.close", {}))
            assert results(c.drain()) == [("c1", "accepted")]
            assert calls(h) == [EXPECTED_CALLS[("kitchen.close", None)]]

    run()


# --- individual covers: exact call, strict confirmation ------------------------------------------


@pytest.mark.parametrize("is_open", [True, False])
@pytest.mark.parametrize("key", ["one", "two"])
def test_cover_confirms_only_on_own_stable_state_and_context(key: str, is_open: bool) -> None:
    @async_test
    async def run() -> None:
        other = "two" if key == "one" else "one"
        before = STABLE[not is_open]
        async with shades(shade_states(one=before, two=before)) as h:
            c, epoch = await open_view(h)
            await c.send(cmd(epoch, f"{key}.set", {"open": is_open}))
            assert results(c.drain()) == [("c1", "accepted")]
            h.ha.set_state(COVERS[other], STABLE[is_open], CTX)  # other cover, own context
            h.ha.set_state(COVERS[key], STABLE[is_open], "ctx-someone-else")  # foreign context
            h.ha.set_state(COVERS[key], "opening" if is_open else "closing", CTX)  # moving is not done
            h.ha.push_raw_event({"c": {"cover.not_declared": {"+": {"s": STABLE[is_open], "c": CTX}}}})
            await h.clock.advance(0)
            assert results(c.drain()) == []
            assert "cover.not_declared" not in h.gateway.upstream.states
            h.ha.set_state(COVERS[key], STABLE[is_open], CTX)
            await h.clock.advance(0)
            assert results(c.drain()) == [("c1", "confirmed")]
            assert calls(h) == [EXPECTED_CALLS[(f"{key}.set", is_open)]]
            assert h.gateway.denials == {}

    run()


@pytest.mark.parametrize(("key", "is_open"), [("one", True), ("two", False)])
def test_cover_timeout_is_error_without_retry(key: str, is_open: bool) -> None:
    @async_test
    async def run() -> None:
        async with shades() as h:
            c, epoch = await open_view(h)
            await c.send(cmd(epoch, f"{key}.set", {"open": is_open}))
            assert results(c.drain()) == [("c1", "accepted")]
            await h.clock.advance(CONFIRM_WINDOW - 0.1)
            assert c.drain() == []
            await h.clock.advance(0.2)
            assert results(c.drain()) == [("c1", "error")]
            assert results(await h.tick(c, 30)) == []
            assert calls(h) == [EXPECTED_CALLS[(f"{key}.set", is_open)]]
            assert h.ha.states == shade_states()

    run()


@pytest.mark.parametrize(("state", "is_open"), [
    ("opening", True), ("opening", False), ("closing", True), ("closing", False), ("open", True), ("closed", False),
])
def test_cover_moves_only_from_the_opposite_stable_state(state: str, is_open: bool) -> None:
    @async_test
    async def run() -> None:
        async with shades(shade_states(one=state)) as h:
            await refused(h, "one.set", {"open": is_open}, "target_ineligible")

    run()


@async_test
async def test_cover_missing_context_cannot_match_an_unrelated_move() -> None:
    async with shades() as h:
        h.ha.ack_has_context = False
        c, epoch = await open_view(h)
        await c.send(cmd(epoch, "one.set", {"open": True}))
        h.ha.set_state(COVERS["one"], "open", "ctx-unrelated")
        await h.clock.advance(CONFIRM_WINDOW + 0.1)
        assert results(c.drain()) == [("c1", "accepted"), ("c1", "error")]
        assert len(calls(h)) == 1


# --- rejection and duplicates -------------------------------------------------------------


@pytest.mark.parametrize(
    ("action", "args", "reason"),
    [
        ("kitchen.tilt", {"open": True}, "args_shape"),
        ("two.set", {"open": 1}, "args_type"),
        ("one.set", {"open": True, "entity_id": COVERS["two"]}, "args_shape"),
        ("scene.turn_on", {}, "action_not_allowed"),
        ("cover.open_cover", {"open": True}, "action_not_allowed"),
        ("dining.stop", {}, "action_not_allowed"),
    ],
)
def test_malformed_commands_rejected_without_calls(action: str, args: dict[str, Any], reason: str) -> None:
    @async_test
    async def run() -> None:
        async with shades() as h:
            await refused(h, action, args, reason)

    run()


@pytest.mark.parametrize(("action", "args"), [("kitchen.tilt", {}), ("one.set", {"open": True})])
def test_repeated_request_id_dispatches_once(action: str, args: dict[str, bool]) -> None:
    @async_test
    async def run() -> None:
        async with shades() as h:
            c, epoch = await open_view(h)
            await c.send(cmd(epoch, action, args))
            assert results(c.drain()) == [("c1", "accepted")]
            await c.send(cmd(epoch, "dining.open", {}))  # same id, another action
            assert results(c.drain()) == [("c1", "rejected")]
            await c.disconnect()
            again, epoch2 = await open_view(h)
            await again.send(cmd(epoch2, action, args))
            assert results(again.drain()) == [("c1", "rejected")]
            assert calls(h) == [EXPECTED_CALLS[(action, args.get("open"))]]
            assert h.gateway.denials == {"duplicate_request": 2}

    run()
