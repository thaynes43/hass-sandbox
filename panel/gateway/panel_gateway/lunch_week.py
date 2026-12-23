"""Project the selected schools' reported menus into bounded display rows."""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Mapping
from datetime import date, datetime

from panel_gateway.summaries import (
    _MAX_SCHOOLS,
    _SCHOOL_ZONE,
    _array,
    _lunch_date,
    _menu,
    _object,
    _plain,
    _schedule_visible,
    _visible,
)

_MAX_ROWS = 28
_ID_IN_TEXT = re.compile(
    r"\b(?:[a-z_][a-z0-9_]*\.[a-z0-9_]+|[a-f0-9]{24})\b",
    re.ASCII | re.IGNORECASE,
)


def _selected_schools(selection: str | None) -> set[str]:
    if not isinstance(selection, str) or len(selection) > 2048:
        return set()
    names: set[str] = set()
    for name in _array(json.loads(selection), _MAX_SCHOOLS):
        cleaned = _plain(name)
        if name != cleaned:
            return set()
        names.add(cleaned)
    return names


def _fits(text: str, limit: int) -> bool:
    return (
        bool(text)
        and _ID_IN_TEXT.search(text) is None
        and len(text.encode("utf-16-le")) <= limit * 2
    )


def _reported_date(day: Mapping[str, object]) -> date:
    year, month, number = day.get("year"), day.get("month"), day.get("day")
    if type(year) is not int or type(month) is not int or type(number) is not int:
        raise ValueError
    if not 1 <= year <= 9999 or not 1 <= month <= 12 or not 1 <= number <= 31:
        raise ValueError
    return date(year, month, number)


def _school_menus(raw_days: object, today: date) -> dict[date, dict[str, str]]:
    menus: dict[date, dict[str, str]] = {}
    seen: set[date] = set()
    for raw_day in _array(raw_days, 128):
        try:
            day = _object(raw_day)
            stamp = _reported_date(day)
            if not 0 <= (stamp - today).days < 7:
                continue
            if stamp in seen:
                menus.pop(stamp, None)
                continue
            seen.add(stamp)
            if not _visible(day):
                continue
            items = [_object(item) for item in _array(day.get("items", []), 64)]
            visible_items = [item for item in items if _visible(item)]
            menu_day: dict[str, object] = {
                "year": stamp.year,
                "month": stamp.month,
                "day": stamp.day,
                "notice": day.get("notice"),
                "items": visible_items,
            }
            menu_lines: list[str] = []
            text = _menu({"days": [menu_day]}, stamp, menu_lines=menu_lines)
            if text and not _ID_IN_TEXT.search(text):
                encoded = text.encode("utf-16-le")
                if len(encoded) > 1024:
                    text = encoded[:1022].decode("utf-16-le", errors="ignore").rstrip() + "…"
                menu = {"text": text}
                lines = "\n".join(menu_lines)
                if _fits(lines, 512):
                    menu["menuLines"] = lines
                menus[stamp] = menu
        except ValueError:
            continue
    return menus


def lunch_week(
    attrs: Mapping[str, object],
    *,
    selection: str | None,
    now: datetime,
    source_state: str | None,
    season: bool,
) -> list[dict[str, str]]:
    """Return up to 28 reported rows for the next seven New York calendar days."""
    if season is not True or source_state not in ("ok", "error"):
        return []

    try:
        selected = _selected_schools(selection)
        if not selected:
            return []
        target = _lunch_date(attrs.get("show_tomorrow_after"), now).isoformat()
        today = now.astimezone(_SCHOOL_ZONE).date()
        raw_schools = _array(attrs.get("schools"), _MAX_SCHOOLS)
    except (ValueError, OverflowError, RecursionError):
        return []

    schools: list[tuple[str, Mapping[str, object]]] = []
    for raw_school in raw_schools:
        if isinstance(raw_school, Mapping):
            name = raw_school.get("name")
            if isinstance(name, str) and name in selected and _fits(name, 80):
                schools.append((name, raw_school))

    counts = Counter(name for name, _ in schools)
    rows: list[dict[str, str]] = []
    for name, school in schools:
        if counts[name] != 1 or not _visible(school):
            continue
        try:
            menus = _school_menus(school.get("days"), today)
        except ValueError:
            continue
        # Older publishers have no school-local freshness metadata. Preserve
        # their aggregate-state behavior; an explicit unrecognized status
        # cannot establish freshness. Never send timestamps/source fields.
        status = (
            "stale"
            if source_state == "error" or school.get("fetch_status", "ok") != "ok"
            else "normal"
        )
        rows.extend(
            {"date": stamp.isoformat(), "title": name, **menu, "status": status}
            for stamp, menu in menus.items()
        )

    # Reserve the cutoff date's rows, then restore the chronological display order.
    if len(rows) > _MAX_ROWS:
        rows.sort(key=lambda row: (row["date"] != target, row["date"]))
    return sorted(rows[:_MAX_ROWS], key=lambda row: row["date"])


_MAX_MENU_DAYS = 256  # Across all schools: two schools hold about 45 days each in two months.
_DAY_UNITS = 1024


def _clip(texts: list[str], room: int) -> tuple[list[str], int]:
    """Keep whole texts in order while they fit, then mark the first one that does not."""
    kept: list[str] = []
    for text in texts:
        encoded = text.encode("utf-16-le")
        if len(encoded) > room * 2:
            kept.append(encoded[: max(room - 1, 0) * 2].decode("utf-16-le", errors="ignore").rstrip() + "…")
            return kept, 0
        kept.append(text)
        room -= len(encoded) // 2
    return kept, room


def _menu_day(day: Mapping[str, object]) -> dict[str, object]:
    """One day's notice, options and shared items as published; raises when any visible part is unsafe."""
    notice = _plain(day.get("notice"), optional=True)
    options: list[str] = []
    includes: list[str] = []
    for raw_item in _array(day.get("items", []), 64):
        item = _object(raw_item)
        if not _visible(item):
            continue
        role = item.get("role")
        if role not in ("option", "includes"):
            raise ValueError
        (options if role == "option" else includes).append(_plain(item.get("name")))
    if any(_ID_IN_TEXT.search(text) for text in (notice, *options, *includes)):
        raise ValueError
    result: dict[str, object] = {}
    room = _DAY_UNITS
    for key, texts in (("notice", [notice] if notice else []), ("options", options), ("includes", includes)):
        if texts:
            kept, room = _clip(texts, room)
            result[key] = kept[0] if key == "notice" else kept
    return result


def _menu_days(raw_days: object) -> dict[date, dict[str, object]]:
    """Every dated menu the sensor holds. A day that cannot be read is marked, never shown as empty."""
    days: dict[date, dict[str, object]] = {}
    seen: set[date] = set()
    hidden: set[date] = set()
    for raw_day in _array(raw_days, 128):
        try:
            day = _object(raw_day)
            stamp = _reported_date(day)
        except ValueError:
            continue  # Without a date there is no place to mark.
        # A hidden copy withholds the date itself, even if a duplicate would
        # otherwise give it an unreadable marker or reveal another month.
        if not _visible(day):
            hidden.add(stamp)
            days.pop(stamp, None)
        if stamp in hidden:
            continue
        if stamp in seen:
            days[stamp] = {"unreadable": True}
            continue
        seen.add(stamp)
        try:
            menu = _menu_day(day)
        except ValueError:
            menu = {"unreadable": True}
        if menu:
            days[stamp] = menu
    return days


def lunch_menus(
    attrs: Mapping[str, object],
    *,
    selection: str | None,
    now: datetime,
    source_state: str | None,
    season: bool,
) -> dict[str, object] | None:
    """The schools' menus for every date the sensor already holds.

    Each selected school is listed even with no menus, so a blank is never
    mistaken for a missing school. A school nobody selected is marked ``other``:
    the sheet can open it like the dashboard's own popup, while the week and Home
    are about the selected ones. Only names, dates, text and a status leave the
    gateway: no menu IDs or fetch times.
    """
    if season is not True or source_state not in ("ok", "error"):
        return None
    try:
        selected = _selected_schools(selection)
        target = _lunch_date(attrs.get("show_tomorrow_after"), now)
        raw_schools = _array(attrs.get("schools"), _MAX_SCHOOLS)
    except (ValueError, OverflowError, RecursionError):
        return None

    published = [
        (raw["name"], raw) for raw in raw_schools
        if isinstance(raw, Mapping) and isinstance(raw.get("name"), str)
    ]
    counts = Counter(name for name, _ in published)
    # Only a visible publication can supply a display name. The selection
    # helper can also contain obsolete names or arbitrary text.
    by_name = dict(published)
    schools: list[dict[str, object]] = []
    dated: list[tuple[bool, int, int, date, dict[str, object]]] = []
    for name, school in by_name.items():
        other = name not in selected
        shown = _schedule_visible if other else _visible
        if not _fits(name, 80) or not all(shown(raw) for title, raw in published if title == name):
            continue
        status = "unavailable"
        if counts[name] == 1:
            try:
                days = _menu_days(school.get("days"))
            except ValueError:
                pass
            else:
                # A publisher without per-school freshness leaves only its aggregate state.
                fresh = source_state == "ok" and school.get("fetch_status", "ok") == "ok"
                status = "normal" if fresh else "stale"
                dated += [(other, abs((stamp - target).days), len(schools), stamp, menu) for stamp, menu in days.items()]
        if other and status == "unavailable":
            continue
        schools.append({"title": name, "status": status, "days": [], **({"other": True} if other else {})})
    # Keep missing schools distinct for the tabs. Hidden schools are in
    # by_name, so they never produce a placeholder or disclose their presence.
    number = 0
    for _missing in selected.difference(by_name):
        number += 1
        while f"Selected school {number}" in selected or f"Selected school {number}" in by_name:
            number += 1
        schools.append({"title": f"Selected school {number}", "status": "unavailable", "days": []})
    if all("other" in school for school in schools):
        return None

    # Past the cap the schools nobody selected go first, then the dates furthest from the target.
    dated.sort(key=lambda row: row[:4])
    rows: list[list[dict[str, object]]] = [[] for _ in schools]
    for _, _, index, stamp, menu in sorted(dated[:_MAX_MENU_DAYS], key=lambda row: row[3]):
        rows[index].append({"date": stamp.isoformat(), **menu})
    for school_row, days_row in zip(schools, rows, strict=True):
        school_row["days"] = days_row
    return {"target": target.isoformat(), "schools": schools}
