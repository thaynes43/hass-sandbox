"""Every row a display is sent is whole, bounded and plain (OP1463).

The display draws a row as it comes and checks nothing a second time. This states the
contract of each field, as the display once checked it, and holds it against hostile states
and publications at the point where a row leaves: in the messages of an admitted display.
The Lunch and Schedule parts have their own contract in ``test_school_wire.py``. All names,
notices, titles, places and pictures are made up.
"""

from __future__ import annotations

import json
import math
import random
import re
import unicodedata
from collections import Counter
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, nullcontext
from datetime import UTC, date, datetime, timedelta
from typing import Any
from unittest.mock import patch

import pytest

from panel_gateway.board_shown import SHOWN
from panel_gateway.board_status import WAITS
from panel_gateway.checker_rows import _CHECKERS, _HIDDEN, PUBLISHER
from panel_gateway.climate_facts import FLOORS, climate_reading
from panel_gateway.connected import (
    _FRONT_YARD_POSITIONS,
    _ROOM_CARDS,
    ATTRIBUTE_KEYS,
    HOME_GROUPS,
    ROOM_GROUPS,
    VIEW_IDS,
    load_policy,
)
from panel_gateway.forecast import CONDITIONS
from panel_gateway.gateway import Gateway
from panel_gateway.media_track import TRACK_KEYS
from panel_gateway.photo_reference import photo_revision
from panel_gateway.room_facts import references
from panel_gateway.room_history import mount_room_history
from panel_gateway.room_shades import SHADE_PRESETS
from panel_gateway.row_words import _FACTS as _LISTED
from panel_gateway.server import create_app
from tests.fakes import FakeClock, PanelClient
from tests.harness import Harness, async_test, make_config
from tests.test_connected import _item
from tests.test_forecast import ForecastHA, day, hour
from tests.test_school_wire import (
    _GOOD,
    _ODD,
    _cycle,
    _glance,
    _menus,
    _sheet,
    _units,
    _week,
)

_NOW = datetime(2026, 12, 15, 17, tzinfo=UTC)
_REVISION = re.compile(r"[a-f0-9]{24}", re.ASCII)
_SECOND = re.compile(r"20\d\d-\d\d-\d\dT\d\d:\d\d:\d\dZ", re.ASCII)
_CLOCK = re.compile(r"(?:1[0-2]|[1-9]):[0-5]\d [AP]M", re.ASCII)
_TARGET = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d", re.ASCII)
_LAST = 4_102_444_800
_BOARD_NAMES = frozenset({
    "Manual", "External", "Calendar clock", "Message library", "Art library", "AI art", "AI message", "Family calendar",
    "Hot tub maintenance", "Holidays", "Weather", "Other source", "Other automation",
})


# --- the contract ----------------------------------------------------------------------

def _short(value: str, limit: int = 512) -> bool:
    """At most 512, or so many, of the display's own characters. It draws half of a pair as a mark, so that may pass."""
    return len(value.encode("utf-16-le", "surrogatepass")) // 2 <= limit


def _text(value: object, limit: int, *, empty: bool = False) -> None:
    assert type(value) is str and _units(value) <= limit and (empty or value.strip())


def _plain(value: object, limit: int) -> None:
    """Text to read: no control, layout or direction characters."""
    _text(value, limit)
    assert not any(unicodedata.category(char) in ("Cc", "Cs", "Zl", "Zp") for char in str(value))
    assert not re.search("[\u202a-\u202e\u2066-\u2069]", str(value))


def _whole(value: object, low: int, high: int) -> None:
    assert type(value) is int and low <= value <= high


def _number(value: object, low: float, high: float) -> None:
    assert value is None or (type(value) in (int, float) and low <= value <= high)  # type: ignore[operator]


def _second(value: object) -> None:
    assert type(value) is str and _SECOND.fullmatch(value) and datetime.fromisoformat(value)


def _art(row: dict[str, Any]) -> None:
    """24 hex characters that name a picture for this process. No address fits in, ours or foreign, and no token."""
    assert "art" not in row or (type(row["art"]) is str and _REVISION.fullmatch(row["art"]))


def _forecast(rows: Any) -> None:
    assert 1 <= len(rows) <= 7
    dates = [row["date"] for row in rows]
    assert dates == sorted(set(dates)) and all(date.fromisoformat(one).isoformat() == one for one in dates)
    for row in rows:
        assert row["condition"] is None or row["condition"] in CONDITIONS
        _number(row["high"], -1000, 1000)
        _number(row["low"], -1000, 1000)
        _number(row["precipitation"], 0, 100)
        assert "amount" not in row or re.fullmatch(r"[\d.]{1,8} (?:in|mm)", row["amount"])


_ICONS = {"moon", "alert", "weather", *(f"weather-{code}" for code in (CONDITIONS | {"partlycloudy-night"}) - {"sunny", "clear-night", "exceptional"})}


def _sky(row: dict[str, Any]) -> None:
    """The reading and the days in words. Whatever may be missing is left out, and never sent as nothing."""
    sky, words = row["sky"], ("condition", "icon", "said")
    assert {"value", "detail", "days"} <= set(sky) <= {"value", "condition", "detail", "icon", "at", "days"} and None not in sky.values()
    # The state as it came, when it is no condition and there is no temperature.
    assert _short(sky["value"]) and _short(sky["detail"], 20) and _short(sky.get("condition", "-"), 40)
    assert sky.get("icon", "moon") in _ICONS and ("at" not in sky or ("old" not in row and math.isfinite(sky["at"])))
    # The same days as the ones for a display of before, in the same order.
    assert [one["date"] for one in sky["days"]] == [one["date"] for one in row.get("forecast", ())]
    for one in sky["days"]:
        assert {"date", "short", "name", "monthDay", "said"} <= set(one) and None not in one.values()
        assert set(one) <= {"date", "short", "name", "monthDay", "high", "low", "range", "precipitation", "dark", *words}
        for key, limit in (("short", 3), ("name", 9), ("monthDay", 6), ("high", 7), ("low", 7), ("precipitation", 12)):
            _plain(one.get(key, "-"), limit)
        assert "range" not in one or (len(one["range"]) == 2 and -1000 <= one["range"][0] <= one["range"][1] <= 1000)
        for part in (one, one.get("dark", {"said": "-"})):
            assert set(part) - set(one) == set() and part.get("icon", "moon") in _ICONS
            _plain(part.get("condition", "-"), 40)
            _plain(part["said"], 240)  # with the name of its source
        assert "dark" not in one or (row.get("night") is True and set(one["dark"]) == set(words))


def _more(more: dict[str, Any]) -> None:
    assert set(more) <= {"hours", "air", "source"}
    for key, limit in (("air", 60), ("source", 40)):
        if key in more:
            _plain(more[key], limit)
    assert len(more.get("hours", ())) <= 24
    for row in more.get("hours", ()):
        _whole(row["at"], 1, _LAST * 1000)
        _plain(row["hour"], 9)
        assert row["condition"] is None or row["condition"] in CONDITIONS | {"partlycloudy-night"}
        assert row.get("icon", "moon") in _ICONS and ("icon" in row) == (row["condition"] is not None)
        assert row["temperature"] is not None
        _number(row["temperature"], -1000, 1000)
        _text(row.get("precipitation", "0%"), 12)


def _notices(rows: Any) -> None:
    assert 1 <= len(rows) <= 32 and sum(row["active"] is True for row in rows) <= 1
    for row in rows:
        assert set(row) <= {"text", "active", "priority", "createdAt", "expiresAt", "art"} and type(row["active"]) is bool
        _plain(row["text"], 512)
        assert row["text"] == row["text"].strip()
        _art(row)
        if "priority" in row:
            _whole(row["priority"], 0, 100)
        assert ("createdAt" in row) is ("expiresAt" in row)
        if "createdAt" in row:
            _whole(row["createdAt"], 1, _LAST)
            _whole(row["expiresAt"], row["createdAt"], _LAST)


def _countdowns(rows: Any) -> None:
    assert 1 <= len(rows) <= 32 and sum(row["active"] is True for row in rows) <= 1
    for row in rows:
        assert set(row) <= {"title", "text", "target", "day", "time", "active", "subtitle", "style", "art"} and type(row["active"]) is bool
        _plain(row["title"], 80)
        _plain(row["text"], 40)
        assert row["text"] == row["text"].strip()
        if "subtitle" in row:
            _plain(row["subtitle"], 120)
        if row["target"]:
            assert _TARGET.fullmatch(row["target"]) and datetime.fromisoformat(row["target"])
            # Its words. A display puts Today or Tomorrow in place of the day by its own clock.
            assert re.fullmatch(r"[A-Z][a-z]{2}, [A-Z][a-z]{2} \d{1,2}(, \d{1,4})?", row["day"])
        assert ("time" in row) is (bool(row["target"]) and not row["target"].endswith("T00:00"))
        assert re.fullmatch(r" · \d{1,2}:\d\d [AP]M", row.get("time", " · 1:00 AM")) and ("day" in row) is bool(row["target"])
        _art(row)
        if (style := row.get("style")) is not None:
            assert {"size", "titleSize", "position", "color", "shadow"} <= set(style)
            _whole(style["size"], 20, 80)
            _whole(style["titleSize"], 10, 40)
            _whole(style["position"], 0, 100)
            _whole(style.get("titlePosition", 0), 0, 100)
            assert re.fullmatch(r"#[0-9a-f]{6}", style["color"]) and type(style["shadow"]) is bool


# The texts of a title with their limits, and the facts that the sheet words by their shape alone.
_FACTS = {"certification": 16, "subtitle": 60, "genres": 80, "director": 80, "tagline": 160}
_FACT_SHAPES = {
    "released": r"[12]\d{3}-\d\d-\d\d", "revenue": r"[1-9]\d{0,10}", "showing": "yes", "liked": "yes",
    **dict.fromkeys(("tmdb", "imdb"), r"(?!0\.0)\d\.\d|10\.0"), **dict.fromkeys(("critics", "audience"), r"[1-9]\d?|100"),
}


def _movies(row: dict[str, Any]) -> None:
    slugs = ("in_theaters", "plex_movies", "plex_shows", "coming_soon")
    assert set(row["movieCategories"]) <= set(slugs) and len(row["movieRows"]) <= 80
    assert all(count <= 20 for count in Counter(movie["category"] for movie in row["movieRows"]).values())
    for movie in row["movieRows"]:
        assert movie["category"] in slugs
        _plain(movie["title"], 80)
        assert re.fullmatch(r"(?:[1-9][0-9]{3})?", movie["year"], re.ASCII)
        assert re.fullmatch(r"(?:[1-9][0-9]{0,3})?", movie["runtime"], re.ASCII) and int(movie["runtime"] or 0) <= 1440
        _art(movie)
        facts = dict(movie.get("details", {}))
        lines, ratings = facts.pop("lines", ["-"]), facts.pop("ratings", [["TMDb", "1.0", "tmdb/1.0"]])
        assert 1 <= len(lines) <= 3 and 1 <= len(ratings) <= 4
        for line in lines:
            _plain(line, 240)
        for name, score, logo in ratings:
            assert name in ("TMDb", "IMDb", "RT critics", "RT audience") and logo == f"{logo.split('/')[0]}/{score.rstrip('%')}"
            assert re.fullmatch(r"(tmdb|imdb)/\d{1,2}\.\d|(critics|audience)/\d{1,3}", logo, re.ASCII)
        for name, fact in facts.items():
            _plain(fact, _FACTS.get(name, 80))
            assert name not in _FACTS or name not in _FACT_SHAPES
            assert name in _FACTS or re.fullmatch(_FACT_SHAPES[name], fact, re.ASCII)
            assert name != "released" or date.fromisoformat(fact)


def _board(row: dict[str, Any]) -> None:
    assert "boardFrame" not in row or re.fullmatch(r"[ A-Z0-9!@#$()+&=;:'\"%,./?a-h°-]{132}", row["boardFrame"])
    status = row.get("boardStatus", {})
    assert set(status) <= {"source", "expires", "sleeping", "wake", "waits", "sequence", "scheduled"}
    assert type(status.get("sleeping", False)) is bool and status.get("source", "Manual") in _BOARD_NAMES
    assert "wake" not in status or _CLOCK.fullmatch(status["wake"])
    assert "waits" not in status or status["waits"] in ("", *WAITS.values())
    _whole(status.get("expires", 946_684_800), 946_684_800, _LAST)
    for name in ("sequence", "scheduled"):
        assert len(status.get(name, ())) <= 32
        for slot in status.get(name, ()):
            assert slot["source"] in _BOARD_NAMES
            assert slot["zone"] in ("fallback", "pending") if name == "sequence" else "at" in slot
            _whole(slot.get("at", 946_684_800), 946_684_800, _LAST)


def _photos(row: dict[str, Any]) -> None:
    if "photoFilter" in row:
        _plain(row["photoFilter"], 80)
        assert not re.search(r"[<>/\\]|&#?\w+;|\b[a-z_]\w*\.\w+\b|\b\w+_\w+\b", row["photoFilter"], re.IGNORECASE)
    assert not {"photoFilter", "photoRevision", "photoRail"} & set(row) or row["state"] in ("playing", "paused")
    assert not {"lastFetch", "nextFetch", "lastFetchCount"} & set(row) or row["state"] in ("idle", "fetching", "error")
    if "photoRevision" in row:
        assert _REVISION.fullmatch(row["photoRevision"])
    if (rail := row.get("photoRail")) is not None:
        assert 1 <= len(rail["photos"]) < 8 and row["photoRevision"] in rail["photos"]
        assert all(_REVISION.fullmatch(name) for name in rail["photos"])
        _whole(rail["of"], 1, 100)
        _whole(rail["place"], 1, rail["of"])
    for key in ("lastFetch", "nextFetch"):
        if key in row:
            _second(row[key])
    if "lastFetchCount" in row:
        assert "lastFetch" in row
        _whole(row["lastFetchCount"], 0, 100_000)


_CARD_TEXTS = ("today", "when", "title", "flag", "note")


def _school(row: dict[str, Any]) -> None:
    if "schoolDays" in row:
        _week(row["schoolDays"], row["group"])
        assert row["group"] == "schedule" or "lunchMenus" in row  # The sheet draws a lunch from its menus only.
    for key, check in (("lunchMenus", _menus), ("scheduleGlance", _glance), ("scheduleCycle", _cycle)):
        if key in row:
            check(row[key])
    assert ("scheduleSheet" in row) is (row["group"] == "schedule" and bool({"schoolDays", "scheduleCycle"} & set(row)))
    if "scheduleSheet" in row:
        _sheet(row["scheduleSheet"], row)
    if (card := row.get("schoolCard")) is not None:
        assert all(type(card[name]) is str and len(card[name]) <= 65536 for name in _CARD_TEXTS)
        for line in card["rows"]:
            assert all(type(line[name]) is str and len(line[name]) <= 65536 for name in ("when", "title", "text"))
            assert line["day"] is None or 1 <= line["day"] <= 6
            assert all(type(icon) is str and len(icon) <= 24 for icon in line["icons"])


_CHOICES = {"mode": "Mode", "preset": "Preset", "fan": "Fan"}


def _reading(tile: dict[str, Any], glance: dict[str, Any], sheet: dict[str, Any]) -> None:
    """What a thermostat says in a room, on Home and on its sheet. The display draws every word as it comes."""
    assert {"value", "tone", "detail"} <= set(tile) <= {"value", "tone", "detail", "glance"}
    assert set(glance) == {"label", "mode", "tone", "current", "target", "unit", "active", "doing"}
    assert set(sheet) == {"live", "tone", "mode", "temps", "gap", "status", "rows"} and type(sheet["live"]) is bool
    assert tile["tone"] == glance["tone"] == sheet["tone"] in ("on", "idle", "na") and sheet["live"] == (sheet["tone"] != "na")
    assert glance["unit"] in ("°", "°F", "°C", "K") and glance["active"] in ("", "heating", "cooling")
    for text in (tile["value"], glance["label"], glance["mode"], glance["doing"], sheet["mode"]):
        assert type(text) is str and text.strip() and _short(text)
    for text in (tile["detail"], tile.get("glance", "-"), glance["current"] or "-", glance["target"] or "-", sheet["gap"] or "-"):
        assert type(text) is str and _short(text)
    assert [name for name, _ in sheet["temps"]] in (["Current", "Target"], ["Current", "Heat target", "Cool target"])
    assert all(text is None or re.fullmatch(r"-?\d+(\.\d)?°( – -?\d+(\.\d)?°)?", text, re.ASCII) for _, text in sheet["temps"])
    assert [name for name, _ in sheet["status"]][:2] == ["Mode", "Activity"]
    names = [name for name, _ in (*sheet["status"], *sheet["rows"])]
    assert len(set(names)) == len(names) <= 24  # the sheet knows its lines by their names
    assert all(type(text) is str and _short(text) for line in (*sheet["status"], *sheet["rows"]) for text in line)


# The display words these itself: they move, run by the clock, or say one plain word.
_UNSAID = {"climate", "timer", "calendar", "lock", "cover", "appdaemon", "checker", "dependency"}
_TEXTS = {"lunch", "schedule", "countdown", "notifications"}


def _said(row: dict[str, Any]) -> None:
    """Every other reading comes with its words, and a missing one never with the words of the last."""
    group, kind, state, device = row["group"], row["kind"], row["state"], row["attributes"].get("device_class")
    text = group in _TEXTS and kind not in ("light", "fan", "binary_sensor", "media_player")
    reason = (row.get("schoolCard") or {}).get("note")
    if (said := row.get("said")) is None:
        contact = kind == "binary_sensor" and device in ("door", "garage_door", "window", "opening", "lock")
        moment = device == "timestamp" or kind == "input_datetime" or (type(state) is str and re.match(r"\d{4}-\d\d-\d\dT\d", state))
        assert kind in _UNSAID or contact or moment or (state is None and not text)
        return
    assert kind not in _UNSAID and {"value", "detail", "tone"} <= set(said) <= {"value", "detail", "tone", "title", "note"}
    assert all(type(said[key]) is str for key in ("value", "detail", *(["title"] if "title" in said else [])))
    assert said.get("title", "-") and said["tone"] in ("on", "idle", "na")
    assert said["value"].strip() or not re.search(r"[^\W_]", state)  # Blank only for a state without anything to read.
    # A state and its unit, or a player's artist, label and volume.
    assert _short(said["value"], 1100) and _short(said["detail"], 1100) and _short(said.get("title", ""))
    assert ("note" in said) == (text or bool(reason)) and type(said.get("note", True)) is bool
    if reason:
        assert said == {"value": reason, "detail": "", "tone": "na", "note": True}
    elif state is None:
        assert said == {"value": "Unknown" if row.get("unknown") else "Unavailable", "detail": "", "tone": "na", "note": False}
    else:
        assert said.get("note") is not False


def _facts(row: dict[str, Any]) -> None:
    """Every reading that came along is listed once, in words or as a time, and nothing else is."""
    facts, sent = row.get("facts", []), row["attributes"]
    assert "facts" not in row or facts
    assert all(len(fact) in (2, 3) and all(type(part) is str for part in fact) and fact[2:] in ([], ["time"]) for fact in facts)
    names = [name for name, *_ in facts]
    assert len(set(names)) == len(names) and all(_short(words, 512) for _, words, *_ in facts)
    listed = [_LISTED[name] for name in _LISTED if name in sent and (row["kind"] != "weather" or name not in ("temperature", "unit_of_measurement"))]
    fetched = [name for name, key in (("Last fetch", "lastFetch"), ("Photos fetched", "lastFetchCount"), ("Next fetch", "nextFetch")) if key in row]
    assert [name for name in names if row["kind"] != "weather" or name != "Temperature"] == listed + fetched


def _climate(row: dict[str, Any]) -> None:
    """What a thermostat offers, in the order and words its sheet shows, and the readings below it."""
    details = row.get("details", {})
    # Its words are there also without a reading. What it offers is not.
    assert {"tile", "glance", "sheet"} <= set(details) <= {"tile", "glance", "sheet", "keys", "target", "rows"} and all(details.values())
    _reading(details["tile"], details["glance"], details["sheet"])
    if row["state"] is None:
        word = "Unknown" if row.get("unknown") else "Unavailable"
        assert details == {name: climate_reading(row["label"], word.lower(), {})[name] for name in ("tile", "glance", "sheet")}
        assert details["tile"] == {"value": word, "tone": "na", "detail": ""}
    ops = [group["op"] for group in details.get("keys", ())]
    assert ops == [op for op in _CHOICES if op in ops]
    for group in details.get("keys", ()):
        assert set(group) == {"op", "name", "now", "all"} and group["name"] == _CHOICES[group["op"]]
        names = [name for name, _ in group["all"]]
        assert 2 <= len(names) == len(set(names)) <= 24
        assert all(re.fullmatch(r"[a-z][a-z0-9_]{0,31}", name, re.ASCII) for name in (*names, group["now"] or "none"))
        for _, label in group["all"]:
            _plain(label, 40)
    if (target := details.get("target")) is not None:
        assert set(target) == {"min", "max", "step", "one", "two"} and target["step"] in (0.5, 1)
        assert -1000 <= target["min"] < target["max"] <= 1000
        assert all(target[end] % target["step"] == 0 for end in ("min", "max"))
        assert {type(target["one"]), type(target["two"])} == {bool} and (target["one"] or target["two"])
    assert len(details.get("rows", ())) <= 7
    for name, value in details.get("rows", ()):
        _plain(name, 40)
        _plain(value, 2000)
    members = row.get("members", [])
    assert len(set(members)) == len(members) <= 6
    assert all(re.fullmatch(r"[a-z][a-z0-9_]{0,39}", key, re.ASCII) for key in members)


_WALL = re.compile(r"20\d\d-\d\d-\d\dT\d\d:\d\d:\d\d", re.ASCII)
_REPAIRS = ("idle", "pending", "in_progress", "success", "failed")
_FAULTS = ("warning", "degraded", "critical")
_REPORT = ("checked", "passing", "total", "clipped", "results", "icon", "since", "muted", "until", "repair", "history", "alerts")


def _wall(value: object) -> None:
    """The home's own time, to the second and with no zone."""
    assert value is None or (type(value) is str and _WALL.fullmatch(value) and datetime.fromisoformat(value))


def _health(row: dict[str, Any]) -> None:
    """What a check reports of itself. The Health sheet shows it with no look of its own."""
    report = row["healthReport"]
    assert row["kind"] in ("checker", "dependency") and _REPORT[:5] == tuple(report)[:5] and set(report) <= set(_REPORT)
    _wall(report["checked"])
    assert type(report["clipped"]) is bool and len(report["results"]) <= 20
    for result in report["results"]:
        assert set(result) == {"name", "state", "value", "changed"} and result["state"] in (None, "ok", *_FAULTS)
        _plain(result["name"], 96)
        if result["value"] is not None:
            _plain(result["value"], 320)
        _wall(result["changed"])
    hits = sum(result["state"] == "ok" for result in report["results"])
    assert (report["total"] is None) is (report["passing"] is None)
    if report["total"] is not None:
        _whole(report["total"], 0, 9999)
        _whole(report["passing"], hits, report["total"] - len(report["results"]) + hits)
    assert "icon" not in report or re.fullmatch(r"M[\d .MmAaHhVvLlZzCcSs-]+", report["icon"])
    if "since" in report:
        _whole(report["since"], 1, _LAST)
        assert row["state"] in _FAULTS
    assert ("until" in report) is ("muted" in report) and type(report.get("muted", False)) is bool
    _wall(report.get("until"))
    assert report.get("until") is None or report["muted"]
    if (repair := report.get("repair")) is not None:
        assert {"status", "due", "last", "auto", "delay", "min", "max", "step"} <= set(repair) and type(repair["auto"]) is bool
        for name in ("delay", "min", "max", "step"):
            _whole(repair[name], 1, 1440)
        assert repair["min"] <= repair["max"] and (repair["due"] is None or repair["status"] == "pending")
        _whole(repair["due"] or 1, 1, _LAST)
        _wall(repair["last"])
        for part in (repair, *repair.get("devices", ())):
            assert part["status"] in _REPAIRS
            if part.get("says") is not None:
                _plain(part["says"], 480)
        assert "devices" not in repair or repair["devices"]
        for device in repair.get("devices", ()):
            _plain(device["name"], 40)
    if "history" in report:
        assert 1 <= len(report["history"]) <= 20
    for event in report.get("history", ()):
        assert event["time"] is not None
        _wall(event["time"])
        _plain(event["name"], 96)
        if "note" in event:
            assert set(event) == {"time", "name", "note"}
            _plain(event["note"], 560)
            continue
        assert set(event) == {"time", "name", "before", "after", "seconds"} and event["before"] != event["after"]
        assert {event["before"], event["after"]} <= {"ok", "unknown", "muted", "unmuted", *_FAULTS, *_REPAIRS}
        _whole(event["seconds"] or 1, 1, 31_536_000)
    _whole(report.get("alerts", 1), 1, 50)


def _stand_in(page: dict[str, Any]) -> None:
    """Seven days as the calendar's own answer has them, for a display that only looks."""
    assert set(page) - {"now"} == {"start", "end", "today", "calendars", "view", "label", "days", "at", "fresh", "near", "hours"}
    days = [date.fromisoformat(item["date"]) for item in page["days"]]
    assert page["view"] == "week" and page["start"] == page["today"] == page["at"] == str(days[0])
    assert [*days, date.fromisoformat(page["end"])] == [days[0] + timedelta(n) for n in range(8)]
    assert len({calendar["source"] for calendar in page["calendars"]}) == len(page["calendars"]) > 0
    for calendar in page["calendars"]:
        assert set(calendar) == {"source", "label", "available", "create", "events", "revision"}
        assert calendar["available"] or not calendar["events"]
        assert calendar["create"] is False and calendar["revision"] is None
        _text(calendar["label"], 120)
        for event in calendar["events"]:
            assert set(event) == {
                "title", "start", "end", "day", "when", "times", "rank", "recurring", "location", "notes", "repeat", "edit", "remove", "revision"}
            assert {event[name] for name in ("location", "notes", "repeat")} == {""}, "never read for Home"
            assert (event["edit"], event["remove"], event["revision"]) == (False, False, None)
            if event["title"]:
                _plain(event["title"], 200)
            _plain(event["when"], 120)
    for item in page["days"]:
        assert set(item) == {"date", "name", "head", "rows"}
        for source, index, time, *place in item["rows"]:
            assert page["calendars"][source]["events"][index] and type(time) is str
            assert not place or (re.fullmatch(r"(-?\d+(\.\d+)?% ?){4}", place[0]) and 0 < place[1] <= 1)


def _calendar_card(card: dict[str, Any]) -> None:
    """The days and rows of the calendar's card, with every word on it."""
    assert set(card) == {"days", "events", "down", "partial"} and type(card["partial"]) is bool
    rows = [row for item in card["days"] for row in item["rows"]]
    assert [row["at"] for row in rows] == list(range(len(rows))) and len(rows) <= card["events"]
    days = [date.fromisoformat(item["iso"]) for item in card["days"]]
    assert days == sorted(set(days))
    for item, at in zip(card["days"], days, strict=True):
        assert set(item) == {"iso", "name", "number", "today", "rows"} and item["rows"]
        assert (item["name"], item["number"]) == (f"{at:%a}", at.day) and type(item["today"]) is bool
    for row in rows:
        assert set(row) == {"key", "label", "title", "when", "short", "tone", "at"} and row["tone"] in ("on", "idle")
        assert re.fullmatch(r"[a-z][a-z0-9_]{0,39}", row["key"], re.ASCII)
        _text(row["label"], 120)
        _plain(row["title"], 200)
        _plain(row["when"], 40)
        _plain(row["short"], 40)
    if card["down"]:
        _text(card["down"], 2000)


# Where a field may stand. A field that is not listed is unknown here, so a new one needs its rule first.
_ANYWHERE = {"label", "group", "kind", "state", "attributes", "unknown", "said", "facts"}
_HOME_FIELDS: dict[str, set[str]] = {
    "weather": {"forecast", "more", "night", "old", "sky"},
    "music": {"art", "muted", "past", "track"},
    "garage": {"past"},
    "notifications": {"notices", "notificationPaused", "idleArt"},
    "locks": {"expectUnlocked", "pending", "past"},
    "cameras": {"garageCamera", "cameraName"},
    "countdown": {"countdowns"},
    "timers": {"timerSlot"},
    "lunch": {"schoolDays", "lunchMenus", "schoolCard"},
    "schedule": {"schoolDays", "scheduleGlance", "scheduleCycle", "scheduleSheet", "schoolCard"},
    "board": {"boardFrame", "boardStatus"},
    "movies": {"movieRows", "movieCategories"},
    "photos": {"photoFilter", "photoRevision", "photoRail", "lastFetch", "nextFetch", "lastFetchCount"},
    "health": {"healthReport", "beat"},
    "climate": {"details", "members"},
    "calendar": {"agenda", "week"},
}
_PUBLISHERS = {"weather": "weather", "calendar": "calendar", "music": "media_player", "cameras": "camera", "locks": "lock", "climate": "climate"}  # All others are sensors.
_ROOM_FIELDS = {
    "glance", "glanceLabel", "glanceOrder", "glanceText", "icon", "iconSwitch", "details", "roomSection", "roomOrder",
    "yard", "shade", "shadeOrder", "shadeAction", "pending", "past", "power", "members", "art", "track",
}
_FLAGS = ("unknown", "night", "muted", "notificationPaused", "expectUnlocked", "garageCamera", "iconSwitch")


def check_row(view: str, key: str, row: Any) -> None:
    """The display's own rules for one row. It draws whatever passes here."""
    home = view == "home"
    assert re.fullmatch(r"[a-z][a-z0-9_]{0,39}", key, re.ASCII) and type(row) is dict
    group, kind, state, attributes = (row[name] for name in ("group", "kind", "state", "attributes"))
    assert group in (HOME_GROUPS if home else ROOM_GROUPS)
    assert set(row) <= _ANYWHERE | (_HOME_FIELDS.get(group, set()) if home else _ROOM_FIELDS)
    _text(row["label"], 120)
    _text(kind, 40)
    assert state is None or (type(state) is str and _short(state) and state not in ("unavailable", "unknown"))
    assert all(type(row.get(name, False)) is bool for name in _FLAGS)
    assert not row.get("unknown") or (state is None and set(attributes) <= {"device_class"})

    assert set(attributes) <= ATTRIBUTE_KEYS | {"last_changed", "recurring"}
    for value in attributes.values():
        assert type(value) in (str, int, float, bool) and (type(value) is not str or _short(value))
        assert type(value) is str or (math.isfinite(value) and abs(value) <= 1e15)
    if "last_changed" in attributes:
        assert (group, kind) == ("garage", "cover") and state in ("open", "opening", "closed", "closing")
        _second(attributes["last_changed"])
    assert "recurring" not in attributes or (group == kind == "calendar" and attributes["recurring"] is True)
    if kind == "media_player":
        assert "volume_level" not in attributes or 0 <= attributes["volume_level"] <= 1
    if kind == "weather" and "humidity" in attributes:
        assert type(attributes["humidity"]) in (int, float) and 0 <= attributes["humidity"] <= 100

    # What a row carries besides its reading comes from its own publisher, and never stands beside a missing reading.
    # A day off is the exception: the school listings stay, without a summary of their own. The rest names only a place.
    if own := (set(row) & _HOME_FIELDS.get(group, set())) - {"past"} if home and group not in ("timers", "health") else set():
        assert kind == _PUBLISHERS.get(group, "sensor")
        assert state is not None or group in ("lunch", "schedule", "calendar") or own <= {"expectUnlocked", "garageCamera", "cameraName", "members", *(["details"] if kind == "climate" else [])}
    if "forecast" in row:
        _forecast(row["forecast"])
    assert ("sky" in row) == (group == kind == "weather" and bool(state)) or not home
    if "sky" in row:
        _sky(row)
    if "more" in row:
        _more(row["more"])
    if "old" in row:
        _plain(row["old"], 24)
    if "agenda" in row:
        _calendar_card(row["agenda"])
    if "week" in row:
        _stand_in(row["week"])
    if "notices" in row:
        _notices(row["notices"])
    assert "idleArt" not in row or ("notices" not in row and _REVISION.fullmatch(row["idleArt"]))
    if "countdowns" in row:
        _countdowns(row["countdowns"])
    if "movieRows" in row:
        assert state in ("ok", "partial")
        _movies(row)
    if group == "board":
        assert state == "ok" or not {"boardFrame", "boardStatus"} & set(row)
        _board(row)
    if group == "photos":
        _photos(row)
    if group in ("lunch", "schedule"):
        _school(row)
    _art(row)
    # In a room only a player has a picture, and only of what it plays.
    assert home or "art" not in row or (kind == "media_player" and state in ("playing", "paused", "buffering"))
    if "track" in row:  # Also how far that is: when it would have begun, or where it stands. A stream has none.
        name = "from" if state == "playing" else "at"
        assert kind == "media_player" and state in ("playing", "paused", "buffering") and set(row["track"]) == {name, "of"}
        place, whole = row["track"][name], row["track"]["of"]
        assert type(whole) is int and 1 <= whole <= 360_000 and type(place) in (int, float) and math.isfinite(place)
        assert type(place) is int if state == "playing" else 0 <= place <= whole
    assert "pending" not in row or (
        kind == "lock" and row["pending"] in ("locking", "unlocking", "error") and state in ("locked", "unlocked"))
    assert "timerSlot" not in row or (row["timerSlot"] in (1, 2, 3) and kind in ("timer", "input_boolean"))
    if kind == "climate":
        _climate(row)
    _said(row)
    _facts(row)
    assert "members" not in row or kind == "climate"
    if "healthReport" in row:
        _health(row)
    # The display counts the heartbeat's age from this alone, and calls it unknown without it.
    dated = re.fullmatch(r"20\d\d-\d\d-\d\d \d\d:\d\d:\d\d", state or "", re.ASCII)
    assert ("beat" in row) == (home and kind == "input_datetime" and group == "health" and dated is not None)
    if "beat" in row:
        _whole(row["beat"], 946_684_800, 4_102_444_800)
    # Whose past the display may ask for. This house's displays only look: they get measured values alone, and no power.
    if "past" in row:
        assert row["past"] is True and not home
        assert kind in ("climate", "weather") or (kind == "sensor" and attributes.get("device_class") == "temperature")
    assert "power" not in row
    if "yard" in row:
        _whole(row["yard"], 1, 19)
    if "roomOrder" in row:
        _whole(row["roomOrder"], 1, 128)
        assert re.fullmatch(r"[A-Za-z0-9 &,'()-]{0,48}", row["roomSection"])
    if "glanceLabel" in row:
        assert re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ()-]{0,25}", row["glanceLabel"])
        _whole(row["glanceOrder"], 1, 12)


def check_model(view: str, model: dict[str, Any]) -> None:
    for key, row in model.items():
        if key == "ringingSlots":
            assert view != "home" and len(set(row)) == len(row) and set(row) <= {1, 2, 3}
        else:
            check_row(view, key, row)
            assert not any(part in json.dumps(row) for part in _PICTURE_PARTS)
            assert all(model[member]["kind"] in ("sensor", "binary_sensor") for member in row.get("members", ()))
    # The sheet lists the newest changes of all checks together.
    assert sum(len(row.get("healthReport", {}).get("history", ())) for row in model.values() if type(row) is dict) <= 20


# --- hostile states and publications ----------------------------------------------------

_WEATHER = "weather.synthetic_house"
_NOTICE, _COUNTDOWN = "sensor.synthetic_notices", "sensor.countdown_status"
_MOVIES, _BOARD, _FETCHER = "sensor.media_dashboard_status", "sensor.vestaboard_configuration_status", "sensor.immich_fetcher_status"
_FRAME, _PICKER = "sensor.wall_display_photo_frame_status", "input_select.wall_display_photo_frame_image"
_SPEAKER, _DOOR, _CAMERA = "media_player.synthetic", "cover.synthetic_garage", "camera.garage_g5_dome_medium_resolution_channel"
_LOCKS = {f"lock.{name}": f"input_select.{helper}_lock_pending" for name, helper in (
    ("front_door_lock", "front_door"), ("side_door_lock", "side_door"), ("bulkhead_lock", "bulkhead"), ("mudroom_door_lock", "mudroom"))}
_TIMERS = [(f"timer.kitchen_timer_{n}", f"input_text.kitchen_timer_{n}_name", f"input_boolean.kitchen_timer_{n}_ringing") for n in (1, 2, 3)]
_CLIMATE = "climate.first_floor_ecobee"
_ALL = sorted(ATTRIBUTE_KEYS)
_DOMAINS = {
    "light": "lights", "switch": "switches", "climate": "climate", "sensor": "sensors", "binary_sensor": "sensors", "cover": "covers",
    "media_player": "media", "lock": "doors", "fan": "fans", "scene": "scenes",
}


def _binding() -> dict[str, Any]:
    home = [
        ("weather", _WEATHER), ("weather", "sensor.synthetic_outside"), ("music", _SPEAKER), ("notifications", _NOTICE),
        ("garage", _DOOR), ("garage", "binary_sensor.synthetic_contact"), *(("locks", entity) for pair in _LOCKS.items() for entity in pair),
        ("cameras", _CAMERA), ("climate", "climate.synthetic"), *(("climate", entity) for entity in (_CLIMATE, *FLOORS[_CLIMATE])), ("countdown", _COUNTDOWN), *(("timers", entity) for row in _TIMERS for entity in row),
        ("lunch", "sensor.synthetic_lunch"), ("lunch", "binary_sensor.synthetic_season"), ("schedule", "sensor.synthetic_schedule"), ("board", _BOARD), ("calendar", "calendar.synthetic"),
        ("movies", _MOVIES), ("photos", _FRAME), ("photos", _PICKER), ("photos", _FETCHER),
        ("health", "sensor.health_check_status"), ("health", "input_datetime.synthetic_beat"), ("health", "binary_sensor.synthetic_problem"),
    ]
    return {"version": 1, "views": {
        "home": [_item(f"home_{n}", entity, group, _ALL, "Garage G5 Dome" if entity == _CAMERA else f"Reading {n}") for n, (group, entity) in enumerate(home)],
        **{view: [
            _item(f"room_{at}_{n}", entity, _DOMAINS[entity.partition(".")[0]], _ALL, f"Reading {n}")
            for n, entity in enumerate(sorted(_room(view)))
        ] for at, view in enumerate(VIEW_IDS[1:])},
    }}


def _room(view: str) -> set[str]:
    """Everything a table of the gateway names in this room, and one of each kind that none does."""
    cards = {entity for room, entity in _ROOM_CARDS if room == view}
    lights = _FRONT_YARD_POSITIONS if view == "rooms/front-yard" else ()
    presets = {name for (room, scene), (shade, _, _) in SHADE_PRESETS.items() if room == view for name in (scene, shade)}
    return cards | presets | set(references(view)) | set(lights) | {
        "sensor.synthetic_outside", _SPEAKER, _DOOR, "lock.front_door_lock", "climate.synthetic", "scene.synthetic",
        "binary_sensor.synthetic_contact", "fan.synthetic", "switch.synthetic", "light.synthetic",
    }


_STATES = {
    "weather": ["sunny", "clear-night", "partlycloudy"], "media_player": ["playing", "paused", "idle", "off", "buffering"],
    "cover": ["open", "closed", "opening", "closing"], "lock": ["locked", "unlocked", "locking", "jammed"],
    "climate": ["heat", "cool", "off", "heat_cool"], "timer": ["idle", "active", "paused"], "input_boolean": ["on", "off"],
    "binary_sensor": ["on", "off"], "calendar": ["on", "off"], "input_datetime": ["2026-12-15 12:00:00"], "scene": ["2026-12-15T16:00:00+00:00"],
    "input_select": ["locking", "unlocking", "error", "none"],
}
_PUBLISHED = {
    _NOTICE: ["2 notifications", "0 notifications", "on"], _COUNTDOWN: ["3 countdowns", "idle"], _MOVIES: ["ok", "partial", "error"],
    _BOARD: ["ok", "error"], _FRAME: ["playing", "paused", "idle"], _PICKER: ["photo_0001.jpg"], _FETCHER: ["idle", "fetching", "error"],
    "sensor.health_check_status": ["ok", "critical", "warning"],
}
_COVER, _OWN_COVER = "0123456789abcdef", "/api/media_player_proxy/media_player.synthetic?token=picture-token&cache=0123456789abcdef"
# No player's picture is read from any of these. The first three name a place that is not this one's own cover.
_FOREIGN: tuple[object, ...] = (
    "https://pictures.example.test/cover.jpg?token=picture-token", "//pictures.example.test" + _OWN_COVER,
    _OWN_COVER.replace("synthetic", "neighbour"), "https://pictures.example.test" + _OWN_COVER,
    _OWN_COVER.replace("media_player.synthetic", "media_player.synthetic/../../states"), _OWN_COVER + "&next=//pictures.example.test",
    _OWN_COVER.replace("picture-token", "picture-token" * 40), _OWN_COVER.replace(_COVER, "picture-token"), _OWN_COVER + "\n",
    _OWN_COVER.replace("media_player_proxy", "camera_proxy"), "/local/pictures/cover.jpg", "data:image/png;base64,AAAA", _COVER, [_OWN_COVER], 7, "",
)
_PICTURE_PARTS = ("pictures.example", "picture-token", "_proxy", "neighbour", _COVER)
_NUMBERS: tuple[object, ...] = (0, -1, 1, 21, 101, 1.5, -0.0, 1441, 100_001, 1e15, 1e16, 1e308, 2**40, 2**70, "21", "0x10", " 21 ", "nan", True, None)
_WALLS = ("2026-12-15T11:59:00", "2026-12-14T09:00:00", "2026-12-15T12:04:00")
_LONG = tuple("Long name " * (length // 10) for length in (30, 50, 90, 130, 170, 260, 600, 5000))


class _House:
    """One made-up house. Most of its values are what a real one sends and the rest are not."""

    def __init__(self, seed: int) -> None:
        self.rng = random.Random(seed)
        self.entities = sorted({item["entity"] for items in _binding()["views"].values() for item in items})

    def pick(self, good: Any, odd: Any = _ODD, chance: float = 0.07) -> Any:
        return self.rng.choice(odd if self.rng.random() < chance else good)

    def word(self) -> Any:
        return self.pick([f"{text} {self.rng.randint(1, 99)}" for text in _GOOD], self.rng.choice((_ODD, _LONG)), 0.16)

    def state(self, entity: str) -> str:
        if entity.startswith("input_text."):
            return str(self.word())[:255]
        good = _PUBLISHED.get(entity) or _STATES.get(entity.partition(".")[0], ["21.4", "Word", "word_two"])
        return str(self.pick(good, ("unavailable", "unknown", "", " ", "none", "None", "a\nb", "x" * 255, "x" * 256, "Name " * 40, "\U0001f3a8" * 255, "<b>"), 0.2))

    def attributes(self) -> dict[str, Any]:
        rng, found = self.rng, {}
        for key in (*_ALL, *sorted(TRACK_KEYS)):
            if rng.random() < 0.7:
                good: list[Any] = [self.word()]
                if key.endswith(("_time", "finishes_at")):
                    good = ["2026-12-15T17:05:00+00:00", "2026-12-16 08:00:00", "2026-12-16"]
                elif key == "device_class":
                    good = ["door", "garage_door", "temperature", "timestamp", "lock", "plug"]
                elif key == "unit_of_measurement":
                    good = ["°F", "%", "lx", "W"]
                elif key == "media_position_updated_at":
                    good = ["2026-12-15T17:05:00.5+00:00", "2026-12-15T12:05:00-05:00"]
                elif key == "volume_level":
                    good = [0, 0.25, 1, 1.01]
                elif key not in ("media_title", "media_artist", "message", "hvac_action", "remaining", "duration"):
                    good = [3, 70.5, 21]
                found[key] = self.pick(good, (*_ODD, *_NUMBERS), 0.15)
        return found

    def flaps(self) -> str:
        """The Board's own text: 6 lines of 22, a coloured flap as an emoji. Now and then one is none or too many."""
        return "\n".join("".join(self.pick("A7 ?°🟥⬜■", "aé<🎨\n", 0.0005) for _ in range(22)) for _ in range(self.pick([6], [0, 5, 7])))

    def rows(self, make: Any, most: int = 5) -> Any:
        return self.pick([[make() for _ in range(self.rng.choice([0, 1, 3, most]))]], chance=0.04)

    def notice(self) -> Any:
        return self.pick([{
            "text": self.word(), "priority": self.pick([1, 50], _NUMBERS), "created_at": self.pick([1_765_800_000, 1_765_800_000.5], _NUMBERS),
            "expires_at": self.pick([1_765_900_000, 1_765_700_000], _NUMBERS), "hidden": self.pick([False], (True, "yes", 1)),
            "image_url": self.pick(["/local/dashboard-notify/synthetic_1765700020.png?v=1765700021", None]),
        }])

    def countdown(self) -> Any:
        style = {"color": self.pick(["#FFCC00", "#ffffff"]), "text_shadow": self.pick([True, False]), **{
            name: self.pick([25, 30, 40], _NUMBERS) for name in ("font_size", "title_font_size", "position_y", "title_position_y")}}
        return self.pick([{
            "id": "11111111-2222-4333-8444-555555555555", "title": self.word(), "subtitle": self.pick([self.word(), "", None]),
            "countdown_text": self.pick(["3D 4H 5M", "NOW", " NOW ", ""]), "target_datetime": self.pick(["2026-12-24T18:00", "2026-12-24T18:00:00", "2026-02-30T18:00"]),
            "text_style": self.pick([style, None]), "hidden": self.pick([False], (True, "yes")),
        }])

    def movie(self) -> Any:
        return self.pick([{
            "id": self.rng.randint(1, 9), "title": self.word(), "year": self.pick([2026, "1999", None], _NUMBERS), "runtime_min": self.pick([95, None], _NUMBERS),
            "poster_url": self.pick(["/local/media-dashboard/posters/tmdb-1001.jpg?t=1765700000", None]), "genres": self.word(), "director": self.word(),
            "tagline": self.word(), "subtitle": self.word(), "certification": self.pick(["PG", None]), "release_date": self.pick(["2026-12-18"], ("2026-02-30", "0999-01-01", 7)), "has_showtimes": self.pick([True, False]),
            "tmdb_score": self.pick([7.1, 10, 0.04], _NUMBERS), "imdb_rating": self.pick([8.25, None], _NUMBERS), "rt_critics": self.pick([90, 100], (0, 101, *_NUMBERS)),
            "rt_audience": self.pick([1, None], _NUMBERS), "revenue": self.pick([10, 99_999_999_999], (10**11, *_NUMBERS)), "liked": self.pick([True, False]),
        }])

    def published(self, entity: str) -> dict[str, Any]:
        rng = self.rng
        if entity == _NOTICE:
            return {"notifications": self.rows(self.notice, 60), "active_index": self.pick([0, 1, None], _NUMBERS), "paused": self.pick([True, False]),
                    "placeholder_url": self.pick(["/local/dashboard-notify/no_notifications_1765700001.png", None])}
        if entity == _COUNTDOWN:
            rows = self.rows(self.countdown, 90)
            return {"countdowns": rows, "active_countdown": self.pick([rows[0] if isinstance(rows, list) and rows else None])}
        if entity == _MOVIES:
            return {"categories": self.pick([{slug: self.rows(self.movie, 30) for slug in ("in_theaters", "plex_movies", "plex_shows", "coming_soon", "other")}])}
        if entity == _BOARD:
            codes = [[self.pick([0, 1, 27, 63, 70], (43, 71, -1, "1", None), 0.0005) for _ in range(22)] for _ in range(6)]
            return {
                "current_frame": self.pick([json.dumps(codes)]), "current_source": self.pick(["user", "weather_schedule", "secret_plan", "none"]),
                "current_ttl_expires": self.pick(["2026-12-15T18:00:00Z", None]), "sleeping": self.pick([True, False]), "sleep_end": self.pick(["07:00", "23:59:00"]),
                "current_frame_write": self.pick(["written", "trying", "asleep", "secret", None]),
                "queue_sequence": self.rows(lambda: {"seq": 1, "zone": "pending", "source": "user", "est_display_in_s": self.pick([60], _NUMBERS)}, 1),
                "automations": self.rows(lambda: {"id": self.pick(["weather_schedule", "secret"]), "enabled": self.pick([True, False]), "next_fire_time": self.pick([1_765_900_000, None], _NUMBERS)}),
            }
        if entity == PUBLISHER:
            return {"checkers": self.pick([{name: self.checker() for name, _, _ in _CHECKERS if rng.random() < 0.3}])}
        if entity.startswith("climate."):
            return {
                "supported_features": self.pick([1, 3, 27, 411], _NUMBERS), "hvac_modes": self.pick([["heat", "off", "cool", "heat_cool"], ["auto", "off"], ["heat"]]),
                "preset_modes": self.pick([["away", "home", "sleep", "away_indefinitely"], [], ["home", "away", "away"]]), "fan_modes": self.pick([["auto", "on"]]),
                "preset_mode": self.pick(["home", "temp", "ventilatorLow"]), "fan_mode": self.pick(["auto"]), "climate_mode": self.word(),
                "min_temp": self.pick([44.6, 45], _NUMBERS), "max_temp": self.pick([95, 92.5], _NUMBERS), "target_temp_step": self.pick([0.5, 1], _NUMBERS),
                "equipment_running": self.pick(["", "compCool1,fan", "auxHeat1"]), "fan_min_on_time": self.pick([0, 20], _NUMBERS),
                "active_sensors": self.pick([[f"Room {n}" for n in range(rng.choice([1, 3, 24, 30]))]]),
            }
        if entity == _FRAME:
            return {"image_url": self.pick(["/local/photo-frame/live/7/photo_0002.jpg", None]), "displaying_filter_name": self.word()}
        if entity == _PICKER:
            return {"options": self.pick([[f"photo_{n:04}.jpg" for n in range(rng.choice([1, 3, 7, 40]))], None])}
        if entity == _FETCHER:
            return {"last_fetch": self.pick(["2026-12-15T04:00:00.5+00:00", None]), "next_fetch": self.pick(["2026-12-16T04:00:00-05:00", None]),
                    "last_fetch_count": self.pick([0, 12], _NUMBERS, 0.3)}
        if entity == _SPEAKER:
            return {"is_volume_muted": self.pick([True, False]), "entity_picture": self.pick([_OWN_COVER, None], _FOREIGN, 0.3),
                    **({"entity_picture_local": self.pick([_OWN_COVER, None], _FOREIGN, 0.3)} if rng.random() < 0.5 else {})}
        return {}

    def check(self) -> Any:
        return self.pick([{
            "name": self.word(), "status": self.pick(["ok", "ok", "warning", "critical", "degraded"]), "last_changed": self.pick(_WALLS),
            "detail": self.pick([self.word(), "ok", "queue_remaining=3", "humidity: 61.2 (below warning 62)", None]),
        }])

    def alert(self) -> Any:
        rng = self.rng
        kind, states = rng.choice([
            ({"is_mute_event": True}, ("muted", "unmuted")), ({"is_repair_event": True}, _REPAIRS), ({}, ("ok", "critical", "unknown", "x")),
            ({"is_note_event": True, "detail": self.word()}, ("agent", "note"))])
        return self.pick([{
            **kind, "timestamp": self.pick(_WALLS), "check": self.word(), "from_status": self.pick(states), "to_status": self.pick(states),
            "previous_state_duration_s": self.pick([5, 90, 4000, None], _NUMBERS)}])

    def checker(self) -> Any:
        rng, rows = self.rng, self.rows(self.check, 25)
        good = sum(type(row) is dict and row.get("status") == "ok" for row in rows) if type(rows) is list else 0
        more, every = rng.choice([0, 3]), len(rows) if type(rows) is list else 0
        return self.pick([{
            "status": self.pick(["ok", "ok", "warning", "critical", "degraded"]), "last_check": self.pick(_WALLS), "checks": rows,
            "checks_summary": self.pick([{"total": every + more, "ok": good + more, "non_ok": every - good}, {"total": 2, "ok": 2, "non_ok": 0}]),
            "muted": self.pick([True, False, None]), "muted_until": self.pick([*_WALLS, None]), "alert_history": self.rows(self.alert, 60),
            "supports_repair": self.pick([True, "true"]), "repair_state": self.pick([{
                "status": self.pick(_REPAIRS), "auto_repair_enabled": self.pick([True, False, "true"]),
                "auto_repair_delay_min": self.pick([5, 60.0], _NUMBERS), "auto_repair_deadline": self.pick(_WALLS),
                "auto_repair_delay_bounds": self.pick([{"min": 1, "max": 60, "step": self.pick([1, 5], _NUMBERS)}, None]),
                "last_repair_attempt": self.pick([*_WALLS, None]),
                "detail": self.pick([self.word(), "Rate limited: 1 of 2, next allowed 2026-12-15T13:00:00", "Restarting; next retry at 12:30"]),
                "device_repairs": self.pick([{"Study": {"status": self.pick(_REPAIRS), "detail": self.word()}, "Porch": {}}, None]),
            }]),
        }])

    def forecast(self, make: Any) -> list[Any]:
        rows = [make(n) for n in range(1, self.rng.choice([1, 4, 12]))]
        for row in rows:
            for key in list(row):
                if self.rng.random() < 0.08:
                    row[key] = self.rng.choice((*_ODD, *_NUMBERS))
        return [self.pick([row]) for row in rows]


class _NoHistory:
    """Nobody asks for a past here. What the rows say of it is under test."""

    async def read(self, entity: str, start: int, attributes: bool) -> bytes:
        raise AssertionError(entity)


class _WireHarness(Harness):
    def __init__(self, house: _House) -> None:
        self.clock = FakeClock()
        self.ha: ForecastHA = ForecastHA({entity: house.state(entity) for entity in house.entities if house.rng.random() < 0.97})
        for entity in self.ha.states:
            self.ha.attributes[entity] = {**house.attributes(), **house.published(entity)}
            self.ha.last_changed[entity] = house.pick([1_765_800_000.25, 1_765_800_000], (*_NUMBERS, "soon"))
        if house.rng.random() < 0.5:
            self.ha.states[SHOWN] = house.flaps()
        self.ha.states["sun.sun"] = house.pick(["above_horizon", "below_horizon"], ("unavailable", "night"))
        self.ha.attributes["sun.sun"] = {key: house.pick(["2026-12-16T12:05:00+00:00"]) for key in ("next_rising", "next_setting")}
        self.ha.initial = house.forecast(day)
        self.ha.hours = house.forecast(hour)
        self.config = make_config(load_policy(_binding()))
        self.gateway = Gateway(self.config, transport=self.ha, clock=self.clock, rng=random.Random(7), wall=lambda: _NOW)
        self.app = create_app(self.gateway)
        mount_room_history(self.app, self.gateway, _NoHistory())
        self.clients: list[PanelClient] = []


def _apply(model: dict[str, Any], messages: list[dict[str, Any]]) -> dict[str, Any]:
    for message in messages:
        if message["type"] == "snapshot":
            model = dict(message["model"])
        elif message["type"] == "diff":
            model = {key: value for key, value in {**model, **message["changes"]}.items() if key not in message["removed"]}
    return model


@asynccontextmanager
async def _notes(*, shown: bool) -> AsyncIterator[None]:
    with patch("panel_gateway.gateway.hide_notes") if shown else nullcontext():
        yield


async def _sent(seed: int) -> list[tuple[str, dict[str, Any]]]:
    """What Home and one of the rooms are sent, first at once and then as states change.

    These displays only look, so they never read a note. Every second house shows them as a wall does.
    """
    house, sent = _House(seed), []
    async with _WireHarness(house) as h, _notes(shown=seed % 2 == 1):
        for view in ("home", VIEW_IDS[1 + seed % (len(VIEW_IDS) - 1)]):
            client = await h.client(view=view)
            model = _apply({}, client.drain())
            sent.append((view, model))
            for entity in house.rng.sample(house.entities, 6):
                h.ha.set_state(entity, house.state(entity))
            model = _apply(model, await h.tick(client, 1))
            sent.append((view, model))
    return sent


@async_test
async def test_every_row_of_a_hostile_house_leaves_whole_and_bounded() -> None:
    seen: Counter[str] = Counter()
    for seed in range(120):
        for view, model in await _sent(seed):
            try:
                check_model(view, model)
            except AssertionError as error:
                raise AssertionError(f"house {seed}, {view}: {error}") from error
            for row in model.values():
                seen.update(list(row) if type(row) is dict else ())
                seen["°"] += "°" in row.get("boardFrame", "")
                seen["a note"] += any(event.get("note", _HIDDEN) != _HIDDEN for event in row.get("healthReport", {}).get("history", ()))
                seen.update("health " + name for name in row.get("healthReport", ()))
                seen.update("fact " + name for movie in row.get("movieRows", ()) for name in movie.get("details", ()))
    # A contract that nothing reaches proves nothing, so every field must have left at least once.
    # The school fields and a room's levels have publications and tests of their own.
    # The mark for a reading of power leaves for a wall display only (test_room_history.py).
    apart = {"schoolDays", "lunchMenus", "scheduleGlance", "scheduleCycle", "scheduleSheet", "details", "power"}
    assert not {field for field in set().union(_ANYWHERE, _ROOM_FIELDS, {"°", "a note", *("health " + name for name in _REPORT), *("fact " + name for name in (*_FACTS, *_FACT_SHAPES))}, *_HOME_FIELDS.values()) - apart if not seen[field]}


@pytest.mark.parametrize("view", ["home", "rooms/study-foyer"])
@async_test
async def test_a_playing_track_changes_its_row_only_when_somebody_moves_it(view: str) -> None:
    def song(at: float, since: str, state: str = "playing", **more: object) -> tuple[str, dict[str, object]]:
        return state, {"media_title": "Song", "media_position": at, "media_position_updated_at": since, "media_duration": 245.6, **more}

    def tracks(model: dict[str, Any]) -> list[object]:
        return [row.get("track") for row in model.values() if row["attributes"].get("media_title") == "Song"]

    start = 1797354000  # 2026-12-15T17:00:00Z
    async with _WireHarness(_House(1)) as h:
        def report(state: str, attributes: dict[str, object]) -> None:
            h.ha.push_raw_event({"c": {_SPEAKER: {"+": {"s": state, "a": attributes}}}})

        h.ha.states[_SPEAKER], h.ha.attributes[_SPEAKER] = song(61.2, "2026-12-15T17:01:01.2+00:00")
        client = await h.client(view=view)
        model = _apply({}, client.drain())
        assert tracks(model) == [{"from": start, "of": 245}]
        # The player reports once more, thirty seconds on. Nobody is woken for that.
        report(*song(91.4, "2026-12-15T17:01:31.3+00:00"))
        assert not [message for message in await h.tick(client, 1) if message["type"] == "diff"]
        for state, attributes, row in (
            (*song(200, "2026-12-15T17:01:40+00:00"), {"from": start + 100 - 200, "of": 245}),
            (*song(200.04, "2026-12-15T17:01:40+00:00", "paused"), {"at": 200.0, "of": 245}),
            (*song(900, "2026-12-15T17:01:40+00:00", "buffering"), {"at": 245, "of": 245}),
            (*song(3, "2026-12-15T17:01:40+00:00", media_duration=None), None),
        ):
            report(state, attributes)
            model = _apply(model, await h.tick(client, 1))
            assert tracks(model) == [row]


@pytest.mark.parametrize("view", ["home", "rooms/study-foyer"])
@async_test
async def test_a_players_picture_is_its_own_cover_or_none(view: str) -> None:
    async def art(**pictures: object) -> object:
        async with _WireHarness(_House(1)) as h:
            h.ha.states[_SPEAKER], h.ha.attributes[_SPEAKER] = "playing", {"media_title": "Song", **pictures}
            messages = (await h.client(view=view)).drain()
        assert not any(part in json.dumps(messages) for part in _PICTURE_PARTS)
        (row,) = [row for row in _apply({}, messages).values() if row["kind"] == "media_player" and row["attributes"].get("media_title") == "Song"]
        return row.get("art")

    own = photo_revision(f"/api/media_player_proxy/{_SPEAKER}?cache={_COVER}")
    assert await art(entity_picture=_OWN_COVER) == own
    # Home Assistant's own copy is the one shown. The other then stands on the player's service.
    assert await art(entity_picture_local=_OWN_COVER, entity_picture=_FOREIGN[0]) == own
    for picture in _FOREIGN:
        assert await art(entity_picture=picture) is None, picture
        assert await art(entity_picture_local=picture) is None, picture
