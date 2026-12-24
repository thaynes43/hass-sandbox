"""HA drops a call's context after 5 s. A door, a shade and a lock can take longer. Synthetic HA only."""

from __future__ import annotations

from typing import Any

import pytest

from panel_gateway.entry_locks import HOUSE_WAIT
from tests.fakes import CONTEXT_LIFE, PanelClient
from tests.harness import async_test, of_type
from tests.test_device_controls import SHADE, intent
from tests.test_entry_commands import DOOR, LOCK
from tests.test_garage_stop import KEY, command, harness
from tests.test_lan_controls import SECOND, LanHarness
from tests.test_lock_requests import panels
from tests.test_room_details import COVER, compiled
from tests.test_room_device_policy import results

# (action, where the door stands, how it moves, where it arrives)
WAYS = [("open_door", ("closed", 0), "opening", ("open", 100)), ("close_door", ("open", 100), "closing", ("closed", 0))]
JOURNEY = 14  # seconds, as long as the real doors need


def says(h: LanHarness, state: str | None = None, position: int | None = None, context: str | None = None) -> None:
    """The door reports what changed. ``context`` is the call's while HA still knows it."""
    delta: dict[str, Any] = {"c": context or h.ha.new_context()}
    if state is not None:
        delta["s"] = state
    if position is not None:
        delta["a"] = {"current_position": position}
    h.ha.push_raw_event({"c": {DOOR: {"+": delta}}})


async def started(h: LanHarness, action: str, moving: str) -> tuple[PanelClient, int]:
    client = await h.display(view="home")
    epoch = of_type(client.drain(), "snapshot")[-1]["epoch"]
    h.ha.ack_context = "ctx-call"
    await client.send(command(epoch, "move", f"{KEY}.{action}"))
    says(h, moving, None, "ctx-call")
    await h.clock.advance(0)
    assert results(client.drain()) == [("move", "accepted")]
    return client, epoch


async def travels(h: LanHarness, client: PanelClient, seconds: int, start: int, end: int) -> None:
    """Twice a second a new position, as the real doors do. The command waits in silence."""
    for half in range(1, seconds * 2 + 1):
        says(h, None, start + round((end - start) * half / (JOURNEY * 2 + 1)), "ctx-call")
        assert results(await h.tick(client, 0.5)) == []


@async_test
async def test_the_simulated_door_loses_the_context_of_its_call() -> None:
    async with harness("closed", 0) as h:
        client, _ = await started(h, "open_door", "opening")
        contexts = []
        for _ in range(7):
            await h.tick(client, 1)
            says(h, None, 10, "ctx-call")
            await h.clock.advance(0)
            contexts.append(h.gateway.upstream._observations[DOOR][-1].context == "ctx-call")
        assert contexts == [True] * int(CONTEXT_LIFE) + [False] * 2


@pytest.mark.parametrize(("action", "rest", "moving", "end"), WAYS)
@async_test
async def test_a_door_that_arrives_after_fourteen_seconds_confirms_and_frees_its_keys(
    action: str, rest: tuple[str, int], moving: str, end: tuple[str, int],
) -> None:
    async with harness(*rest) as h:
        client, epoch = await started(h, action, moving)
        await travels(h, client, JOURNEY, rest[1], end[1])
        says(h, *end)
        await h.clock.advance(0)
        assert results(client.drain()) == [("move", "confirmed")]
        back = "close_door" if action == "open_door" else "open_door"
        await client.send(command(epoch, "back", f"{KEY}.{back}"))
        assert results(client.drain()) == [("back", "accepted")]
        assert len(h.ha.service_calls) == 2


@pytest.mark.parametrize("at_once", [False, True])
@pytest.mark.parametrize(("action", "rest", "moving", "end"), WAYS)
@async_test
async def test_a_door_stopped_half_way_at_the_wall_ends_as_not_confirmed(
    action: str, rest: tuple[str, int], moving: str, end: tuple[str, int], at_once: bool,
) -> None:
    """Whoever takes it to its end afterwards: that was not this command."""
    async with harness(*rest) as h:
        client, _ = await started(h, action, moving)
        await travels(h, client, 7, rest[1], end[1])
        says(h, "open", 50)
        if not at_once:  # Else the gateway hears of the whole way only when the door is there.
            await h.clock.advance(0)
            assert results(client.drain()) == [("move", "error")]
        says(h, moving)
        says(h, *end)
        assert results(await h.tick(client, 40)) == ([("move", "error")] if at_once else [])


@pytest.mark.parametrize(("action", "rest", "moving", "end"), WAYS)
@async_test
async def test_a_door_that_turns_round_ends_as_not_confirmed(
    action: str, rest: tuple[str, int], moving: str, end: tuple[str, int],
) -> None:
    async with harness(*rest) as h:
        client, _ = await started(h, action, moving)
        await travels(h, client, 7, rest[1], end[1])
        says(h, "closing" if moving == "opening" else "opening")
        await h.clock.advance(0)
        assert results(client.drain()) == [("move", "error")]


@pytest.mark.parametrize("someone", [False, True])
@pytest.mark.parametrize(("action", "rest", "moving", "end"), WAYS)
@async_test
async def test_a_door_that_never_starts_is_not_confirmed_until_the_limit(
    action: str, rest: tuple[str, int], moving: str, end: tuple[str, int], someone: bool,
) -> None:
    async with harness(*rest) as h:
        client = await h.display(view="home")
        epoch = of_type(client.drain(), "snapshot")[-1]["epoch"]
        await client.send(command(epoch, "move", f"{KEY}.{action}"))
        assert results(await h.tick(client, 10)) == [("move", "accepted")]
        if someone:  # moves it at the wall, all the way
            says(h, moving)
            assert results(await h.tick(client, 10)) == []
            says(h, *end)
        assert results(await h.tick(client, 9 if someone else 19)) == []
        assert results(await h.tick(client, 2)) == [("move", "error")]


@pytest.mark.parametrize("other_display", [False, True])
@pytest.mark.parametrize(("action", "rest", "moving", "end"), WAYS)
@async_test
async def test_a_stop_on_the_panel_ends_the_motion_at_once(
    action: str, rest: tuple[str, int], moving: str, end: tuple[str, int], other_display: bool,
) -> None:
    async with harness(*rest) as h:
        client, epoch = await started(h, action, moving)
        stopper = client
        if other_display:
            stopper = await h.display(SECOND, view="home")
            epoch = of_type(stopper.drain(), "snapshot")[-1]["epoch"]
        await travels(h, client, 7, rest[1], end[1])
        for beat in of_type(stopper.drain(), "heartbeat"):  # The other display answers its own.
            await stopper.send(beat)
        h.ha.ack_context = "ctx-stop"
        await stopper.send(command(epoch, "stop"))
        assert results(stopper.drain()) == [("stop", "accepted")]
        says(h, "open", 50, "ctx-stop")
        await h.clock.advance(0)
        answers = results(client.drain()) + (results(stopper.drain()) if other_display else [])
        assert sorted(answers) == [("move", "interrupted"), ("stop", "confirmed")]


@pytest.mark.parametrize("answer", ["refused", "silent"])
@async_test
async def test_a_stop_without_success_leaves_the_motion_its_own_answer(answer: str) -> None:
    async with harness("closed", 0) as h:
        client, epoch = await started(h, "open_door", "opening")
        await travels(h, client, 7, 0, 100)
        h.ha.hold_acks = answer == "refused"
        await client.send(command(epoch, "stop"))
        # Somebody was faster at the wall, or the door was there already.
        says(h, "open", 50 if answer == "refused" else 100)
        await h.clock.advance(0)
        assert "move" not in dict(results(client.drain())), "the Stop may have done it"
        if answer == "refused":
            (conn, message), = h.ha._held
            conn.push({"id": message["id"], "type": "result", "success": False, "error": {"code": "home_assistant_error"}})
            await h.clock.advance(0)
            assert sorted(results(client.drain())) == [("move", "error"), ("stop", "error")]
        else:
            assert results(await h.tick(client, 24)) == [("move", "confirmed")]
            assert results(await h.tick(client, 7)) == [("stop", "error")]


@async_test
async def test_a_door_lost_on_its_way_is_not_confirmed() -> None:
    async with harness("closed", 0) as h:
        client, _ = await started(h, "open_door", "opening")
        await travels(h, client, 7, 0, 100)
        says(h, "unavailable")
        await h.clock.advance(0)
        assert results(client.drain()) == [("move", "error")]
        says(h, "open", 100)
        assert results(await h.tick(client, 30)) == []


@async_test
async def test_a_door_without_a_position_arrives_by_its_state() -> None:
    async with harness("closed") as h:
        client, _ = await started(h, "open_door", "opening")
        await h.tick(client, JOURNEY)
        says(h, "open")
        await h.clock.advance(0)
        assert results(client.drain()) == [("move", "confirmed")]


@async_test
async def test_without_a_context_no_arrival_is_this_commands() -> None:
    async with harness("closed", 0) as h:
        client = await h.display(view="home")
        epoch = of_type(client.drain(), "snapshot")[-1]["epoch"]
        h.ha.ack_has_context = False
        await client.send(command(epoch, "move", KEY + ".open_door"))
        says(h, "opening")
        await h.tick(client, JOURNEY)
        says(h, "open", 100)
        assert results(await h.tick(client, 15)) == []
        assert results(await h.tick(client, 2)) == [("move", "error")]


# -- shades and locks ------------------------------------------------------------------

# (command, arguments, where the shade stands, what it reports on its way, where it arrives)
SHADES: list[tuple[str, dict[str, int], tuple[str, int, int], dict[str, Any], dict[str, Any]]] = [
    ("shade_open", {}, ("closed", 0, 0), {"s": "open", "a": {"current_position": 60}}, {"a": {"current_position": 100}}),
    ("shade_open", {}, ("open", 5, 0), {"a": {"current_position": 60}}, {"a": {"current_position": 100}}),
    ("shade_close", {}, ("open", 100, 0), {"a": {"current_position": 40}}, {"s": "closed", "a": {"current_position": 0}}),
    ("position", {"percent": 75}, ("open", 40, 0), {"a": {"current_position": 60}}, {"a": {"current_position": 74}}),
    ("tilt", {"percent": 100}, ("closed", 0, 0), {"a": {"current_tilt_position": 50}}, {"a": {"current_tilt_position": 100}}),
    ("key_tilt_open", {}, ("closed", 0, 0), {"a": {"current_tilt_position": 50}}, {"a": {"current_tilt_position": 98}}),
    ("key_tilt_close", {}, ("closed", 0, 98), {"a": {"current_tilt_position": 50}}, {"a": {"current_tilt_position": 0}}),
    # Up, it comes down first, and its slats turn last.
    ("key_tilt_open", {}, ("open", 100, 0), {"s": "closed", "a": {"current_position": 0}}, {"a": {"current_tilt_position": 98}}),
    ("key_tilt_close", {}, ("open", 100, 0), {"a": {"current_position": 40}}, {"s": "closed", "a": {"current_position": 0}}),
    # On its way up it still reports the tilt that it had while it was down.
    ("key_tilt_open", {}, ("opening", 30, 98), {"a": {"current_position": 60}}, {"s": "closed", "a": {"current_position": 0}}),
]


def shaded(state: str, position: int, tilt: int) -> LanHarness:
    h = LanHarness(compiled())
    h.ha.states.update({SHADE: state})
    h.ha.attributes[SHADE] = COVER | {"current_position": position, "current_tilt_position": tilt}
    return h


@pytest.mark.parametrize(("name", "args", "rest", "way", "end"), SHADES)
@async_test
async def test_a_shade_that_reports_only_after_the_context_is_gone_still_arrives(
    name: str, args: dict[str, int], rest: tuple[str, int, int], way: dict[str, Any], end: dict[str, Any],
) -> None:
    async with shaded(*rest) as h:
        client = await h.display()
        epoch = of_type(client.drain(), "snapshot")[-1]["epoch"]
        h.ha.ack_context = "ctx-call"
        await client.send(intent(epoch, SHADE, name, args, request="move"))
        assert results(await h.tick(client, 6)) == [("move", "accepted")]
        # Under way it has not arrived, and nobody can tell any more who moves it.
        for change in (way, {"s": "opening"}, {"s": "open"}):
            h.ha.push_raw_event({"c": {SHADE: {"+": change | {"c": "ctx-call"}}}})
            assert results(await h.tick(client, 3)) == []
        h.ha.push_raw_event({"c": {SHADE: {"+": end | {"c": "ctx-call"}}}})
        await h.clock.advance(0)
        assert results(client.drain()) == [("move", "confirmed")]


@pytest.mark.parametrize(("passed", "answers"), [((), [("move", "confirmed")]), ((45,), []), ((45, 40), [("move", "confirmed")])])
@async_test
async def test_a_slow_shade_told_again_to_go_where_it_is_arrives_without_naming_its_place(
    passed: tuple[int, ...], answers: list[tuple[str, str]],
) -> None:
    # HA sends only what changed. The bare "open" counts with the place the shade had then, not with that of the tap.
    async with shaded("opening", 40, 0) as h:
        client = await h.display()
        epoch = of_type(client.drain(), "snapshot")[-1]["epoch"]
        h.ha.ack_context = "ctx-call"
        await client.send(intent(epoch, SHADE, "position", {"percent": 40}, request="move"))
        assert results(await h.tick(client, 3)) == [("move", "accepted")]
        for place in passed:
            h.ha.push_raw_event({"c": {SHADE: {"+": {"a": {"current_position": place}, "c": h.ha.new_context()}}}})
        assert results(await h.tick(client, 3)) == []
        h.ha.push_raw_event({"c": {SHADE: {"+": {"s": "open", "c": "ctx-call"}}}})
        await h.clock.advance(0)
        assert results(client.drain()) == answers


@pytest.mark.parametrize(("name", "args", "rest", "way", "end"), SHADES)
@async_test
async def test_while_the_context_is_known_only_the_commands_own_report_counts(
    name: str, args: dict[str, int], rest: tuple[str, int, int], way: dict[str, Any], end: dict[str, Any],
) -> None:
    async with shaded(*rest) as h:
        client = await h.display()
        epoch = of_type(client.drain(), "snapshot")[-1]["epoch"]
        await client.send(intent(epoch, SHADE, name, args, request="move"))
        assert results(await h.tick(client, 3)) == [("move", "accepted")]
        h.ha.push_raw_event({"c": {SHADE: {"+": end | {"c": "ctx-somebody"}}}})
        assert results(await h.tick(client, 21)) == []
        assert results(await h.tick(client, 2)) == [("move", "error")]


@pytest.mark.parametrize(("op", "stands", "arrives"), [("unlock", "locked", "unlocked"), ("lock", "unlocked", "locked")])
@async_test
async def test_a_slow_lock_ends_its_command_when_it_stands_where_it_was_sent(op: str, stands: str, arrives: str) -> None:
    async with panels(stands) as shown:
        await shown.shown[0].press(op)
        await shown.wait(7)
        assert shown.shown[0].results == ["accepted"]
        shown.h.ha.set_state(LOCK, arrives)
        await shown.wait(0)
        assert shown.shown[0].results == ["accepted", "confirmed"]
        assert shown.everywhere(arrives, None)
        # Its keys are free at once, on every display.
        await shown.shown[1].press("lock" if op == "unlock" else "unlock", "back")
        await shown.wait(0)
        assert shown.shown[1].results == ["accepted"]


@async_test
async def test_a_slow_lock_without_a_context_is_not_confirmed() -> None:
    async with panels("unlocked") as shown:
        shown.h.ha.ack_has_context = False
        await shown.shown[0].press("lock")
        await shown.wait(7)
        shown.h.ha.set_state(LOCK, "locked")
        await shown.wait(4)
        assert shown.shown[0].results == ["accepted", "error"]


@async_test
async def test_a_slow_lock_that_ends_elsewhere_is_not_confirmed() -> None:
    async with panels("unlocked") as shown:
        await shown.shown[0].press("lock")
        await shown.wait(7)
        shown.h.ha.set_state(LOCK, "jammed")
        await shown.wait(2)
        assert shown.shown[0].results == ["accepted"]
        await shown.wait(2)
        assert shown.shown[0].results == ["accepted", "error"]


@async_test
async def test_a_lock_moved_by_somebody_else_right_after_the_command_is_not_its_success() -> None:
    async with panels("unlocked") as shown:
        await shown.shown[0].press("lock")
        await shown.wait(3)
        shown.h.ha.set_state(LOCK, "locked", "ctx-somebody")
        await shown.wait(6)
        assert shown.shown[0].results == ["accepted"]
        await shown.wait(2)
        assert shown.shown[0].results == ["accepted", "error"]


@async_test
async def test_a_new_subscription_is_no_report_of_an_arrival() -> None:
    """A lock asked for the state it already reports stays silent. Reading it again proves nothing."""
    async with panels() as shown:
        await shown.shown[0].press("unlock")
        await shown.wait(int(HOUSE_WAIT))
        await shown.shown[0].press("lock", "back")
        await shown.wait(7)
        shown.h.ha.push_raw_event({"a": {LOCK: {"s": "locked", "a": {}, "c": "ctx-older"}}})
        await shown.wait(4)
        assert shown.shown[0].results == ["accepted", "error", "accepted", "error"]
