"""The month with today in it, the date and the time. It has the board when nobody else wants it."""

from __future__ import annotations

import calendar
from datetime import datetime, timedelta

from boardkeeper.card import Card, Level, Seen
from boardkeeper.flaps import COLUMNS, ROWS, Cells, picture

#: The colours of the months, January first: a day, and today.
_DAY = "bvgygorogorr"
_TODAY = "wrywwywwoyog"


class Clock:
    key, name = "clock", "Clock"

    def __init__(self, every: int = 5) -> None:
        #: So many minutes apart it turns its flaps.
        self.every = every

    def offer(self, now: datetime, seen: Seen) -> Card:
        about = "The time, when nothing else wants the board"
        return Card(self.key, self.key, self.name, about, self._face(now), Level.CLOCK, now + timedelta(days=1), None)

    def draw(self, card: Card, now: datetime, hung: timedelta) -> Cells:
        return self._face(now)

    def _face(self, now: datetime) -> Cells:
        now = now.replace(minute=now.minute - now.minute % self.every)
        day, today = _DAY[now.month - 1], _TODAY[now.month - 1]
        weeks = calendar.Calendar(calendar.SUNDAY).monthdayscalendar(now.year, now.month)
        month = ["".join("k" if not date else today if date == now.day else day for date in week) for week in weeks]
        if len(month) < ROWS:  # a month of six weeks needs the place of the letters
            month = ["SMTWTFS", *month, *["k" * 7] * (ROWS - 1 - len(month))]
        said = ["", f"{now:%A}".upper(), f"{now:%B} {now.day}".upper(), "", f"{now:%I:%M %p}".lstrip("0"), ""]
        return picture([f"{left}  {right}".ljust(COLUMNS) for left, right in zip(month, said, strict=True)])
