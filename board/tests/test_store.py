"""One file keeps all of it, so that a restart loses nothing."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, timedelta
from pathlib import Path
from threading import Event, Timer
from time import monotonic, sleep
from types import TracebackType
from typing import Any

import pytest

from boardkeeper import store as store_module
from boardkeeper.card import Card, Level
from boardkeeper.core import State, show, surprise
from boardkeeper.errors import Not
from boardkeeper.flaps import EMPTY, words
from boardkeeper.sources.drawings import Drawings
from boardkeeper.sources.shelf import Thing
from boardkeeper.store import AWAY, KEPT, SILENT, Hung, Store
from tests.day import MORNING, Day, Told, clock, flaps, message

MINUTE = timedelta(minutes=1)


def again(store: Store) -> Store:
    """Another start."""
    store.close()
    return Store(store.path)


@pytest.fixture
def path(tmp_path: Path) -> str:
    return str(tmp_path / "board.db")


def full_day() -> Day:
    """Something of everything: shown, interrupted, waiting, done, seen."""
    reminder = Told("reminder", Level.REMINDER, 5, between=(130, 160))
    day = Day([clock(), Told("quote", every=60, returns=2, firm=1), reminder, Drawings()], sleep=None)
    day.run(100)
    day.send(message("dinner", 45))
    day.send(message("movie", None), wait=True)
    day.run(31)
    assert day.shown == "reminder" and day.state.interrupted and day.state.line and day.state.done and day.state.last and len(day.state.seen) > 1
    return day


def test_a_state_comes_back_as_it_was(path: str) -> None:
    day = full_day()
    store = Store(path)
    store.keep(day.state)
    store.close()
    assert Store(path).state() == day.state


def test_a_state_of_the_program_before_this_one_goes_on(path: str) -> None:
    """It did not know how often something goes on, nor that some cards are not covered, nor when the flaps turned."""
    store = Store(path)
    store.keep(full_day().state)
    store.close()
    with sqlite3.connect(path) as db:
        told = json.loads(db.execute("select told from facts where name = 'state'").fetchone()[0])
        for held in (told["shown"], *told["interrupted"], *told["line"]):
            del held["cut"], held["returns"], held["firm"]
        del told["turned"]
        db.execute("update facts set told = ? where name = 'state'", (json.dumps(told),))
    state = Store(path).state()
    assert state and state.interrupted and {(held.cut, held.card.returns, held.card.firm) for held in state.interrupted} == {(0, 1, timedelta(0))}
    assert state.turned == state.at


def test_a_day_with_a_restart_every_few_minutes_is_the_same_day(path: str) -> None:
    calm, shaken = full_day(), full_day()
    for _ in range(40):
        calm.run(3)
        shaken.run(3)
        store = Store(path)
        store.keep(shaken.state)
        store.close()
        kept = Store(path).state()
        assert kept is not None
        shaken.state = kept
    assert shaken.went_up == calm.went_up and shaken.state == calm.state


def test_a_state_of_an_older_program_is_none_but_what_was_seen_is_known(path: str) -> None:
    store = Store(path)
    assert store.state() is None and store.seen == {}
    store.keep(full_day().state)
    store.flush()
    store.tell("state", {"at": "yesterday"})
    other = again(store)
    assert other.state() is None and other.seen == full_day().state.seen


def test_what_was_forgotten_is_gone_from_the_file_too(path: str) -> None:
    store = Store(path)
    store.keep(State(MORNING, seen={"a": MORNING, "b": MORNING}))
    store.flush()
    store.keep(State(MORNING, seen={"b": MORNING + MINUTE, "c": MORNING}))
    assert again(store).state() == State(MORNING, seen={"b": MORNING + MINUTE, "c": MORNING})


def test_a_look_and_a_surprise_survive_too(path: str) -> None:
    day = full_day()
    state = show(day.state, Card("quote 9", "quote", "Quote", "", flaps(3), Level.TURN, MORNING + timedelta(hours=9)))
    for one in (state, surprise(day.state, day.now, [Drawings()])):
        store = Store(path)
        store.keep(one)
        store.close()
        assert Store(path).state() == one


def test_facts(path: str) -> None:
    store = Store(path)
    assert store.fact("quiet") is None
    store.tell("quiet", ["22:00", "06:00"])
    store.tell("setting riddle", {"on": False})
    store.tell("setting clock", {"on": True})
    for one in (store, again(store)):
        assert one.fact("quiet") == ["22:00", "06:00"] and one.facts("setting ") == {"riddle": {"on": False}, "clock": {"on": True}}


def hung(minute: float, card: str = "a", turns: int = 1) -> Hung:
    return Hung(MORNING + minute * MINUTE, card, "quote", "A title", "about", "Its turn", flaps(2), turns)


def test_what_hung_there_can_be_looked_up_with_what_was_there_already(path: str) -> None:
    store = Store(path)
    for minute in (0, 10, 20, 30):
        store.wrote("this", hung(minute, str(minute)))
    store.wrote("old", hung(15, "other"))
    store = again(store)
    assert [one.card for one in store.hung("this", MORNING + 15 * MINUTE, MORNING + 30 * MINUTE)] == ["10", "20"]
    assert [one.card for one in store.hung("this", MORNING + 10 * MINUTE, MORNING + 12 * MINUTE)] == ["10"]
    assert store.hung("old", MORNING, MORNING + 60 * MINUTE) == [hung(15, "other")] and store.hung("old", MORNING, MORNING + MINUTE) == []


def test_only_the_last_one_turns_its_flaps(path: str) -> None:
    store = Store(path)
    store.wrote("this", hung(0, "a"))
    store.wrote("this", hung(1, "b"))
    store.wrote("old", hung(2, "c"))
    store.turned("this", flaps(5))
    store.turned("this", flaps(6))
    first, second = store.hung("this", MORNING, MORNING + 9 * MINUTE)
    assert (first.cells, first.turns, second.cells, second.turns) == (flaps(2), 1, flaps(6), 3)
    assert store.hung("old", MORNING, MORNING + 9 * MINUTE)[0].turns == 1
    assert store.last("this") == second == again(store).last("this") and store.last("nobody") is None


def test_the_past_is_not_kept_for_ever(path: str) -> None:
    store = Store(path)
    store.wrote("this", hung(0, "first"))
    store.wrote("this", hung(1 + KEPT / MINUTE, "last"))
    assert [one.card for one in store.hung("this", MORNING - MINUTE, MORNING + 2 * KEPT)] == ["last"]


def test_times_of_two_zones_are_in_their_order(path: str) -> None:
    store = Store(path)
    store.wrote("this", Hung((MORNING + MINUTE).astimezone(UTC), "utc", "a", "a", "", "", flaps(1)))
    store.wrote("this", hung(2, "home"))
    assert [one.card for one in store.hung("this", MORNING, MORNING + 3 * MINUTE)] == ["utc", "home"]


def test_the_shelf(path: str) -> None:
    store = Store(path)
    store.put(Thing("b", "Be kind", words("Be kind")), MORNING)
    store.put(Thing("a", "Sunshine", words("Sunshine")), MORNING + MINUTE)
    store.put(Thing("b", "Be very kind", words("Be very kind")), MORNING + 2 * MINUTE)
    store.put(Thing("a", "Sunshine", words("Sunshine"), by_itself=False), MORNING + 2 * MINUTE)
    both = Thing("b", "Be very kind", words("Be very kind")), Thing("a", "Sunshine", words("Sunshine"), by_itself=False)
    assert store.shelf() == both
    store = again(store)
    assert store.shelf() == both
    store.take("b")
    assert store.shelf() == again(store).shelf() == both[1:]


def test_a_shelf_of_the_program_before_this_one_goes_on(path: str) -> None:
    db = sqlite3.connect(path)
    with db:
        db.execute("create table shelf (key text primary key, title text not null, cells text not null, at text not null) without rowid")
        db.execute("insert into shelf values ('a', 'Be kind', ?, '2026-01-05T12:00:00.000+00:00')", (json.dumps(words("Be kind")),))
    db.close()
    store = Store(path)
    assert store.shelf() == (Thing("a", "Be kind", words("Be kind")),)
    store.put(Thing("a", "Be kind", words("Be kind"), by_itself=False), MORNING)
    store = again(store)
    assert not store.shelf()[0].by_itself and store.trouble() == ""
    with sqlite3.connect(path) as db:  # and that one could go on with this file
        db.execute("insert or replace into shelf (key, title, cells, at) values ('b', 'Hi', ?, '2026-01-05T12:01:00.000+00:00')", (json.dumps(words("Hi")),))
    assert [thing.by_itself for thing in again(store).shelf()] == [False, True]


@pytest.fixture
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(store_module, "AGAIN", 0.05)
    monkeypatch.setattr(store_module, "SOON", 0.01)


def test_half_a_change_is_none_and_one_that_never_works_stops_no_other(path: str) -> None:
    store = Store(path)
    store.keep(State(MORNING, seen={"a": MORNING}))
    store.flush()
    with store._news:  # all at once
        store.put(Thing("a", "Be kind", words("Be kind")), MORNING)
        store.keep(State(MORNING + MINUTE, seen={"a": MORNING, "b": "never"}))  # type: ignore[dict-item]
        store.put(Thing("b", "Hi \ud83d", words("Hi")), MORNING)
        store.wrote("this", hung(0, "a"))
        store.tell("quiet", None)
    store.flush()
    store.put(Thing("c", "Be brave", words("Be brave")), MORNING)
    assert store.trouble().startswith("it could not keep something: ") and " in store.py, line " in store.trouble() and "Hi" not in store.trouble()
    store = again(store)
    assert store.state() == State(MORNING, seen={"a": MORNING}) and [thing.key for thing in store.shelf()] == ["a", "c"]
    assert store.last("this") == hung(0, "a") and store.trouble() == ""


def test_a_file_that_is_broken_is_put_aside_and_the_board_begins_anew(path: str) -> None:
    Path(path).write_bytes(b"SQLite format 3\0" + b"x" * 5000)
    store = Store(path)
    assert store.state() is None and store.shelf() == () and store.trouble() == "the file was broken, so it began a new one"
    assert Path(f"{path}.broken").read_bytes().endswith(b"xxx")
    store.put(Thing("a", "Be kind", words("Be kind")), MORNING)
    store = again(store)
    assert len(store.shelf()) == 1 and store.trouble() == ""


def test_a_folder_that_is_not_there_is_not_a_broken_file(tmp_path: Path) -> None:
    with pytest.raises(sqlite3.OperationalError):
        Store(str(tmp_path / "gone" / "board.db"))


@pytest.mark.parametrize("change", [
    "update shelf set cells = '[[1]]' where key = 'a'", "update shelf set cells = '{' where key = 'a'", "update facts set told = '{' where name = 'a'",
    "update seen set at = 'yesterday' where card = 'a'", "update hung set cells = '[]' where who = 'a'"])
def test_a_row_that_makes_no_sense_takes_no_other_along(path: str, change: str) -> None:
    store = Store(path)
    for key in ("a", "b"):
        store.put(Thing(key, "Be kind", words("Be kind")), MORNING)
        store.tell(key, 1)
        store.wrote(key, hung(1))
    store.keep(State(MORNING, seen={"a": MORNING, "b": MORNING}))
    store.close()
    db = sqlite3.connect(path)
    with db:
        db.execute(change)
    db.close()
    store = Store(path)
    assert store.trouble().startswith("it could not read a row: ")
    left = [len(store.shelf()), len(store.facts("a")) + len(store.facts("b")), len(store.seen), len([who for who in "ab" if store.last(who)])]
    assert sorted(left) == [1, 2, 2, 2] and store.last("nobody") is None


class Disk:
    """One that can be full, or that gives no answer."""

    def __init__(self, store: Store, monkeypatch: pytest.MonkeyPatch) -> None:
        self.full, self.answers = False, Event()
        self.answers.set()
        real = store._db
        monkeypatch.setattr(store, "_db", self)
        self.real = real

    def __enter__(self) -> None:
        self.answers.wait(30)
        if self.full:
            raise sqlite3.OperationalError("full")
        self.real.__enter__()

    def __exit__(self, kind: type[BaseException] | None, error: BaseException | None, place: TracebackType | None) -> None:
        self.real.__exit__(kind, error, place)

    def __getattr__(self, name: str) -> Any:
        return getattr(self.real, name)


@pytest.mark.usefixtures("quick")
def test_what_a_full_disk_did_not_take_is_written_later_in_its_order(path: str, monkeypatch: pytest.MonkeyPatch) -> None:
    store = Store(path)
    disk = Disk(store, monkeypatch)
    disk.full = True
    for minute in range(5):
        store.keep(State(MORNING + minute * MINUTE, seen={str(minute): MORNING}))
        store.wrote("this", hung(minute, str(minute)))
        store.turned("this", flaps(3 + minute))
    store.flush()
    assert store.trouble().startswith("OperationalError in test_store.py, line ") and Store(path).state() is None
    assert store.last("this") == replace(hung(4, "4", 2), cells=flaps(7))
    assert sum(name == "state" for name, _ in store._waiting) == 1  # it does not grow with each minute
    disk.full = False
    until(lambda: not store.trouble())
    assert [(one.card, one.turns) for one in store.hung("this", MORNING, MORNING + 9 * MINUTE)] == [(str(number), 2) for number in range(5)]
    assert again(store).state() == State(MORNING + 4 * MINUTE, seen={"4": MORNING})


@pytest.mark.usefixtures("quick")
def test_the_end_waits_for_a_full_disk_but_not_for_ever(path: str, monkeypatch: pytest.MonkeyPatch) -> None:
    store = Store(path)
    disk = Disk(store, monkeypatch)
    disk.full = True
    store.keep(State(MORNING))
    until(store.trouble)
    Timer(0.2, lambda: setattr(disk, "full", False)).start()
    store.close()
    assert not store._writer.is_alive() and Store(path).state() == State(MORNING)
    monkeypatch.setattr(store_module, "PATIENCE", 0.2)
    store = Store(path)
    Disk(store, monkeypatch).full = True
    store.keep(State(MORNING + MINUTE))
    store.close()
    assert not store._writer.is_alive() and Store(path).state() == State(MORNING)


@pytest.mark.usefixtures("quick")
def test_what_was_undone_with_something_else_is_written_again(path: str) -> None:
    store, answers = Store(path), iter((OSError("only once"), None))

    def fails_once(_: object) -> None:
        if error := next(answers):
            raise error

    with store._news:  # both at once
        store.keep(State(MORNING, seen={"a": MORNING}))
        store._later("another", fails_once)
    until(lambda: not store._waiting)
    assert again(store).state() == State(MORNING, seen={"a": MORNING})


@pytest.mark.usefixtures("quick")
def test_a_disk_that_fails_while_it_looks_for_the_bad_one_loses_nothing(path: str) -> None:
    store, answers = Store(path), iter((sqlite3.OperationalError("only once"), None))

    def fails_once(db: sqlite3.Connection) -> None:
        if error := next(answers):
            raise error
        db.execute("insert into facts values ('late', '1')")

    with store._news:  # all at once
        store.put(Thing("a", "Hi \ud83d", words("Hi")), MORNING)
        store._later("late", fails_once)
        store.tell("quiet", 2)
    until(lambda: not store._waiting)
    store = again(store)
    assert store.facts("") == {"late": 1, "quiet": 2} and store.shelf() == ()


def test_nobody_waits_for_a_disk_that_gives_no_answer(path: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(store_module, "PATIENCE", 0.1)
    store = Store(path)
    disk = Disk(store, monkeypatch)
    disk.answers.clear()
    began = monotonic()
    store.tell("quiet", None)
    store.put(Thing("a", "Be kind", words("Be kind")), MORNING)
    store.keep(State(MORNING))
    assert store.shelf() and store.trouble() == "" and monotonic() - began < 0.1
    until(store.trouble)
    assert store.trouble() == SILENT
    with pytest.raises(Not, match="right now"):
        store.hung("this", MORNING, MORNING)
    store.close()
    assert monotonic() - began < 3
    disk.answers.set()
    store._writer.join(5)
    assert Store(path).state() == State(MORNING)  # it was only slow


def until(what: Callable[[], object], seconds: float = 20) -> None:
    end = monotonic() + seconds
    while not what():
        assert monotonic() < end, "it did not come"
        sleep(0.01)


def test_what_must_be_on_the_disk_is_there_when_it_comes_back(path: str) -> None:
    store = Store(path)
    store.surely("today", {"cost": 1})
    with sqlite3.connect(path) as other:
        assert other.execute("select told from facts where name = 'today'").fetchall() == [('{"cost": 1}',)]


@pytest.mark.usefixtures("quick")
def test_what_the_disk_does_not_take_is_an_error_for_who_must_know(path: str, monkeypatch: pytest.MonkeyPatch) -> None:
    store = Store(path)
    disk = Disk(store, monkeypatch)
    disk.full = True
    with pytest.raises(OSError, match="did not take it"):
        store.surely("today", {"cost": 1})
    disk.full = False
    disk.answers.clear()
    with pytest.raises(OSError, match="the disk"):
        store.surely("today", {"cost": 2})
    disk.answers.set()
    until(lambda: not store.trouble())
    store.surely("today", {"cost": 3})
    store.close()
    assert Store(path).fact("today") == {"cost": 3}


def test_nobody_knows_begins_after_the_last_card_and_not_before_it(path: str) -> None:
    """The time of the last look is saved once a minute, and a card at once."""
    store = Store(path)
    store.wrote("old", Hung(MORNING + timedelta(seconds=30), "a", "a", "A", "", "", EMPTY))
    store.missed("old", MORNING, MORNING + timedelta(hours=3))
    assert [(one.at - MORNING, one.why) for one in store.hung("old", MORNING, MORNING + timedelta(hours=4))] == [(timedelta(seconds=30), ""), (timedelta(seconds=30), AWAY)]
    store.missed("old", MORNING, MORNING + timedelta(hours=4))  # a second start before anybody has looked
    assert len(store.hung("old", MORNING, MORNING + timedelta(hours=5))) == 2
    store.missed("new", MORNING, MORNING + timedelta(hours=3))
    assert [one.at for one in store.hung("new", MORNING, MORNING + timedelta(hours=4))] == [MORNING]


@pytest.mark.usefixtures("quick")
def test_who_must_know_does_not_wait_for_ever(path: str, monkeypatch: pytest.MonkeyPatch) -> None:
    store = Store(path)
    monkeypatch.setattr(store_module, "SURE", 0.05)
    began = monotonic()
    with store._disk, pytest.raises(OSError, match="no answer"):
        store.surely("today", {"cost": 1})
    assert monotonic() - began < 2


def test_a_disk_that_is_known_to_give_no_answer_is_not_waited_for(path: str, monkeypatch: pytest.MonkeyPatch) -> None:
    store = Store(path)
    monkeypatch.setattr(store, "trouble", lambda: SILENT)
    began = monotonic()
    with store._disk:
        for act in (lambda: store.surely("today", 1), lambda: store.on_disk("today")):
            with pytest.raises(OSError, match="no answer"):
                act()
    assert monotonic() - began < 1 and store.fact("today") is None


def test_a_fact_that_another_program_has_written_is_seen(path: str) -> None:
    store, other = Store(path), Store(path)
    assert store.on_disk("today") is None
    other.surely("today", {"cost": 1})
    assert store.fact("today") is None and store.on_disk("today") == {"cost": 1}
