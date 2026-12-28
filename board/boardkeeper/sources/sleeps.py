"""How often one still sleeps until something nice: a number, and a flap for each night to count."""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import datetime, time, timedelta

from boardkeeper.card import Card, Level, Seen
from boardkeeper.flaps import ROWS, Cells, plain, sheet
from boardkeeper.house import House
from boardkeeper.sources.birthday import TO_DO, birthday
from boardkeeper.sources.calendar import two_lines

#: An event with one of these words is worth counting for, if its calendar has none of its own, and so is each one with an exclamation mark at
#: its end.
WORDS = ("BIRTHDAY", "PARTY", "VACATION")
#: What does not take place, nobody waits for.
_OFF = re.compile(r"\b(?:NO|NOT|CANCEL\w*|POSTPONED|MOVED|(?:IS|CALLED) OFF)\b")
#: Each night has its flap, and more than these nobody counts.
MOST = 21


class Sleeps:
    def __init__(self, house: House, calendar: str, words: Sequence[str] = WORDS, name: str = "Sleeps") -> None:
        self.house, self.calendar, self.words = house, calendar, [f" {' '.join(_words(word))} " for word in words]
        self.key, self.name = f"sleeps {calendar}", name

    def offer(self, now: datetime, seen: Seen) -> Card | None:
        """The next one first, and each of them once a day. At midnight there is one less."""
        until = datetime.combine(now.date() + timedelta(days=1), time(), now.tzinfo)
        for key, (sleeps, title) in self._nights(now).items():
            if key not in seen:
                name = f"{_sleeps(sleeps)}: {title}"
                return Card(key, self.key, name, "From the calendar", _face(sleeps, title), Level.TURN, until, 30)
        return None

    def draw(self, card: Card, now: datetime, hung: timedelta) -> Cells | None:
        found = self._nights(now).get(card.key)
        return _face(*found) if found else None

    def _nights(self, now: datetime) -> dict[str, tuple[int, str]]:
        self.house.needs(self.calendar)
        nights = sorted(((event.start.astimezone(now.tzinfo).date() - now.date()).days, event.title)
                        for event in self.house.calendars.get(self.calendar, ()) if self._nice(event.title))  # fmt: skip
        soonest = dict[str, int]()
        for sleeps, title in nights:
            if sleeps >= 0:
                soonest.setdefault(title, sleeps)  # what comes each week is counted to the next time only
        return {f"{self.key} {now:%Y-%m-%d} {title}": (sleeps, title) for title, sleeps in soonest.items() if 1 <= sleeps <= MOST}

    def _nice(self, title: str) -> bool:
        said = _words(title)
        if not said or _OFF.search(plain(title)):
            return False
        there = f" {' '.join(said)} "
        return title.rstrip().endswith("!") or (any(word in there for word in self.words) and said[0].lower() not in TO_DO)


def _words(text: str) -> list[str]:
    """Without the signs around them, so that "St. Patrick's Day" is found with its dot and without."""
    return [word for word in (word.strip("!?.,:;()") for word in plain(text).split()) if word]


def _sleeps(number: int) -> str:
    return "1 sleep" if number == 1 else f"{number} sleeps"


def _face(sleeps: int, title: str) -> Cells:
    nights = ("rybgov" * 4)[:sleeps] if birthday(title) else "v" * sleeps
    return sheet([nights, "", f"{_sleeps(sleeps)} until".upper(), "", *two_lines(title), ""][:ROWS])
