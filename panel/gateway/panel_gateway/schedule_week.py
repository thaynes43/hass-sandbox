"""Project the published school schedule into a bounded panel detail.

The sheet shows what the dashboard's own timetable shows: every class with its teacher
and room, Lunch and Advisory included. PowerSchool's period codes stay here. The panel
gets the place of a period in the day, 1 to n, as that timetable numbers its rows.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import date, datetime, timedelta

from .schedule_glance import _ID_IN_TEXT, subject_icon
from .school_card import day_off_words
from .summaries import (
    _SCHOOL_ZONE,
    _InvalidField,
    _plain,
    _schedule_visible,
    _sheet_visible,
    is_quiet,
)

_TEXT_UNITS = 512
_NAME_UNITS = 64
_WEEK = 7
_NO_CLASSES = "No classes."
_PERIOD = re.compile(r"[A-Za-z0-9]{1,16}", re.ASCII)
_CLOCK = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", re.ASCII)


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


def _clock_range(school_class: Mapping[str, object]) -> str:
    start, end = school_class.get("start"), school_class.get("end")
    if (
        not isinstance(start, str)
        or not isinstance(end, str)
        or _CLOCK.fullmatch(start) is None
        or _CLOCK.fullmatch(end) is None
        or start >= end
    ):
        return ""

    def clock(value: str) -> tuple[str, str]:
        hour = int(value[:2])
        return f"{hour % 12 or 12}:{value[3:]}", "AM" if hour < 12 else "PM"

    first, first_half = clock(start)
    last, last_half = clock(end)
    first_suffix = f" {first_half}" if first_half != last_half else ""
    return f"{first}{first_suffix}–{last} {last_half}"


def class_label(school_class: Mapping[str, object]) -> str:
    for key in ("short", "course"):
        candidate = _display_text(school_class.get(key))
        if candidate and len(candidate.encode("utf-16-le")) <= _NAME_UNITS * 2:
            return candidate
    return ""


def period_code(school_class: Mapping[str, object]) -> str:
    value = school_class.get("period")
    return value if isinstance(value, str) and _PERIOD.fullmatch(value) else ""


def _short_text(value: object) -> str:
    text = _display_text(value)
    return text if len(text.encode("utf-16-le")) <= _NAME_UNITS * 2 else ""


def _names(block: Mapping[str, object]) -> set[str]:
    return {
        value.strip().casefold()
        for key in ("short", "course")
        if isinstance(value := block.get(key), str) and value.strip()
    }


def _withheld(attrs: Mapping[str, object]) -> set[str]:
    """The names of every class that is private somewhere in the publication."""
    rows = [*_row(attrs.get("days")).values(), attrs.get("today"), attrs.get("next")]
    lists = [*_row(attrs.get("cycle")).values(), *(_row(row).get("classes") for row in rows)]
    return {
        name for blocks in lists if isinstance(blocks, list)
        for block in blocks if isinstance(block, Mapping) and not _sheet_visible(block)
        for name in _names(block)
    }


def withhold(attrs: Mapping[str, object]) -> Mapping[str, object]:
    """The publication with every unmarked copy of a private class marked private as well.

    Home, its icons and both parts of the sheet read this one. The copy keeps its place in
    its list, because an emptied list would hand its date to the rotation.
    """
    names = _withheld(attrs)
    if not names:
        return attrs

    def marked(blocks: object) -> object:
        return [
            {**block, "private": True} if isinstance(block, Mapping) and names & _names(block) else block for block in blocks
        ] if isinstance(blocks, list) else blocks

    def row(value: object) -> object:
        return {**value, "classes": marked(value["classes"])} if isinstance(value, Mapping) and "classes" in value else value

    result = {key: row(value) if key in ("today", "next") else value for key, value in attrs.items()}
    for key, each in (("days", row), ("cycle", marked)):
        if isinstance(rows := attrs.get(key), Mapping):
            result[key] = {name: each(value) for name, value in rows.items()}
    return result


def rotation_blocks(attrs: Mapping[str, object]) -> list[list[Mapping[str, object]]] | None:
    """The classes of the six rotation days that the sheet may show, in published order.

    A hidden date suppresses the whole rotation. ``withhold`` has marked the copies of a private class.
    """
    cycle = attrs.get("cycle")
    dated = attrs.get("days", {})
    if not isinstance(cycle, Mapping) or not isinstance(dated, Mapping) or len(dated) > 366:
        return None
    columns = [cycle.get(str(day), []) for day in range(1, 7)]
    sources = list(columns)
    for row in [*dated.values(), attrs.get("today", {}), attrs.get("next", {})]:
        if not isinstance(row, Mapping) or not _schedule_visible(row):
            return None
        sources.append(row.get("classes", []))
    for blocks in sources:
        if not isinstance(blocks, list) or len(blocks) > 32:
            return None
    return [
        [
            block for block in blocks
            if isinstance(block, Mapping) and _sheet_visible(block) and class_label(block) and period_code(block)
        ]
        for blocks in columns
    ]


def _period_rank(code: str) -> int:
    """The order of PowerSchool's ``period_sort_key``. Unknown codes stay last, in published order."""
    token = code.upper()
    if token == "ADV":
        return -1
    if re.fullmatch(r"[0-9]*PA", token):
        return 6
    block = re.fullmatch(r"[0-9]*B([0-9]+)", token)
    if block is None:
        return 10**16
    number = int(block[1])
    return number if number <= 5 else number + 1


def period_numbers(columns: list[list[Mapping[str, object]]] | None) -> dict[str, int]:
    """The row of each period code, from 1."""
    codes = dict.fromkeys(period_code(block) for blocks in columns or () for block in blocks)
    return {code: row for row, code in enumerate(sorted(codes, key=_period_rank), 1)}


def sheet_class(block: Mapping[str, object], numbers: Mapping[str, int]) -> dict[str, object]:
    """One class as both parts of the sheet show it. Only the fields named here leave the gateway."""
    name = class_label(block)
    result: dict[str, object] = {"name": name, "icon": subject_icon(block)}
    if (number := numbers.get(period_code(block))) is not None:
        result["period"] = str(number)  # Text, as a client of the release before takes it.
    teacher = _short_text(block.get("teacher"))
    # PowerSchool lists a stand-in named after the class, such as "Lunch, SB".
    if teacher.split(",")[0].casefold() == name.casefold():
        teacher = ""
    if who := " · ".join(part for part in (teacher, _short_text(block.get("room"))) if part):
        result["who"] = who
    if is_quiet(block):
        result["quiet"] = True
    return result


def _classes(classes: object, numbers: Mapping[str, int]) -> list[dict[str, object]]:
    """Every class of one date in published order, with its valid clock range. Repeats stay."""
    if not isinstance(classes, list) or len(classes) > 32:
        return []
    rows: list[dict[str, object]] = []
    for raw_class in classes:
        school_class = _row(raw_class)
        if _sheet_visible(school_class) and class_label(school_class):
            row = sheet_class(school_class, numbers)
            if time := _clock_range(school_class):
                row["time"] = time
            rows.append(row)
    return rows


def _number(value: object) -> int | None:
    return value if type(value) is int and 1 <= value <= 6 else None


def _day_off(when: date, attrs: Mapping[str, object], note: str) -> str:
    """Why a date without a rotation day or a class has no school, in Home's words, or ""."""
    stamp = when.isoformat()
    closure = _short_text(_row(attrs.get("closures")).get(stamp))
    for text in (note, closure):
        if (words := day_off_words(text)).endswith("No school"):
            return words
    if closure:
        return f"{closure} · No school"
    if note:
        return ""
    # The publisher's next school day leaves nothing between today and it.
    today, upcoming = (_row(attrs.get(key)).get("date") for key in ("today", "next"))
    between = isinstance(today, str) and isinstance(upcoming, str) and today < stamp < upcoming
    return "No school" if between or when.weekday() > 4 else ""


def schedule_week(
    attrs: Mapping[str, object],
    *,
    now: datetime,
    source_state: str | None,
    season: bool,
    out: bool = False,
) -> list[dict[str, object]]:
    """The published rows of the next seven New York dates, and the first day back after a break.

    A row is ``{"date", "title", "text", "status"}``, with ``note`` and ``classes`` where
    published. The first day back is added when the last weekday of the seven has no school.
    ``out`` is the household's season input reading off: today is then a day off like on Home.
    """
    if not season or source_state not in ("ok", "partial") or now.utcoffset() is None:
        return []
    try:
        today = now.astimezone(_SCHOOL_ZONE).date()
    except (ValueError, OverflowError):
        return []

    days = _row(attrs.get("days"))
    dates = _row(attrs.get("dates"))
    cycle = _row(attrs.get("cycle"))
    numbers = period_numbers(rotation_blocks(attrs))
    summaries = (_row(attrs.get("today")), _row(attrs.get("next")))
    status = "partial" if source_state == "partial" else "normal"

    def project(when: date) -> tuple[dict[str, object] | None, bool]:
        """The row of one date, and whether there is school."""
        stamp = when.isoformat()
        published = _row(days.get(stamp))
        matching = [entry for entry in summaries if entry.get("date") == stamp]
        if not _schedule_visible(published) or any(not _schedule_visible(entry) for entry in matching):
            return None, False
        day: int | None = None
        note = ""
        for entry in (published, *matching):
            day = day if day is not None else _number(entry.get("day"))
            note = note or _display_text(entry.get("note"))
        if day is None:
            day = _number(dates.get(stamp))

        classes = published.get("classes")
        for entry in matching:
            if classes is None or classes == []:
                classes = entry.get("classes")
        # A populated date-specific list is authoritative even when all its classes are hidden.
        if day is not None and (classes is None or classes == []):
            classes = cycle.get(str(day))
        names = _class_names(classes)
        rows = _classes(classes, numbers)
        off = _day_off(when, attrs, note) if day is None and classes in (None, []) else ""
        if out and when == today:
            off = off or "No school"
        if off:
            return {"date": stamp, "title": off, "text": _NO_CLASSES, "status": status}, False
        if day is None and not rows and not note:
            return None, False
        projected: dict[str, object] = {
            "date": stamp,
            "title": f"Day {day}" if day is not None else "Schedule",
            "text": _bounded_text(" — ".join(part for part in (names, note) if part)),
            "status": status,
        }
        if note:
            projected["note"] = _bounded_text(note)
        if rows:
            projected["classes"] = rows
        return projected, day is not None or bool(rows)

    result: list[dict[str, object]] = []
    open_weekday = True
    for offset in range(min(_WEEK, (date.max - today).days + 1)):
        when = today + timedelta(days=offset)
        row, school = project(when)
        if row is not None:
            result.append(row)
        if when.weekday() < 5:
            open_weekday = school
    # A weekend by itself is no publication.
    if not attrs.get("closures") and not any(entry.get("date") for entry in summaries) and all(
        row["text"] == _NO_CLASSES for row in result
    ):
        return []
    if not open_weekday:
        limit = (today + timedelta(days=_WEEK - 1)).isoformat()
        later = sorted(
            stamp for stamp in {*dates, *days, summaries[1].get("date")}
            if isinstance(stamp, str) and stamp > limit
        )
        for stamp in later:
            try:
                when = date.fromisoformat(stamp)
            except ValueError:
                continue
            row, school = project(when)
            if row is not None and school and row["date"] == stamp:
                result.append(row)
                break
    return result
