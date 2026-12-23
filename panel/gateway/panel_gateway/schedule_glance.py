"""Project the published school schedule into a compact Home glance (OP1043 H11).

The glance is at most two rows, in the publisher's ``today``, ``next`` order. Each row
is exactly ``{"date", "day", "note", "icons"}``: a New York civil date, a rotation day
1..6 or ``None``, a plain note of at most 80 UTF-16 code units or ``""``, and up to nine
known icon tokens. Every decision fails closed: when either published row cannot be
represented whole, the glance is omitted and the existing text summary and weekly
detail remain the panel's only schedule display.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import date, datetime, timedelta
from typing import TypedDict

from .summaries import _SCHOOL_ZONE, _InvalidField, _plain, _schedule_visible

_ID_IN_TEXT = re.compile(
    r"\b(?:[a-z_][a-z0-9_]*\.[a-z0-9_]+|"
    r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}|"
    r"[0-9]{1,3}(?:\.[0-9]{1,3}){3})\b",
    re.ASCII | re.IGNORECASE,
)
# The icons SchoolScheduleApp assigns from DEFAULT_ICON_RULES, without the "mdi:" prefix.
# tests/test_schedule_glance.py checks this set against the app's source.
KNOWN_ICONS = frozenset(
    {
        "food",
        "account-group",
        "drama-masks",
        "palette",
        "calculator-variant",
        "book-open-page-variant",
        "flask",
        "earth",
        "translate",
        "run",
        "heart-pulse",
        "cog",
        "laptop",
        "trumpet",
        "microphone-variant",
        "violin",
        "music",
        "library",
        "puzzle-outline",
    }
)
UNKNOWN_ICON = "school"
_ICON_PREFIX = "mdi:"
_MAX_ICONS = 9
_MAX_CLASSES = 32
_NOTE_UNITS = 80


class GlanceRow(TypedDict):
    date: str
    day: int | None
    note: str
    icons: list[str]


class _Omit(Exception):
    """The glance cannot be represented safely and whole."""


def _mapping(value: object) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise _Omit
    return value


def _day(value: object) -> int | None:
    if value is None:
        return None
    if type(value) is not int or not 1 <= value <= 6:
        raise _Omit
    return value


def _note(value: object) -> str:
    try:
        text = _plain(value, optional=True)
    except _InvalidField:
        raise _Omit from None
    if _ID_IN_TEXT.search(text) or len(text.encode("utf-16-le")) > 2 * _NOTE_UNITS:
        raise _Omit
    return text


def _name(school_class: Mapping[str, object]) -> str:
    for key in ("short", "course"):
        try:
            text = _plain(school_class.get(key), optional=True)
        except _InvalidField:
            continue
        if text and not _ID_IN_TEXT.search(text):
            return text
    return ""


def subject_icon(school_class: Mapping[str, object]) -> str:
    icon = school_class.get("icon")
    token = icon[len(_ICON_PREFIX):] if isinstance(icon, str) and icon.startswith(_ICON_PREFIX) else ""
    return token if token in KNOWN_ICONS else UNKNOWN_ICON


def _icons(classes: object) -> list[str]:
    if not isinstance(classes, list) or len(classes) > _MAX_CLASSES:
        raise _Omit
    icons: list[str] = []
    for raw_class in classes:
        school_class = _mapping(raw_class)
        if not _schedule_visible(school_class):
            continue
        # A visible class the glance could not stand behind by name is never dropped silently.
        if not _name(school_class):
            raise _Omit
        icons.append(subject_icon(school_class))
    if len(icons) > _MAX_ICONS:
        raise _Omit
    return icons


def _date(value: object) -> date:
    if not isinstance(value, str) or len(value) != 10:
        raise _Omit
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        raise _Omit from None
    if parsed.isoformat() != value:
        raise _Omit
    return parsed


def _published(value: object, attrs: Mapping[str, object], *, today: date, is_next: bool) -> GlanceRow | None:
    row = _mapping(value)  # the publisher always sends both; a missing one is unknown, not empty
    if not _schedule_visible(row):
        raise _Omit
    stamp = row.get("date")
    if stamp in (None, ""):
        # A dateless row ("No school days scheduled") has nothing to place.
        if any(row.get(key) not in (None, "", []) for key in ("day", "classes")):
            raise _Omit
        return None
    when = _date(stamp)
    # The publisher moves to the new date some seconds after midnight. Until then
    # its "today" is over and its "next" may be today; both are still true by date.
    turned = _mapping(attrs.get("today")).get("date") == (today - timedelta(days=1)).isoformat()
    if turned and not is_next:
        return None
    if (when < today if turned else when <= today) if is_next else (when != today):
        raise _Omit  # a stale or misplaced publication is never shown as current
    iso = when.isoformat()

    days = _mapping(attrs.get("days"))
    by_date = _mapping(days.get(iso, {}))
    if not _schedule_visible(by_date):
        raise _Omit

    numbers = {number for number in (_day(row.get("day")), _day(by_date.get("day"))) if number is not None}
    if len(numbers) > 1:
        raise _Omit
    day = numbers.pop() if numbers else None

    notes = {note for note in (_note(row.get("note")), _note(by_date.get("note"))) if note}
    if len(notes) > 1:
        raise _Omit  # one note would be lost
    note = notes.pop() if notes else ""

    # By date, then the matching summary, then the rotation. A populated list is
    # authoritative even when every class in it is hidden.
    classes = by_date.get("classes")
    if classes in (None, []):
        classes = row.get("classes")
    if classes in (None, []) and day is not None:
        classes = _mapping(attrs.get("cycle")).get(str(day))
    icons = [] if classes in (None, []) else _icons(classes)

    if day is None and not note and not icons:
        return None  # nothing published for the date: no row, never an implied "no school"
    return {"date": iso, "day": day, "note": note, "icons": icons}


def schedule_glance(
    attrs: Mapping[str, object],
    *,
    now: datetime,
    source_state: str | None,
) -> list[GlanceRow] | None:
    """Return the glance rows, or ``None`` when the glance must be omitted."""
    if source_state not in ("ok", "partial") or now.utcoffset() is None:
        return None
    try:
        today = now.astimezone(_SCHOOL_ZONE).date()
        rows = [
            row
            for row in (
                _published(attrs.get("today"), attrs, today=today, is_next=False),
                _published(attrs.get("next"), attrs, today=today, is_next=True),
            )
            if row is not None
        ]
    except (_Omit, ValueError, OverflowError, RecursionError):
        return None
    # A day off with no later school day listed is still a reading.
    return rows or None
