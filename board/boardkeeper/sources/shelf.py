"""Things on a shelf, such as saved messages or pictures. One after the other has its turn, in another order every day."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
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
    #: If not, it waits on the shelf for somebody who wants to see it.
    by_itself: bool = True


#: Nothing from a list comes twice in a day. If all of it has been there, the clock has the board.
AGAIN = timedelta(hours=18)


def longest_ago(keys: Iterable[str], now: datetime, seen: Seen) -> str | None:
    """The key that was not there for the longest time. Of those that never were, another one every day."""
    never = datetime.min.replace(tzinfo=now.tzinfo)
    free = [key for key in keys if key not in seen or now - seen[key] >= AGAIN]
    return min(free, key=lambda key: (seen.get(key, never), crc32(f"{now:%Y %j} {key}".encode())), default=None)


class Shelf:
    def __init__(self, key: str, name: str, things: Callable[[], Sequence[Thing]], minutes: float = 30, returns: int = 1) -> None:
        #: What is on it now. People put things there and take them away while a card hangs.
        self.key, self.name, self.things, self.minutes, self.returns = key, name, things, minutes, returns

    def offer(self, now: datetime, seen: Seen) -> Card | None:
        """Nothing comes again before all have been there."""
        things = {self._key(thing): thing for thing in self.things() if thing.by_itself}
        if (key := longest_ago(things, now, seen)) is None:
            return None
        thing = things[key]
        return Card(key, self.key, thing.title, self.name, thing.cells, Level.TURN, now + timedelta(hours=6), self.minutes, self.returns)

    def draw(self, card: Card, now: datetime, hung: timedelta) -> Cells | None:
        """As it is on the shelf now. What was taken away is over, and so is what shall not come by itself any more."""
        return next((thing.cells for thing in self.things() if self._key(thing) == card.key and thing.by_itself), None)

    def like(self, made: Cells) -> list[str]:
        """The keys of what has just these letters."""
        return [self._key(thing) for thing in self.things() if thing.cells == made]

    def _key(self, thing: Thing) -> str:
        return f"{self.key} {thing.key}"
