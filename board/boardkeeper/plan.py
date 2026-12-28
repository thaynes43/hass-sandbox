"""From one file with what a house wants to the sources of its board. ``example.toml`` has all there is, with made-up names."""

from __future__ import annotations

import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import time, timedelta
from functools import partial
from typing import Any
from zoneinfo import ZoneInfo

from boardkeeper.ai.stock import Stock, Topic
from boardkeeper.ai.studio import MESSAGE, PICTURE, Studio
from boardkeeper.card import Setting, Source
from boardkeeper.home_assistant import HomeAssistant
from boardkeeper.house import House
from boardkeeper.keeper import Hours, minute
from boardkeeper.sources.birthday import Birthday
from boardkeeper.sources.calendar import Agenda, Reminder, Today
from boardkeeper.sources.clock import Clock
from boardkeeper.sources.drawings import Drawings
from boardkeeper.sources.quote import Quote
from boardkeeper.sources.riddle import Riddle
from boardkeeper.sources.school import WORDS as DEPARTURES
from boardkeeper.sources.school import Departure, School
from boardkeeper.sources.shelf import Shelf
from boardkeeper.sources.sleeps import WORDS, Sleeps
from boardkeeper.sources.weather import TIMES, Weather
from boardkeeper.store import Store

#: What a calendar can give, and an agenda and the sleeps, which have settings of their own, and reminders, which are of all calendars together.
_OF_A_CALENDAR = {"today": Today, "birthday": Birthday}
#: Under this name the store has what an AI made last, for each kind.
_PIECE = "ai piece "


@dataclass(frozen=True)
class Calendar:
    key: str
    entity: str
    name: str
    #: Of agenda, today, reminder, birthday and sleeps, those that this calendar gives.
    gives: tuple[str, ...]
    #: So many days ahead its agenda looks.
    days: float = 7
    #: What is worth counting the sleeps to, by a word or two of its title.
    count_to: tuple[str, ...] = WORDS


@dataclass(frozen=True)
class Making:
    """What an AI makes by itself. The key for it is not in here, and without one it makes nothing."""

    address: str
    #: What it is about. If there is nothing, the AI may choose.
    messages: tuple[Topic, ...] = ()
    pictures: tuple[Topic, ...] = ()
    #: Names of values of the house and their entities, for messages that are about them.
    values: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Plan:
    zone: ZoneInfo
    quiet: Hours | None
    #: Of Home Assistant: its address, and the entities. Of these only the weather has to be there.
    address: str
    weather: str
    school: str = ""
    menus: str = ""
    #: The schools of this house, by their names in the menus.
    schools: tuple[str, ...] = ()
    old: str = ""
    old_library: str = ""
    #: When somebody looks for the weather, from and to.
    weather_times: tuple[tuple[time, time], ...] = TIMES
    calendars: tuple[Calendar, ...] = ()
    #: When somebody leaves for school, and what else the school card needs.
    lessons: Mapping[str, Any] | None = None
    ai: Making | None = None
    fun: tuple[str, ...] = ()
    settings: Mapping[str, Setting] = field(default_factory=dict)

    def reader(self, token: str) -> HomeAssistant:
        calendars = {one.key: one.entity for one in self.calendars}
        return HomeAssistant(self.address, token, self.weather, calendars, self.school, self.menus, self.schools, self.ai.values if self.ai else {})

    def sources(self, house: House, store: Store, studio: Studio) -> list[Source]:
        found: list[Source] = [Clock(), Weather(house, self.weather_times), Quote(), Riddle(), Drawings(), Shelf("messages", "Messages", store.shelf, returns=0)]
        for one in self.calendars:
            found += [Agenda(house, one.key, one.name, timedelta(days=one.days))] if "agenda" in one.gives else []
            found += [_OF_A_CALENDAR[what](house, one.key, one.name) for what in one.gives if what in _OF_A_CALENDAR]
            found += [Sleeps(house, one.key, one.count_to, f"{one.name}: sleeps")] if "sleeps" in one.gives else []
        if told := [one.key for one in self.calendars if "reminder" in one.gives]:
            found.append(Reminder(house, *told))
        if self.lessons:
            found.append(School(house, **self.lessons))
        if self.ai:
            for kind, name, topics in ((MESSAGE, "AI messages", self.ai.messages), (PICTURE, "AI pictures", self.ai.pictures)):
                found.append(Stock(studio, kind, house, name, topics, partial(store.tell, _PIECE + kind.name), store.fact(_PIECE + kind.name)))
        if unknown := {*self.fun, *self.settings} - {source.key for source in found}:
            raise ValueError(f"nothing on this board is called {', '.join(sorted(unknown))}")
        return found


def read(text: str) -> Plan:
    """A name that nobody knows is an error, because it is most likely a slip."""
    told = tomllib.loads(text)
    home, making = told.pop("home_assistant"), told.pop("ai", None)
    lessons = _lessons(told.pop("school")) if "school" in told else None
    ours = dict.fromkeys(school for one in (lessons or {}).get("departures", ()) for school in one.lunch.values())
    plan = Plan(
        ZoneInfo(told.pop("zone")), _hours(told.pop("quiet", None)), home.pop("address"), home.pop("weather"), home.pop("school", ""),
        home.pop("menus", ""), tuple(home.pop("schools", ours)), home.pop("old", ""), home.pop("old_library", ""),
        tuple(map(_from_to, told.pop("weather_times", TIMES))), tuple(_calendar(key, one) for key, one in told.pop("calendars", {}).items()), lessons, making and _making(making),
        tuple(told.pop("fun", ())), {key: _setting(one) for key, one in told.pop("settings", {}).items()})  # fmt: skip
    if told or home:
        raise ValueError(f"nobody knows {', '.join(sorted({*told, *home}))}")
    if plan.lessons and plan.lessons["calendar"] not in {one.key for one in plan.calendars}:
        raise ValueError("the school card needs one of the calendars")
    return plan


def _calendar(key: str, told: Mapping[str, Any]) -> Calendar:
    one = Calendar(key, told["entity"], told["name"], tuple(told["gives"]), told.get("days", 7), tuple(told.get("count_to", WORDS)))
    if unknown := {*one.gives} - {*_OF_A_CALENDAR, "agenda", "sleeps", "reminder"} | told.keys() - {"entity", "name", "gives", "days", "count_to"}:
        raise ValueError(f"a calendar has no {', '.join(sorted(unknown))}")
    if not one.days > 0 or not all(any(map(str.isalnum, word)) for word in one.count_to):
        raise ValueError("an agenda looks some days ahead, and one counts to something")
    return one


def _lessons(told: Mapping[str, Any]) -> dict[str, Any]:
    """All go together at one time, or there is a list of those who go one after the other. Then each has an own time and lunch."""
    several = "departures" in told
    if unknown := told.keys() - {"calendar", "home", "before", *(["departures"] if several else ["leave", "lunch", "early"])}:
        raise ValueError(f"the school card has no {', '.join(sorted(unknown))}{' beside its departures' if several else ''}")
    departures = [*map(_departure, told["departures"])] if several else [Departure(minute(told["leave"]), lunch=told.get("lunch", {}), early=_early(told))]
    if not departures or min(len({one.name for one in departures}), len({one.at for one in departures})) < len(departures):
        raise ValueError("each departure has a name and a time of its own. Those who leave together are one")
    before = {"before": timedelta(minutes=told["before"])} if "before" in told else {}
    return {"calendar": told["calendar"], "departures": tuple(departures)} | ({"home": minute(told["home"])} if "home" in told else {}) | before


def _early(told: Mapping[str, Any]) -> time | None:
    """Read now, because the first early release may be months away."""
    return minute(told["early"]) if "early" in told else None


def _departure(told: Mapping[str, Any]) -> Departure:
    if unknown := told.keys() - {"name", *DEPARTURES, "lunch", "building", "early"}:
        raise ValueError(f"a departure has no {', '.join(sorted(unknown))}")
    words, building = [word for word in DEPARTURES if word in told], told.get("building", ())
    if len(words) != 1:
        raise ValueError(f"a departure has one time, which is {' or '.join(DEPARTURES)}")
    lunch = {"Lunch": told["lunch"]} if "lunch" in told else {}
    one = Departure(minute(told[words[0]]), told.get("name", ""), words[0], lunch, (building,) if isinstance(building, str) else tuple(building), _early(told))
    if not one.fits:
        raise ValueError("the name of a departure has some letters, and there is a place for its time beside it")
    return one


def _making(told: Mapping[str, Any]) -> Making:
    about, values = told.get("about", {}), told.get("values", {})
    if unknown := told.keys() - {"address", "messages", "pictures", "about", "values"} | {name for names in about.values() for name in names} - values.keys():
        raise ValueError(f"the AI has no {', '.join(sorted(unknown))}")
    messages = *map(Topic, told.get("messages", ())), *(Topic(text, tuple(names)) for text, names in about.items())
    return Making(told["address"], messages, tuple(map(Topic, told.get("pictures", ()))), values)


def _setting(told: Mapping[str, Any]) -> Setting:
    if unknown := told.keys() - {"on", "minutes", "rest", "hours"}:
        raise ValueError(f"a setting has no {', '.join(sorted(unknown))}")
    return Setting(told.get("on", True), told.get("minutes"), timedelta(minutes=told.get("rest", 0)), _hours(told.get("hours")))


def _from_to(told: Sequence[time]) -> tuple[time, time]:
    start, end = map(minute, told)
    if start >= end:
        raise ValueError("the weather has its time from and to, on one day")
    return start, end


def _hours(told: Sequence[time] | None) -> Hours | None:
    if told is None:
        return None
    start, end = map(minute, told)
    return start, end
