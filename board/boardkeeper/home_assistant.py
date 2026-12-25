"""Reads the weather and the calendars from Home Assistant. It only asks, and it changes nothing there."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date, datetime, time, timedelta
from http.client import HTTPException
from typing import Any
from urllib.parse import quote, urlencode

from boardkeeper.house import WET, Event, House, Menu, SchoolDay, Weather
from boardkeeper.web import ask

_SKY = {
    "clear-night": "Clear", "partlycloudy": "Partly cloudy", "pouring": "Heavy rain", "snowy-rainy": "Snow and rain", "fog": "Foggy",
    "lightning": "Thunderstorm", "lightning-rainy": "Thunderstorm", "windy-variant": "Windy", "exceptional": "Severe weather",
}  # fmt: skip
#: The one request that is not a plain question. Home Assistant gives a forecast only as the answer of an action.
_FORECAST = "/api/services/weather/get_forecasts?return_response"
#: What a weather entity says about itself if it has a forecast for each hour.
_BY_HOUR = 2
#: No answer, half of one, or one that makes no sense.
_BROKEN = (OSError, HTTPException, ValueError, LookupError, TypeError, AttributeError, ArithmeticError, RecursionError)


class HomeAssistant:
    def __init__(self, address: str, token: str, weather: str, calendars: Mapping[str, str], school: str = "",
                 menus: str = "", schools: Sequence[str] = (), values: Mapping[str, str] | None = None, ahead: timedelta = timedelta(days=22)) -> None:  # fmt: skip
        #: *calendars* are the names in this program and the entities there. *school* is the entity with the days of the school, and
        #: *menus* the one with the menus. Of these it reads those of the *schools* of this house. *values* are names and entities too.
        self.address, self.token, self.weather, self.calendars = address.rstrip("/"), token, weather, calendars
        self.school, self.menus, self.schools, self.values, self.ahead = school, menus, schools, values or {}, ahead

    def reads(self) -> frozenset[str]:
        """The names of all that it brings to the house."""
        return frozenset({"weather", *(["school"] if self.school else []), *(["menus"] if self.menus else []), *self.calendars})

    def read(self, house: House, now: datetime) -> list[str]:
        """Brings the house up to date and says what gave no answer. Of that the house keeps what it knew. While Home Assistant starts, its
        entities are there before they know anything. That is an answer, but nothing was read."""
        missing = list[str]()
        try:
            if weather := self._weather(now, missing):
                house.weather, house.unread = weather, house.unread - {"weather"}
        except _BROKEN as error:
            missing.append(f"weather: {type(error).__name__}")
        if self.school:
            try:
                if (days := self._school()) is not None:
                    house.school, house.unread = days or house.school, house.unread - {"school"}
            except _BROKEN as error:
                missing.append(f"school: {type(error).__name__}")
        if self.menus:
            try:
                if (menus := self._menus()) is not None:
                    house.menus, house.unread = menus or house.menus, house.unread - {"menus"}
            except _BROKEN as error:
                missing.append(f"menus: {type(error).__name__}")
        values = dict[str, str]()
        for name, entity in self.values.items():
            try:
                if value := self._value(entity):
                    values[name] = value
            except _BROKEN as error:
                missing.append(f"{name}: {type(error).__name__}")
        house.values = values  # an old value is a wrong one
        for name, entity in self.calendars.items():
            try:
                house.calendars = {**house.calendars, name: self._events(entity, now)}
                house.unread -= {name}
            except _BROKEN as error:
                missing.append(f"{name}: {type(error).__name__}")
        return missing

    def about(self, entity: str) -> Mapping[str, Any]:
        """All that an entity says about itself."""
        told: Mapping[str, Any] = self._ask(f"/api/states/{quote(entity)}")["attributes"]
        return told

    def _weather(self, now: datetime, missing: list[str]) -> Weather | None:
        told = self._ask(f"/api/states/{quote(self.weather)}")
        if told["state"] in ("unavailable", "unknown"):
            return None
        about, sky = told["attributes"], told["state"]
        today = next((day for at, day in self._forecast("daily", now) if _date(at, now) == now.date()), {})
        hours = list[tuple[datetime, str]]()
        if about.get("supported_features", 0) & _BY_HOUR:
            try:
                hours = [(at.astimezone(now.tzinfo), _sky(hour.get("condition") or "")) for at, hour in self._forecast("hourly", now)]
            except _BROKEN as error:
                missing.append(f"weather by the hour: {type(error).__name__}")  # what is known of the day is still worth something
        wet = next(((at, sky) for at, sky in hours if now < at and at.date() == now.date() and sky in WET), None)
        return Weather(
            _sky(sky), _whole(about.get("temperature")), _whole(today.get("temperature")), _whole(today.get("templow")),
            _whole(about.get("humidity")), _number(about.get("wind_speed")), now, _sky(today.get("condition") or ""), wet,
            by_hour=any(at.date() > now.date() for at, _ in hours))  # fmt: skip

    def _forecast(self, kind: str, now: datetime) -> list[tuple[datetime, Mapping[str, Any]]]:
        answer = self._ask(_FORECAST, {"entity_id": self.weather, "type": kind})["service_response"]
        parts = answer.get(self.weather, {}).get("forecast", [])
        return [(_time(part["datetime"], now), part) for part in parts]

    def _school(self) -> dict[date, SchoolDay] | None:
        """Two lists of days: those with school and those without. There is more in it, with names, and nobody here needs that."""
        told = self._ask(f"/api/states/{quote(self.school)}")["attributes"]
        if not told.keys() & {"dates", "closures"}:
            return None
        there, closed, notes = (told.get(name) or {} for name in ("dates", "closures", "notes"))
        days = [(day, SchoolDay(True, notes.get(day) or "")) for day in there] + [(day, SchoolDay(False, about or "")) for day, about in closed.items()]
        return {date.fromisoformat(day): about for day, about in days if not (day in there and day in closed)}

    def _menus(self) -> dict[str, dict[date, Menu]] | None:
        """A menu names what one can choose, and what there is every day. Only the choice is worth a line."""
        schools = self._ask(f"/api/states/{quote(self.menus)}")["attributes"].get("schools")
        return None if schools is None else {
            school["name"]: {
                date(day["year"], day["month"], day["day"]): Menu(
                    tuple(item["name"] for item in day["items"] if item.get("role") == "option"), day.get("notice") or "")
                for day in school["days"]
            }
            for school in schools if school["name"] in self.schools
        }  # fmt: skip

    def _value(self, entity: str) -> str:
        told = self._ask(f"/api/states/{quote(entity)}")
        unit = told["attributes"].get("unit_of_measurement") or ""
        return "" if told["state"] in ("unavailable", "unknown", "") else f"{told['state']} {unit}".strip()

    def _events(self, entity: str, now: datetime) -> tuple[Event, ...]:
        midnight = datetime.combine(now.date(), time(), now.tzinfo)
        span = urlencode({"start": midnight.isoformat(), "end": (midnight + self.ahead).isoformat()})
        return tuple(_event(told, now) for told in self._ask(f"/api/calendars/{quote(entity)}?{span}"))

    def _ask(self, path: str, body: Mapping[str, str] | None = None) -> Any:
        return ask(self.address + path, self.token, body, 10)


def _event(told: Mapping[str, Any], now: datetime) -> Event:
    all_day = "date" in told["start"]
    return Event(str(told.get("summary") or "Something"), _moment(told["start"], now), _moment(told["end"], now), all_day)


def _moment(told: Mapping[str, str], now: datetime) -> datetime:
    if "date" in told:
        return datetime.combine(date.fromisoformat(told["date"]), time(), now.tzinfo)
    return _time(told["dateTime"], now)


def _time(text: str, now: datetime) -> datetime:
    """Without a zone it is the time of the house."""
    at = datetime.fromisoformat(text)
    return at if at.tzinfo else at.replace(tzinfo=now.tzinfo)


def _sky(word: str) -> str:
    return _SKY.get(word, word.replace("-", " ").capitalize())


def _date(at: datetime, now: datetime) -> date:
    """The day of a forecast. Midnight is the date that is written there, in whatever zone, and not the evening before."""
    return at.date() if at.time() == time() else at.astimezone(now.tzinfo).date()


def _number(value: float | str | None) -> float | None:
    return None if value is None else float(value)


def _whole(value: float | str | None) -> int | None:
    return None if value is None else round(float(value))
