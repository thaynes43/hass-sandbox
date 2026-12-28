"""A made-up day of a made-up family. Nothing in here is real, and none of it is content for a real board."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from boardkeeper.card import Card, Level, Setting, Source
from boardkeeper.core import State, send, surprise
from boardkeeper.flaps import Cells, words
from boardkeeper.house import Event, House, Menu, SchoolDay, Weather
from boardkeeper.sources.birthday import Birthday
from boardkeeper.sources.calendar import Agenda, Reminder, Today
from boardkeeper.sources.clock import Clock
from boardkeeper.sources.drawings import Drawings
from boardkeeper.sources.quote import Quote
from boardkeeper.sources.riddle import Riddle
from boardkeeper.sources.school import Departure, School
from boardkeeper.sources.shelf import Shelf, Thing
from boardkeeper.sources.sleeps import Sleeps
from boardkeeper.sources.weather import Weather as WeatherSource

ZONE = ZoneInfo("America/New_York")
SLEEP = (time(22), time(6))

_MESSAGES = {
    "Be kind": words("Be kind"), "You are my sunshine": words("You are\nmy sunshine", "y"), "Have a great day": words("Have a\ngreat day!", "g"),
    "Somebody loves you": words("Somebody\nloves you", "v"),
}  # fmt: skip


def _things(shelf: Mapping[str, Cells]) -> list[Thing]:
    return [Thing(title, title, cells) for title, cells in shelf.items()]


def house(day: date) -> House:
    """Three calendars for the week. The weather comes with the hours."""

    def event(title: str, days: int, start: int = 0, minute: int = 0, long: float = 1) -> Event:
        begin = datetime.combine(day + timedelta(days=days), time(start, minute), ZONE)
        return Event(title, begin, begin + timedelta(hours=long if start else 24), all_day=not start)

    return House(calendars={
        "family": (event("Chess club", 0, 16), event("Library books", 1, 8), event("Piano", 1, 15, 30), event("Swimming", 3, 10),
                   event("Robo’s 7th birthday", 0), event("Dentist", 4, 9, 15), event("Grandpa’s birthday", 5), event("Trip to the zoo!", 2, 9)),
        "chores": (event("Water the plants", 0, 18),),
    }, school={
        day: SchoolDay(True), day + timedelta(days=1): SchoolDay(True, "Early Release - Teachers' day"),
    }, menus={
        "Hillside": {day: Menu(("Star puffs, Moon ring", "Rainbow salad"))}, "Lakeside": {day: Menu(("Rocket rings, Leaves",))},
    })  # fmt: skip


def weather(at: datetime) -> Weather:
    warm = 38 + max(0, 9 - abs(at.hour - 15)) * 2
    rain = at.replace(hour=14, minute=0, second=0)
    if at >= rain:
        return Weather("Rainy", warm, 57, 38, 85, 18, at, "Rainy")
    return Weather("Partly cloudy", warm, 57, 38, 60, 9, at, "Rainy", (rain, "Rainy"))


def sources(house: House) -> list[Source]:
    return [
        Clock(),
        Quote(),
        WeatherSource(house),
        Agenda(house, "family", "Family"),
        Birthday(house, "family", "Family"),
        Today(house, "family", "Family"),
        Agenda(house, "chores", "Chores"),
        Reminder(house, "family", "chores"),
        Drawings(),
        Shelf("messages", "Messages", lambda: _things(_MESSAGES), returns=0),
        Riddle(),
        School(house, "family", [Departure(time(7, 40), "Robo", lunch={"Lunch": "Hillside"}), Departure(time(8, 20), "Noodle", "bus", {"Lunch": "Lakeside"})]),
        Sleeps(house, "family"),
    ]


SETTINGS = {
    "agenda family": Setting(rest=timedelta(hours=3), hours=(time(9), time(21))),
    "agenda chores": Setting(rest=timedelta(hours=6), hours=(time(9), time(17))),
    "drawings": Setting(rest=timedelta(hours=2)),
    "messages": Setting(rest=timedelta(hours=2)),
    "sleeps family": Setting(rest=timedelta(hours=3), hours=(time(12), time(20))),
    "riddle": Setting(rest=timedelta(hours=3), hours=(time(15, 30), time(20))),
}

#: What a surprise may come from.
FUN = ("riddle", "drawings", "messages")

#: What a person does, and at what time.
Act = tuple[datetime, str, Callable[[State], State]]


def acts(day: date, sources: Sequence[Source]) -> list[Act]:
    def at(hour: int, minute: int) -> datetime:
        return datetime(day.year, day.month, day.day, hour, minute, tzinfo=ZONE)

    def card(key: str, text: str, minutes: float | None, frame: str = "") -> Card:
        return Card(key, "person", " ".join(text.split()), "", words(text, frame), Level.PERSON, at(23, 59) + timedelta(hours=8), minutes)

    movie = card("movie", "Movie night\nat 8!", 45, "y")
    dinner = card("dinner", "Dinner\nat 6:00", 20)
    fun = [source for source in sources if source.key in FUN]
    return [
        (at(15, 27), "Somebody sends “Welcome home”", lambda state: send(state, card("home", "Welcome home!\nSnack is on\nthe table", 30, "b"))),
        (at(17, 40), "Somebody sends “Dinner”", lambda state: send(state, dinner)),
        (at(17, 45), "Somebody lets “Movie night” wait its turn", lambda state: send(state, movie, wait=True)),
        (at(19, 10), "A child taps “Surprise”", lambda state: surprise(state, at(19, 10), fun)),
        (at(23, 30), "Somebody sends “Good night” and lets it stay", lambda state: send(state, card("night", "Good night", None))),
    ]
