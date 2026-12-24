"""Home's weather in finished words, for the card, the weather sheet and the calendar's headings (OP1463).

An entry of Home's weather carries them as ``sky``. A display draws them as they come and adds only
what changes by itself: which day is today, and which hour is now.

- ``value``, ``condition`` and ``detail`` are the reading, ``icon`` the drawing that goes with it
- ``at`` is the temperature now for the mark on today's range, left out once the reading is old
- ``days`` are the forecast's days. ``dark`` holds what else a clear or partly cloudy day says and
  shows while it is today and night. It stands on today and tomorrow, so it is right after midnight too
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from panel_gateway.room_glance import _plain, _rounded, _words
from panel_gateway.row_words import _SCALE, _figure, _share, _with_unit

SKY = "sky"
_ZONE = ZoneInfo("America/New_York")
NIGHT = {"sunny": "clear-night", "partlycloudy": "partlycloudy-night"}
# Home Assistant's conditions by name. No other one selects a drawing.
_NAMES = {
    "clear-night": "Clear night", "cloudy": "Cloudy", "exceptional": "Exceptional", "fog": "Fog", "hail": "Hail",
    "lightning": "Lightning", "lightning-rainy": "Lightning and rain", "partlycloudy": "Partly cloudy",
    "partlycloudy-night": "Partly cloudy", "pouring": "Pouring", "rainy": "Rainy", "snowy": "Snowy",
    "snowy-rainy": "Snow and rain", "sunny": "Sunny", "windy": "Windy", "windy-variant": "Windy and cloudy",
}
_ICONS = {"sunny": "weather", "clear-night": "moon", "exceptional": "alert"}
_SLUG = re.compile(r"(?!(?:unknown|unavailable|none)$)[a-z][a-z0-9 _-]{0,39}", re.ASCII)


def sky_icon(code: str | None) -> str | None:
    return _ICONS.get(code, f"weather-{code}") if code in _NAMES else None


def _name(code: str | None) -> str | None:
    """A condition's name. One that is not in the list is shown in its own words, never as another condition."""
    slug = (code or "").strip().lower()
    return _NAMES.get(slug) or (_words(re.sub(r"[ _-]+", " ", slug)) if _SLUG.fullmatch(slug) else None)


def _filled(**values: object) -> dict[str, Any]:
    return {key: value for key, value in values.items() if value is not None}


def _drawn(code: str | None, facts: list[str]) -> dict[str, Any]:
    """What a day says of its sky, and the whole day in one line for the calendar."""
    name = _name(code)
    line = ", ".join(filter(None, (name, *facts))) or "no forecast values reported"
    return _filled(condition=name, icon=sky_icon(code), said=line)


def _day(row: Mapping[str, Any], unit: str, tomorrow: str, night: bool) -> dict[str, Any]:
    low, high, chance, code = row["low"], row["high"], row["precipitation"], row["condition"]
    rain = row.get("amount") if chance is None else f"{_rounded(chance)}%"
    facts = [
        "" if high is None else f"high {_rounded(high)}°", "" if low is None else f"low {_rounded(low)}°",
        f"{rain} {'chance of ' if rain.endswith('%') else ''}precipitation" if rain else "",
    ]
    at = date.fromisoformat(row["date"])
    dark = night and row["date"] <= tomorrow and NIGHT.get(code)
    return _filled(
        date=row["date"], short=f"{at:%a}", name=f"{at:%A}", monthDay=f"{at:%b} {at.day}",
        high=None if high is None else f"{_rounded(high)}{unit}", low=None if low is None else f"{_rounded(low)}{unit}",
        range=[low, high] if low is not None and high is not None and low <= high else None,
        # The place of a chance of 0% stays empty. Only the calendar's line says it.
        precipitation=None if rain == "0%" else rain,
        dark=_drawn(dark, facts) if dark else None, **_drawn(code, facts),
    )


def _sky(row: Mapping[str, Any], now: datetime) -> dict[str, Any]:
    state, sent, night = row["state"], row["attributes"], row.get("night") is True
    unit = sent.get("unit_of_measurement")
    scale = unit if isinstance(unit, str) and _SCALE.fullmatch(unit) else "°"
    degrees = _figure(sent.get("temperature"))
    code = NIGHT.get(state, state) if night else state
    name, humidity = _name(code), _share(sent.get("humidity"), 100)
    tomorrow = (now.astimezone(_ZONE).date() + timedelta(days=1)).isoformat()
    return _filled(
        # With no temperature the condition is the reading itself, so it is said once.
        value=name or _words(state) if degrees is None else _with_unit(_plain(degrees), scale),
        condition=None if degrees is None else name, detail=f"{humidity} humidity" if humidity else "",
        icon=sky_icon(code), at=None if row.get("old") else degrees,
        days=[_day(day, " K" if scale == "K" else scale, tomorrow, night) for day in row.get("forecast", ())],
    )


def _lines(day: dict[str, Any]) -> Iterator[dict[str, Any]]:
    yield day
    if "dark" in day:
        yield day["dark"]


def add_sky(model: Mapping[str, Any], now: datetime) -> None:
    """Give each weather entry of Home its words, after its forecast is there. Any other entry may look as it likes."""
    entries = (row for row in model.values() if isinstance(row, dict))
    rows = [row for row in entries if row.get("group") == row.get("kind") == "weather" and row.get("state")]
    today = now.astimezone(_ZONE).date().isoformat()
    for row in rows:
        row[SKY] = _sky(row, now)
    # In the calendar every source keeps its own line, and two of the same name are numbered. One source needs no name.
    sources = [row for row in rows if any(day["date"] >= today for day in row[SKY]["days"])]
    names = [row["label"] for row in sources]
    used = set(names)
    for row in sources:
        name = row["label"]
        if names.count(name) > 1:
            n = 1
            while f"{name} ({n})" in used:
                n += 1
            name = f"{name} ({n})"
            used.add(name)
        for day in row[SKY]["days"]:
            for part in _lines(day):
                line = part["said"]
                part["said"] = f"{name}: {line}" if len(sources) > 1 else line[:1].upper() + line[1:]
