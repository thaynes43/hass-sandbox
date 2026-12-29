"""A school day at a glance: in the morning until it is time to leave, and in the evening for tomorrow.

If the children leave one after the other, each has a card with the own name, time and lunch, and it is there until this one leaves.

Whether there is school is what the calendar of the school says. If a menu or the calendar of the family has doubts, the card says
neither when to leave nor that there is no school, but only what is sure. If somebody says that there is no school today, that is so.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta

from boardkeeper.card import Card, Level, Seen
from boardkeeper.flaps import COLUMNS, ROWS, Cells, DoesNotFit, plain, sheet, wrap
from boardkeeper.house import House, Menu, NoSchool, SchoolDay, Unread
from boardkeeper.sources.calendar import clock_time, day_name, in_two, two_lines
from boardkeeper.sources.dish import dish, of_building

EVENING = (time(18, 30), time(20))
#: So long before it is time to leave nothing covers the card that says so, unless a person sends something.
LAST = timedelta(minutes=10)
_WEAR = {
    "SNOWY": "Boots, mittens", "SNOW AND RAIN": "Boots, mittens", "RAINY": "Rain jacket", "HEAVY RAIN": "Rain jacket", "THUNDERSTORM": "Rain jacket",
    "HAIL": "Rain jacket",
}  # fmt: skip
_COLD = 35
#: One of these among the dishes, and nobody is told to leave. A "holiday dinner" is a dish.
_NO_DISH = r"\bNO[ -](?:SCHOOL|CLASS)|\bCLOSED\b|\bBREAK\b|\bRECESS\b|(?:\bNOT|N'T) (?:BE )?IN SESSION\b"
_LATE = r"DELAY|\bLATE (?:START|OPENING|ARRIVAL)|\bOPENS? LATE"
#: The same for what a kitchen writes beside its dishes, and for a whole day in the calendar of the family. It may also be about the morning.
_DOUBT = rf"{_NO_DISH}|{_LATE}" + (
    r"|SCHOOL(?:'?S| IS)? OUT\b|CANCEL|HOLIDAY|VACATION|SNOW DAY|DAY OFF|WORK ?DAY|IN-?SERVICE|(?:REMOTE|VIRTUAL) (?:LEARNING|SCHOOL|DAY)")
#: On a menu a holiday is no doubt if it is only a greeting or a dinner, and nothing else stands there: "Happy Holidays!", "Holiday Dinner".
_GLAD = r"(?:HAPPY|MERRY|JOYFUL|NICE|GREAT|GOOD|SAFE|WONDERFUL)"
_MEAL = r"(?:LUNCH(?:EON)?|MEALS?|DINNERS?|FEAST)"
_FEAST = re.compile(
    r"(?!.*(?:\b(?:NO|NOT|NONE|NEVER|WITHOUT|SKIP)\b|N'T\b|HOLIDAY.*HOLIDAY))(?:"
    rf"(?:(?:WE )?WISH(?:ING)? YOU (?:ALL )?|HAVE )?(?:AN? )?{_GLAD}(?:(?:,| AND| &)? {_GLAD})* HOLIDAYS?(?:,? (?:TO|FROM) (?:ALL|EVERYONE|YOU|YOUR|OUR|THE|US)\b[A-Z' ]*)?"
    r"|ENJOY (?:THE |YOUR )?HOLIDAYS?"
    rf"|(?:(?:[\w']+ ){{0,3}}HOLIDAY {_MEAL}|HOLIDAY ?[:-] (?:[\w']+ )?DINNER)(?: [\w' /]+)?"
    rf"|(?:[\w']+ ){{0,3}}{_MEAL} (?:FOR|BEFORE) (?:THE |OUR )?HOLIDAYS?)")
#: A kitchen that has nothing else than this is closed for certain. A "closed star sandwich" is a dish.
_CLOSED = r"\bNO[ -]SCHOOL|\bCLOSED\W*$|(?:\bNOT|N'T) (?:BE )?IN SESSION\b"
#: The same when it is about one child or one school only. Then the card of this child goes, so it must say this and nothing more: "no school for
#: Robo's friend", "swim school closed" and "no school - canceled" mean something else.
_NONE = r"NO[ -]SCHOOL|(?:SCHOOLS? (?:IS |ARE )?)?CLOSED|SCHOOL (?:IS )?NOT IN SESSION"
_BARE = re.compile(r"(?:NO[ -]SCHOOL(?: DAY)?|SCHOOLS? (?:(?:IS|ARE) )?(?:CLOSED|NOT IN SESSION))(?: TODAY)?[ .!]*")
#: A kitchen that is closed has no lunch. That says nothing about the school.
_KITCHEN = re.compile(r"(?:THE )?(?:KITCHEN|CAFETERIA|LUNCH ?ROOM)(?: IS)? CLOSED(?: TODAY)?[ .!]*|NO SCHOOL (?:LUNCH|BREAKFAST|MEAL)(?:E?S)?(?: TODAY)?[ .!]*")
_NO_SCHOOL = re.compile(r"[\s(:-]*NO[ -]SCHOOLS?\b(?: DAY\b)?[\s):!.-]*")
#: An early release and at most a reason for it. "Early release moved to Friday" is something else, and so is one with a late start.
_EARLY = re.compile(rf"(?:EARLY (?:RELEASE|DISMISSAL)|HALF DAY)(?: DAY)?(?: ?[-:(](?!.*(?:{_LATE}|CANCEL|POSTPONED|MOVED|\b(?:NO|NOT)\b)).*)?[ .!]*")
#: What a school may say about one of several, and nothing more.
_TOLD = rf"{_NONE}|EARLY (?:RELEASE|DISMISSAL)|HALF DAY|(?:(?:\d|ONE|TWO|THREE)[ -]HOURS? )?(?:DELAY(?:ED (?:START|OPENING))?|LATE (?:START|OPENING|ARRIVAL))"
#: With one of these a name may be of those who are not meant. A note without a name of the house is then perhaps for others: "Elmwood only".
_BUT = r"\b(?:ONLY|EXCEPT|BUT|NOT|WITHOUT|OTHER|ELSE)\b"
_OTHERS = r"(?<!STAFF )(?<!TEACHERS )(?<!STUDENTS )\bONLY\b|\bEXCEPT\b"


#: What happens at this time, and why the card is there until then. The word must be true: a bus comes at its time, and one has to leave before.
WORDS = {"leave": "Until it is time to leave", "bus": "Until the bus comes"}
#: The first of them has the first colour. The other colours of the card mean something else, and red is for what is wrong.
_COLOURS = "vw"


@dataclass(frozen=True)
class Departure:
    """When somebody goes to school, and what the card then has to know."""

    at: time
    #: Whose it is, if they do not all go together. A child has to find it.
    name: str = ""
    word: str = "leave"
    #: The word for each line of food, such as "Lunch", and the school whose menu it is.
    lunch: Mapping[str, str] = field(default_factory=dict)
    #: How the menu writes the building, if it has several: a name, or a letter as in "A/B/C".
    building: tuple[str, ...] = ()
    #: When school ends on a day with an early release, if somebody has said so.
    early: time | None = None

    @property
    def fits(self) -> bool:
        """Whether a line has room for the name and the time."""
        return any(map(str.isalnum, _words(self.name))) and len(f"v {_words(self.name)} {_when(self, True)}") <= COLUMNS


class School:
    key, name = "school", "School day"

    def __init__(self, house: House, calendar: str, departures: Sequence[Departure], home: time = time(16), before: timedelta = timedelta(minutes=30)) -> None:
        #: The first card is there for the time *before* it is time to leave, and each other one from when the one before it has left.
        #: What falls after *home* needs no jacket.
        self.house, self.calendar, self.departures = house, calendar, sorted(departures, key=lambda one: one.at)
        self.home, self.before = home, before

    def offer(self, now: datetime, seen: Seen) -> Card | None:
        today = now.date()
        if EVENING[0] <= now.time() < EVENING[1]:
            day = today + timedelta(days=1)
            if self._all_open(day) is False and self._all_open(today) is False:
                return None  # everybody knows
            return self._card(day, "For tomorrow", datetime.combine(today, EVENING[1], now.tzinfo), now)
        return self._before_school(now)

    def answer(self, now: datetime) -> Card | None:
        """For somebody who has just said whether there is school today: that there is none, or again when it is time to leave."""
        said, midnight = self.said(now.date()), datetime.combine(now.date() + timedelta(days=1), time(), now.tzinfo)
        return self._card(now.date(), "Somebody said so", midnight, now) if said and said.on else self._before_school(now)

    def draw(self, card: Card, now: datetime, hung: timedelta) -> Cells | None:
        day = self.day(card)
        whose = [[one] for one in self.departures if card.key == self._key(day, card.about, one)]
        if not whose and card.key != self._key(day, card.about):
            return None  # there is a new one since somebody said something
        return self._face(day, now, *whose)

    def said(self, day: date) -> NoSchool | None:
        """What somebody said about this day, and on this day."""
        said = self.house.no_school
        return said if said and said.at.date() == day else None

    @staticmethod
    def day(card: Card) -> date:
        """The day that a card of this source is about."""
        return date.fromisoformat(card.key.split()[1])

    def _before_school(self, now: datetime) -> Card | None:
        day, start = now.date(), None
        for one in self.departures:
            leave = datetime.combine(day, one.at, now.tzinfo)
            if (start or leave - self.before) <= now < leave:
                said = self.said(day)
                if (said and said.on) or self._all_open(day) is False:  # that is for all of them, and once is enough
                    return None if start else self._card(day, WORDS["leave"], leave, now, None)
                card = self._card(day, WORDS[one.word], leave, now, None, one)
                return replace(card, due=True, firm=LAST if self._leaves(day, one) else timedelta(0)) if card else None
            start = leave
        return None

    def _leaves(self, day: date, one: Departure) -> bool:
        """Whether the card says when to leave. What the school says in other words may be about the morning."""
        told, said = self.house.school.get(day), self.said(day)
        note = self._note(told, one) if told else ""
        return bool(told and not (said and said.on) and self._open(day, one) and (not note or _EARLY.fullmatch(note)))

    def _key(self, day: date, about: str, one: Departure | None = None) -> str:
        said = self.said(day)  # after each word of a person it is a new card, for the one before it may have had its time
        return " ".join([self.key, str(day), *([one.name] if one and one.name else []), about, *([said.at.isoformat()] if said else [])])

    def _card(self, day: date, about: str, until: datetime, now: datetime, minutes: float | None = 30, one: Departure | None = None) -> Card | None:
        cells = self._face(day, now, [one] if one else None)
        title = f"{self.name}: {one.name}" if one and one.name else self.name
        return Card(self._key(day, about, one), self.key, title, about, cells, Level.ITS_TIME, until, minutes) if cells else None

    # Whether there is school.

    def _all_open(self, day: date) -> bool | None:
        """None if it is not the same for all, or nobody knows it for certain."""
        found = {self._open(day, one) for one in self.departures}
        return found.pop() if len(found) == 1 else None

    def _open(self, day: date, one: Departure) -> bool | None:
        """None if nobody knows it for certain."""
        self.house.needs("school", self.calendar)  # without weather and menus the card says less, and that is still true
        told = self.house.school.get(day)
        if one in self._alone(day):
            return False
        if told is None or self._doubts(day, one) or (not told.is_open and not self._is_for(told, one)):
            return None
        if told.is_open:
            return True
        self.house.needs("menus")
        # A kitchen that cooks, or one that has not said anything yet, and it is not certain that there is no school.
        cooks = any(map(_cooks, [*self._menus(day, one), *self._other_menus(day)]))
        return None if cooks or not self.house.menus.keys() >= {*one.lunch.values()} else False

    def _alone(self, day: date) -> list[Departure]:
        """Those whose school is closed while the others go, and the calendar of the school does not know it: the family names them, or only their
        kitchen says so. If it is so for all, and also if the family names nobody, it is no matter of one school."""
        cooks = [one for one in self.departures if any(map(_cooks, self._menus(day, one)))]
        found = [one for one in self.departures if one.name and (
            any(_only(_NONE, title, [one]) for title in self._titles(day, one))
            or (cooks and one not in cooks and any(_BARE.fullmatch(_words(text)) for menu in self._menus(day, one) for text in (menu.notice, *menu.choices))))]  # fmt: skip
        return found if len(found) < len(self.departures) else []

    def _doubts(self, day: date, one: Departure) -> list[str]:
        """The calendar of the school does not say that there is none, and somebody else does. Also if it is the kitchen of another one."""
        told = self.house.school.get(day)
        return [*filter(_doubtful, self._titles(day, one)), *self._doubts_of_menus(day)] if told is None or told.is_open else []

    def _doubts_of_menus(self, day: date) -> list[str]:
        alone = self._alone(day)
        menus = [*(menu for each in self.departures if each not in alone for menu in self._menus(day, each)), *self._other_menus(day)]
        return [*(menu.notice for menu in menus if _doubtful(menu.notice) and not _glad(menu.notice)), *(choice for menu in menus for choice in menu.choices if _doubtful(choice, _NO_DISH))]

    def _is_for(self, told: SchoolDay, one: Departure) -> bool | None:
        """Whether a note of the school is for this one. None if it is for some, and nobody can tell for whom."""
        if len(self.departures) < 2:
            return True
        named = [each for each in self.departures if _named(told.note, [each])]
        if not named:
            return None if _says(_OTHERS, told.note) else True
        if _only(_TOLD, told.note, named):
            return one in named
        return None if one not in named or _says(_BUT, told.note) else True

    def _note(self, told: SchoolDay, one: Departure) -> str:
        """What this one has to know of it. Something other than an early release that may be for it is for it."""
        return "" if self._is_for(told, one) is False else _words(told.note)

    def _titles(self, day: date, one: Departure) -> list[str]:
        """What the family has for the whole day, without what names only others."""
        titles = [event.title for event in self.house.calendars.get(self.calendar, ()) if event.all_day and event.start.date() <= day < event.end.date()]
        return [title for title in titles if _named(title, [one]) or not _named(title, self.departures)]

    def _menus(self, day: date, one: Departure) -> list[Menu]:
        """What the kitchens of this one have, and of those with several buildings only what is ours."""
        menus = [self.house.menus.get(school, {}).get(day) for school in one.lunch.values()]
        return [replace(menu, choices=tuple(of_building(menu.choices, one.building))) for menu in menus if menu]

    def _other_menus(self, day: date) -> list[Menu]:
        ours = {school for one in self.departures for school in one.lunch.values()}
        return [menu[day] for school, menu in self.house.menus.items() if day in menu and school not in ours]

    # What the card says.

    def _face(self, day: date, now: datetime, whose: Sequence[Departure] | None = None) -> Cells | None:
        """About one of them, or about all."""
        if (said := self.said(day)) and said.on:
            return self._closed(SchoolDay(False), day, now)
        told, today = self.house.school.get(day), day == now.date()
        if told and self._all_open(day) is False:
            return self._closed(told, day, now)
        go = [one for one in whose or self.departures if self._open(day, one) is not False]
        if not go or (today and not whose):
            return None  # in the morning each has an own card
        is_open = any(self._open(day, one) for one in go)
        some_only = told and not told.is_open and not all(self._is_for(told, one) for one in go)
        note = self._flag(told, go) if told and (is_open or some_only) else ""
        first = go[0]
        mine = first if today and first.name else None
        lunches, events = self._lunches(day, go, by_name=not today), self._events(day, now, mine)
        own = self._events(day, now, mine, others=False)
        if told and told.is_open and not is_open and not all(any(map(_doubtful, self._titles(day, one))) for one in go):
            why = [["THE MENU SAYS:", *two_lines(text.upper())] for text in self._doubts_of_menus(day)[:1]]  # one must see why the time is missing
            events, own = [*why, *events], [*why, *own]
        if not is_open and not lunches and not (told and (events or note)):
            return None
        leaves = all(self._leaves(day, one) for one in go)
        head = [self._whose(mine, leaves) if mine else _ends(f"{day:%A}", _when(first, leaves)).upper() if today else f"Tomorrow is {day:%A}".upper()]
        head += _flag(note) if note else []
        wear = [_lines("o", "Wear", self._wear(now))] if today and self._wear(now) else []
        more, own = [*wear, *events], [*wear, *own]
        kinds = [lunches, self._lunches(day, go, by_name=not today, brief=True)] if first.name else [lunches]
        ways = [[*kind[:end], *more] for end in range(len(lunches), 0, -1) for kind in kinds]
        ways += [[*kind, *own] for kind in kinds] if len(own) < len(more) else []  # rather the own lunch than what another one has today
        if not today and leaves and all(one.name for one in go):  # both with their times, if there is room
            whens = [[self._whose(one, True)] for one in go]
            full = [[line for one, when in zip(go, whens, strict=True) for line in (when, *self._lunches(day, [one], brief=short))] for short in (False, True)]
            ways = [*([*way, *more] for way in full), *ways[:2], [*whens, *more], *ways[2:], [whens[0], *more]]
        rows = _fitting([*ways, more], ROWS - len(head))
        if not rows and not (today and leaves) and not note:
            return None
        rows = rows or ["", "HAVE A GOOD DAY!" if today else ""]
        spare = self._colour(mine) * COLUMNS if mine and not note else ""
        return sheet([*head, *[spare] * (len(head) + len(rows) < ROWS), *rows, *[""] * ROWS][:ROWS])

    def _flag(self, told: SchoolDay, some: Sequence[Departure]) -> str:
        """What the school says about these: in its own words, if it is not the same for all of them."""
        whole, theirs = _words(told.note), {self._is_for(told, one) for one in some}
        if theirs == {False} and told.is_open:
            return ""
        if theirs != {True} or not _EARLY.fullmatch(whole) or any(map(str.isdigit, whole)):  # with a number it may say when, and then it knows better
            return whole
        ends = {one.early for one in some}
        end = ends.pop() if len(ends) == 1 else None
        return f"OUT EARLY AT {_short(end)}" if end else "EARLY RELEASE"

    def _colour(self, one: Departure) -> str:
        return _COLOURS[self.departures.index(one) % len(_COLOURS)]

    def _whose(self, one: Departure, leaves: bool) -> str:
        """A line that a child finds by its colour and the own name."""
        return _ends(f"{self._colour(one)} {_words(one.name)}", _when(one, leaves).upper())

    def _lunches(self, day: date, some: Sequence[Departure], by_name: bool = False, brief: bool = False) -> list[list[str]]:
        """What the kitchens of these cook. *brief* is in one line each, if there is a dish that fits there."""
        # Without the calendar of the school the kitchen is still right about its lunch, if nobody has doubts.
        cook = [one for one in some if self._open(day, one) or (self.house.school.get(day) is None and not self._doubts(day, one))]
        found = [self._food(one.name if by_name and one.name else word, school, day, one.building, brief) for one in cook for word, school in one.lunch.items()]
        return [lines for lines in found if lines]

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
            while self._all_open(back) is False or (back.weekday() > 4 and back not in self.house.school):
                back += timedelta(days=1)
            return back if self._all_open(back) else None
        except Unread:  # what somebody said is true all the same
            return None

    def _food(self, word: str, school: str, day: date, building: Collection[str], brief: bool) -> list[str]:
        menu = self.house.menus.get(school, {}).get(day)
        rooms = [0, COLUMNS - 2] if brief else [COLUMNS - 2]
        lines = next((lines for room in rooms if menu and (lines := dish(menu.choices, COLUMNS - len(word) - 3, room, building))), [])
        return _rows("g", f" {word} ", lines) if lines else []

    def _wear(self, now: datetime) -> str:
        weather = self.house.weather
        if weather is None:
            return ""
        what = weather.brings(now, self.home)
        if not what and not weather.wet and "Snow" in weather.today:
            what = weather.today  # it fell in the night, and it still lies there
        return _WEAR.get(what.upper(), "Hat, gloves" if weather.now is not None and weather.now <= _COLD else "")

    def _events(self, day: date, now: datetime, mine: Departure | None, others: bool = True) -> list[list[str]]:
        """What belongs to the whole day first, because it may have to be packed. If the card is *mine* only, what I have needs no name, and what
        only *others* have may be left out."""
        zone, midnight = now.tzinfo, datetime.combine(day, time(), now.tzinfo)
        events = [event for event in self.house.calendars.get(self.calendar, ())
                  if (event.start <= midnight < event.end if event.all_day else event.start.astimezone(zone).date() == day)]  # fmt: skip
        events.sort(key=lambda event: (not event.all_day, event.start))
        if mine:
            rest = [one for one in self.departures if one != mine]
            events = [event for event in events if others or not _named(event.title, rest) or _named(event.title, [mine])]
            events = [event if _named(event.title, rest) or _doubtful(event.title) else replace(event, title=_own(event.title, mine)) for event in events]
        told = dict.fromkeys(("" if event.all_day else clock_time(event.start.astimezone(zone), short=True), event.title) for event in events)
        return [_whole(title) if not when and _doubtful(title) else _lines("y" if when else "b", when, title) for when, title in told]


def _short(at: time) -> str:
    return clock_time(datetime.combine(date.min, at)).split()[0]


def _when(one: Departure, leaves: bool) -> str:
    return f"{one.word} {_short(one.at)}" if leaves else ""


def _cooks(menu: Menu) -> bool:
    return any(not _says(_CLOSED, choice.split(",")[0]) for choice in menu.choices)


def _names(one: Departure) -> list[str]:
    """What a calendar may call this one. A letter is no name."""
    return [name for name in map(_words, (one.name, *one.lunch.values(), *one.building)) if len(name) > 1]


def _named(title: str, some: Sequence[Departure]) -> bool:
    return _says("|".join(rf"\b{re.escape(name)}\b" for one in some for name in _names(one)) or r"(?!)", title)


def _own(title: str, one: Departure) -> str:
    """ "Robo swimming" is "swimming" on the card of Robo. "Robo and Pickle" and "Robo's birthday" stay."""
    return re.sub(rf"^{re.escape(_words(one.name))}[ :-]+(?!AND\b)(?=\w)", "", _words(title))


def _only(what: str, text: str, some: Sequence[Departure]) -> bool:
    """Whether it says *what* about these, each by a name, and nothing else."""
    names = "|".join(re.escape(name) for one in some for name in _names(one)) or r"(?!)"
    one = rf"(?:{names})(?:'S)?(?: SCHOOL)?(?: (?:IS|ARE))?"
    who = rf"{one}(?:(?:, ?| ?[&/] ?| AND ){one})*(?: ONLY)?"
    before, after = rf"{who}(?: ?[:,-] ?| )(?:{what})(?: DAY)?(?: TODAY)?", rf"(?:{what})(?: DAY)?(?: TODAY)?(?: ?[:,-] ?| )(?:\(|(?:FOR|AT) )?{who}\)?(?: TODAY)?"
    return re.fullmatch(rf"(?:{before}|{after})[ .!]*", _words(text)) is not None


def _glad(notice: str) -> bool:
    """Whether each sentence is a greeting or a dinner for the holidays, and nothing in it is a doubt."""
    text = _words(notice)
    return all(_FEAST.fullmatch(part.strip()) for part in re.split(r"[.!]+", text) if part.strip()) and not _says(_DOUBT, text.replace("HOLIDAY", ""))


def _doubtful(text: str, what: str = _DOUBT) -> bool:
    return _says(what, text) and not _KITCHEN.fullmatch(_words(text))


def _words(text: str) -> str:
    return " ".join(plain(text).split())


def _says(what: str, *texts: str) -> bool:
    return any(re.search(what, _words(text)) for text in texts)


def _fitting(ways: list[list[list[str]]], room: int) -> list[str]:
    """The first of the *ways* that fits. If even the last one is too much, then as many of it as fit and how many more there are."""
    for things in ways:
        if sum(map(len, things)) <= room:
            return [line for lines in things for line in lines]
    rows, more = list[str](), ways[-1]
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


def _whole(text: str) -> list[str]:
    """What casts a doubt, to the last word if that is possible: without its end it may say something else."""
    try:
        lines = wrap(_words(text), COLUMNS - 2)
    except DoesNotFit:
        lines = []
    return _rows("b", "", lines) if len(lines) == 3 else _lines("b", "", text)  # for less there is room anyhow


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
