"""A made-up day: sources that say what they are told, and a clock that only the test moves."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from boardkeeper.card import Card, Level, Seen, Setting, Source
from boardkeeper.core import Board, State, send, step
from boardkeeper.flaps import COLUMNS, ROWS, Cells

ZONE = ZoneInfo("America/New_York")
MORNING = datetime(2026, 1, 5, 7, 0, tzinfo=ZONE)
TICK = timedelta(seconds=15)
#: When the board sleeps in a test: 17.5 hours after the morning, for 5.5 hours. So it is awake at midnight, when the date changes.
NIGHT = time(0, 30), time(6)


def flaps(code: int) -> Cells:
    return ((code,) * COLUMNS,) * ROWS


@dataclass
class Told:
    """A source for tests. Its card says at which minute of the day it was drawn."""

    key: str
    level: Level = Level.TURN
    minutes: float | None = 30
    #: From and to, in minutes after the morning.
    between: tuple[float, float] = (0, 10_000)
    #: A new card so often. None is one card and no other.
    every: float | None = None
    name: str = "A source"
    asked: int = 0
    returns: int = 1
    firm: float = 0
    due: bool = False
    cells: Cells = ((2,) * COLUMNS,) * ROWS
    drawn: Callable[[Card, datetime, timedelta], Cells | None] | None = None

    def offer(self, now: datetime, seen: Seen) -> Card | None:
        self.asked += 1
        minute = (now - MORNING) / timedelta(minutes=1)
        if not self.between[0] <= minute < self.between[1]:
            return None
        number = "" if self.every is None else f" {int(minute // self.every)}"
        return Card(self.key + number, self.key, self.key.title(), "for a test", self.cells, self.level,
                    MORNING + timedelta(minutes=self.between[1]), self.minutes, self.returns, timedelta(minutes=self.firm), due=self.due or self.firm > 0)

    def draw(self, card: Card, now: datetime, hung: timedelta) -> Cells | None:
        return self.drawn(card, now, hung) if self.drawn else card.cells


def clock() -> Told:
    return Told("clock", Level.CLOCK, None, (-(10**7), 10**7), drawn=lambda _card, now, _hung: flaps(1 + now.minute // 5))


def message(key: str, minutes: float | None = 30, hours: float = 24, at: datetime = MORNING) -> Card:
    return Card(key, "person", key.title(), "from somebody", flaps(1), Level.PERSON, at + timedelta(hours=hours), minutes)


@dataclass
class Day:
    sources: Sequence[Source]
    settings: dict[str, Setting] = field(default_factory=dict)
    sleep: tuple[time, time] | None = None
    took: bool = True
    state: State = field(default_factory=lambda: State(MORNING))
    #: Minute, key and reason of each card that went up.
    went_up: list[tuple[float, str | None, str]] = field(default_factory=list)
    before: str | None = None
    #: The day has its own time, so it ends whatever the state says.
    looked: datetime | None = None

    @property
    def now(self) -> datetime:
        return (self.looked or self.state.at).astimezone(ZONE)

    @property
    def minute(self) -> float:
        return (self.now - MORNING) / timedelta(minutes=1)

    @property
    def why(self) -> str:
        return self.state.why

    @property
    def shown(self) -> str | None:
        return self.state.shown.card.key if self.state.shown else None

    def awake(self, now: datetime) -> bool:
        return self.sleep is None or not Setting(hours=self.sleep).allows(now, None)

    def look(self, at: datetime | None = None) -> None:
        now = self.looked = at or self.now
        self.state = step(self.state, now, Board(self.awake(now), self.took), self.sources, self.settings)
        assert self.state.at.timestamp() == now.timestamp(), "it stands still"
        if self.shown != self.before:
            self.before = self.shown
            self.went_up.append((self.minute, self.shown, self.state.why))

    def run(self, minutes: float) -> str | None:
        """So many minutes go by. What hangs then?"""
        end = self.now + timedelta(minutes=minutes)
        self.look()
        while self.now < end:
            self.look(self.now + TICK)
        return self.shown

    def send(self, card: Card, wait: bool = False) -> None:
        self.state = send(self.state, card, wait)
        self.look()
