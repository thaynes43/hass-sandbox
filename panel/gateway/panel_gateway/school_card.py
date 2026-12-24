"""The Lunch and Schedule cards of Home as ready text (OP1043 H10, H11).

Both cards tell one story, so they are written together from the rows the view already
holds. Each sensor gains ``schoolCard``::

    today  the New York date the day words are true for
    when   "Today · ", "Tomorrow · ", "Next · " or "No school today · ", or ""
    title  the day of the menu in words, or ""
    flag   "Stale", "Partial" or ""
    note   one line instead of rows: a fault, or a day off with nothing listed after it
    rows   {"when", "title", "text", "day", "icons"}

A Lunch row is a school and its menu, one dish to a line. A Schedule row is a day.
The panel leaves out every ``when`` once ``today`` is over, so a display that lost its
connection overnight cannot call yesterday's menu today's.

A day off is the calendar's own reading, or the season input reading exactly ``off``.
A missing or stale publisher is never worded as one: its card says it is not updating.
A source this module cannot word whole gets no card, and the panel shows its summary.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import date, datetime, timedelta
from typing import Any

from panel_gateway.summaries import _SCHOOL_ZONE, _InvalidField, _plain

# Set by the projection while the season input is off: True while the publisher still reports, False
# when it is lost as well. It never leaves the gateway.
OUT = "schoolOut"
CARD = "schoolCard"
_ROTATION = "6-day rotation"
_NO_MENU = "No menu listed"
_OFF = "No school"
# The calendar joins an occasion and its label with hyphens: "Winter Break --No School". A word such as
# make-up keeps its own.
_JOIN = re.compile(r"\s*-+\s*(?=no school)|\s*--+\s*|\s+-+\s*|\s*-+\s+", re.IGNORECASE)
_OFF_WORDS = re.compile(r"\bno school$", re.IGNORECASE)


def day_off_words(text: str) -> str:
    return _OFF_WORDS.sub(_OFF, _JOIN.sub(" · ", text.strip()))


def updated_line(attrs: Mapping[str, Any]) -> str:
    """Whose rotation it is, when the publisher last wrote, and whether each of its sources answered.

    A publisher that writes no zone means the household's own time.
    """
    raw = attrs.get("last_updated")
    try:
        stamp = datetime.fromisoformat(raw) if isinstance(raw, str) else None
        stamp = stamp and (stamp.astimezone(_SCHOOL_ZONE) if stamp.tzinfo else stamp)
    except (ValueError, OverflowError):
        stamp = None
    parts = []
    if attrs.get("cycle_length") == 6:
        try:
            parts.append(_plain(attrs.get("school"))[:80])
        except _InvalidField:
            pass
        parts.append(_ROTATION)
    if stamp:
        parts.append(f"Updated {stamp:%b} {stamp.day}, {stamp.hour % 12 or 12}:{stamp:%M %p}")
    sources = attrs.get("sources")
    for key, name in (("day_cycle", "Calendar"), ("powerschool", "PowerSchool")):
        source = sources.get(key) if isinstance(sources, Mapping) else None
        if isinstance(source, Mapping) and isinstance(source.get("status"), str):
            parts.append(f"{name} {'✓' if source['status'] == 'ok' else '✗'}")
    return " · ".join(part for part in parts if part)


def hide_people(model: dict[str, Any]) -> None:
    """Home for a display that may only look: the classes and days, without the school's name, teachers and rooms.

    Together they say where a child is at which hour, and the original asks for a sign-in before it tells that.
    """
    def bare(classes: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [{name: value for name, value in item.items() if name != "who"} for item in classes]

    for key, row in model.items():
        if not isinstance(row, dict) or not row.keys() & {"schoolDays", "scheduleCycle", "schoolUpdated"}:
            continue
        row = dict(row)
        if updated := row.get("schoolUpdated"):
            # ``updated_line`` puts the name in front of the rotation, and after it only words of its own.
            row["schoolUpdated"] = updated[max(updated.rfind(_ROTATION), 0):]
        if days := row.get("schoolDays"):
            row["schoolDays"] = [{**day, "classes": bare(day["classes"])} if "classes" in day else day for day in days]
        if cycle := row.get("scheduleCycle"):
            row["scheduleCycle"] = {**cycle, "days": [bare(classes) for classes in cycle["days"]]}
        model[key] = row


def _when(day: date, today: date) -> str:
    return "Today" if day == today else "Tomorrow" if day == today + timedelta(days=1) else ""


def _lost(source: Mapping[str, Any]) -> str:
    return f"{source['label']} is not updating"


def _row(title: str, text: str, when: str = "", day: int | None = None, icons: list[str] | None = None) -> dict[str, Any]:
    return {"when": when, "title": title, "text": text, "day": day, "icons": icons or []}


def _menu(day: Mapping[str, Any]) -> str:
    if day.get("unreadable"):
        return "Menu could not be read"
    options = day.get("options", [])
    lines = [day.get("notice", "")]
    # A lone dish needs no number.
    lines += options if len(options) == 1 else [f"{number}. {option}" for number, option in enumerate(options, 1)]
    if includes := day.get("includes"):
        lines.append(f"Includes: {' & '.join(includes)}")
    return "\n".join(line for line in lines if line) or _NO_MENU


def _schedule(source: Mapping[str, Any], today: date) -> tuple[dict[str, Any], bool]:
    """The card, and whether today is a day off."""
    days = [(date.fromisoformat(row["date"]), row) for row in source.get("scheduleGlance", ())]
    now = next((row for day, row in days if day == today), None)
    off = OUT in source or (now is not None and now["day"] is None and not now["icons"])
    rows = []
    if off:
        reason = day_off_words(now["note"]) if now and now["day"] is None and not now["icons"] else ""
        rows.append(_row(f"{today:%b} {today.day}", reason or _OFF, "Today"))
    for day, row in days:
        if off and day == today:
            continue
        text = day_off_words(row["note"]) or ("" if row["icons"] else "No classes listed")
        rows.append(_row(f"{day:%b} {day.day}", text, _when(day, today) or f"{day:%A}", row["day"], row["icons"]))
    if off and len(rows) == 1:
        rows.append(_row("", "The next school day is not listed yet" if source.get(OUT, True) else _lost(source)))
    partial = str(source["state"]).startswith("Partial · ") or any(
        row["status"] == "partial" for row in source.get("schoolDays", ())
    )
    return {"when": "", "title": "", "flag": "Partial" if partial else "", "rows": rows, "note": ""}, off


def _lunch(source: Mapping[str, Any], today: date, off: bool) -> dict[str, Any] | None:
    menus = source.get("lunchMenus")
    if menus is None:
        return {"when": f"{_OFF} today", "title": "", "flag": "", "rows": [], "note": _lost(source)} if OUT in source else None
    # The gateway's cutoff picks the date. Only a gap across all schools moves it on, and with the
    # season off nothing listed for today is served today.
    start = menus["target"]
    if OUT in source:
        start = max(start, (today + timedelta(days=1)).isoformat())
    # The sheet can also open the schools nobody selected. Home is about the selected ones.
    schools = [school for school in menus["schools"] if "other" not in school]
    listed = [day["date"] for school in schools for day in school["days"] if day["date"] >= start]
    chosen = min(listed, default=start)
    rows = []
    for school in schools:
        menu: Mapping[str, Any] = next((day for day in school["days"] if day["date"] == chosen), {})
        rows.append(_row(school["title"], "Menu unavailable" if school["status"] == "unavailable" else _menu(menu)))
    day = date.fromisoformat(chosen)
    empty = all(row["text"] == _NO_MENU for row in rows)
    when = _when(day, today) or ("Next" if day > today else "")
    title = f"{day:%A, %B} {day.day}"
    note = ""
    if off and (empty or day > today):
        when, title = f"{_OFF} today", f"Next {day:%a, %b} {day.day}"
        if empty:  # The rows would only repeat that they are empty.
            title, rows, note = "", [], "No lunch menus are listed yet"
    stale = str(source["state"]).startswith("Stale · ") or source["state"] == "error" or any(
        school["status"] == "stale" for school in schools
    )
    return {
        "when": when + (" · " if when and title else ""), "title": title,
        "flag": "Stale" if stale else "", "rows": rows, "note": note,
    }


def _sheet(source: Mapping[str, Any], today: date) -> dict[str, Any]:
    """What the Schedule sheet says around the classes: its days, the marks over the rotation and its icons."""
    rows: list[Mapping[str, Any]] = source.get("schoolDays", [])
    listed = {row["date"] for row in rows}
    # Seven days from today, blank ones as well, and every other date with a row.
    week = {(today + timedelta(days=offset)).isoformat() for offset in range(7)} if rows else set()
    days, plain = [], []
    for day in map(date.fromisoformat, sorted(week | listed)):
        when = "Earlier" if day < today else _when(day, today)
        plain.append({"date": day.isoformat(), "name": f"{day:%a} · {day:%b} {day.day}", "heading": f"{day:%A, %B} {day.day}"})
        days.append({
            "date": day.isoformat(), "when": when.lower() or "later", "name": f"{when or day.strftime('%a')} · {day:%b} {day.day}",
            "heading": f"{f'{when} · ' if when else ''}{day:%A, %B} {day.day}",
        })
    # The rotation is independent of substitutions and closures. The publisher's next date can lie beyond the week.
    dated = {row["date"]: int(row["title"][4]) for row in rows if re.fullmatch("Day [1-6]", row["title"])}
    dated |= {row["date"]: row["day"] for row in source.get("scheduleGlance", ()) if row["day"] is not None}
    ahead = (date.fromisoformat(day) for day in sorted(dated))
    tags = [""] * 6
    if (following := next((day for day in ahead if today < day <= today + timedelta(days=14)), None)) is not None:
        # From a week on, a weekday alone would name the wrong one.
        near = following < today + timedelta(days=7)
        tags[dated[following.isoformat()] - 1] = _when(following, today) or (f"{following:%A}" if near else f"{following:%a, %b} {following.day}")
    if (now := dated.get(today.isoformat())) is not None:
        tags[now - 1] = "Today"
    legend: dict[tuple[str, str], dict[str, Any]] = {}
    for item in (item for classes in source.get("scheduleCycle", {}).get("days", ()) for item in classes):
        key = item["icon"], item["name"]
        if "course" not in legend.get(key, {}):
            legend[key] = {name: item[name] for name in ("icon", "name", "course", "quiet") if name in item}
    start, later = (min((day for day in listed if day >= first), default=first) for first in (today.isoformat(), (today + timedelta(days=1)).isoformat()))
    return {
        "today": today.isoformat(), "days": days, "shown": start,
        "tags": tags, "legend": list(legend.values()),
        # A display that loses its link keeps this sheet over midnight. From then on it calls no date today.
        "after": {"days": plain, "shown": later, "tags": []},
    }


def add_school_cards(model: dict[str, Any], *, now: datetime) -> None:
    """Write the cards into Home's Lunch and Schedule sensors, and the words of the Schedule sheet."""
    today = now.astimezone(_SCHOOL_ZONE).date()
    off = False
    # The class calendar gives the reason, so it goes first.
    for group in ("schedule", "lunch"):
        for source in model.values():
            if source.get("group") != group or source.get("kind") != "sensor":
                continue
            card: dict[str, Any] | None = None
            if group == "schedule" and ("schoolDays" in source or "scheduleCycle" in source):
                source["scheduleSheet"] = _sheet(source, today)
            if group == "schedule":
                card, off = _schedule(source, today)
            else:
                card = _lunch(source, today, off or OUT in source)
            source.pop(OUT, None)
            if card is None or not (card["rows"] or card["note"]):
                if source["state"] not in (None, "error", "failed", "stale"):
                    continue  # The summary is still a reading.
                card = {"when": "", "title": "", "flag": "", "rows": [], "note": _lost(source)}
            source[CARD] = {"today": today.isoformat(), **card}
