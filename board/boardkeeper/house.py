"""What the sources know of the house. Something else fills it in; a source only reads."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta


@dataclass(frozen=True)
class Event:
    title: str
    #: With their time zone. An all-day event goes from midnight to midnight.
    start: datetime
    end: datetime
    all_day: bool = False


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


@dataclass
class House:
    """Nothing is known at first, and every source must live with that."""

    weather: Weather | None = None
    calendars: Mapping[str, tuple[Event, ...]] = field(default_factory=dict)

    def forget(self, now: datetime) -> None:
        """Before every step: weather of two hours ago is no weather. A source does not judge it, because it is also asked about later."""
        if self.weather and now - self.weather.at >= timedelta(hours=2):
            self.weather = None
