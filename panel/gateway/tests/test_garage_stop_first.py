"""The Stop of a garage door waits for no other command. Synthetic HA only."""

from __future__ import annotations

from dataclasses import replace

import pytest

from tests.harness import async_test
from tests.test_entry_commands import DOOR, LOCK
from tests.test_garage_reverse import CLOSE, OPEN, seen, services
from tests.test_garage_stop import STOP, command, harness
from tests.test_lan_controls import SECOND, LanHarness
from tests.test_room_device_policy import grant, results

LOCKS = grant(LOCK, "home")["key"] + ".lock"


async def slow_lock(h: LanHarness, client: object, epoch: int) -> None:
    """HA takes this one and does not answer it until ``release_acks``."""
    h.ha.hold_acks = True
    await client.send(command(epoch, "slow", LOCKS))  # type: ignore[attr-defined]
    await h.clock.advance(0)
    h.ha.hold_acks = False
    assert services(h) == ["lock"]


@pytest.mark.parametrize("by_the_other", [False, True])
@async_test
async def test_stop_goes_out_while_another_command_has_no_answer(by_the_other: bool) -> None:
    async with harness("opening", 8) as h:
        client, epoch = await seen(h)
        other, other_epoch = await seen(h, SECOND)
        await slow_lock(h, *((other, other_epoch) if by_the_other else (client, epoch)))
        h.ha.ack_context = "ctx-stop"
        await client.send(command(epoch, "stop", STOP))
        await h.clock.advance(0)
        assert services(h) == ["lock", "stop_cover"], "it waits for nobody"
        assert results(client.drain()) == [("stop", "accepted")]
        # It is still its own report that proves it, and a second one is refused until then.
        await client.send(command(epoch, "again", STOP))
        await other.send(command(other_epoch, "both", STOP))
        assert (results(client.drain()), results(other.drain())) == ([("again", "rejected")], [("both", "rejected")])
        h.ha.set_state(DOOR, "open", "ctx-stop")
        await h.clock.advance(0)
        assert results(client.drain()) == [("stop", "confirmed")]
        h.ha.release_acks()
        await h.clock.advance(0)
        assert results((other if by_the_other else client).drain()) == [("slow", "accepted")]
        assert services(h) == ["lock", "stop_cover"]


@pytest.mark.parametrize("answer", ["yes", "no", "never"])
@async_test
async def test_stop_goes_out_before_ha_has_answered_the_motion_it_ends(answer: str) -> None:
    async with harness("closed", 0) as h:
        client, epoch = await seen(h)
        h.ha.hold_acks, h.ha.ack_context = True, "ctx-move"
        await client.send(command(epoch, "move", OPEN))
        await h.clock.advance(0)
        h.ha.hold_acks = False
        h.ha.set_state(DOOR, "opening", "ctx-move")
        await h.clock.advance(1)
        h.ha.ack_context = "ctx-stop"
        await client.send(command(epoch, "stop", STOP))
        await h.clock.advance(0)
        assert services(h) == ["open_cover", "stop_cover"]
        assert results(client.drain()) == [("stop", "accepted")]
        h.ha.set_state(DOOR, "open", "ctx-stop")
        await h.clock.advance(0)
        assert results(client.drain()) == [("stop", "confirmed")]
        if answer == "yes":
            h.ha.release_acks()
        elif answer == "no":
            conn, message = h.ha._held.pop()
            conn.push({"id": message["id"], "type": "result", "success": False, "error": {"code": "home_assistant_error"}})
        await h.clock.advance(0 if answer != "never" else 5)
        # The door was stopped on its way. No answer of HA to the motion says otherwise.
        assert results(client.drain())[-1:] == [("move", "interrupted")]
        assert services(h) == ["open_cover", "stop_cover"]


@pytest.mark.parametrize("by_the_other", [False, True])
@pytest.mark.parametrize("stop", ["confirmed", "refused", "open"])
@async_test
async def test_a_motion_given_before_the_stop_never_follows_it(stop: str, by_the_other: bool) -> None:
    async with harness("opening", 40) as h:
        client, epoch = await seen(h)
        other, other_epoch = await seen(h, SECOND)
        await slow_lock(h, client, epoch)
        await client.send(command(epoch, "turn", CLOSE))  # it waits for the lock
        h.ha.hold_acks = stop != "confirmed"
        h.ha.ack_context = "ctx-stop"
        await (other if by_the_other else client).send(command(other_epoch if by_the_other else epoch, "stop", STOP))
        await h.clock.advance(0)
        assert services(h) == ["lock", "stop_cover"]
        # It never goes out any more, so it is answered now and not after the lock.
        said = dict(results(client.drain()))
        assert said["turn"] == "interrupted" and "slow" not in said
        if stop == "confirmed":
            h.ha.set_state(DOOR, "open", "ctx-stop")
        elif stop == "refused":
            conn, message = h.ha._held.pop()
            conn.push({"id": message["id"], "type": "result", "success": False, "error": {"code": "home_assistant_error"}})
        await h.clock.advance(0)
        h.ha.release_acks()
        await h.clock.advance(0)
        said = dict(results(client.drain()))
        assert said["slow"] == "accepted" and "turn" not in said
        assert services(h) == ["lock", "stop_cover"], "whoever pressed Stop last wants no door that moves"


@async_test
async def test_stop_is_refused_neither_for_a_full_line_nor_for_the_presses_before_it() -> None:
    async with harness("opening", 8) as h:
        client, epoch = await seen(h)
        await slow_lock(h, client, epoch)
        session = next(s for s in h.gateway._sessions if s.epoch == epoch)
        session.limits = replace(session.limits, command_queue=0)
        await client.send(command(epoch, "full", CLOSE))
        while session._commands.take():
            pass
        await client.send(command(epoch, "tap", CLOSE))
        assert results(client.drain()) == [("full", "rejected"), ("tap", "rejected")]
        assert h.gateway.denials == {"command_queue_full": 1, "command_rate": 1}
        await client.send(command(epoch, "stop", STOP))
        await h.clock.advance(0)
        assert services(h) == ["lock", "stop_cover"]


@pytest.mark.parametrize(("state", "motion"), [("closed", OPEN), ("open", CLOSE)])
@async_test
async def test_the_rate_limit_still_holds_for_open_and_close(
    state: str, motion: str, caplog: pytest.LogCaptureFixture,
) -> None:
    async with harness(state) as h:
        client, epoch = await seen(h)
        session = next(s for s in h.gateway._sessions if s.epoch == epoch)
        while session._commands.take():
            pass
        await client.send(command(epoch, "tap", motion))
        await h.clock.advance(0)
        assert session._line == [], "there is room in the line"
        assert (results(client.drain()), services(h)) == ([("tap", "rejected")], [])
        assert "deny reason=command_rate" in caplog.text


@pytest.mark.parametrize(("state", "first", "then"), [("closed", LOCKS, OPEN), ("open", LOCKS, CLOSE), ("closed", OPEN, LOCKS)])
@async_test
async def test_every_other_door_and_lock_command_keeps_its_place(state: str, first: str, then: str) -> None:
    async with harness(state) as h:
        client, epoch = await seen(h)
        h.ha.hold_acks = True
        await client.send(command(epoch, "first", first))
        await client.send(command(epoch, "then", then))
        await h.clock.advance(1)
        assert len(services(h)) == 1, "it waits for the answer to the one before it"
        await h.clock.advance(3)  # from 3 s on it is too old to go out
        h.ha.release_acks()
        await h.clock.advance(0)
        assert len(services(h)) in (1, 2)
