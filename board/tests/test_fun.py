"""The riddle with the late answer, the quote of the day, birthdays, the nights before and the surprise."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, time, timedelta
from itertools import groupby, pairwise

import pytest

from boardkeeper.card import Card, Level, Seen, Setting, Source
from boardkeeper.content import lines
from boardkeeper.core import show, surprise
from boardkeeper.flaps import COLUMNS, plain, words, wrap
from boardkeeper.house import Event, House
from boardkeeper.letters import large
from boardkeeper.sources.birthday import Birthday
from boardkeeper.sources.calendar import Today
from boardkeeper.sources.clock import Clock
from boardkeeper.sources.quote import Quote
from boardkeeper.sources.riddle import Riddle
from boardkeeper.sources.shelf import Shelf, Thing
from boardkeeper.sources.sleeps import Sleeps
from tests.day import MORNING, Day, message
from tests.test_flaps import rows

RIDDLES = (("What has hands but cannot clap?", "A clock"),)
DAYS = timedelta(days=1)
MIDNIGHT = MORNING.replace(hour=0)


def last_row(day: Day) -> str:
    return rows(day.state.cells)[5].strip(".")


def test_the_answer_comes_at_the_time_that_was_said() -> None:
    day = Day([Clock(), Riddle(RIDDLES)])
    day.run(10)
    assert rows(day.state.cells)[:4] == [".....vv.RIDDLE.vv.....", "......................", "....WHAT.HAS.HANDS....", "...BUT.CANNOT.CLAP?..."]
    assert last_row(day) == "ANSWER.AT.7:20"
    day.run(9.75)
    assert last_row(day) == "ANSWER.AT.7:20"
    day.run(0.25)
    assert day.now.time() == time(7, 20) and last_row(day) == "ggg.A.CLOCK.ggg"
    assert day.run(4.75) == f"riddle {RIDDLES[0][0]}"
    assert day.run(0.25) == "clock"


def test_an_answer_never_comes_without_its_question() -> None:
    """A message covers the riddle for longer than the answer would have taken."""
    day = Day([Clock(), Riddle(RIDDLES)])
    day.run(15)
    day.send(message("dinner", 20))
    day.run(20)
    assert last_row(day) == "ANSWER.AT.7:40"
    day.run(5)
    assert last_row(day) == "ggg.A.CLOCK.ggg"


def test_a_short_look_at_a_riddle_has_its_answer_too() -> None:
    riddle = Riddle(RIDDLES)
    day = Day([Clock(), riddle], {"riddle": Setting(hours=(time(15), time(16)))})
    day.run(1)
    card = riddle.offer(day.now, {})
    assert card
    day.state = show(day.state, card, 3)
    day.run(1)
    assert last_row(day) == "ANSWER.AT.7:03"
    day.run(1.25)
    assert last_row(day) == "ggg.A.CLOCK.ggg"
    day.run(5)
    day.state = show(day.state, card, 1)  # the answer has only the last seconds, and they are its own
    day.run(0.75)
    assert last_row(day) == "ggg.A.CLOCK.ggg"


def test_every_riddle_fits_and_is_there_once() -> None:
    riddles = lines("riddles")
    assert len(riddles) >= 100 and len({question for question, _ in riddles}) == len(riddles)
    for question, answer in riddles:
        assert question.endswith("?") and len(wrap(question)) <= 3 and len(answer) <= COLUMNS and plain(question + answer) == (question + answer).upper()
        source = Riddle(((question, answer),))
        card = source.offer(MORNING, {})
        assert card and source.draw(card, MORNING, timedelta(minutes=10)) != card.cells
        assert Riddle(RIDDLES).draw(replace(card, key="riddle that is not in the list any more"), MORNING, timedelta(0)) is None


def test_it_is_the_same_quote_all_day_and_another_one_tomorrow() -> None:
    quote = Quote()
    day = [quote.offer(MORNING + timedelta(hours=hour), {}) for hour in (0, 4.9, 5, 9, 24)]
    morning, late, noon, afternoon, tomorrow = day
    assert morning and late and afternoon and tomorrow and noon is None
    assert morning.key == late.key != afternoon.key and morning.cells == afternoon.cells != tomorrow.cells
    assert morning.fresh_until.time() == time(12) and afternoon.fresh_until.time() == time(20)


def test_no_quote_comes_again_before_all_have_been_there() -> None:
    quotes = lines("quotes")
    cards = [Quote().offer(MORNING + number * DAYS, {}) for number in range(len(quotes))]
    assert len({card.title for card in cards if card}) == len(quotes) >= 100
    assert max(len(list(days)) for _, days in groupby(card.about for card in cards if card)) <= 3  # and no book has a week of its own


def test_every_quote_names_its_author_and_its_book() -> None:
    for author, book, quote in lines("quotes"):
        card = Quote(((author, book, quote),)).offer(MORNING, {})
        assert card and book in card.about and author in card.about
        assert rows(card.cells)[5].strip(".").endswith(author.upper().split()[-1])


def said(card: Card | None) -> list[str]:
    return [] if card is None else [row for row in rows(card.cells) if row.strip(".")]


# Birthdays and nights


def born(*titles: str, days: int = 0) -> House:
    return House(calendars={"family": tuple(Event(title, MIDNIGHT + days * DAYS, MIDNIGHT + (days + 1) * DAYS, True) for title in titles)})


def test_a_birthday_has_a_cake_with_a_candle_for_each_year() -> None:
    card = Birthday(born("Robo’s 7th birthday"), "family", "Family").offer(MORNING, {})
    assert card and card.title == "Robo’s 7th birthday" and card.level is Level.ITS_TIME
    assert rows(card.cells) == ["....y.y.y.y.y.y.y.....", "....r.y.b.g.o.v.r.....", "w" * 22, "v.HAPPY.7TH.BIRTHDAY.v", "v......R.O.B.O.......v", "v" * 22]


def test_a_birthday_comes_back_all_day_and_looks_different() -> None:
    source = Birthday(born("Robo’s 7th birthday"), "family", "Family")
    day = Day([Clock(), source])
    day.run(15 * 60)
    ups = [minute / 60 for minute, key, _ in day.went_up if key != "clock"]
    assert ups == [0, 5, 8, 11]
    faces = [card.cells for hour in (7, 12, 15, 18) if (card := source.offer(MORNING.replace(hour=hour), {}))]
    assert len(set(faces)) == 4
    assert rows(faces[2]) == [
        "...rr..yyy.bb..ggg....", "...r.r.y.y.b.b.g.g....", "...rr..y.y.bb..g.g....", "...r.r.y.y.b.b.g.g....", "...r.r.yyy.bb..ggg....", ".....IS.7.TODAY!......"]
    assert "R.O.B.O" in rows(faces[1])[2] and "IS.7.TODAY!" in rows(faces[1])[3] and "BIRTHDAY" in rows(faces[3])[2] and "R.O.B.O" in rows(faces[3])[4]
    assert source.offer(MORNING + DAYS, {}) is None and source.offer(MORNING.replace(hour=22), {}) is None


def test_every_letter_has_its_own_shape_and_five_rows() -> None:
    shapes = {letter: large(letter) for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"}
    assert all(shape and len(shape) == 5 and len({len(row) for row in shape}) == 1 for shape in shapes.values())
    assert len({tuple(shape or ()) for shape in shapes.values()}) == 26
    assert large("GRANDPA") is None and large("RO-BO") is None and large("") is None and large("PICKLE")


@pytest.mark.parametrize("title, wish, name", [
    ("Grandpa's birthday", "HAPPY.BIRTHDAY", "G.R.A.N.D.P.A"), ("Sir Quacks’ 21st Birthday!", "HAPPY.21ST.BIRTHDAY", "S.I.R...Q.U.A.C.K.S"), ("Zorblë’s 12th birthday 🎂", "HAPPY.12TH.BIRTHDAY", "Z.O.R.B.L.E"),
    ("Wobblebottom’s 3rd birthday", "HAPPY.3RD.BIRTHDAY", "WOBBLEBOTTOM"), ("Professor Wobblebottom’s birthday", "HAPPY.BIRTHDAY", "H.O.O.R.A.Y.!"),
    ("🎂 Birthday of Noodle", "HAPPY.BIRTHDAY", "N.O.O.D.L.E"), ("Robo and Noodle's  birthday", "HAPPY.BIRTHDAY", "ROBO.&.NOODLE")])
def test_names_and_years(title: str, wish: str, name: str) -> None:
    source = Birthday(born(title), "family", "Family")
    faces = [rows(card.cells) for hour in (7, 12, 15, 18) if (card := source.offer(MORNING.replace(hour=hour), {}))]
    assert [row.strip("v.") for row in faces[0][3:5]] == [wish, name] and len(faces) == 4


@pytest.mark.parametrize("titles, names", [
    (("Robo and Noodle’s birthday", "Robo’s 7th birthday"), "ROBO.&.NOODLE"), (("Robo’s birthday", "Robot’s birthday"), "ROBO.&.ROBOT")])
def test_two_names_stay_two(titles: tuple[str, ...], names: str) -> None:
    card = Birthday(born(*titles), "family", "Family").offer(MORNING, {})
    assert card and {*rows(card.cells)[4].strip("v.").split(".&.")} == {*names.split(".&.")}


def test_two_birthdays_on_one_day_are_one_card() -> None:
    house = born("Robo’s 7th birthday", "Noodle’s 9th birthday", "Book fair")
    card = Birthday(house, "family", "Family").offer(MORNING, {})
    assert card and [row.strip("v.") for row in rows(card.cells)[3:5]] == ["HAPPY.BIRTHDAY", "ROBO.&.NOODLE"]
    evening = Birthday(house, "family", "Family").offer(MORNING.replace(hour=19), {})
    assert evening and rows(evening.cells)[2:4] == ["....ROBO.&.NOODLE.....", "...HAPPY.BIRTHDAY!...."]  # no room between two balloons
    assert said(Today(house, "family", "Family").offer(MORNING, {})) == ["........TODAY.........", "......BOOK.FAIR......."]


@pytest.mark.parametrize("titles", [("Robo’s 7th birthday", "Robo’s birthday"), ("Robo’s birthday", "Robo's 7th Birthday!"), ("Robo’s 7th birthday",) * 2,
    ("Robo’s birthday", "Robo Noodle’s 7th birthday"), ("Robo Noodle’s 7th birthday", "Robo’s birthday")])
def test_the_same_birthday_in_two_calendars_is_one(titles: tuple[str, ...]) -> None:
    card = Birthday(born(*titles), "family", "Family").offer(MORNING, {})
    assert card and [row.strip("v.") for row in rows(card.cells)[3:5]] == ["HAPPY.7TH.BIRTHDAY", "R.O.B.O"]
    assert card.title == " · ".join(dict.fromkeys(titles))


def test_a_name_without_room_leaves_words_that_are_right_on_every_face() -> None:
    source = Birthday(born("Professor Wobblebottom’s 7th birthday"), "family", "Family")
    for hour in (7, 12, 15, 18):
        card = source.offer(MORNING.replace(hour=hour), {})
        assert card and "7" not in "".join(rows(card.cells)) and "BIRTHDAY" in "".join(rows(card.cells))
        assert "HOORAY!" in "".join(rows(card.cells)).replace(".", "")


@pytest.mark.parametrize("title", [
    "Buy a birthday cake", "Birthday party", "Robo birthday", "Buy gift for Robo's birthday", "No party: Robo's birthday", "Party: Robo's birthday", "Plan Robo's birthday",
    "Cards for Robo's birthday", "somebody's birthday", "Everything For Robo And Noodle's Birthday", "Robo's 7th birthday party", "Canceled: Robo's birthday",
    "Cake For Robo's Birthday", "Gift For Robo's Birthday", "Drinks Robo's Birthday", "Robo Noodle Pickle Grandpa's birthday", "Day After Robo's Birthday", "Eve Of Robo's Birthday", "Birthday of Robo Cancelled"])
def test_only_a_title_that_is_clearly_one_is_a_birthday(title: str) -> None:
    assert Birthday(born(title), "family", "Family").offer(MORNING, {}) is None
    assert Today(born(title), "family", "Family").offer(MORNING, {})


def test_an_hour_in_the_calendar_may_be_the_party_on_another_day() -> None:
    house = House(calendars={"family": (Event("Robo’s 7th birthday", MORNING, MORNING + timedelta(hours=2)),)})
    assert Birthday(house, "family", "Family").offer(MORNING, {}) is None


def test_the_nights_before_can_be_counted() -> None:
    house = born("Robo’s 7th birthday", days=3)
    house.calendars = {"family": (*house.calendars["family"], Event("Trip to the zoo!", MORNING + DAYS, MORNING + 1.2 * DAYS), Event("Dentist", MORNING + DAYS, MORNING + 1.1 * DAYS))}
    source = Sleeps(house, "family")
    first = source.offer(MORNING, {})
    assert first and first.title == "1 sleep: Trip to the zoo!" and said(first) == ["..........v...........", "....1.SLEEP.UNTIL.....", "...TRIP.TO.THE.ZOO!..."]
    assert first.fresh_until == MIDNIGHT + DAYS  # then it is one less
    second = source.offer(MORNING, {first.key: MORNING})
    assert second and said(second) == [".........ryb..........", "....3.SLEEPS.UNTIL....", ".ROBO'S.7TH.BIRTHDAY.."]
    assert source.offer(MORNING, {first.key: MORNING, second.key: MORNING}) is None
    assert source.draw(second, MORNING + DAYS, timedelta(0)) is None and source.offer(MORNING + 3 * DAYS, {}) is None
    assert Sleeps(born("Third-party inspection", days=1), "family").offer(MORNING, {}) is None
    assert Sleeps(born("Robo’s 7th birthday", days=21), "family").offer(MORNING, {}) and Sleeps(born("Robo’s 7th birthday", days=22), "family").offer(MORNING, {}) is None


@pytest.mark.parametrize("title", [
    "Party cancelled", "CANCELED: Birthday party!", "Canceled: Robo’s birthday", "No party this year", "Party moved", "Zoo postponed!", "Party is off", "Party called off!", "Buy birthday present", "!"])
def test_nobody_counts_to_what_does_not_take_place_or_is_work(title: str) -> None:
    assert Sleeps(born(title, days=3), "family").offer(MORNING, {}) is None


def test_a_word_to_count_to_is_found_with_its_dot_and_without() -> None:
    for title in ("St. Patrick's Day", "St Patrick\u2019s Day", "St. Patrick's Day (parade)"):
        for word in ("St. Patrick's Day", "st patrick's day"):
            assert Sleeps(born(title, days=3), "family", (word,)).offer(MORNING, {})


@pytest.mark.parametrize("title, counts", [
    ("New Year's Day", True), ("New Year’s Day", True), ("Brunch on New Year's day", True), ("New Year's Eve", False), ("Halloween", True), ("Halloweens", False),
    ("Birthday of the old king", False), ("Lake party!", True), ("Buy Halloween candy", False), ("Halloween canceled", False)])
def test_a_calendar_can_have_its_own_words_to_count_to(title: str, counts: bool) -> None:
    """One with all holidays has a birthday in it that no child waits for."""
    assert bool(Sleeps(born(title, days=3), "family", ("Halloween", "New Year's  Day")).offer(MORNING, {})) is counts


@pytest.mark.parametrize("days, told", [((9, 2), ["2 sleeps: Party!"]), ((2, 9), ["2 sleeps: Party!"]), ((0, 7), []), ((-1, 6), ["6 sleeps: Party!"])])
def test_what_comes_every_week_is_counted_to_the_next_time_only(days: tuple[int, ...], told: list[str]) -> None:
    house = House(calendars={"family": tuple(Event("Party!", MORNING + day * DAYS, MORNING + (day + 0.1) * DAYS) for day in days)})
    card = Sleeps(house, "family").offer(MORNING, {})
    assert [card.title for card in [card] if card] == told
    assert card is None or Sleeps(house, "family").offer(MORNING, {card.key: MORNING}) is None


def test_what_somebody_has_entered_twice_is_there_once() -> None:
    fair = [Event("Book fair", at, at + DAYS, True) for at in (MIDNIGHT, MIDNIGHT)]
    house = House(calendars={"family": (*fair, Event("Zoo", MIDNIGHT, MIDNIGHT + 2 * DAYS, True), Event("Zoo", MIDNIGHT - DAYS, MIDNIGHT + DAYS, True))})
    card = Today(house, "family", "Family").offer(MORNING, {})
    assert said(card) == ["........TODAY.........", ".........ZOO..........", "......BOOK.FAIR......."] and card and card.title == "Zoo · Book fair"


# The surprise


def fun_day() -> tuple[Day, list[Source]]:
    things = [Thing(name, name, words(name)) for name in ("one", "two")]
    fun: list[Source] = [Riddle((*RIDDLES, ("What has teeth but cannot bite?", "A comb"))), Shelf("messages", "Messages", lambda: things)]
    return Day([Clock(), *fun], {source.key: Setting(hours=(time(3), time(4))) for source in fun}), fun


def test_each_tap_gives_another_surprise_and_no_tap_is_for_nothing() -> None:
    day, fun = fun_day()
    day.run(1)
    got = []
    for _ in range(9):
        day.state = surprise(day.state, day.now, fun)
        day.run(0.25)
        assert day.state.shown and day.state.shown.card.level is Level.PERSON
        got.append(day.state.shown.card.thing)
    assert len(set(got[:4])) == 4 and all(one != other for one, other in pairwise(got))
    assert [key.split()[0] for key in got[:4]] == ["riddle", "messages", "riddle", "messages"]
    assert day.run(2) == "clock"


def test_a_surprise_is_not_what_hangs_there_already() -> None:
    _, fun = fun_day()
    day = Day([Clock(), fun[0]])
    day.run(12)
    its_turn = day.shown
    assert its_turn and its_turn.startswith("riddle")
    day.state = surprise(day.state, day.now, [fun[0]])
    now = day.state.shown.card.thing if day.state.shown else ""
    assert now.startswith("riddle") and now != its_turn


def test_two_quick_taps_are_one_surprise() -> None:
    day, fun = fun_day()
    day.look()  # the clock has just gone up, and that is no reason to wait
    day.state = surprise(day.state, day.now, fun)
    day.look(day.now + timedelta(seconds=1))
    first = day.shown
    assert first and first.startswith("riddle")
    day.state = surprise(day.state, day.now, fun)
    assert day.state.shown and day.state.shown.card.key == first
    day.look(day.now + timedelta(seconds=1))
    day.state = surprise(day.state, day.now, fun)
    assert day.state.shown and day.state.shown.card.key != first


def test_a_source_that_fails_does_not_stop_the_surprise() -> None:
    day, fun = fun_day()

    class Broken(Riddle):
        def offer(self, now: datetime, seen: Seen) -> Card | None:
            raise OSError("no list")

    day.state = surprise(day.state, day.now, [Broken(), fun[1]])
    assert day.state.shown and day.state.shown.card.source == "messages" and "riddle" in day.state.faults
    assert surprise(day.state, day.now + DAYS, [Broken()]).shown == day.state.shown
