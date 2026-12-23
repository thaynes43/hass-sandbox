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
from panel_gateway.card_context import CardContext
from panel_gateway.checker_rows import (
    PUBLISHER,
    checker_rows,
    compact_checkers,
    repair_state,
)
from panel_gateway.lan_controls import compile_lan_controls
from panel_gateway.room_power import item_key
from tests.harness import async_test
from tests.test_card_http import Cards
from tests.test_lan_controls import SECOND, approval, identities
from tests.test_room_device_policy import binding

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


@pytest.mark.parametrize("repair", [False, True])
@async_test
async def test_a_wall_opens_health_while_another_ones_recheck_waits(monkeypatch: pytest.MonkeyPatch, repair: bool) -> None:
    monkeypatch.setattr(ha, "CHECKS", 500)
    monkeypatch.setattr(ha, "CHECK_SECONDS", 0.01)
    monkeypatch.setattr(CardContext, "now", NOW.timestamp())
    data, house = binding(), House()
    for entity in (PUBLISHER, ha.HEARTBEAT):
        data["views"]["home"].append({
            "id": item_key("home", entity), "entity": entity, "label": "Fixture", "group": "health", "attributes": [],
        })

    def body(op: str) -> bytes:
        return json.dumps({"name": "health", "body": {"op": op}}).encode()

    async with Cards(result=compile_lan_controls(data, identities(), approval()), health=ha.for_home(repair=repair)) as r:
        r.ha.states |= house.states
        r.ha.attributes |= house.attributes
        _, first = await r.display_epoch()
        _, second = await r.display_epoch(SECOND)
        recheck = asyncio.create_task(r.request(first, raw=body("recheck")))
        async with asyncio.timeout(2):
            while not r.ha.service_calls:
                await asyncio.sleep(0)
        # The house has not reported yet. The other wall gets its keys, but has to wait its turn for a tap.
        opened = await r.request(second, address=SECOND, raw=body("read"))
        assert opened.status_code == 200 and "recheck" in opened.json()["actions"]
        assert ("repairs" in opened.json()) is repair
        assert (await r.request(second, address=SECOND, raw=body("recheck"))).status_code == 429
        assert not recheck.done()
        house.set("cloud", last_check=wall(1))()
        r.ha.push_raw_event({"c": {PUBLISHER: {"+": {"a": house.attributes[PUBLISHER]}}}})
        assert (await recheck).json()["confirmed"] is True
        assert len(r.ha.service_calls) == 1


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


# --- Repairs, behind their own switch ---

LAST = wall(-86_400)


def repairable(**changes: Any) -> dict[str, Any]:
    state = {
        "status": "idle", "detail": "Private text", "auto_repair_enabled": True, "auto_repair_delay_min": 5,
        "auto_repair_delay_bounds": {"min": 1, "max": 60, "step": 1}, "auto_repair_deadline": None,
        "last_repair_attempt": LAST,
    }
    return checker(status="critical", supports_repair=True, repair_state=state | changes)


def plant(**changes: Any) -> House:
    house = House()
    house.checkers["printer"] = repairable(**changes)
    return house


def ask(module: Any, house: House, **body: Any) -> dict[str, Any]:
    reply: dict[str, Any] = asyncio.run(module.handle(house, body))
    return reply


def refused(module: Any, house: House, code: str, **body: Any) -> None:
    calls = len(house.calls)
    with pytest.raises(ValueError, match=f"^{code}$"):
        ask(module, house, **body)
    assert len(house.calls) == calls


REPAIR = {"op": "repair", "checker": "Printer", "last": LAST}
CANCEL = {"op": "cancel", "checker": "Printer"}
AUTO = {"op": "auto", "checker": "Printer", "on": False, "delay": 5, "asked": False}


def test_repairs_exist_only_behind_their_switch() -> None:
    closed, opened = ha.for_home(repair=False), ha.for_home(repair=True)
    assert "repairs" not in ask(closed, plant(), op="read")
    for body in (REPAIR, CANCEL, AUTO):
        refused(closed, plant(status="pending"), "rejected", **body)
    offered = ask(opened, plant(), op="read")["repairs"]
    assert offered["Printer"] == "power-cycle the printer"
    assert set(offered) == {label for label, checker_id in ha._IDS.items() if checker_id in ha.REPAIRS}
    assert len(offered) == len(ha.REPAIRS) == 7
    assert opened.SERVICES == ha.SERVICES and opened.TARGETS == frozenset() and opened.FIELDS == ha.FIELDS


def test_a_repair_is_sent_once_and_confirmed_by_the_published_state() -> None:
    house, module = plant(), ha.for_home(repair=True)

    def begin() -> None:
        house.checkers["printer"] = repairable(status="in_progress", last_repair_attempt=wall(0))

    house.relay = begin
    assert ask(module, house, **REPAIR) == {"confirmed": True}
    assert house.calls == [(*RELAY, "start_repair", {"checker_id": "printer"})]
    # The same tap again: while it runs, when it has ended, and long after.
    refused(module, house, "conflict", **REPAIR)
    for status in ("success", "failed", "idle"):
        house.checkers["printer"] = repairable(status=status, last_repair_attempt=wall(0))
        house.now += 4000
        house.states[ha.HEARTBEAT] = datetime.fromtimestamp(house.now, NOW.tzinfo).strftime("%Y-%m-%d %H:%M:%S")
        refused(module, house, "conflict", **REPAIR)
    # A new tap on the screen as it is now names the new attempt.
    house.relay = lambda: house.checkers.update(printer=repairable(status="in_progress", last_repair_attempt=wall(9000)))
    assert ask(module, house, **REPAIR | {"last": wall(0)}) == {"confirmed": True}


def test_an_unanswered_repair_holds_every_copy_of_the_tap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ha, "CHECKS", 1)
    monkeypatch.setattr(ha, "CHECK_SECONDS", 0)
    house, module = plant(), ha.for_home(repair=True)
    with pytest.raises(ValueError, match="^unconfirmed$"):
        ask(module, house, **REPAIR)
    house.now += ha.SPENT_SECONDS - 1
    house.states[ha.HEARTBEAT] = datetime.fromtimestamp(house.now, NOW.tzinfo).strftime("%Y-%m-%d %H:%M:%S")
    refused(module, house, "conflict", **REPAIR)
    house.now += 1
    with pytest.raises(ValueError, match="^unconfirmed$"):
        ask(module, house, **REPAIR)
    assert len(house.calls) == 2


@pytest.mark.parametrize(("fault", "again"), [("rejected", True), ("unavailable", False), ("busy", False)])
def test_only_a_call_that_certainly_never_left_can_be_tried_again(fault: str, again: bool) -> None:
    house, module = plant(), ha.for_home(repair=True)
    house.fail = fault
    with pytest.raises(ValueError):
        ask(module, house, **REPAIR)
    house.fail = ""
    house.relay = lambda: house.checkers.update(printer=repairable(status="in_progress"))
    if again:
        assert ask(module, house, **REPAIR) == {"confirmed": True}
    else:
        refused(module, house, "conflict", **REPAIR)


def test_a_repair_needs_the_controllers_offer() -> None:
    module = ha.for_home(repair=True)
    for status in ("pending", "in_progress"):
        refused(module, plant(status=status), "conflict", **REPAIR)
    house = plant()
    house.checkers["printer"]["supports_repair"] = False
    refused(module, house, "unavailable", **REPAIR)
    for state in (None, {}, {"status": "odd"}):
        house = plant()
        house.checkers["printer"]["repair_state"] = state
        refused(module, house, "unavailable", **REPAIR)
    house = plant()
    del house.checkers["printer"]
    refused(module, house, "unavailable", **REPAIR)
    house = plant()
    house.states[ha.HEARTBEAT] = wall(-400).replace("T", " ")
    refused(module, house, "unavailable", **REPAIR)
    # Cloud has no repair text, so the panel would not know what it restarts.
    house.checkers["cloud"] = repairable()
    refused(module, house, "rejected", **REPAIR | {"checker": "Cloud"})


@pytest.mark.parametrize("body", [
    REPAIR | {"checker": "printer"}, REPAIR | {"checker": ["Printer"]}, REPAIR | {"last": 5}, REPAIR | {"last": "yesterday"},
    REPAIR | {"extra": 1}, {"op": "repair", "checker": "Printer"}, CANCEL | {"last": None},
    AUTO | {"on": 1}, AUTO | {"asked": 1}, AUTO | {"delay": True}, AUTO | {"delay": 5.0}, AUTO | {"delay": 0}, AUTO | {"delay": 61},
    {"op": "auto", "checker": "Printer"}, {"op": "auto", "checker": "Printer", "on": True, "delay": 5},
])
def test_malformed_repair_requests_send_nothing(body: dict[str, Any]) -> None:
    refused(ha.for_home(repair=True), plant(status="pending" if body["op"] == "cancel" else "idle"), "rejected", **body)


def test_cancel_stands_down_a_pending_repair_only() -> None:
    module = ha.for_home(repair=True)
    for status in ("idle", "success", "failed"):
        refused(module, plant(status=status), "conflict", **CANCEL)
    house = plant(status="pending", auto_repair_deadline=wall(60))
    house.relay = lambda: house.checkers.update(printer=repairable())
    assert ask(module, house, **CANCEL) == {"confirmed": True}
    assert house.calls == [(*RELAY, "cancel_repair", {"checker_id": "printer"})]


@pytest.mark.parametrize("change", [
    {"status": "in_progress"}, {"status": "in_progress", "last_repair_attempt": wall(1)},
    # Over again before anybody looked. The attempt says that it ran.
    {"status": "success", "last_repair_attempt": wall(1)}, {"status": "failed", "last_repair_attempt": wall(1)},
    {"status": "pending", "last_repair_attempt": wall(1)},
])
def test_a_cancel_that_loses_the_race_says_so(change: dict[str, Any]) -> None:
    module = ha.for_home(repair=True)
    house = plant(status="pending", auto_repair_deadline=wall(1))
    house.relay = lambda: house.checkers.update(printer=repairable(**change))
    assert ask(module, house, **CANCEL) == {"confirmed": False, "started": True}
    assert len(house.calls) == 1


def test_a_cancel_after_the_start_sends_nothing_and_says_so() -> None:
    house = plant(status="in_progress")
    assert ask(ha.for_home(repair=True), house, **CANCEL) == {"confirmed": False, "started": True}
    assert house.calls == []


def test_a_cancel_nobody_answers_is_not_confirmed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ha, "CHECKS", 1)
    monkeypatch.setattr(ha, "CHECK_SECONDS", 0)
    house = plant(status="pending", auto_repair_deadline=wall(1))
    with pytest.raises(ValueError, match="^unconfirmed$"):
        ask(ha.for_home(repair=True), house, **CANCEL)
    # The published row is gone for a moment, which is no proof either.
    house.relay = lambda: house.checkers.pop("printer")
    with pytest.raises(ValueError, match="^unconfirmed$"):
        ask(ha.for_home(repair=True), house, **CANCEL)


@pytest.mark.parametrize("status", ["critical", "degraded", "warning", "unknown", None])
@pytest.mark.parametrize(("was", "wish"), [
    ({"auto_repair_enabled": False}, {"on": True}),
    ({"auto_repair_enabled": False}, {"on": True, "delay": 60}),
    ({"auto_repair_enabled": True}, {"on": True, "delay": 4}),
])
def test_on_a_failing_check_a_change_that_can_repair_at_once_needs_the_question(
    status: str | None, was: dict[str, Any], wish: dict[str, Any],
) -> None:
    module, house = ha.for_home(repair=True), plant(**was)
    house.checkers["printer"]["status"] = status
    refused(module, house, "conflict", **AUTO | wish)
    house.relay = lambda: house.checkers.update(printer=repairable(
        auto_repair_enabled=wish["on"], auto_repair_delay_min=wish.get("delay", 5)))
    assert ask(module, house, **AUTO | wish | {"asked": True}) == {"confirmed": True}
    assert len(house.calls) == 1


@pytest.mark.parametrize(("status", "was", "wish"), [
    ("ok", {"auto_repair_enabled": False}, {"on": True}), ("ok", {}, {"on": True, "delay": 1}),
    ("critical", {}, {}), ("critical", {}, {"on": True, "delay": 6}), ("critical", {"auto_repair_enabled": False}, {"delay": 1}),
])
def test_every_other_auto_repair_change_takes_one_tap(status: str, was: dict[str, Any], wish: dict[str, Any]) -> None:
    house = plant(**was)
    house.checkers["printer"]["status"] = status
    house.relay = lambda: house.checkers.update(printer=repairable(
        auto_repair_enabled=wish.get("on", False), auto_repair_delay_min=wish.get("delay", 5)))
    assert ask(ha.for_home(repair=True), house, **AUTO | wish) == {"confirmed": True}


def test_auto_repair_keeps_to_the_published_limits() -> None:
    module = ha.for_home(repair=True)
    limits = {"min": 15, "max": 360, "step": 15}
    house = plant(auto_repair_delay_min=120, auto_repair_delay_bounds=limits)
    for delay in (5, 14, 20, 361, 375):
        refused(module, house, "rejected", **AUTO | {"delay": delay})
    refused(module, house, "conflict", **AUTO | {"on": True, "delay": 120})
    house.relay = lambda: house.checkers.update(
        printer=repairable(auto_repair_enabled=False, auto_repair_delay_min=135, auto_repair_delay_bounds=limits))
    assert ask(module, house, **AUTO | {"delay": 135}) == {"confirmed": True}
    assert house.calls == [(*RELAY, "update_repair_config", {
        "checker_id": "printer", "auto_repair_enabled": False, "auto_repair_delay_min": 135})]


def test_the_published_repair_carries_no_free_text() -> None:
    rows = checker_rows("critical", compact_checkers({
        "printer": repairable(status="pending", auto_repair_deadline=wall(90)), "cloud": checker(),
    }), "hc")
    printer = next(row for row in rows.values() if row["label"] == "Printer")
    assert printer["healthReport"]["repair"] == {
        "status": "pending", "due": int(NOW.timestamp()) + 90, "last": LAST, "auto": True, "delay": 5, "min": 1, "max": 60, "step": 1,
    }
    assert "Private text" not in json.dumps(rows)
    assert all("repair" not in row["healthReport"] for row in rows.values() if row["label"] == "Cloud")


@pytest.mark.parametrize(("change", "auto", "bounds"), [
    ({"auto_repair_enabled": "true"}, True, (1, 60, 1)), ({"auto_repair_enabled": None}, False, (1, 60, 1)),
    ({"auto_repair_delay_bounds": None}, True, (1, 60, 1)),
    ({"auto_repair_delay_bounds": {"min": 15.0, "max": 360.0, "step": 15.0}}, True, (15, 360, 15)),
])
def test_published_values_survive_appdaemons_own_changes(change: dict[str, Any], auto: bool, bounds: tuple[int, int, int]) -> None:
    state = repair_state(repairable(**change))
    assert state is not None and state.auto is auto and state.bounds == bounds


@pytest.mark.parametrize("change", [
    {"auto_repair_delay_min": None}, {"auto_repair_delay_min": 0}, {"auto_repair_delay_min": 2.5}, {"auto_repair_delay_min": True},
    {"auto_repair_delay_bounds": {"min": 60, "max": 1, "step": 1}}, {"auto_repair_delay_bounds": {"min": 1, "max": 60}}, {"status": ["idle"]},
])
def test_a_repair_state_that_does_not_add_up_offers_nothing(change: dict[str, Any]) -> None:
    assert repair_state(repairable(**change)) is None
