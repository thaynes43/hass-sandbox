"""What every source promises, and what each of today's sources shows."""

from __future__ import annotations

import random
from collections.abc import Callable
from datetime import datetime, time, timedelta

import pytest

from boardkeeper.card import Level, Seen, Setting, Source
from boardkeeper.core import ahead, show
from boardkeeper.flaps import EMPTY, picture, plain, words
from boardkeeper.house import Event, House, Weather
from boardkeeper.sources.calendar import Agenda, Reminder, Today
from boardkeeper.sources.clock import Clock
from boardkeeper.sources.shelf import Shelf, Thing
from boardkeeper.sources.weather import Weather as WeatherSource
from tests.day import MORNING, Day, message
from tests.test_flaps import rows

HOUR = timedelta(hours=1)
MIDNIGHT = MORNING.replace(hour=0)
THINGS = [Thing(name, name.title(), words(name)) for name in ("one", "two", "three", "four", "five")]

MAKERS: list[Callable[[House], Source]] = [
    lambda house: Clock(),
    WeatherSource,
    lambda house: Agenda(house, "family", "Family"),
    lambda house: Today(house, "family", "Family"),
    lambda house: Reminder(house, "family", "Family"),
    lambda house: Shelf("messages", "Messages", lambda: THINGS),
]


def event(title: str, start: datetime, length: timedelta = HOUR, all_day: bool = False) -> Event:
    return Event(title, start, start + length, all_day)


def family(*events: Event) -> House:
    return House(calendars={"family": events})


def said(source: Source, now: datetime, seen: Seen | None = None) -> list[str]:
    card = source.offer(now, seen or {})
    return [] if card is None else [row.replace("'full stop'", ",").strip(".") for row in rows(card.cells) if row.strip(".")]


@pytest.mark.parametrize("make", MAKERS)
def test_what_every_source_promises(make: Callable[[House], Source]) -> None:
    dice = random.Random(1)
    titles = ["Chess", "A very long title with many words that nobody can read in one go", "Zorblë 🦷", "", "🎄", "x" * 60, "Sir Quacks, 2nd & 3rd"]
    house = House()
    source = make(house)
    offered = 0
    ends: dict[str, datetime] = {}
    levels: dict[str, Level] = {}
    for number in range(4000):
        now = MIDNIGHT + timedelta(minutes=7 * number)
        house.forget(now)
        if number > 100 and number % 10 == 0:
            house.weather = Weather(dice.choice(["Clear", "Snow and rain", "Severe weather", "Something else"]), dice.randint(-30, 110),
                                    dice.choice([None, 100]), dice.choice([None, -20]), dice.choice([None, 100]), dice.choice([None, 3.0, 40.0]), now)
            house.calendars = {"family": tuple(
                event(dice.choice(titles), now + timedelta(minutes=dice.randint(-600, 4000)), all_day=dice.random() < 0.2)
                for _ in range(dice.randint(0, 9)))}
        card = source.offer(now, {})
        assert source.name
        if card is None:
            continue
        offered += 1
        assert card.source == source.key and card.title and card.about
        assert card.fresh_until > now
        assert isinstance(source, Clock | Shelf) or now < ends.setdefault(card.key, card.fresh_until), "the same thing twice"
        again = source.offer(now, {})
        assert again and (again.key, again.cells) == (card.key, card.cells), "the same moment, the same card"
        assert source.draw(card, now, timedelta(0)) == card.cells, "what is offered is what is drawn"
        source.draw(card, card.fresh_until - timedelta(seconds=1), timedelta(0))
        assert levels.setdefault(card.key, card.level) is card.level, "something more important has its own name"
        known, house.weather, house.calendars = (house.weather, house.calendars), None, {}
        source.draw(card, now, timedelta(0))  # it must not fail when the house suddenly knows nothing
        house.weather, house.calendars = known
    assert offered


# The calendar


def test_one_event() -> None:
    assert said(Agenda(family(event("Chess club", MORNING + 5 * HOUR)), "family", "Family"), MORNING) == [
        "CHESS.CLUB", "TODAY.AT.12:00.PM", "IN.5.HOURS"]
    assert said(Agenda(family(event("Chess club", MORNING + 30 * HOUR)), "family", "Family"), MORNING) == ["CHESS.CLUB", "TOMORROW.AT.1:00.PM"]
    assert said(Agenda(family(event("Zoo", MIDNIGHT + 72 * HOUR, all_day=True)), "family", "Family"), MORNING) == ["ZOO", "THURSDAY", "IN.3.DAYS"]


@pytest.mark.parametrize("minutes, words", [
    (479, "IN.8.HOURS"), (150, "IN.2.HOURS"), (119, "IN.115.MIN"), (44, "IN.40.MIN"), (4, "IN.A.MOMENT"), (0, "NOW"), (-14, "NOW")])
def test_how_long_until_then(minutes: int, words: str) -> None:
    assert said(Agenda(family(event("Chess", MORNING + timedelta(minutes=minutes))), "family", "Family"), MORNING)[-1] == words


def test_an_event_that_has_begun_goes_after_fifteen_minutes() -> None:
    agenda = Agenda(family(event("Chess", MORNING)), "family", "Family")
    card = agenda.offer(MORNING, {})
    assert card and agenda.draw(card, MORNING + timedelta(minutes=15), HOUR) is None
    assert agenda.offer(MORNING + timedelta(minutes=15), {}) is None


def test_several_events_stand_under_their_days() -> None:
    house = family(event("Swimming", MORNING + 27 * HOUR), event("Chess club", MORNING + 5 * HOUR), event("Piano", MORNING + 27.5 * HOUR))
    assert said(Agenda(house, "family", "Family"), MORNING) == ["TODAY", "12PM....CHESS.CLUB", "TOMORROW", "10AM....SWIMMING", "10:30AM.PIANO"]


def test_what_does_not_fit_is_counted() -> None:
    house = family(*(event(f"Event {number}", MORNING + number * HOUR) for number in range(1, 10)))
    assert said(Agenda(house, "family", "Family"), MORNING) == ["TODAY", "8AM..EVENT.1", "9AM..EVENT.2", "10AM.EVENT.3", "11AM.EVENT.4", "+5.MORE"]
    house = family(*(event(f"Event {number}", MORNING + number * HOUR) for number in range(1, 6)))
    assert said(Agenda(house, "family", "Family"), MORNING)[-1] == "12PM.EVENT.5"


def test_only_the_next_days() -> None:
    house = family(event("Far away", MORNING + timedelta(days=8)))
    assert said(Agenda(house, "family", "Family"), MORNING) == []
    assert said(Agenda(house, "family", "Family", timedelta(days=10)), MORNING) == ["FAR.AWAY", "TUE.JAN.13.AT.7:00.AM", "IN.8.DAYS"]


def test_a_very_long_title_loses_whole_words_and_says_so() -> None:
    house = family(event("Parent teacher conference about the spring concert and the summer trip to the lake with everybody", MORNING + 5 * HOUR))
    assert said(Agenda(house, "family", "Family"), MORNING)[-1] == "IN.5.HOURS"
    assert any(row.endswith(",,") for row in said(Agenda(house, "family", "Family"), MORNING))
    house = family(event("Parent teacher conference", MORNING + HOUR), event("Chess", MORNING + 2 * HOUR))
    assert said(Agenda(house, "family", "Family"), MORNING)[1:3] == ["8AM.PARENT.TEACHER", "CONFERENCE"]


def test_signs_that_the_board_does_not_have() -> None:
    assert plain("Zorblë’s 🦷 check—up") == "ZORBLE'S CHECK-UP"
    assert said(Agenda(family(event("🎄", MORNING + HOUR)), "family", "Family"), MORNING)[0] == "SOMETHING"


def test_a_reminder_counts_the_minutes_and_comes_once() -> None:
    house = family(event("Chess club", MORNING + HOUR), event("Zoo", MIDNIGHT + 24 * HOUR, all_day=True))
    day = Day([Clock(), Reminder(house, "family", "Family")])
    assert day.run(29.75) == "clock"
    day.run(0.25)
    assert day.state.shown and day.state.shown.card.title == "Chess club" and day.state.shown.card.about == "Starts at 8:00 AM"
    assert rows(day.state.cells)[4] == "o.....IN.30.MIN......o"
    day.run(2)
    assert rows(day.state.cells)[4] == "o.....IN.28.MIN......o"
    assert day.run(4) == "clock" and day.run(60) == "clock"


def test_no_word_in_a_title_is_taken_for_a_mark_of_the_program() -> None:
    day = Day([Clock(), Reminder(family(event("Film shown outside", MORNING + HOUR)), "family", "Family")])
    assert "Film shown outside" in str(day.run(30))
    assert day.run(4.75) != "clock" and day.run(60) == "clock"


def test_a_reminder_of_an_event_that_was_moved_goes_and_comes_again_at_its_time() -> None:
    house = family(event("Chess club", MORNING + HOUR))
    day = Day([Clock(), Reminder(house, "family", "Family")])
    day.run(31)
    house.calendars = {"family": (event("Chess club", MORNING + 3 * HOUR),)}
    assert day.run(0.25) == "clock"
    day.run(119)
    assert len([1 for _, key, _ in day.went_up if key and key.startswith("reminder")]) == 2


def test_what_starts_together_is_one_reminder_and_the_next_one_is_not_forgotten() -> None:
    house = family(event("Chess club", MORNING + HOUR), event("Piano", MORNING + HOUR), event("Bus", MORNING + HOUR + timedelta(minutes=10)))
    day = Day([Clock(), Reminder(house, "family", "Family")])
    day.run(31)
    assert day.state.shown and day.state.shown.card.title == "Chess club and Piano"
    day.run(35)
    assert [round(minute) for minute, _, _ in day.went_up] == [0, 30, 35, 40, 45]


def test_a_birthday_is_shown_on_its_day_and_not_only_before() -> None:
    house = family(event("Grandpa’s birthday", MIDNIGHT + 24 * HOUR, 24 * HOUR, all_day=True))
    assert said(Agenda(house, "family", "Family"), MORNING) == ["GRANDPA'S.BIRTHDAY", "TOMORROW"]
    assert said(Today(house, "family", "Family"), MORNING) == []
    assert said(Today(house, "family", "Family"), MORNING + 24 * HOUR) == ["TODAY", "GRANDPA'S.BIRTHDAY"]
    assert said(Today(house, "family", "Family"), MORNING + 38 * HOUR) == []
    assert said(Agenda(house, "family", "Family"), MORNING + 24 * HOUR) == []


def test_what_belongs_to_the_whole_day_stands_first_under_today() -> None:
    house = family(event("Chess club", MORNING + HOUR), event("Grandpa’s birthday", MIDNIGHT, 24 * HOUR, all_day=True),
                   event("Book fair", MIDNIGHT - 24 * HOUR, 72 * HOUR, all_day=True), event("Zoo", MIDNIGHT - 24 * HOUR, 24 * HOUR, all_day=True))  # fmt: skip
    assert said(Agenda(house, "family", "Family"), MORNING) == ["TODAY", "BOOK.FAIR", "GRANDPA'S.BIRTHDAY", "8AM.CHESS.CLUB"]


def test_a_long_title_gets_the_room_of_the_columns_then_a_second_line_and_only_then_is_cut() -> None:
    piano = event("Piano", MORNING + 8.5 * HOUR)
    assert said(Agenda(family(event("Library", MORNING + HOUR), piano), "family", "Family"), MORNING) == ["TODAY", "8AM....LIBRARY", "3:30PM.PIANO"]
    assert said(Agenda(family(event("Library books", MORNING + HOUR), piano), "family", "Family"), MORNING) == ["TODAY", "8AM....LIBRARY.BOOKS", "3:30PM.PIANO"]
    assert said(Agenda(family(event("Library books back", MORNING + HOUR), piano), "family", "Family"), MORNING) == [
        "TODAY", "8AM.LIBRARY.BOOKS", "BACK", "3:30PM.PIANO"]
    long = event("Swimming competition of every school in town", MORNING + HOUR)
    assert said(Agenda(family(long, piano), "family", "Family"), MORNING) == ["TODAY", "8AM.SWIMMING", "COMPETITION.OF,,", "3:30PM.PIANO"]
    assert said(Agenda(family(event("Swimmingcompetition", MORNING + HOUR), piano), "family", "Family"), MORNING) == [
        "TODAY", "8AM", "SWIMMINGCOMPETITION", "3:30PM.PIANO"]


def test_a_reminder_rather_loses_its_empty_line_than_a_word() -> None:
    house = family(event("Library books and gym shoes", MORNING + HOUR / 2))
    assert said(Reminder(house, "family", "Family"), MORNING) == [
        "o" * 22, "o...LIBRARY.BOOKS....o", "o...AND.GYM.SHOES....o", "o.....AT.7:30.AM.....o", "o.....IN.30.MIN......o", "o" * 22]


def test_an_hour_in_the_day_is_no_birthday_and_a_birthday_does_not_start_soon() -> None:
    house = family(event("Chess club", MORNING - HOUR, 3 * HOUR), event("Grandpa’s birthday", MIDNIGHT + 24 * HOUR, 24 * HOUR, all_day=True))
    assert said(Today(house, "family", "Family"), MORNING) == []
    assert said(Reminder(house, "family", "Family"), MIDNIGHT + 24 * HOUR - HOUR / 4) == []


def test_a_calendar_comes_again_only_after_its_rest() -> None:
    """The old program put it up with every new text."""
    agenda = Agenda(family(event("Chess club", MORNING + 11 * HOUR)), "family", "Family")
    day = Day([Clock(), agenda], {agenda.key: Setting(rest=timedelta(hours=4))})
    day.run(9 * 60)
    assert [round(minute) for minute, key, _ in day.went_up if key and key.startswith("agenda")] == [10, 280]


# The weather


def test_the_weather() -> None:
    source = WeatherSource(House(Weather("Partly cloudy", 68, 72, 55, 45, 8.0, MORNING)))
    assert said(source, MORNING.replace(minute=30)) == [
        "yyyyyyyyyyyyyyyyyyyyyy", "PARTLY.CLOUDY", "NOW.o68°", "HI.o72°..LO.y55°", "WIND.yy..HUMID.45%", "yyyyyyyyyyyyyyyyyyyyyy"]


def test_the_weather_is_never_old_and_has_its_time() -> None:
    house = House(Weather("Clear", 68, 72, 55, 45, 8.0, MORNING))
    source = WeatherSource(house, [(time(7, 15), time(10))], 60)
    day = Day([Clock(), source])
    assert day.run(14.75) == "clock"
    day.run(0.25)
    assert day.state.shown and day.state.shown.card.about == "From 7:15 AM"
    day.send(message("hello", 30))
    house.weather = Weather("Rainy", 50, 72, 55, 45, 8.0, day.now)
    day.run(31)
    assert "RAINY" in "".join(rows(day.state.cells))
    house.forget(day.now + timedelta(minutes=80))
    assert house.weather
    house.forget(day.now + 2 * HOUR)
    assert day.run(0.25) == "clock"


def test_the_weather_of_the_afternoon_is_known_in_the_morning_to_come() -> None:
    house = House(Weather("Clear", 68, 72, 55, 45, 8.0, MORNING))
    day = Day([Clock(), WeatherSource(house)])
    day.run(1)
    told = [state.at.astimezone(MORNING.tzinfo).hour for state in ahead(day.state, MORNING + 12 * HOUR, day.awake, day.sources, {})
            if state.shown and state.shown.card.source == "weather"]
    assert told == [7, 15]
    day.run(40)
    assert [round(minute) for minute, _, _ in day.went_up] == [0, 10, 30]  # over well before anybody leaves


# The shelf


def test_nothing_from_a_shelf_comes_again_before_all_have_been_there() -> None:
    shelf = Shelf("messages", "Messages", lambda: THINGS, minutes=10)
    day = Day([Clock(), shelf], {"messages": Setting(rest=timedelta(minutes=80))})
    day.run(24 * 60)
    ups = [(minute, key) for minute, key, _ in day.went_up if key and key != "clock"]
    first, second = [key for minute, key in ups if minute < 18 * 60], [key for minute, key in ups if minute >= 18 * 60]
    assert len(first) == len(set(first)) == 5 and second == first[: len(second)] and second


def test_nothing_from_a_shelf_comes_twice_in_a_day() -> None:
    day = Day([Clock(), Shelf("messages", "Messages", lambda: THINGS[:1], minutes=10)])
    day.run(20 * 60)
    ups = [minute for minute, key, _ in day.went_up if key != "clock"]
    assert len(ups) == 2 and 18 * 60 <= ups[1] - ups[0] <= 19 * 60


def test_the_order_is_another_one_on_another_day() -> None:
    first = {card.key for day in range(40) if (card := Shelf("messages", "Messages", lambda: THINGS).offer(MORNING + day * 24 * HOUR, {}))}
    assert len(first) == 5


def test_a_thing_that_shows_nothing_does_not_stop_the_shelf() -> None:
    things = [Thing(str(number), str(number), EMPTY if number else words("something")) for number in range(6)]
    day = Day([Clock(), Shelf("messages", "Messages", lambda: things)])
    assert day.run(15) == "messages 0"


def test_what_somebody_looked_at_counts_as_seen_and_is_drawn_as_it_is_on_the_shelf() -> None:
    things = [Thing("one", "One", words("one")), Thing("two", "Two", words("two"))]
    shelf = Shelf("pictures", "Pictures", lambda: things)
    day = Day([Clock(), shelf])
    day.run(1)
    card = shelf.offer(day.now, day.state.seen)
    assert card
    day.state = show(day.state, card, 5)
    day.look()
    things[:] = [Thing("one", "One", picture(["r" * 22] * 6)), Thing("two", "Two", picture(["r" * 22] * 6))]
    day.run(0.25)
    assert rows(day.state.cells)[0] == "r" * 22
    day.run(16)
    assert day.state.shown and day.state.shown.card.source == "pictures" and day.state.shown.card.key != card.key


def test_what_is_taken_off_the_shelf_leaves_the_board() -> None:
    things = [THINGS[0]]
    day = Day([Clock(), Shelf("pictures", "Pictures", lambda: things)])
    assert day.run(15) == "pictures one"
    things.clear()
    assert day.run(0.25) == "clock"
