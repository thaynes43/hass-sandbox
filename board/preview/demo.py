"""A made-up day of a made-up family. Nothing in here is real, and none of it is content for a real board."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from boardkeeper.card import Card, Level, Seen, Setting, Source
from boardkeeper.core import State, send, show
from boardkeeper.flaps import COLUMNS, Cells, picture, words
from boardkeeper.sources.clock import Clock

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


def _weather(now: datetime, hung: timedelta) -> Cells:
    hours = [(now + timedelta(hours=ahead)).hour for ahead in range(1, 5)]
    degrees = [38 + max(0, 9 - abs(hour - 15)) * 2 for hour in hours]
    times = "".join(f"{hour % 12 or 12}{'AM' if hour < 12 else 'PM'}".rjust(5) for hour in hours)
    return picture([
        "bbbbbbbbbbbbbbbbbbbbbb",
        f" NOW  {degrees[0] - 2}°  SOME SUN".ljust(COLUMNS),
        "." * COLUMNS,
        f" {times}".ljust(COLUMNS),
        f" {''.join(f'{one}°'.rjust(5) for one in degrees)}".ljust(COLUMNS),
        "yyyyyywwwwyyyyyyyyyyyy",
    ])  # fmt: skip


def _bus(now: datetime, hung: timedelta) -> Cells | None:
    left = _minutes_to(now, time(7, 50))
    return words(f"School bus in\n{left} min\n\nLibrary book!" if left > 1 else "Go go go!\nThe bus is here") if left >= 0 else None


def _riddle(now: datetime, hung: timedelta) -> Cells:
    question = "What has hands\nbut cannot clap?\n\n"
    return words(question + ("A clock!" if hung >= timedelta(minutes=10) else "Guess..."), frame="v")


def _chess(now: datetime, hung: timedelta) -> Cells | None:
    left = _minutes_to(now, time(16))
    return words(f"Chess club\nat 4:00 PM\n\nin {left} min", frame="o") if left > 0 else None


def _rainbow(now: datetime, hung: timedelta) -> Cells:
    return picture([
        "bbbbbbrrrrrrrrrrbbbbbb",
        "bbbbrroooooooooorrbbbb",
        "bbbroooyyyyyyyyooorbbb",
        "bbrooyyyggggggyyyoorbb",
        "bwwwoyyggbbbbggyyowwwb",
        "wwwwwyggbbbbbbggywwwww",
    ])  # fmt: skip


def _heart(now: datetime, hung: timedelta) -> Cells:
    return picture([
        ".....rrrr....rrrr.....",
        "...rrrrrrrrrrrrrrrr...",
        "...rrrrrrrrrrrrrrrr...",
        ".....rrrrrrrrrrrr.....",
        "........rrrrrr........",
        "..........rr..........",
    ])  # fmt: skip


def _boat(now: datetime, hung: timedelta) -> Cells:
    return picture([
        "bbbbbbbbbbwbbbbbbbyybb",
        "bbbbbbbbbbwwbbbbbbyybb",
        "bbbbbbbbbbwwwwbbbbbbbb",
        "bbbbbbbbbbwwwwwwbbbbbb",
        "bbbbbbrrrrrrrrrrrrbbbb",
        "vvvvvvvrrrrrrrrrrvvvvv",
    ])  # fmt: skip


def _minutes_to(now: datetime, then: time) -> int:
    seconds = (datetime.combine(now.date(), then, now.tzinfo) - now).total_seconds()
    return -int(-seconds // 60)


def _said(text: str, frame: str = "") -> Drawing:
    return lambda now, hung: words(text, frame)


def sources() -> list[Source]:
    turn, its_time, reminder = Level.TURN, Level.ITS_TIME, Level.REMINDER
    return [
        Clock(),
        MadeUp("weather", "Weather", "Every morning", its_time, time(6, 45), time(9), 40, _weather),
        MadeUp("bus", "School bus", "Before school", its_time, time(7, 25), time(7, 55), 30, _bus),
        MadeUp("quote", "Quote of the day", "One a day", turn, time(9), time(22), 40, _said("Many hands\nmake light work")),
        MadeUp("rainbow", "Rainbow", "A picture", turn, time(10), time(22), 45, _rainbow),
        MadeUp("boat", "Sailing boat", "A picture", turn, time(11, 15), time(22), 45, _boat),
        MadeUp("heart", "Heart", "A picture", turn, time(13), time(22), 45, _heart),
        MadeUp("sleeps", "Sleeps", "From the calendar", turn, time(14), time(20), 30, _said("5 sleeps\nuntil the zoo", "g")),
        MadeUp("riddle", "Riddle", "The answer comes later", turn, time(16), time(20), 15, _riddle),
        MadeUp("chess", "Chess club", "Starts at 4:00 PM", reminder, time(15, 30), time(16), 5, _chess),
        MadeUp("tomorrow", "Tomorrow", "Every evening", its_time, time(19), time(22), 30, _said("Tomorrow\n\n8:00 swimming bag\n3:30 piano")),
    ]


SETTINGS = {"quote": Setting(rest=timedelta(hours=3))}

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
