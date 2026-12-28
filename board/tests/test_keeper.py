"""The program that goes on: a restart, people at two displays, and things that break."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import time, timedelta
from pathlib import Path
from time import monotonic
from typing import Any

import pytest

from boardkeeper import store as store_module
from boardkeeper.card import Level, Setting, Source
from boardkeeper.core import Why
from boardkeeper.errors import Not
from boardkeeper.flaps import EMPTY, words
from boardkeeper.house import House, Weather
from boardkeeper.keeper import OWN, SAVE, Keeper, setting, told_setting
from boardkeeper.sources.drawings import Drawings
from boardkeeper.sources.shelf import Shelf, Thing
from boardkeeper.store import AWAY, SILENT, Hung, Store
from tests.day import MORNING, NIGHT, Told, clock
from tests.test_store import Disk, until

MINUTE = timedelta(minutes=1)
HELLO = words("Hello")


class Home:
    """A keeper, with a clock that only the test moves."""

    def __init__(self, path: Path, sources: Sequence[Source] | None = None, **how: Any) -> None:
        self.path, self.now, self.how = path / "board.db", MORNING, how
        self.sources = [clock(), Told("quote", every=60)] if sources is None else sources
        self.store = Store(str(self.path))
        self.start()

    def start(self) -> None:
        how: dict[str, Any] = {"settings": {}, "quiet": None, **self.how}
        self.store.close()
        self.store = Store(str(self.path))
        self.keeper = Keeper(self.store, House(), self.sources, clock=lambda: self.now, **how)

    def run(self, minutes: float) -> str:
        """So many minutes go by. What hangs then?"""
        end = self.now + minutes * MINUTE
        while self.now < end:
            self.now += timedelta(seconds=15)
            self.keeper.tick()
        return self.shown

    @property
    def shown(self) -> str:
        shown = self.keeper.state.shown
        return shown.card.title if shown else ""

    def hung(self) -> list[Hung]:
        return self.store.hung(OWN, MORNING - timedelta(days=1), MORNING + timedelta(days=3))


@pytest.fixture
def home(tmp_path: Path) -> Home:
    return Home(tmp_path)


def test_what_hangs_there_is_written_down_once_with_its_reason(home: Home) -> None:
    home.run(45)
    assert [(one.title, one.why, (one.at - MORNING) / MINUTE) for one in home.hung()] == [
        ("Clock", Why.CLOCK, 0.25), ("Quote", Why.TURN, 10.25), ("Clock", Why.CLOCK, 40.25)]
    assert home.hung()[0].turns == 2  # the time turned its flaps once, and not again right before the quote


def test_a_restart_loses_nothing(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    calm, shaken = Home(tmp_path / "a"), Home(tmp_path / "b")
    for home in (calm, shaken):
        home.run(20)
        home.keeper.message(HELLO, "Hello", 30, number="1")
        home.keeper.message(words("Movie"), "Movie", 10, wait=True, number="2")
    for _ in range(9):
        calm.run(10)
        shaken.run(10)
        shaken.keeper.save()
        shaken.start()
    assert shaken.hung() == calm.hung() and len(calm.hung()) > 5


def test_what_was_seen_is_known_even_if_nobody_can_read_the_rest(home: Home) -> None:
    home.run(45)
    seen = home.keeper.state.seen
    home.store.flush()
    home.store.tell("state", {"from": "another program"})
    home.start()
    assert home.shown == "" and home.keeper.state.seen == seen != {}
    home.now += timedelta(days=4000)
    home.start()
    assert home.keeper.state.seen == {}


def test_old_weather_is_no_weather(home: Home) -> None:
    home.keeper.house.weather = Weather("Sunny", 50, 60, 40, 30, 5, home.now)
    home.run(100)
    assert home.keeper.house.weather
    home.run(30)
    assert home.keeper.house.weather is None


def test_a_crash_costs_no_more_than_a_minute(home: Home) -> None:
    home.run(20)
    hung = home.keeper.state.shown and home.keeper.state.shown.hung
    home.start()
    again = home.keeper.state.shown and home.keeper.state.shown.hung
    assert hung and again and timedelta(0) <= hung - again <= SAVE


def test_the_same_request_twice_is_one_message(home: Home) -> None:
    home.run(1)
    for _ in range(2):
        home.keeper.message(HELLO, "Hello", 5, number="17")
    home.run(6)
    home.keeper.message(HELLO, "Hello", 5, number="17")
    assert home.shown == "Clock" and [one.title for one in home.hung()].count("Hello") == 1
    home.keeper.message(HELLO, "Hello", 5)
    assert home.shown == "Hello"


def test_what_somebody_has_just_sent_does_not_come_by_itself_soon_after(tmp_path: Path) -> None:
    things = [Thing("one", "Hello", HELLO), Thing("two", "Be kind", words("Be kind"))]
    home = Home(tmp_path, [clock(), Shelf("messages", "Messages", lambda: things)])
    home.run(1)
    home.keeper.message(HELLO, "Hello", 5)
    home.run(10 * 60)
    assert [one.title for one in home.hung() if one.source == "messages"] == ["Be kind"]


def test_a_message_can_wait_and_two_displays_do_not_move_it_twice(home: Home) -> None:
    home.run(1)
    home.keeper.message(HELLO, "Hello", 30)
    for name in ("one", "two", "three"):
        home.keeper.message(words(name), name, 5, wait=True, number=name)
    for _ in range(2):  # both people saw it behind the second one
        home.keeper.earlier("message three", "message two")
    assert [held.card.title for held in home.keeper.state.line] == ["one", "three", "two"]
    home.keeper.earlier("message nothing", "message two")
    home.keeper.show("message two")
    assert home.shown == "two" and home.keeper.state.why is Why.CALLED
    home.keeper.remove("message two")
    home.keeper.remove("message two")
    assert home.shown == "Hello"


def test_an_empty_board_throws_nothing_away(home: Home) -> None:
    home.run(15)
    assert home.shown == "Quote"
    home.keeper.clear()
    home.keeper.clear()
    assert home.keeper.state.cells == EMPTY and home.shown == "An empty board" and home.hung()[-1].cells == EMPTY
    assert home.run(29) == "An empty board" and home.run(2) == "Quote" and home.keeper.state.why is Why.BACK


def test_a_second_tap_on_the_empty_board_is_not_twice_as_long(tmp_path: Path) -> None:
    home = Home(tmp_path, [clock(), Told("reminder", Level.REMINDER, 5, between=(0, 30))])
    assert home.run(1) == "Reminder"
    home.keeper.clear()
    home.keeper.clear()
    assert home.shown == "Reminder" and home.run(5) == "An empty board"
    home.run(20)
    home.keeper.message(HELLO, "Hello", 5)
    home.keeper.clear()  # now somebody wants it again
    assert home.shown == "An empty board" and home.run(29.5) == "An empty board" and home.run(1) == "Hello"
    assert home.run(5) == "Clock"


def test_a_surprise(tmp_path: Path) -> None:
    home = Home(tmp_path, [clock(), Drawings(), Told("quote")], fun=("drawings",))
    home.run(1)
    home.keeper.surprise()
    first = home.shown
    home.keeper.surprise()  # a double tap
    assert home.shown == first != "Clock"
    home.run(0.5)
    home.keeper.surprise()
    assert home.shown not in (first, "Clock", "Quote")


def test_without_a_surprise_it_says_so(home: Home) -> None:
    home.run(1)
    for _ in range(2):  # also if somebody has just looked at something else
        with pytest.raises(Not, match="no surprise"):
            home.keeper.surprise()
        home.keeper.look("quote")
        home.run(0.5)


def test_one_can_look_at_what_a_source_has(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    broken = Told("broken")
    home = Home(tmp_path, [clock(), Told("quote", every=60), Told("empty", between=(900, 901)), broken], settings={"quote": Setting(on=False), "broken": Setting(on=False)})
    home.run(1)
    home.keeper.look("quote")
    assert home.shown == "Quote" and home.keeper.state.why is Why.CALLED and home.run(1.25) == "Clock"
    for key, reason in (("empty", "nothing to show now: A source"), ("gone", "not there any more")):
        with pytest.raises(Not, match=reason):
            home.keeper.look(key)
    broken.offer = lambda now, seen: 1 / 0  # type: ignore[assignment,method-assign,return-value]
    with pytest.raises(Not, match="does not work"):
        home.keeper.look("broken")
    assert home.keeper.broken() == {} and "source broken: ZeroDivisionError in test_keeper.py, line " in caplog.text and home.shown == "Clock"


# Settings


def test_two_displays_never_undo_each_other(home: Home) -> None:
    slow, off = Setting(rest=timedelta(hours=2)), Setting(on=False)
    home.keeper.change("quote", Setting(), slow)
    with pytest.raises(Not, match="Somebody else"):
        home.keeper.change("quote", Setting(), off)
    home.start()
    assert home.keeper.settings == {"quote": slow}
    home.keeper.change("quote", slow, off)
    assert home.run(60) == "Clock"
    with pytest.raises(Not, match="not there"):
        home.keeper.change("gone", Setting(), off)


def test_a_source_that_is_switched_off_leaves_at_once(home: Home) -> None:
    assert home.run(15) == "Quote"
    home.keeper.change("quote", Setting(), Setting(on=False))
    assert home.shown == "Clock"


def test_what_the_house_begins_with_goes_on_where_nobody_has_changed_it(tmp_path: Path) -> None:
    slow, quick = Setting(rest=timedelta(hours=2)), Setting(minutes=5)
    home = Home(tmp_path, settings={"quote": slow, "clock": slow}, quiet=NIGHT)
    home.keeper.change("clock", slow, quick)
    home.store.tell("setting gone", told_setting(quick))
    home.how = {"settings": {"quote": quick, "clock": slow}, "quiet": (time(23), time(6))}
    home.start()
    assert home.keeper.settings == {"quote": quick, "clock": quick} and home.keeper.quiet == (time(23), time(6))


@pytest.mark.parametrize("one", [Setting(), Setting(False, 5, timedelta(minutes=90), (time(9), time(21, 30))), Setting(minutes=2.5)])
def test_a_setting_can_be_told(one: Setting) -> None:
    assert setting(told_setting(one)) == one


def test_seconds_do_not_matter() -> None:
    """Else what the panel shows would never be the same as what is here."""
    assert setting({**told_setting(Setting()), "hours": ["09:00:30", "21:00"]}).hours == (time(9), time(21))


@pytest.mark.parametrize("wrong", [
    {"on": "yes"}, {"on": 1}, {"minutes": 0}, {"minutes": True}, {"minutes": "5"}, {"minutes": 1e9}, {"minutes": float("nan")}, {"rest": -1}, {"rest": None},
    {"rest": 2000}, {"hours": ["09:00+00:00", "10:00"]}, {"hours": ["9", "x"]}, {"hours": ["09:00"]}, {"hours": 5}])
def test_a_setting_that_makes_no_sense_is_none(wrong: dict[str, Any]) -> None:
    with pytest.raises((TypeError, ValueError)):
        setting({**told_setting(Setting()), **wrong})


# The night


def test_the_night(tmp_path: Path) -> None:
    home = Home(tmp_path, quiet=(time(8), time(9)))
    home.run(59)
    before = home.keeper.state.cells
    home.run(10)
    assert not home.keeper.state.awake and [one.title for one in home.hung()][-1] == "The board sleeps" and home.hung()[-1].cells == before
    lines = len(home.hung())
    home.keeper.message(HELLO, "Good morning", 10)
    home.start()
    home.run(40)
    assert len(home.hung()) == lines
    assert home.run(12) == "Good morning" and home.run(8) == "Good morning" and home.run(2) != "Good morning"
    assert [one.title for one in home.hung()][lines] == "Good morning"


def test_people_can_change_when_it_sleeps(home: Home) -> None:
    home.run(1)
    home.keeper.set_quiet(None, (time(7), time(8)))
    assert not home.keeper.state.awake
    with pytest.raises(Not):
        home.keeper.set_quiet(None, None)
    home.start()
    assert home.keeper.quiet == (time(7), time(8))
    home.keeper.set_quiet((time(7), time(8)), None)
    home.start()
    assert home.keeper.quiet is None and home.keeper.state.awake


# What comes


def test_what_comes_is_what_will_be(tmp_path: Path) -> None:
    things = [Thing(name, name, words(name)) for name in ("a", "b", "c")]
    home = Home(tmp_path, [clock(), Told("quote", every=60), Told("reminder", Level.REMINDER, 5, between=(50, 80)), Shelf("messages", "Messages", lambda: things)])
    home.run(15)
    home.keeper.message(HELLO, "Hello", 60)
    home.keeper.message(words("Movie"), "Movie", 10, wait=True)
    told = [(one.at, one.card.title if one.card else "") for one in home.keeper.next(home.keeper.state)]
    shown = home.shown
    home.run(150)
    ups = [(one.at, one.title) for one in home.hung() if one.at > MORNING + 16 * MINUTE]
    assert shown == "Hello" and len(told) >= 4 and [title for _, title in told] == [title for _, title in ups][: len(told)]
    assert all(abs(at - later) <= MINUTE for (at, _), (later, _) in zip(told, ups, strict=False))
    assert {"Movie", "Quote"} <= {title for _, title in told}


def test_a_look_ahead_changes_nothing_and_is_not_made_for_each_look(home: Home) -> None:
    home.run(5)
    source = home.sources[1]
    assert isinstance(source, Told)
    state, first, asked = home.keeper.state, home.keeper.next(home.keeper.state), source.asked
    assert home.keeper.next(home.keeper.state) is first and source.asked == asked and home.keeper.state is state
    home.keeper.message(HELLO, "Hello", 5)
    second = home.keeper.next(home.keeper.state)
    assert second is not first and second[0].card and second[0].card.title == "Clock"
    home.now = second[0].at + MINUTE
    assert home.keeper.next(home.keeper.state) is not second


def test_all_that_wait_have_their_time(home: Home) -> None:
    home.run(1)
    names = [f"message {number}" for number in range(7)]
    for number, name in enumerate(names):
        home.keeper.message(words(name), name, 10, wait=number > 0, number=str(number))
    assert [(one.card.key, one.at - home.now) for one in home.keeper.next(home.keeper.state) if one.card] == [
        (name, 10 * number * MINUTE) for number, name in enumerate(names) if number]


def test_the_night_is_among_what_comes(tmp_path: Path) -> None:
    home = Home(tmp_path, [clock()], quiet=(time(8), time(9)))
    home.run(1)
    assert [(one.at.hour, one.awake, one.card is None) for one in home.keeper.next(home.keeper.state)] == [(8, False, True), (9, True, False)]


# What breaks


def test_a_full_disk_does_not_stop_the_board(home: Home, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    monkeypatch.setattr(store_module, "AGAIN", 0.05)
    home.run(5)
    home.store.flush()
    disk = Disk(home.store, monkeypatch)
    disk.full = True
    with caplog.at_level("INFO"):
        assert home.run(10) == "Quote"
        until(home.store.trouble)
        home.keeper.change("clock", Setting(), Setting(minutes=5))
        assert home.keeper.broken()["store"].startswith("OperationalError in test_store.py, line ")
        assert [record.levelname for record in caplog.records if "store" in record.message] == ["WARNING"]
        disk.full = False
        until(lambda: not home.store.trouble())
        home.run(1)
    assert home.keeper.broken() == {} and [one.title for one in home.hung()] == ["Clock", "Quote"]
    home.start()
    assert home.shown == "Quote" and home.keeper.settings == {"clock": Setting(minutes=5)}


def test_a_disk_that_never_answers_does_not_stop_it_either(home: Home, monkeypatch: pytest.MonkeyPatch) -> None:
    """As a folder on another machine that is gone: whoever waits for it waits for ever."""
    monkeypatch.setattr(store_module, "PATIENCE", 0.1)
    home.run(5)
    home.store.flush()
    disk, began = Disk(home.store, monkeypatch), monotonic()
    disk.answers.clear()
    assert home.run(10) == "Quote"
    home.keeper.message(HELLO, "Hello", 5)
    home.keeper.change("quote", Setting(), Setting(on=False))
    assert home.shown == "Hello" and home.run(10) == "Clock" and home.keeper.next(home.keeper.state) == ()
    until(home.store.trouble)
    home.keeper.tick()
    assert home.keeper.broken() == {"store": SILENT} and monotonic() - began < 5
    disk.answers.set()
    until(lambda: not home.store.trouble())
    home.keeper.tick()
    assert home.keeper.broken() == {} and [one.title for one in home.hung()] == ["Clock", "Quote", "Hello", "Clock"]


def test_a_setting_that_makes_no_sense_any_more_is_the_first_one_again(home: Home) -> None:
    home.store.tell("setting quote", {"on": "maybe"})
    home.store.tell("quiet", ["22:00"])
    home.start()
    assert home.run(20) == "Quote" and home.keeper.settings == {} and home.keeper.quiet is None
    assert home.keeper.broken() == {"setting quote": "KeyError in keeper.py, line " + home.keeper.broken()["setting quote"].split()[-1],
                                    "setting quiet": "TypeError in keeper.py, line " + home.keeper.broken()["setting quiet"].split()[-1]}


def test_a_source_that_fails_is_named_without_what_it_said(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    broken = Told("broken")
    home = Home(tmp_path, [clock(), broken])
    nothing: dict[str, None] = {}
    broken.offer = lambda now, seen: nothing["Dinner with somebody"]  # type: ignore[method-assign]
    with caplog.at_level("INFO"):
        home.run(3)
    assert home.keeper.broken() == {"source broken": "KeyError"} and "Dinner" not in caplog.text and caplog.text.count("source broken") == 1


def test_a_clock_that_is_put_back_does_not_stop_it(home: Home) -> None:
    home.run(15)
    home.now -= timedelta(hours=3)
    assert home.run(5) == "Quote"
    home.store.flush()
    kept = Store(home.store.path).state()
    assert kept and timedelta(0) <= home.now - kept.at <= SAVE
    home.start()
    assert home.shown == "Quote"


def test_whether_a_source_has_its_turn_soon(tmp_path: Path) -> None:
    home = Home(tmp_path, [clock(), Told("quote", every=60)], settings={"quote": Setting()}, quiet=(time(22), time(6)))
    home.run(1)
    quote = home.sources[1]
    assert [home.keeper.soon(quote, minutes * MINUTE) for minutes in (5, 9, 11)] == [False, False, True]
    home.keeper.change("quote", Setting(), Setting(on=False))
    assert not home.keeper.soon(quote, 11 * MINUTE)
    home.keeper.change("quote", Setting(on=False), Setting())
    home.keeper.set_quiet((time(22), time(6)), (time(7, 5), time(8)))
    assert not home.keeper.soon(quote, 11 * MINUTE)


@pytest.mark.parametrize("minutes, missed", [(4, False), (6, True)])
def test_what_nobody_wrote_down_is_not_said_to_have_hung_there(tmp_path: Path, minutes: float, missed: bool) -> None:
    home = Home(tmp_path, [clock()])
    home.run(3)
    home.keeper.save()
    home.now += minutes * MINUTE
    home.start()
    home.run(1)
    assert [(one.why, (one.at - MORNING) / MINUTE) for one in home.hung()][1:] == ([(AWAY, 3), (Why.CLOCK, 3 + minutes + 0.25)] if missed else [])


def test_a_board_with_nothing_on_it_is_written_down_after_a_time_that_nobody_knows(tmp_path: Path) -> None:
    home = Home(tmp_path, [])
    home.run(3)
    home.keeper.save()
    home.now += 10 * MINUTE
    home.start()
    home.run(1)
    assert [one.why for one in home.hung()] == [Why.NOTHING, AWAY, Why.NOTHING]
