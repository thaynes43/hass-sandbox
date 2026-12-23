"""Sanitise HA ``weather/subscribe_forecast`` events into bounded Home forecast rows.

A day carries ``date``, ``condition``, ``high``, ``low`` and ``precipitation``, the chance
of it. An hour carries ``at``, ``condition``, ``temperature`` and ``precipitation``. Either
also carries ``amount``, a positive number in the source's unit, when it reports no chance.
Everything else in HA's forecast (wind, humidity, pressure, UV, free text) is discarded.

``date`` is the calendar date as the producer wrote it, with no timezone conversion.
A daily forecast's ``datetime`` marks its day: integrations write local midnight with an
offset (``2026-12-14T00:00:00-05:00``), local midnight or noon in UTC
(``2026-12-14T05:00:00+00:00``), or midnight UTC (``2026-12-14T00:00:00+00:00``). For
each of these, converting to a western local zone would move the day back by one, but
the date as written is the day meant. Limitation: a producer east of UTC that writes
local midnight in UTC (``2026-12-13T23:00:00+00:00`` for the 14th) reads one day early.
"""

from __future__ import annotations

import math
from datetime import date, datetime

MAX_DAYS = 7
MAX_HOURS = 24
_MAX_DATETIME_LEN = 40
_MAX_TEMPERATURE = 1000.0
_MAX_AMOUNT = 10_000.0

# HA's weather condition vocabulary (homeassistant.components.weather.const ATTR_CONDITION_*).
CONDITIONS = frozenset(
    {
        "clear-night",
        "cloudy",
        "exceptional",
        "fog",
        "hail",
        "lightning",
        "lightning-rainy",
        "partlycloudy",
        "pouring",
        "rainy",
        "snowy",
        "snowy-rainy",
        "sunny",
        "windy",
        "windy-variant",
    }
)

Row = dict[str, object]


def forecast_date(value: object) -> str | None:
    """``YYYY-MM-DD`` for a daily forecast's ``datetime``, as written by its producer."""
    if not isinstance(value, str) or not 10 <= len(value) <= _MAX_DATETIME_LEN:
        return None
    try:
        if len(value) == 10:
            return date.fromisoformat(value).isoformat()
        return datetime.fromisoformat(value).date().isoformat()
    except ValueError:
        return None


def number(value: object, low: float, high: float) -> int | float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value if low <= value <= high else None


def sanitize_row(item: object) -> Row | None:
    """One bounded row, or ``None`` when the entry has no usable date."""
    if not isinstance(item, dict):
        return None
    day = forecast_date(item.get("datetime"))
    if day is None:
        return None
    return {
        "date": day,
        "condition": _condition(item),
        "high": number(item.get("temperature"), -_MAX_TEMPERATURE, _MAX_TEMPERATURE),
        "low": number(item.get("templow"), -_MAX_TEMPERATURE, _MAX_TEMPERATURE),
        **_rain(item),
    }


def _condition(item: dict[str, object]) -> str | None:
    condition = item.get("condition")
    return condition if isinstance(condition, str) and condition in CONDITIONS else None


def _rain(item: dict[str, object]) -> Row:
    chance = number(item.get("precipitation_probability"), 0, 100)
    amount = number(item.get("precipitation"), 0, _MAX_AMOUNT)
    return {"precipitation": chance, **({"amount": amount} if chance is None and amount else {})}


def sanitize_daily(event: object) -> list[Row] | None:
    """Rows from one forecast event, or ``None`` when it carries no usable daily forecast.

    Dates must strictly increase: a repeated or out-of-order day is dropped, so a
    producer that sends two entries per day cannot show a day twice. At most
    ``MAX_DAYS`` rows are kept.
    """
    if not isinstance(event, dict) or event.get("type") != "daily":
        return None
    forecast = event.get("forecast")
    if not isinstance(forecast, list):
        return None
    rows: list[Row] = []
    last = ""
    for item in forecast[: MAX_DAYS * 4]:  # bound the work on a hostile list
        row = sanitize_row(item)
        if row is None or str(row["date"]) <= last:
            continue
        last = str(row["date"])
        rows.append(row)
        if len(rows) == MAX_DAYS:
            break
    return rows or None


def sanitize_hourly(event: object) -> list[Row] | None:
    """Up to ``MAX_HOURS`` strictly later hours, each with an instant and a temperature."""
    if not isinstance(event, dict) or event.get("type") != "hourly":
        return None
    forecast = event.get("forecast")
    if not isinstance(forecast, list):
        return None
    rows: list[Row] = []
    last = 0
    for item in forecast[: MAX_HOURS * 4]:
        if not isinstance(item, dict):
            continue
        written = item.get("datetime")
        temperature = number(item.get("temperature"), -_MAX_TEMPERATURE, _MAX_TEMPERATURE)
        if not isinstance(written, str) or len(written) > _MAX_DATETIME_LEN or temperature is None:
            continue
        try:
            when = datetime.fromisoformat(written)
        except ValueError:
            continue
        at = int(when.timestamp() * 1000) if when.tzinfo else 0
        if at <= last:
            continue
        last = at
        rows.append({"at": at, "condition": _condition(item), "temperature": temperature, **_rain(item)})
        if len(rows) == MAX_HOURS:
            break
    return rows or None
