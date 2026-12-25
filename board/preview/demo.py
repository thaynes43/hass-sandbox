"""A made-up day of a made-up family. Nothing in here is real, and none of it is content for a real board."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from boardkeeper.card import Card, Level, Seen, Setting, Source
from boardkeeper.core import State, send, show
from boardkeeper.flaps import Cells, picture, words
from boardkeeper.house import Event, House, Weather
from boardkeeper.sources.calendar import Agenda, Reminder, Today
from boardkeeper.sources.clock import Clock
from boardkeeper.sources.shelf import Shelf, Thing
from boardkeeper.sources.weather import Weather as WeatherSource

ZONE = ZoneInfo("America/New_York")
SLEEP = (time(1), time(6, 45))

#: The flaps at a moment, for a card that has hung for so long.
Drawing = Callable[[datetime, timedelta], Cells | None]


@dataclass(frozen=True)
class MadeUp:
    """One card a day, between two times of the day."""

    key: str
    name: str
    about: str
    level: Level
    start: time
    end: time
    minutes: float
    drawing: Drawing

    def offer(self, now: datetime, seen: Seen) -> Card | None:
        if not self.start <= now.time() < self.end:
            return None
        cells = self.drawing(now, timedelta(0))
        if cells is None:
            return None
        until = datetime.combine(now.date(), self.end, now.tzinfo)
        return Card(f"{self.key} {now.date()}", self.key, self.name, self.about, cells, self.level, until, self.minutes)

    def draw(self, card: Card, now: datetime, hung: timedelta) -> Cells | None:
        return self.drawing(now, hung)


def _bus(now: datetime, hung: timedelta) -> Cells | None:
    left = _minutes_to(now, time(7, 50))
    return words(f"School bus in\n{left} min\n\nLibrary book!" if left > 1 else "Go go go!\nThe bus is here") if left >= 0 else None


def _riddle(now: datetime, hung: timedelta) -> Cells:
    question = "What has hands\nbut cannot clap?\n\n"
    return words(question + ("A clock!" if hung >= timedelta(minutes=10) else "Guess..."), frame="v")


_RAINBOW = picture([
    "bbbbbbrrrrrrrrrrbbbbbb",
    "bbbbrroooooooooorrbbbb",
    "bbbroooyyyyyyyyooorbbb",
    "bbrooyyyggggggyyyoorbb",
    "bwwwoyyggbbbbggyyowwwb",
    "wwwwwyggbbbbbbggywwwww",
])  # fmt: skip
_HEART = picture([
    ".....rrrr....rrrr.....",
    "...rrrrrrrrrrrrrrrr...",
    "...rrrrrrrrrrrrrrrr...",
    ".....rrrrrrrrrrrr.....",
    "........rrrrrr........",
    "..........rr..........",
])  # fmt: skip
_BOAT = picture([
    "bbbbbbbbbbwbbbbbbbyybb",
    "bbbbbbbbbbwwbbbbbbyybb",
    "bbbbbbbbbbwwwwbbbbbbbb",
    "bbbbbbbbbbwwwwwwbbbbbb",
    "bbbbbbrrrrrrrrrrrrbbbb",
    "vvvvvvvrrrrrrrrrrvvvvv",
])  # fmt: skip
_FISH = picture([
    "bbbbbbbbbbbbbbbbbbbbbb",
    "bbbbbboooooooobbbboobb",
    "bbbbowoooooooooobooobb",
    "bbbboooooyyoooooooobbb",
    "bbbbboooooooooobbooobb",
    "ggbbbbbooooobbbbbgoobb",
])  # fmt: skip
_MOON = picture([
    ".....yyyy.......w.....",
    "...yyyy...............",
    "..yyyy.....w.......w..",
    "..yyyy................",
    "...yyyy.........w.....",
    ".....yyyy.............",
])  # fmt: skip


_PICTURES = {"Rainbow": _RAINBOW, "Heart": _HEART, "Sailing boat": _BOAT, "Fish": _FISH, "Moon": _MOON}
_MESSAGES = {
    "Be kind": words("Be kind"), "You are my sunshine": words("You are\nmy sunshine", "y"), "Have a great day": words("Have a\ngreat day!", "g"),
    "Somebody loves you": words("Somebody\nloves you", "v"),
}  # fmt: skip


def _minutes_to(now: datetime, then: time) -> int:
    seconds = (datetime.combine(now.date(), then, now.tzinfo) - now).total_seconds()
    return -int(-seconds // 60)


def _said(text: str, frame: str = "") -> Drawing:
    return lambda now, hung: words(text, frame)


def _things(shelf: Mapping[str, Cells]) -> list[Thing]:
    return [Thing(title, title, cells) for title, cells in shelf.items()]


def house(day: date) -> House:
    """Three calendars for the week. The weather comes with the hours."""

    def event(title: str, days: int, start: int = 0, minute: int = 0, long: float = 1) -> Event:
        begin = datetime.combine(day + timedelta(days=days), time(start, minute), ZONE)
        return Event(title, begin, begin + timedelta(hours=long if start else 24), all_day=not start)

    return House(calendars={
        "family": (event("Chess club", 0, 16), event("Library book", 1, 8), event("Piano", 1, 15, 30), event("Swimming", 2, 10),
                   event("Grandpa’s birthday", 0), event("Dentist", 4, 9, 15), event("Trip to the zoo", 5, 9)),
        "chores": (event("Water the plants", 0, 18),),
    })  # fmt: skip


def weather(at: datetime) -> Weather:
    warm = 38 + max(0, 9 - abs(at.hour - 15)) * 2
    return Weather("Partly cloudy" if at.hour < 12 else "Rainy", warm, 57, 38, 60 if at.hour < 12 else 85, 9 if at.hour < 12 else 18, at)


def sources(house: House) -> list[Source]:
    turn, its_time = Level.TURN, Level.ITS_TIME
    return [
        Clock(),
        WeatherSource(house),
        Agenda(house, "family", "Family"),
        Today(house, "family", "Family"),
        Reminder(house, "family", "Family"),
        Agenda(house, "chores", "Chores"),
        Reminder(house, "chores", "Chores"),
        Shelf("pictures", "Pictures", lambda: _things(_PICTURES)),
        Shelf("messages", "Messages", lambda: _things(_MESSAGES)),
        # Ideas that have no source of their own yet.
        MadeUp("bus", "School bus", "Before school", its_time, time(7, 25), time(7, 55), 30, _bus),
        MadeUp("quote", "Quote of the day", "One a day", turn, time(9), time(22), 40, _said("Many hands\nmake light work")),
        MadeUp("sleeps", "Sleeps", "From the calendar", turn, time(14), time(20), 30, _said("5 sleeps\nuntil the zoo", "g")),
        MadeUp("riddle", "Riddle", "The answer comes later", turn, time(16), time(20), 15, _riddle),
    ]


SETTINGS = {
    "agenda family": Setting(rest=timedelta(hours=3)),
    "agenda chores": Setting(rest=timedelta(hours=6)),
    "pictures": Setting(rest=timedelta(hours=2)),
    "messages": Setting(rest=timedelta(hours=2)),
}

#: What a person does, and at what time.
Act = tuple[datetime, str, Callable[[State], State]]


def acts(day: date) -> list[Act]:
    def at(hour: int, minute: int) -> datetime:
        return datetime(day.year, day.month, day.day, hour, minute, tzinfo=ZONE)

    def card(key: str, text: str, minutes: float | None, frame: str = "") -> Card:
        return Card(key, "person", " ".join(text.split()), "", words(text, frame), Level.PERSON, at(23, 59) + timedelta(hours=8), minutes)

    movie = card("movie", "Movie night\nat 8!", 45, "y")
    dinner = card("dinner", "Dinner\nat 6:00", 20)
    joke = card("joke", "Why did the bicycle\nfall over?\n\nIt was two tired.", 1)
    return [
        (at(15, 27), "Somebody sends “Welcome home”", lambda state: send(state, card("home", "Welcome home!\nSnack is on\nthe table", 30, "b"))),
        (at(17, 40), "Somebody sends “Dinner”", lambda state: send(state, dinner)),
        (at(17, 45), "Somebody lets “Movie night” wait its turn", lambda state: send(state, movie, wait=True)),
        (at(19, 10), "A child taps “Surprise”", lambda state: show(state, joke, 2)),
        (at(23, 30), "Somebody sends “Good night” and lets it stay", lambda state: send(state, card("night", "Good night", None))),
    ]
