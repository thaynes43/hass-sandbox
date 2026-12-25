"""Reads the weather and the calendars from Home Assistant. It only asks, and it changes nothing there."""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import date, datetime, time, timedelta
from http.client import HTTPException
from typing import Any
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from boardkeeper.house import Event, House, Weather

_SKY = {
    "clear-night": "Clear", "partlycloudy": "Partly cloudy", "pouring": "Heavy rain", "snowy-rainy": "Snow and rain", "fog": "Foggy",
    "lightning": "Thunderstorm", "lightning-rainy": "Thunderstorm", "windy-variant": "Windy", "exceptional": "Severe weather",
}  # fmt: skip
#: The one request that is not a plain question. Home Assistant gives a forecast only as the answer of an action.
_FORECAST = "/api/services/weather/get_forecasts?return_response"
#: No answer, half of one, or one that makes no sense.
_BROKEN = (OSError, HTTPException, ValueError, LookupError, TypeError, AttributeError, ArithmeticError)


class HomeAssistant:
    def __init__(self, address: str, token: str, weather: str, calendars: Mapping[str, str], ahead: timedelta = timedelta(days=8)) -> None:
        #: *calendars* are the names in this program and the entities there.
        self.address, self.token, self.weather, self.calendars, self.ahead = address.rstrip("/"), token, weather, calendars, ahead

    def read(self, house: House, now: datetime) -> list[str]:
        """Brings the house up to date and says what gave no answer. Of that the house keeps what it knew."""
        missing = []
        try:
            house.weather = self._weather(now) or house.weather
        except _BROKEN as error:
            missing.append(f"weather: {type(error).__name__}")
        for name, entity in self.calendars.items():
            try:
                house.calendars = {**house.calendars, name: self._events(entity, now)}
            except _BROKEN as error:
                missing.append(f"{name}: {type(error).__name__}")
        return missing

    def _weather(self, now: datetime) -> Weather | None:
        told = self._ask(f"/api/states/{quote(self.weather)}")
        if told["state"] in ("unavailable", "unknown"):
            return None
        about, sky = told["attributes"], told["state"]
        today: Mapping[str, Any] = {}
        answer = self._ask(_FORECAST, {"entity_id": self.weather, "type": "daily"})["service_response"]
        for day in answer.get(self.weather, {}).get("forecast", []):
            if _date(datetime.fromisoformat(day["datetime"]), now) == now.date():
                today = day
        return Weather(
            _SKY.get(sky, sky.replace("-", " ").capitalize()), _whole(about.get("temperature")), _whole(today.get("temperature")),
            _whole(today.get("templow")), _whole(about.get("humidity")), _number(about.get("wind_speed")), now)  # fmt: skip

    def _events(self, entity: str, now: datetime) -> tuple[Event, ...]:
        midnight = datetime.combine(now.date(), time(), now.tzinfo)
        span = urlencode({"start": midnight.isoformat(), "end": (midnight + self.ahead).isoformat()})
        return tuple(_event(told, now) for told in self._ask(f"/api/calendars/{quote(entity)}?{span}"))

    def _ask(self, path: str, body: Mapping[str, str] | None = None) -> Any:
        headers = {"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"}
        request = Request(self.address + path, None if body is None else json.dumps(body).encode(), headers)
        with urlopen(request, timeout=10) as answer:
            return json.load(answer)


def _event(told: Mapping[str, Any], now: datetime) -> Event:
    all_day = "date" in told["start"]
    return Event(str(told.get("summary") or "Something"), _moment(told["start"], now), _moment(told["end"], now), all_day)


def _moment(told: Mapping[str, str], now: datetime) -> datetime:
    if "date" in told:
        return datetime.combine(date.fromisoformat(told["date"]), time(), now.tzinfo)
    at = datetime.fromisoformat(told["dateTime"])
    return at if at.tzinfo else at.replace(tzinfo=now.tzinfo)  # without a zone it is the time of the house


def _date(at: datetime, now: datetime) -> date:
    """The day of a forecast. Midnight is the date that is written there, in whatever zone, and not the evening before."""
    return at.date() if at.time() == time() else at.astimezone(now.tzinfo).date()


def _number(value: float | str | None) -> float | None:
    return None if value is None else float(value)


def _whole(value: float | str | None) -> int | None:
    return None if value is None else round(float(value))
