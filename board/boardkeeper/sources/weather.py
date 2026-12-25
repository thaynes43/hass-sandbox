"""The weather, at the times when somebody looks for it."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, time, timedelta

from boardkeeper.card import Card, Level, Seen
from boardkeeper.flaps import COLUMNS, Cells, picture
from boardkeeper.house import House

_SKY = {
    "SUNNY": "y", "CLEAR": "y", "PARTLY CLOUDY": "y", "CLOUDY": "w", "FOGGY": "w", "WINDY": "g", "RAINY": "b", "HEAVY RAIN": "b", "SNOWY": "w",
    "SNOW AND RAIN": "w", "HAIL": "w", "THUNDERSTORM": "v", "SEVERE WEATHER": "r",
}  # fmt: skip


#: Before anybody leaves the house, and when they are back. Its minutes are few, so that the last ones before leaving belong to
#: what one needs then.
TIMES = ((time(7, 10), time(9)), (time(15), time(16, 30)))


class Weather:
    key, name = "weather", "Weather"

    def __init__(self, house: House, times: Sequence[tuple[time, time]] = TIMES, minutes: float = 20) -> None:
        self.house, self.times, self.minutes = house, times, minutes

    def offer(self, now: datetime, seen: Seen) -> Card | None:
        for start, end in self.times:
            if start <= now.time() < end and (cells := self._face()):
                key = f"{self.key} {now:%Y-%m-%d} {start:%H:%M}"
                until = datetime.combine(now.date(), end, now.tzinfo)
                return Card(key, self.key, self.name, f"From {start:%I:%M %p}".replace(" 0", " "), cells, Level.ITS_TIME, until, self.minutes)
        return None

    def draw(self, card: Card, now: datetime, hung: timedelta) -> Cells | None:
        return self._face()

    def _face(self) -> Cells | None:
        weather = self.house.weather
        if weather is None:
            return None
        sky = weather.sky.upper()
        band = _SKY.get(sky, "o") * COLUMNS
        air = [f"WIND {_wind(weather.wind)}" if weather.wind is not None else "", f"HUMID {weather.humidity}%" if weather.humidity is not None else ""]
        lines = [sky, _degrees("NOW", weather.now), f"{_degrees('HI', weather.high)}  {_degrees('LO', weather.low)}", "  ".join(air)]
        return picture([band, *(line.strip().center(COLUMNS) for line in lines), band])


def _degrees(name: str, value: int | None) -> str:
    if value is None:
        return ""
    return f"{name} {'b' if value <= 40 else 'y' if value <= 60 else 'o' if value <= 80 else 'r'}{value}°"


def _wind(miles: float) -> str:
    return "w" if miles <= 7 else "yy" if miles <= 15 else "ooo" if miles <= 25 else "rrrr"
