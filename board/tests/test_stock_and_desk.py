"""What the AI makes by itself, one piece ahead, and what people ask for."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace
from datetime import timedelta
from threading import Event as Bell
from typing import Any

import pytest

from boardkeeper.ai import NoAnswer
from boardkeeper.ai.desk import AT_ONCE, OLD, Desk, Reply
from boardkeeper.ai.memory import Known, Memory
from boardkeeper.ai.stock import BEFORE, PAUSE, UNSEEN, Stock, Topic
from boardkeeper.ai.studio import MESSAGE, PICTURE, REASONS, Studio
from boardkeeper.card import Level, Setting, Source
from boardkeeper.core import State, soon
from boardkeeper.house import House
from tests.day import MORNING, Day, clock, message
from tests.day import Told as Fake
from tests.test_flaps import rows
from tests.test_studio import Told, words

HOUR = timedelta(hours=1)


class Living(Day):
    """A day in which somebody makes what the stock wants, as the service will do it."""

    stock: Stock

    def look(self, at: Any = None) -> None:
        super().look(at)
        if self.wanted():
            self.stock.make(self.now, self.state.seen)

    def wanted(self) -> bool:
        return self.stock.wants(self.state, self.now, lambda one: soon(self.state, self.now + BEFORE, self.awake, self.sources, self.settings, one))


def living(*answers: Any, topics: tuple[Topic, ...] = (Topic("a joke"),), house: House | None = None, setting: Setting | None = None, sleep: Any = None,
           others: tuple[Source, ...] = ()) -> tuple[Living, Told]:  # fmt: skip
    ai, day = Told(*answers), Living([clock()], sleep=sleep)
    studio = Studio(ai, Memory(lambda known: None, lambda: day.now))
    day.stock = Stock(studio, MESSAGE, house or House(), "AI messages", topics)
    day.sources = [clock(), day.stock, *others]
    day.settings = {day.stock.key: setting or Setting(rest=3 * HOUR)}
    return day, ai


def test_a_piece_is_made_just_before_its_turn_and_the_next_one_only_after_it() -> None:
    day, ai = living(*(words(f"Joke {n}") for n in range(9)))
    assert day.run(4.5) == "clock" and not ai.asked
    day.run(1)
    assert len(ai.asked) == 1 and day.shown == "clock"
    day.run(5)
    assert day.state.shown and day.state.shown.card.title == "Joke 0" and "about: a joke" in day.state.shown.card.about
    assert day.run(180) == "clock" and len(ai.asked) == 1  # it rests for three hours
    day.run(180)
    assert len(ai.asked) == 2 and [round(minute) for minute, key, _ in day.went_up if key != "clock"] == [10, 220]


def test_a_night_and_a_message_that_stays_make_nothing() -> None:
    day, ai = living(words("Joke"), setting=Setting())
    day.state = State(MORNING, awake=False)
    day.sleep = ((MORNING - HOUR).time(), (MORNING + 8 * HOUR).time())
    day.run(7 * 60)
    assert not ai.asked
    day, ai = living(words("Joke"), setting=Setting(hours=((MORNING + HOUR).time(), (MORNING + 9 * HOUR).time())))
    day.run(54)
    day.send(message("dinner", None))
    day.run(120)
    assert not ai.asked and day.state.calm > timedelta(minutes=50)


@pytest.mark.parametrize("setting", [Setting(on=False), Setting(hours=((MORNING + 5 * HOUR).time(), (MORNING + 6 * HOUR).time()))])
def test_what_is_switched_off_or_not_in_its_hours_makes_nothing(setting: Setting) -> None:
    day, ai = living(words("Joke"), setting=setting)
    day.run(120)
    assert not ai.asked


def test_what_was_not_shown_until_midnight_is_gone() -> None:
    day, _ = living(words("Joke"))
    day.stock.make(MORNING, {})
    assert day.stock.offer(MORNING + 16 * HOUR, {}) and day.stock.offer(MORNING + 17 * HOUR, {}) is None
    day.run(6)
    assert not day.stock.wants(day.state, day.now, lambda one: True) and day.stock.wants(day.state, day.now + 17 * HOUR, lambda one: True)


def test_what_it_makes_counts_for_itself_and_not_for_people() -> None:
    day, _ = living(words("Joke"))
    day.stock.make(MORNING, {})
    assert day.stock.studio.memory.known.requests == {"message itself": 1}


def test_what_somebody_has_seen_is_not_offered_again() -> None:
    day, _ = living(words("Joke"))
    day.stock.make(MORNING, {})
    card = day.stock.offer(MORNING, {})
    assert card and day.stock.offer(MORNING, {card.key: MORNING}) is None


def test_while_one_is_being_made_nobody_wants_another() -> None:
    day, ai = living(words("Joke"), setting=Setting())
    wanted = list[bool]()
    ai.during = lambda: wanted.append(day.wanted())
    day.run(8)
    assert wanted == [False]


def test_the_same_at_the_same_moment_is_paid_once() -> None:
    day, ai = living(words("Joke"), words("Another"))
    ai.during = lambda: day.stock.make(day.now, {})
    day.stock.make(MORNING, {})
    assert len(ai.asked) == 1


def test_nothing_is_asked_for_while_another_one_has_the_next_turn() -> None:
    """The source that was not there for the longest time is the next one, and what is made too early may never be shown."""
    day, ai = living(words("Joke"), setting=Setting(), others=(Fake("quote", every=30), Fake("riddle", every=30)))
    day.state = replace(day.state, last={day.stock.key: MORNING - HOUR})
    day.run(75)
    assert not ai.asked and [key for _, key, _ in day.went_up if key and key.startswith(("quote", "riddle"))]
    made = list[float]()
    ai.during = lambda: made.append(day.minute)
    day.run(60)
    up = next(minute for minute, key, _ in day.went_up if key and key.startswith(day.stock.key))
    assert len(made) == 1 and 0 < up - made[0] <= 5


def test_nothing_is_asked_for_if_something_more_important_comes_first() -> None:
    day, ai = living(words("Joke"), setting=Setting(), others=(Fake("weather", Level.ITS_TIME, 60, between=(9, 90)),))
    day.run(60)
    assert not ai.asked


def test_a_drawing_of_our_own_is_not_said_to_be_from_the_ai() -> None:
    day, ai = living()
    kept = list[Any]()
    stock = Stock(day.stock.studio, PICTURE, House(), "AI pictures", (Topic("a cat"),), kept.append)
    stock.make(MORNING, {})
    again = Stock(day.stock.studio, PICTURE, House(), "AI pictures", kept=json.loads(json.dumps(kept[-1])))
    for one in (stock, again):
        card = one.offer(MORNING, {})
        assert card and card.about == "One of our own drawings, about: a cat" and not ai.asked


def test_an_idea_that_comes_by_itself_has_its_turn_with_the_topics_of_the_house() -> None:
    day, ai = living(*(words(f"Piece {n}") for n in range(5)), topics=(Topic("cats"),), setting=Setting())
    memory = day.stock.studio.memory
    assert memory.keep("message", "dogs", by_itself=True) and memory.keep("message", "birds") and memory.keep("picture", "bees", by_itself=True)
    day.run(150)
    assert {json.loads(question.about)["topic"] for _, question, _ in ai.asked} == {"cats", "dogs"}


def test_a_new_start_does_not_pay_for_another_one() -> None:
    kept = list[Any]()
    day, _ = living(words("Hello there", border="red", source="Robo, a film"))
    day.stock.save = kept.append
    day.stock.make(MORNING, {})
    before = day.stock.offer(MORNING, {})
    again = Stock(day.stock.studio, MESSAGE, House(), "AI messages", kept=json.loads(json.dumps(kept[-1])))
    assert before and again.offer(MORNING, {}) == before and not again.wants(day.state, MORNING, lambda one: True)
    for broken in (None, {}, {**kept[-1], "cells": [[1]]}, {**kept[-1], "until": "soon"}, [1]):
        assert Stock(day.stock.studio, MESSAGE, House(), "AI messages", kept=broken).offer(MORNING, {}) is None


def test_after_a_failure_it_waits_for_an_hour() -> None:
    day, ai = living(NoAnswer("late"), words("Joke"))
    day.run(60)
    assert len(ai.asked) == 1 and day.stock.reason == "down"
    day.run(20)
    assert len(ai.asked) == 2 and not day.stock.reason and PAUSE == HOUR


def test_an_error_that_nobody_expected_does_not_ask_again_and_again() -> None:
    day, ai = living(ZeroDivisionError())
    with pytest.raises(ZeroDivisionError):
        day.run(20)
    day.run(30)
    assert len(ai.asked) == 1


def test_the_topics_take_turns_also_after_a_new_start_and_a_bad_one_stops_no_other() -> None:
    topics = (Topic("cats"), Topic("dogs"), Topic("birds"))
    day, _ = living(*(words(f"Piece {n}") for n in range(20)), topics=topics, setting=Setting())
    day.run(150)
    told = [str(key).split(": ")[0].removeprefix("ai message ") for _, key, _ in day.went_up if key != "clock"]
    assert told[:4] == ["cats", "dogs", "birds", "cats"]
    again, ai = living(words("Piece"), topics=topics)
    again.stock.make(day.now, {key: at for key, at in day.state.seen.items() if "birds" not in key})
    assert '"birds"' in ai.asked[0][1].about
    bad, ai = living({"unsuitable": True}, words("Piece"), topics=topics, setting=Setting())
    bad.run(100)
    assert '"cats"' in ai.asked[0][1].about and '"dogs"' in ai.asked[1][1].about


def test_a_topic_about_the_house_has_its_values_or_is_left_out() -> None:
    house = House(values={"Water": "71 °F"})
    day, ai = living(words("The pool has 71 degrees"), topics=(Topic("the pool", ("Water",)),), house=house)
    day.stock.make(MORNING, {})
    assert "- Water: 71 °F" in ai.asked[0][1].about.replace("\\n", "")
    card = day.stock.offer(MORNING + 0.9 * HOUR, {})
    assert card and day.stock.offer(MORNING + HOUR, {}) is None  # it is warmer by then
    house.values = {}
    day.stock.make(MORNING, {card.key: MORNING})
    assert "your choice" in ai.asked[1][1].about


def test_if_nobody_saw_the_last_one_about_a_value_there_is_none_for_some_hours() -> None:
    house = House(values={"Water": "71 °F"})
    day, ai = living(*(words(f"Piece {n}") for n in range(5)), topics=(Topic("the pool", ("Water",)), Topic("cats")), house=house)
    day.stock.make(MORNING, {})
    day.stock.make(MORNING + 2 * HOUR, {})
    day.stock.make(MORNING + 4 * HOUR, {})
    day.stock.make(MORNING + HOUR + UNSEEN, {})
    about = [json.loads(question.about)["topic"] for _, question, _ in ai.asked]
    assert about == ["the pool", "cats", "cats", "the pool"]


def test_if_somebody_saw_it_the_next_one_about_a_value_may_come() -> None:
    day, ai = living(words("Piece 1"), words("Piece 2"), topics=(Topic("the pool", ("Water",)),), house=House(values={"Water": "71 °F"}))
    day.stock.make(MORNING, {})
    card = day.stock.offer(MORNING, {})
    assert card
    day.stock.make(MORNING + HOUR, {card.key: MORNING})
    assert [json.loads(question.about)["topic"] for _, question, _ in ai.asked] == ["the pool", "the pool"]


def test_a_quote_says_who_said_it() -> None:
    day, _ = living(words("Hello there", source="Robo, a film"))
    day.stock.make(MORNING, {})
    card = day.stock.offer(MORNING, {})
    assert card and card.about.startswith("Robo, a film. An AI made it")


# The desk


class Later:
    """Does the work when the test says so."""

    def __init__(self) -> None:
        self.work = list[Callable[[], None]]()

    def __call__(self, work: Callable[[], None]) -> None:
        self.work.append(work)

    def go(self) -> None:
        while self.work:
            self.work.pop(0)()


def desk(*answers: Any, **how: Any) -> tuple[Desk, Later, Told]:
    ai, later = Told(*answers, **how), Later()
    return Desk(Studio(ai, Memory(lambda known: None, lambda: MORNING)), later), later, ai


def test_one_asks_and_looks_again_until_it_is_there() -> None:
    at, later, _ = desk(words("Hello"))
    number = at.ask(MESSAGE, "a greeting")
    assert at.look(number).working and at.look(number).piece is None
    later.go()
    reply = at.look(number)
    assert not reply.working and reply.piece and reply.piece.title == "Hello" and "HELLO" in "".join(rows(reply.piece.cells))


def test_it_does_not_wait_for_the_ai() -> None:
    ai, go = Told(words("Hello")), Bell()

    def slow() -> None:
        go.wait(5)

    ai.during = slow
    at = Desk(Studio(ai, Memory(lambda known: None, lambda: MORNING)))
    number = at.ask(MESSAGE, "a greeting")
    assert at.look(number).working
    go.set()
    for _ in range(500):
        if not at.look(number).working:
            break
        Bell().wait(0.01)
    assert at.look(number).piece


def test_two_taps_are_one_and_a_third_wish_waits() -> None:
    at, later, ai = desk(words("Hello"), words("Hi"))
    number = at.ask(MESSAGE, "a cat")
    assert at.ask(MESSAGE, " A  Cat") == number and at.ask(PICTURE, "a cat") != number and AT_ONCE == 2
    assert at.look(at.ask(MESSAGE, "a joke")).why_not == REASONS["busy"]
    later.go()
    assert len(ai.asked) == 1
    other = at.ask(MESSAGE, "a cat")
    later.go()
    assert other != number and at.look(other).piece


def test_who_stops_gets_nothing_and_the_same_wish_gets_what_was_paid_for() -> None:
    at, later, ai = desk(words("Hello", "Hi"))
    number = at.ask(MESSAGE, "a greeting")
    ai.during = lambda: at.stop(number)
    later.go()
    assert at.look(number).why_not == REASONS["stopped"] and not at.look(number).working
    ai.during = lambda: None
    second = at.ask(MESSAGE, "a greeting")
    assert second != number
    later.go()
    reply = at.look(second)
    assert reply.piece and reply.piece.title == "Hello" and len(ai.asked) == 1
    at.stop(second)
    assert at.look(second).piece  # it was there already


def test_who_stops_and_asks_again_at_once_has_a_new_number() -> None:
    at, later, ai = desk(words("Hello", "Hi"))
    first = at.ask(MESSAGE, "a greeting")
    at.stop(first)
    second = at.ask(MESSAGE, "a greeting")
    later.go()
    assert first != second and at.look(first).piece is None and at.look(second).piece and len(ai.asked) == 1


def test_what_is_stopped_before_it_begins_costs_nothing() -> None:
    at, later, ai = desk(words("Hello"))
    at.stop(at.ask(MESSAGE, "a greeting"))
    later.go()
    assert ai.asked == [] and at.studio.left(MESSAGE) == MESSAGE.people


def test_what_is_stopped_is_at_work_until_its_answer_is_there() -> None:
    at, _, _ = desk(words("Hello"))
    for wish in ("one", "two"):
        at.stop(at.ask(MESSAGE, wish))
    assert at.look(at.ask(MESSAGE, "three")).why_not == REASONS["busy"]


@pytest.mark.parametrize("answer, reason", [(NoAnswer("late"), "down"), ({"unsuitable": True}, "unsuitable"), (words("word " * 40), "unfit"), (ZeroDivisionError(), "down")])
def test_why_there_is_nothing_is_said_in_words(answer: Any, reason: str) -> None:
    at, later, _ = desk(answer)
    number = at.ask(MESSAGE, "a joke")
    later.go()
    assert at.look(number).why_not == REASONS[reason] and not at.look(number).working


def test_if_it_cannot_begin_nobody_waits_for_it() -> None:
    def full(work: Callable[[], None]) -> None:
        raise RuntimeError("can't start new thread")

    ai = Told(words("Hello"))
    at = Desk(Studio(ai, Memory(lambda known: None, lambda: MORNING)), full)
    for _ in range(AT_ONCE + 1):
        assert at.look(at.ask(MESSAGE, "a joke")) == Reply(why_not=REASONS["down"])


def test_who_stops_in_the_last_moment_loses_nothing() -> None:
    """The piece is there, and only its title is still being saved."""
    at, later, ai = desk(words("Hello"), words("Hi"))
    number = at.ask(MESSAGE, "a greeting")

    def save(known: Known) -> None:
        if known.lately:
            at.stop(number)

    at.studio.memory.save = save
    later.go()
    assert at.look(number).why_not == REASONS["stopped"]
    second = at.ask(MESSAGE, "a greeting")
    later.go()
    reply = at.look(second)
    assert reply.piece and reply.piece.title == "Hello" and len(ai.asked) == 1


def test_what_went_wrong_is_in_the_log_without_what_somebody_typed(caplog: pytest.LogCaptureFixture) -> None:
    at, later, _ = desk(ZeroDivisionError("a joke about somebody"))
    at.ask(MESSAGE, "a joke about somebody")
    later.go()
    assert "ZeroDivisionError in " in caplog.text and "somebody" not in caplog.text


def test_a_wish_without_words_and_an_old_number() -> None:
    at, later, _ = desk(words("Hello"))
    assert at.look(at.ask(MESSAGE, "  ")).why_not == REASONS["empty"] and not later.work
    assert at.look("999").why_not == REASONS["down"]
    numbers = [at.ask(MESSAGE, "") for _ in range(OLD + 5)]
    assert at.look(numbers[0]).why_not == REASONS["down"] and at.look(numbers[-1]).why_not == REASONS["empty"]
