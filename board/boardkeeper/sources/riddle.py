"""A riddle. The answer comes when it has hung there for a while, so the family has something to talk about."""

from __future__ import annotations

from datetime import datetime, timedelta

from boardkeeper.card import Card, Level, Seen
from boardkeeper.content import lines
from boardkeeper.flaps import COLUMNS, Cells, sheet, wrap
from boardkeeper.sources.shelf import longest_ago

#: However often something comes between, there must be an answer.
ALWAYS = 99


class Riddle:
    key, name = "riddle", "Riddle"

    def __init__(self, riddles: tuple[tuple[str, ...], ...] | None = None, minutes: float = 15) -> None:
        self.minutes = minutes
        self.riddles = {f"{self.key} {question}": (question, answer) for question, answer in riddles or lines("riddles")}

    def offer(self, now: datetime, seen: Seen) -> Card | None:
        if (key := longest_ago(self.riddles, now, seen)) is None:
            return None
        cells = self._face(key, self.minutes, now, timedelta(0))
        return Card(key, self.key, self.riddles[key][0], "The answer comes later", cells, Level.TURN, now + timedelta(hours=6), self.minutes, ALWAYS)

    def draw(self, card: Card, now: datetime, hung: timedelta) -> Cells | None:
        return self._face(card.key, card.minutes or self.minutes, now, hung) if card.key in self.riddles else None

    def _face(self, key: str, minutes: float, now: datetime, hung: timedelta) -> Cells:
        """Two thirds of its time belong to the question. If something covers it, the answer waits too."""
        question, answer = self.riddles[key]
        left = timedelta(minutes=minutes * 2 / 3) - hung
        if left > timedelta(0):
            below = f"ANSWER AT {now + left:%I:%M}".replace(" 0", " ")
        else:
            below = f"ggg {answer.upper()} ggg" if len(answer) <= COLUMNS - 8 else answer.upper()
        asked = wrap(question.upper())
        return sheet(["vv RIDDLE vv", *[*([""] if len(asked) < 3 else []), *asked, "", ""][:4], below])
