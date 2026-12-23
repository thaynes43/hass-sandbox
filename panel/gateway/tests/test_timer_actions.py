"""Kitchen timer card actions (OP1418). Made-up data; the only relay here is a fake."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from panel_gateway import timer_actions as ta
from panel_gateway.policy import LAST_CHANGED_MARKER
from tests import timer_relay as proof

NOW = 1_900_000_000.0
CARD = Path(ta.__file__).parents[3] / "home-assistant/cards/unifi-connect/kitchen-timer/kitchen-timer-card.js"
BAD_TOKEN = "0" * 32


def ids(slot: int) -> tuple[str, str]:
    return f"timer.kitchen_timer_{slot}", f"input_boolean.kitchen_timer_{slot}_ringing"


def at(seconds: float) -> str:
    return datetime.fromtimestamp(NOW + seconds, UTC).isoformat()


class House:
    """A stand-in for the shared context, over a live cache."""

    def __init__(self) -> None:
        self.states: dict[str, str] = {}
        self.attributes: dict[str, dict[str, Any]] = {}
        self.entities: frozenset[str] = frozenset(eid for slot in ta.SLOTS for eid in ids(slot))
        self.now = NOW
        self.live = True
        self.calls: list[tuple[Any, ...]] = []
        self.relay: Callable[[str, int], None] = lambda command, slot: None
        for slot in ta.SLOTS:
            self.idle(slot)

    def valid(self) -> bool:
        return self.live

    async def call(
        self, domain: str, service: str, target: str | None, data: dict[str, Any], *, response: bool = False
    ) -> dict[str, Any]:
        self.calls.append((domain, service, target, data))
        self.relay(data["command"], json.loads(data["payload"])["slot"])
        return {"context": {"id": "ctx"}, "response": None}

    def set(self, slot: int, state: str, ring: str = "off", since: Any = None, **attrs: Any) -> None:
        timer, indicator = ids(slot)
        self.states |= {timer: state, indicator: ring}
        self.attributes |= {timer: attrs, indicator: {} if since is None else {LAST_CHANGED_MARKER: since}}

    def idle(self, slot: int) -> None:
        self.set(slot, "idle", duration="0:05:00")

    def active(self, slot: int, total: str = "0:05:00", left: float = 200, ring: str = "off") -> None:
        self.set(slot, "active", ring, duration=total, finishes_at=at(left), remaining=total)

    def paused(self, slot: int, total: str = "0:05:00", left: str = "0:03:20") -> None:
        self.set(slot, "paused", duration=total, remaining=left)

    def ringing(self, slot: int, since: Any = 1_899_999_990) -> None:
        self.set(slot, "idle", "on", since, duration="0:05:00")


def run(house: House, body: Any) -> dict[str, Any]:
    return asyncio.run(ta.handle(house, body))


def slot_of(house: House, slot: int) -> dict[str, Any]:
    found: dict[str, Any] = run(house, {"op": "read"})["slots"][slot - 1]
    return found


def tap(house: House, op: str, slot: int) -> dict[str, Any]:
    return run(house, {"op": op, "slot": slot, "episode": slot_of(house, slot)["episode"]})


def refused(house: House, body: Any, code: str) -> None:
    with pytest.raises(ValueError) as caught:
        run(house, body)
    assert caught.value.args == (code,)


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    slept: list[float] = []

    async def sleep(seconds: float) -> None:
        slept.append(seconds)

    monkeypatch.setattr(asyncio, "sleep", sleep)
    return slept


def test_the_calls_are_exactly_the_deployed_cards() -> None:
    for slot in ta.SLOTS:
        for command in ("add", "cancel", "stop"):
            assert ta._service_data(command, slot) == proof.relay_call(command, slot)
    source = CARD.read_text()
    for call in ('_callRelay("add", { slot, seconds: 60 })', '_callRelay("cancel", { slot })', '_callRelay("stop", { slot })'):
        assert call in source
    assert ta.SERVICES == {("script", "kitchen_timer_relay")} and ta.TARGETS == frozenset()


def test_read_offers_only_what_each_state_allows_and_sends_nothing() -> None:
    house = House()
    house.active(1)
    house.ringing(3)
    reply = run(house, {"op": "read"})
    assert [(s["slot"], s["state"], s["actions"]) for s in reply["slots"]] == [
        (1, "active", ["add", "cancel"]), (2, "idle", []), (3, "ringing", ["stop"])]
    house.paused(2)
    assert slot_of(house, 2)["actions"] == ["add", "cancel"]
    assert house.calls == []
    assert "kitchen_timer" not in json.dumps(reply)  # no entity id reaches the browser


@pytest.mark.parametrize("body", [
    None, [], "read", {}, {"op": None}, {"op": ["read"]}, {"op": "read", "slot": 1}, {"op": "start"},
    {"op": "cancel_all", "slot": 1, "episode": BAD_TOKEN}, {"op": "add", "slot": 1},
    {"op": "add", "slot": True, "episode": BAD_TOKEN}, {"op": "add", "slot": 1.0, "episode": BAD_TOKEN},
    {"op": "add", "slot": "1", "episode": BAD_TOKEN}, {"op": "add", "slot": 0, "episode": BAD_TOKEN},
    {"op": "add", "slot": 4, "episode": BAD_TOKEN}, {"op": "add", "slot": 1, "episode": None},
    {"op": "add", "slot": 1, "episode": BAD_TOKEN + "\n"}, {"op": "add", "slot": 1, "episode": "A" * 32},
    {"op": "add", "slot": 1, "episode": BAD_TOKEN, "seconds": 9999},
    {"op": "stop", "slot": 1, "episode": BAD_TOKEN, "service": "script.other"},
])
def test_any_other_request_is_rejected(body: Any) -> None:
    house = House()
    house.active(1)
    refused(house, body, "rejected")
    assert house.calls == []


def test_each_action_is_sent_once_and_confirmed_by_state() -> None:
    house = House()
    house.active(1)
    house.relay = lambda command, slot: house.active(1, "0:06:00", 258)  # whole seconds in the relay
    reply = tap(house, "add", 1)
    assert reply["confirmed"] is True and reply["slots"][0]["actions"] == ["add", "cancel"]
    house.paused(2)
    house.relay = lambda command, slot: house.paused(2, "0:06:00", "0:04:20")
    assert tap(house, "add", 2)["slots"][1]["state"] == "paused"
    house.relay = lambda command, slot: house.idle(slot)
    assert tap(house, "cancel", 2)["slots"][1]["state"] == "idle"
    house.ringing(3)
    assert tap(house, "stop", 3)["slots"][2]["state"] == "idle"
    assert [(c[3]["command"], c[3]["payload"]) for c in house.calls] == [
        ("add", '{"slot":1,"seconds":60}'), ("add", '{"slot":2,"seconds":60}'),
        ("cancel", '{"slot":2}'), ("stop", '{"slot":3}')]
    assert {c[:3] for c in house.calls} == {("script", "kitchen_timer_relay", None)}


def test_stopping_one_ring_leaves_the_other() -> None:
    house = House()
    house.ringing(1)
    house.ringing(2)
    house.relay = lambda command, slot: house.idle(slot)
    assert [s["state"] for s in tap(house, "stop", 1)["slots"]] == ["idle", "ringing", "idle"]
    assert len(house.calls) == 1


@pytest.mark.parametrize("change", [
    lambda h: h.active(1, "0:06:00", 260),  # another screen's +1 min
    lambda h: h.active(1, "0:05:00", 290),  # restarted
    lambda h: h.paused(1),
    lambda h: h.idle(1),
    lambda h: h.ringing(1),
])
@pytest.mark.parametrize("op", ["add", "cancel"])
def test_a_tap_on_a_run_that_has_changed_is_refused(change: Callable[[House], None], op: str) -> None:
    house = House()
    house.active(1)
    episode = slot_of(house, 1)["episode"]
    change(house)
    refused(house, {"op": op, "slot": 1, "episode": episode}, "conflict")
    assert house.calls == []


def test_a_token_never_moves_to_another_slot_or_command() -> None:
    house = House()
    house.active(1)
    house.active(2)
    house.ringing(3)
    refused(house, {"op": "cancel", "slot": 2, "episode": slot_of(house, 1)["episode"]}, "conflict")
    refused(house, {"op": "stop", "slot": 1, "episode": slot_of(house, 1)["episode"]}, "conflict")
    # On a ringing slot the relay would start a new timer, or treat a cancel as a stop.
    for op in ("add", "cancel"):
        refused(house, {"op": op, "slot": 3, "episode": slot_of(house, 3)["episode"]}, "conflict")
    assert house.calls == []


def test_a_late_stop_never_reaches_the_next_ring_or_a_running_timer() -> None:
    house = House()
    house.ringing(1, 1_899_999_990)
    episode = slot_of(house, 1)["episode"]
    changes: list[Callable[[], None]] = [
        lambda: house.ringing(1, 1_899_999_990.5), lambda: house.ringing(1, 1_899_999_995),
        lambda: house.active(1, ring="on"), lambda: house.idle(1)]
    for change in changes:
        change()
        refused(house, {"op": "stop", "slot": 1, "episode": episode}, "conflict")
    assert house.calls == []


@pytest.mark.parametrize("since", [None, "1899999990", False, -1, 1_899_999_990_000, float("nan")])
def test_stop_needs_a_verified_ring_timestamp(since: object) -> None:
    house = House()
    house.ringing(1)
    house.states["input_text.kitchen_timer_1_name"] = "Pasta"
    episode = slot_of(house, 1)["episode"]
    house.ringing(1, since)
    assert slot_of(house, 1) == {"slot": 1, "state": None, "episode": None, "actions": []}
    refused(house, {"op": "stop", "slot": 1, "episode": episode}, "unavailable")
    assert house.calls == []


def test_a_running_timer_outranks_a_ring_left_on() -> None:
    house = House()
    house.active(1, ring="on")
    assert (slot_of(house, 1)["state"], slot_of(house, 1)["actions"]) == ("active", ["add", "cancel"])


@pytest.mark.parametrize("total, left, actions", [
    ("0:05:00", 0, []), ("0:05:00", -1, []), ("0:05:00", 306, []), ("0:05:00", 304, ["add", "cancel"]),
    ("12:00:00", 43_140, ["add", "cancel"]), ("12:00:00", 43_141, ["cancel"]),
])
def test_time_limits(total: str, left: float, actions: list[str]) -> None:
    house = House()
    house.active(1, total, left)
    assert slot_of(house, 1)["actions"] == actions


@pytest.mark.parametrize("state, ring, attrs", [
    ("unavailable", "off", {}), ("unknown", "on", {}), ("idle", "unavailable", {}), ("active", "off", {}),
    ("active", "off", {"duration": "0:05:00", "finishes_at": "2030-01-01T00:00:00"}),
    ("active", "off", {"duration": "0:05:00", "finishes_at": 1_900_000_100}),
    ("active", "off", {"duration": 300, "finishes_at": "2030-01-01T00:00:00+00:00"}),
    ("active", "off", {"duration": "0:61:00", "finishes_at": "2030-01-01T00:00:00+00:00"}),
    ("active", "off", {"duration": "0:05:00", "finishes_at": "2030-13-01T00:00:00+00:00"}),
    ("paused", "off", {"duration": "0:05:00"}), ("paused", "off", {"duration": "0:05:00", "remaining": "0:06:00"}),
    ("paused", "off", {"duration": "0:05:00", "remaining": "0:00:00"}),
])
def test_an_unusable_reading_offers_nothing_and_takes_nothing(state: str, ring: str, attrs: dict[str, Any]) -> None:
    house = House()
    house.set(1, state, ring, **attrs)
    assert slot_of(house, 1) == {"slot": 1, "state": None, "episode": None, "actions": []}
    refused(house, {"op": "cancel", "slot": 1, "episode": BAD_TOKEN}, "unavailable")
    assert house.calls == []


@pytest.mark.parametrize("missing", ids(1))
def test_a_slot_that_is_not_fully_mapped_is_unavailable(missing: str) -> None:
    house = House()
    house.active(1)
    episode = slot_of(house, 1)["episode"]
    house.entities -= {missing}
    assert slot_of(house, 1)["state"] is None
    refused(house, {"op": "add", "slot": 1, "episode": episode}, "unavailable")
    assert house.calls == []


def test_an_invalid_context_reads_and_sends_nothing() -> None:
    house = House()
    house.active(1)
    episode = slot_of(house, 1)["episode"]
    house.live = False
    refused(house, {"op": "read"}, "unavailable")
    refused(house, {"op": "add", "slot": 1, "episode": episode}, "unavailable")
    assert house.calls == []


@pytest.mark.parametrize("after", [
    lambda h: None,  # acknowledged, nothing changed
    lambda h: h.active(1, "0:07:00", 320),  # someone else's change as well
    lambda h: h.active(1, "0:05:00", 260),  # moved but not longer
    lambda h: h.paused(1, "0:06:00", "0:04:20"),
    lambda h: h.idle(1),
    lambda h: h.set(1, "unavailable"),
])
def test_an_acknowledged_add_without_its_result_is_unconfirmed_and_never_resent(
    after: Callable[[House], None], no_waiting: list[float]
) -> None:
    house = House()
    house.active(1)
    house.relay = lambda command, slot: after(house)
    with pytest.raises(ValueError, match="^unconfirmed$"):
        tap(house, "add", 1)
    assert len(house.calls) == 1
    assert len(no_waiting) == ta.CHECKS and sum(no_waiting) <= 3.01


def test_a_result_that_arrives_late_is_confirmed(monkeypatch: pytest.MonkeyPatch) -> None:
    house = House()
    house.ringing(1)
    waits = 0

    async def sleep(seconds: float) -> None:
        nonlocal waits
        waits += 1
        if waits == 4:
            house.idle(1)

    monkeypatch.setattr(asyncio, "sleep", sleep)
    assert tap(house, "stop", 1)["confirmed"] is True
    assert waits == 4 and len(house.calls) == 1


def test_a_connection_lost_after_sending_is_unconfirmed_even_if_the_state_matches() -> None:
    house = House()
    house.ringing(1)

    def relay(command: str, slot: int) -> None:
        house.idle(slot)
        house.live = False

    house.relay = relay
    with pytest.raises(ValueError, match="^unconfirmed$"):
        tap(house, "stop", 1)
    assert len(house.calls) == 1


@pytest.mark.parametrize("raised, code", [
    ("rejected", "rejected"), ("unavailable", "unconfirmed"), ("busy", "unconfirmed"), ("timeout", "unconfirmed"),
    ("secret detail", "unconfirmed"), ("", "unconfirmed"),
])
def test_a_failed_call_never_claims_nothing_happened_and_leaks_nothing(raised: str, code: str) -> None:
    house = House()
    house.active(1)

    def relay(command: str, slot: int) -> None:
        raise ValueError(raised)

    house.relay = relay
    with pytest.raises(ValueError) as caught:
        tap(house, "cancel", 1)
    assert caught.value.args == (code,) and caught.value.__suppress_context__
    assert len(house.calls) == 1
