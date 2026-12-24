"""Project the published family countdown list into bounded, plain panel rows.

The source is ``sensor.countdown_status`` as written by the AppDaemon
``CountdownApp._publish_sensor``: ``countdowns`` holds every countdown
serialised with its computed ``countdown_text`` ("XD YH ZM", "NOW", or "" once
expired) and ``active_countdown`` holds the one the wall card is showing. This
module is read-only and keeps AppDaemon authoritative: it never computes its own
remaining time, never invents a countdown, and drops anything it cannot vouch for.
A visible row whose published image is in the exact approved shape also carries
``art``, an opaque name for that image; the path itself stays on the server
(see art_reference). ``style`` says how the household set the title and time on that
picture (see countdown_style). It and a plain subtitle are optional: a bad one is left
out and never costs its row.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from panel_gateway.art_reference import (
    ART_KEY,
    IMAGE_URL_KEY,
    IMAGE_VERSION_KEY,
    art_revision,
    countdown_art,
)
from panel_gateway.countdown_style import SLIDERS, home_style
from panel_gateway.summaries import (
    _INTERNAL_NAME,
    _NOTICE_ID,
    _InvalidField,
    _plain,
    family_text,
)

MAX_ROWS = 32
TITLE_UTF16_LIMIT = 80
SUBTITLE_UTF16_LIMIT = 120
TEXT_LIMIT = 40

_MAX_ENTRIES = 1024
_TARGET_LIMIT = 64
_ID_LIMIT = 255
_FIELD_LIMIT = 1024  # the longest text ``_plain`` accepts
_TEXT_FIELDS = ("title", "countdown_text", "target_datetime")
_SUBTITLE = "subtitle"
_TEXT_STYLE = "text_style"
_STYLE_FIELDS = ("color", "text_shadow", *(field for _, field, *_ in SLIDERS))
_FLAGS = ("hidden", "private")
_ZONE = ZoneInfo("America/New_York")

Row = dict[str, Any]


def _utf16_cap(value: str, limit: int) -> str:
    units = 0
    for index, char in enumerate(value):
        units += 2 if ord(char) > 0xFFFF else 1
        if units > limit:
            return value[:index].rstrip()
    return value


def _typed(value: object) -> str:
    if isinstance(value, str) and len(value) > _FIELD_LIMIT:
        raise _InvalidField
    return family_text(value)


def published_target(value: object) -> str:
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


def target_words(target: str, now: datetime) -> dict[str, str]:
    """The day of a target, with its year when that is another one, and its time. Midnight has no time of day.

    A display puts Today or Tomorrow in place of the day by its own clock, which also runs without a link.
    """
    if not target:
        return {}
    at = datetime.fromisoformat(target)
    day = f"{at:%a, %b} {at.day}"
    words = {"day": day if at.year == now.astimezone(_ZONE).year else f"{day}, {at.year}"}
    return words if target.endswith("T00:00") else {**words, "time": f" · {at.hour % 12 or 12}:{at:%M %p}"}


def add_target_words(model: Mapping[str, Any], now: datetime) -> None:
    """Put the words of its target beside each countdown."""
    for item in model.values():
        for row in item.get("countdowns", ()) if isinstance(item, dict) else ():
            row.update(target_words(row["target"], now))


def _subtitle(value: object) -> str:
    """The entry's second line, or "" when it has none that can be shown."""
    try:
        return _utf16_cap(_typed(value), SUBTITLE_UTF16_LIMIT)
    except _InvalidField:
        return ""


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
        title = _typed(entry.get("title"))
        remaining = _plain(text)
        if not title or _INTERNAL_NAME.search(remaining) or _NOTICE_ID.search(remaining):
            return None
        title = _utf16_cap(title, TITLE_UTF16_LIMIT)
        if len(remaining.encode("utf-16-le")) > TEXT_LIMIT * 2:
            raise _InvalidField
        target = published_target(entry.get("target_datetime"))
    except _InvalidField:
        return None
    row: Row = {"title": title, "text": remaining, "target": target, "active": False}
    subtitle = _subtitle(entry.get(_SUBTITLE))
    if subtitle:
        row[_SUBTITLE] = subtitle
    style = home_style(entry.get(_TEXT_STYLE))
    if style is not None:
        row["style"] = style
    art = art_revision(countdown_art(entry))
    if art is not None:
        row[ART_KEY] = art
    return row


def compact_countdown(entry: object, *, art: bool = True) -> dict[str, object] | None:
    """Keep only what a row or the summary reads from one published countdown.

    Prompts, unapproved image fields and other metadata are dropped so they cannot
    push the list past the upstream size bound. A visible entry keeps its image path
    and version only when together they are the exact approved shape, and not at all
    with ``art=False``, which also leaves out the optional subtitle and text style so that
    none of them can cost a long list its rows. A hidden, private or expired entry keeps only
    its id and flags: enough to stay out of the rows and to keep id matching honest.
    A field that is present but cannot be vouched for (too long, not a string)
    becomes ``False``, which every reader rejects, so compaction never turns a bad
    entry into a valid one. A non-mapping yields ``None``.
    """
    if not isinstance(entry, Mapping):
        return None
    out: dict[str, object] = {}
    if "id" in entry:
        value = entry["id"]
        out["id"] = value if isinstance(value, str) and len(value) <= _ID_LIMIT else False
    for flag in _FLAGS:
        if flag in entry:
            out[flag] = entry[flag] is not False
    text = entry.get("countdown_text")
    if any(out.get(flag) for flag in _FLAGS) or text == "":
        if text == "":
            out["countdown_text"] = ""
        return out
    for field in _TEXT_FIELDS:
        if field in entry:
            value = entry[field]
            out[field] = (
                value if value is None or (isinstance(value, str) and len(value) <= _FIELD_LIMIT) else False
            )
    subtitle = _subtitle(entry.get(_SUBTITLE)) if art else ""
    if subtitle:
        out[_SUBTITLE] = subtitle
    style = entry.get(_TEXT_STYLE)
    if art and isinstance(style, Mapping) and home_style(style) is not None:
        out[_TEXT_STYLE] = {name: style[name] for name in _STYLE_FIELDS if name in style}
    if art and countdown_art(entry) is not None:
        out[IMAGE_URL_KEY] = entry[IMAGE_URL_KEY]
        out[IMAGE_VERSION_KEY] = entry[IMAGE_VERSION_KEY]
    return out


def compact_countdowns(entries: object, *, art: bool = True) -> list[dict[str, object] | None] | None:
    """Compact the published list, or ``None`` when it is not a bounded list."""
    if not isinstance(entries, list) or len(entries) > _MAX_ENTRIES:
        return None
    return [compact_countdown(entry, art=art) for entry in entries]


def _identity(entry: Mapping[str, object]) -> dict[str, object]:
    """An entry as compared for the active match: optional display fields never decide it."""
    return {k: v for k, v in entry.items() if k not in (IMAGE_URL_KEY, IMAGE_VERSION_KEY, _SUBTITLE, _TEXT_STYLE)}


def _active_position(entries: list[object], rows: list[Row | None], active: object) -> int | None:
    """Index of the one visible entry that ``active_countdown`` names, else None.

    Matching runs over every entry, hidden ones included, so a hidden or private
    entry sharing an id with a visible one can never feature the visible row. An
    active countdown that would not itself be shown highlights nothing.
    """
    if not isinstance(active, Mapping) or not active or _visible(active) is None:
        return None
    wanted = _identity(active)
    active_id = wanted.get("id")
    mappings = [(i, e) for i, e in enumerate(entries) if isinstance(e, Mapping)]
    if isinstance(active_id, str) and active_id:
        candidates = [(i, e) for i, e in mappings if e.get("id") == active_id]
        if len(candidates) > 1:
            candidates = [(i, e) for i, e in candidates if _identity(e) == wanted]
    else:
        candidates = [(i, e) for i, e in mappings if _identity(e) == wanted]
    if len(candidates) != 1 or rows[candidates[0][0]] is None:
        return None
    return candidates[0][0]


def countdown_rows(attrs: Mapping[str, object]) -> list[Row]:
    """Return up to ``MAX_ROWS`` visible countdown rows in published order.

    Each row is exactly ``{title, text, target, active}``, plus ``subtitle`` only when
    the entry has a plain one, ``style`` only when its saved text style is whole and valid,
    and ``art`` only when it has an approved image. ``active`` is True on at most one row: the visible entry matching ``active_countdown`` (not the raw
    ``active_index``, which the publisher keeps counting over visible rows). When
    the list is longer than the bound, the active row is kept in place of the
    last slot. Unavailable or malformed attributes yield an empty list.
    """
    entries = attrs.get("countdowns") if isinstance(attrs, Mapping) else None
    if not isinstance(entries, list) or len(entries) > _MAX_ENTRIES:
        return []
    all_rows = [_visible(entry) for entry in entries]
    index = _active_position(entries, all_rows, attrs.get("active_countdown"))
    if index is not None:
        active_row = all_rows[index]
        if active_row is not None:
            active_row["active"] = True
    position: int | None = None
    rows: list[Row] = []
    for i, row in enumerate(all_rows):
        if row is not None:
            if i == index:
                position = len(rows)
            rows.append(row)
    if len(rows) <= MAX_ROWS:
        return rows
    if position is not None and position >= MAX_ROWS:
        return rows[: MAX_ROWS - 1] + [rows[position]]
    return rows[:MAX_ROWS]
