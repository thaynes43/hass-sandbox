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
from boardkeeper.sources.school import School
from boardkeeper.sources.shelf import Shelf
from boardkeeper.sources.sleeps import Sleeps
from boardkeeper.sources.weather import Weather
from boardkeeper.store import Store

#: What a calendar can give.
_OF_A_CALENDAR = {"agenda": Agenda, "today": Today, "reminder": Reminder, "birthday": Birthday}
#: Under this name the store has what an AI made last, for each kind.
_PIECE = "ai piece "


@dataclass(frozen=True)
class Calendar:
    key: str
    entity: str
    name: str
    #: Of agenda, today, reminder, birthday and sleeps, those that this calendar gives.
    gives: tuple[str, ...]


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
    calendars: tuple[Calendar, ...] = ()
    #: When a school day begins, and what else the school card needs.
    lessons: Mapping[str, Any] | None = None
    ai: Making | None = None
    fun: tuple[str, ...] = ()
    settings: Mapping[str, Setting] = field(default_factory=dict)

    def reader(self, token: str) -> HomeAssistant:
        calendars = {one.key: one.entity for one in self.calendars}
        return HomeAssistant(self.address, token, self.weather, calendars, self.school, self.menus, self.schools, self.ai.values if self.ai else {})

    def sources(self, house: House, store: Store, studio: Studio) -> list[Source]:
        found: list[Source] = [Clock(), Weather(house), Quote(), Riddle(), Drawings(), Shelf("messages", "Messages", store.shelf)]
        for one in self.calendars:
            found += [_OF_A_CALENDAR[what](house, one.key, one.name) for what in one.gives if what != "sleeps"]
            found += [Sleeps(house, one.key)] if "sleeps" in one.gives else []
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
    home, lessons, making = told.pop("home_assistant"), told.pop("school", None), told.pop("ai", None)
    plan = Plan(
        ZoneInfo(told.pop("zone")), _hours(told.pop("quiet", None)), home.pop("address"), home.pop("weather"), home.pop("school", ""),
        home.pop("menus", ""), tuple(home.pop("schools", (lessons or {}).get("lunch", {}).values())), home.pop("old", ""), home.pop("old_library", ""),
        tuple(_calendar(key, one) for key, one in told.pop("calendars", {}).items()), lessons and _lessons(lessons), making and _making(making),
        tuple(told.pop("fun", ())), {key: _setting(one) for key, one in told.pop("settings", {}).items()})  # fmt: skip
    if told or home:
        raise ValueError(f"nobody knows {', '.join(sorted({*told, *home}))}")
    if plan.lessons and plan.lessons["calendar"] not in {one.key for one in plan.calendars}:
        raise ValueError("the school card needs one of the calendars")
    return plan


def _calendar(key: str, told: Mapping[str, Any]) -> Calendar:
    one = Calendar(key, told["entity"], told["name"], tuple(told["gives"]))
    if unknown := {*one.gives} - {*_OF_A_CALENDAR, "sleeps"} | told.keys() - {"entity", "name", "gives"}:
        raise ValueError(f"a calendar has no {', '.join(sorted(unknown))}")
    return one


def _lessons(told: Mapping[str, Any]) -> dict[str, Any]:
    if unknown := told.keys() - {"calendar", "leave", "lunch", "early", "home", "before"}:
        raise ValueError(f"the school card has no {', '.join(sorted(unknown))}")
    before = {"before": timedelta(minutes=told["before"])} if "before" in told else {}
    return {"calendar": told["calendar"], "leave": told["leave"], **told, **before}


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


def _hours(told: Sequence[time] | None) -> Hours | None:
    if told is None:
        return None
    start, end = map(minute, told)
    return start, end
