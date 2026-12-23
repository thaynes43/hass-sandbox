"""Health card actions. Made-up reports; the only relay here is a fake."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from panel_gateway import health_actions as ha
from panel_gateway.checker_rows import PUBLISHER

NOW = datetime(2031, 12, 15, 9, 30, 20, tzinfo=ZoneInfo("America/New_York"))
RELAY = ("script", "health_check_relay", None)


def wall(seconds: float = 0) -> str:
    return (NOW + timedelta(seconds=seconds)).replace(tzinfo=None).isoformat(timespec="seconds")


def checker(**changes: Any) -> dict[str, Any]:
    return {"status": "ok", "last_check": wall(-60), "muted": False, "muted_until": None, "alert_history": [], **changes}


class House:
    """A stand-in for the shared context, over a live cache."""

    def __init__(self) -> None:
        self.live = True
        self.now = NOW.timestamp()
        self.states = {PUBLISHER: "warning", ha.HEARTBEAT: wall(-30).replace("T", " ")}
        self.checkers: dict[str, Any] = {
            "printer": checker(status="warning", alert_history=[{"timestamp": wall(-900), "check": "Ping"}]),
            "cloud": checker(), "private_thing": checker(alert_history=[{"timestamp": wall(-5)}]),
        }
        self.calls: list[tuple[Any, ...]] = []
        self.relay: Callable[[], None] = lambda: None
        self.fail = ""

    @property
    def attributes(self) -> dict[str, dict[str, Any]]:
        return {PUBLISHER: {"checkers": self.checkers}}

    def valid(self) -> bool:
        return self.live

    async def call(
        self, domain: str, service: str, target: str | None, data: dict[str, Any], *, response: bool = False
    ) -> dict[str, Any]:
        assert not response
        self.calls.append((domain, service, target, data["command"], json.loads(data["payload"])))
        if self.fail:
            raise ValueError(self.fail)
        self.relay()
        return {"context": {"id": "never proof"}}

    def set(self, name: str, **changes: Any) -> Callable[[], None]:
        return lambda: self.checkers.update({name: {**self.checkers[name], **changes}})

    def run(self, op: str, **params: Any) -> dict[str, Any]:
        return asyncio.run(ha.handle(self, {"op": op, **params}))

    def refused(self, code: str, op: str, **params: Any) -> None:
        with pytest.raises(ValueError, match=f"^{code}$"):
            self.run(op, **params)


@pytest.fixture(autouse=True)
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ha, "CHECKS", 2)
    monkeypatch.setattr(ha, "CHECK_SECONDS", 0)


def test_reading_calls_nothing_and_names_no_checker() -> None:
    house = House()
    assert house.run("read") == {"actions": ["recheck", "clear", "mute", "unmute"]}
    assert house.calls == []
    assert ha.SERVICES == {("script", "health_check_relay")} and not ha.TARGETS
    assert ha.FIELDS == {"sensor.health_check_status": {"checkers"}}


@pytest.mark.parametrize("body", [
    {}, {"op": None}, {"op": []}, {"op": "start_repair", "checker": "Printer"}, {"op": "force_recheck"},
    {"op": "recheck", "checker": "Printer"}, {"op": "clear", "checker": "Printer"}, {"op": "read", "all": True},
    {"op": "mute", "checker": "Printer"}, {"op": "mute", "checker": "Printer", "days": 2},
    {"op": "mute", "checker": "Printer", "days": True}, {"op": "mute", "checker": "Printer", "days": 1.0},
    {"op": "mute", "checker": "Printer", "days": None}, {"op": "mute", "checker": "printer", "days": 1},
    {"op": "mute", "checker": "private_thing", "days": 1}, {"op": "mute", "checker": ["Printer"], "days": 1},
    {"op": "unmute", "checker": "Printer", "days": 1}, {"op": "unmute", "checker": "*"},
])
def test_only_the_fixed_requests_are_accepted(body: dict[str, Any]) -> None:
    house = House()
    with pytest.raises(ValueError, match="^rejected$"):
        asyncio.run(ha.handle(house, body))
    assert house.calls == []


@pytest.mark.parametrize("days, span", [(1, 86_400), (7, 604_800), (0, None)])
def test_a_mute_is_sent_once_and_confirmed_by_the_published_end(days: int, span: int | None) -> None:
    house = House()
    house.relay = house.set("printer", muted=True, muted_until=span and wall(span + 1))
    assert house.run("mute", checker="Printer", days=days) == {"confirmed": True}
    sent = {"checker_id": "printer"} | ({"duration_s": span} if span else {})
    assert house.calls == [(*RELAY, "mute_checker", sent)]
    # The second tap of a double tap finds it muted.
    house.refused("conflict", "mute", checker="Printer", days=days)
    assert len(house.calls) == 1


def test_unmute_is_sent_only_for_a_muted_checker() -> None:
    house = House()
    house.refused("conflict", "unmute", checker="Printer")
    assert house.calls == []
    house.set("printer", muted=True)()
    house.relay = house.set("printer", muted=False)
    assert house.run("unmute", checker="Printer") == {"confirmed": True}
    assert house.calls == [(*RELAY, "unmute_checker", {"checker_id": "printer"})]


@pytest.mark.parametrize("change", [{}, {"muted": True, "muted_until": None}, {"muted": True, "muted_until": wall(604_800)}])
def test_an_acknowledgement_without_the_right_publication_confirms_nothing(change: dict[str, Any]) -> None:
    house = House()
    house.relay = house.set("printer", **change)
    house.refused("unconfirmed", "mute", checker="Printer", days=1)
    assert len(house.calls) == 1


def test_a_new_round_is_confirmed_by_a_check_made_after_the_request() -> None:
    house = House()
    house.relay = house.set("cloud", last_check=wall(-1))
    house.refused("unconfirmed", "recheck")
    house.relay = house.set("cloud", last_check=wall())
    assert house.run("recheck") == {"confirmed": True, "asked": wall()}
    assert house.calls == [(*RELAY, "force_recheck", {})] * 2


def test_clearing_needs_a_listed_alert_and_keeps_one_that_arrives_meanwhile() -> None:
    house = House()
    house.refused("unconfirmed", "clear")
    house.relay = house.set("printer", alert_history=[{"timestamp": wall(1), "check": "Ping"}])
    assert house.run("clear") == {"confirmed": True}
    assert house.calls == [(*RELAY, "clear_alert_history", {})] * 2
    house.set("printer", alert_history=[])()
    # An alert of a checker the panel does not list is no reason to offer the button.
    house.refused("conflict", "clear")
    assert len(house.calls) == 2


@pytest.mark.parametrize("fault", [
    lambda house: setattr(house, "live", False),
    lambda house: house.states.pop(PUBLISHER),
    lambda house: house.states.update({PUBLISHER: "unavailable"}),
    lambda house: house.states.pop(ha.HEARTBEAT),
    lambda house: house.states.update({ha.HEARTBEAT: "unknown"}),
    lambda house: house.states.update({ha.HEARTBEAT: wall(-181)}),
    lambda house: house.states.update({ha.HEARTBEAT: wall(181)}),
    lambda house: setattr(house, "checkers", None),
    lambda house: setattr(house, "checkers", {"private_thing": checker()}),
])
@pytest.mark.parametrize("op", ["read", "recheck", "clear", "mute"])
def test_nothing_is_sent_without_a_live_controller(fault: Callable[[House], Any], op: str) -> None:
    house = House()
    fault(house)
    house.refused("unavailable", op, **({"checker": "Printer", "days": 1} if op == "mute" else {}))
    assert house.calls == []


def test_a_checker_must_be_in_the_published_list_with_a_mute_state() -> None:
    house = House()
    house.refused("unavailable", "mute", checker="Spa", days=1)
    house.set("printer", muted="false")()
    house.refused("unavailable", "mute", checker="Printer", days=1)
    assert house.calls == []


def test_a_lost_session_or_a_failed_call_is_never_sent_again() -> None:
    house = House()
    house.relay = lambda: setattr(house, "live", False)
    house.refused("unconfirmed", "recheck")
    assert len(house.calls) == 1
    for raised, code in (("rejected", "rejected"), ("unavailable", "unconfirmed"), ("unconfirmed", "unconfirmed")):
        house = House()
        house.fail = raised
        house.refused(code, "recheck")
        assert len(house.calls) == 1
