"""A school day at a glance: in the morning until it is time to leave, and in the evening for tomorrow.

Whether there is school is what the calendar of the school says. If a menu or the calendar of the family has doubts, the card says
neither when to leave nor that there is no school, but only what is sure. If somebody says that there is no school today, that is so.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import replace
from datetime import date, datetime, time, timedelta

from boardkeeper.card import Card, Level, Seen
from boardkeeper.flaps import COLUMNS, ROWS, Cells, plain, sheet
from boardkeeper.house import House, Menu, NoSchool, SchoolDay, Unread
from boardkeeper.sources.calendar import clock_time, day_name, in_two, two_lines
from boardkeeper.sources.dish import dish

EVENING = (time(18, 30), time(20))
#: So long before it is time to leave nothing covers the card that says so, unless a person sends something.
LAST = timedelta(minutes=10)
_WEAR = {
    "SNOWY": "Boots, mittens", "SNOW AND RAIN": "Boots, mittens", "RAINY": "Rain jacket", "HEAVY RAIN": "Rain jacket", "THUNDERSTORM": "Rain jacket",
    "HAIL": "Rain jacket",
}  # fmt: skip
_COLD = 35
#: One of these among the dishes, and nobody is told to leave. A "holiday dinner" is a dish.
_NO_DISH = r"\bNO[ -](?:SCHOOL|CLASS)|\bCLOSED\b|\bBREAK\b|\bRECESS\b"
_LATE = r"DELAY|\bLATE (?:START|OPENING|ARRIVAL)|\bOPENS? LATE"
#: The same for what a kitchen writes beside its dishes, and for a whole day in the calendar of the family. It may also be about the morning.
_DOUBT = rf"{_NO_DISH}|{_LATE}" + (
    r"|SCHOOL(?:'?S| IS)? OUT\b|CANCEL|HOLIDAY|VACATION|SNOW DAY|DAY OFF|WORK ?DAY|IN-?SERVICE|(?:REMOTE|VIRTUAL) (?:LEARNING|SCHOOL|DAY)")
#: A kitchen that has nothing else than this is closed for certain. A "closed star sandwich" is a dish.
_CLOSED = r"\bNO[ -]SCHOOL|\bCLOSED\W*$"
_NO_SCHOOL = re.compile(r"[\s(:-]*NO[ -]SCHOOLS?\b(?: DAY\b)?[\s):!.-]*")
#: An early release and at most a reason for it. "Early release moved to Friday" is something else, and so is one with a late start.
_EARLY = re.compile(rf"(?:EARLY (?:RELEASE|DISMISSAL)|HALF DAY)(?: DAY)?(?: ?[-:(](?!.*(?:{_LATE}|CANCEL|POSTPONED|MOVED|\b(?:NO|NOT)\b)).*)?[ .!]*")


class School:
    key, name = "school", "School day"

    def __init__(self, house: House, calendar: str, leave: time, lunch: Mapping[str, str] | None = None, early: time | None = None,
                 home: time = time(16), before: timedelta = timedelta(minutes=30)) -> None:  # fmt: skip
        #: *lunch* has the word for each line of food, such as "Lunch", and the school whose menu it is. *early* is when school ends on
        #: a day with an early release, if somebody has said so. What falls after *home* needs no jacket.
        self.house, self.calendar, self.leave, self.lunch, self.early = house, calendar, leave, lunch or {}, early
        self.home, self.before = home, before

    def offer(self, now: datetime, seen: Seen) -> Card | None:
        today = now.date()
        if EVENING[0] <= now.time() < EVENING[1]:
            day = today + timedelta(days=1)
            if self._open(day) is False and self._open(today) is False:
                return None  # everybody knows
            return self._card(day, "For tomorrow", datetime.combine(today, EVENING[1], now.tzinfo), now)
        return self._before_school(now)

    def answer(self, now: datetime) -> Card | None:
        """For somebody who has just said whether there is school today: that there is none, or again when it is time to leave."""
        said, midnight = self.said(now.date()), datetime.combine(now.date() + timedelta(days=1), time(), now.tzinfo)
        return self._card(now.date(), "Somebody said so", midnight, now) if said and said.on else self._before_school(now)

    def draw(self, card: Card, now: datetime, hung: timedelta) -> Cells | None:
        day = self.day(card)
        is_last = card.key.endswith(f"{card.about}{_mark(self.said(day))}")  # there is a new one since somebody said something
        return self._face(day, now) if is_last else None

    def said(self, day: date) -> NoSchool | None:
        """What somebody said about this day, and on this day."""
        said = self.house.no_school
        return said if said and said.at.date() == day else None

    @staticmethod
    def day(card: Card) -> date:
        """The day that a card of this source is about."""
        return date.fromisoformat(card.key.split()[1])

    def _before_school(self, now: datetime) -> Card | None:
        leave = datetime.combine(now.date(), self.leave, now.tzinfo)
        card = self._card(now.date(), "Until it is time to leave", leave, now, None) if leave - self.before <= now < leave else None
        return replace(card, firm=LAST) if card and self._leaves(now.date()) else card

    def _leaves(self, day: date) -> bool:
        """Whether the card says when to leave. What the school says in other words may be about the morning."""
        told, said = self.house.school.get(day), self.said(day)
        return bool(told and not (said and said.on) and self._open(day) and (not _words(told.note) or _EARLY.fullmatch(_words(told.note))))

    def _card(self, day: date, about: str, until: datetime, now: datetime, minutes: float | None = 30) -> Card | None:
        cells = self._face(day, now)
        return Card(f"{self.key} {day} {about}{_mark(self.said(day))}", self.key, self.name, about, cells, Level.ITS_TIME, until, minutes) if cells else None

    def _open(self, day: date) -> bool | None:
        """None if nobody knows it for certain."""
        self.house.needs("school", self.calendar)  # without weather and menus the card says less, and that is still true
        told = self.house.school.get(day)
        if told is None or self._doubt(day):
            return None
        if told.is_open:
            return True
        self.house.needs("menus")
        # A kitchen that cooks, or one that has not said anything yet, and it is not certain that there is no school.
        cooks = any(not _says(_CLOSED, choice.split(",")[0]) for menu in self._menus(day) for choice in menu.choices)
        return None if cooks or not self.house.menus.keys() >= {*self.lunch.values()} else False

    def _doubt(self, day: date) -> bool:
        """The calendar of the school does not say that there is none, and somebody else does."""
        told = self.house.school.get(day)
        events = [event.title for event in self.house.calendars.get(self.calendar, ()) if event.all_day and event.start.date() <= day < event.end.date()]
        notices, dishes = [menu.notice for menu in self._menus(day)], [choice for menu in self._menus(day) for choice in menu.choices]
        return (told is None or told.is_open) and (_says(_DOUBT, *events, *notices) or _says(_NO_DISH, *dishes))

    def _menus(self, day: date) -> list[Menu]:
        return [menu[day] for menu in self.house.menus.values() if day in menu]

    def _face(self, day: date, now: datetime) -> Cells | None:
        if (said := self.said(day)) and said.on:
            return self._closed(SchoolDay(False), day, now)
        told, is_open, today = self.house.school.get(day), self._open(day), day == now.date()
        if told and is_open is False:
            return self._closed(told, day, now)
        # Without the calendar of the school the kitchen is still right about its lunch, if nobody has doubts.
        cooks = is_open or (told is None and not self._doubt(day))
        lunch = [lines for word, school in self.lunch.items() if cooks and (lines := self._food(word, school, day))]
        events = self._events(day, now)
        if not is_open and not lunch and not (told and events):
            return None
        note = _words(told.note) if told and is_open else ""
        early = _EARLY.fullmatch(note)
        if early and not any(map(str.isdigit, note)):  # with a number it may say when, and then it knows better
            note = f"OUT EARLY AT {self._short(day, self.early)}" if self.early else "EARLY RELEASE"
        leave = f"Leave {self._short(day, self.leave)}" if today and self._leaves(day) else ""
        head = [(_ends(f"{day:%A}", leave) if today else f"Tomorrow is {day:%A}").upper(), *(_flag(note) if note else [])]
        wear = [_lines("o", "Wear", self._wear(now))] if today and self._wear(now) else []
        rows = _fitting(lunch, [*wear, *events], ROWS - len(head))
        if not rows and not leave and not note:
            return None
        rows = rows or ["", "HAVE A GOOD DAY!" if today else ""]
        return sheet([*head, *[""] * (len(head) + len(rows) < ROWS), *rows, *[""] * ROWS][:ROWS])

    @staticmethod
    def _short(day: date, at: time) -> str:
        return clock_time(datetime.combine(day, at)).split()[0]

    def _closed(self, told: SchoolDay, day: date, now: datetime) -> Cells:
        """Why there is no school, and when it begins again, if the calendar knows each day until then."""
        why = " ".join(_NO_SCHOOL.sub(" ", _words(told.note)).split())
        why = why if any(map(str.isalnum, why)) else ""
        back, when = self._back(day), "today!" if day == now.date() else "tomorrow!"
        name = day_name(back, now.date()) if back else ""
        more = [*(two_lines(why) if why else []), *([f"Back {'' if name == 'Tomorrow' else 'on '}{name}"] if back else [])]
        lines = {0: ["", "No school", when, ""], 1: ["No school", when, "", *more], 2: ["No school", when, *more]}.get(len(more), [f"No school {when}", *more])
        return sheet(["y" * COLUMNS, *(line.upper() for line in lines), "y" * COLUMNS])

    def _back(self, day: date) -> date | None:
        """When school begins again. None if nobody knows it."""
        back = day + timedelta(days=1)
        try:
            while self._open(back) is False or (back.weekday() > 4 and back not in self.house.school):
                back += timedelta(days=1)
            return back if self._open(back) else None
        except Unread:  # what somebody said is true all the same
            return None

    def _food(self, word: str, school: str, day: date) -> list[str]:
        menu = self.house.menus.get(school, {}).get(day)
        lines = dish(menu.choices, COLUMNS - len(word) - 3, COLUMNS - 2) if menu else []
        return _rows("g", f" {word} ", lines) if lines else []

    def _wear(self, now: datetime) -> str:
        weather = self.house.weather
        if weather is None:
            return ""
        what = weather.brings(now, self.home)
        if not what and not weather.wet and "Snow" in weather.today:
            what = weather.today  # it fell in the night, and it still lies there
        return _WEAR.get(what.upper(), "Hat, gloves" if weather.now is not None and weather.now <= _COLD else "")

    def _events(self, day: date, now: datetime) -> list[list[str]]:
        """What belongs to the whole day first, because it may have to be packed."""
        zone, midnight = now.tzinfo, datetime.combine(day, time(), now.tzinfo)
        events = [event for event in self.house.calendars.get(self.calendar, ())
                  if (event.start <= midnight < event.end if event.all_day else event.start.astimezone(zone).date() == day)]  # fmt: skip
        events.sort(key=lambda event: (not event.all_day, event.start))
        told = dict.fromkeys(("" if event.all_day else clock_time(event.start.astimezone(zone), short=True), event.title) for event in events)
        return [_lines("y" if when else "b", when, title) for when, title in told]


def _mark(said: NoSchool | None) -> str:
    """After each word of a person it is a new card, for the one before it may have had its time."""
    return f" {said.at.isoformat()}" if said else ""


def _words(text: str) -> str:
    return " ".join(plain(text).split())


def _says(what: str, *texts: str) -> bool:
    return any(re.search(what, _words(text)) for text in texts)


def _fitting(lunch: list[list[str]], more: list[list[str]], room: int) -> list[str]:
    """All of it. If that is too much, then rather no lunch, or as many as fit and how many more there are."""
    ways = [[*lunch[:end], *more] for end in range(len(lunch), -1, -1)]
    for things in ways:
        if sum(map(len, things)) <= room:
            return [line for lines in things for line in lines]
    rows = list[str]()
    for number, lines in enumerate(more):
        if len(rows) + len(lines) > room - 1:  # the last line says how many more there are
            return [*rows, f"+{len(more) - number} MORE"]
        rows += lines
    return rows


def _lines(colour: str, what: str, text: str) -> list[str]:
    """Long words go on in a second line."""
    left = f" {what} " if what else " "
    first, *more = in_two(f" {left}", text)  # the first place is for the colour
    return _rows(colour, left, [first[len(left) + 1 :], *(line.strip() for line in more)])


def _rows(colour: str, left: str, lines: list[str]) -> list[str]:
    """The colour, what it is, and the words at the right edge."""
    first, *more = (line.upper() for line in lines)
    return [colour + left.upper() + first.rjust(COLUMNS - len(left) - 1), *(colour + line.rjust(COLUMNS - 1) for line in more)]


def _flag(note: str) -> list[str]:
    """Something that nobody may miss. The words are more important than the colour."""
    line, *more = two_lines(note)
    side = (COLUMNS - len(line) - 2) // 2
    return [line, *more] if more or side < 1 else [f"{'o' * side} {line} {'o' * (COLUMNS - len(line) - 2 - side)}"]


def _ends(left: str, right: str) -> str:
    return left + right.rjust(COLUMNS - len(left))
