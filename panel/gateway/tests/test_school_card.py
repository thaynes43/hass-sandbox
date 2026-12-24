"""The ready text of Home's Lunch and Schedule cards. Every school, dish and day here is invented."""

from __future__ import annotations

import copy
from datetime import UTC, datetime
from typing import Any

import pytest

from panel_gateway.school_card import add_school_cards, updated_line
from panel_gateway.upstream import upstream_value

TARGET = "2031-12-23"
BACK = "2032-01-05"
NORTH = {"title": "North", "status": "normal", "days": [
    {"date": "2031-12-22", "options": ["Old pasta"]},
    {"date": BACK, "options": ["Soup", "Salad"], "includes": ["Bread", "Milk"]},
    {"date": "2032-01-06", "options": ["Later pasta"]},
]}
SOUTH = {"title": "South", "status": "normal", "days": [{"date": BACK, "options": ["Stew"]}]}
BOTH = ["1. Soup\n2. Salad\nIncludes: Bread & Milk", "Stew"]
CLASSES = {"date": BACK, "day": 3, "note": "", "icons": ["flask", "music"]}


def _noon(day: str) -> datetime:
    return datetime.fromisoformat(f"{day}T12:00:00-05:00")


def _cards(
    now: datetime, *, schools: list[dict[str, Any]] | None = None, target: str = TARGET, glance: list[dict[str, Any]] | None = None,
    lunch: dict[str, Any] | None = None, schedule: dict[str, Any] | None = None,
) -> tuple[Any, Any]:
    base: dict[str, Any] = {"kind": "sensor", "state": None, "attributes": {}}
    model = {
        "a_menu": {**base, "label": "School lunch", "group": "lunch",
                   "lunchMenus": {"target": target, "schools": [NORTH, SOUTH] if schools is None else schools}, **(lunch or {})},
        "b_classes": {**base, "label": "Schedule", "group": "schedule", **({"scheduleGlance": glance} if glance else {}), **(schedule or {})},
    }
    model = {key: {name: value for name, value in row.items() if value != "gone"} for key, row in model.items()}
    before = copy.deepcopy(model)
    add_school_cards(model, now=now)
    for key, row in model.items():
        assert "schoolOut" not in row
        # The card is added, and the words around the Schedule sheet. The sheet's own rows stay as they were.
        assert ("scheduleSheet" in row) is (key == "b_classes" and bool({"schoolDays", "scheduleCycle"} & set(row)))
        assert {**{name: value for name, value in row.items() if name != "scheduleSheet"}, "schoolCard": None} == {**{k: v for k, v in before[key].items() if k != "schoolOut"}, "schoolCard": None}
    return model["a_menu"].get("schoolCard"), model["b_classes"].get("schoolCard")


def _texts(card: dict[str, Any]) -> list[tuple[str, str, str]]:
    return [(row["when"], row["title"], row["text"]) for row in card["rows"]]


def _off(day: str, note: str = "No School") -> dict[str, Any]:
    return {"date": day, "day": None, "note": note, "icons": []}


@pytest.mark.parametrize("day", ["2031-12-24", "2031-12-25", "2031-12-29", "2031-12-31", "2032-01-01"])
def test_every_day_of_a_break_gives_the_reason_and_the_first_day_back(day: str) -> None:
    lunch, schedule = _cards(_noon(day), target=day, glance=[_off(day, "Winter Break --No School"), CLASSES])
    assert (lunch["when"], lunch["title"], lunch["note"]) == ("No school today · ", "Next Mon, Jan 5", "")
    assert _texts(lunch) == [("", "North", BOTH[0]), ("", "South", BOTH[1])]
    month, number = day[5:7], int(day[8:])
    assert _texts(schedule) == [
        ("Today", f"{'Dec' if month == '12' else 'Jan'} {number}", "Winter Break · No school"), ("Monday", "Jan 5", ""),
    ]
    assert (schedule["rows"][1]["day"], schedule["rows"][1]["icons"]) == (3, ["flask", "music"])


def test_a_plain_closure_and_the_evening_before_it_read_naturally() -> None:
    # The calendar often gives no occasion at all.
    _, schedule = _cards(_noon("2031-12-24"), target="2031-12-24", glance=[_off("2031-12-24"), CLASSES])
    assert _texts(schedule)[0] == ("Today", "Dec 24", "No school")
    # The last day before the break, after the lunch cutoff.
    today = {"date": TARGET, "day": 2, "note": "Early release- Break", "icons": ["flask"]}
    lunch, schedule = _cards(_noon(TARGET), target="2031-12-24", glance=[today, CLASSES])
    assert (lunch["when"], lunch["title"]) == ("Next · ", "Monday, January 5")
    assert _texts(schedule) == [("Today", "Dec 23", "Early release · Break"), ("Monday", "Jan 5", "")]
    # The first day back is an ordinary day again.
    lunch, schedule = _cards(_noon(BACK), target=BACK, glance=[CLASSES])
    assert (lunch["when"], lunch["title"], _texts(schedule)) == ("Today · ", "Monday, January 5", [("Today", "Jan 5", "")])


def test_the_season_input_says_no_school_in_the_same_words_on_both_cards() -> None:
    """Even while the publishers still list a normal day."""
    today = {"date": TARGET, "day": 2, "note": "Early release", "icons": ["flask"]}
    menu = {**SOUTH, "days": [{"date": TARGET, "options": ["Pie"]}, *SOUTH["days"]]}
    lunch, schedule = _cards(_noon(TARGET), schools=[NORTH, menu], glance=[today, CLASSES], lunch={"schoolOut": True}, schedule={"schoolOut": True})
    assert (lunch["when"], lunch["title"]) == ("No school today · ", "Next Mon, Jan 5")
    assert [text for _, _, text in _texts(lunch)] == BOTH
    assert _texts(schedule) == [("Today", "Dec 23", "No school"), ("Monday", "Jan 5", "")]
    assert schedule["rows"][0]["day"] is None and schedule["rows"][0]["icons"] == []
    # The calendar's own reason is better than none.
    _, schedule = _cards(_noon(TARGET), glance=[_off(TARGET, "Holiday-No School")], schedule={"schoolOut": True})
    assert _texts(schedule) == [("Today", "Dec 23", "Holiday · No school"), ("", "", "The next school day is not listed yet")]


def test_a_day_off_with_nothing_listed_after_it_says_so_once() -> None:
    empty = [{**NORTH, "days": []}, {**SOUTH, "days": []}]
    for changes in ({"lunch": {"schoolOut": True}, "schedule": {"schoolOut": True}}, {"glance": [_off(TARGET)]}):
        lunch, schedule = _cards(_noon(TARGET), schools=empty, **changes)
        assert (lunch["when"], lunch["title"], lunch["rows"], lunch["note"]) == ("No school today", "", [], "No lunch menus are listed yet")
        assert _texts(schedule) == [("Today", "Dec 23", "No school"), ("", "", "The next school day is not listed yet")]
    # A school that did not report is a fault, never part of the day off.
    lunch, _ = _cards(_noon(TARGET), schools=[empty[0], {**SOUTH, "status": "unavailable", "days": []}], glance=[_off(TARGET)])
    assert [text for _, _, text in _texts(lunch)] == ["No menu listed", "Menu unavailable"]


def test_a_lost_publisher_never_reads_as_a_day_off() -> None:
    lunch, schedule = _cards(_noon(TARGET), lunch={"lunchMenus": "gone"})
    assert [(card["when"], card["rows"], card["note"]) for card in (lunch, schedule)] == [
        ("", [], "School lunch is not updating"), ("", [], "Schedule is not updating"),
    ]
    for state in ("error", "failed", "stale"):
        _, schedule = _cards(_noon(TARGET), schedule={"state": state})
        assert schedule["note"] == "Schedule is not updating", state
    # Out of season with a lost publisher, both facts show.
    lunch, schedule = _cards(_noon(TARGET), lunch={"lunchMenus": "gone", "schoolOut": False}, schedule={"schoolOut": False})
    assert (lunch["when"], lunch["note"]) == ("No school today", "School lunch is not updating")
    assert [text for _, _, text in _texts(schedule)] == ["No school", "Schedule is not updating"]
    # One lost publisher leaves the other alone.
    lunch, schedule = _cards(_noon(BACK), target=BACK, schedule={"state": None})
    assert (lunch["when"], schedule["note"]) == ("Today · ", "Schedule is not updating")


def test_the_heading_says_which_day_the_menu_is_for() -> None:
    for now, words in (("2032-01-05", "Today · "), ("2032-01-04", "Tomorrow · "), ("2032-01-02", "Next · ")):
        lunch, _ = _cards(_noon(now), target=BACK)
        assert (lunch["when"], lunch["title"], lunch["today"]) == (words, "Monday, January 5", now)
    # The date is New York's, whatever the clock's zone.
    late = datetime(2032, 1, 6, 4, 30, tzinfo=UTC)
    assert _cards(late, target=BACK)[0]["when"] == "Today · "
    # A menu listed for today is shown as today's, whatever the class calendar says.
    assert _cards(_noon(BACK), target=BACK, glance=[_off(BACK)])[0]["when"] == "Today · "


def test_every_school_stays_on_the_cutoff_date_while_one_of_them_lists_something() -> None:
    for day, text in (
        ({"notice": "Bring a bag"}, "Bring a bag"), ({"unreadable": True}, "Menu could not be read"),
        ({"notice": "Early release", "options": ["Wrap"]}, "Early release\nWrap"), ({"includes": ["Milk"]}, "Includes: Milk"),
    ):
        lunch, _ = _cards(_noon(TARGET), schools=[NORTH, {**SOUTH, "days": [{"date": TARGET, **day}, *SOUTH["days"]]}])
        assert (lunch["when"], [line for _, _, line in _texts(lunch)]) == ("Today · ", ["No menu listed", text])


def test_stale_and_partial_reports_are_marked() -> None:
    assert _cards(_noon(TARGET))[0]["flag"] == ""
    assert _cards(_noon(TARGET), schools=[{**NORTH, "status": "stale"}, SOUTH])[0]["flag"] == "Stale"
    for state in ("error", "Stale · 2031-12-23 · North — Soup"):
        assert _cards(_noon(TARGET), lunch={"state": state})[0]["flag"] == "Stale"
    assert _cards(_noon(BACK), glance=[CLASSES], schedule={"state": "Partial · 2032-01-05 Day 3"})[1]["flag"] == "Partial"
    week = [{"date": BACK, "title": "Day 3", "text": "Science", "status": "partial"}]
    assert _cards(_noon(BACK), glance=[CLASSES], schedule={"schoolDays": week})[1]["flag"] == "Partial"
    assert _cards(_noon(BACK), glance=[CLASSES], schedule={"state": "2032-01-05 Day 3"})[1]["flag"] == ""


def test_a_summary_that_has_no_rows_is_left_as_the_reading() -> None:
    lunch, schedule = _cards(_noon(TARGET), lunch={"state": "2031-12-23 · North — Soup", "lunchMenus": "gone"},
                             schedule={"state": "2031-12-23 Day 2 — Science"})
    assert lunch is None and schedule is None


def test_only_the_calendars_joining_hyphens_change() -> None:
    def words(note: str) -> str:
        return _texts(_cards(_noon(TARGET), glance=[{"date": TARGET, "day": 1, "note": note, "icons": ["flask"]}])[1])[0][2]

    assert [words(note) for note in ("Holiday-No School", "Early Release- Break", "Early Release - PD", "Snow make-up day", "")] == [
        "Holiday · No school", "Early Release · Break", "Early Release · PD", "Snow make-up day", "",
    ]


def test_a_day_without_listed_classes_says_so() -> None:
    _, schedule = _cards(_noon(TARGET), glance=[{"date": TARGET, "day": 1, "note": "", "icons": []}, CLASSES])
    assert _texts(schedule) == [("Today", "Dec 23", "No classes listed"), ("Monday", "Jan 5", "")]


def test_a_school_nobody_selected_is_not_on_home() -> None:
    now = _noon(TARGET)
    west = {"title": "West", "status": "stale", "days": [{"date": TARGET, "options": ["Chili"]}], "other": True}
    # Neither its menu, its date nor its trouble changes the card.
    assert _cards(now, schools=[NORTH, west, SOUTH]) == _cards(now)


@pytest.mark.parametrize(("attributes", "line"), [
    ({"last_updated": "2031-12-23T12:05:59+00:00"}, "Updated Dec 23, 7:05 AM"),
    ({"last_updated": "2031-07-01T12:05:59+00:00"}, "Updated Jul 1, 8:05 AM"),
    ({"last_updated": "2031-12-23T00:30:00"}, "Updated Dec 23, 12:30 AM"),
    ({"sources": {"day_cycle": {"status": "ok"}, "powerschool": {"status": "error", "error": "Private"}}}, "Calendar ✓ · PowerSchool ✗"),
    ({"last_updated": "2031-12-23T17:05:00+00:00", "sources": {"powerschool": {"status": "ok"}, "other": {"status": "ok"}}},
     "Updated Dec 23, 12:05 PM · PowerSchool ✓"),
    ({"school": "Sample West", "cycle_length": 6, "last_updated": "2031-12-23T00:30:00"},
     "Sample West · 6-day rotation · Updated Dec 23, 12:30 AM"),
    ({"school": "https://synthetic.invalid", "cycle_length": 6}, "6-day rotation"), ({"school": "Sample West"}, ""),
    ({}, ""), ({"last_updated": "private", "sources": "private"}, ""), ({"last_updated": 7, "sources": {"day_cycle": "ok"}}, ""),
    ({"last_updated": "0001-01-01T00:00:00+00:00"}, ""),
])
def test_the_sheets_say_when_the_publisher_last_wrote(attributes: dict[str, Any], line: str) -> None:
    # As the gateway holds them: each value has passed the filter of the connection to the house.
    held = {key: value for key, raw in attributes.items() if (value := upstream_value(key, raw)) is not None}
    assert updated_line(held) == line


def test_other_rows_of_the_view_are_untouched() -> None:
    model: dict[str, Any] = {
        "a": {"label": "Weather", "group": "weather", "kind": "sensor", "state": None},
        "b": {"label": "Picker", "group": "lunch", "kind": "input_text", "state": None},
    }
    before = copy.deepcopy(model)
    add_school_cards(model, now=_noon(TARGET))
    assert model == before
