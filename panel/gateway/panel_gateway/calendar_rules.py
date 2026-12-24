"""Repeat rules of calendar events: read them, say them in words and write them.

Home Assistant hands a rule on as it is. One that ends in the wrong form (a local time,
or a time for an all-day event) makes every later read of a Google calendar fail, so a
rule is only ever written here.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import suppress
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from itertools import count

from panel_gateway.calendar_feed import HOME_ZONE

UNITS = {"DAILY": "day", "WEEKLY": "week", "MONTHLY": "month", "YEARLY": "year"}
WEEKDAYS = {"SU": "Sun", "MO": "Mon", "TU": "Tue", "WE": "Wed", "TH": "Thu", "FR": "Fri", "SA": "Sat"}
_FROM_MONDAY = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")
_UNTIL = re.compile(r"([0-9]{8})(?:T[0-9]{6}(Z?))?")
_ONE = timedelta(days=1)


def weekday(day: date) -> str:
    return _FROM_MONDAY[day.weekday()]


@dataclass(frozen=True)
class Rule:
    unit: str
    every: int = 1
    days: frozenset[str] = frozenset()
    until: date | None = None
    count: int | None = None
    week_start: str = "MO"

    def on(self, start: date) -> Rule:
        """The same rule for a series that starts on this date, which a weekly rule must name."""
        return replace(self, days=self.days | {weekday(start)}) if self.unit == "WEEKLY" else self

    def fits(self, start: date) -> bool:
        """Whether a series with this rule that starts on this date has its first date there."""
        return self.unit != "WEEKLY" or not self.days or weekday(start) in self.days

    def text(self, *, timed: bool) -> str:
        parts = [f"FREQ={self.unit}"]
        if self.every > 1:
            parts.append(f"INTERVAL={self.every}")
        if self.week_start != "MO":
            parts.append(f"WKST={self.week_start}")
        if self.days:
            parts.append("BYDAY=" + ",".join(day for day in _FROM_MONDAY if day in self.days))
        if self.count:
            parts.append(f"COUNT={self.count}")
        elif self.until:
            last = datetime.combine(self.until, time(23, 59, 59), HOME_ZONE).astimezone(UTC)
            parts.append("UNTIL=" + (f"{last:%Y%m%dT%H%M%SZ}" if timed else f"{self.until:%Y%m%d}"))
        return ";".join(parts)

    def words(self) -> str:
        unit = UNITS[self.unit]
        text = f"Every {unit}" if self.every == 1 else f"Every {self.every} {unit}s"
        if self.days:
            text += " on " + ", ".join(WEEKDAYS[day] for day in _FROM_MONDAY if day in self.days)
        if self.count:
            return f"{text}, {self.count} times"
        return f"{text} until {self.until:%b} {self.until.day}, {self.until.year}" if self.until else text

    def form(self, start: date) -> str:
        """What the form needs, in one word each. The weekday of the date itself goes without saying."""
        days = ",".join(day for day in _FROM_MONDAY if day in self.days and day != weekday(start))
        ends = f"count {self.count}" if self.count else f"until {self.until}" if self.until else " "  # two empty words
        return f"{self.unit} {self.every} {days} {ends}"

    def earlier(self, day: date, steps: int) -> Iterator[date]:
        """Where the rule puts dates of the same kind, from so many steps before this one on back."""
        for step in count(steps):
            back = step * self.every
            if self.unit in ("DAILY", "WEEKLY"):
                yield day - _ONE * back * (7 if self.unit == "WEEKLY" else 1)
                continue
            month = day.year * 12 + day.month - 1 - back * (12 if self.unit == "YEARLY" else 1)
            if month < 12 * 1900:
                return
            with suppress(ValueError):  # a month without this day
                yield day.replace(year=month // 12, month=month % 12 + 1)

    def week(self, day: date) -> date:
        """The first day of the week that this date counts to."""
        return day - _ONE * ((day.weekday() - _FROM_MONDAY.index(self.week_start)) % 7)

    def has(self, first: date, day: date) -> bool:
        """Whether a series that starts on ``first`` puts a date on ``day``."""
        months = (day.year - first.year) * 12 + day.month - first.month
        return {
            "DAILY": (day - first).days % self.every == 0,
            "WEEKLY": weekday(day) in self.on(first).days and (day - self.week(first)).days // 7 % self.every == 0,
            "MONTHLY": day.day == first.day and months % self.every == 0,
            "YEARLY": (day.month, day.day) == (first.month, first.day) and months // 12 % self.every == 0,
        }[self.unit]

    def dates_before(self, first: date, day: date) -> int:
        """How many dates of a series that starts on ``first`` lie before ``day``, deleted ones too."""
        return sum(self.has(first, first + _ONE * n) for n in range((day - first).days))


def read(raw: object) -> Rule | None:
    """A rule this module can hold without losing anything, or nothing."""
    if not isinstance(raw, str) or len(raw) > 200:
        return None
    pairs = [part.split("=", 1) for part in raw.split(";")]
    if any(len(pair) != 2 for pair in pairs) or len({name for name, *_ in pairs}) != len(pairs):
        return None
    parts = dict(pairs)
    unit, every, start = parts.pop("FREQ", ""), parts.pop("INTERVAL", "1"), parts.pop("WKST", "MO")
    days = frozenset(parts.pop("BYDAY").split(",")) if "BYDAY" in parts else frozenset()
    times, until = parts.pop("COUNT", None), _UNTIL.fullmatch(parts.pop("UNTIL", ""))
    if parts or unit not in UNITS or start not in WEEKDAYS or not re.fullmatch(r"[1-9][0-9]?", every):
        return None
    if (days and (unit != "WEEKLY" or not days <= WEEKDAYS.keys())) or (times is not None and not re.fullmatch(r"[1-9][0-9]{0,3}", times)):
        return None
    if ("UNTIL=" in raw) != (until is not None) or (until and times):
        return None
    last = None
    if until:
        try:
            last = datetime.strptime(until[1], "%Y%m%d").date()
            if until[2]:
                last = datetime.strptime(until[0], "%Y%m%dT%H%M%S%z").astimezone(HOME_ZONE).date()
        except ValueError:
            return None
    return Rule(unit, int(every), days, last, int(times) if times else None, start)


def wanted(form: dict[str, object]) -> Rule | None:
    """The rule a form asks for. ``rejected`` for anything the form does not offer."""
    unit, days, ends = form["repeat"], form["days"], form["ends"]
    if unit == "":
        return None
    if unit not in UNITS or not isinstance(days, list) or not all(isinstance(day, str) and day in WEEKDAYS for day in days):
        raise ValueError("rejected")
    every, limit = str(form["every"]), str(form["limit"])
    text = f"FREQ={unit};INTERVAL={every}" + (f";BYDAY={','.join(days)}" if days and unit == "WEEKLY" else "")
    if ends == "count":
        text += f";COUNT={limit}"
    elif ends == "until":
        text += f";UNTIL={limit.replace('-', '')}"
    elif ends != "":
        raise ValueError("rejected")
    if (rule := read(text)) is None:
        raise ValueError("rejected")
    return rule


def kept(raw: str, *, timed: bool) -> str:
    """A rule of any kind as it was, with its end in the form that the event needs."""
    match = re.search(r"UNTIL=([0-9]{8}(?:T[0-9]{6}Z?)?)", raw)
    if match is None or (match[1].endswith("Z") if timed else len(match[1]) == 8):
        return raw
    if (end := read("FREQ=DAILY;" + match[0])) is None:
        raise ValueError("rejected")
    return raw.replace(match[0], end.text(timed=timed).removeprefix("FREQ=DAILY;"))


def same(one: object, other: object) -> bool:
    """Whether two written rules mean the same dates."""
    first, second = read(one), read(other)
    if first or second:
        return first == second
    rest = [{part for part in str(raw or "").split(";") if not part.startswith("UNTIL=")} for raw in (one, other)]
    return rest[0] == rest[1]
