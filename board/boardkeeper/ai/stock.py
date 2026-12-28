"""What an AI makes when nobody asks: a source with one piece in stock.

A piece costs something, so none is made that nobody will see. The same calculation that keeps the board says whether this source would
have the next turn in a few minutes, and only then one is asked for. The next one is made after that one was on the board. A night makes
nothing and uses nothing up.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from threading import Lock
from typing import Any

from boardkeeper.ai import Piece
from boardkeeper.ai.memory import same
from boardkeeper.ai.studio import Kind, Nothing, Studio
from boardkeeper.card import Card, Level, Seen, Source
from boardkeeper.core import State
from boardkeeper.flaps import Cells, cells, words
from boardkeeper.house import House

#: An answer takes a minute at most, so it is there when its turn comes.
BEFORE = timedelta(minutes=5)
#: After a failure nothing is asked for so long.
PAUSE = timedelta(hours=1)
#: So long a piece about values of the house is true enough. If one was too old before anybody saw it, there is none about values for a while.
VALUES, UNSEEN = timedelta(hours=1), timedelta(hours=6)


@dataclass(frozen=True)
class Topic:
    text: str
    #: The names of the values of the house that it is about. Without them there is no such piece.
    values: tuple[str, ...] = ()


@dataclass(frozen=True)
class _Made:
    key: str
    topic: Topic
    piece: Piece
    until: datetime


class Stock:
    def __init__(self, studio: Studio, kind: Kind, house: House, name: str, topics: Sequence[Topic] = (),
                 save: Callable[[Any], None] = lambda told: None, kept: Any = None, minutes: float = 30) -> None:  # fmt: skip
        #: *topics* are those of the house. The ideas of people that come by themselves are added. If there is none the AI may choose.
        #: *save* keeps the piece, so that a new start does not pay for another one. *kept* is what was saved last.
        self.key, self.name, self.studio, self.kind, self.house, self.topics = f"ai {kind.name}", name, studio, kind, house, topics
        self.minutes, self.save = minutes, save
        #: Why there was nothing the last time, one of the `REASONS` of the studio.
        self.reason = ""
        self._made: _Made | None = None
        self._work = Lock()
        self._tried: dict[str, datetime] = {}
        self._pause = self._no_values = datetime.min.replace(tzinfo=UTC)
        with suppress(LookupError, TypeError, ValueError):  # an older program may have kept it in another way
            self._made = _made(kept)

    def offer(self, now: datetime, seen: Seen) -> Card | None:
        made = self._made
        if made is None or made.key in seen or made.until <= now:
            return None
        by = f"{made.piece.by}. " if made.piece.by else ""
        who = "One of our own drawings" if made.piece.ours else "An AI made it"
        return Card(made.key, self.key, made.piece.title, f"{by}{who}, about: {made.topic.text}", made.piece.cells, Level.TURN, made.until, self.minutes)

    def draw(self, card: Card, now: datetime, hung: timedelta) -> Cells | None:
        return card.cells

    def wants(self, state: State, now: datetime, soon: Callable[[Source], bool]) -> bool:
        """Whether it is time to `make` one. *state* is that of the board now. *soon* says whether a source with something to show would have
        the next turn before `BEFORE` is over."""
        made = self._made
        if self._work.locked() or now < self._pause or state.shown is None:
            return False
        if made is not None and made.key not in state.seen and made.key not in state.done and now < made.until:
            return False
        return soon(_Promise(self.key, self.name, self.minutes))

    def make(self, now: datetime, seen: Seen) -> None:
        """A new piece. This takes up to a minute, so whoever turns the board must not wait for it. Two at once are one."""
        if not self._work.acquire(blocking=False):
            return
        try:
            last = self._made
            if last is not None and last.topic.values and last.key not in seen:
                self._no_values = last.until + UNSEEN
            topic, readings = self._next(now, seen)
            self._tried[same(topic.text)] = now
            piece = self.studio.make(self.kind, topic.text, readings, by_itself=True)
            tomorrow = datetime.combine(now.date() + timedelta(days=1), time(), now.tzinfo)
            until = min(tomorrow, now + VALUES) if topic.values else tomorrow
            self._made, self.reason = _Made(f"{self._key(topic)}{now.isoformat()}", topic, piece, until), ""
            self.save(_told(self._made))
        except Nothing as nothing:
            self.reason, self._pause = nothing.reason, now + PAUSE
        except Exception:
            self.reason, self._pause = "down", now + PAUSE
            raise
        finally:
            self._work.release()

    def _next(self, now: datetime, seen: Seen) -> tuple[Topic, str]:
        """The topic that was not there for the longest time, with its values. One that has just come to nothing waits as well."""
        ready = list[tuple[datetime, int, Topic, str]]()
        ideas = [Topic(idea.text) for idea in self.studio.memory.ideas(self.kind.name) if idea.by_itself]
        for place, topic in enumerate([*self.topics, *ideas]):
            told = [(name, self.house.values.get(name)) for name in topic.values]
            if all(value for _, value in told) and not (told and now < self._no_values):
                times = [at for key, at in seen.items() if key.startswith(self._key(topic))]
                last = max([*times, self._tried.get(same(topic.text), datetime.min.replace(tzinfo=UTC))])
                ready.append((last, place, topic, "\n".join(f"- {name}: {value}" for name, value in told)))
        if not ready:
            return Topic("a surprise"), ""
        _, _, topic, readings = min(ready)
        return topic, readings

    def _key(self, topic: Topic) -> str:
        return f"{self.key} {same(topic.text)}: "


@dataclass(frozen=True)
class _Promise:
    """The same source as if its piece were there already."""

    key: str
    name: str
    minutes: float

    def offer(self, now: datetime, seen: Seen) -> Card | None:
        return Card(f"{self.key} soon", self.key, self.name, "", words("Soon"), Level.TURN, now + BEFORE, self.minutes)

    def draw(self, card: Card, now: datetime, hung: timedelta) -> Cells | None:
        return card.cells


def _told(made: _Made) -> dict[str, Any]:
    piece, topic = made.piece, made.topic
    return {
        "key": made.key, "until": made.until.isoformat(), "topic": topic.text, "values": topic.values, "title": piece.title, "cells": piece.cells,
        "text": piece.text, "frame": piece.frame, "by": piece.by, "ours": piece.ours,
    }  # fmt: skip


def _made(told: Mapping[str, Any]) -> _Made:
    piece = Piece(told["title"], cells(told["cells"]), told["text"], told["frame"], told["by"], told["ours"])
    return _Made(told["key"], Topic(told["topic"], tuple(told["values"])), piece, datetime.fromisoformat(told["until"]))
