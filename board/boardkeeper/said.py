"""Which events a card tells of, read from the card itself. The cards of the old program are read too, so both can be laid side by side."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import date, time, timedelta, tzinfo

from boardkeeper.card import BETWEEN
from boardkeeper.flaps import COLUMNS, plain, read
from boardkeeper.store import Hung

_WEEK = ("MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY")
_YEAR = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")
_HOUR = r"(?P<hour>\d{1,2})(?::(?P<minute>\d\d))? ?(?P<half>[AP]M)"
_OLD = re.compile(rf"{_HOUR} (?P<day>[A-Z]{{3}})")
_DAY = re.compile(
    rf"(?P<day>TODAY|TOMORROW|{'|'.join(_WEEK)}|(?:{'|'.join(name[:3] for name in _WEEK)}) (?P<month>{'|'.join(_YEAR)}) (?P<date>\d{{1,2}}))(?: AT {_HOUR})?")
_LINE = re.compile(rf" (?:{_HOUR} +)?(?P<title>\S.*)")
#: This is on a card for which there are too many titles.
_MANY = re.compile(r"\d+ EVENTS")
#: These are in every other title and say nothing about it.
_SMALL = frozenset(["A", "AN", "AND", "AT", "FOR", "FROM", "IN", "OF", "ON", "THE", "TO", "WITH"])
_SLEEPS = re.compile(r"(?P<nights>\d+) sleeps?: (?P<title>.+)")


@dataclass(frozen=True)
class Said:
    """An event as a card tells of it."""

    text: str
    day: date | None
    #: None if it is for the whole day, or if the card does not say it.
    at: time | None = None
    #: Is it told for its own sake? If not it is only looked for, and nobody names it as something that the other one has not.
    own: bool = True

    @property
    def words(self) -> frozenset[str]:
        return frozenset(_words(self.text))


def _words(text: str) -> list[str]:
    """In the old one "Robo’s" is "ROBO S", because it does not know this sign."""
    return re.findall(r"[A-Z0-9]+", re.sub(r"(?<=[A-Z]) (?=[ST]\b)", "", text.replace("'", "")))


def same(one: Said, other: Said) -> bool:
    """All words of the shorter one, on the same day. The old one has a title made shorter if it is longer than a row, and then three of four are
    enough at the same hour. Half of them would not be: two events of one child have the name in common."""
    if one.day and other.day and one.day != other.day:
        return False
    few, many = sorted((one.words, other.words), key=len)
    there = {word for word in few if any(_alike(word, another) for another in many)}
    made_shorter = one.at is not None and one.at == other.at and max(len(one.text), len(other.text)) > COLUMNS
    return len(few) > 0 and (few == there or (made_shorter and 0 < 0.75 * len(few - _SMALL) <= len(there - _SMALL)))


def in_full(one: Said, other: Said) -> Said | None:
    """The longer title of the two if they are one event and the other title is cut, as here with two dots."""
    short, long = sorted((one, other), key=lambda said: len(said.text.removesuffix("..")))
    alike = short.words == long.words or (short.text.endswith("..") and long.text.startswith(short.text[:-2]))
    return long if alike and (one.day, one.at) == (other.day, other.at) else None


def _alike(one: str, other: str) -> bool:
    """The old one leaves a sign out that it does not know: "CAF" is "CAFE". It knows all numbers."""
    return one == other or ((one + other).isalpha() and (other in (one[1:], one[:-1]) or one in (other[1:], other[:-1])))


def events(one: Hung, zone: tzinfo) -> list[Said]:
    source, there = one.source.partition(" ")[0], one.at.astimezone(zone)
    today, rows = there.date(), ["".join(" " if sign.islower() else sign for sign in row).rstrip() for row in read(one.cells)]
    if source.startswith("calendar_summary"):
        return _old(rows, today)
    if source == "agenda":
        return [*_agenda([row for row in rows if row], today)]
    titles = [plain(title).upper() for title in one.title.split(BETWEEN)]
    if len(titles) > 1 and any(_MANY.fullmatch(row.strip()) for row in rows):
        return []
    if source == "today":
        if one.title.endswith(": today"):  # from a program before this one, so each row must do. These are gone after 90 days
            titles = [row.strip() for row in rows if row.strip() not in ("", "TODAY")]
        return [Said(title, today) for title in titles]
    if source == "school":
        return [*_school(read(one.cells), today + timedelta(days=one.about == "For tomorrow"))]
    if source == "birthday":
        return [Said(title, today) for title in titles]
    if source == "reminder":
        at = _time(re.search(_HOUR, one.about))
        return [Said(title, today + timedelta(days=at is not None and at < there.time().replace(second=0, microsecond=0)), at) for title in titles]
    if found := _SLEEPS.fullmatch(one.title):
        return [Said(plain(found["title"]).upper(), today + timedelta(days=int(found["nights"])))]
    return []


def _old(rows: list[str], today: date) -> list[Said]:
    """One event with its title in the second and third row, its time in the fifth and how long until then in the last. Or only how many
    more there are."""
    title, when = " ".join(" ".join(rows[1:3]).split()), _OLD.fullmatch(rows[4].strip())
    if not title or title.startswith("+"):
        return []
    if when is None:
        return [Said(title, None)]
    away = (next((number for number, name in enumerate(_WEEK) if name.startswith(when["day"])), today.weekday()) - today.weekday()) % 7
    if rows[5].strip() == "NOW" or rows[5].endswith("AGO"):
        away -= 7 * (away > 1)  # it was yesterday, or it is tomorrow for a card that hung there at midnight
    at = _time(when)
    return [Said(title, today + timedelta(days=away), at if at != time() else None)]  # what is for the whole day begins at midnight there


def _agenda(rows: list[str], today: date) -> Iterator[Said]:
    """A table with a line for each day, or one event with its day below."""
    if rows and not _DAY.fullmatch(rows[0]):
        for last in (len(rows) - 1, len(rows) - 2):  # under the day it may say how long until then
            if last > 0 and (when := _DAY.fullmatch(rows[last].strip())):
                yield Said(" ".join(row.strip() for row in rows[:last]), _day(when, today), _time(when) if when["hour"] else None)
                return
        return
    title, day, at = "", None, None
    for row in rows:
        if when := _DAY.fullmatch(row):
            if title:
                yield Said(title, day, at)
            title, day = "", _day(when, today)
        elif row.startswith("  "):
            title = f"{title} {row.strip()}"
        elif line := _LINE.fullmatch(row):
            if title:
                yield Said(title, day, at)
            title, at = line["title"], _time(line) if line["hour"] else None
            if re.fullmatch(r"\+\d+ (?:MORE(?:, \+\d+ LATER)?|ON LATER DAYS)", title):
                return
    if title:
        yield Said(title, day, at)


def _school(rows: list[str], day: date) -> Iterator[Said]:
    """Under the lunch are the events of the day: blue for the whole day, yellow with the hour. The card is about the school, so they are only
    looked for here and never named as something that the other one has not."""
    whole, timed = [row[1:].strip() for row in rows if row[0] == "b"], list[Said]()
    for row in rows:
        if row[0] == "y" and (line := _LINE.fullmatch(row[1:].rstrip())) and line["hour"]:
            timed.append(Said(line["title"], day, _time(line), own=False))
        elif row[0] == "y" and timed:
            timed[-1] = replace(timed[-1], text=f"{timed[-1].text} {row[1:].strip()}")
    for text in dict.fromkeys((" ".join(whole), *whole)):
        yield Said(text, day, own=False)
    yield from timed


def _time(told: re.Match[str] | None) -> time | None:
    return time(int(told["hour"]) % 12 + 12 * (told["half"] == "PM"), int(told["minute"] or 0)) if told else None


def _day(told: re.Match[str], today: date) -> date:
    if told["month"]:
        found = date(today.year, _YEAR.index(told["month"]) + 1, int(told["date"]))
        return found if found >= today else found.replace(year=today.year + 1)
    if told["day"] in ("TODAY", "TOMORROW"):
        return today + timedelta(days=told["day"] == "TOMORROW")
    return today + timedelta(days=(_WEEK.index(told["day"]) - today.weekday()) % 7)
