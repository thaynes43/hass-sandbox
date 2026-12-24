"""The words of the Schedule sheet: its days, the marks over the rotation and its icons. Every class and date is made up."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

from panel_gateway.school_card import add_school_cards, hide_people

MONDAY = date(2031, 12, 15)
SCIENCE = {"period": "1", "name": "Science", "icon": "flask", "who": "Mx. Alder · Room 7", "course": "Science of made-up things"}
LUNCH = {"period": "2", "name": "Lunch", "icon": "food", "quiet": True}
ART = {"period": "3", "name": "Art", "icon": "palette"}
BARE = {name: value for name, value in SCIENCE.items() if name != "course"}
CYCLE = {"status": "normal", "periods": 3, "days": [[SCIENCE, ART], [BARE, LUNCH, ART], [], [], [], [ART, ART]]}


def rows(**titles: str) -> list[dict[str, Any]]:
    """`d17="Day 3"` is a row of December 17."""
    return [{"date": f"2031-12-{name[1:]}", "title": title, "text": "Text", "status": "normal"} for name, title in titles.items()]


def model(now: date | datetime = MONDAY, **parts: Any) -> dict[str, Any]:
    source = {"label": "Schedule", "group": "schedule", "kind": "sensor", "state": "Summary", "attributes": {}, **parts}
    at = now if isinstance(now, datetime) else datetime(now.year, now.month, now.day, 17, tzinfo=UTC)
    found = {"plan": source}
    add_school_cards(found, now=at)
    return found


def sheet(now: date | datetime = MONDAY, **parts: Any) -> dict[str, Any]:
    found: dict[str, Any] = model(now, **parts)["plan"]["scheduleSheet"]
    return found


def test_seven_days_from_today_are_named_with_or_without_a_row() -> None:
    page = sheet(schoolDays=rows(d15="Day 1", d17="Day 2", d21="Fair"))
    assert [day["date"][8:] for day in page["days"]] == ["15", "16", "17", "18", "19", "20", "21"]
    assert page["days"][:3] == [
        {"date": "2031-12-15", "when": "today", "name": "Today · Dec 15", "heading": "Today · Monday, December 15"},
        {"date": "2031-12-16", "when": "tomorrow", "name": "Tomorrow · Dec 16", "heading": "Tomorrow · Tuesday, December 16"},
        {"date": "2031-12-17", "when": "later", "name": "Wed · Dec 17", "heading": "Wednesday, December 17"},
    ]


def test_other_dates_are_there_only_with_a_row() -> None:
    page = sheet(schoolDays=rows(d14="Day 5", d15="Day 1", d25="Far"))
    assert [(day["date"][8:], day["when"]) for day in page["days"]] == [
        ("14", "earlier"), ("15", "today"), ("16", "tomorrow"), *((str(number), "later") for number in (17, 18, 19, 20, 21, 25)),
    ]
    assert (page["days"][0]["name"], page["days"][0]["heading"]) == ("Earlier · Dec 14", "Earlier · Sunday, December 14")


def test_the_same_dates_come_without_a_mark_for_a_display_that_loses_its_link() -> None:
    page = sheet(schoolDays=rows(d14="Day 5", d15="Day 1"), scheduleCycle=CYCLE)
    assert page["after"]["days"][:3] == [
        {"date": "2031-12-14", "name": "Sun · Dec 14", "heading": "Sunday, December 14"},
        {"date": "2031-12-15", "name": "Mon · Dec 15", "heading": "Monday, December 15"},
        {"date": "2031-12-16", "name": "Tue · Dec 16", "heading": "Tuesday, December 16"},
    ]
    assert page["after"]["tags"] == [] and len(page["after"]["days"]) == len(page["days"]) == 8
    # Its next day is over by then as well. Without a row from tomorrow on, tomorrow is shown with nothing listed.
    assert (page["shown"], page["after"]["shown"]) == ("2031-12-15", "2031-12-16")
    ahead = sheet(schoolDays=rows(d15="Day 1", d18="Day 2"))
    assert (ahead["shown"], ahead["after"]["shown"]) == ("2031-12-15", "2031-12-18")


def test_the_days_are_those_of_the_house() -> None:
    # 11:30 PM on New Year's Eve in New York. In UTC it is January 1 already.
    days = sheet(datetime(2032, 1, 1, 4, 30, tzinfo=UTC), schoolDays=rows(d31="Day 3"))["days"]
    assert [day["heading"] for day in days[:2]] == ["Today · Wednesday, December 31", "Tomorrow · Thursday, January 1"]
    assert days[-1]["date"] == "2032-01-06"
    # The display takes the marks away once this date has passed, so it must be the one they were made for.
    assert sheet(datetime(2032, 1, 1, 4, 30, tzinfo=UTC), scheduleCycle=CYCLE)["today"] == "2031-12-31"
    assert sheet(datetime(2032, 1, 1, 5, tzinfo=UTC), scheduleCycle=CYCLE)["today"] == "2032-01-01"
    # The change of the clock drops and repeats no date.
    spring = sheet(date(2031, 3, 8), schoolDays=[{**rows(d15="Day 1")[0], "date": "2031-03-09"}])["days"]
    assert [day["name"] for day in spring][2:] == ["Mon · Mar 10", "Tue · Mar 11", "Wed · Mar 12", "Thu · Mar 13", "Fri · Mar 14"]


def test_the_first_day_shown_is_the_next_one_with_a_row() -> None:
    assert sheet(schoolDays=rows(d14="Day 5", d17="Day 2", d18="Day 3"))["shown"] == "2031-12-17"
    assert sheet(schoolDays=rows(d14="Day 5", d15="Day 1"))["shown"] == "2031-12-15"
    # Only an earlier day has a row: today is shown, with nothing listed, not yesterday as if it were now.
    assert sheet(schoolDays=rows(d14="Day 5"))["shown"] == "2031-12-15"


def test_the_rotation_marks_today_and_the_next_school_day() -> None:
    def tags(now: int = 15, **parts: Any) -> list[str]:
        found: list[str] = sheet(date(2031, 12, now), scheduleCycle=CYCLE, **parts)["tags"]
        return found

    week = rows(d15="Day 1", d16="No school", d17="Day 2", d18="Day 3 and a half")
    assert tags(schoolDays=week) == ["Today", "Wednesday", "", "", "", ""]
    assert tags(16, schoolDays=week) == ["", "Tomorrow", "", "", "", ""]
    assert tags(18, schoolDays=week) == tags() == [""] * 6
    # The same day of the rotation today and next is today's.
    assert tags(schoolDays=rows(d15="Day 1", d16="Day 1")) == ["Today", "", "", "", "", ""]

    def glance(day: int, number: int | None = 6) -> list[dict[str, Any]]:
        return [{"date": f"2031-12-{day}", "day": number, "note": "", "icons": []}]

    # The publisher's next date can lie beyond the week, where a weekday alone would name the wrong one.
    assert [tags(scheduleGlance=glance(day))[5] for day in (21, 22, 29, 30)] == ["Sunday", "Mon, Dec 22", "Mon, Dec 29", ""]
    assert tags(schoolDays=week, scheduleGlance=glance(16, None)) == ["Today", "Wednesday", "", "", "", ""]
    assert tags(schoolDays=week, scheduleGlance=glance(15, 4))[:4] == ["", "Wednesday", "", "Today"]


def test_the_legend_explains_each_subject_once_and_names_nobody() -> None:
    legend = sheet(scheduleCycle=CYCLE)["legend"]
    # The full name stays, also where another day does not give it.
    assert legend == [
        {"icon": "flask", "name": "Science", "course": SCIENCE["course"]}, {"icon": "palette", "name": "Art"}, {"icon": "food", "name": "Lunch", "quiet": True},
    ]
    late = {**CYCLE, "days": [[BARE], [SCIENCE], [], [], [], []]}
    assert sheet(scheduleCycle=late)["legend"] == legend[:1]
    seen = model(schoolDays=rows(d15="Day 1"), scheduleCycle=CYCLE)
    whole = seen["plan"]["scheduleSheet"]
    hide_people(seen)
    assert "Alder" not in repr(seen) and seen["plan"]["scheduleSheet"] == whole


def test_only_a_schedule_with_days_or_a_rotation_has_a_sheet() -> None:
    assert "scheduleSheet" not in model()["plan"]
    page = sheet(scheduleCycle=CYCLE)
    assert (page["days"], page["shown"]) == ([], "2031-12-15")
    lunch = model(group="lunch", schoolDays=rows(d15="School"))["plan"]
    assert "scheduleSheet" not in lunch
