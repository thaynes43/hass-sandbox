"""What may hang on the board, and who offers it."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from enum import IntEnum
from typing import Protocol

ROWS, COLUMNS = 6, 22

Cells = tuple[tuple[int, ...], ...]

EMPTY: Cells = ((0,) * COLUMNS,) * ROWS


def cells(rows: Sequence[Sequence[int]]) -> Cells:
    """Six rows of 22 flaps, or an error."""
    made = tuple(tuple(row) for row in rows)
    if len(made) != ROWS or any(len(row) != COLUMNS for row in made):
        raise ValueError("the board has 6 rows of 22 flaps")
    if any(not 0 <= flap <= 71 for row in made for flap in row):
        raise ValueError("there is no such flap")
    return made


class Level(IntEnum):
    """How important a card is. A higher one interrupts a lower one, the same one waits."""

    CLOCK = 1  #: has the board when nobody else wants it
    TURN = 2  #: a quote, a picture, a joke
    ITS_TIME = 3  #: the weather at breakfast
    PERSON = 4  #: somebody sent it
    REMINDER = 5  #: something starts soon


@dataclass(frozen=True)
class Card:
    #: The same key is the same thing. What has had its time does not come again.
    key: str
    source: str
    #: What it is, for people.
    title: str
    #: Why there is such a thing, for people.
    about: str
    cells: Cells
    level: Level
    #: From here on it is not true or not wanted any more.
    fresh_until: datetime
    #: How long it wants to hang there. None is until the board goes to sleep.
    minutes: float | None = 30

    def __post_init__(self) -> None:
        cells(self.cells)
        if not self.key or not self.source or not self.title:
            raise ValueError("a card has a key, a source and a title")
        if self.fresh_until.tzinfo is None:
            raise ValueError("a card names the time zone of its end")
        if self.minutes is not None and self.minutes <= 0:
            raise ValueError("a card has some time")


class Source(Protocol):
    """Something that has cards. It cannot interrupt, wait or write, and it does not know who else is there."""

    @property
    def key(self) -> str: ...

    @property
    def name(self) -> str: ...

    def offer(self, now: datetime) -> Card | None:
        """The card for this moment, or nothing. It is asked often and must be quick."""

    def draw(self, card: Card, now: datetime, hung: timedelta) -> Cells | None:
        """The card as it is now, after it has hung for so long. None if it is not true any more."""


@dataclass(frozen=True)
class Setting:
    """The same four for every source."""

    on: bool = True
    #: None is what the card says.
    minutes: float | None = None
    #: Between the end of one of its cards and the next.
    rest: timedelta = timedelta(0)
    #: From and to. None is all day.
    hours: tuple[time, time] | None = None

    def __post_init__(self) -> None:
        if (self.minutes is not None and self.minutes <= 0) or self.rest < timedelta(0):
            raise ValueError("a source has some time, and no rest is the least")

    def allows(self, now: datetime, last: datetime | None) -> bool:
        if not self.on or (last is not None and now - last < self.rest):
            return False
        if self.hours is None:
            return True
        start, end = self.hours
        clock = now.time()
        return start <= clock < end if start <= end else clock >= start or clock < end
