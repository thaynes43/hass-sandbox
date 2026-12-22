"""The isolated kitchen timer adapter (OP1411). Made-up data; nothing is sent anywhere."""

from __future__ import annotations

import ast
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from panel_gateway import timer_commands as tc
from panel_gateway.policy import LAST_CHANGED_MARKER, PolicyError
from tests import timer_relay as proof

NOW = 1_900_000_000.0
ALL = tc.ACTION_IDS
PACKAGE = Path(tc.__file__).parent
CARD = PACKAGE.parents[2] / "home-assistant/cards/unifi-connect/kitchen-timer/kitchen-timer-card.js"


def clock(seconds: float) -> str:
    return datetime.fromtimestamp(NOW + seconds, UTC).isoformat()


class House:
    """HA's scoped cache for the three slots, all idle until changed."""

    def __init__(self) -> None:
        self.states: dict[str, Any] = {}
        self.attributes: dict[str, dict[str, Any]] = {}
        for slot in tc.SLOTS:
            self.idle(slot)

    def set(self, slot: int, state: Any, ring: Any = "off", since: Any = None, **attrs: Any) -> House:
        timer, indicator = tc.entities(slot)
        self.states |= {timer: state, indicator: ring}
        self.attributes |= {timer: attrs, indicator: {} if since is None else {LAST_CHANGED_MARKER: since}}
        return self

    def idle(self, slot: int) -> House:
        return self.set(slot, "idle", duration="0:00:00")

    def active(self, slot: int, total: str = "0:05:00", left: float = 200, ring: str = "off") -> House:
        return self.set(slot, "active", ring, duration=total, finishes_at=clock(left), remaining=total)

    def paused(self, slot: int, total: str = "0:05:00", left: str = "0:03:20") -> House:
        return self.set(slot, "paused", duration=total, remaining=left)

    def ringing(self, slot: int, since: Any = 1_899_999_990) -> House:
        return self.set(slot, "idle", "on", since, duration="0:00:00")


def commands(house: House) -> tc.TimerCommands:
    made = tc.TimerCommands()
    made.update(house.states, house.attributes)
    return made


def begin(timers: tc.TimerCommands, action: str, now: float = NOW, grants: frozenset[str] = ALL) -> tc.Ticket:
    return timers.begin(grants, action, {"episode": timers.episode(int(action[5]))}, now)


def observe(timers: tc.TimerCommands, ticket: tc.Ticket, house: House, *, correlated: Any = True, now: float = NOW) -> bool:
    return timers.observe(ticket, house.states, house.attributes, correlated=correlated, now=now)


def test_calls_are_exactly_the_cards_and_the_offline_proofs() -> None:
    assert ALL == proof.ACTION_IDS
    for slot in tc.SLOTS:
        for command in tc.COMMANDS:
            assert tc.TimerCall(slot, command).service_data() == proof.relay_call(command, slot)
    assert tc.TimerCall(2, "add").service_data() == {"command": "add", "payload": '{"slot":2,"seconds":60}'}
    assert tc.TimerCall(3, "stop").service_data() == {"command": "stop", "payload": '{"slot":3}'}
    source = CARD.read_text()
    for call in ('_callRelay("add", { slot, seconds: 60 })', '_callRelay("cancel", { slot })', '_callRelay("stop", { slot })'):
        assert call in source


@pytest.mark.parametrize("slot, command", [
    (0, "add"), (4, "add"), (-1, "stop"), (True, "add"), ("1", "add"), (1.0, "add"), (None, "add"),
    (1, "start"), (1, "cancel_all"), (1, "stop_all"), (1, "reset"), (1, "ADD"), (1, ""), (1, None),
])
def test_no_other_call_can_be_built(slot: Any, command: Any) -> None:
    with pytest.raises(PolicyError, match="timer_call"):
        tc.TimerCall(slot, command)


@pytest.mark.parametrize("setup, allowed", [
    ("active", {"add", "cancel"}), ("paused", {"add", "cancel"}), ("ringing", {"stop"}), ("idle", set()),
])
@pytest.mark.parametrize("slot", tc.SLOTS)
def test_each_state_permits_only_its_own_commands(slot: int, setup: str, allowed: set[str]) -> None:
    house = House()
    getattr(house, setup)(slot)
    for command in tc.COMMANDS:
        timers = commands(house)
        assert (command in timers.offered(ALL, slot, NOW)) is (command in allowed)
        if command not in allowed:
            with pytest.raises(PolicyError, match="target_ineligible"):
                begin(timers, f"timer{slot}.{command}")
            continue
        ticket = begin(timers, f"timer{slot}.{command}")
        assert timers.release(ticket, NOW, grants=frozenset({f"timer{slot}.{command}"})) == tc.TimerCall(slot, command)
        assert all(not timers.offered(ALL, other, NOW) for other in tc.SLOTS)


def test_nothing_is_granted_by_default_and_a_grant_is_exact() -> None:
    timers = commands(House().active(1).active(2))
    for grants in (frozenset(), frozenset({"timer2.add", "timer1.cancel", "timer1.*", "timer1", "TIMER1.add"})):
        with pytest.raises(PolicyError, match="action_not_allowed"):
            begin(timers, "timer1.add", grants=grants)
    assert timers.offered(frozenset(), 1, NOW) == ()
    assert timers.offered(frozenset({"timer1.cancel", "timer2.add"}), 1, NOW) == ("cancel",)
    # Even a wrongly granted unknown action resolves to nothing.
    for action in ("timer4.add", "timer1.start", "timer1.cancel_all", "script.kitchen_timer_relay", "", None, 1, ["timer1.add"]):
        with pytest.raises(PolicyError, match="action_not_allowed"):
            timers.begin(ALL | {"timer4.add", "timer1.start"}, action, {"episode": timers.episode(1)}, NOW)


@pytest.mark.parametrize("grants", [
    frozenset(), frozenset({"timer2.add", "timer1.cancel", "timer1.*", "TIMER1.add"}), "timer1.add_all", None,
])
def test_release_requires_the_current_grant_for_this_slot_and_command(grants: Any) -> None:
    timers = commands(House().active(1))
    assert "add" not in timers.offered(grants, 1, NOW)
    with pytest.raises(PolicyError, match="action_not_allowed"):
        begin(timers, "timer1.add", grants=grants)
    ticket = begin(timers, "timer1.add")
    with pytest.raises(PolicyError, match="action_not_allowed"):
        timers.release(ticket, NOW, grants=grants)
    assert timers.offered(ALL, 1, NOW) == ("add", "cancel")
    with pytest.raises(PolicyError, match="timer_expired"):
        timers.release(ticket, NOW, grants=ALL)


def test_only_one_release_and_only_post_release_observations_can_confirm() -> None:
    timers = commands(House().active(1))
    ticket = begin(timers, "timer1.cancel")
    assert not observe(timers, ticket, House())
    assert timers.release(ticket, NOW + 1, grants=ALL) == tc.TimerCall(1, "cancel")
    assert not observe(timers, ticket, House(), now=NOW + 0.5)  # earlier event delivered late
    with pytest.raises(PolicyError, match="timer_released"):
        timers.release(ticket, NOW + 2, grants=ALL)
    with pytest.raises(PolicyError, match="target_pending"):
        begin(timers, "timer1.add", NOW + 2)
    assert observe(timers, ticket, House(), now=NOW + 1 + tc.CONFIRM_TIMEOUT - 0.001)


@pytest.mark.parametrize("delay", [0.0, tc.DEADLINE - 1])
@pytest.mark.parametrize("late", [0.0, 0.001])
def test_confirmation_expires_at_the_earlier_of_both_deadlines(delay: float, late: float) -> None:
    timers = commands(House().ringing(2))
    ticket = begin(timers, "timer2.stop")
    timers.release(ticket, NOW + delay, grants=ALL)
    expiry = min(ticket.deadline, NOW + delay + tc.CONFIRM_TIMEOUT)
    assert timers.offered(ALL, 2, expiry - 0.001) == ()
    assert not observe(timers, ticket, House(), now=expiry + late)
    assert timers.offered(ALL, 2, expiry + late) == ("stop",)
    assert not observe(timers, ticket, House(), now=expiry - 0.001)  # expiry is final


def test_arguments_are_one_well_formed_episode_and_nothing_else() -> None:
    timers = commands(House().active(1))
    episode = timers.episode(1)
    assert episode is not None
    cases: list[tuple[object, str]] = [
        (None, "args_shape"), ([], "args_shape"), ({}, "args_shape"), ("x", "args_shape"),
        ({"episode": episode, "seconds": 600}, "args_shape"), ({"episode": episode, "slot": 2}, "args_shape"),
        ({"seconds": 60}, "args_shape"), ({"episode": None}, "args_type"), ({"episode": 1}, "args_type"),
        ({"episode": ""}, "args_type"), ({"episode": episode + "0"}, "args_type"), ({"episode": episode + "\n"}, "args_type"),
        ({"episode": episode.upper() + " "}, "args_type"), ({"episode": "0" * 32}, "timer_stale"),
    ]
    for args, reason in cases:
        with pytest.raises(PolicyError, match=reason):
            timers.begin(ALL, "timer1.add", args, NOW)
    assert timers.offered(ALL, 1, NOW) == ("add", "cancel")  # a refusal reserves nothing


@pytest.mark.parametrize("change", [
    lambda h: h.active(1, left=260), lambda h: h.active(1, "0:06:00"), lambda h: h.paused(1),
    lambda h: h.ringing(1), lambda h: h.idle(1), lambda h: h.set(1, "unavailable"), lambda h: h.set(1, None),
])
def test_a_transition_after_the_tap_was_drawn_refuses_it(change: Any) -> None:
    house = House().active(1)
    timers = commands(house)
    drawn = {"episode": timers.episode(1)}
    held = timers.begin(ALL, "timer1.add", drawn, NOW)
    change(house)
    timers.update(house.states, house.attributes)
    with pytest.raises(PolicyError, match="timer_stale|target_unavailable"):
        timers.release(held, NOW, grants=ALL)  # it changed while the command was queued
    with pytest.raises(PolicyError, match="timer_stale|target_unavailable"):
        timers.begin(ALL, "timer1.add", drawn, NOW)


def test_an_old_stop_never_reaches_the_slots_next_ring() -> None:
    house = House().ringing(2, since=1_899_999_000)
    timers = commands(house)
    old = {"episode": timers.episode(2)}
    house.ringing(2, since=1_899_999_900)
    timers.update(house.states, house.attributes)
    with pytest.raises(PolicyError, match="timer_stale"):
        timers.begin(ALL, "timer2.stop", old, NOW)
    assert timers.offered(ALL, 2, NOW) == ("stop",)


def test_an_unrelated_change_keeps_the_episode() -> None:
    house = House().active(1)
    timers = commands(house)
    before = timers.episode(1)
    house.active(1, ring="on").ringing(2).paused(3)
    timers.update(house.states, house.attributes)
    assert timers.episode(1) == before
    assert len({timers.episode(slot) for slot in tc.SLOTS}) == 3
    # The same reading in two slots is still two different runs.
    same = commands(House().active(1).active(2))
    assert same.episode(1) != same.episode(2)


def test_a_running_timer_outranks_a_ring_left_on() -> None:
    timers = commands(House().active(1, ring="on"))
    assert timers.offered(ALL, 1, NOW) == ("add", "cancel")
    with pytest.raises(PolicyError, match="target_ineligible"):
        begin(timers, "timer1.stop")


@pytest.mark.parametrize("state, ring, attrs", [
    ("active", "off", {}), ("active", "off", {"duration": "0:05:00"}), ("active", "off", {"finishes_at": clock(200)}),
    ("active", "off", {"duration": 300, "finishes_at": clock(200)}),
    ("active", "off", {"duration": "0:05:00", "finishes_at": "soon"}),
    ("active", "off", {"duration": "0:05:00", "finishes_at": "2030-03-17T17:49:00"}),
    ("active", "off", {"duration": "0:05:00", "finishes_at": "2030-13-40T17:49:00+00:00"}),
    ("active", "off", {"duration": "0:05:00", "finishes_at": NOW + 200}),
    ("active", "off", {"duration": "0:75:00", "finishes_at": clock(200)}),
    ("active", "off", {"duration": "999:00:00", "finishes_at": clock(200)}),
    ("active", "unavailable", {"duration": "0:05:00", "finishes_at": clock(200)}),
    ("active", None, {"duration": "0:05:00", "finishes_at": clock(200)}),
    ("paused", "off", {"duration": "0:05:00"}), ("paused", "off", {"duration": "0:05:00", "remaining": "-0:01:00"}),
    ("paused", "off", {"duration": "0:05:00", "remaining": "0:06:00"}),
    ("paused", "off", {"duration": "0:05:00", "remaining": "0:00:00"}),
    ("paused", "off", {"duration": "0:05:00", "remaining": True}),
    ("idle", "on", {}), ("idle", "unknown", {}), ("unavailable", "on", {}), ("unknown", "off", {}),
    ("Active", "off", {}), ("", "", {}), (None, None, {}), (3, "off", {}),
])
def test_missing_or_malformed_readings_offer_nothing(state: Any, ring: Any, attrs: dict[str, Any]) -> None:
    timers = commands(House().active(2).set(1, state, ring, **attrs))
    assert timers.episode(1) is None and timers.offered(ALL, 1, NOW) == ()
    for command in tc.COMMANDS:
        with pytest.raises(PolicyError, match="target_unavailable"):
            timers.begin(ALL, f"timer1.{command}", {"episode": "0" * 32}, NOW)
    assert timers.offered(ALL, 2, NOW) == ("add", "cancel")  # one bad slot does not disable another


@pytest.mark.parametrize("since", [None, True, "1899999990", 1_899_999_990_000, float("nan")])
def test_a_ring_with_no_usable_start_cannot_be_stopped(since: Any) -> None:
    assert commands(House().ringing(1, since)).offered(ALL, 1, NOW) == ()


def test_a_timer_past_its_end_is_not_extended_or_cancelled() -> None:
    timers = commands(House().active(1, left=10))
    ticket = begin(timers, "timer1.add", NOW + 9)
    with pytest.raises(PolicyError, match="target_ineligible"):
        timers.release(ticket, NOW + 10, grants=ALL)
    assert timers.offered(ALL, 1, NOW + 9) == ("add", "cancel")  # the refusal freed the slot
    assert timers.offered(ALL, 1, NOW + 10) == ()
    # An end further off than the timer is long is not a reading to act on.
    assert commands(House().active(1, "0:05:00", left=400)).offered(ALL, 1, NOW) == ()


def test_add_stays_inside_the_relays_twelve_hours() -> None:
    assert commands(House().paused(1, "12:00:00", "11:59:00")).offered(ALL, 1, NOW) == ("add", "cancel")
    full = commands(House().paused(1, "12:00:00", "11:59:01").active(2, "12:00:00", left=43_141).active(3, "12:30:00", left=60))
    assert full.offered(ALL, 1, NOW) == full.offered(ALL, 2, NOW) == ("cancel",)
    assert full.offered(ALL, 3, NOW) == ("add", "cancel")  # long in total, little left
    with pytest.raises(PolicyError, match="target_ineligible"):
        begin(full, "timer1.add")


def test_one_command_at_a_time_in_a_slot_and_slots_are_independent() -> None:
    house = House().active(1).ringing(2).ringing(3)
    timers = commands(house)
    first = begin(timers, "timer1.add")
    for action in ("timer1.add", "timer1.cancel"):  # a double tap, or a second display
        with pytest.raises(PolicyError, match="target_pending"):
            begin(timers, action)
    second = begin(timers, "timer2.stop")
    timers.release(second, NOW, grants=ALL)
    house.idle(2)
    assert observe(timers, second, house)
    timers.update(house.states, house.attributes)
    assert timers.offered(ALL, 3, NOW) == ("stop",)  # stopping one ring leaves the other
    assert timers.release(first, NOW, grants=ALL) == tc.TimerCall(1, "add")


def test_a_ticket_expires_and_never_acts_on_or_frees_a_newer_one() -> None:
    house = House().active(1)
    timers = commands(house)
    old = begin(timers, "timer1.cancel")
    assert timers.offered(ALL, 1, NOW + tc.DEADLINE - 0.001) == ()
    new = begin(timers, "timer1.cancel", NOW + tc.DEADLINE)
    with pytest.raises(PolicyError, match="timer_expired"):
        timers.release(old, NOW + tc.DEADLINE, grants=ALL)
    timers.finish(old)
    timers.release(new, NOW + tc.DEADLINE, grants=ALL)
    house.idle(1)
    assert not observe(timers, old, house, now=NOW + tc.DEADLINE)
    assert observe(timers, new, house, now=NOW + tc.DEADLINE)
    assert not observe(timers, new, house, now=NOW + tc.DEADLINE)  # confirmed once
    lone = commands(House().active(1))
    late = begin(lone, "timer1.add")
    with pytest.raises(PolicyError, match="timer_expired"):
        lone.release(late, NOW + tc.DEADLINE, grants=ALL)


def test_a_disconnect_forgets_readings_and_commands() -> None:
    house = House().active(1)
    timers = commands(house)
    episode, ticket = timers.episode(1), begin(timers, "timer1.cancel")
    timers.disconnect()
    assert timers.offered(ALL, 1, NOW) == () and timers.episode(1) is None
    with pytest.raises(PolicyError, match="timer_expired"):
        timers.release(ticket, NOW, grants=ALL)
    with pytest.raises(PolicyError, match="target_unavailable"):
        timers.begin(ALL, "timer1.cancel", {"episode": episode}, NOW)
    house.idle(1)
    timers.update(house.states, house.attributes)
    assert not observe(timers, ticket, house)


def test_add_confirms_on_the_moved_end_and_the_new_length() -> None:
    timers = commands(House().active(1))
    ticket = begin(timers, "timer1.add")
    timers.release(ticket, NOW, grants=ALL)
    assert not observe(timers, ticket, House().active(1))  # not changed yet
    assert not observe(timers, ticket, House().active(1, "0:06:00", left=360))  # restarted, end not yet moved back
    assert not observe(timers, ticket, House().active(1, "0:07:00", left=320))  # two minutes: not this command alone
    assert not observe(timers, ticket, House().idle(1))
    assert not observe(timers, ticket, House().ringing(1))
    assert not observe(timers, ticket, House().set(1, "unavailable"))
    assert not observe(timers, ticket, House().active(1, "0:06:00", left=266))
    assert not observe(timers, ticket, House().set(1, "active", finishes_at=clock(260)))  # one event's delta
    assert observe(timers, ticket, House().active(1, "0:06:00", left=260.6))


def test_add_to_a_paused_timer_confirms_only_once_paused_again() -> None:
    timers = commands(House().paused(1))
    ticket = begin(timers, "timer1.add")
    timers.release(ticket, NOW, grants=ALL)
    assert not observe(timers, ticket, House().active(1, "0:06:00", left=260))
    assert observe(timers, ticket, House().paused(1, "0:06:00", "0:04:19"))


@pytest.mark.parametrize("setup, action", [("active", "timer1.cancel"), ("paused", "timer1.cancel"), ("ringing", "timer1.stop")])
def test_cancel_and_stop_confirm_only_on_idle_and_silent_for_this_call(setup: str, action: str) -> None:
    house = House()
    getattr(house, setup)(1)
    timers = commands(house)
    ticket = begin(timers, action)
    timers.release(ticket, NOW, grants=ALL)
    assert not observe(timers, ticket, house)
    assert not observe(timers, ticket, House().ringing(1))
    # The same result from another screen, voice or a natural finish proves nothing about this call.
    for uncorrelated in (False, None, "yes", 1):
        assert not observe(timers, ticket, House(), correlated=uncorrelated)
    assert timers.offered(ALL, 1, NOW) == ()
    assert observe(timers, ticket, House())


def test_the_service_data_is_flat_strings_with_no_target_or_name() -> None:
    timers = commands(House().active(1))
    data = timers.release(begin(timers, "timer1.add"), NOW, grants=ALL).service_data()
    assert set(data) == {"command", "payload"} and all(type(value) is str for value in data.values())
    assert json.loads(data["payload"]) == {"slot": 1, "seconds": 60}


def test_the_adapter_is_not_wired_and_can_send_nothing() -> None:
    """Fails when it is hooked up: add the grant, dispatch and wire tests with that change."""
    for path in PACKAGE.glob("*.py"):
        if path.name != "timer_commands.py":
            assert "timer_commands" not in path.read_text() and "kitchen_timer_relay" not in path.read_text(), path.name
    tree = ast.parse(Path(tc.__file__).read_text())
    imported = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    imported |= {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert imported == {"__future__", "hashlib", "json", "re", "collections.abc", "dataclasses", "datetime", "typing", "panel_gateway.policy"}
    assert not any(isinstance(n, (ast.AsyncFunctionDef, ast.Await)) for n in ast.walk(tree))
