"""The school day: when to leave, a day off, an early release, the lunch, and what is not said because nobody knows it for certain."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

import pytest

from boardkeeper.card import Card, Level
from boardkeeper.core import State, Why
from boardkeeper.flaps import plain
from boardkeeper.house import Event, House, Menu, NoSchool, SchoolDay, Unread, Weather
from boardkeeper.sources.birthday import Birthday
from boardkeeper.sources.calendar import Reminder, Today
from boardkeeper.sources.clock import Clock
from boardkeeper.sources.quote import Quote
from boardkeeper.sources.riddle import Riddle
from boardkeeper.sources.school import Departure, School
from boardkeeper.sources.weather import Weather as WeatherSource
from tests.day import MORNING, Day
from tests.test_flaps import rows

DAYS = timedelta(days=1)
MIDNIGHT = MORNING.replace(hour=0)
#: A Monday, 25 minutes before it is time to leave.
NOW = datetime(2026, 1, 5, 7, 5, tzinfo=MORNING.tzinfo)
EVENING = NOW.replace(hour=19, minute=0)
TODAY, OPEN, OFF = NOW.date(), SchoolDay(True), SchoolDay(False, "No School")
LEAVE = "MONDAY......LEAVE.7:30"
SOCCER = Event("Soccer", NOW.replace(hour=16, minute=0), NOW.replace(hour=17))
BOOK = Event("Library book", MIDNIGHT, MIDNIGHT + DAYS, True)
PIANO = Event("Piano", NOW.replace(hour=15, minute=0) + DAYS, NOW.replace(hour=16) + DAYS)


def all_day(title: str, away: int = 0, days: int = 1) -> Event:
    return Event(title, MIDNIGHT + away * DAYS, MIDNIGHT + (away + days) * DAYS, True)


def menu(*choices: str, notice: str = "", day: date = TODAY) -> dict[date, Menu]:
    return {day: Menu(choices, notice)}


def school(*days: SchoolDay | None, events: tuple[Event, ...] = (), weather: Weather | None = None, early: time | None = None,
           ours: dict[date, Menu] | None = None, other: dict[date, Menu] | None = None) -> School:  # fmt: skip
    """The days from today on, None for one that the calendar of the school does not know. *ours* is the menu of the school with the lunch."""
    known = {TODAY + away * DAYS: day for away, day in enumerate(days) if day}
    house = House(weather, {"family": events}, known, {"ours": ours or {}, "other": other or {}})
    return School(house, "family", [Departure(time(7, 30), lunch={"Lunch": "ours"}, early=early)])


def said(card: Card | None) -> list[str]:
    return [] if card is None else [row for row in rows(card.cells) if row.strip(".")]


def told(card: Card | None) -> list[str]:
    """Only the words, without the places and the colours."""
    return [row.strip("yo.").replace(".", " ") for row in said(card) if row.strip("yo.")]


def test_a_school_day_at_a_glance() -> None:
    house = school(OPEN, events=(SOCCER, BOOK, PIANO), weather=Weather("Clear", 50, 60, 40, 50, 3, NOW, "Rainy"), ours=menu("Star Puffs, Leaves", "Moss Box"))
    card = house.offer(NOW, {})
    assert said(card) == [LEAVE, "g.LUNCH.....STAR.PUFFS", "o.WEAR.....RAIN.JACKET", "b.........LIBRARY.BOOK", "y.4PM...........SOCCER"]
    assert card and card.level is Level.ITS_TIME and card.fresh_until == NOW.replace(hour=7, minute=30)


def test_it_is_gone_when_it_is_time_to_leave() -> None:
    day = Day([Clock(), school(OPEN)], state=State(MORNING - timedelta(minutes=30)))
    assert day.run(29.75) == "clock"
    assert day.run(0.25) != "clock" and day.run(29.75) != "clock"
    assert day.now.time() == time(7, 29, 45)
    assert day.run(0.25) == "clock"


def test_in_the_evening_it_is_about_tomorrow() -> None:
    source = school(OPEN, OPEN, events=(SOCCER, BOOK, PIANO), weather=Weather("Rainy", 50, 60, 40, 50, 3, NOW), ours=menu("Star Puffs", day=TODAY + DAYS))
    assert said(source.offer(EVENING, {})) == [".TOMORROW.IS.TUESDAY..", "g.LUNCH.....STAR.PUFFS", "y.3PM............PIANO"]
    assert source.offer(EVENING.replace(hour=20), {}) is None and source.offer(EVENING.replace(hour=18), {}) is None


def test_a_book_fair_of_three_days_is_named_on_each_of_them() -> None:
    for first, named in ((-2, True), (-1, True), (0, True), (1, False), (-3, False)):
        assert ("b............BOOK.FAIR" in said(school(OPEN, events=(all_day("Book fair", first, 3),)).offer(NOW, {}))) is named


# The day, and what is certain about it


def test_a_school_day_is_one_without_lunch_weather_and_events_too() -> None:
    card = school(OPEN).offer(NOW, {})
    assert told(card) == ["MONDAY      LEAVE 7:30", "HAVE A GOOD DAY!"] and card and "GOOD" in rows(card.cells)[3]
    assert school(OPEN, OPEN).offer(EVENING, {}) is None  # there is nothing to say about tomorrow


def test_a_day_that_nobody_knows_has_no_card() -> None:
    source = school(None, None, events=(SOCCER, PIANO), weather=Weather("Rainy", 50, 60, 40, 50, 3, NOW))
    assert source.offer(NOW, {}) is None and source.offer(EVENING, {}) is None


def test_without_the_calendar_of_the_school_there_is_still_a_lunch_but_no_time_to_leave() -> None:
    assert said(school(None, ours=menu("Star Puffs")).offer(NOW, {})) == ["MONDAY................", "g.LUNCH.....STAR.PUFFS"]
    assert school(None, ours=menu("Star Puffs", notice="No School")).offer(NOW, {}) is None


def test_a_day_off_is_said_in_the_evening_before_and_in_the_morning() -> None:
    source = school(SchoolDay(False, "Founders Day-No School"), OPEN, events=(SOCCER,), weather=Weather("Rainy", 50, 60, 40, 50, 3, NOW))
    assert said(source.offer(NOW, {})) == ["y" * 22, "......NO.SCHOOL.......", "........TODAY!........", ".....FOUNDERS.DAY.....", "....BACK.TOMORROW.....", "y" * 22]
    source = school(OPEN, OFF, OPEN)
    assert told(source.offer(EVENING, {})) == ["NO SCHOOL", "TOMORROW!", "BACK ON WEDNESDAY"]


@pytest.mark.parametrize("note, why", [
    ("No School", None), ("Founders Day --No School", "FOUNDERS DAY"), ("Moon Day - No School", "MOON DAY"), ("No School - Moon Day", "MOON DAY"), ("", None),
    ("Founders Day (No School)", "FOUNDERS DAY"), ("No School: Star party", "STAR PARTY"), ("No-School Moon Day", "MOON DAY"), ("No-School Day", None), ("No Schools", None), ("...", None), ("Star Day (Moon)", "STAR DAY (MOON)"),
    ("NO SCHOOL", None)])
def test_why_there_is_no_school(note: str, why: str | None) -> None:
    assert told(school(SchoolDay(False, note)).offer(NOW, {})) == ["NO SCHOOL", "TODAY!", *([why] if why else [])]


def test_a_long_reason_has_two_lines() -> None:
    long = SchoolDay(False, "Star Festival of the North Wind-No School")
    assert told(school(long, OPEN).offer(NOW, {})) == ["NO SCHOOL TODAY!", "STAR FESTIVAL OF", "THE NORTH WIND", "BACK TOMORROW"]
    assert told(school(long).offer(NOW, {})) == ["NO SCHOOL", "TODAY!", "STAR FESTIVAL OF", "THE NORTH WIND"]


@pytest.mark.parametrize("days, back", [
    ((OFF, OFF, OPEN), "BACK ON WEDNESDAY"), ((OFF, OFF, OFF, OFF, OFF, None, None, OPEN), "BACK ON MON JAN 12"), ((OFF, None, OPEN), None), ((OFF,), None),
    ((OFF, OFF, OFF, OFF, OFF, None, None, None, OPEN), None), ((OFF, OFF, OFF, OFF, OFF, None, OPEN), "BACK ON SUNDAY")])
def test_when_school_begins_again_if_each_day_until_then_is_known(days: tuple[SchoolDay | None, ...], back: str | None) -> None:
    assert told(school(*days).offer(NOW, {}))[2:] == ([back] if back else [])


@pytest.mark.parametrize("note", ["School not in session", "Staff only", "No School - Elmwood only", "No School except clubs"])
def test_if_all_leave_at_one_time_a_day_off_is_for_all_of_them(note: str) -> None:
    assert told(school(SchoolDay(False, note)).offer(NOW, {}))[0].startswith("NO SCHOOL")


def test_in_a_long_break_nobody_needs_to_hear_it_each_evening() -> None:
    assert school(OFF, OFF).offer(EVENING, {}) is None and school(OPEN, OFF).offer(EVENING, {}) and school(None, OFF).offer(EVENING, {})


def test_a_kitchen_that_cooks_on_a_day_off_leaves_only_what_is_certain() -> None:
    """Perhaps one school of the house is closed and another is not."""
    for ours, other in ((menu("Star Puffs"), None), (None, menu("Star Puffs"))):
        assert said(school(OFF, events=(SOCCER,), ours=ours, other=other).offer(NOW, {})) == ["MONDAY................", "y.4PM...........SOCCER"]
        assert school(OFF, ours=ours, other=other).offer(NOW, {}) is None
    for notice in ("No School", "Kitchen is being painted"):
        assert told(school(OFF, other=menu(notice=notice)).offer(NOW, {})) == ["NO SCHOOL", "TODAY!"]


@pytest.mark.parametrize("cooks", [
    menu("Holiday Star Dinner, Leaves"), menu("Star Puffs", notice="Happy Holidays"), menu("Star Puffs", notice="No school Friday"), menu("Star Puffs", notice="Closed"),
    menu("No School", "Star Puffs"), menu("Winter Break"),
    menu("Closed Star Pocket, Leaves"), menu("Star Puffs, moss bar closed")])
def test_a_kitchen_that_cooks_is_open_whatever_else_it_says(cooks: dict[date, Menu]) -> None:
    assert school(OFF, OPEN, other=cooks).offer(NOW, {}) is None and school(OFF, OPEN, ours=cooks).offer(NOW, {}) is None


def test_a_kitchen_that_lists_no_school_does_not_cook() -> None:
    assert told(school(OFF, ours=menu("No School"), other=menu("School closed!", "No-School Day")).offer(NOW, {})) == ["NO SCHOOL", "TODAY!"]


@pytest.mark.parametrize("title", ["School outing", "Preschool outdoor day", "Latest news", "Breakout room", "Holler day"])
def test_other_words_are_no_doubt(title: str) -> None:
    assert said(school(OPEN, events=(all_day(title),)).offer(NOW, {}))[0] == LEAVE


def test_a_holiday_dinner_is_a_dish() -> None:
    assert said(school(OPEN, ours=menu("Holiday Stars, Leaves")).offer(NOW, {})) == [LEAVE, "g.LUNCH..HOLIDAY.STARS"]


@pytest.mark.parametrize("choice", ["No School", "No-school day", "No Class", "School Closed", "Winter Break", "Star Recess", "Not in session"])
def test_what_is_no_dish_takes_the_time_to_leave_away(choice: str) -> None:
    for source in (school(OPEN, events=(SOCCER,), ours=menu(choice)), school(OPEN, events=(SOCCER,), other=menu("Moss Box", choice))):
        assert told(source.offer(NOW, {})) == ["MONDAY", "THE MENU SAYS:", choice.upper(), "4PM           SOCCER"]


def test_breakfast_is_no_break() -> None:
    assert said(school(OPEN, events=(all_day("Breakfast club"),), ours=menu("Breakfast Comets")).offer(NOW, {}))[0] == LEAVE


def test_before_the_kitchen_has_said_anything_a_day_off_is_not_certain() -> None:
    source = school(OFF, events=(SOCCER,))
    source.house.menus = {}
    assert said(source.offer(NOW, {})) == ["MONDAY................", "y.4PM...........SOCCER"]
    source.departures = [Departure(time(7, 30))]  # nobody asks for a menu here
    assert told(source.offer(NOW, {})) == ["NO SCHOOL", "TODAY!"]


@pytest.mark.parametrize("notice", [
    "NO SCHOOL FOUNDERS DAY", "HOLIDAY", "WINTER VACATION", "Schools closed", "Snow day", "School canceled", "Classes cancelled", "No-School", "School’s out", "Schools out",
    "School is out", "Winter Break", "Star recess", "Day off", "No classes", "Teacher workday", "In-service day", "Remote learning",
    "2 hour delay", "Delayed opening", "Late start", "School opens late", "No\nschool", "School not in session", "We will not be in session"])
def test_if_somebody_else_says_that_there_is_no_school_nobody_is_told_to_leave(notice: str) -> None:
    for source in (school(OPEN, events=(SOCCER,), ours=menu("Star Puffs", notice=notice)), school(OPEN, events=(SOCCER,), other=menu(notice=notice))):
        card = told(source.offer(NOW, {}))
        assert (card[:2], card[-1]) == (["MONDAY", "THE MENU SAYS:"], "4PM           SOCCER") and " ".join(card[2:-1]) == " ".join(plain(notice).upper().split())
    card = said(school(OPEN, events=(all_day(notice),)).offer(NOW, {}))
    assert card[0].strip(".") == "MONDAY" and "NO.SCHOOL.TODAY" not in "".join(card)
    assert said(school(OPEN, events=(all_day(notice, 1), all_day(notice, -1))).offer(NOW, {}))[0] == LEAVE


# An early release


def test_an_early_release_is_said_clearly_and_without_a_time_that_nobody_knows() -> None:
    early = SchoolDay(True, "Early Release- Star Break")
    source = school(early, early, events=(SOCCER, PIANO), weather=Weather("Clear", 30, 60, 40, 50, 3, NOW))
    assert said(source.offer(NOW, {})) == [LEAVE, "ooo.EARLY.RELEASE.oooo", "o.WEAR.....HAT,.GLOVES", "y.4PM...........SOCCER"]
    assert told(source.offer(EVENING, {}))[:2] == ["TOMORROW IS TUESDAY", "EARLY RELEASE"]
    assert told(school(OPEN, early).offer(EVENING, {})) == ["TOMORROW IS TUESDAY", "EARLY RELEASE"]


@pytest.mark.parametrize("note", [
    "Early Release", "early release.", "Early Release Day", "Early Dismissal!", "Half day", "Early Release- Star Day", "Early Release: Moon party", "Early Release (Star Day)",
    "Early\nRelease - Star Day"])
def test_an_early_release_may_have_a_reason(note: str) -> None:
    assert told(school(SchoolDay(True, note)).offer(NOW, {}))[:2] == ["MONDAY      LEAVE 7:30", "EARLY RELEASE"]


def test_when_school_ends_is_said_if_somebody_has_set_it() -> None:
    assert told(school(SchoolDay(True, "Early Release - Star Day"), early=time(12, 30)).offer(NOW, {}))[:2] == ["MONDAY      LEAVE 7:30", "OUT EARLY AT 12:30"]
    assert "OUT" not in "".join(told(school(OPEN, early=time(12, 30)).offer(NOW, {})))
    for early in (None, time(12, 30)):
        assert told(school(SchoolDay(True, "Early Release - 11:30"), early=early).offer(NOW, {}))[:2] == ["MONDAY      LEAVE 7:30", "EARLY RELEASE - 11:30"]


@pytest.mark.parametrize("note, words", [("2 hour delay", "2 HOUR DELAY"), ("School starts early", "SCHOOL STARTS EARLY"), ("Star Day, wear blue", "STAR DAY, WEAR BLUE"), ("Star picture day", "STAR PICTURE DAY"),
    ("2 hour delay, early release", "2 HOUR DELAY,"), ("Early release, 2 hour delay", "EARLY RELEASE,"), ("Early release canceled", "EARLY RELEASE CANCELED"),
    ("No early release today", "NO EARLY RELEASE TODAY"), ("Early release, opens late", "EARLY RELEASE,"),
    ("Early release moved to Friday", "EARLY RELEASE"), ("Early release on Friday", "EARLY RELEASE"), ("Early release postponed", "EARLY RELEASE"), ("Early release - postponed", "EARLY RELEASE"),
    ("Early release: moved", "EARLY RELEASE: MOVED"), ("Early release\ncanceled", "EARLY RELEASE CANCELED"), ("Early release (not today)", "EARLY RELEASE"),
    ("Early release - late start", "EARLY RELEASE")])
def test_another_note_of_the_school_is_said_and_may_be_about_the_morning(note: str, words: str) -> None:
    card = told(school(SchoolDay(True, note), events=(SOCCER,)).offer(NOW, {}))
    assert card[0] == "MONDAY" and " ".join(card[1:-1]) == " ".join(note.upper().split()) and card[-1].endswith("SOCCER") and card[1] == words


def test_a_holiday_in_the_calendar_of_the_family_may_have_more_words() -> None:
    assert told(school(OPEN, events=(all_day("Holiday at home"),)).offer(NOW, {})) == ["MONDAY", "b      HOLIDAY AT HOME"]


def test_a_day_with_school_has_a_card_also_if_only_the_kitchen_is_closed() -> None:
    assert told(school(OPEN, ours=menu(notice="Kitchen closed")).offer(NOW, {})) == ["MONDAY      LEAVE 7:30", "HAVE A GOOD DAY!"]
    assert told(school(OPEN, ours=menu(notice="Holiday")).offer(NOW, {})) == ["MONDAY", "THE MENU SAYS:", "HOLIDAY"]


# Lunch


#: The dishes and the buildings are made up, the way they are written is not: a school with buildings in short, one with a day of its own, one without.
MENUS = {
    "first": [
        (["WG Ribbons with Starballs or Comet Dust, WG Ring, Leaves", "Moss Box"], ["RIBBONS", "WITH STARBALLS"]),
        (["A/B/C Filled Star Twigs, Dip", "D/E/F Moon Puffs, Dip"], []), (["MAY MANAGERS' CHOICE:  ACORN: Comets, Rings, BIRCH: Clouds"], [])],
    "second": [
        (["MOON SLAB BAR: Smooth or Bumpy Slab on WG Cloud"], ["MOON SLAB BAR"]), (["Acorn:  Star Puffs, Dots", "Birch:  Moon Puffs"], []),
        (["Fluffy Cloud & Stardust, Comet Ring"], ["FLUFFY CLOUD", "& STARDUST"])],
    "third": [(["Ribbon Bar:  WG Loops or Rings, Diced Moon"], ["RIBBON BAR"]), (["Star Twigs, Dip"], ["STAR TWIGS"]), (["Manager's Choice Comet Day  (many)"], [])],
}  # fmt: skip


@pytest.mark.parametrize("name", MENUS)
def test_a_lunch_that_nobody_can_read_takes_nothing_else_along(name: str) -> None:
    for choices, dish in MENUS[name]:
        card = said(school(OPEN, events=(SOCCER,), ours=menu(*choices)).offer(NOW, {}))
        assert card[0] == LEAVE and card[-1] == "y.4PM...........SOCCER"
        assert [row.removeprefix("g").removeprefix(".LUNCH").strip(".").replace(".", " ") for row in card[1:-1]] == dish
        assert all(row.startswith("g") for row in card[1:-1])


def test_if_there_is_too_much_the_lunch_goes_first_and_then_the_rest_is_counted() -> None:
    def at(hour: int, title: str) -> Event:
        return Event(title, NOW.replace(hour=hour, minute=0), NOW.replace(hour=hour + 1))

    rain, lunch = Weather("Rainy", 50, 60, 40, 50, 3, NOW), menu("Star Puffs")
    assert said(school(OPEN, events=(at(15, "Library books and gym shoes"),), weather=rain, ours=lunch).offer(NOW, {})) == [
        LEAVE, "g.LUNCH.....STAR.PUFFS", "o.WEAR.....RAIN.JACKET", "y.3PM....LIBRARY.BOOKS", "y........AND.GYM.SHOES"]
    clubs = tuple(at(hour, f"Club {hour}") for hour in range(12, 18))
    assert [row[:4] for row in said(school(OPEN, events=clubs[:4], weather=rain, ours=lunch).offer(NOW, {}))[1:]] == ["o.WE", "y.12", "y.1P", "y.2P", "y.3P"]
    assert said(school(OPEN, events=clubs, weather=rain, ours=lunch).offer(NOW, {}))[4:] == ["y.2PM..........CLUB.14", ".......+3.MORE........"]


def test_the_same_event_in_two_calendars_is_named_once() -> None:
    assert said(school(OPEN, events=(SOCCER, SOCCER, Event("Soccer", SOCCER.start, SOCCER.end + DAYS))).offer(NOW, {})) == [LEAVE, "y.4PM...........SOCCER"]


# What to wear


@pytest.mark.parametrize("today, now, wear", [("Clear", 50, ""), ("Clear", 35, "HAT, GLOVES"), ("Snowy", 20, "BOOTS, MITTENS"), ("Rainy", 20, "RAIN JACKET")])
def test_what_to_wear(today: str, now: int, wear: str) -> None:
    card = told(school(OPEN, weather=Weather("Clear", now, None, None, None, None, NOW, today)).offer(NOW, {}))
    assert [row.removeprefix("WEAR").strip() for row in card if "WEAR" in row] == [wear] * bool(wear)


def test_without_the_weather_nobody_is_told_what_to_wear() -> None:
    assert "WEAR" not in "".join(told(school(OPEN).offer(NOW, {})))


@pytest.mark.parametrize("today, sky, wet, by_hour, wear", [
    ("Rainy", "Clear", None, True, ""), ("Cloudy", "Clear", (14, "Heavy rain"), True, "RAIN JACKET"), ("Cloudy", "Rainy", None, True, "RAIN JACKET"),
    ("Snowy", "Clear", None, True, "BOOTS, MITTENS"), ("Rainy", "Clear", (22, "Rainy"), True, ""), ("Rainy", "Clear", (22, "Rainy"), False, ""),
    ("Snowy", "Clear", (22, "Snowy"), True, ""), ("Rainy", "Clear", (16, "Rainy"), True, ""), ("Rainy", "Clear", (15, "Rainy"), True, "RAIN JACKET"),
])  # fmt: skip
def test_only_what_comes_before_school_is_over(today: str, sky: str, wet: tuple[int, str] | None, by_hour: bool, wear: str) -> None:
    """The night's rain is over, but the snow of the night still lies there."""
    comes = (NOW.replace(hour=wet[0], minute=0), wet[1]) if wet else None
    card = told(school(OPEN, weather=Weather(sky, 50, None, None, None, None, NOW, today, comes, by_hour)).offer(NOW, {}))
    assert [row.removeprefix("WEAR").strip() for row in card if "WEAR" in row] == [wear] * bool(wear)


def test_nothing_that_is_less_important_covers_the_school_card_before_it_is_time_to_leave() -> None:
    source = school(OPEN, events=(all_day("Robo’s 7th birthday"), all_day("Book fair")), weather=Weather("Clear", 50, 60, 40, 50, 3, NOW, "Rainy"))
    source.departures, house = [Departure(time(8, 10))], source.house
    day = Day([Clock(), WeatherSource(house), Birthday(house, "family", "Family"), Today(house, "family", "Family"), Quote(), Riddle(), source])
    day.run(69.75)
    assert day.went_up[-1][0] == 40 and str(day.shown).startswith("school")
    assert [str(key).split()[0] for minute, key, _ in day.went_up if minute < 40] == ["birthday", "weather", "birthday"]


def morning(*starts: int, day: SchoolDay = OPEN) -> list[tuple[float, str]]:
    """What went up from 7:00 on, if something starts so many minutes after. It is time to leave at 7:30."""
    source = school(day, events=tuple(Event(f"Event {start}", MORNING + timedelta(minutes=start), MORNING + DAYS / 2) for start in starts))
    shown = Day([Clock(), source, Reminder(source.house, "family")])
    shown.run(50)
    return [(minute, str(key).split()[0]) for minute, key, _ in shown.went_up]


@pytest.mark.parametrize("starts, then", [
    ([30], [(30, "clock")]), ([33], [(30, "reminder"), (33, "clock")]), ([36], [(30, "reminder"), (35, "clock")]),
    ([39, 40], [(30, "reminder"), (35, "reminder"), (40, "clock")])])
def test_in_the_last_ten_minutes_nothing_covers_when_to_leave(starts: list[int], then: list[tuple[float, str]]) -> None:
    """The reminder comes after it if there is still something to remember."""
    ups = morning(*starts)
    early = [up for up in ups if up[0] < 30]
    assert early[-1][1] == "school" and early[-1][0] <= 20 and ups[len(early) :] == then


@pytest.mark.parametrize("sure", [True, False])
def test_the_card_can_be_there_for_longer_than_half_an_hour(sure: bool) -> None:
    """Also if at first nobody knows for certain when to leave."""
    source = school(OPEN, events=(Event("Piano", MORNING + timedelta(minutes=36), MORNING + DAYS / 2),), ours=menu("Star Puffs", notice="" if sure else "No School"))
    source.before = timedelta(minutes=50)
    day = Day([Clock(), source, Reminder(source.house, "family")])
    day.look(MORNING - timedelta(minutes=20))
    day.run(35)
    source.house.menus = {**source.house.menus, "ours": menu("Star Puffs")}
    day.run(24)
    assert [(minute, str(key).split()[0]) for minute, key, _ in day.went_up] == [(-20, "school"), (6, "reminder"), (11, "school"), (30, "reminder"), (35, "clock")]


def test_these_are_ten_minutes_and_no_more() -> None:
    assert morning(29) == [(0, "reminder"), (5, "school"), (19, "reminder"), (20, "school"), (30, "clock")]


def test_if_somebody_says_that_there_is_no_school_nothing_is_held_back() -> None:
    source = school(OPEN, events=(Event("Piano", MORNING + timedelta(minutes=33), MORNING + DAYS / 2),))
    source.house.no_school = NoSchool(MORNING, True)
    day = Day([Clock(), source, Reminder(source.house, "family")])
    day.run(35)
    assert [minute for minute, _, why in day.went_up if why == Why.REMINDER] == [3, 23]


def test_the_school_card_comes_back_after_each_reminder() -> None:
    """What only takes turns comes back once. This one has something to say until its end."""
    assert morning(32, 42)[:5] == [(0, "school"), (2, "reminder"), (7, "school"), (12, "reminder"), (17, "school")]


def test_a_card_that_does_not_say_when_to_leave_lets_a_reminder_pass() -> None:
    for day, minute in ((SchoolDay(False, "No School"), 27), (SchoolDay(True, "Star Day"), 27), (SchoolDay(True, "Early Release"), 30)):
        assert (minute, "reminder") in morning(37, day=day)


@pytest.mark.parametrize("notice, later, goes_up", [("", "No School", 27), ("No School", "", 30)])
def test_what_the_calendars_say_now_counts_and_not_what_they_said_when_the_card_went_up(notice: str, later: str, goes_up: int) -> None:
    source = school(OPEN, events=(Event("Piano", MORNING + timedelta(minutes=37), MORNING + DAYS / 2),), ours=menu("Star Puffs", notice=notice))
    day = Day([Clock(), source, Reminder(source.house, "family")])
    day.run(15)
    source.house.menus = {**source.house.menus, "ours": menu("Star Puffs", notice=later)}
    day.run(20)
    assert goes_up in [minute for minute, _, why in day.went_up if why == Why.REMINDER]


@pytest.mark.parametrize("unread, day, error", [
    ("school", OPEN, True), ("family", OPEN, True), ("menus", OPEN, False), ("weather", OPEN, False), ("menus", SchoolDay(False, "Star Day"), True)])
def test_what_nobody_has_read_yet_is_unknown_and_not_over(unread: str, day: SchoolDay, error: bool) -> None:
    """After a new start: when to leave needs the calendars, and that there is no school needs the kitchen too. Without the rest it says less."""
    source = school(day)
    source.house.unread = frozenset({unread})
    if error:
        with pytest.raises(Unread):
            source.offer(NOW, {})
    else:
        assert "LEAVE 7:30" in told(source.offer(NOW, {}))[0]
