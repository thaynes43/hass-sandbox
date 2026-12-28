"""What the sources know of the house. Something else fills it in; a source only reads."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta


@dataclass(frozen=True)
class Event:
    title: str
    #: With their time zone. An all-day event goes from midnight to midnight.
    start: datetime
    end: datetime
    all_day: bool = False


#: Nobody wants to be surprised by these.
WET = {
    "Rainy": "Rain", "Heavy rain": "Heavy rain", "Thunderstorm": "Thunderstorm", "Snowy": "Snow", "Snow and rain": "Snow, rain", "Hail": "Hail",
}  # fmt: skip


@dataclass(frozen=True)
class Weather:
    #: One word or two, for people.
    sky: str
    now: int | None
    high: int | None
    low: int | None
    humidity: int | None
    wind: float | None
    #: When somebody measured or asked for it.
    at: datetime
    #: What the day will bring, in the same words as *sky*.
    today: str = ""
    #: The next hour of this day that is wet, and in which way, if somebody knows it by the hour.
    wet: tuple[datetime, str] | None = None
    #: Somebody knows each hour until midnight. If *wet* is not there, nothing wet comes today.
    by_hour: bool = False

    def brings(self, now: datetime, until: time = time.max) -> str:
        """What is wet now or later today, or nothing. If nobody knows the hours, what the day brings may also have been there already."""
        if self.sky in WET:
            return self.sky
        if self.wet and now < self.wet[0]:
            return self.wet[1] if self.wet[0].time() < until else ""
        return self.today if self.today in WET and not self.by_hour else ""


@dataclass(frozen=True)
class SchoolDay:
    """What the calendar of the school says about a day."""

    is_open: bool
    #: Its own words, such as "Early release" or "Founders Day - No School".
    note: str = ""


@dataclass(frozen=True)
class NoSchool:
    """Somebody said that there is no school today, or took it back. Nobody else can know of snow in the early morning."""

    #: In the time of the house. It is about this day and no other.
    at: datetime
    on: bool = True


@dataclass(frozen=True)
class Menu:
    """What the kitchen of a school has on a day, in its own words."""

    #: The first one is the main dish.
    choices: tuple[str, ...]
    notice: str = ""


class Unread(Exception):
    """Nobody has read it since the start, so nobody knows whether a card about it is still true."""


@dataclass
class House:
    """Nothing is known at first, and every source must live with that."""

    weather: Weather | None = None
    calendars: Mapping[str, tuple[Event, ...]] = field(default_factory=dict)
    #: The days that the calendar of the school knows. Of all others nobody knows whether there is school.
    school: Mapping[date, SchoolDay] = field(default_factory=dict)
    #: The menus of the schools of this house, under the name of each.
    menus: Mapping[str, Mapping[date, Menu]] = field(default_factory=dict)
    #: Single values under their names, with their unit, such as "Water": "71 °F". One that nobody knows now is not there.
    values: Mapping[str, str] = field(default_factory=dict)
    #: What somebody will read and has not read yet: "weather", "school", "menus" and the names of the calendars.
    unread: frozenset[str] = frozenset()
    #: What a person said last about school. It is about that day only.
    no_school: NoSchool | None = None

    def needs(self, *names: str) -> None:
        """An error if one of these was not read yet. After a new start a card about it then waits, and is not over for good."""
        if missing := self.unread.intersection(names):
            raise Unread(", ".join(sorted(missing)))

    def forget(self, now: datetime) -> None:
        """Before every step: weather of two hours ago is no weather. A source does not judge it, because it is also asked about later."""
        if self.weather and now - self.weather.at >= timedelta(hours=2):
            self.weather = None
