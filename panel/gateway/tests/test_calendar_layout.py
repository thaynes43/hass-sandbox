"""Where the calendar sheet puts days and events. All events are made up."""
from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest

from panel_gateway.calendar_feed import HOME_ZONE, parse_events, project_source
from panel_gateway.calendar_feed import window as feed_window
from panel_gateway.calendar_layout import (
    MAX_DAYS,
    SOURCES,
    home_card,
    layout,
    stand_in,
    window,
)
from tests.test_calendar_actions import MONTH, ROW, Context, rest_event

NOON = datetime(2026, 3, 11, 12, 0, tzinfo=HOME_ZONE)
WEEK = date(2026, 3, 8), date(2026, 3, 15)


def event(title: str, start: str, end: str, rank: int = 1) -> dict[str, Any]:
    whole = len(start) == 10
    return {"title": title, "start": start, "end": end, "rank": 0 if whole else rank, "times": ("", "") if whole else ("from", "until")}


def at(day: int, clock: str) -> str:
    return datetime.fromisoformat(f"2026-03-{day:02}T{clock}").replace(tzinfo=HOME_ZONE).isoformat()


def week(*events: dict[str, Any], hidden: tuple[str, ...] = (), now: datetime = NOON, other: tuple[dict[str, Any], ...] = ()) -> dict[str, Any]:
    return layout("week", WEEK, [{"source": "family", "events": events}, {"source": "tub", "events": other}], now, hidden)


def sides(row: list[Any]) -> list[float]:
    return [float(side.rstrip("%")) for side in row[3].split(" ")]


def test_months_and_weeks_follow_each_other_without_a_gap_or_a_repeat() -> None:
    for view in ("month", "list", "week"):
        day = date(2025, 12, 24)
        for _ in range(60):
            first, end = window(view, day)
            assert first <= day < end and (end - first).days <= MAX_DAYS
            if view != "list":
                assert first.isoweekday() == end.isoweekday() == 7
            page = layout(view, (first, end), [], NOON)
            assert [row["date"] for row in page["days"]] == [str(first + timedelta(n)) for n in range((end - first).days)]
            after = window(view, date.fromisoformat(page["at"]), 1)
            before = layout(view, after, [], NOON)
            assert window(view, date.fromisoformat(before["at"]), -1) == (first, end)
            assert after[0] == end if view != "month" else after[0] <= end
            day = date.fromisoformat(before["at"])


@pytest.mark.parametrize(("view", "day", "last", "label", "days"), [
    ("month", "2026-03-31", None, "March 2026", 35), ("month", "2028-02-29", None, "February 2028", 35),
    ("list", "2028-02-29", None, "February 2028", 29),
    ("week", "2026-03-11", None, "Mar 8 – 14, 2026", 7), ("week", "2026-12-30", None, "Dec 27 – Jan 2, 2027", 7),
    ("dates", "2026-10-29", "2026-11-04", "Thu, Oct 29, 2026 – Wed, Nov 4, 2026", 7),
    ("dates", "2028-02-29", "2028-02-29", "Tue, Feb 29, 2028", 1),
])
def test_each_view_has_its_dates_and_their_name(view: str, day: str, last: str | None, label: str, days: int) -> None:
    span = window(view, date.fromisoformat(day), 0, date.fromisoformat(last) if last else None)
    page = layout(view, span, [], NOON)
    assert (page["label"], len(page["days"]), page.get("last")) == (label, days, last)


def test_only_a_month_dims_the_days_next_to_it() -> None:
    page = layout("month", window("month", date(2026, 3, 1)), [], NOON)
    assert [day["date"] for day in page["days"] if "out" in day] == ["2026-04-01", "2026-04-02", "2026-04-03", "2026-04-04"]
    assert (page["days"][0]["name"], page["days"][0]["head"]) == ("Sun, Mar 1, 2026", ("Sun", "1"))
    ranged = layout("dates", (date(2026, 3, 30), date(2026, 4, 2)), [], NOON)
    assert [day["head"][1] for day in ranged["days"]] == ["3/30", "3/31", "4/1"] and not any("out" in day for day in ranged["days"])


def test_a_new_event_and_another_view_start_at_today_or_at_what_is_shown() -> None:
    here = week()
    assert (here["fresh"], here["near"]) == ("2026-03-11", "2026-03-11")
    # The last week of January that shows six days of February belongs to February.
    away = layout("week", window("week", date(2027, 1, 31)), [], NOON)
    assert (away["at"], away["fresh"], away["near"]) == ("2027-01-31", "2027-01-31", "2027-02-03")
    month = layout("month", window("month", date(2027, 5, 9)), [], NOON)
    assert (month["fresh"], month["near"], month["at"]) == ("2027-05-01",) * 3


def test_a_day_lists_whole_days_first_and_leaves_out_the_day_an_event_ends_at_midnight() -> None:
    page = week(
        event("Late", at(9, "20:00"), at(10, "00:00")), event("Class", at(9, "09:00"), at(9, "10:00")), event("Trip", "2026-03-08", "2026-03-10"),
        event("Moment", at(12, "00:00"), at(12, "00:00")), other=(event("Filters", at(9, "07:00"), at(9, "08:00"), rank=2),),
    )
    listed = [[row[:3] for row in day["rows"]] for day in page["days"]]
    assert listed == [[[0, 2, ""]], [[0, 2, ""], [0, 1, "from"], [0, 0, "from"], [1, 0, "from"]], [], [], [[0, 3, "from"]], [], []]


def test_a_night_away_names_its_start_and_its_end_and_stands_above_the_days_between() -> None:
    page = week(event("Camp", at(9, "18:00"), at(12, "10:30")))
    rows = [day["rows"] for day in page["days"]]
    assert [row[0][2] for row in rows if row] == ["from", "", "", "until"]
    assert [len(row[0]) for row in rows if row] == [5, 3, 3, 5], "a day it covers has no place over the hours"
    # From six to midnight, and on the last day from the first hour on.
    assert page["hours"][0][0] == "08:00" and page["hours"][-1] == ("23:00", "23:59", "11 PM")
    assert sides(rows[1][0]) == [62.5, 0, 0, 0] and sides(rows[4][0]) == [0, 0, 84.38, 0]


def test_the_week_shows_eight_to_nine_and_more_only_for_an_event_outside() -> None:
    quiet = week(event("Class", at(9, "08:00"), at(9, "21:00")))
    assert [quiet["hours"][n] for n in (0, 4, -1)] == [("08:00", "09:00", "8 AM"), ("12:00", "13:00", "12 PM"), ("20:00", "21:00", "8 PM")]
    assert sides(quiet["days"][1]["rows"][0]) == [0, 0, 0, 0] and quiet["days"][1]["rows"][0][4] == 1
    early = week(event("Flight", at(9, "05:50"), at(9, "07:10")), event("Show", at(10, "20:00"), at(10, "22:15")))
    assert (early["hours"][0][2], early["hours"][-1][2]) == ("5 AM", "10 PM")
    # What a display hides opens no hours and takes no width.
    beside = event("Beside", at(9, "05:00"), at(9, "06:00"))
    assert week(other=(beside,), hidden=("tub", "gone"))["hours"] == quiet["hours"]


def test_events_at_one_time_share_the_width_and_never_cover_each_other() -> None:
    page = week(
        event("A", at(9, "09:00"), at(9, "11:00")), event("B", at(9, "10:00"), at(9, "12:00")), event("C", at(9, "11:00"), at(9, "13:00")),
        event("D", at(9, "13:00"), at(9, "14:00")), event("E", at(9, "15:00"), at(9, "15:05")), event("F", at(9, "15:10"), at(9, "15:20")),
    )
    rows = {"ABCDEF"[row[1]]: sides(row) for row in page["days"][1]["rows"]}
    # C takes the place that A leaves, and D has the whole width again.
    assert [rows[name][3] for name in "ABCD"] == [0, 50, 0, 0] and [rows[name][1] for name in "ABCD"] == [50, 0, 50, 0]
    # A short event is drawn for half an hour, so the next one moves aside.
    assert (rows["E"][3], rows["F"][3]) == (0, 50)
    boxes = list(rows.values())
    for index, one in enumerate(boxes):
        assert min(one) >= 0 and one[0] + one[2] < 100 and one[1] + one[3] < 100
        for two in boxes[index + 1:]:
            over = one[0] < 100 - two[2] and two[0] < 100 - one[2] and one[3] < 100 - two[1] and two[3] < 100 - one[1]
            assert not over
    hidden = week(event("A", at(9, "09:00"), at(9, "11:00")), other=(event("B", at(9, "09:00"), at(9, "11:00")),), hidden=("tub",))
    alone, unseen = hidden["days"][1]["rows"]
    assert sides(alone)[1::2] == [0, 0] and len(unseen) == 3


def test_four_at_once_and_a_quarter_of_an_hour_all_keep_a_place_of_their_own() -> None:
    page = week(*(event(name, at(9, f"1{n}:00"), at(9, "15:00")) for n, name in enumerate("ABCD")), event("Pill", at(9, "15:00"), at(9, "15:15")))
    rows = sorted(page["days"][1]["rows"], key=lambda row: row[1])
    assert [sides(row)[3] for row in rows] == [0, 25, 50, 75, 0] and [sides(row)[1] for row in rows] == [75, 50, 25, 0, 0]
    # A quarter of an hour is drawn as half an hour, a line of text.
    assert rows[4][4] == round(0.5 / 13, 3) and rows[0][4] == round(5 / 13, 3)


def test_an_event_with_little_room_has_its_name_and_no_time() -> None:
    page = week(*(event(name, at(9, f"1{n}:00"), at(9, "15:00")) for n, name in enumerate("ABC")))
    assert not any(row[2] for row in page["days"][1]["rows"]), "three at once"
    page = week(event("Swim", at(9, "17:00"), at(9, "18:00")), event("Call", at(9, "17:15"), at(9, "17:45")), event("Walk", at(9, "18:00"), at(9, "18:30")))
    assert [(row[1], bool(row[2])) for row in sorted(page["days"][1]["rows"], key=lambda row: row[1])] == [(0, True), (1, False), (2, True)]


def test_a_night_event_stays_whole_at_the_edge_of_the_week() -> None:
    page = week(event("Night shift", at(9, "22:00"), at(10, "06:00")), event("Early", at(12, "00:05"), at(12, "00:10")))
    assert (page["hours"][0][0], page["hours"][-1][0]) == ("00:00", "23:00")
    shift = week(event("Night shift", at(9, "22:00"), at(10, "06:00")))
    # Its rest on the next morning does not open eight more hours for every day. It stands at the first one.
    assert shift["hours"][0][0] == "08:00" and sides(shift["days"][2]["rows"][0])[0] == 0 and shift["days"][2]["rows"][0][4] == round(0.5 / 16, 3)


def test_an_event_just_before_midnight_still_gets_its_half_hour() -> None:
    page = week(event("Fireworks", at(9, "23:50"), at(9, "23:59")))
    (row,) = page["days"][1]["rows"]
    assert page["hours"][-1][2] == "11 PM"
    assert sides(row) == [round(15.5 / 16 * 100, 2), 0, 0, 0] and row[4] == round(0.5 / 16, 3)


def test_the_line_of_now_is_there_only_within_the_hours_of_this_week() -> None:
    assert week()["now"] == "30.8%"
    assert week(now=NOON.replace(hour=8))["now"] == "0%" and "now" not in week(now=NOON.replace(hour=7, minute=59))
    assert "now" not in week(now=NOON.replace(hour=22)) and "now" not in week(now=NOON + timedelta(days=7))
    assert "now" not in layout("month", window("month", NOON.date()), [], NOON)


def test_the_hours_follow_the_clock_of_the_house_when_it_changes() -> None:
    # Sunday March 8, 2026: from 1:30 to 3:30 by the clock is one hour.
    page = week(event("Train", "2026-03-08T06:30:00+00:00", "2026-03-08T07:30:00+00:00"))
    assert page["hours"][0][0] == "01:00" and page["days"][0]["rows"][0][4] == round(2 / 20, 3)
    # Sunday November 1, 2026: the hour from one to two comes twice, so half past midnight to half past one is two hours.
    span = window("week", date(2026, 11, 1))
    for start, end in (("2026-11-01T04:30:00+00:00", "2026-11-01T06:30:00+00:00"), ("2026-11-01T17:00:00+00:00", "2026-11-01T18:00:00+00:00")):
        rows = layout("week", span, [{"source": "family", "events": [event("Long hour", start, end)]}], NOON)
        assert len(rows["days"][0]["rows"]) == 1 and rows["days"][0]["rows"][0][4] == round(1 / len(rows["hours"]), 3)
    assert sides(rows["days"][0]["rows"][0])[0] == round(4 / 13 * 100, 2), "noon is noon"


def test_a_read_answers_with_the_view_it_was_asked_for() -> None:
    ctx = Context({**ROW, "start": "2026-03-10T09:00:00-04:00", "end": "2026-03-10T10:00:00-04:00"})
    month = ctx.run(op="read")
    assert (month["view"], month["start"], month["end"], month["label"]) == ("month", *MONTH.values(), "March 2026")
    page = ctx.run(op="read", view="week", at="2026-03-10", hidden=["", "tub"])
    assert (page["start"], page["end"], page["label"]) == ("2026-03-08", "2026-03-15", "Mar 8 – 14, 2026")
    assert page["days"][2]["rows"] == [[0, 0, "9am", "7.69% 0% 84.62% 0%", 0.077]]
    assert "hours" not in month and "now" not in page
    following = ctx.run(op="read", view="week", at=page["at"], go=1)
    assert following["start"] == page["end"]
    ranged = ctx.run(op="read", view="dates", at="2026-03-10", last="2026-03-12", go=-1)
    assert (ranged["at"], ranged["last"]) == ("2026-03-07", "2026-03-09")
    # The dates that a page names are what a change sends back, so they can be read again as they are.
    assert ctx.run(op="read", start=page["start"], end=page["end"])["calendars"] == page["calendars"]


@pytest.mark.parametrize("asked", [
    {"view": "dates", "at": "2026-03-02", "last": "2026-03-01"}, {"view": "dates", "at": "2026-03-01", "last": "2026-04-12"},
    {"view": "dates", "at": "0001-01-01", "last": "0001-01-02"}, {"view": "dates", "at": "9999-12-31", "last": "9999-12-31"},
    {"view": "week", "at": "9999-12-31"}, {"view": "week", "at": "0001-01-01"}, {"at": "2028-05-01"}, {"view": "list", "at": "9999-12-31"},
    {"at": "2024-04-01", "go": -1},
])
def test_dates_out_of_reach_are_told_and_not_read(asked: dict[str, Any]) -> None:
    ctx = Context()
    assert not ctx.run(op="read", **asked) and ctx.said == "Choose 1 to 42 days within two years of today."
    assert not ctx.calls


@pytest.mark.parametrize("asked", [
    {"view": "year"}, {"view": []}, {"view": "dates"}, {"view": "month", "last": "2026-03-01"}, {"at": "2026-02-30"}, {"at": ""}, {"at": None},
    {"go": 2}, {"go": True}, {"go": 1.0}, {"hidden": "tub"}, {"hidden": [1]}, {"start": "2026-03-01"},
    {**MONTH, "view": "month"}, {"source": "family"},
])
def test_other_words_are_refused(asked: dict[str, Any]) -> None:
    ctx = Context()
    with pytest.raises(ValueError, match="^rejected$"):
        ctx.run(op="read", **asked)
    assert not ctx.calls


# --- the week that stands in for the calendar -------------------------------------------

FAMILY, TUB = SOURCES["family"][1], SOURCES["maintenance"][1]


def entry(state: str | None = "off", label: str = "House", kind: str = "calendar", **attributes: Any) -> dict[str, Any]:
    return {"label": label, "group": "calendar", "kind": kind, "state": state, "attributes": attributes}


def dated(message: str, start: str, end: str, **more: Any) -> dict[str, Any]:
    return entry(message=message, start_time=start, end_time=end, **more)


def stood(**entries: list[dict[str, Any]]) -> dict[str, Any]:
    page = stand_in(entries, NOON)
    assert page is not None
    return page


def titles(page: dict[str, Any]) -> list[list[str]]:
    return [[page["calendars"][source]["events"][index]["title"] for source, index, *_ in day["rows"]] for day in page["days"]]


def test_the_stand_in_is_laid_out_as_the_calendar_itself() -> None:
    chore, lunch, trip = ("Filter", "2026-03-11", "2026-03-12"), ("Lunch", at(11, "12:30"), at(11, "13:30")), ("Trip", "2026-03-13", "2026-03-16")
    page = stood(**{FAMILY: [dated(*lunch), dated(*trip, recurring=True)], TUB: [dated(*chore)]})
    # Seven days from today, not from Sunday. A chore comes last, and an event of several days stands on each.
    assert (page["start"], page["today"], page["end"], page["label"]) == ("2026-03-11", "2026-03-11", "2026-03-18", "Mar 11 – 17, 2026")
    assert titles(page) == [["Lunch", "Filter"], [], ["Trip"], ["Trip"], ["Trip"], [], []]
    assert [(row["source"], row["label"], row["available"]) for row in page["calendars"]] == [("family", "Family", True), ("maintenance", "Hot tub", True)]
    first, second = page["calendars"][0]["events"]
    assert (first["day"], first["when"], first["recurring"]) == ("Wed, Mar 11, 2026", "12:30 PM – 1:30 PM", False)
    assert (second["when"], second["recurring"]) == ("All day · Fri, Mar 13, 2026 – Sun, Mar 15, 2026", True)
    # Nobody may change anything here, and what the feed never reads stays empty.
    assert all((event["edit"], event["remove"], event["revision"], event["location"], event["notes"]) == (False, False, None, "", "")
               for calendar in page["calendars"] for event in calendar["events"])
    calendars = [{"source": row["source"], "events": row["events"]} for row in page["calendars"]]
    assert {**page, **layout("week", (date(2026, 3, 11), date(2026, 3, 18)), calendars, NOON)} == page


def test_an_entity_without_the_feed_still_gives_its_next_event() -> None:
    # Home Assistant names these times by the clock of the house, without a zone.
    timed = stood(school=[dated("Concert", "2026-03-12 19:00:00", "2026-03-12 20:30:00")])
    assert timed["calendars"][0]["source"] == "school" and timed["calendars"][0]["label"] == "House"
    assert timed["calendars"][0]["events"][0]["start"] == at(12, "19:00:00") and titles(timed)[1] == ["Concert"]
    whole = stood(school=[dated("Fair", "2026-03-12 00:00:00", "2026-03-14 00:00:00")])
    assert titles(whole)[:4] == [[], ["Fair"], ["Fair"], []] and whole["calendars"][0]["events"][0]["when"].startswith("All day")
    # What is next only after these days is not in them.
    assert not stood(school=[dated("Camp", "2026-07-01 00:00:00", "2026-07-08 00:00:00")])["calendars"][0]["events"]


@pytest.mark.parametrize(("state", "attributes", "when"), [
    ("on", {}, "Now"), ("on", {"message": "Party", "start_time": "soon"}, "Now"), ("off", {"message": "3 more this week"}, "Not listed here"),
])
def test_what_has_no_time_stands_under_today(state: str, attributes: dict[str, Any], when: str) -> None:
    page = stood(school=[entry(state, **attributes)])
    assert titles(page) == [[attributes.get("message", "")], *[[]] * 6]
    assert page["calendars"][0]["events"][0]["when"] == when and "hours" in page


@pytest.mark.parametrize("end", ["", "2026-03-11T08:00:00-04:00", "2026-03-12", "later"])
def test_an_end_that_is_none_leaves_the_start(end: str) -> None:
    page = stood(school=[dated("Call", at(11, "14:00"), end)])
    assert titles(page) == [["Call"], *[[]] * 6] and page["calendars"][0]["events"][0]["when"] == "2:00 PM"


LAST = "9999-12-31 23:59:59"


@pytest.mark.parametrize(("state", "start", "end", "when"), [
    ("off", "2026-03-11 14:00:00", LAST, "2:00 PM"), ("on", "2026-03-11 11:00:00", LAST, "11:00 AM"),
    ("on", "2026-03-09 00:00:00", LAST, "Now"), ("on", LAST, LAST, "Now"), ("on", "0001-01-01", "0001-01-02", "Now"),
    ("off", LAST, LAST, "Not listed here"), ("off", "9999-12-31", "9999-12-31", "Not listed here"),
])
def test_the_first_and_the_last_day_there_is_are_dates_that_cannot_be_read(state: str, start: str, end: str, when: str) -> None:
    # An event without an end can come like this from the house. It must never take Home down.
    page = stood(school=[entry(state, message="Camp", start_time=start, end_time=end)])
    assert titles(page) == [["Camp"], *[[]] * 6] and page["calendars"][0]["events"][0]["when"] == when


@pytest.mark.parametrize("text", ["0001-01-01T00:00:00Z", "0001-01-02", "9999-12-29", "9999-12-30T23:59:59-12:00", "9999-12-31T19:00:00-05:00"])
def test_no_date_at_all_stops_the_layout(text: str) -> None:
    for state in ("on", "off"):
        for start, end in ((text, ""), ("", text), (text, text), (at(11, "14:00"), text), (text, at(11, "14:00")), ("2026-03-11", text)):
            assert stood(school=[entry(state, message="Camp", start_time=start, end_time=end)])["calendars"][0]["available"]


def test_home_and_the_calendar_itself_name_an_event_alike() -> None:
    # The display knows by its name and times which event of the calendar's own answer is the one from Home.
    raw = [
        {"summary": "Picnic", "start": "2026-03-12", "end": "2026-03-14"}, {"summary": "Call", "start": "2026-03-12T18:00:00Z", "end": "2026-03-12T19:30:00+01:00"},
        {"summary": "Park > Gate > Lawn", "start": at(13, "09:00"), "end": at(13, "09:00")}, {"summary": "<b>", "start": at(14, "23:30"), "end": at(15, "00:30")},
        {"summary": "A name that goes on " * 9, "start": at(15, "10:00"), "end": at(15, "11:00")},
    ]
    context = Context(*({**row, "uid": f"opaque-{index}"} for index, row in enumerate(raw)))
    answer = context.run(op="read", start="2026-03-11", end="2026-03-18")
    _, start, end = feed_window(NOON)
    events = parse_events(json.dumps([rest_event(row) for row in raw]).encode(), start, end)
    page = stood(**{FAMILY: list(project_source("family", "Family", events, NOON, 64, {}).values())})
    names = [sorted((event["start"], event["end"], event["title"][:100]) for event in calendars[0]["events"]) for calendars in (page["calendars"], answer["calendars"])]
    assert names[0] == names[1] and len(names[0]) == len(raw)


def test_the_days_and_their_events_hold_over_a_change_of_the_clock_and_of_the_year() -> None:
    # The clock goes forward on March 14, 2027. At 1:30 and 3:30 an hour has passed.
    before = datetime(2027, 3, 13, 10, tzinfo=HOME_ZONE)
    page = stand_in({"school": [
        dated("Before", "2027-03-14T06:30:00Z", "2027-03-14T07:00:00Z"), dated("After", "2027-03-14T07:30:00Z", "2027-03-14T08:00:00Z"),
        dated("Late", "2027-03-15T03:30:00Z", "2027-03-15T03:45:00Z"), dated("Next", "2027-03-15T04:30:00Z", "2027-03-15T05:00:00Z"),
        dated("Short day", "2027-03-14", "2027-03-15"),
    ]}, before)
    assert page is not None and [day["date"][8:] for day in page["days"]] == ["13", "14", "15", "16", "17", "18", "19"]
    assert titles(page) == [[], ["Short day", "Before", "After", "Late"], ["Next"], [], [], [], []]
    trip = stand_in({"school": [dated("Trip", "2026-12-30", "2027-01-02")]}, datetime(2026, 12, 28, 10, tzinfo=HOME_ZONE))
    assert trip is not None and trip["label"] == "Dec 28 – Jan 3, 2027" and titles(trip) == [[], [], ["Trip"], ["Trip"], ["Trip"], [], []]
    assert trip["calendars"][0]["events"][0]["when"] == "All day · Wed, Dec 30, 2026 – Fri, Jan 1, 2027"


def test_only_a_calendar_with_a_reading_is_available() -> None:
    page = stood(school=[entry(None, message="Old", start_time="2026-03-12", end_time="2026-03-13")], work=[entry("off")], meter=[entry("20", kind="sensor")])
    assert [(row["source"], row["available"], row["events"]) for row in page["calendars"]] == [("school", False, []), ("work", True, [])]
    # Without any reading there is nothing to show in place of the calendar, and the sheet says so.
    for nothing in ({"meter": [entry("20", kind="sensor")]}, {"school": [entry(None)], "work": [entry(None)]}, {}):
        assert stand_in(nothing, NOON) is None


def test_the_line_of_the_time_moves_every_quarter_of_an_hour() -> None:
    pages = [stand_in({"school": [entry()]}, NOON + timedelta(minutes=n)) for n in (0, 14, 15)]
    assert pages[0] == pages[1] != pages[2]


def test_the_days_are_those_of_the_house() -> None:
    late = datetime(2026, 3, 12, 3, 30, tzinfo=UTC)  # 11:30 PM of the day before in New York
    page = stand_in({"school": [entry()]}, late)
    assert page is not None and page["today"] == "2026-03-11"


# --- the calendar's card on Home ---------------------------------------------------------

MONDAY = datetime(2026, 12, 7, 8, tzinfo=HOME_ZONE)


def carded(entries: dict[str, dict[str, Any]] | list[dict[str, Any]], now: datetime = MONDAY) -> dict[str, Any]:
    card = home_card(entries if isinstance(entries, dict) else {f"row_{index:02}": row for index, row in enumerate(entries)}, now)
    assert card is not None
    return card


def lines(card: dict[str, Any]) -> list[str]:
    """Each day of the card with its rows, as `Tue 8: Call 10 AM, Trip All day`."""
    return [f"{day['name']} {day['number']}: {', '.join(f'{row["title"]} {row["when"]}' for row in day['rows'])}" for day in card["days"]]


def local(day: int, clock: str, month: int = 12) -> str:
    return datetime.fromisoformat(f"2026-{month:02}-{day:02}T{clock}").replace(tzinfo=HOME_ZONE).isoformat()


def test_a_further_day_is_begun_while_fewer_than_four_events_are_listed() -> None:
    today = [dated("A", local(7, "09:00"), local(7, "10:00")), dated("B", local(7, "15:00"), local(7, "16:00")), dated("C", local(7, "18:00"), local(7, "19:00"))]
    card = carded([*today, dated("D", local(8, "10:00"), "")])
    assert lines(card) == ["Mon 7: A 9 – 10 AM, B 3 – 4 PM, C 6 – 7 PM", "Tue 8: D 10 AM"]
    assert [(day["iso"], day["today"]) for day in card["days"]] == [("2026-12-07", True), ("2026-12-08", False)]
    assert [(row["key"], row["at"], row["short"]) for day in card["days"] for row in day["rows"]] == [
        ("row_00", 0, "9 AM"), ("row_01", 1, "3 PM"), ("row_02", 2, "6 PM"), ("row_03", 3, "10 AM")]
    # A day after four events is only counted, and one that has begun is listed to its end.
    many = [dated(f"T{hour}", local(8, f"{hour}:00"), "") for hour in range(10, 18)]
    card = carded([today[0], *many, dated("W", "2026-12-09", "2026-12-10")])
    assert [day["number"] for day in card["days"]] == [7, 8] and (len(card["days"][1]["rows"]), card["events"]) == (8, 10)


def test_what_is_on_comes_first_and_says_how_long_it_still_runs() -> None:
    card = carded([
        {**dated("Trip", "2026-12-06", "2026-12-09"), "state": "on"},
        dated("Night", local(8, "22:00"), local(10, "00:00")),
        {**dated("Meeting", local(7, "07:30"), local(7, "09:00")), "state": "on"},
        entry("on", "School"),
        dated("Over", local(7, "06:00"), local(7, "07:00")), dated("Last week", "2026-12-01", "2026-12-02"),
    ])
    assert lines(card) == ["Mon 7: Trip until Tue, Meeting until 9 AM, School Now", "Tue 8: Night 10 PM – Thu 12 AM"]
    assert [row["tone"] for row in card["days"][0]["rows"]] == ["on"] * 3 and card["events"] == 4
    # The day after a holiday that lasts weeks is named by its date.
    assert lines(carded([dated("Break", "2026-12-24", "2027-01-04")])) == ["Thu 24: Break until Jan 3"]


def test_events_of_one_day_stand_in_the_order_of_their_starts_whatever_the_zone_they_are_written_in() -> None:
    card = carded([
        dated("Floating", "2026-12-08 01:00:00", ""), dated("Zulu", "2026-12-08T08:30:00Z", ""), dated("Whole", "2026-12-08", ""),
        dated("East", "2026-12-08T09:30:00+02:00", ""), dated("West", "2026-12-08T01:00:00-08:00", ""),
    ])
    assert [row["title"] for row in card["days"][0]["rows"]] == ["Whole", "Floating", "East", "Zulu", "West"]
    # Of two at one time, the one its calendar reports as on goes first, and then the order of the keys holds.
    same = [dated(name, local(8, "10:00"), local(8, "11:00")) for name in "abc"]
    same[1]["state"] = "on"
    assert [row["title"] for row in carded(same)["days"][0]["rows"]] == ["b", "a", "c"]


def test_a_chore_follows_what_people_have_to_be_at_and_never_leads_the_day() -> None:
    chore = {**dated("Filters", "2026-12-07", "2026-12-08"), "label": "Hot Tub Maintenance", "state": "on"}
    card = carded([chore, dated("Class", local(7, "16:45"), local(7, "17:30")), {**dated("Day off", "2026-12-07", "2026-12-08"), "state": "on"}])
    assert lines(card) == ["Mon 7: Day off All day, Class 4:45 – 5:30 PM, Filters All day"]


@pytest.mark.parametrize(("start", "end", "when", "short"), [
    ("11:00", "13:15", "11 AM – 1:15 PM", "11 AM"), ("12:00", "13:30", "12 – 1:30 PM", "12 PM"), ("20:00", "20:00", "8 PM", "8 PM"),
    ("00:00", "00:30", "12 – 12:30 AM", "12 AM"), ("20:00", "soon", "8 PM", "8 PM"),
])
def test_a_range_names_each_half_of_the_day_once(start: str, end: str, when: str, short: str) -> None:
    (row,) = carded([dated("Call", local(8, start), end if end == "soon" else local(8, end))])["days"][0]["rows"]
    assert (row["when"], row["short"]) == (when, short)


def test_an_entity_without_the_feed_gives_the_card_its_event_and_a_whole_day_is_one() -> None:
    card = carded([dated("Concert", "2026-12-08 19:00:00", "2026-12-08 20:30:00"), dated("Fair", "2026-12-08 00:00:00", "2026-12-09 00:00:00")])
    assert lines(card) == ["Tue 8: Fair All day, Concert 7 – 8:30 PM"]


def test_the_card_names_what_cannot_be_read_and_does_not_count_an_empty_calendar() -> None:
    quiet = carded([entry(), entry(label="Holidays")])
    assert quiet == {"days": [], "events": 0, "down": "", "partial": False}
    lost = carded([entry(), entry(None, "School", message="Old", start_time="2026-12-08"), entry("unavailable", "Work"), entry("on")])
    assert (lines(lost), lost["down"], lost["partial"]) == (["Mon 7: House Now"], "School, Work", False)
    # The feed left some out, or an event has no date that can be read: a count is then a minimum.
    for more in (entry(message="4 more this week"), dated("Odd", "2026-02-30T08:00:00Z", ""), entry("20", kind="sensor")):
        card = carded([dated("Call", local(8, "10:00"), ""), more])
        assert (lines(card), card["events"], card["partial"]) == (["Tue 8: Call 10 AM"], 1, True)
    # Only sensors: the group's plain rows are shown as in any other card.
    assert home_card({"a": entry("20", kind="sensor")}, MONDAY) is None and home_card({}, MONDAY) is None


@pytest.mark.parametrize("text", ["0001-01-01", "0001-01-01T00:00:00Z", "9999-12-30T00:00:00Z", LAST, "", "soon"])
def test_no_date_at_all_stops_the_card(text: str) -> None:
    for state in ("on", "off"):
        for start, end in ((text, ""), ("", text), (text, text), (local(8, "14:00"), text), (text, local(8, "14:00")), ("2026-12-08", text)):
            assert carded([entry(state, message="Camp", start_time=start, end_time=end)])["down"] == ""


def test_the_card_holds_over_a_change_of_the_clock() -> None:
    # On November 1, 2026 half past one comes twice. On March 14, 2027 half past two does not come at all.
    autumn = datetime(2026, 10, 31, 11, tzinfo=HOME_ZONE)
    card = carded([
        dated("Second", "2026-11-01T06:30:00Z", ""), dated("First", "2026-11-01T05:30:00Z", ""), dated("Long day", "2026-11-01", "2026-11-02"),
        dated("Last", "2026-11-02T04:59:00Z", ""), dated("Monday", "2026-11-02T05:00:00Z", ""),
    ], autumn)
    assert lines(card) == ["Sun 1: Long day All day, First 1:30 AM, Second 1:30 AM, Last 11:59 PM"] and card["events"] == 5
    spring = carded([dated("Before", "2027-03-14T06:30:00Z", ""), dated("After", "2027-03-14T07:30:00Z", "")], datetime(2027, 3, 13, 10, tzinfo=HOME_ZONE))
    assert lines(spring) == ["Sun 14: Before 1:30 AM, After 3:30 AM"]


def test_what_is_on_goes_by_the_moment_in_the_hour_that_comes_twice() -> None:
    # On November 1, 2026 the clock goes from 1:59 back to 1:00 at 06:00 in UTC.
    def says(minute: int, start: str, end: str) -> list[str]:
        now = datetime(2026, 11, 1, 5, tzinfo=UTC) + timedelta(minutes=minute)
        return lines(carded([dated("Call", start, end)], now))

    second = "2026-11-01T01:30:00-05:00", "2026-11-01T02:30:00-05:00"
    assert says(53, *second) == ["Sun 1: Call 1:30 – 2:30 AM"], "1:53 for the first time"
    assert says(89, *second) == ["Sun 1: Call 1:30 – 2:30 AM"] and says(90, *second) == ["Sun 1: Call until 2:30 AM"]
    # It ends by the clock on the wall before it has begun.
    over = "2026-11-01T01:45:00-04:00", "2026-11-01T01:15:00-05:00"
    assert says(44, *over) == ["Sun 1: Call 1:45 – 1:15 AM"]
    assert says(45, *over) == says(74, *over) == ["Sun 1: Call until 1:15 AM"] and says(75, *over) == []


def test_the_card_and_the_week_that_stands_in_name_the_same_events_of_a_day() -> None:
    entries = {TUB: {**dated("Filter", "2026-03-11", "2026-03-12"), "label": "Hot tub"}, FAMILY: dated("Lunch", at(11, "12:30"), at(11, "13:30"))}
    page = stood(**{key: [row] for key, row in entries.items()})
    assert [row["title"] for row in carded(entries, NOON)["days"][0]["rows"]] == titles(page)[0] == ["Lunch", "Filter"]
