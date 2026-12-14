"""Project the published family countdown list into bounded, plain panel rows.

The source is ``sensor.countdown_status`` as written by the AppDaemon
``CountdownApp._publish_sensor``: ``countdowns`` holds every countdown
serialised with its computed ``countdown_text`` ("XD YH ZM", "NOW", or "" once
expired) and ``active_countdown`` holds the one the wall card is showing. This
module is read-only and keeps AppDaemon authoritative: it never computes its own
remaining time, never invents a countdown, and drops anything it cannot vouch for.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from zoneinfo import ZoneInfo

from panel_gateway.summaries import _INTERNAL_NAME, _NOTICE_ID, _InvalidField, _plain

MAX_ROWS = 32
TITLE_UTF16_LIMIT = 80
TEXT_LIMIT = 40

_MAX_ENTRIES = 1024
_TARGET_LIMIT = 64
_ZONE = ZoneInfo("America/New_York")

Row = dict[str, str | bool]


def _utf16_cap(value: str, limit: int) -> str:
    units = 0
    for index, char in enumerate(value):
        units += 2 if ord(char) > 0xFFFF else 1
        if units > limit:
            return value[:index].rstrip()
    return value


def _target(value: object) -> str:
    if value is None or value == "":
        return ""
    if not isinstance(value, str) or len(value) > _TARGET_LIMIT:
        raise _InvalidField
    try:
        parsed = datetime.fromisoformat(value)
        # The publisher compares against naive local time, so a naive target is
        # already New York wall time; an aware one is converted, never left UTC.
        local = (
            parsed.replace(tzinfo=_ZONE)
            if parsed.tzinfo is None
            else parsed.astimezone(_ZONE)
        )
    except (ValueError, OverflowError) as exc:
        raise _InvalidField from exc
    return (
        f"{local.year:04d}-{local.month:02d}-{local.day:02d}"
        f"T{local.hour:02d}:{local.minute:02d}"
    )


def _visible(entry: object) -> Row | None:
    """Return the safe row for a visible entry, or None to drop it."""
    if not isinstance(entry, Mapping):
        return None
    if entry.get("hidden", False) is not False:
        return None
    if entry.get("private", False) is not False:
        return None
    text = entry.get("countdown_text")
    if text == "":
        return None  # expired (or no target), exactly as the publisher hides it
    try:
        title = _plain(entry.get("title"))
        remaining = _plain(text)
        if any(_INTERNAL_NAME.search(t) or _NOTICE_ID.search(t) for t in (title, remaining)):
            return None
        title = _utf16_cap(title, TITLE_UTF16_LIMIT)
        if len(remaining.encode("utf-16-le")) > TEXT_LIMIT * 2:
            raise _InvalidField
        target = _target(entry.get("target_datetime"))
    except _InvalidField:
        return None
    return {"title": title, "text": remaining, "target": target, "active": False}


def _active_position(entries: list[Mapping[str, object]], active: object) -> int | None:
    """Find the visible entry that ``active_countdown`` names, if exactly one."""
    if not isinstance(active, Mapping) or not active:
        return None
    wanted = dict(active)
    active_id = wanted.get("id")
    if isinstance(active_id, str) and active_id:
        candidates = [i for i, e in enumerate(entries) if e.get("id") == active_id]
        if len(candidates) == 1:
            return candidates[0]
        candidates = [i for i in candidates if dict(entries[i]) == wanted]
    else:
        candidates = [i for i, e in enumerate(entries) if dict(e) == wanted]
    return candidates[0] if len(candidates) == 1 else None


def countdown_rows(attrs: Mapping[str, object]) -> list[Row]:
    """Return up to ``MAX_ROWS`` visible countdown rows in published order.

    Each row is exactly ``{title, text, target, active}``. ``active`` is True on
    at most one row: the visible entry matching ``active_countdown`` (not the raw
    ``active_index``, which the publisher keeps counting over visible rows). When
    the list is longer than the bound, the active row is kept in place of the
    last slot. Unavailable or malformed attributes yield an empty list.
    """
    entries = attrs.get("countdowns") if isinstance(attrs, Mapping) else None
    if not isinstance(entries, list) or len(entries) > _MAX_ENTRIES:
        return []
    sources: list[Mapping[str, object]] = []
    rows: list[Row] = []
    for entry in entries:
        row = _visible(entry)
        if row is not None and isinstance(entry, Mapping):
            sources.append(entry)
            rows.append(row)
    position = _active_position(sources, attrs.get("active_countdown"))
    if position is not None:
        rows[position]["active"] = True
    if len(rows) <= MAX_ROWS:
        return rows
    if position is not None and position >= MAX_ROWS:
        return rows[: MAX_ROWS - 1] + [rows[position]]
    return rows[:MAX_ROWS]
