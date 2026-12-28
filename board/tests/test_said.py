"""The events are read from the cards as both programs draw them. The new ones come from the real sources here."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, time, timedelta

import pytest

from boardkeeper.card import Source
from boardkeeper.flaps import EMPTY, SIGNS, table
from boardkeeper.house import Event, House, SchoolDay
from boardkeeper.said import Said, events, in_full, same
from boardkeeper.sources.birthday import Birthday
from boardkeeper.sources.calendar import Agenda, Reminder, Today
from boardkeeper.sources.school import School
from boardkeeper.sources.sleeps import Sleeps
from boardkeeper.store import Hung
from tests.day import MORNING, ZONE

MONDAY, FOUR = MORNING.date(), time(16)
DAY = timedelta(days=1)


def old(title: str, when: str = "4:00 PM MON", left: str = "9 HRS", at: datetime = MORNING) -> Hung:
    """As the old program draws an event: the title in two lines, then the time. A sign that it does not know is empty."""
    first, _, second = "".join(sign if sign in SIGNS or sign == "\n" else " " for sign in title.upper()).partition("\n")
    return Hung(at, "a", "calendar_summary_family", "Calendar", "", "", table([line.center(22).rstrip() for line in ("", first, second, "", when, left)]))


def new(source: Source, at: datetime = MORNING) -> Hung:
    card = source.offer(at, {})
    assert card
    return Hung(at, card.key, card.source, card.title, card.about, "", card.cells)


def house(*told: tuple[str, float | date]) -> House:
    """Titles with the hour of this Monday, or with a whole day."""
    midnight = datetime.combine(MONDAY, time(), ZONE)
    return House(calendars={"family": tuple(
        Event(title, datetime.combine(at, time(), ZONE), datetime.combine(at + DAY, time(), ZONE), all_day=True) if isinstance(at, date)
        else Event(title, midnight + timedelta(hours=at), midnight + timedelta(hours=at + 1)) for title, at in told)})  # fmt: skip


@pytest.mark.parametrize("card, said", [
    (old("Chess club"), Said("CHESS CLUB", MONDAY, FOUR)),
    (old("A very long title that\ngoes on"), Said("A VERY LONG TITLE THAT GOES ON", MONDAY, FOUR)),
    (old("Chess club", "10:30 AM WED", "51 HRS"), Said("CHESS CLUB", MONDAY + 2 * DAY, time(10, 30))),
    (old("Chess club", "9:15 AM SUN", "146 HRS"), Said("CHESS CLUB", MONDAY + 6 * DAY, time(9, 15))),
    (old("Robo's 5th birthday", "12:00 AM MON", "TODAY"), Said("ROBO'S 5TH BIRTHDAY", MONDAY)),
    (old("Chess club", "11:50 PM MON", "20 MIN AGO", MORNING + 17.2 * timedelta(hours=1)), Said("CHESS CLUB", MONDAY, time(23, 50))),
    (old("Chess club", "11:58 PM MON", "NOW", MORNING + 17.01 * timedelta(hours=1)), Said("CHESS CLUB", MONDAY, time(23, 58))),
    (old("Chess club", "12:12 AM TUE", "NOW", MORNING + 16.8 * timedelta(hours=1)), Said("CHESS CLUB", MONDAY + DAY, time(0, 12))),  # it hung there at midnight
    (old("Chess club", "12:12 AM TUE", "20 MIN AGO", MORNING + 16.8 * timedelta(hours=1)), Said("CHESS CLUB", MONDAY + DAY, time(0, 12))),
    (old("Chess club", "11:50 PM SUN", "20 MIN AGO", MORNING - 6.8 * timedelta(hours=1)), Said("CHESS CLUB", MONDAY - DAY, time(23, 50))),
    (old("Chess club", "4:00 PM MON", "NOW", MORNING + 9.01 * timedelta(hours=1)), Said("CHESS CLUB", MONDAY, FOUR)),
    (old("Chess club", "", "9 HRS"), Said("CHESS CLUB", None))])
def test_the_old_one_has_one_event_on_a_card(card: Hung, said: Said) -> None:
    assert events(card, ZONE) == [said]


def test_how_many_more_there_are_is_no_event() -> None:
    more = Hung(MORNING, "a", "calendar_summary_family", "Calendar", "", "", table(["", "", "       +3 MORE", "   EVENTS UPCOMING"]))
    assert events(more, ZONE) == []
    for last in (" +2 more", " +2 more, +13 later", " +13 on later days"):
        ours = Hung(MORNING, "a", "agenda family", "Family: what comes", "", "", table(["Today", " 4PM Chess club", last]))
        assert [one.text for one in events(ours, ZONE)] == ["CHESS CLUB"]


def test_a_table_has_each_event_with_its_day_and_its_hour() -> None:
    card = new(Agenda(house(("Swim meet", 17.5), ("Chess club", 40), ("Zoo", MONDAY + DAY)), "family", "Family"))
    assert events(card, ZONE) == [Said("SWIM MEET", MONDAY, time(17, 30)), Said("ZOO", MONDAY + DAY), Said("CHESS CLUB", MONDAY + DAY, FOUR)]


def test_a_title_in_two_lines_and_what_has_no_room() -> None:
    card = new(Agenda(house(("The spring concert of the school", 17), *((f"Event {n}", 41 + n) for n in range(4)), ("Zoo", 60)), "family", "Family"))
    assert events(card, ZONE) == [Said("THE SPRING CONCERT OF THE..", MONDAY, time(17)), Said("EVENT 0", MONDAY + DAY, time(17))]


@pytest.mark.parametrize("at, day, hour", [(17, MONDAY, time(17)), (43.5, MONDAY + DAY, time(19, 30)), (90, MONDAY + 3 * DAY, time(18)), (MONDAY + 4 * DAY, MONDAY + 4 * DAY, None),
                                           (175, MONDAY + 7 * DAY, time(7))])  # fmt: skip
def test_a_single_event_has_its_day_below(at: float | date, day: date, hour: time | None) -> None:
    assert events(new(Agenda(house(("The spring concert of the school", at)), "family", "Family")), ZONE) == [Said("THE SPRING CONCERT OF THE SCHOOL", day, hour)]


@pytest.mark.parametrize("title", ["Big Day 12", "Pay Zoe 20", "Zoo Day 5", "Friday", "Tomorrow", "Congratulations-party Friday"])
def test_a_title_that_looks_like_a_day_is_none(title: str) -> None:
    for at, day, hour in ((17, MONDAY, time(17)), (MONDAY + 4 * DAY, MONDAY + 4 * DAY, None), (MONDAY + DAY, MONDAY + DAY, None)):
        assert events(new(Agenda(house((title, at)), "family", "Family")), ZONE) == [Said(title.upper(), day, hour)]


@pytest.mark.parametrize("title", ["Big Day 12", "Friday", "Tomorrow"])
def test_a_title_in_a_table_is_no_day_either(title: str) -> None:
    card = new(Agenda(house((title, 17), (title, MONDAY + DAY)), "family", "Family"))
    assert events(card, ZONE) == [Said(title.upper(), MONDAY, time(17)), Said(title.upper(), MONDAY + DAY)]


@pytest.mark.parametrize("row", ["BIG DAY 12", "BIG JAN 12", "MON DAY 12"])
def test_what_only_looks_like_a_day_is_no_error(row: str) -> None:
    assert events(Hung(MORNING, "a", "agenda family", "", "", "", table([row, " 4PM CHESS CLUB"])), ZONE) == []


def test_a_card_that_only_says_how_many_there_are_tells_of_none() -> None:
    long = [f"{number} spring concert of the whole school" for number in ("First", "Second", "Third", "Fourth", "Fifth", "Sixth")]
    for source in (Reminder(house(*((title, 7.5) for title in long)), "family", "Family"), Today(house(*((title, MONDAY) for title in long)), "family", "Family")):
        assert events(new(source), ZONE) == []
    assert events(new(Reminder(house(("3 events", 7.5)), "family", "Family")), ZONE) == [Said("3 EVENTS", MONDAY, time(7, 30))]


def test_a_day_with_the_name_of_its_month_is_in_the_next_year() -> None:
    december = datetime(2026, 12, 29, 9, tzinfo=ZONE)
    card = Hung(december, "a", "agenda family", "", "", "", table(["TUE JAN 5", " 4PM CHESS CLUB"]))
    assert events(card, ZONE) == [Said("CHESS CLUB", date(2027, 1, 5), FOUR)]


def test_a_card_with_several_titles_tells_of_each() -> None:
    card = new(Reminder(house(("Chess club", 7.5), ("Rock and roll", 7.5)), "family", "Family"))
    assert card.title == "Chess club · Rock and roll" and events(card, ZONE) == [Said("CHESS CLUB", MONDAY, time(7, 30)), Said("ROCK AND ROLL", MONDAY, time(7, 30))]
    home = house(("Clean the filters of the pool and the hot tub (monthly)", MONDAY), ("Zoo", MONDAY), ("Robo's 5th birthday", MONDAY), ("Noodle's birthday", MONDAY))
    card = new(Today(home, "family", "Family"))
    assert events(card, ZONE) == [Said("CLEAN THE FILTERS OF THE POOL AND THE HOT TUB (MONTHLY)", MONDAY), Said("ZOO", MONDAY)]
    assert events(new(Birthday(home, "family", "Family")), ZONE) == [Said("ROBO'S 5TH BIRTHDAY", MONDAY), Said("NOODLE'S BIRTHDAY", MONDAY)]
    assert events(replace(card, title="Family: today"), ZONE) == [Said(row, MONDAY) for row in ("CLEAN THE FILTERS", "OF THE POOL AND THE", "HOT TUB (MONTHLY)", "ZOO")]
    assert events(new(Today(house(("", MONDAY)), "family", "Family")), ZONE) == [Said("SOMETHING", MONDAY)]


def test_a_reminder_before_midnight_is_of_the_next_day() -> None:
    late = MORNING + timedelta(hours=16, minutes=45)
    assert events(new(Reminder(house(("Fireworks", 24)), "family", "Family"), late), ZONE) == [Said("FIREWORKS", MONDAY + DAY, time())]
    assert events(new(Reminder(house(("Chess club", 7.5)), "family", "Family")), ZONE) == [Said("CHESS CLUB", MONDAY, time(7, 30))]


def test_a_birthday_and_the_nights_until_something() -> None:
    home = house(("Robo's 5th birthday", MONDAY), ("Zoo!", MONDAY + 3 * DAY))
    assert events(new(Birthday(home, "family", "Family")), ZONE) == [Said("ROBO'S 5TH BIRTHDAY", MONDAY)]
    assert events(new(Sleeps(home, "family")), ZONE) == [Said("ZOO!", MONDAY + 3 * DAY)]


def test_the_school_card_has_events_too() -> None:
    home = house(("Robo's 7th birthday", MONDAY), ("The spring concert of the school", 17), ("Chess club", 40))
    home.school = {MONDAY: SchoolDay(True), MONDAY + DAY: SchoolDay(True)}
    school = School(home, "family", time(7, 30))
    assert {(one.text, one.day, one.at, one.own) for one in events(new(school), ZONE)} == {
        ("ROBO'S 7TH BIRTHDAY", MONDAY, None, False), ("THE SPRING CONCERT OF THE..", MONDAY, time(17), False)}
    assert events(new(school, MORNING + 11.8 * timedelta(hours=1)), ZONE)[-1] == Said("CHESS CLUB", MONDAY + DAY, FOUR, own=False)


def test_what_is_not_about_the_calendar_has_no_events() -> None:
    assert events(Hung(MORNING, "a", "quote", "Chess club", "", "", table(["MONDAY", " 4PM CHESS CLUB"])), ZONE) == []


@pytest.mark.parametrize("one, other, is_it", [
    ("Chess club", "chess club", True), ("Soccer practice", "Piano practice", False), ("Dentist Robo", "Dentist Zoe", False), ("Pick up Robo", "Pick up Zoe", False),
    ("Dentist", "Dentist Robo", True), ("The spring concert of", "The spring concert of the school", True), ("Café with Zoë", "Café with Zoë", True), ("Époque", "Époque", True),
    ("Robo\u2019s birthday", "Robo\u2019s birthday", True), ("PT", "PT", True), ("PT", "UT", False), ("May", "May", True), ("Go to LA", "Go to LA", True), ("Go to LA", "Go to SF", False),
    ("Room 12", "Room 14", False), ("Game 1", "Game 12", False), ("Robo\u2019s party with the\nwhole class of the", "Robo\u2019s party with the whole class of the school", True), ("Vitamin C", "Vitamin D", False), ("Art", "Arthur", False)])
def test_the_words_say_whether_it_is_the_same(one: str, other: str, is_it: bool) -> None:
    before, after = events(old(one), ZONE), events(Hung(MORNING, "a", "reminder", other, "At 4:00 PM", "", EMPTY), ZONE)
    assert same(replace(before[0], at=None), after[0]) is same(replace(after[0], at=None), before[0]) is is_it


def test_the_day_and_the_hour_say_it_too() -> None:
    assert not same(Said("CHESS", MONDAY), Said("CHESS", MONDAY + DAY)) and same(Said("CHESS", MONDAY), Said("CHESS", None))
    assert same(Said("CHESS", MONDAY, FOUR), Said("CHESS", MONDAY, time(17)))  # that is another hour of the same
    short, long = Said("HOT TUB FILTER CLEAN", MONDAY, FOUR), Said("CLEAN THE FILTERS OF THE TUB AND RINSE", MONDAY, FOUR)
    assert same(short, long) and not same(short, Said(long.text, MONDAY, time(17))) and not same(Said(short.text, MONDAY), Said(long.text, MONDAY))
    assert not same(Said("ROBO CHESS CLUB FINAL", MONDAY, FOUR), Said("ROBO CHESS CLUB PARTY", MONDAY, FOUR))  # both fit in a row, so neither is made shorter
    assert same(Said("CLEAN IN A TUB", MONDAY, FOUR), long) and not same(Said("WITH THE", MONDAY, FOUR), long)  # small words neither count nor are they asked for
    assert not same(Said("!", MONDAY), Said("CHESS", MONDAY))  # nobody can say what it is, so it is named


@pytest.mark.parametrize("one, other, longer", [
    ("CHESS CLUB", "CHESS CLUB", "CHESS CLUB"), ("THE SPRING CONCERT..", "THE SPRING CONCERT OF THE SCHOOL", "THE SPRING CONCERT OF THE SCHOOL"),
    ("THE SPRING CONCERT OF THE..", "THE SPRING CONCERT..", "THE SPRING CONCERT OF THE.."), ("THE SPRING CONCERT OF THE..", "THE SPRING", None),
    ("DENTIST", "DENTIST ZOE", None), ("THE SPRING CONCERT..", "THE SPRING CONCERT 5", "THE SPRING CONCERT 5"), ("DENTIST ROBO..", "DENTIST ZOE AND SO ON", None)])
def test_a_title_that_is_cut_is_the_same_event_as_the_one_in_full(one: str, other: str, longer: str | None) -> None:
    for first, second in ((one, other), (other, one)):
        found = in_full(Said(first, MONDAY, FOUR), Said(second, MONDAY, FOUR))
        assert (found and found.text) == longer
        assert in_full(Said(first, MONDAY, FOUR), Said(second, MONDAY)) is in_full(Said(first, MONDAY), Said(second, MONDAY + DAY)) is None
