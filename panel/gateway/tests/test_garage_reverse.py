"""A garage door that stands half open, or is on its way, can be sent both ways. Synthetic HA only."""

from __future__ import annotations

from typing import Any

import pytest

from panel_gateway.lan_controls import compile_lan_controls
from tests.fakes import PanelClient
from tests.harness import async_test, of_type
from tests.test_entry_commands import DOOR, LOCK, entries
from tests.test_garage_stop import KEY, STOP, command, harness, private
from tests.test_lan_controls import FIRST, READER, SECOND, LanHarness, identities
from tests.test_late_reports import JOURNEY, says
from tests.test_room_device_policy import grant, results

OPEN, CLOSE = KEY + ".open_door", KEY + ".close_door"
# (what is under way, the command that turns it round, how the door then moves, where it arrives)
TURNS = [("opening", CLOSE, "closing", ("closed", 0)), ("closing", OPEN, "opening", ("open", 100))]
OTHER = {OPEN: CLOSE, CLOSE: OPEN}


async def seen(h: LanHarness, address: str = FIRST) -> tuple[PanelClient, int]:
    client = await h.display(address, view="home")
    return client, of_type(client.drain(), "snapshot")[-1]["epoch"]


async def sends(h: LanHarness, client: PanelClient, epoch: int, request: str, action: str) -> list[tuple[str, str]]:
    """One command, whose reports carry the context ``ctx-<request>``."""
    h.ha.ack_context = f"ctx-{request}"
    await h.clock.advance(1)  # a display may send two a second
    client.drain()
    await client.send(command(epoch, request, action))
    await h.clock.advance(0)
    return results(client.drain())


def services(h: LanHarness) -> list[str]:
    return [call["service"] for call in h.ha.service_calls]


@pytest.mark.parametrize(("state", "position", "also"), [
    ("closed", 0, None), ("open", 100, None), ("open", None, None), ("open", 99, "open_door"), ("open", 40, "open_door"),
    ("open", 0, "open_door"), ("opening", 40, "close_door"), ("closing", 40, "open_door"), ("opening", None, "close_door"),
    ("unavailable", 40, None), ("unknown", 40, None),
])
@pytest.mark.parametrize("on", [True, False])
def test_the_item_names_the_second_way_and_the_command_takes_no_other(
    state: str, position: int | None, also: str | None, on: bool,
) -> None:
    data = entries()
    next(row for row in data["views"]["home"] if row["entity"] == DOOR)["attributes"].append("current_position")
    policy = compile_lan_controls(data, identities(), private(), garage_stop=on).policy
    for device in ("garage", "door", None):
        reported = {"device_class": device} | ({} if position is None else {"current_position": position})
        value = policy.features[KEY].value({DOOR: state}, {DOOR: reported})
        assert value is not None and value.get("also") == (also if on and device == "garage" else None)
        usual = {"closed": "open_door", "open": "close_door"}.get(state)
        for op in ("open_door", "close_door"):
            action = policy.actions[f"{KEY}.{op}"]
            takes = action.permits({}, state) and action.admits({}, value)
            assert takes is (device == "garage" and op in (usual, also if on else None)), (op, device)
    assert "also" not in (policy.features[grant(LOCK, "home")["key"]].value({LOCK: "jammed"}) or {})


@async_test
async def test_a_half_open_door_opens_the_rest_of_the_way() -> None:
    async with harness("open", 40) as h:
        client, epoch = await seen(h)
        assert await sends(h, client, epoch, "more", OPEN) == [("more", "accepted")]
        says(h, "open", 41, "ctx-more")  # still where it was
        says(h, "opening", None, "ctx-more")
        assert results(await h.tick(client, JOURNEY)) == []
        says(h, "open", 100)
        await h.clock.advance(0)
        assert results(client.drain()) == [("more", "confirmed")]
        assert await sends(h, client, epoch, "again", OPEN) == [("again", "rejected")]
        assert services(h) == ["open_cover"]


@pytest.mark.parametrize(("moving", "turn", "back", "end"), TURNS)
@pytest.mark.parametrize("by", ["this display", "another display", "the wall"])
@async_test
async def test_a_moving_door_turns_round_and_only_the_turn_arrives(
    moving: str, turn: str, back: str, end: tuple[str, int], by: str,
) -> None:
    async with harness("closed" if moving == "opening" else "open", 0 if moving == "opening" else 100) as h:
        client, epoch = await seen(h)
        first, first_epoch = await seen(h, SECOND) if by == "another display" else (client, epoch)
        if by != "the wall":
            assert await sends(h, first, first_epoch, "move", OTHER[turn]) == [("move", "accepted")]
        says(h, moving, 40, "ctx-move" if by != "the wall" else None)
        await h.clock.advance(0)
        assert await sends(h, client, epoch, "turn", turn) == [("turn", "accepted")]
        # The door has to stop first, and says so. That answers neither of the two.
        says(h, "open", 42, "ctx-turn")
        await h.clock.advance(1)
        assert results(first.drain()) == results(client.drain()) == []
        says(h, back, None, "ctx-turn")
        await h.clock.advance(0)
        assert results(first.drain()) == ([] if by == "the wall" else [("move", "interrupted")])
        assert results(client.drain()) == []
        assert results(await h.tick(client, JOURNEY)) == []
        says(h, *end)
        await h.clock.advance(0)
        assert results(client.drain()) == [("turn", "confirmed")]
        assert results(await h.tick(first, 40)) == []
        assert services(h)[-1] == turn.removeprefix(KEY + ".").replace("door", "cover")
        assert len(h.ha.service_calls) == (1 if by == "the wall" else 2)


@pytest.mark.parametrize(("moving", "turn", "back", "end"), TURNS)
@async_test
async def test_a_door_that_does_not_turn_is_not_confirmed_and_the_first_way_keeps_its_own_answer(
    moving: str, turn: str, back: str, end: tuple[str, int],
) -> None:
    for rests, answer in (((("open", 100) if moving == "opening" else ("closed", 0)), "confirmed"), (("open", 50), "error")):
        async with harness("closed" if moving == "opening" else "open", 0 if moving == "opening" else 100) as h:
            client, epoch = await seen(h)
            assert await sends(h, client, epoch, "move", OTHER[turn]) == [("move", "accepted")]
            says(h, moving, 40, "ctx-move")
            await h.clock.advance(0)
            assert await sends(h, client, epoch, "turn", turn) == [("turn", "accepted")]
            says(h, *rests, "ctx-turn")
            assert results(await h.tick(client, 28)) == []
            assert sorted(results(await h.tick(client, 3))) == [("move", answer), ("turn", "error")]


@async_test
async def test_a_turn_that_home_assistant_refuses_leaves_the_first_way_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    async with harness("closed", 0) as h:
        client, epoch = await seen(h)
        await sends(h, client, epoch, "move", OPEN)
        says(h, "opening", 40, "ctx-move")
        await h.clock.advance(0)
        whole = h.ha.handle

        def refuse(conn: Any, message: dict[str, Any]) -> None:
            if message.get("type") == "call_service":
                conn.push({"id": message["id"], "type": "result", "success": False, "error": {"code": "home_assistant_error"}})
            else:
                whole(conn, message)

        monkeypatch.setattr(h.ha, "handle", refuse)
        assert await sends(h, client, epoch, "turn", CLOSE) == [("turn", "error")]
        says(h, "open", 100)
        await h.clock.advance(0)
        assert results(client.drain()) == [("move", "confirmed")]


@async_test
async def test_a_refused_turn_lets_the_first_way_answer_at_once() -> None:
    async with harness("closed", 0) as h:
        client, epoch = await seen(h)
        await sends(h, client, epoch, "move", OPEN)
        says(h, "opening", 40, "ctx-move")
        await h.clock.advance(0)
        h.ha.hold_acks = True
        assert await sends(h, client, epoch, "turn", CLOSE) == []
        says(h, "open", 50)
        await h.clock.advance(0)
        assert results(client.drain()) == [], "the turn may have done it"
        (conn, message), = h.ha._held
        conn.push({"id": message["id"], "type": "result", "success": False, "error": {"code": "home_assistant_error"}})
        await h.clock.advance(0)
        assert sorted(results(client.drain())) == [("move", "error"), ("turn", "error")]


@async_test
async def test_stop_is_there_through_a_turn_and_ends_both() -> None:
    async with harness("closed", 0) as h:
        client, epoch = await seen(h)
        await sends(h, client, epoch, "move", OPEN)
        says(h, "opening", 40, "ctx-move")
        await h.clock.advance(0)
        await sends(h, client, epoch, "turn", CLOSE)
        assert await sends(h, client, epoch, "stop", STOP) == [("stop", "accepted")]
        # Nothing starts the door while its Stop is under way.
        assert await sends(h, client, epoch, "more", CLOSE) == [("more", "rejected")]
        says(h, "open", 45, "ctx-stop")
        await h.clock.advance(0)
        assert sorted(results(client.drain())) == [("move", "interrupted"), ("stop", "confirmed"), ("turn", "interrupted")]
        assert services(h) == ["open_cover", "close_cover", "stop_cover"]


@async_test
async def test_a_door_can_be_turned_twice_but_never_sent_the_same_way_again() -> None:
    async with harness("closed", 0) as h:
        client, epoch = await seen(h)
        other, other_epoch = await seen(h, SECOND)
        await sends(h, client, epoch, "move", OPEN)
        says(h, "opening", 40, "ctx-move")
        await h.clock.advance(0)
        assert await sends(h, other, other_epoch, "same", OPEN) == [("same", "rejected")]
        await sends(h, client, epoch, "turn", CLOSE)
        assert await sends(h, other, other_epoch, "both", CLOSE) == [("both", "rejected")]
        says(h, "open", 42, "ctx-turn")
        says(h, "closing", None, "ctx-turn")
        await h.clock.advance(0)
        assert results(client.drain()) == [("move", "interrupted")]
        assert await sends(h, other, other_epoch, "back", OPEN) == [("back", "accepted")]
        says(h, "opening", None, "ctx-back")
        await h.clock.advance(0)
        assert results(client.drain()) == [("turn", "interrupted")]
        says(h, "open", 100)
        await h.clock.advance(0)
        assert results(other.drain()) == [("back", "confirmed")]
        assert services(h) == ["open_cover", "close_cover", "open_cover"]


@pytest.mark.parametrize(("moving", "turn", "back", "end"), TURNS)
@async_test
async def test_a_door_that_is_back_before_it_reports_the_turn_has_arrived(
    moving: str, turn: str, back: str, end: tuple[str, int],
) -> None:
    async with harness("closed" if moving == "opening" else "open", 0 if moving == "opening" else 100) as h:
        client, epoch = await seen(h)
        await sends(h, client, epoch, "move", OTHER[turn])
        says(h, moving, 1 if moving == "opening" else 99, "ctx-move")
        await h.clock.advance(0)
        assert await sends(h, client, epoch, "turn", turn) == [("turn", "accepted")]
        says(h, *end, "ctx-turn")
        await h.clock.advance(0)
        assert sorted(results(client.drain())) == [("move", "interrupted"), ("turn", "confirmed")]
        assert results(await h.tick(client, 40)) == []


@async_test
async def test_a_door_without_a_position_has_not_arrived_where_it_stops_to_turn() -> None:
    async with harness("closing") as h:
        client, epoch = await seen(h)
        await sends(h, client, epoch, "turn", OPEN)
        says(h, "open", None, "ctx-turn")
        assert results(await h.tick(client, 1)) == []
        says(h, "opening", None, "ctx-turn")
        assert results(await h.tick(client, JOURNEY)) == []
        says(h, "open")
        await h.clock.advance(0)
        assert results(client.drain()) == [("turn", "confirmed")]
    # "Closed" can only be the arrival.
    async with harness("opening") as h:
        client, epoch = await seen(h)
        await sends(h, client, epoch, "turn", CLOSE)
        says(h, "closed", None, "ctx-turn")
        await h.clock.advance(0)
        assert results(client.drain()) == [("turn", "confirmed")]


@async_test
async def test_an_older_command_still_in_the_queue_does_not_go_out_behind_a_turn() -> None:
    async with harness("closed", 0) as h:
        first, epoch = await seen(h)
        second, other_epoch = await seen(h, SECOND)
        h.ha.hold_acks = True
        await first.send(command(epoch, "held", grant(LOCK, "home")["key"] + ".lock"))
        await first.send(command(epoch, "queued", OPEN))
        says(h, "opening", 40)
        await h.clock.advance(0)
        h.ha.hold_acks = False
        await second.send(command(other_epoch, "turn", CLOSE))
        await h.clock.advance(0)
        assert results(second.drain()) == [("turn", "accepted")]
        says(h, "closing", 39)
        await h.clock.advance(0)
        h.ha.release_acks()
        await h.clock.advance(0)
        assert results(first.drain()) == [("held", "accepted"), ("queued", "rejected")]
        assert services(h) == ["lock", "close_cover"]


@async_test
async def test_a_viewer_and_a_switched_off_stop_change_nothing() -> None:
    async with harness("opening", 40) as h:
        viewer, epoch = await seen(h, READER)
        assert await sends(h, viewer, epoch, "turn", CLOSE) == [("turn", "rejected")]
        assert not h.ha.service_calls
    data = entries()
    next(row for row in data["views"]["home"] if row["entity"] == DOOR)["attributes"].append("current_position")
    h = LanHarness(compile_lan_controls(data, identities(), private()))
    h.ha.states.update({LOCK: "unlocked", DOOR: "opening"})
    h.ha.attributes[DOOR] = {"device_class": "garage", "current_position": 40}
    async with h:
        client, epoch = await seen(h)
        assert await sends(h, client, epoch, "turn", CLOSE) == [("turn", "rejected")]
        says(h, "open", 40)
        await h.clock.advance(0)
        assert await sends(h, client, epoch, "more", OPEN) == [("more", "rejected")]
        assert not h.ha.service_calls
