"""The words and facts Home's weather adds to the sanitised forecast rows.

Everything here is worked out on the server from the weather entity Home already shows,
its forecasts and ``sun.sun``, so a display only prints it:

- today's low and high cover what was measured earlier today, not only the hours left
- an amount of rain in words, for a source that reports no chance of it
- the next hours, the wind, the air pressure and the forecast's credit, for the weather sheet
- whether it is night, so a clear or partly cloudy sky gets a moon
- when the source last answered, once that is too long ago to pass for current
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from panel_gateway.forecast import Row, number

SUN = "sun.sun"
_SUN_FIELDS = ("next_rising", "next_setting")
# Read for the words below. They never enter the shared policy projection.
FIELDS = frozenset({
    "temperature", "wind_speed", "wind_bearing", "wind_speed_unit", "pressure", "pressure_unit", "precipitation_unit", "attribution",
})

_ZONE = ZoneInfo("America/New_York")
_WIND_UNITS = frozenset({"mph", "km/h", "m/s", "kn", "ft/s"})
_COMPASS = ("N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW")
_PRESSURE = {"inHg": 2, "hPa": 0, "mbar": 0, "mmHg": 0}  # decimals
_NIGHT = {"sunny": "clear-night", "partlycloudy": "partlycloudy-night"}
# met.no is read about once an hour: every 57 minutes at the house, 55 to 64 by design. One
# refresh without an answer is common and harmless. After three hours at least two are missing.
OLD_AFTER = timedelta(hours=3)
# Decimals for a day and for an hour. An amount that rounds to nothing is not said.
_DECIMALS = {"in": (1, 2), "mm": (0, 1)}


def amount_words(value: object, unit: object, condition: object, *, hourly: bool = False) -> str | None:
    """``0.6 in``, or None. Snow has none: the source reports melted water, which would read as its depth."""
    amount = number(value, 0, 10_000)
    if amount is None or condition == "snowy" or not isinstance(unit, str) or unit not in _DECIMALS:
        return None
    text = f"{amount:.{_DECIMALS[unit][hourly]}f}"
    return f"{text} {unit}" if float(text) else None


def wind_words(attributes: Mapping[str, object]) -> str | None:
    speed, unit = number(attributes.get("wind_speed"), 0, 500), attributes.get("wind_speed_unit")
    if speed is None or unit not in _WIND_UNITS:
        return None
    if not round(speed):
        return "Calm"
    bearing = number(attributes.get("wind_bearing"), 0, 360)
    origin = "" if bearing is None else f" {_COMPASS[round(bearing / 22.5) % 16]}"
    return f"Wind {round(speed)} {unit}{origin}"


def air_words(attributes: Mapping[str, object]) -> str | None:
    """``Wind 6 mph SSE · Pressure 30.43 inHg``, or as much of it as is reported."""
    pressure, unit = number(attributes.get("pressure"), 0, 2000), attributes.get("pressure_unit")
    weight = f"Pressure {pressure:.{_PRESSURE[unit]}f} {unit}" if pressure and isinstance(unit, str) and unit in _PRESSURE else None
    return " · ".join(filter(None, (wind_words(attributes), weight))) or None


def sun_row(seen: Row | None, event: object) -> Row | None:
    """The sun's ``state`` and next turns after one compact event about ``sun.sun``, or None without a usable state.

    HA leaves an entity the token may not read out of its events, which reads as no sun at all.
    """
    if not isinstance(event, dict):
        return seen
    if isinstance(event.get("r"), list) and SUN in event["r"]:
        return None
    row = dict(seen or {})
    for part in ("a", "c"):
        data = event[part].get(SUN) if isinstance(event.get(part), dict) else None
        if part == "c" and isinstance(data, dict):
            data = data.get("+")
        if not isinstance(data, dict):
            continue
        if "s" in data:
            row["state"] = data["s"]
        if isinstance(data.get("a"), dict):
            row.update({key: data["a"][key] for key in _SUN_FIELDS if key in data["a"]})
    return row if row.get("state") in ("above_horizon", "below_horizon") else None


def _instant(value: object) -> float | None:
    if not isinstance(value, str) or len(value) > 40:
        return None
    try:
        when = datetime.fromisoformat(value)
    except ValueError:
        return None
    return when.timestamp() if when.tzinfo else None


def old_words(hourly: list[Row] | None, updated: float | None, now: datetime) -> str | None:
    """``Updated 6 AM`` once the source has been silent for ``OLD_AFTER``, else None.

    met.no's hours start with the one after its last answer, so they date it, also after a
    restart. HA's own time of the entity does not move when an answer changes nothing. It is
    used only without hours.
    """
    first = hourly[0]["at"] if hourly else None
    seconds = first / 1000 - 3600 if isinstance(first, int) else updated
    if seconds is None:
        return None
    try:
        at = datetime.fromtimestamp(seconds, _ZONE)
    except (OverflowError, OSError, ValueError):
        return None
    if now - at < OLD_AFTER:
        return None
    days = (now.astimezone(_ZONE).date() - at.date()).days
    return at.strftime("Updated %-I %p" if not days else "Updated %a %-I %p" if days < 7 else "Updated %b %-d")


def hour_rows(rows: list[Row], unit: object, sun: Mapping[str, object]) -> list[Row]:
    """The hours ahead, each named in house time, midnight with its new day, and with the night sky after dark."""
    rising, setting = (_instant(sun.get(key)) for key in _SUN_FIELDS)
    hours: list[Row] = []
    for row in rows:
        at, condition = row["at"], row["condition"]
        assert isinstance(at, int)
        if rising and setting and isinstance(condition, str):
            # Each of the two events ahead turns night into day or day into night.
            turns = (at / 1000 >= rising) + (at / 1000 >= setting)
            if (sun.get("state") == "below_horizon") != (turns == 1):
                condition = _NIGHT.get(condition, condition)
        chance = row["precipitation"]
        words = (f"{round(chance)}%" if chance else None) if isinstance(chance, (int, float)) else amount_words(
            row.get("amount"), unit, condition, hourly=True)
        local = datetime.fromtimestamp(at / 1000, _ZONE)
        hours.append({
            "at": at,
            "hour": local.strftime("%-I %p" if local.hour else "%a %-I %p"),
            "condition": condition,
            "temperature": row["temperature"],
            **({"precipitation": words} if words else {}),
        })
    return hours


class HomeWeather:
    """Adds the above to a Home weather item. Remembers only today's measured range."""

    def __init__(self) -> None:
        self._seen: dict[str, tuple[str, float, float]] = {}  # entity -> house date, lowest, highest

    def _measured(self, entity: str, current: object, today: str) -> tuple[float, float] | None:
        now = number(current, -1000, 1000)
        date, low, high = self._seen.get(entity, ("", 0.0, 0.0))
        if now is not None:
            low, high = (min(low, now), max(high, now)) if date == today else (now, now)
            self._seen[entity] = (today, low, high)
        elif date != today:
            return None
        return low, high

    def observe(self, entity: str, current: object, now: datetime) -> None:
        """Take a reading while no display has Home open, so today's range has no gap."""
        self._measured(entity, current, now.astimezone(_ZONE).date().isoformat())

    def overlay(
        self,
        item: Row,
        entity: str,
        *,
        daily: list[Row] | None,
        hourly: list[Row] | None,
        attributes: Mapping[str, object],
        updated: float | None,
        sun: Mapping[str, object],
        now: datetime,
    ) -> None:
        today = now.astimezone(_ZONE).date().isoformat()
        old = old_words(hourly, updated, now)
        # An old reading was not taken today, or not lately enough to say so.
        measured = self._measured(entity, None if old else attributes.get("temperature"), today)
        unit = attributes.get("precipitation_unit")
        if daily:
            days: list[Row] = []
            for row in daily:
                day = {key: value for key, value in row.items() if key != "amount"}
                words = amount_words(row.get("amount"), unit, row["condition"])
                if words:
                    day["amount"] = words
                if measured and row["date"] == today:
                    low, high = number(row["low"], -1000, 1000), number(row["high"], -1000, 1000)
                    day["low"] = None if low is None else min(low, measured[0])
                    day["high"] = None if high is None else max(high, measured[1])
                days.append(day)
            item["forecast"] = days
        more: Row = {}
        if hourly:
            more["hours"] = hour_rows(hourly, unit, sun)
        air = air_words(attributes)
        if air:
            more["air"] = air
        credit = attributes.get("attribution")
        if isinstance(credit, str) and "met.no" in credit:
            more["source"] = "Forecast: MET Norway"  # its licence asks for a credit
        if more:
            item["more"] = more
        if sun.get("state") == "below_horizon":
            item["night"] = True
        if old:
            item["old"] = old


def utc_now() -> datetime:
    return datetime.now(UTC)
