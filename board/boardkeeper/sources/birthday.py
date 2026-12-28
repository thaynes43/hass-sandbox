"""A birthday is the most festive card there is: a cake with a candle for each year, confetti, the name as high as the board, balloons."""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import datetime, time, timedelta

from boardkeeper.card import BETWEEN, Card, Level, Seen
from boardkeeper.flaps import COLUMNS, Cells, plain, sheet
from boardkeeper.house import House
from boardkeeper.letters import large

#: "Robo's 7th birthday", "Grandpa's birthday" or "Birthday of Noodle". What is written in another way has no cake.
_TITLE = re.compile(r"\W*(?:(?P<whose>.+?)(?:'s|(?<=s)') (?:(?P<age>\d+)(?:st|nd|rd|th) )?birthday|birthday of (?P<of>.+?))\W*", re.IGNORECASE)
#: A name has up to so many words, and each begins with a capital letter.
_WORDS = 3
#: "Plan Robo's Birthday" and "Cake For Robo's Birthday" have capital letters too, but no name has one of these.
TO_DO = {
    "after", "ask", "at", "bake", "before", "book", "bring", "buy", "cake", "cakes", "call", "cancel", "canceled", "cancelled",
    "card", "cards", "celebrate", "choose", "day", "decorate", "dinner", "discuss", "drinks", "find", "for", "get", "gift", "gifts", "happy",
    "invite", "lunch", "mail", "make", "missed", "move", "moved", "no", "not", "of", "order", "organize", "pack", "party", "pick",
    "plan", "postponed", "prepare", "present", "presents", "remember", "send", "shop", "start", "the", "to", "until", "with",
    "wrap", "write",
}  # fmt: skip
#: It comes back all day, and each time it looks different.
TIMES = ((time(6), time(10)), (time(12), time(14)), (time(15), time(17, 30)), (time(18), time(21)))
#: So many candles have room. Who is older, or does not say, has them all.
_CANDLES = 11
_PARTY = "rybgov"


def birthday(title: str) -> tuple[str, str] | None:
    """Whose, and which one if it is written there. Only a title that is clearly one: "Buy a gift for Robo's birthday" is not."""
    found = _TITLE.fullmatch(" ".join(title.replace("\u2019", "'").split()))
    if found is None:
        return None
    name = found["whose"] or found["of"]
    words = [word for word in name.split() if word not in ("and", "&")]
    if not 0 < len(words) <= _WORDS or not all(word[0].isupper() for word in words) or ":" in name or not TO_DO.isdisjoint(name.lower().split()):
        return None
    return plain(name), found["age"] or ""


class Birthday:
    def __init__(self, house: House, calendar: str, name: str, times: Sequence[tuple[time, time]] = TIMES, minutes: float = 30) -> None:
        self.house, self.calendar, self.name, self.times, self.minutes = house, calendar, f"{name}: birthday", times, minutes
        self.key = f"birthday {calendar}"

    def offer(self, now: datetime, seen: Seen) -> Card | None:
        for number, (start, end) in enumerate(self.times):
            if start <= now.time() < end and (cells := self._face(now, number)):
                key, until = f"{self.key} {now:%Y-%m-%d} {number}", datetime.combine(now.date(), end, now.tzinfo)
                return Card(key, self.key, BETWEEN.join(dict.fromkeys(self._titles(now))), "Today is the day", cells, Level.ITS_TIME, until, self.minutes)
        return None

    def draw(self, card: Card, now: datetime, hung: timedelta) -> Cells | None:
        *_, day, number = card.key.split()
        drawn = self._face(now, int(number))
        return drawn if day == f"{now:%Y-%m-%d}" else None  # another day has other birthdays

    def _titles(self, now: datetime) -> list[str]:
        self.house.needs(self.calendar)
        events = self.house.calendars.get(self.calendar, ())
        return [event.title for event in events if event.all_day and event.start <= now < event.end and birthday(event.title)]

    def _face(self, now: datetime, number: int) -> Cells | None:
        ages = dict[str, str]()
        for title in self._titles(now):
            if found := birthday(title):
                for name in re.split(r" (?:AND|&) ", found[0]):
                    # Two calendars may have the same one, and in one of them with another name after the first.
                    same = next((known for known in ages if f"{known} ".startswith(f"{name} ") or f"{name} ".startswith(f"{known} ")), name)
                    ages[min(name, same, key=len)] = ages.pop(same, "") or found[1]
        if not ages:
            return None
        name, age = " & ".join(ages), next(iter(ages.values())) if len(ages) == 1 else ""
        if len(name) > COLUMNS - 2:
            name, age = "HOORAY!", ""
        return (_cake, _confetti, _name, _balloons)[number % 4](name, age)


def _wide(name: str, room: int) -> str:
    """With air between the letters, if there is room for it."""
    return " ".join(name) if 2 * len(name) - 1 <= room else name


def _cake(name: str, age: str) -> Cells:
    candles = int(age) if age and 0 < int(age) <= _CANDLES else _CANDLES
    wish = f"HAPPY {_which(age)} BIRTHDAY" if age else "HAPPY BIRTHDAY"
    icing = [f"v{line.center(COLUMNS - 2)}v" for line in (wish, _wide(name, COLUMNS - 2))]
    return sheet([" ".join("y" * candles), " ".join((2 * _PARTY)[:candles]), "w" * COLUMNS, *icing, "v" * COLUMNS])


def _confetti(name: str, age: str) -> Cells:
    one, other = (" ".join((3 * _PARTY)[first : first + COLUMNS // 2]) for first in (0, 3))
    return sheet([f"{one} ", f" {other}", _wide(name, COLUMNS), _today(age), f"{other} ", f" {one}"])


def _name(name: str, age: str) -> Cells:
    letters = large(name)
    return sheet([*letters, _today(age)]) if letters else _confetti(name, age)


def _balloons(name: str, age: str) -> Cells:
    room = COLUMNS - 10
    if len(name) > room:
        return _confetti(name, age)
    left, right = ("oooo ", "oooo ", "oooo ", " oo  ", "  w  ", " w   "), ("     ", " bbbb", " bbbb", " bbbb", "  bb ", "  w  ")
    wish = ("", "HAPPY", "BIRTHDAY", "", _wide(name, room), "")
    return sheet([one + line.center(room) + other for one, line, other in zip(left, wish, right, strict=True)])


def _today(age: str) -> str:
    return f"IS {age} TODAY!" if age else "HAPPY BIRTHDAY!"


def _which(age: str) -> str:
    ends = {"1": "ST", "2": "ND", "3": "RD"}
    return age + ("TH" if age[-2:] in ("11", "12", "13") else ends.get(age[-1], "TH"))
