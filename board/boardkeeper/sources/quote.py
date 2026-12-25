"""The quote of the day: the same one in the morning and in the afternoon, so that it can be talked about."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, time, timedelta
from zlib import crc32

from boardkeeper.card import Card, Level, Seen
from boardkeeper.content import lines
from boardkeeper.flaps import Cells, sheet, wrap

TIMES = ((time(7), time(12)), (time(15), time(20)))


class Quote:
    key, name = "quote", "Quote of the day"

    def __init__(self, quotes: tuple[tuple[str, ...], ...] | None = None, times: Sequence[tuple[time, time]] = TIMES) -> None:
        #: In an order that has nothing to do with the authors. None comes again before all have been there.
        self.quotes = sorted(quotes or lines("quotes"), key=lambda quote: crc32(quote[2].encode()))
        self.times = times

    def offer(self, now: datetime, seen: Seen) -> Card | None:
        author, book, quote = self.quotes[now.toordinal() % len(self.quotes)]
        for start, end in self.times:
            if start <= now.time() < end:
                until = datetime.combine(now.date(), end, now.tzinfo)
                return Card(f"{self.key} {now:%Y-%m-%d} {start:%H:%M}", self.key, quote, f"{author}, {book}", _face(quote, author), Level.TURN, until, 40)
        return None

    def draw(self, card: Card, now: datetime, hung: timedelta) -> Cells | None:
        return card.cells


def _face(quote: str, author: str) -> Cells:
    said = [line.upper() for line in wrap(quote)]
    above = max(0, 4 - len(said)) // 2
    return sheet([*[*[""] * above, *said, *[""] * 5][:5], f"- {author.upper()}"])
