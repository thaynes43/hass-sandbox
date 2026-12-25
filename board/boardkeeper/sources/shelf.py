"""Things on a shelf, such as saved messages or pictures. One after the other has its turn, in another order every day."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from zlib import crc32

from boardkeeper.card import Card, Level, Seen
from boardkeeper.flaps import Cells


@dataclass(frozen=True)
class Thing:
    key: str
    title: str
    cells: Cells


class Shelf:
    def __init__(self, key: str, name: str, things: Callable[[], Sequence[Thing]], minutes: float = 30) -> None:
        #: What is on it now. People put things there and take them away while a card hangs.
        self.key, self.name, self.things, self.minutes = key, name, things, minutes

    def offer(self, now: datetime, seen: Seen) -> Card | None:
        """The one that was not there for the longest time. Nothing comes again before all have been there."""
        never = datetime.min.replace(tzinfo=now.tzinfo)
        order = {thing.key: (seen.get(self._key(thing), never), crc32(f"{now:%Y %j} {thing.key}".encode())) for thing in self.things()}
        thing = min(self.things(), key=lambda thing: order[thing.key], default=None)
        if thing is None:
            return None
        return Card(self._key(thing), self.key, thing.title, self.name, thing.cells, Level.TURN, now + timedelta(hours=6), self.minutes)

    def draw(self, card: Card, now: datetime, hung: timedelta) -> Cells | None:
        """As it is on the shelf now. What was taken away is over."""
        return next((thing.cells for thing in self.things() if self._key(thing) == card.thing), None)

    def _key(self, thing: Thing) -> str:
        return f"{self.key} {thing.key}"
