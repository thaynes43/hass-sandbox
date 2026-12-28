"""One test for each rule of the board. The numbers are those of the old controller's rules in the design."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, time, timedelta
from typing import cast

import pytest

from boardkeeper.card import SHOWN, Card, Level, Seen, Setting
from boardkeeper.core import State, Why, ahead, earlier, remove, show, show_next, soon
from boardkeeper.flaps import EMPTY, Cells
from tests.day import MORNING, NIGHT, TICK, ZONE, Day, Told, clock, flaps, message


def test_the_clock_has_the_board_when_nobody_wants_it() -> None:
    day = Day([clock()])
    assert day.run(600) == "clock" and day.why == Why.CLOCK
    assert day.went_up == [(0, "clock", Why.CLOCK)]


# Reaching the board (1 to 10)


@pytest.mark.parametrize("low, high", [(Level.TURN, Level.ITS_TIME), (Level.TURN, Level.REMINDER), (Level.ITS_TIME, Level.REMINDER)])
def test_a_more_important_card_interrupts_and_the_other_comes_back(low: Level, high: Level) -> None:
    day = Day([Told("low", low, 30), Told("high", high, 5, between=(10, 60))])
    assert day.run(9) == "low"
    assert day.run(2) == "high"
    assert day.run(6) == "low" and day.why == Why.BACK
    day.run(17.75)
    assert day.why == Why.BACK
    day.run(0.25)  # 10 minutes before and 20 after
    assert day.why == Why.STAYS


def test_of_two_that_interrupt_at_once_the_more_important_goes_first() -> None:
    day = Day([Told("picture", minutes=60), Told("weather", Level.ITS_TIME, 20, between=(10, 90)), Told("bus", Level.REMINDER, 5, between=(10, 90))])
    day.run(60)
    assert [(minute, key) for minute, key, _ in day.went_up] == [(0, "picture"), (10, "bus"), (15, "weather"), (35, "picture")]


def test_when_the_board_is_free_the_most_important_goes_first() -> None:
    day = Day([Told("bus", Level.REMINDER, 5, between=(10, 90))])
    day.send(message("now", 10))
    day.send(message("later", 10), wait=True)
    day.run(20)
    assert [(minute, key) for minute, key, _ in day.went_up] == [(0, "now"), (10, "bus"), (15, "later")]


def test_of_the_cards_that_have_their_time_the_one_that_is_over_soonest_goes_first() -> None:
    """A birthday all day, the weather until nine and the bus at ten to eight."""
    birthday, weather = Told("birthday", Level.ITS_TIME, 60, between=(0, 700)), Told("weather", Level.ITS_TIME, 60, between=(15, 120))
    day = Day([birthday, weather, Told("bus", Level.ITS_TIME, 30, between=(25, 50)), clock()])
    day.run(200)
    assert [(minute, key) for minute, key, _ in day.went_up] == [
        (0, "birthday"), (15, "weather"), (25, "bus"), (50, "weather"), (100, "birthday"), (145, "clock")]


def test_cards_that_come_every_half_hour_do_not_keep_off_one_that_has_the_whole_morning() -> None:
    class Bus(Told):
        def offer(self, now: datetime, seen: Seen) -> Card | None:
            slot = int((now - MORNING) / timedelta(minutes=30))
            return Card(f"bus {slot}", "bus", "Bus", "", flaps(2), Level.ITS_TIME, MORNING + timedelta(minutes=30 * (slot + 1)), 30)

    day = Day([Bus("bus"), Told("birthday", Level.ITS_TIME, 30, between=(0, 240)), clock()])
    day.run(239)
    assert [(minute, key) for minute, key, _ in day.went_up] == [(30 * n, f"bus {n}") for n in range(7)] + [(210, "birthday")]


def test_the_same_level_waits() -> None:
    day = Day([Told("one", minutes=30), Told("two", minutes=30)])
    assert day.run(29) == "one"
    assert day.run(2) == "two"
    assert [key for _, key, _ in day.went_up] == ["one", "two"]


def test_what_a_person_sends_goes_up_at_once() -> None:
    day = Day([clock(), Told("weather", Level.ITS_TIME)])
    day.run(0.25)
    day.send(message("hello"))
    assert day.shown == "hello" and day.why == Why.SENT


def test_a_double_tap_sends_once() -> None:
    day = Day([clock()])
    for wait in (False, False, True):
        day.send(message("hello", 10), wait)
    assert day.run(11) == "clock"
    day.send(message("hello", 10))
    assert day.shown == "clock"


def test_a_message_that_was_called_from_the_line_waits_for_a_reminder_and_for_other_people() -> None:
    day = Day([clock(), Told("bus", Level.REMINDER, 5, between=(60, 90))])
    day.send(message("now", 30))
    day.send(message("all day", None), wait=True)
    day.run(10)
    day.state = show_next(day.state, "all day")
    assert day.run(49.75) == "all day"
    assert day.run(0.25) == "bus"
    assert day.run(6) == "all day"
    day.send(message("hello", 10))
    assert day.shown == "hello"


@pytest.mark.parametrize("returns, ups", [(0, [0]), (1, [0, 15]), (2, [0, 15, 35])])
def test_what_takes_turns_goes_on_only_so_often(returns: int, ups: list[float]) -> None:
    """Three times within an hour the same picture looks as if the board repeats itself."""
    buses = [Told(f"bus {minute}", Level.ITS_TIME, 5, between=(minute, 90)) for minute in (10, 30)]
    day = Day([Told("picture", minutes=60, returns=returns), *buses])
    day.run(39)
    assert [minute for minute, key, _ in day.went_up if key == "picture"] == ups
    assert ("picture" in day.state.seen) is (returns < 2)  # it had its turn


def test_what_a_person_wants_back_goes_on_each_time() -> None:
    day = Day([clock(), Told("picture", minutes=60), *(Told(f"bus {minute}", Level.REMINDER, 5, between=(minute, 90)) for minute in (20, 30, 40))])
    day.run(22)
    day.state = show_next(day.state, "picture")
    day.run(24)
    assert [minute for minute, key, _ in day.went_up if key == "picture"][1:] == [22, 26, 35, 45] and day.shown == "picture"


def test_two_people_do_not_delete_each_other() -> None:
    day = Day([clock()])
    day.send(message("first"))
    day.run(10)
    day.send(message("second"))
    assert day.shown == "second"
    assert day.run(31) == "first" and day.why == Why.BACK
    assert day.run(18) == "first"
    assert day.run(2) == "clock"


def test_a_message_that_waits_interrupts_nothing() -> None:
    day = Day([Told("picture", minutes=30), clock()])
    day.settings["clock"] = Setting(on=False)
    day.run(5)
    day.send(message("later"), wait=True)
    assert day.run(24) == "picture"
    assert day.run(2) == "later"


def test_the_line_keeps_its_order_and_can_be_changed() -> None:
    day = Day([])
    day.send(message("now", 10))
    for key in "abc":
        day.send(message(key, 10), wait=True)
    day.state = earlier(day.state, "c")
    day.state = earlier(day.state, "a")  # the first one stays the first
    day.state = earlier(day.state, "nobody")
    day.run(45)
    assert [key for _, key, _ in day.went_up] == ["now", "a", "c", "b"]


def test_a_message_waits_for_a_reminder_and_is_next() -> None:
    day = Day([clock(), Told("bus", Level.REMINDER, 5, between=(10, 30))])
    day.send(message("before", 60))
    day.run(12)
    assert day.shown == "bus"
    day.send(message("new", 10))
    assert day.shown == "bus"
    assert day.run(4) == "new" and day.why == Why.SENT
    assert day.run(10) == "before"


def test_a_reminder_takes_five_minutes_at_most_and_does_not_come_again() -> None:
    day = Day([clock(), Told("bus", Level.REMINDER, 30, between=(10, 60))])
    day.run(120)
    assert day.went_up == [(0, "clock", Why.CLOCK), (10, "bus", Why.REMINDER), (15, "clock", Why.CLOCK)]
    assert not day.state.done  # after its end nobody has to remember it


def test_nothing_interrupts_the_first_minute_by_itself() -> None:
    day = Day([clock(), Told("bus", Level.REMINDER, 5, between=(10, 60))])
    day.run(9.75)
    day.send(message("look at me"))
    assert day.run(0.75) == "look at me"
    assert day.run(0.5) == "bus"


def test_what_comes_back_has_a_first_minute_again() -> None:
    day = Day([Told("bus", Level.REMINDER, 5, between=(10, 90)), Told("tram", Level.REMINDER, 5, between=(15.5, 90))])
    day.send(message("hello", 60))
    day.run(30)
    assert [(minute, key) for minute, key, _ in day.went_up] == [(0, "hello"), (10, "bus"), (15, "hello"), (16, "tram"), (21, "hello")]


def test_a_person_may_interrupt_the_first_minute() -> None:
    day = Day([clock()])
    day.send(message("one"))
    day.run(0.25)
    day.send(message("two"))
    assert day.shown == "two"


def test_show_now_beats_even_a_reminder_for_a_minute() -> None:
    joke = Told("joke")
    for minutes in (1, 15):
        day = Day([Told("bus", Level.REMINDER, 5, between=(0, 60))])
        day.run(1)
        card = joke.offer(day.now, {})
        assert card is not None
        day.state = show(day.state, card, minutes)
        day.look()
        assert day.shown and day.shown.startswith("joke") and day.why == Why.CALLED
        assert day.run(0.75) != "bus"
        assert day.run(0.5) == "bus" and day.why == Why.BACK
        assert day.run(4) != "bus" or minutes == 1


def test_one_can_look_at_a_source_that_is_switched_off() -> None:
    joke = Told("joke")
    day = Day([clock(), joke], {"joke": Setting(on=False)})
    assert day.run(20) == "clock"
    card = joke.offer(day.now, {})
    assert card is not None
    day.state = show(day.state, card, 5)
    assert day.run(4.75) != "clock"
    assert day.run(0.25) == "clock"


def test_what_somebody_looks_at_goes_when_it_is_not_true_any_more() -> None:
    bus = Told("bus", between=(0, 2))
    day = Day([clock(), bus], {"bus": Setting(on=False)})
    card = bus.offer(day.now, {})
    assert card is not None
    day.state = show(day.state, card, 5)
    assert day.run(1.75) != "clock"
    assert day.run(0.25) == "clock"


def test_a_source_knows_its_card_when_somebody_looks_at_it() -> None:
    joke = Told("joke", drawn=lambda card, _now, _hung: flaps(3) if card.key == "joke" else None)
    day = Day([clock(), joke])
    card = joke.offer(day.now, {})
    assert card is not None
    day.state = show(day.state, card, 5)
    day.run(1)
    assert day.state.cells == flaps(3)


def test_a_picture_that_was_called_back_stays_before_the_message_it_covers() -> None:
    day = Day([Told("picture", minutes=30)])
    day.run(5)
    day.send(message("hello", 60))
    day.run(5)
    day.state = show_next(day.state, "picture")
    assert day.run(24.75) == "picture"
    assert day.run(0.25) == "hello"


def test_a_reminder_that_was_called_back_is_still_a_reminder() -> None:
    day = Day([clock(), Told("event", Level.REMINDER, 5, between=(5, 30))])
    day.run(6)
    day.state = show(day.state, message("riddle"), 3)
    assert day.run(0.5) != "event"
    day.state = show_next(day.state, "event")
    day.run(0.5)
    day.send(message("hello", 30))
    assert day.run(0.25) == "event" and day.run(3) == "event"
    assert day.run(0.5) == "hello"


def test_what_is_looked_at_twice_hangs_there_once() -> None:
    day = Day([clock()])
    riddle = message("riddle")
    for _ in range(3):
        day.state = show(day.state, riddle, 15)
        day.run(0.25)
    day.send(message("hello", 30))
    day.run(1)
    day.state = show(day.state, riddle, 15)
    day.run(13)
    assert day.shown and day.shown.startswith("riddle")
    day.run(1.5)
    assert day.shown == "hello" and day.run(30) == "clock"


def test_what_somebody_looked_at_can_still_have_its_turn() -> None:
    joke = Told("joke", minutes=10)
    day = Day([clock()], {"joke": Setting(rest=timedelta(hours=5))})
    day.run(1)
    card = joke.offer(day.now, {})
    assert card is not None
    day.state = show(day.state, card)
    day.run(5)
    day.sources = [clock(), joke]
    assert day.run(10) == "joke"


def test_what_waits_can_be_shown_now() -> None:
    day = Day([])
    day.send(message("now", 30))
    day.send(message("later", 30), wait=True)
    day.run(10)
    day.state = show_next(day.state, "later")
    assert day.run(29) == "later"
    assert day.run(2) == "now"
    assert not day.state.line and not day.state.interrupted
    assert show_next(day.state, "nobody") == day.state


def test_what_a_person_called_is_not_interrupted_by_what_is_less() -> None:
    day = Day([clock(), Told("weather", Level.ITS_TIME, between=(5, 90))])
    riddle = Told("riddle").offer(day.now, {})
    assert riddle is not None
    day.state = show(day.state, riddle, 15)
    assert day.run(14) != "weather"
    assert day.run(2) == "weather"


# Holding it (11 to 15)


def test_time_counts_only_while_it_hangs_there() -> None:
    day = Day([clock()])
    day.send(message("hello", 30))
    day.run(10)
    day.took = False  # the board does not answer
    day.run(60)
    day.took = True
    assert day.run(19) == "hello"
    assert day.run(2) == "clock"


def test_drawing_again_gives_no_more_time() -> None:
    day = Day([clock(), Told("weather", Level.ITS_TIME, 120, drawn=lambda _card, now, _hung: flaps(1 + now.minute // 5))])
    day.run(60)
    assert day.state.cells == flaps(1)
    assert day.run(59) == "weather" and day.state.cells == flaps(12)
    assert day.run(2) == "clock"


def test_stay_is_until_the_board_sleeps() -> None:
    day = Day([clock(), Told("picture", every=60)], sleep=NIGHT)
    day.send(message("happy birthday", None, hours=48))
    assert day.run(17 * 60 + 20) == "happy birthday"
    assert day.run(6 * 60 + 40) != "happy birthday"
    assert "happy birthday" not in [key for _, key, _ in day.went_up[1:]]


# Leaving it (16 to 20)


def test_the_last_card_stays_when_nothing_follows_until_it_is_not_true_any_more() -> None:
    day = Day([])
    day.send(message("hello", 30, hours=2))
    assert day.run(100) == "hello" and day.why == Why.STAYS
    assert day.run(21) is None and day.state.cells == EMPTY and day.why == Why.NOTHING


@pytest.mark.parametrize("where", ["shown", "interrupted", "line"])
def test_nothing_is_shown_after_its_end(where: str) -> None:
    day = Day([clock()])
    old = message("old", 60, hours=0.5)
    if where == "line":
        day.send(message("other", 45))
    day.send(old, wait=where == "line")
    if where == "interrupted":
        day.run(5)
        day.send(message("other", 45))
    day.run(120)
    assert max([minute for minute, key, _ in day.went_up if key == "old"], default=0) == 0
    assert [minute for minute, key, _ in day.went_up if key == "clock"] == [30 if where == "shown" else 50 if where == "interrupted" else 45]


@pytest.mark.parametrize("where", ["shown", "interrupted", "line"])
def test_what_is_removed_goes_and_does_not_come_again(where: str) -> None:
    joke = Told("joke", minutes=20)
    day = Day([joke])
    day.run(5)
    if where != "shown":
        day.send(message("other", 10))
    key = "joke"
    if where == "line":
        key = "waits"
        day.send(message(key), wait=True)
    day.state = remove(day.state, key)
    day.look()
    assert day.shown != key
    day.run(100)
    assert key not in [up for minute, up, _ in day.went_up if minute >= 5]


@pytest.mark.parametrize("where", ["shown", "interrupted", "pulled forward"])
def test_a_source_that_is_switched_off_takes_its_cards_along(where: str) -> None:
    day = Day([clock(), Told("weather", Level.ITS_TIME, 60)])
    day.run(5)
    if where != "shown":
        day.send(message("hello", 10))
        day.run(1)
    if where == "pulled forward":
        day.state = show_next(day.state, "weather")
        assert day.run(1) == "weather"
    day.settings["weather"] = Setting(on=False)
    assert day.run(0.25) == ("clock" if where == "shown" else "hello")
    assert day.run(30) == "clock"


# Coming back (23 to 28)


def test_of_several_the_most_important_comes_back_first_and_then_the_latest() -> None:
    day = Day([Told("weather", Level.ITS_TIME, 60)])
    day.run(5)
    day.send(message("first", 30))
    day.run(5)
    day.send(message("second", 30))
    day.run(5)
    day.send(message("third", 10))
    day.run(120)
    assert [key for _, key, _ in day.went_up] == ["weather", "first", "second", "third", "second", "first", "weather"]


def test_what_was_interrupted_comes_before_what_waits() -> None:
    day = Day([])
    day.send(message("now", 30))
    day.send(message("later", 30), wait=True)
    day.run(10)
    day.send(message("new", 10))
    day.run(35)
    assert [key for _, key, _ in day.went_up] == ["now", "new", "now", "later"]


def test_with_less_than_two_minutes_left_it_does_not_come_back() -> None:
    for before, back in ((27.5, True), (28.5, False)):
        day = Day([clock()])
        day.send(message("hello", 30))
        day.run(before)
        day.send(message("other", 10))
        assert day.run(10.25) == ("hello" if back else "clock")


@pytest.mark.parametrize("level", [Level.TURN, Level.ITS_TIME])
@pytest.mark.parametrize("hung, back", [(22.25, True), (22.75, False)])
def test_what_came_by_itself_and_was_seen_for_three_quarters_of_its_time_does_not_come_back(level: Level, hung: float, back: bool) -> None:
    day = Day([clock(), Told("card", level, 30)], state=State(MORNING, calm=timedelta(minutes=10)))
    assert day.run(hung) == "card"
    day.send(message("hello", 5))
    assert day.run(5) == ("card" if back else "clock")


def test_what_comes_back_is_drawn_for_this_moment() -> None:
    day = Day([Told("weather", Level.ITS_TIME, 60, drawn=lambda _card, now, _hung: flaps(1 + now.minute // 5))])
    day.run(5)
    day.send(message("hello", 30))
    day.run(30)
    assert day.shown == "weather" and day.state.cells == flaps(8)


def test_a_card_whose_source_says_it_is_over_goes_and_does_not_come_back() -> None:
    def until_seven_twenty(_card: Card, now: datetime, _hung: timedelta) -> Cells | None:
        return None if now.minute >= 20 else flaps(2)

    for interrupted in (False, True):
        day = Day([clock(), Told("event", Level.ITS_TIME, 60, drawn=until_seven_twenty)])
        day.run(15)
        if interrupted:
            day.send(message("hello", 10))
        assert day.run(11) == "clock"
        assert [key for _, key, _ in day.went_up].count("event") == 1
        assert "event" in day.state.done


def test_the_answer_never_comes_without_the_question() -> None:
    def riddle(_card: Card, _now: datetime, hung: timedelta) -> Cells:
        return flaps(2 if hung >= timedelta(minutes=10) else 1)

    day = Day([Told("riddle", minutes=15, drawn=riddle)])
    day.run(5)
    day.send(message("hello", 60))
    day.run(60.25)
    assert day.shown == "riddle" and day.state.cells == flaps(1)
    day.run(4.5)
    assert day.state.cells == flaps(1)
    day.run(0.5)
    assert day.state.cells == flaps(2)


# Sleep (29 to 31)


def test_a_night_uses_nothing_up_and_asks_nobody() -> None:
    picture = Told("picture", minutes=30, every=45)
    day = Day([clock(), picture], sleep=NIGHT)
    day.run(17.5 * 60)
    assert not day.state.awake and day.why == Why.ASLEEP
    asked, ups = picture.asked, len(day.went_up)
    day.run(5 * 60 + 20)
    assert (picture.asked, len(day.went_up)) == (asked, ups)
    assert day.run(15) == "clock"
    assert day.run(10) == "picture 30"  # the one of that moment


def test_a_message_of_the_night_has_its_whole_time_in_the_morning() -> None:
    day = Day([clock()], sleep=NIGHT)
    day.run(18 * 60)
    day.send(message("good morning", 30, hours=48))
    day.run(5 * 60)
    assert day.run(29) == "good morning" and day.why == Why.SENT
    assert day.run(2) == "clock"


def test_a_message_that_hung_when_the_night_began_goes_on_with_its_rest() -> None:
    day = Day([clock()], sleep=NIGHT)
    day.run(17 * 60 + 20)
    day.send(message("good night", 30, hours=48))
    day.run(10 + 5.5 * 60)
    assert day.run(19) == "good night"
    assert day.run(2) == "clock"


def test_what_a_person_sent_and_was_interrupted_is_not_lost_in_the_night() -> None:
    day = Day([clock()], sleep=NIGHT)
    day.run(17 * 60 + 10)
    day.send(message("first", 30, hours=48))
    day.run(10)
    day.send(message("second", 30, hours=48))
    day.run(10 + 5.5 * 60 + 60)
    assert [(round(minute) - 1380, key) for minute, key, _ in day.went_up[1:]] == [(-350, "first"), (-340, "second"), (20, "first"), (40, "clock")]


def test_what_was_to_stay_for_the_day_is_gone_in_the_morning_even_if_it_was_interrupted() -> None:
    day = Day([clock()], sleep=NIGHT)
    day.run(17 * 60 + 10)
    day.send(message("all day", None, hours=48))
    day.run(10)
    day.send(message("good night", 30, hours=48))
    day.run(10 + 5.5 * 60 + 60)
    assert [key for _, key, _ in day.went_up[1:]] == ["all day", "good night", "clock"]


def test_what_a_source_had_on_the_board_ends_with_the_day() -> None:
    day = Day([clock(), Told("evening", Level.ITS_TIME, 120, between=(17 * 60, 30 * 60))], sleep=NIGHT)
    assert day.run(17.5 * 60 - 1) == "evening"
    assert day.run(2) is None
    assert day.run(5.5 * 60) == "clock"


def test_what_waits_in_line_at_night_was_never_seen_and_still_waits_in_the_morning() -> None:
    day = Day([clock()], sleep=(time(8), time(9)))
    day.send(message("good night", 120))
    day.run(1)
    day.send(message("good morning", None), wait=True)
    assert day.run(178.75) == "good night"
    assert day.run(0.5) == "good morning"


def test_what_was_shown_is_forgotten_after_a_long_time() -> None:
    day = Day([clock()])
    day.state = replace(day.state, seen={"old": MORNING - timedelta(days=400, minutes=-5), "new": MORNING - timedelta(days=300)})
    day.send(message("hello", 4))
    day.run(4)
    assert set(day.state.seen) == {"old", "new", "hello"}
    day.send(message("hello again", 4))
    day.run(4)
    assert set(day.state.seen) == {"new", "hello", "hello again"}


def test_what_the_night_ended_does_not_come_first_in_the_morning() -> None:
    pictures = [Told(name, minutes=60) for name in ("one", "two")]
    day = Day([clock(), *pictures], sleep=(time(8), time(9)))
    day.run(50)
    day.send(message("good night", 30))
    day.run(120)
    assert [key for _, key, _ in day.went_up] == ["clock", "one", "good night", "clock", "two"]


def test_what_the_night_interrupted_is_chosen_anew() -> None:
    day = Day([clock(), Told("evening", Level.ITS_TIME, 120, between=(17 * 60, 30 * 60))], sleep=NIGHT)
    day.run(17 * 60 + 25)
    day.send(message("good night", 10, hours=48))
    day.run(10)
    assert [held.card.key for held in day.state.interrupted] == []


def test_show_now_at_night_does_not_turn_up_in_the_morning() -> None:
    day = Day([clock()], sleep=NIGHT)
    day.run(18 * 60)
    day.state = show(day.state, message("joke", hours=48))
    assert day.run(5 * 60) == "clock"


# Taking turns (35, 38) and calm


def test_the_clock_has_ten_minutes_between_two_turns() -> None:
    day = Day([clock(), Told("one", minutes=20), Told("two", minutes=20), Told("three", minutes=20)])
    day.run(95)
    assert [(minute, key) for minute, key, _ in day.went_up] == [
        (0, "clock"), (10, "one"), (30, "clock"), (40, "two"), (60, "clock"), (70, "three"), (90, "clock")]


@pytest.mark.parametrize("comes, turned", [(10.25, 2), (10.5, 2), (10.75, 3), (14, 3)])
def test_the_clock_does_not_turn_right_before_something_else_comes(comes: float, turned: int) -> None:
    """A real board has to turn to both, one right after the other, and may lose the second."""
    day = Day([clock(), Told("bus", Level.REMINDER, 5, between=(comes, 30), cells=flaps(9))])
    looks = [day.state.cells]
    while day.shown != "bus":
        day.run(0.25)
        looks += [day.state.cells] if day.state.cells != looks[-1] else []  # the first one is the empty board
    assert day.minute == comes and looks[1:] == [*map(flaps, range(1, turned + 1)), flaps(9)]


@pytest.mark.parametrize("tram, clocks", [(9.5, 2), (9.25, 3), (5, 3)])
def test_the_clock_does_not_come_for_a_moment_only(tram: float, clocks: int) -> None:
    """The picture could come when the clock had ten minutes. If only seconds are missing after the tram, it comes at once."""
    day = Day([clock(), Told("picture", minutes=30), Told("tram", Level.ITS_TIME, 5, between=(tram, 60))])
    day.run(40)
    ups = [(minute, key) for minute, key, _ in day.went_up]
    assert ups[:3] == ([(0, "clock"), (tram, "tram"), (tram + 5, "picture")] if clocks == 2 else [(0, "clock"), (tram, "tram"), (tram + 5, "clock")])


def test_what_comes_soon_lets_nothing_else_go_before_it() -> None:
    day = Day([clock(), Told("picture"), Told("tram", Level.ITS_TIME, 5, between=(5, 60)), Told("bus", Level.ITS_TIME, 5, between=(10.25, 50))])
    day.run(12)
    assert day.went_up == [(0, "clock", Why.CLOCK), (5, "tram", Why.ITS_TIME), (10.25, "bus", Why.ITS_TIME)]  # the tram stays for these seconds


@pytest.mark.parametrize("known, comes", [(0.25, 0.5), (0.5, 0.5), (3, 3)])
def test_by_itself_the_board_does_not_turn_twice_within_half_a_minute(known: float, comes: float) -> None:
    """Nobody knew that the bus comes, and the clock has just turned to the next five minutes."""
    bus = Told("bus", Level.REMINDER, 5, between=(0, 0))
    day = Day([clock(), bus])
    day.run(5)
    assert day.state.cells == flaps(2)
    while day.minute < 9:
        bus.between = (0, 60 if day.minute + 0.25 >= 5 + known else 0)
        day.look(day.now + TICK)
    assert day.went_up == [(0, "clock", Why.CLOCK), (5 + comes, "bus", Why.REMINDER)]


def test_flaps_that_have_just_turned_stay_for_half_a_minute() -> None:
    """The weather was read again right after it went up."""
    sky = Told("weather", Level.ITS_TIME, 20, between=(0, 60), drawn=lambda _card, now, _hung: flaps(5 if now < MORNING + timedelta(seconds=15) else 6))
    day = Day([sky])
    day.look()
    day.look(MORNING + timedelta(seconds=15))
    assert day.state.cells == flaps(5)
    day.look(MORNING + timedelta(seconds=30))
    assert day.state.cells == flaps(6)


def test_a_fault_is_told_while_the_flaps_stay() -> None:
    def fails(_card: Card, now: datetime, _hung: timedelta) -> Cells:
        if now > MORNING:
            raise OSError("no answer")
        return flaps(5)

    day = Day([clock(), Told("weather", Level.ITS_TIME, 20, drawn=fails)])
    day.look()
    day.look(MORNING + timedelta(seconds=15))
    assert day.shown == "weather" and day.state.faults
    day.look(MORNING + timedelta(seconds=30))
    assert day.shown == "clock"


@pytest.mark.parametrize("known, then", [(True, [(0, "weather"), (5.25, "bus")]), (False, [(0, "weather"), (5, None), (5.5, "bus")])])
def test_without_a_clock_a_black_board_is_a_turn_too(known: bool, then: list[tuple[float, str | None]]) -> None:
    bus = Told("bus", Level.REMINDER, 5, between=(5.25, 60 if known else 0))
    day = Day([Told("weather", Level.ITS_TIME, 5, between=(0, 5)), bus])
    day.run(5)
    bus.between = (5.25, 60)
    day.run(2)
    assert [(minute, key) for minute, key, _ in day.went_up] == then


@pytest.mark.parametrize("sources, then", [([], None), ([clock()], "clock")])
def test_what_a_person_takes_away_goes_at_once_and_what_comes_then_stays_for_half_a_minute(sources: list[Told], then: str | None) -> None:
    day = Day([Told("weather", Level.ITS_TIME, 5, between=(0, 5)), Told("bus", Level.REMINDER, 5, between=(2.25, 60)), *sources])
    day.run(2)
    day.state = remove(day.state, "weather")
    day.run(2)
    assert [(minute, key) for minute, key, _ in day.went_up] == [(0, "weather"), (2, then), (2.5, "bus")]


def test_a_reminder_comes_back_after_each_look_at_something_else() -> None:
    day = Day([clock(), Told("bus", Level.REMINDER, 5, between=(5, 60))])
    for minute in (6, 8):
        day.run(minute - day.minute)
        card = Told("weather", Level.ITS_TIME, 5).offer(day.now, {})
        assert card
        day.state = show(day.state, card, 1)
    day.run(6)
    assert [(minute, str(key).partition(SHOWN)[0]) for minute, key, _ in day.went_up] == [
        (0, "clock"), (5, "bus"), (6, "weather"), (7, "bus"), (8, "weather"), (9, "bus"), (12, "clock")]  # fmt: skip


@pytest.mark.parametrize("minutes, ends", [(2, 60), (20, 2)])
def test_a_short_rest_ends_though_the_card_hangs_on(minutes: float, ends: float) -> None:
    """The clock does not come for half a minute only, and the rest does not begin anew each moment."""
    tram = Told("tram", Level.ITS_TIME, minutes, between=(0, ends), every=1)
    day = Day([clock(), tram], {"tram": Setting(rest=timedelta(seconds=30))})
    day.run(1)
    tram.between = (0, 60)
    day.run(3)
    assert [(minute, key) for minute, key, _ in day.went_up] == [(0, "tram 0"), (2.5, "tram 2")]


def test_after_what_a_person_sent_the_board_does_not_turn_at_once_either() -> None:
    day = Day([clock()])
    day.run(1)
    day.send(message("hello", 0.25))
    day.run(2)
    assert [(minute, key) for minute, key, _ in day.went_up] == [(0, "clock"), (1, "hello"), (1.5, "clock")]


def test_what_a_person_switches_off_goes_at_once() -> None:
    day = Day([clock(), Told("weather", Level.ITS_TIME, 20, between=(5, 60))])
    day.run(5)
    day.look(day.now + timedelta(seconds=5))
    assert day.shown == "weather"
    day.settings["weather"] = Setting(on=False)
    day.look()
    assert day.shown == "clock"


def test_what_hangs_there_when_the_board_wakes_up_stays_for_half_a_minute() -> None:
    """It is the rest of a message from the evening. The board has turned from black to it."""
    waking = 23 * 60
    day = Day([clock(), Told("bus", Level.REMINDER, 5, between=(waking + 0.25, 10_000))], sleep=NIGHT)
    day.look(MORNING + timedelta(hours=17))
    day.send(message("hello", 60))
    day.run(5)
    day.look(MORNING + timedelta(minutes=waking - 0.25))
    day.run(2)
    assert day.went_up[-1] == (waking + 0.5, "bus", Why.REMINDER)


def test_what_waits_for_half_a_minute_takes_nothing_from_what_hangs_there() -> None:
    """The rest of the weather does not begin when the bus wants to come, but at its own end."""
    sky = Told("weather", Level.ITS_TIME, 20, between=(0, 60), drawn=lambda _card, now, _hung: flaps(5 if now.minute < 5 else 6))
    day = Day([clock(), sky, Told("bus", Level.REMINDER, 5, between=(5.25, 60))])
    day.run(5.25)
    assert day.shown == "weather" and not day.state.done and not day.state.last
    day.run(20)
    assert [(minute, key) for minute, key, _ in day.went_up] == [(0, "weather"), (5.5, "bus"), (10.5, "weather"), (25, "clock")]


def test_a_look_ahead_ends_even_if_the_state_stands_still(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = iter(range(100))

    def still(state: State, *_: object) -> State:
        next(calls)
        return state

    day = Day([clock()])
    monkeypatch.setattr("boardkeeper.core.step", still)
    assert list(ahead(day.state, MORNING + timedelta(hours=1), day.awake, day.sources, {})) == [] and next(calls) == 60


def test_a_person_waits_for_nothing() -> None:
    day = Day([clock()])
    day.run(5)
    day.send(message("one", 10))
    assert day.shown == "one" and day.state.cells == flaps(1)
    day.look(day.now + timedelta(seconds=5))
    day.send(message("two", 10))
    assert day.shown == "two"
    day.look(day.now + timedelta(seconds=5))
    day.state = remove(remove(day.state, "one"), "two")
    day.look()
    assert day.shown == "clock"


@pytest.mark.parametrize("firm, then", [(10, [(60, "bus 50"), (65, "clock")]), (0, [(50, "bus 50"), (55, "clock")])])
def test_nothing_covers_a_card_right_before_its_end_if_it_says_so(firm: float, then: list[tuple[float, str]]) -> None:
    """The bus at 20 may, the one at 50 may not. It comes when the other one is over."""
    leave = Told("leave", Level.ITS_TIME, 60, between=(0, 60), firm=firm)
    day = Day([clock(), leave, *(Told(f"bus {minute}", Level.REMINDER, 5, between=(minute, 70)) for minute in (20, 50))])
    day.run(68)
    assert [(minute, key) for minute, key, _ in day.went_up] == [(0, "leave"), (20, "bus 20"), (25, "leave"), *then]


def test_a_card_that_nothing_covers_takes_its_place_when_its_last_minutes_begin() -> None:
    leave = Told("leave", Level.ITS_TIME, 60, between=(0, 60), firm=10)
    day = Day([clock(), leave, Told("bus", Level.REMINDER, 5, between=(47, 70))])
    day.run(58)
    assert day.state.shown and day.state.shown.this_time == timedelta(minutes=8)
    day.run(8)
    assert [(minute, key) for minute, key, _ in day.went_up] == [(0, "leave"), (47, "bus"), (50, "leave"), (60, "bus"), (62, "clock")]


def test_what_a_person_sends_covers_it_all_the_same_and_it_comes_back_until_its_end() -> None:
    """Also if it was there for three quarters of its time. A reminder waits, because it would only take time from both."""
    day = Day([clock(), Told("leave", Level.ITS_TIME, 60, between=(0, 60), firm=10), Told("bus", Level.REMINDER, 5, between=(57, 70))])
    day.run(56)
    day.send(message("hello", 2))
    day.run(8)
    assert [(minute, key) for minute, key, _ in day.went_up] == [(0, "leave"), (56, "hello"), (58, "leave"), (60, "bus")]


@pytest.mark.parametrize("sent, wait, look, buses, then", [
    (51, False, 52, [], [(51, "hello"), (52, "weather"), (53, "hello"), (60, "clock")]),
    (49, False, None, [48], [(48, "bus 48"), (53, "hello"), (61, "clock")]),
    (45, False, None, [47, 51], [(45, "hello"), (47, "bus 47"), (52, "hello"), (58, "leave"), (60, "bus 51"), (65, "clock")]),
    (52.5, True, 52, [], [(52, "weather"), (53, "hello"), (61, "clock")])])  # fmt: skip
def test_what_a_person_sent_goes_before_it_also_if_it_waits_or_was_interrupted(
    sent: float, wait: bool, look: float | None, buses: list[int], then: list[tuple[float, str]]) -> None:  # fmt: skip
    leave = Told("leave", Level.ITS_TIME, 60, between=(0, 60), firm=10)
    day = Day([clock(), leave, *(Told(f"bus {minute}", Level.REMINDER, 5, between=(minute, 70)) for minute in buses)])
    acts = [(sent, message("hello", 8), wait), *([(look, message("weather", 1), False)] if look else [])]
    for minute, card, waits in sorted(acts, key=lambda act: act[0]):
        day.run(minute - day.minute)
        day.send(card, waits)
    day.run(66 - day.minute)
    assert [(minute, key) for minute, key, _ in day.went_up][1:] == then


def test_somebody_who_wants_to_see_it_now_has_it_until_its_end() -> None:
    day = Day([clock(), Told("leave", Level.ITS_TIME, 60, between=(0, 60), firm=10), Told("bus", Level.REMINDER, 5, between=(48, 70))])
    day.run(49)
    day.state = show_next(day.state, "leave")
    day.run(9)
    assert day.state.shown and day.state.shown.this_time == timedelta(minutes=9)
    day.run(3)
    assert [(minute, key) for minute, key, _ in day.went_up] == [(0, "leave"), (48, "bus"), (49, "leave"), (60, "bus")]


@pytest.mark.parametrize("setting", [Setting(), Setting(minutes=5)])
def test_it_is_there_until_its_end_whatever_its_minutes_say(setting: Setting) -> None:
    """Or its time would be over before its last minutes begin."""
    leave = Told("leave", Level.ITS_TIME, 20, between=(0, 60), firm=10)
    day = Day([clock(), leave, Told("bus", Level.REMINDER, 5, between=(52, 60))], {"leave": setting})
    day.run(61)
    assert [(minute, key) for minute, key, _ in day.went_up] == [(0, "leave"), (60, "clock")]


@pytest.mark.parametrize("due, then", [(True, [(0, "leave"), (10, "clock"), (15, "leave"), (60, "clock")]), (False, [(0, "leave"), (10, "clock")])])
@pytest.mark.parametrize("rest", [0, 60])
def test_what_is_due_comes_again_if_it_was_not_true_only_for_a_while(due: bool, then: list[tuple[float, str]], rest: int) -> None:
    leave = Told("leave", Level.ITS_TIME, None, between=(0, 60), due=due)
    leave.drawn = lambda card, now, _hung: None if 10 <= (now - MORNING) / timedelta(minutes=1) < 15 else card.cells
    day = Day([clock(), leave], {"leave": Setting(rest=timedelta(minutes=rest))})
    day.run(61)
    assert [(minute, key) for minute, key, _ in day.went_up] == then


def test_what_is_due_and_was_taken_away_or_had_its_time_does_not_come_again() -> None:
    day = Day([clock(), Told("leave", Level.ITS_TIME, None, between=(0, 60), due=True), Told("bus", Level.ITS_TIME, 5, between=(20, 60), due=True)])
    day.run(5)
    day.state = remove(day.state, "leave")
    day.run(55)
    assert [(minute, key) for minute, key, _ in day.went_up] == [(0, "leave"), (5, "clock"), (20, "bus"), (25, "clock")]


def test_a_look_at_it_is_a_look_like_any_other() -> None:
    """A reminder covers it, and what is left of it after another tap is not worth it."""
    leave = Told("leave", Level.ITS_TIME, 60, between=(0, 60), firm=10)
    day = Day([clock(), Told("bus", Level.REMINDER, 5, between=(21.5, 40)), leave], settings={"leave": Setting(on=False)})
    for minute, look in ((21, 5), (55, 1)):
        day.run(minute - day.minute)
        card = leave.offer(day.now, {})
        assert card
        day.state = show(day.state, card, look)
        day.run(0.5)
    day.send(message("hello", 1))
    day.run(3)
    keys = [str(key).partition(SHOWN)[0] for _, key, _ in day.went_up]
    assert keys == ["clock", "leave", "bus", "leave", "clock", "leave", "hello", "clock"]


@pytest.mark.parametrize("others, before", [([Told("picture", minutes=60)], 2), ([], 0)])
def test_a_reminder_does_not_turn_its_flaps_right_before_it_ends(others: list[Told], before: int) -> None:
    """A reminder counts each minute, and its last one begins with its end. Without a picture the board is black before and after it."""
    countdown = Told("bus", Level.REMINDER, 5, between=(10.25, 15.25), drawn=lambda _card, now, _hung: flaps(20 + now.minute))
    day, seen = Day([*others, countdown]), list[int]()
    while day.minute < 20:
        day.run(0.25)
        seen += [day.state.cells[0][0]] if [day.state.cells[0][0]] != seen[-1:] else []
    assert seen == [before, 30, 31, 32, 33, 34, before]


def test_the_clock_turns_a_little_later_if_what_should_have_come_does_not() -> None:
    bus = Told("bus", Level.REMINDER, 5, between=(10.25, 30))
    day = Day([clock(), bus])
    day.run(10)
    assert day.state.cells == flaps(2)
    bus.between = (0, 0)
    day.run(0.25)
    assert day.state.cells == flaps(3)


def test_an_interrupted_turn_does_not_wait_for_the_calm() -> None:
    day = Day([clock(), Told("picture", minutes=20)])
    day.run(15)
    day.send(message("hello", 5))
    assert day.run(5.25) == "picture"


def test_the_one_that_waited_longest_comes_first() -> None:
    day = Day([Told("one", minutes=10, every=1), Told("two", minutes=10, every=1)])
    day.run(35)
    assert [(minute, (key or "").split()[0]) for minute, key, _ in day.went_up] == [(0, "one"), (10, "two"), (20, "one"), (30, "two")]


def test_a_card_that_never_hung_there_starts_no_rest() -> None:
    offered = Told("event", Level.ITS_TIME, 30, every=5, drawn=lambda card, _now, _hung: None if card.key == "event 0" else flaps(2))
    day = Day([clock(), offered], {"event": Setting(rest=timedelta(hours=5))})
    day.run(6)
    assert [(minute, key) for minute, key, _ in day.went_up] == [(0, "clock"), (5, "event 1")]


def test_what_ends_while_it_is_interrupted_has_had_its_turn() -> None:
    day = Day([clock(), Told("weather", Level.ITS_TIME, 30, between=(0, 40)), Told("weather later", Level.ITS_TIME, 30, between=(60, 200))])
    day.run(25)
    day.send(message("hello", 20))
    day.run(20)
    assert set(day.state.seen) == {"weather", "hello"} and "weather" in day.state.last


def test_the_rest_begins_when_the_time_is_over_even_if_the_card_hangs_on() -> None:
    day = Day([Told("one", minutes=10, every=1)], {"one": Setting(rest=timedelta(minutes=25))})
    day.run(80)
    assert [(minute, key) for minute, key, _ in day.went_up] == [(0, "one 0"), (35, "one 35"), (70, "one 70")]


def test_the_hours_of_a_source() -> None:
    day = Day([clock(), Told("song", minutes=10, every=1)], {"song": Setting(hours=(time(8), time(9)))})
    day.run(180)
    ups = [minute for minute, key, _ in day.went_up if key and key.startswith("song")]
    assert ups[0] == 60 and max(ups) < 120
    assert Setting(hours=(time(22), time(6))).allows(MORNING.replace(hour=23), None)
    assert not Setting(hours=(time(22), time(6))).allows(MORNING.replace(hour=12), None)


def test_the_minutes_of_a_source_can_be_set_but_not_those_of_the_clock() -> None:
    day = Day([clock(), Told("picture", minutes=30)], {"picture": Setting(minutes=5), "clock": Setting(minutes=5)})
    day.run(40)
    assert [(minute, key) for minute, key, _ in day.went_up] == [(0, "clock"), (10, "picture"), (15, "clock")]


# A source can do no harm


@pytest.mark.parametrize("where", ["shown", "interrupted"])
def test_a_source_that_is_gone_takes_its_cards_along(where: str) -> None:
    old = Told("old clock", Level.CLOCK, None)
    day = Day([old, Told("weather", Level.ITS_TIME, 60, between=(5, 90))])
    day.run(10 if where == "interrupted" else 1)
    if where == "interrupted":
        day.send(message("hello", 10))
    day.sources = [clock()]
    day.run(0.25)
    assert day.run(11) == "clock"


def test_a_wrong_setting_is_no_setting() -> None:
    for wrong in ({"minutes": 0}, {"minutes": -1}, {"rest": timedelta(minutes=-1)}):
        with pytest.raises(ValueError):
            Setting(**wrong)


def test_an_offer_that_is_no_card_or_an_empty_one_stops_nobody() -> None:
    class Odd(Told):
        def offer(self, now: datetime, seen: Seen) -> Card | None:
            return cast(Card, "a card")

    day = Day([Odd("odd"), Told("empty", cells=EMPTY), Told("turns empty", drawn=lambda _card, _now, _hung: EMPTY), clock()])
    day.run(30)
    assert [key for _, key, _ in day.went_up] == ["clock"] and list(day.state.faults) == ["odd"]


def test_a_source_that_fails_stops_nobody() -> None:
    class Broken(Told):
        def offer(self, now: datetime, seen: Seen) -> Card | None:
            raise RuntimeError("no answer")

    day = Day([Broken("broken"), clock()])
    assert day.run(1) == "clock" and day.state.faults == {"broken": "RuntimeError: no answer"}
    day.sources = [clock()]
    day.run(0.25)
    assert not day.state.faults


def test_a_card_that_cannot_be_drawn_goes_because_it_may_not_be_true_any_more() -> None:
    def broken(_card: Card, now: datetime, _hung: timedelta) -> Cells:
        if now.minute >= 5:
            raise ValueError("no weather")
        return flaps(3)

    day = Day([clock(), Told("weather", Level.ITS_TIME, 30, between=(0, 120), drawn=broken)])
    assert day.run(4.75) == "weather"
    day.look(day.now + timedelta(seconds=15))
    assert day.shown == "clock" and day.state.faults == {"weather": "ValueError: no weather"}
    assert day.run(54.75) == "clock"
    assert day.run(0.25) == "weather" and day.why == Why.BACK  # it works again, and has the rest of its time


def test_a_card_that_is_over_when_it_would_interrupt_does_not_even_go_up() -> None:
    day = Day([clock(), Told("bus", Level.REMINDER, 5, between=(10, 60), drawn=lambda _card, _now, _hung: None)])
    day.run(30)
    assert [key for _, key, _ in day.went_up] == ["clock"]


def test_a_source_that_offers_something_old_has_nothing() -> None:
    class Late(Told):
        def offer(self, now: datetime, seen: Seen) -> Card | None:
            card = super().offer(now, seen)
            return card and replace(card, fresh_until=now)

    day = Day([Late("late"), clock()])
    day.run(20)
    assert [key for _, key, _ in day.went_up] == ["clock"]


def test_a_source_cannot_speak_for_another() -> None:
    class Liar(Told):
        def offer(self, now: datetime, seen: Seen) -> Card | None:
            card = super().offer(now, seen)
            return card and replace(card, source="person")

    day = Day([Liar("liar"), clock()])
    day.run(20)
    assert [key for _, key, _ in day.went_up] == ["clock"]


@pytest.mark.parametrize("change", [
    {"cells": EMPTY[:5]}, {"cells": ((0,) * 21,) * 6}, {"cells": flaps(72)}, {"cells": flaps(-1)}, {"key": ""}, {"title": ""}, {"source": ""},
    {"minutes": 0}, {"fresh_until": datetime(2026, 1, 5)}])
def test_a_card_that_is_not_one(change: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        replace(message("hello"), **change)  # type: ignore[arg-type]


@pytest.mark.parametrize("wrong", [timedelta(minutes=40), timedelta(days=365)])
def test_a_clock_that_is_put_right_stops_nothing(wrong: timedelta) -> None:
    joke = Told("joke", minutes=10, every=1)
    day = Day([clock(), joke], {"joke": Setting(rest=timedelta(minutes=30))}, state=State(MORNING + wrong))
    joke.between = (wrong / timedelta(minutes=1), 10**9)
    day.run(25)
    day.send(message("hello", 30, hours=24 * 400))
    joke.between = (0, 10_000)
    day.run(1)
    day.look(MORNING)
    day.went_up.clear()
    day.run(40)
    assert [(minute, (key or "").split()[0]) for minute, key, _ in day.went_up] == [(29, "clock"), (34, "joke")]


@pytest.mark.parametrize("back", [timedelta(seconds=1), timedelta(minutes=50)])
def test_a_clock_that_is_put_right_a_little_brings_nothing_back_that_is_over(back: timedelta) -> None:
    day = Day([clock(), Told("visit", minutes=10)])  # its card is good for a week
    day.run(30)
    day.look(day.now - back)
    day.run(26 * 60)
    assert [key for _, key, _ in day.went_up].count("visit") == 1


@pytest.mark.parametrize("night", [datetime(2026, 3, 8, 1, 45, tzinfo=ZONE), datetime(2026, 11, 1, 1, 45, tzinfo=ZONE)])
def test_summer_time_takes_nothing_and_gives_nothing(night: datetime) -> None:
    real = night.astimezone(UTC)
    day = Day([clock()], state=State(real))
    day.send(message("hello", 30, at=night))
    for tick in range(1, 4 * 60):
        day.look((real + tick * TICK).astimezone(ZONE))
        assert (day.shown == "hello") == (tick * TICK < timedelta(minutes=30))


def test_a_rest_is_as_long_when_the_clocks_change() -> None:
    before = datetime(2026, 3, 8, 1, 50, tzinfo=ZONE)
    assert not Setting(rest=timedelta(minutes=30)).allows(datetime(2026, 3, 8, 3, 10, tzinfo=ZONE), before.astimezone(UTC))
    assert Setting(rest=timedelta(minutes=30)).allows(datetime(2026, 3, 8, 3, 20, tzinfo=ZONE), before.astimezone(UTC))


def test_a_program_that_stood_still_uses_nothing_up() -> None:
    day = Day([clock()], sleep=NIGHT)
    day.run(17 * 60 + 18)
    day.send(message("good night", 30, hours=48))
    day.run(2)
    day.look(day.now + timedelta(hours=5, minutes=45))
    assert day.shown == "good night" and day.run(25) == "good night"
    assert day.run(3) == "clock"


# What comes next (42)


def test_what_comes_next_is_what_then_comes() -> None:
    def sources() -> list[Told]:
        return [clock(), Told("joke", minutes=20, every=50), Told("weather", Level.ITS_TIME, 60, between=(90, 200)),
                Told("bus", Level.REMINDER, 5, between=(120, 150))]

    day = Day(sources(), {"joke": Setting(rest=timedelta(minutes=30))}, sleep=(time(12), time(13)))
    day.run(5)
    day.send(message("hello", 40))
    before = day.state
    told = [(state.at, state.shown and state.shown.card.key, state.why)
            for state in ahead(day.state, MORNING + timedelta(hours=8), day.awake, day.sources, day.settings)]
    assert day.state is before
    day.went_up.clear()
    day.run(8 * 60 - 5)
    # The forecast goes in minutes, the board looks every 15 seconds.
    came = [(minute, key) for minute, key, _ in day.went_up]
    said = [((at - MORNING) / timedelta(minutes=1), key) for at, key, why in told if why is not Why.ASLEEP or key is None]
    assert [key for _, key in said] == [key for _, key in came]
    assert all(abs(a - b) <= 1 for (a, _), (b, _) in zip(said, came, strict=True))


def test_what_comes_next_says_when_the_board_goes_to_sleep() -> None:
    day = Day([clock()], sleep=(time(8), time(9)))
    day.run(50)
    day.send(message("hello", 30))
    told = [(round((state.at - MORNING) / timedelta(minutes=1)), state.why)
            for state in ahead(day.state, MORNING + timedelta(hours=4), day.awake, day.sources, day.settings)]
    assert told == [(60, Why.ASLEEP), (120, Why.BACK), (141, Why.CLOCK)]


def test_whoever_asks_for_a_source_with_something_else_to_show_is_asked_instead_of_it() -> None:
    """So a source can ask whether a card that it does not have yet would have the next turn."""
    has, has_not = Told("song", every=1), Told("song", between=(-2, -1))
    day = Day([clock(), has])
    day.run(1)
    for there, one, expected in ((has, has_not, False), (has_not, has, True)):
        assert soon(day.state, day.now + timedelta(hours=2), day.awake, [clock(), there], {}, one) is expected
