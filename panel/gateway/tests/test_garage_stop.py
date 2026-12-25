"""Garage Stop is an opt-in addition to a specific door grant. Synthetic HA only."""

from __future__ import annotations

from typing import Any

import pytest

from panel_gateway.connected import PROFILE_ID
from panel_gateway.lan_controls import CONTROL_PROFILE_ID, compile_lan_controls
from panel_gateway.policy import PolicyError, ServiceCall
from tests.fakes import settle
from tests.harness import async_test, of_type
from tests.test_entry_commands import DOOR, LOCK, entries
from tests.test_lan_controls import (
    READER,
    SECOND,
    LanHarness,
    approval,
    identities,
    statuses,
)
from tests.test_room_device_policy import grant, results

KEY = grant(DOOR, "home")["key"]
STOP = KEY + ".stop_door"


def private() -> dict[str, Any]:
    return approval() | {
        "power_grants": [], "level_grants": [], "entry_grants": [grant(LOCK, "home"), grant(DOOR, "home")],
    }


def test_stop_extends_exact_garage_grants_only_and_requires_motion() -> None:
    data = entries()
    before = compile_lan_controls(data, identities(), private())
    enabled = compile_lan_controls(data, identities(), private(), garage_stop=True)
    assert enabled.lan_displays == before.lan_displays
    assert not enabled.policy.profiles[PROFILE_ID].actions
    assert STOP not in before.policy.actions
    assert enabled.policy.profiles[CONTROL_PROFILE_ID].actions == set(before.policy.actions) | {STOP}
    assert not compile_lan_controls(data, identities(), garage_stop=True).policy.actions
    assert STOP not in compile_lan_controls(data, identities(), approval(), garage_stop=True).policy.actions
    action = enabled.policy.actions[STOP]
    assert action.service_call({}) == ServiceCall("cover", "stop_cover", DOOR)
    assert action.require_context and action.confirm_state and action.reserve_target
    assert action.confirm_timeout == 30
    with pytest.raises(PolicyError):
        action.validate_args({"entity_id": DOOR})
    state: str | None
    for state in ("opening", "closing"):
        assert action.permits({}, state)
        assert action.admits({}, {"state": state, "attributes": {"device_class": "garage"}})
        for device in ("shade", "door", "gate", None):
            assert not action.admits({}, {"state": state, "attributes": {"device_class": device}})
    for state in (None, "unknown", "unavailable", "open", "closed", "opening "):
        assert not action.permits({}, state)
        assert not action.admits({}, {"state": state, "attributes": {"device_class": "garage"}})
    for state in (None, "opening", "closing", "unknown", "unavailable", "open", "closed"):
        assert action.confirm({}, {"state": state}) == (state in ("open", "closed"))


def harness(state: str, position: int | None = None) -> LanHarness:
    data = entries()
    if position is not None:
        next(row for row in data["views"]["home"] if row["entity"] == DOOR)["attributes"].append("current_position")
    h = LanHarness(compile_lan_controls(data, identities(), private(), garage_stop=True))
    h.ha.states.update({LOCK: "unlocked", DOOR: state})
    h.ha.attributes[DOOR] = {"device_class": "garage"} | ({} if position is None else {"current_position": position})
    return h


def command(epoch: int, request: str, action: str = STOP) -> dict[str, Any]:
    return {"type": "command", "requestId": request, "epoch": epoch, "actionId": action, "args": {}}


@pytest.mark.parametrize(("initial", "verb", "moving"), [("closed", "open", "opening"), ("open", "close", "closing")])
@pytest.mark.parametrize("other_display", [False, True])
@async_test
async def test_stop_is_separately_reserved_and_confirms_only_its_own_request(
    initial: str, verb: str, moving: str, other_display: bool,
) -> None:
    async with harness(initial) as h:
        first = await h.display(view="home")
        epoch = of_type(first.drain(), "snapshot")[-1]["epoch"]
        second = await h.display(SECOND, view="home")
        second_epoch = of_type(second.drain(), "snapshot")[-1]["epoch"]
        stopper, stop_epoch = (second, second_epoch) if other_display else (first, epoch)
        h.ha.ack_context = "ctx-move"
        await first.send(command(epoch, "move", KEY + "." + verb + "_door"))
        assert statuses(first) == ["accepted"]
        h.ha.set_state(DOOR, moving, "ctx-move")
        await h.clock.advance(0)
        assert statuses(first) == []
        h.ha.ack_context = "ctx-stop"
        await stopper.send(command(stop_epoch, "stop"))
        assert results(stopper.drain()) == [("stop", "accepted")]
        await second.send(command(second_epoch, "repeat"))
        assert results(second.drain()) == [("repeat", "rejected")]
        h.ha.push_raw_event({"c": {DOOR: {"+": {"s": moving, "c": "ctx-stop"}}}})
        h.ha.push_raw_event({"c": {DOOR: {"+": {"s": "open", "c": "ctx-unrelated"}}}})
        h.ha.push_raw_event({"c": {DOOR: {"+": {"c": "ctx-stop"}}}})
        await h.clock.advance(0)
        assert statuses(first) == statuses(second) == []
        await first.send(command(epoch, "reverse", KEY + ".close_door"))
        assert statuses(first) == ["rejected"]
        h.ha.push_raw_event({"c": {DOOR: {"+": {"s": "open", "c": "ctx-stop"}}}})
        await h.clock.advance(0)
        if other_display:
            assert results(first.drain()) == [("move", "interrupted")]
            assert results(second.drain()) == [("stop", "confirmed")]
        else:
            assert sorted(results(first.drain())) == [("move", "interrupted"), ("stop", "confirmed")]
        assert [(msg["service"], msg["target"]) for msg in h.ha.service_calls] == [
            (verb + "_cover", {"entity_id": DOOR}), ("stop_cover", {"entity_id": DOOR}),
        ]
        assert not any("service_data" in msg for msg in h.ha.service_calls)
        await first.send(command(epoch, "fresh", KEY + ".close_door"))
        assert statuses(first) == ["accepted"]


@async_test
async def test_stop_denied_for_viewers_stale_epochs_stationary_and_duplicate_commands() -> None:
    async with harness("closed") as h:
        client = await h.display(view="home")
        epoch = of_type(client.drain(), "snapshot")[-1]["epoch"]
        await client.send(command(epoch, "stationary"))
        assert statuses(client) == ["rejected"]
        h.ha.set_state(DOOR, "closing")
        await h.clock.advance(0)
        viewer = await h.display(READER, view="home")
        snap = of_type(viewer.drain(), "snapshot")[-1]
        assert not snap.get("grants")
        await viewer.send(command(snap["epoch"], "viewer"))
        assert statuses(viewer) == ["rejected"]
        await client.send(command(epoch + 1, "stale"))
        await client.send(command(epoch, "stationary"))
        assert statuses(client) == ["rejected", "rejected"]
        assert not h.ha.service_calls
        await client.send(command(epoch, "stop"))
        assert statuses(client) == ["accepted"]
        timed_out = results(await h.tick(client, 31))
        assert timed_out == [("stop", "error")]
        assert len(h.ha.service_calls) == 1


@async_test
async def test_queued_motion_cannot_restart_a_door_during_another_displays_stop() -> None:
    async with harness("closed") as h:
        first = await h.display(view="home")
        epoch = of_type(first.drain(), "snapshot")[-1]["epoch"]
        second = await h.display(SECOND, view="home")
        other_epoch = of_type(second.drain(), "snapshot")[-1]["epoch"]
        h.ha.hold_acks = True
        await first.send(command(epoch, "held", grant(LOCK, "home")["key"] + ".lock"))
        await first.send(command(epoch, "queued", KEY + ".open_door"))
        h.ha.set_state(DOOR, "opening")
        await h.clock.advance(0)
        h.ha.hold_acks = False
        await second.send(command(other_epoch, "stop"))
        assert statuses(second) == ["accepted"]
        # A different context reports closed. It doesn't prove the Stop,
        # and a queued Open would otherwise pass its endpoint recheck.
        h.ha.set_state(DOOR, "closed")
        await h.clock.advance(0)
        h.ha.release_acks()
        await h.clock.advance(0)
        assert results(first.drain()) == [("queued", "interrupted"), ("held", "accepted")]
        assert [msg["service"] for msg in h.ha.service_calls] == ["lock", "stop_cover"]


@async_test
async def test_stop_is_judged_again_just_before_it_goes_out(monkeypatch: pytest.MonkeyPatch) -> None:
    async with harness("opening") as h:
        client = await h.display(view="home")
        epoch = of_type(client.drain(), "snapshot")[-1]["epoch"]
        (session,) = h.gateway._sessions
        goes_out = session._carry_out

        async def once_the_door_rests(item: Any) -> None:
            h.ha.set_state(DOOR, "open")
            await settle()
            await goes_out(item)

        monkeypatch.setattr(session, "_carry_out", once_the_door_rests)
        await client.send(command(epoch, "stop"))
        await h.clock.advance(0)
        assert results(client.drain()) == [("stop", "rejected")]
        assert h.gateway.denials["target_ineligible_at_dispatch"] == 1
        assert not h.ha.service_calls and not session._reserved_targets


@pytest.mark.parametrize("moving", ["opening", "closing"])
@async_test
async def test_stop_is_accepted_after_the_door_reported_new_positions(moving: str) -> None:
    async with harness(moving, 50) as h:
        client = await h.display(view="home")
        snapshot = of_type(client.drain(), "snapshot")[-1]
        assert snapshot["model"][KEY]["attributes"]["current_position"] == 50
        # Home Assistant sends only what changed: the position, never the state again.
        frames = []
        for position in range(49, 21, -1):
            h.ha.push_raw_event({"c": {DOOR: {"+": {"a": {"current_position": position}, "c": "ctx-report"}}}})
            frames += await h.tick(client, 0.5, 0.5)
        diffs = [frame["changes"][KEY] for frame in of_type(frames, "diff") if KEY in frame["changes"]]
        assert diffs[-1]["attributes"]["current_position"] == 22 and diffs[-1]["state"] == moving
        # The question was asked on the first reading. The command names the door, not a position.
        h.ha.ack_context = "ctx-stop"
        await client.send(command(snapshot["epoch"], "stop"))
        assert results(client.drain()) == [("stop", "accepted")]
        h.ha.push_raw_event({"c": {DOOR: {"+": {"a": {"current_position": 21}, "c": "ctx-report"}}}})
        await h.clock.advance(0)
        assert results(client.drain()) == []
        h.ha.push_raw_event({"c": {DOOR: {"+": {"s": "open", "c": "ctx-stop"}}}})
        await h.clock.advance(0)
        assert results(client.drain()) == [("stop", "confirmed")]
        assert [msg["service"] for msg in h.ha.service_calls] == ["stop_cover"]


@pytest.mark.parametrize("rest", ["open", "closed"])
@async_test
async def test_stop_is_refused_once_the_door_has_come_to_rest(rest: str) -> None:
    async with harness("closing", 50) as h:
        client = await h.display(view="home")
        epoch = of_type(client.drain(), "snapshot")[-1]["epoch"]
        h.ha.push_raw_event({"c": {DOOR: {"+": {"s": rest, "a": {"current_position": 20}, "c": "ctx-report"}}}})
        await h.clock.advance(0)
        client.drain()
        await client.send(command(epoch, "late"))
        assert results(client.drain()) == [("late", "rejected")]
        assert not h.ha.service_calls
