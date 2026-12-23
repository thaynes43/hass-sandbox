"""Project compact panel text from the nested attributes used by the HA cards."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from datetime import date, datetime, time, timedelta
from html import unescape
from zoneinfo import ZoneInfo

from panel_gateway.art_reference import (
    ART_KEY,
    IDLE_URL_KEY,
    IMAGE_URL_KEY,
    art_revision,
    idle_art,
    notice_art,
)
from panel_gateway.photo_reference import photo_revision

KEYS: dict[str, frozenset[str]] = {
    "countdown": frozenset({"active_countdown"}),
    "notifications": frozenset({"notifications", "active_index"}),
    "lunch": frozenset({"schools", "show_tomorrow_after"}),
    "schedule": frozenset({"today", "next"}),
}
# Read for the Schedule sheet only: the rotation day of each date, closures and the state of both sources.
SCHOOL_FACTS = frozenset({"dates", "closures", "sources"})

_INTERNAL_NAME = re.compile(r"\b[a-z_][a-z0-9_]*\.[a-z0-9_]+\b", re.ASCII | re.IGNORECASE)
_SCHOOL_ZONE = ZoneInfo("America/New_York")
_SUMMARY_LIMIT = 200
_TEXT_LIMIT = 1024
_MAX_NOTIFICATIONS = 128
_MAX_NOTICE_ROWS = 32
_NOTICE_TEXT_UNITS = 512
_MAX_NOTICE_PRIORITY = 100
_MAX_NOTICE_EPOCH = 4_102_444_800  # 2100-01-01 UTC, in seconds
_MAX_SCHOOLS = 32
_CUTOFF = re.compile(r"[0-9]{2}:[0-9]{2}:[0-9]{2}")
_UNSAFE_TEXT = re.compile(
    r"[<>]|//|(?<!\w)/[a-z0-9]|\b(?:https?|ftp|file|javascript|vbscript|data|mailto|tel|sms|blob|about|wss?):"
    r"|\b(?:[a-z0-9-]+\.)+[a-z]{2,63}\b",
    re.ASCII | re.IGNORECASE,
)
_SECRET = re.compile(
    r"\b(?:bearer\s+|(?:token|password|api[_ -]?key)\s*[:=]|secret(?:\s*=|:\S)"
    # A long run of letters and digits. A web address made of words is none.
    r"|(?=[a-z_-]{0,200}[0-9])(?=[0-9_-]{0,200}[a-z])[a-z0-9_-]{40,})",
    re.IGNORECASE | re.ASCII,
)
# Control and layout characters and lone surrogates, as the client's NOT_PLAIN. The joiners inside an emoji are text.
_NOT_TEXT = re.compile("[\x00-\x1f\x7f-\x9f\ud800-\udfff\u2028\u2029\u202a-\u202e\u2066-\u2069]")
_LINES = {ord("\n"): " ", ord("\t"): " "}
_NOTICE_ID = re.compile(
    r"\b(?:[a-f0-9]{24}|[a-f0-9]{32}|[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}"
    r"|[0-9]{1,3}(?:\.[0-9]{1,3}){3})\b",
    re.ASCII | re.IGNORECASE,
)


# DashboardNotify names a source after its detection or reminder. When that name is one short,
# ordinary word, such as "garage", a caption may use it: it tells a reader nothing internal. A
# name with a digit, capital, underscore, dot or hyphen, or one without a vowel or with five
# consonants in a row, is an identifier and still withholds the notice. So does any ``id``.
_PLAIN_SOURCE = re.compile(r"(?=[a-z]*[aeiouy])(?![a-z]*[^aeiouy]{5})[a-z]{3,12}", re.ASCII)


class _InvalidField(ValueError):
    """An attribute used by the summary is missing, malformed or unsafe."""


def _object(value: object) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise _InvalidField
    return value


def _array(value: object, limit: int) -> Sequence[object]:
    if not isinstance(value, list) or len(value) > limit:
        raise _InvalidField
    return value


def _plain(value: object, *, optional: bool = False) -> str:
    if value is None and optional:
        return ""
    if not isinstance(value, str) or len(value) > _TEXT_LIMIT:
        raise _InvalidField
    if value and (
        not value.isprintable()
        or _UNSAFE_TEXT.search(value)
        or unescape(value) != value
    ):
        raise _InvalidField
    cleaned = value.strip()
    if not cleaned and not optional:
        raise _InvalidField
    return cleaned


def family_text(value: object, *, lines: bool = False) -> str:
    """What someone at home typed for everyone at home to read, such as a countdown's title.

    It may be anything a person writes: "7 p.m.", a web address, "Mom & Dad" or "<3". Every reader
    shows it as text and nothing else. Only a credential, an internal ID or an address of a device
    is withheld, and what is no text at all, such as control characters.
    """
    if not isinstance(value, str):
        raise _InvalidField
    text = value if lines else value.replace("\t", " ").strip()
    if _NOT_TEXT.search(text.translate(_LINES) if lines else text) or _NOTICE_ID.search(text) or _SECRET.search(text):
        raise _InvalidField
    return text


def _countdown(attrs: Mapping[str, object]) -> str:
    active = _object(attrs.get("active_countdown"))
    if active.get("hidden", False) is not False or active.get("private", False) is not False:
        raise _InvalidField
    title = active.get("title")
    if isinstance(title, str) and len(title) > _TEXT_LIMIT:
        raise _InvalidField
    title = family_text(title)
    remaining = _plain(active.get("countdown_text"))
    if not title or _INTERNAL_NAME.search(remaining) or _NOTICE_ID.search(remaining):
        raise _InvalidField
    return f"{title} — {remaining}"


def _notification_source(attrs: Mapping[str, object]) -> tuple[Sequence[object], int]:
    notifications = _array(attrs.get("notifications"), _MAX_NOTIFICATIONS)
    index = attrs.get("active_index")
    if type(index) is not int or not 0 <= index < len(notifications):
        raise _InvalidField
    return notifications, index


def _notification_text(value: object) -> str:
    item = _object(value)
    private = item.get("private", False)
    if not _visible(item) or (private is not False and private != "false"):
        raise _InvalidField
    text = _plain(item.get("text"))
    if _INTERNAL_NAME.search(text) or _NOTICE_ID.search(text):
        raise _InvalidField
    for key in ("id", "source_id"):
        identifier = item.get(key)
        if not isinstance(identifier, str) or not 0 < len(identifier) <= len(text):
            continue
        if key == "source_id" and _PLAIN_SOURCE.fullmatch(identifier):
            continue
        if re.search(rf"(?<![\w-]){re.escape(identifier)}(?![\w-])", text, re.IGNORECASE):
            raise _InvalidField
    return text


def _notification(attrs: Mapping[str, object]) -> str:
    notifications, index = _notification_source(attrs)
    return _notification_text(notifications[index])


def _notice_epoch(value: object) -> int | None:
    if type(value) not in (int, float) or not isinstance(value, (int, float)):
        return None
    # NaN and infinities fail the bounds too, and an oversized integer is never made a float.
    return int(value) if 1 <= value <= _MAX_NOTICE_EPOCH else None


def _notice_metadata(item: Mapping[str, object]) -> dict[str, int]:
    """The published priority and lifetime, each only when well formed.

    ``DashboardNotifyApp`` publishes an integer ``priority`` and ``created_at`` and
    ``expires_at`` in epoch seconds. The deployed card shows a lifetime only when both
    times are there, so one alone, or an expiry before its creation, is no reading.
    """
    result: dict[str, int] = {}
    priority = item.get("priority")
    if type(priority) is int and 0 <= priority <= _MAX_NOTICE_PRIORITY:
        result["priority"] = priority
    created, expires = _notice_epoch(item.get("created_at")), _notice_epoch(item.get("expires_at"))
    if created is not None and expires is not None and created <= expires:
        result["createdAt"], result["expiresAt"] = created, expires
    return result


def notification_rows(attrs: Mapping[str, object]) -> list[dict[str, str | bool | int]]:
    """Project visible display text in publisher order, retaining a valid active row.

    A row whose published image is in the exact approved shape also carries ``art``, an
    opaque name for that image, and one with a readable priority or lifetime carries
    those numbers (see _notice_metadata); any other row is exactly ``{text, active}``.
    """
    try:
        notifications, active_index = _notification_source(attrs)
    except _InvalidField:
        return []

    rows: list[dict[str, str | bool | int]] = []
    for index, item in enumerate(notifications):
        active = index == active_index
        if len(rows) == _MAX_NOTICE_ROWS and not active:
            continue
        try:
            text = _notification_text(item)
        except _InvalidField:
            continue
        encoded = text.encode("utf-16-le")
        if len(encoded) > _NOTICE_TEXT_UNITS * 2:
            text = encoded[: (_NOTICE_TEXT_UNITS - 1) * 2].decode("utf-16-le", errors="ignore").rstrip() + "…"
        if len(rows) == _MAX_NOTICE_ROWS:
            rows.pop()  # Reserve the last row for a valid active item beyond the cap.
        row: dict[str, str | bool | int] = {"text": text, "active": active, **_notice_metadata(_object(item))}
        art = art_revision(notice_art(_object(item).get(IMAGE_URL_KEY)))
        if art is not None:
            row[ART_KEY] = art
        rows.append(row)
    return rows


def compact_notifications(raw: object) -> object:
    """The published list with any image path that is not the exact approved shape removed.

    Only that one field changes: order, length and every other field stay as published,
    so the active index and the text rules read the same list.
    """
    if not isinstance(raw, list):
        return raw
    return [
        {key: value for key, value in item.items() if key != IMAGE_URL_KEY}
        if isinstance(item, dict) and IMAGE_URL_KEY in item and notice_art(item[IMAGE_URL_KEY]) is None
        else item
        for item in raw
    ]


def notification_idle_art(attrs: Mapping[str, object]) -> str | None:
    """The opaque name of the publisher's picture for a time without notices, or ``None``."""
    path = idle_art(attrs.get(IDLE_URL_KEY))
    return None if path is None else photo_revision(path)


def notification_paused(attrs: Mapping[str, object]) -> bool | None:
    """The publisher's own carousel pause flag, only when it is a real boolean.

    ``DashboardNotifyApp`` publishes ``paused`` beside ``notifications``. Absent,
    string, numeric or null values are not a reading, so nothing is inferred.
    """
    paused = attrs.get("paused")
    return paused if type(paused) is bool else None


def _lunch_date(cutoff: object, now: datetime | None) -> date:
    if not isinstance(cutoff, str) or len(cutoff) != 8 or not _CUTOFF.fullmatch(cutoff):
        raise _InvalidField
    if now is None or now.utcoffset() is None:
        raise _InvalidField
    local = now.astimezone(_SCHOOL_ZONE)
    cutoff_time = time.fromisoformat(cutoff)
    weekday = local.weekday()
    if weekday >= 5:
        return local.date() + timedelta(days=7 - weekday)
    if local.time() >= cutoff_time:
        return local.date() + timedelta(days=3 if weekday == 4 else 1)
    return local.date()


def _visible(entry: Mapping[str, object]) -> bool:
    hidden = entry.get("hidden", False)
    hidden_on_calendar = entry.get("hide_on_calendars", "0")
    return (hidden is False or hidden == "false") and (
        hidden_on_calendar is False or hidden_on_calendar == "0"
    )


def _menu(
    school: Mapping[str, object], target: date, *, menu_lines: list[str] | None = None
) -> str:
    notice = ""
    items: Sequence[object] | None = None
    for raw_day in _array(school.get("days"), 128):
        day = _object(raw_day)
        year, month, number = day.get("year"), day.get("month"), day.get("day")
        if not _visible(day):
            # A hidden target withholds every copy, including a visible one
            # already read. Other hidden dates contribute nothing.
            if (year, month, number) == (target.year, target.month, target.day):
                return ""
            continue
        if type(year) is not int or type(month) is not int or type(number) is not int:
            raise _InvalidField
        if date(year, month, number) == target:
            if items is not None:
                raise _InvalidField
            items = _array(day.get("items", []), 64)
            notice = _plain(day.get("notice"), optional=True)

    options: list[str] = []
    included: list[str] = []
    for raw_item in items or ():
        item = _object(raw_item)
        if not _visible(item):
            continue
        role = item.get("role")
        name = _plain(item.get("name"))
        if role == "option":
            options.append(name)
        elif role == "includes":
            included.append(name)
        else:
            raise _InvalidField
    if not options:
        return notice
    if menu_lines is not None and len(options) > 1:
        if notice:
            menu_lines.append(notice)
        menu_lines.extend(f"{index}. {name}" for index, name in enumerate(options, 1))
        if included:
            menu_lines.append(f"Includes: {' & '.join(included)}")
    menu = ", ".join(options)
    if included:
        menu += f" with {', '.join(included)}"
    return f"{notice} — {menu}" if notice else menu


def _lunch(
    attrs: Mapping[str, object], selection: str | None, now: datetime | None
) -> tuple[str, bool]:
    if not isinstance(selection, str) or len(selection) > 2048:
        raise _InvalidField
    selected: set[str] = set()
    for name in _array(json.loads(selection), _MAX_SCHOOLS):
        cleaned = _plain(name)
        if name != cleaned:
            raise _InvalidField
        selected.add(cleaned)
    if not selected:
        return "", False

    target = _lunch_date(attrs.get("show_tomorrow_after"), now)
    parts: list[str] = []
    stale = False
    seen: set[str] = set()
    schools = [_object(raw) for raw in _array(attrs.get("schools"), _MAX_SCHOOLS)]
    # Check the whole publication before using a visible copy of a school.
    withheld = {
        name for school in schools
        if not _visible(school) and isinstance(name := school.get("name"), str)
    }
    for school in schools:
        name = school.get("name")
        if not isinstance(name, str) or len(name) > _TEXT_LIMIT:
            raise _InvalidField
        if name not in selected or name in withheld:
            continue
        if name in seen:
            raise _InvalidField
        seen.add(name)
        menu = _menu(school, target)
        if menu:
            parts.append(f"{name} — {menu}")
            stale |= school.get("fetch_status", "ok") != "ok"
    return (f"{target.isoformat()} · {' · '.join(parts)}" if parts else "", stale)


def _schedule_visible(entry: Mapping[str, object]) -> bool:
    """Use one disclosure rule for the schedule summary, weekly detail and icons."""
    private = entry.get("private", False)
    return _visible(entry) and (private is False or private == "false")


def _sheet_visible(entry: Mapping[str, object]) -> bool:
    """The rule for one class on the Schedule sheet.

    The publisher sets ``hidden`` on Lunch and Advisory so that the compact card can
    leave them out. The full timetable shows them, muted. The two private flags still
    withhold a class everywhere, and an unknown flag counts as private.
    """
    return is_quiet(entry) is not None and _schedule_visible({**entry, "hidden": False})


def is_quiet(entry: Mapping[str, object]) -> bool | None:
    """Whether the compact card leaves this class out. ``None`` when the mark is not one we know."""
    hidden = entry.get("hidden", False)
    if hidden is True or hidden == "true":
        return True
    return False if hidden is False or hidden == "false" else None


def _schedule_row(value: object, attrs: Mapping[str, object]) -> str:
    if value is None:
        return ""
    row = _object(value)
    day = row.get("day")
    if day is not None and (type(day) is not int or not 1 <= day <= 999):
        raise _InvalidField
    if not _schedule_visible(row):
        return ""
    note = _plain(row.get("note"), optional=True)
    if _INTERNAL_NAME.search(note):
        note = ""
    names: list[str] = []
    # AppDaemon publishes class lists separately from its today/next summaries.
    stamp = row.get("date")
    days = _object(attrs.get("days", {}))
    by_date = _object(days.get(stamp, {})) if isinstance(stamp, str) else {}
    # A malformed feed can repeat one date with conflicting privacy flags.
    # Match the weekly projection: a hidden copy suppresses that entire date.
    if stamp and any(
        isinstance(other, Mapping) and other.get("date") == stamp and not _schedule_visible(other)
        for other in (attrs.get("today"), attrs.get("next"))
    ):
        return ""
    if not _schedule_visible(by_date):
        return ""
    classes = by_date.get("classes") or row.get("classes") or []
    if not classes and day is not None:
        classes = _object(attrs.get("cycle", {})).get(str(day), [])
    for raw_class in _array(classes, 32):
        school_class = _object(raw_class)
        if not _schedule_visible(school_class):
            continue
        short = _plain(school_class.get("short"), optional=True)
        name = short or _plain(school_class.get("course"))
        if not _INTERNAL_NAME.search(name):
            names.append(name)

    raw_date = row.get("date")
    if raw_date in (None, "") and day is None and not names:
        return note
    if not isinstance(raw_date, str) or len(raw_date) != 10:
        raise _InvalidField
    parsed_date = date.fromisoformat(raw_date)
    if raw_date != parsed_date.isoformat():
        raise _InvalidField
    if day is None and not names and not note:
        return ""
    heading = f"{raw_date} Day {day}" if day is not None else raw_date
    return " — ".join(part for part in (heading, ", ".join(names), note) if part)


def summary(
    group: str,
    attrs: Mapping[str, object],
    *,
    selection: str | None = None,
    now: datetime | None = None,
    source_state: str | None = None,
) -> str | None:
    """Return bounded display text for a known group with usable source attributes."""
    keys = KEYS.get(group)
    if keys is None or (group != "schedule" and not keys.issubset(attrs)):
        return None
    stale_lunch = False
    try:
        match group:
            case "countdown":
                # "idle" means the publisher shows nothing; any cached active entry is stale.
                if source_state == "idle":
                    return None
                text = _countdown(attrs)
            case "notifications":
                text = _notification(attrs)
            case "lunch":
                text, stale_lunch = _lunch(attrs, selection, now)
            case "schedule":
                rows = (
                    _schedule_row(attrs.get("today"), attrs),
                    _schedule_row(attrs.get("next"), attrs),
                )
                text = " · ".join(row for row in rows if row)
            case _:
                return None
    except (ValueError, OverflowError, RecursionError):
        return None
    if not text:
        return None
    if group == "lunch" and (source_state == "error" or stale_lunch):
        text = f"Stale · {text}"
    elif group == "schedule" and source_state == "partial":
        text = f"Partial · {text}"
    if len(text) > _SUMMARY_LIMIT:
        return text[: _SUMMARY_LIMIT - 1].rstrip() + "…"
    return text
