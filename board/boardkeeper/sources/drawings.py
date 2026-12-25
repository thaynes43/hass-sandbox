"""Our own drawings, those that fit the month. They cost nothing, and one is a surprise at any time."""

from __future__ import annotations

from datetime import datetime

from boardkeeper.card import Card, Seen
from boardkeeper.content import drawings
from boardkeeper.flaps import picture
from boardkeeper.sources.shelf import Shelf, Thing

_ALL = [(one, Thing(one.name.lower(), one.name, picture(one.rows))) for one in drawings()]


class Drawings(Shelf):
    def __init__(self, minutes: float = 30) -> None:
        super().__init__("drawings", "Drawings", lambda: [thing for _, thing in _ALL], minutes)

    def offer(self, now: datetime, seen: Seen) -> Card | None:
        fits = [thing for one, thing in _ALL if not one.months or now.month in one.months]
        return Shelf(self.key, self.name, lambda: fits, self.minutes).offer(now, seen)
