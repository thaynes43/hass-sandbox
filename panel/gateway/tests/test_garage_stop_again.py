"""A door that does not heed a Stop which HA took can be told again. Synthetic HA only."""

from __future__ import annotations

import pytest

from tests.fakes import PanelClient
from tests.harness import async_test, of_type
from tests.test_entry_commands import DOOR
from tests.test_garage_reverse import CLOSE, OPEN, seen, sends, services
from tests.test_garage_stop import STOP, command, harness
from tests.test_lan_controls import SECOND, LanHarness
from tests.test_room_device_policy import results


async def told(h: LanHarness, *clients: PanelClient) -> list[tuple[str, str]]:
    """What the displays were answered. They read all the time, and answer each heartbeat."""
    said = []
    for client in clients:
        messages = client.drain()
        for message in of_type(messages, "heartbeat"):
            await client.send(message)
        said += results(messages)
    return said


async def goes_on(h: LanHarness, seconds: float, *clients: PanelClient) -> list[tuple[str, str]]:
    """The door reports every half second that it moves, as the real ones do."""
    said = []
    for step in range(round(seconds * 10)):
        if step % 5 == 0:
            h.ha.push_raw_event({"c": {DOOR: {"+": {"s": "opening", "a": {"current_position": round(h.clock.now() * 2) % 100}, "c": "ctx-door"}}}})
        await h.clock.advance(0.1)
        said += await told(h, *clients)
    return said


@pytest.mark.parametrize("by_the_other", [False, True])
@async_test
async def test_a_door_that_goes_on_takes_another_stop_after_three_seconds(by_the_other: bool) -> None:
    async with harness("closed", 0) as h:
        client, epoch = await seen(h)
        other, other_epoch = await seen(h, SECOND)
        both = (client, other)
        assert await sends(h, client, epoch, "move", OPEN) == [("move", "accepted")]
        h.ha.set_state(DOOR, "opening", "ctx-move")
        await goes_on(h, 1, *both)
        assert await sends(h, client, epoch, "stop", STOP) == [("stop", "accepted")]
        assert await goes_on(h, 2.9, *both) == []
        await client.send(command(epoch, "early", STOP))
        await other.send(command(other_epoch, "early-too", STOP))
        assert await told(h, *both) == [("early", "rejected"), ("early-too", "rejected")]
        await goes_on(h, 0.2, *both)
        h.ha.ack_context = "ctx-again"
        await (other if by_the_other else client).send(command(other_epoch if by_the_other else epoch, "again", STOP))
        await h.clock.advance(0)
        assert services(h) == ["open_cover", "stop_cover", "stop_cover"]
        assert sorted(await told(h, *both)) == [("again", "accepted"), ("stop", "error")], "the first did nothing, and is over"
        h.ha.set_state(DOOR, "open", "ctx-again")
        await h.clock.advance(0)
        assert sorted(await told(h, *both)) == [("again", "confirmed"), ("move", "interrupted")]
        # Neither Stop holds the door any longer.
        assert await sends(h, client, epoch, "close", CLOSE) == [("close", "accepted")]


@async_test
async def test_no_stop_goes_out_by_itself_and_none_beside_one_that_ha_has_not_answered() -> None:
    async with harness("opening", 8) as h:
        client, epoch = await seen(h)
        other, other_epoch = await seen(h, SECOND)
        both = (client, other)
        assert await sends(h, client, epoch, "stop", STOP) == [("stop", "accepted")]
        assert await goes_on(h, 10, *both) == []
        assert services(h) == ["stop_cover"], "only a person says it again"
        h.ha.hold_acks = True
        await client.send(command(epoch, "again", STOP))
        assert await goes_on(h, 1, *both) == [("stop", "error")]
        for n in range(3):
            await client.send(command(epoch, f"mine-{n}", STOP))
            await other.send(command(other_epoch, f"other-{n}", STOP))
            assert await goes_on(h, 1, *both) == [(f"mine-{n}", "rejected"), (f"other-{n}", "rejected")]
        assert services(h) == ["stop_cover"] * 2
        # The three seconds count from HA's answer, not from the press.
        h.ha.release_acks()
        await h.clock.advance(0)
        assert await goes_on(h, 2.9, *both) == [("again", "accepted")]
        await other.send(command(other_epoch, "early", STOP))
        assert await goes_on(h, 0.2, *both) == [("early", "rejected")]
        await other.send(command(other_epoch, "late", STOP))
        await h.clock.advance(0)
        assert (await told(h, *both), services(h)) == ([("again", "error")], ["stop_cover"] * 3)


@pytest.mark.parametrize("state", ["open", "closed", "unavailable", "unknown"])
@async_test
async def test_a_door_that_reports_no_motion_takes_no_second_stop(state: str) -> None:
    async with harness("opening", 8) as h:
        client, epoch = await seen(h)
        assert await sends(h, client, epoch, "stop", STOP) == [("stop", "accepted")]
        await goes_on(h, 4, client)
        h.ha.set_state(DOOR, state)  # without the context of the call, so the Stop still waits
        await h.clock.advance(0)
        await told(h, client)
        await client.send(command(epoch, "again", STOP))
        await h.clock.advance(0)
        assert (await told(h, client), services(h)) == ([("again", "rejected")], ["stop_cover"])


@async_test
async def test_a_motion_from_before_a_lost_link_to_ha_lets_no_second_stop_out() -> None:
    async with harness("opening", 8) as h:
        client, epoch = await seen(h)
        assert await sends(h, client, epoch, "stop", STOP) == [("stop", "accepted")]
        await goes_on(h, 4, client)
        h.ha.hold_sub_events = True  # HA comes back, and says nothing of the door yet
        for conn in list(h.ha.connections):
            conn.drop()
        for n in range(6):
            await h.clock.advance(1)
            await client.send(command(epoch, f"old-{n}", STOP))
            assert await told(h, client) == [(f"old-{n}", "error")]
        h.ha.states[DOOR] = "open"  # it came to rest meanwhile
        h.ha.hold_sub_events = False
        h.ha.release_sub_events()
        await h.clock.advance(1)
        messages = client.drain()
        assert ("stop", "error") in results(messages)
        await client.send(command(of_type(messages, "snapshot")[-1]["epoch"], "new", STOP))
        await h.clock.advance(0)
        assert (await told(h, client), services(h)) == ([("new", "rejected")], ["stop_cover"])


@async_test
async def test_only_a_stop_passes_a_stop_that_the_door_did_not_heed() -> None:
    async with harness("opening", 8) as h:
        client, epoch = await seen(h)
        assert await sends(h, client, epoch, "stop", STOP) == [("stop", "accepted")]
        await goes_on(h, 4, client)
        assert await sends(h, client, epoch, "turn", CLOSE) == [("turn", "rejected")]
        assert services(h) == ["stop_cover"]
