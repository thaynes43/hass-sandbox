"""Project the published school schedule into a bounded panel detail."""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import date, datetime, timedelta

from .summaries import _SCHOOL_ZONE, _InvalidField, _plain, _schedule_visible

_ID_IN_TEXT = re.compile(
    r"\b(?:[a-z_][a-z0-9_]*\.[a-z0-9_]+|"
    r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}|"
    r"[0-9]{1,3}(?:\.[0-9]{1,3}){3})\b",
    re.ASCII | re.IGNORECASE,
)
_TEXT_UNITS = 512


def _row(value: object) -> Mapping[str, object]:
    return value if isinstance(value, Mapping) else {}


def _display_text(value: object) -> str:
    try:
        text = _plain(value, optional=True)
    except _InvalidField:
        return ""
    return "" if _ID_IN_TEXT.search(text) else text


def _class_names(classes: object) -> str:
    if not isinstance(classes, list) or len(classes) > 32:
        return ""
    names: dict[str, None] = {}
    for raw_class in classes:
        school_class = _row(raw_class)
        if not _schedule_visible(school_class):
            continue
        name = _display_text(school_class.get("short")) or _display_text(
            school_class.get("course")
        )
        if name:
            names[name] = None
    return ", ".join(names)


def _bounded_text(text: str) -> str:
    encoded = text.encode("utf-16-le")
    if len(encoded) <= _TEXT_UNITS * 2:
        return text
    return (
        encoded[: (_TEXT_UNITS - 1) * 2].decode("utf-16-le", errors="ignore").rstrip()
        + "…"
    )


def schedule_week(
    attrs: Mapping[str, object],
    *,
    now: datetime,
    source_state: str | None,
    season: bool,
) -> list[dict[str, str]]:
    """Return usable published rows in the next seven New York calendar dates."""
    if not season or source_state not in ("ok", "partial") or now.utcoffset() is None:
        return []
    try:
        today = now.astimezone(_SCHOOL_ZONE).date()
    except (ValueError, OverflowError):
        return []

    days = _row(attrs.get("days"))
    cycle = _row(attrs.get("cycle"))
    summaries = (_row(attrs.get("today")), _row(attrs.get("next")))
    status = "partial" if source_state == "partial" else "normal"
    result: list[dict[str, str]] = []
    for offset in range(min(7, (date.max - today).days + 1)):
        stamp = (today + timedelta(days=offset)).isoformat()
        published = _row(days.get(stamp))
        matching = [entry for entry in summaries if entry.get("date") == stamp]
        if not _schedule_visible(published) or any(not _schedule_visible(entry) for entry in matching):
            continue
        day: int | None = None
        note = ""
        for entry in (published, *matching):
            number = entry.get("day")
            if day is None and type(number) is int and 1 <= number <= 6:
                day = number
            note = note or _display_text(entry.get("note"))

        classes = published.get("classes")
        for entry in matching:
            if classes is None or classes == []:
                classes = entry.get("classes")
        # A populated date-specific list is authoritative even when all its classes are hidden.
        if day is not None and (classes is None or classes == []):
            classes = cycle.get(str(day))
        names = _class_names(classes)
        if day is not None or names or note:
            result.append(
                {
                    "date": stamp,
                    "title": f"Day {day}" if day is not None else "Schedule",
                    "text": _bounded_text(
                        " — ".join(part for part in (names, note) if part)
                    ),
                    "status": status,
                }
            )
    return result
