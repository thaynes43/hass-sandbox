"""What is kept in one file, so that a restart loses nothing."""

from __future__ import annotations

import json
import math
import sqlite3
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Condition, Lock, RLock, Thread
from time import monotonic, sleep
from typing import Any

from boardkeeper.card import Card, Level, Seen
from boardkeeper.core import Held, State, Why
from boardkeeper.errors import Not, named
from boardkeeper.flaps import EMPTY, Cells, cells
from boardkeeper.sources.shelf import Thing

#: So long one can look at what hung there.
KEPT = timedelta(days=90)
#: In seconds: so long nobody worries about the disk, and so long after a failure it is tried again, or while the program ends.
PATIENCE, AGAIN, SOON = 10.0, 5.0, 0.2
#: Somebody stands there and waits for what must be written at once, so this is shorter.
SURE = 5.0
SILENT = "the disk gives no answer"
_STATE = "state"

_Job = Callable[[sqlite3.Connection], object]

_TABLES = """
create table if not exists facts (name text primary key, told text not null) without rowid;
create table if not exists seen (card text primary key, at text not null) without rowid;
create table if not exists hung (number integer primary key, who text not null, at text not null, card text not null, source text not null,
    title text not null, about text not null, why text not null, cells text not null, turns integer not null default 1);
create index if not exists hung_at on hung (who, at);
create table if not exists shelf (key text primary key, title text not null, cells text not null, at text not null,
    by_itself integer not null default 1) without rowid;
"""


#: Why nobody knows what hung there: the program that writes it down was away for longer than this.
AWAY, MISSED = "Nobody wrote it down", timedelta(minutes=5)


@dataclass(frozen=True)
class Hung:
    """Something that hung there from *at* on."""

    at: datetime
    card: str
    source: str
    title: str
    about: str
    why: str
    #: As it looked at the end.
    cells: Cells
    #: How often the flaps turned for it.
    turns: int = 1


class Past:
    """What hung there, read from the file of a program that may be running. This one changes nothing in it."""

    #: What it could not read or keep, and never will.
    _lost = ""

    def __init__(self, path: str) -> None:
        self._db = sqlite3.connect(f"{Path(path).absolute().as_uri()}?mode=ro", uri=True)

    def hung(self, who: str, start: datetime, end: datetime) -> list[Hung]:
        """What hung there in this time, also what was there already when it began."""
        before = self._hung("who = ? and at <= ? order by at desc, number desc limit 1", who, _utc(start))
        return before + self._hung("who = ? and at > ? and at < ? order by at, number", who, _utc(start), _utc(end))

    def _hung(self, which: str, *values: str) -> list[Hung]:
        def made(at: str, card: str, source: str, title: str, about: str, why: str, flaps: str, turns: int) -> Hung:
            return Hung(datetime.fromisoformat(at), card, source, title, about, why, cells(json.loads(flaps)), turns)

        return self._read(made, f"select at, card, source, title, about, why, cells, turns from hung where {which}", *values)

    def _read[Row](self, made: Callable[..., Row], what: str, *values: str) -> list[Row]:
        """A row that makes no sense takes no other along."""
        found = list[Row]()
        for row in self._db.execute(what, values).fetchall():
            try:
                found.append(made(*row))
            except (LookupError, TypeError, ValueError) as error:
                self._lost = f"it could not read a row: {named(error)}"
        return found


class Store(Past):
    """Nobody waits for the disk. All that one asks for stands in memory, except the past, and one thread writes what is new, in its order.
    So the board goes on if the disk is full or gives no answer, and what it could not write is written when it can."""

    def __init__(self, path: str) -> None:
        self.path = path
        try:
            self._open()
        except sqlite3.DatabaseError as error:
            if isinstance(error, sqlite3.OperationalError):
                raise  # it is not the file, and it may be well again at the next start
            self._db.close()
            for end in ("", "-wal", "-shm"):
                if (old := Path(path + end)).exists():
                    old.replace(f"{path}.broken{end}")
            self._open()
            self._lost = "the file was broken, so it began a new one"
        self._written: Seen = self.seen
        #: Who writes or reads the past has the disk for itself.
        self._disk = Lock()
        self._news = Condition(RLock())
        self._waiting: list[tuple[str, _Job]] = []
        self._at_work = 0
        self._began: float | None = None
        self._error, self._ends = "", math.inf
        self._writer = Thread(target=self._write, daemon=True)
        self._writer.start()

    def _open(self) -> None:
        self._db = sqlite3.connect(self.path, check_same_thread=False)
        self._db.execute("pragma journal_mode = wal")
        self._db.executescript(_TABLES)
        if "by_itself" not in [name for _, name, *_ in self._db.execute("pragma table_info(shelf)")]:  # from a program before this one
            self._db.execute("alter table shelf add column by_itself integer not null default 1")
        self._facts: dict[str, Any] = dict(self._read(lambda name, told: (name, json.loads(told)), "select name, told from facts"))
        #: What was seen up to the last start.
        self.seen: Seen = dict(self._read(lambda card, at: (card, datetime.fromisoformat(at)), "select card, at from seen"))
        self._shelf = dict(self._read(
            lambda key, title, flaps, at, by_itself: (key, (at, Thing(key, title, cells(json.loads(flaps)), bool(by_itself)))),
            "select key, title, cells, at, by_itself from shelf"))  # fmt: skip
        self._last = {
            who: last[0] for (who,) in self._db.execute("select distinct who from hung").fetchall()
            if (last := self._hung("who = ? order by number desc limit 1", who))}  # fmt: skip

    def close(self) -> None:
        """What waits is written, if the disk takes it in time."""
        with self._news:
            self._ends = monotonic() + PATIENCE
            self._news.notify_all()
        self._writer.join(PATIENCE + 1)
        if not self._writer.is_alive():
            self._db.close()

    def flush(self, seconds: float | None = None) -> None:
        """Until all is written, but not for ever."""
        with self._news:
            self._news.wait_for(lambda: not self._waiting or self._error, PATIENCE if seconds is None else seconds)

    def trouble(self) -> str:
        """Why nothing can be written now, or what is lost. Empty if all is well."""
        with self._news:
            return SILENT if self._began is not None and monotonic() - self._began > PATIENCE else self._error or self._lost

    @property
    def _closed(self) -> bool:
        return self._ends < math.inf

    def _later(self, name: str, job: _Job) -> None:
        with self._news:
            if self._closed:
                return
            if name == _STATE:  # only the last one is of any use
                self._waiting[self._at_work :] = [one for one in self._waiting[self._at_work :] if one[0] != _STATE]
            self._waiting.append((name, job))
            self._news.notify_all()

    def _write(self) -> None:
        while True:
            with self._news:
                self._news.wait_for(lambda: self._waiting or self._closed)
                if not self._waiting:
                    return
                jobs = [job for _, job in self._waiting]
                self._at_work, self._began = len(jobs), monotonic()
            done, error = self._try(jobs)
            with self._news:
                self._at_work, self._began, self._error = 0, None, error
                del self._waiting[:done]
                self._news.notify_all()
                if error:
                    self._news.wait_for(lambda: self._closed, AGAIN)
                    if monotonic() > self._ends:
                        return
            if error and self._closed:
                sleep(SOON)

    def _try(self, jobs: Sequence[_Job]) -> tuple[int, str]:
        """How many of them are done with, and why not the others. All at once, or if one of them is the reason, one after the other. What
        can never be written is given up, so that it stops nothing that comes after it."""
        written = self._written
        try:
            with self._disk, self._db:  # all of it or nothing
                for job in jobs:
                    job(self._db)
            return len(jobs), ""
        except Exception as error:  # noqa: BLE001 - nothing may end this thread
            self._written = written
            if isinstance(error, OSError | sqlite3.OperationalError) or type(error) is sqlite3.DatabaseError:
                return 0, named(error)  # that is the disk, and it is tried again
            if len(jobs) == 1:
                self._lost = f"it could not keep something: {named(error)}"
                return 1, ""
        for number, job in enumerate(jobs):
            done, trouble = self._try([job])
            if not done:
                return number, trouble
        return len(jobs), ""

    # Single facts, each under its name.

    def fact(self, name: str) -> Any:
        """None if nobody has ever told it."""
        return self._facts.get(name)

    def facts(self, begin: str) -> dict[str, Any]:
        """All whose name begins like this, under the rest of the name."""
        return {name[len(begin) :]: told for name, told in list(self._facts.items()) if name.startswith(begin)}

    def tell(self, name: str, told: Any) -> None:
        text = json.dumps(told)
        self._facts[name] = told
        self._later(name, lambda db: _tell(db, name, text))

    def surely(self, name: str, told: Any) -> None:
        """Like `tell`, but when this comes back it is on the disk. An error if the disk does not take it in time."""
        if self.trouble() == SILENT:
            raise OSError(SILENT)
        self.tell(name, told)
        self.flush(SURE)
        if self.on_disk(name) != json.loads(json.dumps(told)):
            raise OSError("the disk did not take it")

    def on_disk(self, name: str) -> Any:
        """The fact as it is there now, also if another program has written it. An error if the disk gives no answer."""
        if not self._disk.acquire(timeout=0 if self.trouble() == SILENT else SURE):
            raise OSError(SILENT)
        try:
            found = self._db.execute("select told from facts where name = ?", (name,)).fetchone()
        finally:
            self._disk.release()
        return found and json.loads(found[0])

    # The state of the board.

    def state(self) -> State | None:
        """As it was at the last stop. None at the first start, or if an older program has written it in another way."""
        try:
            return _state(self.fact(_STATE), self.seen)
        except (LookupError, TypeError, ValueError):
            return None

    def keep(self, state: State) -> None:
        text = json.dumps(_told(state))

        def job(db: sqlite3.Connection) -> None:
            _tell(db, _STATE, text)
            if state.seen is not self._written:
                db.executemany("delete from seen where card = ?", [(card,) for card in self._written if card not in state.seen])
                new = [(card, at.isoformat()) for card, at in state.seen.items() if self._written.get(card) != at]
                db.executemany("insert or replace into seen values (?, ?)", new)
                self._written = state.seen

        self._later(_STATE, job)

    # What hung there. *who* is the program that wanted it so.

    def last(self, who: str) -> Hung | None:
        return self._last.get(who)

    def missed(self, who: str, since: datetime, now: datetime) -> None:
        """Nobody has looked since then, so what hung there last says nothing about this time. A card that went up is written at once and may be
        newer than *since*."""
        last = self._last.get(who)
        since = max(since, last.at) if last else since
        if now - since > MISSED and not (last and last.why == AWAY):
            self.wrote(who, Hung(since, "", "", "Nobody knows", "", AWAY, EMPTY))

    def wrote(self, who: str, hung: Hung) -> None:
        row = (who, _utc(hung.at), hung.card, hung.source, hung.title, hung.about, hung.why, _flaps(hung.cells), hung.turns)

        def job(db: sqlite3.Connection) -> None:
            db.execute("insert into hung (who, at, card, source, title, about, why, cells, turns) values (?, ?, ?, ?, ?, ?, ?, ?, ?)", row)
            db.execute("delete from hung where at < ?", (_utc(hung.at - KEPT),))

        self._last[who] = hung
        self._later("hung", job)

    def turned(self, who: str, made: Cells) -> None:
        """The last one looks different now."""
        row, last = (_flaps(made), who), self._last[who]
        self._last[who] = replace(last, cells=made, turns=last.turns + 1)
        same = "update hung set cells = ?, turns = turns + 1 where number = (select max(number) from hung where who = ?)"
        self._later("hung", lambda db: db.execute(same, row))

    def hung(self, who: str, start: datetime, end: datetime) -> list[Hung]:
        """Only this one has to wait for the disk."""
        self.flush()
        if not self._disk.acquire(timeout=PATIENCE):
            raise Not("Nobody can look that up right now.")
        try:
            return super().hung(who, start, end)
        finally:
            self._disk.release()

    # The things that people have put on the shelf, the latest last.

    def shelf(self) -> tuple[Thing, ...]:
        return tuple(thing for _, thing in sorted(self._shelf.values(), key=lambda one: (one[0], one[1].key)))

    def put(self, thing: Thing, at: datetime) -> None:
        """A thing with the same key is the same one and keeps its place."""
        with self._news:
            since, _ = self._shelf.get(thing.key, (_utc(at), thing))
            self._shelf[thing.key] = since, thing
            row = thing.key, thing.title, _flaps(thing.cells), since, thing.by_itself
            self._later("shelf", lambda db: db.execute("insert or replace into shelf (key, title, cells, at, by_itself) values (?, ?, ?, ?, ?)", row))

    def take(self, key: str) -> None:
        with self._news:
            self._shelf.pop(key, None)
            self._later("shelf", lambda db: db.execute("delete from shelf where key = ?", (key,)))


def _tell(db: sqlite3.Connection, name: str, text: str) -> None:
    db.execute("insert or replace into facts values (?, ?)", (name, text))


def _utc(at: datetime) -> str:
    """All in the same form, so that the order of the words is that of the times."""
    return at.astimezone(UTC).isoformat(timespec="milliseconds")


def _flaps(made: Sequence[Sequence[int]]) -> str:
    return json.dumps(made, separators=(",", ":"))


def _told(state: State) -> dict[str, Any]:
    return {
        "at": state.at.isoformat(), "shown": state.shown and _told_held(state.shown), "why": state.why.name,
        "interrupted": [_told_held(held) for held in state.interrupted], "line": [_told_held(held) for held in state.line],
        "done": _told_times(state.done), "last": _told_times(state.last), "calm": state.calm.total_seconds(), "awake": state.awake,
        "turned": state.turned.isoformat(),
    }  # fmt: skip


def _state(told: Mapping[str, Any] | None, seen: Seen) -> State | None:
    if told is None:
        return None
    return State(
        datetime.fromisoformat(told["at"]), told["shown"] and _held(told["shown"]), Why[told["why"]],
        tuple(map(_held, told["interrupted"])), tuple(map(_held, told["line"])), _times(told["done"]), seen, _times(told["last"]),
        timedelta(seconds=told["calm"]), told["awake"], datetime.fromisoformat(told.get("turned", told["at"])))  # fmt: skip


def _told_times(times: Mapping[str, datetime]) -> dict[str, str]:
    return {key: at.isoformat() for key, at in times.items()}


def _times(told: Mapping[str, str]) -> dict[str, datetime]:
    return {key: datetime.fromisoformat(at) for key, at in told.items()}


def _told_held(held: Held) -> dict[str, Any]:
    card = held.card
    return {
        "key": card.key, "source": card.source, "title": card.title, "about": card.about, "cells": card.cells, "level": card.level.name,
        "fresh_until": card.fresh_until.isoformat(), "minutes": card.minutes, "hung": held.hung.total_seconds(), "this_time": held.this_time.total_seconds(),
        "returns": card.returns, "firm": card.firm.total_seconds(), "cut": held.cut,
    }  # fmt: skip


def _held(told: Mapping[str, Any]) -> Held:
    until = datetime.fromisoformat(told["fresh_until"])
    card = Card(told["key"], told["source"], told["title"], told["about"], cells(told["cells"]), Level[told["level"]], until, told["minutes"],
                told.get("returns", 1), timedelta(seconds=told.get("firm", 0)))  # fmt: skip
    return Held(card, timedelta(seconds=told["hung"]), timedelta(seconds=told["this_time"]), told.get("cut", 0))
