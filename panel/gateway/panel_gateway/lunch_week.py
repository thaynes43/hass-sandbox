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
