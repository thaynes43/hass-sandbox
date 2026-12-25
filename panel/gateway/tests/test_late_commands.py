"""A door or lock command that was held up on its way is refused. Synthetic HA and a synthetic display only."""

from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from panel_gateway.config import Limits
from panel_gateway.lan_controls import compile_lan_controls
from tests.harness import async_test, of_type
from tests.test_entry_commands import DOOR, LOCK, entries
from tests.test_garage_stop import harness, private
from tests.test_lan_controls import LanHarness, identities, statuses
from tests.test_room_device_policy import LAMP, grant, results

SESSION_TS = Path(__file__).resolve().parents[2] / "client/src/core/session.ts"
GIVES_UP = 8.0  # livenessTimeoutMs of the client, held by a test below
DOOR_KEY, LOCK_KEY = grant(DOOR, "home")["key"], grant(LOCK, "home")["key"]
COMMANDS = {
    "open": (DOOR_KEY + ".open_door", DOOR, "closed", "open_cover"),
    "close": (DOOR_KEY + ".close_door", DOOR, "open", "close_cover"),
    "stop": (DOOR_KEY + ".stop_door", DOOR, "opening", "stop_cover"),
    "lock": (LOCK_KEY + ".lock", LOCK, "unlocked", "lock"),
    "unlock": (LOCK_KEY + ".unlock", LOCK, "locked", "unlock"),
}


class Wall:
    """A display with its own timers behind a way that takes ``delay`` in each direction and can stand still.

    Nothing is lost on the way and nothing overtakes. The display reads and answers each heartbeat ``busy``
    seconds after it came, and gives up the link when nothing came for 8 s, as the client does. With ``tells``
    its commands say how long ago it read the last one, as they do since that client knows the field.
    """

    def __init__(
        self, h: LanHarness, client: Any, epoch: int, *, delay: float = 0.0, busy: float = 0.0, tells: bool = True,
    ) -> None:
        self.h, self.client, self.epoch, self.delay, self.busy, self.tells = h, client, epoch, delay, busy, tells
        self.read = h.clock.now()
        self.down: list[tuple[float, dict[str, Any]]] = []
        self.up: list[tuple[float, dict[str, Any] | None]] = []
        self.answers: list[tuple[float, dict[str, Any]]] = []
        self.heard = h.clock.now()
        self.lost_at: float | None = None
        self.results: list[tuple[str, str]] = []
        self.stalled: tuple[float, float] = (0.0, 0.0)

    @property
    def now(self) -> float:
        return self.h.clock.now()

    def press(self, name: str, request: str = "") -> None:
        assert self.lost_at is None, "the keys are gone"
        self.up.append((self.now + self.delay, {
            "type": "command", "requestId": request or name, "epoch": self.epoch, "actionId": COMMANDS[name][0], "args": {},
            **({"heard": round(1000 * (self.now - self.read))} if self.tells else {}),
        }))

    def _open(self) -> bool:
        start, end = self.stalled
        return not start - 1e-9 <= self.now < end - 1e-9

    async def until(self, when: float) -> None:
        """Pass time from one event to the next, on the way, at the display or in the gateway."""
        while self.now < when - 1e-9:
            await self.turn()
            due = [when, self.heard + GIVES_UP, self.stalled[1], self.h.clock._sleepers[0][0]]
            due += [queue[0][0] for queue in (self.down, self.up, self.answers) if queue]
            await self.h.clock.advance(min(t for t in due if t > self.now + 1e-9) - self.now)
        await self.turn()

    async def turn(self) -> None:
        """Everything that is due now, until nothing moves any more."""
        while await self._move():
            pass

    async def _move(self) -> bool:
        before = len(self.results), len(self.up), len(self.down), len(self.answers), self.lost_at
        self.down += [(self.now + self.delay, m) for m in self.client.drain()]
        # What the way still held is there in the same moment, before the display's own timer runs.
        while self._open() and self.down and self.down[0][0] <= self.now + 1e-9 and self.lost_at is None:
            message = self.down.pop(0)[1]
            self.heard = self.now
            if message["type"] == "heartbeat":
                self.answers.append((self.now + self.busy, message))
            elif message["type"] == "result":
                self.results.append((message["requestId"], message["status"]))
        if self.lost_at is None and self.now - self.heard >= GIVES_UP - 1e-9:
            self.lost_at = self.now
            self.up.append((self.now + self.delay, None))
        while self.answers and self.answers[0][0] <= self.now + 1e-9:
            message = self.answers.pop(0)[1]
            self.read = self.now
            if self.lost_at is None:
                self.up.append((self.now + self.delay, message))
        while self._open() and self.up and self.up[0][0] <= self.now + 1e-9:
            sent = self.up.pop(0)[1]
            await (self.client.disconnect() if sent is None else self.client.send(sent))
        self.down += [(self.now + self.delay, m) for m in self.client.drain()]
        return before != (len(self.results), len(self.up), len(self.down), len(self.answers), self.lost_at)


async def wall(h: LanHarness, **way: Any) -> Wall:
    client = await h.display(view="home")
    return Wall(h, client, of_type(client.drain(), "snapshot")[-1]["epoch"], **way)


def services(h: LanHarness) -> list[str]:
    return [call["service"] for call in h.ha.service_calls]


def rig(name: str) -> LanHarness:
    _, entity, state, _ = COMMANDS[name]
    h = harness("closed", 50)
    h.ha.states[entity] = state
    return h


def test_the_limit_lies_between_the_heartbeats_and_the_moment_a_display_gives_up() -> None:
    (liveness,) = re.findall(r"^  livenessTimeoutMs: (\d+),$", SESSION_TS.read_text(encoding="utf-8"), re.MULTILINE)
    assert int(liveness) / 1000 == GIVES_UP
    limits = Limits()
    assert limits.heartbeat_interval + 2 <= limits.command_age < GIVES_UP
    assert 2 < limits.press_age <= 3


def test_every_door_and_lock_command_is_timely_and_nothing_else_is() -> None:
    data = entries()
    approved = private() | {"power_grants": [grant(LAMP)]}
    actions = compile_lan_controls(data, identities(), approved, garage_stop=True).policy.actions
    assert {name for name, action in actions.items() if action.timely} == {name for name, *_ in COMMANDS.values()}
    assert any(not action.timely for action in actions.values())


@pytest.mark.parametrize("name", COMMANDS)
@pytest.mark.parametrize("stall", [7.0, 9.5, 11.0, 15.0])
@pytest.mark.parametrize("phase", [0.15, 1.0, 2.5, 4.0, 4.95])
@async_test
async def test_without_the_figure_a_stall_of_seven_seconds_or_more_carries_nothing_out(name: str, stall: float, phase: float) -> None:
    """A display with an older client. Wherever the stall begins between two heartbeats, and whenever Confirm comes in it."""
    for after in (0.1, 1.5, stall / 2, stall - 0.1):
        async with rig(name) as h:
            w = await wall(h, delay=0.05)
            start = 10 + phase
            w.stalled = (start, start + stall)
            await w.until(start + after)
            if w.lost_at is not None:
                continue  # The keys were gone before this Confirm.
            w.press(name)
            await w.until(start + stall + 3)
            assert services(h) == []
            assert w.lost_at is not None or w.results == [(name, "rejected")]


async def sent_after(name: str, stall: float, phase: float, after: float, **way: Any) -> tuple[float | None, Wall]:
    """How long after Confirm the command went to HA, or None. Confirm comes ``after`` seconds into the stall."""
    async with rig(name) as h:
        w = await wall(h, **way)
        start = 10 + phase
        w.stalled = (start, start + stall)
        await w.until(start + after)
        w.press(name)
        pressed = w.now
        while not h.ha.service_calls and w.now < start + stall + 2:
            await w.until(w.now + 0.25)
        assert w.lost_at is None or not h.ha.service_calls, "after Connection lost"
        assert services(h) in ([], [COMMANDS[name][3]])
        return (w.now - pressed if h.ha.service_calls else None), w


@pytest.mark.parametrize("name", COMMANDS)
@pytest.mark.parametrize("tells", [False, True])
@async_test
async def test_no_command_goes_out_late_or_after_connection_lost(name: str, tells: bool) -> None:
    """The rule itself, for stalls of any length that begin anywhere between two heartbeats."""
    lost, ages = 0, []
    for stall in (2.0, 3.2, 4.0, 5.0, 6.5, 7.9, 8.1, 12.0):
        for phase in (0.1, 1.7, 3.3, 4.95):
            for delay in (0.0, 0.7):
                age, w = await sent_after(name, stall, phase, 0.1, delay=delay, tells=tells)
                lost += w.lost_at is not None
                if age is not None:
                    ages.append(age)
    assert lost > 10 and len(ages) > 6  # both happened
    late = 3 if tells and name != "stop" else 7
    assert late - 1.6 < max(ages) < late + 0.25


@pytest.mark.parametrize("name", COMMANDS)
@pytest.mark.parametrize("after", [0.1, 2.0])
@async_test
async def test_a_stall_is_judged_by_the_time_since_confirm(name: str, after: float) -> None:
    """Three seconds of it are the limit, wherever the heartbeats lie. A Stop has 7 s from the last one."""
    for phase in (0.5, 2.0, 3.0):
        for wait, goes in ((1.9, True), (3.1, False), (4.5, False)):
            age, _ = await sent_after(name, after + wait, phase, after)
            if name == "stop":
                goes = phase + after + wait < 7
            assert (age is not None) == goes, (phase, wait)


@pytest.mark.parametrize("name", COMMANDS)
@async_test
async def test_without_the_figure_a_stall_of_three_seconds_shows_only_if_a_heartbeat_waits_in_it(name: str) -> None:
    for phase, goes in ((0.5, True), (3.9, True), (4.9, False)):
        age, w = await sent_after(name, 3, phase, 0.2, tells=False)
        assert (age is not None) == goes and w.lost_at is None
        assert w.results[0] == (name, "accepted" if goes else "rejected")


@pytest.mark.parametrize("name", COMMANDS)
@async_test
async def test_an_honest_press_on_a_slow_display_goes_out_at_any_moment(name: str) -> None:
    """The wall is slow, and a room that is being built keeps it from answering for a while."""
    for delay, busy, tells in ((0.0, 0.0, True), (0.05, 0.4, True), (0.75, 0.0, True), (0.05, 1.8, True), (0.05, 1.8, False)):
        for at in (0.5, 3.0, 4.9, 5.1, 6.4, 6.8, 7.1, 9.95, 11.0, 11.9, 13.3, 26.85):
            async with rig(name) as h:
                w = await wall(h, delay=delay, busy=busy, tells=tells)
                await w.until(at)
                w.press(name)
                await w.until(at + 2)
                assert services(h) == [COMMANDS[name][3]], (delay, busy, at)
                assert w.results[0] == (name, "accepted")


@async_test
async def test_a_display_that_answers_too_late_hears_so_and_its_next_press_goes_out() -> None:
    async with rig("open") as h:
        w = await wall(h, busy=2.6)
        await w.until(12.3)  # The heartbeat of 10 s waits for its answer until 12.6 s.
        w.press("open", "early")
        await w.until(12.5)
        assert w.results == [("early", "rejected")] and services(h) == []
        assert h.gateway.denials["late_command"] == 1
        await w.until(12.7)
        w.press("open", "again")
        await w.until(12.8)
        assert w.results[1:] == [("again", "accepted")] and services(h) == ["open_cover"]


@async_test
async def test_two_quick_commands_go_out_and_neither_does_after_a_stall() -> None:
    h = rig("open")
    h.ha.states[LOCK] = "locked"
    async with h:
        w = await wall(h, delay=0.05)
        await w.until(11)
        w.press("open")
        w.press("unlock")
        await w.until(11.5)
        assert services(h) == ["open_cover", "unlock"]
        h.ha.set_state(DOOR, "opening")
        await w.until(12)
        w.press("stop")
        await w.until(12.5)
        assert services(h) == ["open_cover", "unlock", "stop_cover"]
    h = rig("open")
    h.ha.states[LOCK] = "locked"
    async with h:
        w = await wall(h, delay=0.05)
        w.stalled = (11, 20)
        await w.until(12)
        w.press("open")
        w.press("unlock")
        await w.until(24)
        assert services(h) == [] and h.gateway.denials["late_command"] == 2


@async_test
async def test_the_way_back_of_a_moving_door_is_refused_as_well() -> None:
    async with rig("open") as h:
        w = await wall(h, delay=0.05)
        await w.until(11)
        w.press("open")
        await w.until(11.2)
        h.ha.set_state(DOOR, "opening")
        w.stalled = (11.5, 20)
        await w.until(13)
        w.press("close")
        await w.until(24)
        assert services(h) == ["open_cover"]


@async_test
async def test_an_answer_that_was_held_up_with_the_command_does_not_make_it_young() -> None:
    """The display answered, and that answer stood still on the way with the command behind it."""
    async with rig("open") as h:
        client = await h.display(view="home")
        epoch = of_type(client.drain(), "snapshot")[-1]["epoch"]
        await h.clock.advance(5)
        (beat,) = of_type(client.drain(), "heartbeat")
        await h.clock.advance(7)
        await client.send(beat)
        await client.send({"type": "command", "requestId": "late", "epoch": epoch, "actionId": COMMANDS["open"][0], "args": {}})
        assert results(client.drain())[-1:] == [("late", "rejected")] and services(h) == []


@async_test
async def test_a_command_that_waited_for_another_one_until_the_display_was_gone_is_refused() -> None:
    h = rig("open")
    h.ha.states[LOCK] = "locked"
    async with h:
        client = await h.display(view="home")
        epoch = of_type(client.drain(), "snapshot")[-1]["epoch"]
        await h.clock.advance(5)
        await client.send(of_type(client.drain(), "heartbeat")[0])
        await h.clock.advance(5)  # The display hears nothing more from here on.
        h.ha.hold_acks = True
        for name in ("unlock", "open"):
            await client.send({"type": "command", "requestId": name, "epoch": epoch, "actionId": COMMANDS[name][0], "args": {}})
        assert services(h) == ["unlock"]
        await h.clock.advance(4)
        h.ha.release_acks()
        await h.clock.advance(0)
        assert services(h) == ["unlock"] and h.gateway.denials["late_command_at_dispatch"] == 1


@pytest.mark.parametrize("figure", [-1, -0.5, -30_000, 60_001, 1e300, True, False, "0", [0], {}, 1_200, 9_000])
@async_test
async def test_a_figure_that_cannot_be_true_refuses(figure: object) -> None:
    """1 s after the last frame was sent, when a press without a figure goes out and so does one with a true one."""
    async with rig("open") as h:
        client = await h.display(view="home")
        epoch = of_type(client.drain(), "snapshot")[-1]["epoch"]
        await h.clock.advance(1)
        client.drain()
        order = {"type": "command", "epoch": epoch, "actionId": COMMANDS["open"][0], "args": {}}
        await client.send(order | {"requestId": "odd", "heard": figure})
        assert results(client.drain()) == [("odd", "rejected")] and services(h) == []
        await client.send(order | {"requestId": "true", "heard": 1_000})
        assert results(client.drain()) == [("true", "accepted")] and services(h) == ["open_cover"]


@async_test
async def test_the_gateway_says_that_it_takes_the_figure() -> None:
    """The client sends it to no other: after a rollback an older gateway would refuse every door command with it."""
    async with rig("open") as h:
        assert of_type((await h.display(view="home")).drain(), "snapshot")[-1]["heard"] is True


@async_test
async def test_a_display_cannot_make_its_command_younger_than_the_gateway_knows() -> None:
    async with rig("open") as h:
        client = await h.display(view="home")
        epoch = of_type(client.drain(), "snapshot")[-1]["epoch"]
        await h.clock.advance(7)
        await client.send({
            "type": "command", "requestId": "old", "epoch": epoch, "actionId": COMMANDS["open"][0], "args": {}, "heard": 7_000,
        })
        assert results(client.drain())[-1:] == [("old", "rejected")] and services(h) == []


@pytest.mark.parametrize("second", ["open", "close"])
@async_test
async def test_a_command_that_waits_here_goes_out_only_in_time(second: str) -> None:
    """HA takes its time with the command before it, and the link is fine. Only a Stop does not wait here."""
    for wait, goes in ((2.5, True), (3.5, False)):
        h = rig(second)
        h.ha.states[LOCK] = "locked"
        async with h:
            w = await wall(h)
            await w.until(11)
            h.ha.hold_acks = True
            w.press("unlock")
            w.press(second)
            await w.until(11 + wait)
            assert services(h) == ["unlock"]
            h.ha.release_acks()
            await h.clock.advance(0)
            assert services(h)[1:] == ([COMMANDS[second][3]] if goes else [])


@async_test
async def test_a_stop_that_was_held_up_on_its_way_still_ends_the_motion() -> None:
    """4.9 s after the press. Any other command is refused then. A door that has come to rest gets nothing."""
    for name, state, goes in (
        ("stop", "opening", True), ("stop", "closing", True), ("stop", "open", False), ("stop", "closed", False),
        ("close", "opening", False), ("open", "closing", False),
    ):
        async with rig("stop") as h:
            w = await wall(h, delay=0.05)
            w.stalled = (10.5, 15.9)
            await w.until(11)
            w.press(name)
            await w.until(12)
            h.ha.set_state(DOOR, state)
            await w.until(16.5)
            assert w.lost_at is None and services(h) == [COMMANDS[name][3]] * goes, (name, state)


@async_test
async def test_a_stop_is_refused_once_the_display_may_have_said_that_the_link_is_lost() -> None:
    async with rig("stop") as h:
        client = await h.display(view="home")
        epoch = of_type(client.drain(), "snapshot")[-1]["epoch"]
        order = {"type": "command", "epoch": epoch, "actionId": COMMANDS["stop"][0], "args": {}, "heard": 0}
        await h.clock.advance(7)
        await client.send(order | {"requestId": "old"})
        assert results(client.drain()) == [("old", "rejected")] and services(h) == []


@pytest.mark.parametrize("report", ["open", "closed", "unavailable", "unknown"])
@async_test
async def test_stop_goes_out_once_and_at_once_and_only_while_the_door_reports_motion(report: str) -> None:
    """HA takes 3.5 s with the command before it. Whatever the door does in that time brings no second Stop."""
    for state, goes in ((report, False), ("opening", True), ("closing", True)):
        h = rig("stop")
        h.ha.states[LOCK] = "locked"
        async with h:
            w = await wall(h)
            await w.until(11)
            h.ha.hold_acks = True
            w.press("unlock")
            await w.until(11.5)
            h.ha.set_state(DOOR, state)
            await w.until(12)
            w.press("stop")
            await w.until(12.1)
            assert services(h) == ["unlock"] + ["stop_cover"] * goes, state
            for later in (report, "opening"):
                h.ha.set_state(DOOR, later)
                await w.until(w.now + 1)
            h.ha.release_acks()
            await h.clock.advance(0.5)
            assert services(h) == ["unlock"] + ["stop_cover"] * goes, state


@async_test
async def test_a_new_view_counts_as_read_and_the_timed_heartbeats_change_nothing() -> None:
    for timed in (False, True):
        async with rig("open") as h:
            h.gateway.config = replace(h.gateway.config, time_views=timed)
            client = await h.display(view="home")
            client.drain()
            await h.clock.advance(5)
            (beat,) = of_type(client.drain(), "heartbeat")
            await h.clock.advance(0.4)
            await client.send({"type": "view", "viewId": "home", "requestId": "again"})
            messages = client.drain()
            assert len(of_type(messages, "heartbeat")) == timed
            epoch = of_type(messages, "snapshot")[-1]["epoch"]
            await client.send(beat)  # The answer to the older heartbeat does not count back.
            client.drain()
            await h.clock.advance(6.8)  # The slow display draws the view and has answered nothing else yet.
            client.drain()
            await client.send({"type": "command", "requestId": "first", "epoch": epoch, "actionId": COMMANDS["open"][0], "args": {}})
            assert results(client.drain()) == [("first", "accepted")] and services(h) == ["open_cover"]


@async_test
async def test_any_other_command_goes_out_as_before_after_a_stall() -> None:
    async with LanHarness() as h:
        client = await h.display()
        epoch = of_type(client.drain(), "snapshot")[-1]["epoch"]
        await h.clock.advance(12)
        client.drain()
        await client.send({
            "type": "command", "requestId": "lamp", "epoch": epoch, "actionId": grant(LAMP)["key"] + ".set", "args": {"on": False},
        })
        assert statuses(client) == ["accepted"]
