"""Which dates the calendar sheet shows, and where each event stands on them.

The display draws what it gets: days with their words, the rows of each day with the time of
their cell, and for a week the place of every timed event over the hours. It sends back the
view, a date in it, and whether to go one step on or back.
"""
from __future__ import annotations

import math
from collections.abc import Collection, Iterable, Mapping, Sequence
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from panel_gateway.calendar_feed import HOME_ZONE

VIEWS = ("month", "week", "list", "dates")
MAX_DAYS = 42
_ONE = timedelta(days=1)
# A week is drawn over these hours, and over more when an event starts or ends outside them.
_HOURS = (8, 21)
Window = tuple[date, date]


def _sunday(day: date) -> date:
    return day - timedelta(days=day.isoweekday() % 7)


def window(view: str, at: date, go: int = 0, last: date | None = None) -> Window:
    """The dates of a view that has `at` in it, or of the one before or after."""
    if view == "week":
        start = _sunday(at) + 7 * go * _ONE
        return start, start + 7 * _ONE
    if view == "dates":
        last = last or at
        days = last - at + _ONE
        return at + go * days, last + go * days + _ONE
    months = at.year * 12 + at.month - 1 + go
    first, after = (date(count // 12, count % 12 + 1, 1) for count in (months, months + 1))
    # Whole weeks from Sunday, so that the first and last rows of a month show the days next to it.
    return (first, after) if view == "list" else (_sunday(first), _sunday(after + 6 * _ONE))


def _month(view: str, span: Window) -> date:
    """The first day of the month that these dates are for."""
    return span[0] if view == "list" else (span[0] + 7 * _ONE).replace(day=1)


def _words(day: date) -> str:
    return f"{day:%b} {day.day}"


def _label(view: str, span: Window) -> str:
    start, last = span[0], span[1] - _ONE
    if view in ("month", "list"):
        return f"{_month(view, span):%B %Y}"
    if view == "dates":
        return " – ".join(f"{day:%a}, {_words(day)}, {day.year}" for day in sorted({start, last}))
    return f"{_words(start)} – {last.day if start.month == last.month else _words(last)}, {last.year}"


def _moment(value: str) -> datetime:
    at = datetime.fromisoformat(value)
    return at.replace(tzinfo=HOME_ZONE) if len(value) == 10 else at.astimezone(HOME_ZONE)


def _on(day: date, start: datetime, end: datetime) -> bool:
    """An event that ends at midnight is not on the new day."""
    if start == end:
        return start.date() == day
    return start.date() <= day and (end.date() > day or (end.date() == day and end.time() > time()))


def _hour(index: int) -> tuple[str, str, str]:
    """When a new event in this hour starts and ends, and its name beside the week."""
    return f"{index:02}:00", f"{index + 1:02}:00" if index < 23 else "23:59", f"{index % 12 or 12} {'AM' if index < 12 else 'PM'}"


def _place(rows: Sequence[tuple[list[Any], float, float]], hours: tuple[int, int]) -> None:
    """Give each timed row its place, from the top, right, bottom and left, and its share of the hours.

    Events at one time share the width.
    """
    first, last = hours
    group: list[tuple[list[Any], float, float, int]] = []
    lanes: list[float] = []

    def close() -> None:
        for row, top, end, lane in group:
            # Where there is little room, it is for the name. The place tells the time.
            if len(lanes) > 2 or (len(lanes) == 2 and end - top < 1):
                row[2] = ""
            sides = (top - first) / (last - first), (len(lanes) - 1 - lane) / len(lanes), (last - end) / (last - first), lane / len(lanes)
            row += " ".join(f"{round(side * 100, 2):g}%" for side in sides), round((end - top) / (last - first), 3)
        group.clear()
        lanes.clear()

    for row, start, finish in sorted(rows, key=lambda item: item[1]):
        # Half an hour at least, which is one line of text. The rest of a night stands at the edge.
        top = min(max(start, first), last - 0.5)
        end = max(finish, top + 0.5)
        if all(until <= top for until in lanes):
            close()
        lane = next((index for index, until in enumerate(lanes) if until <= top), len(lanes))
        lanes[lane:lane + 1] = [end]
        group.append((row, top, end, lane))
    close()


def layout(
    view: str, span: Window, calendars: Sequence[Mapping[str, Any]], now: datetime, hidden: Collection[str] = (),
) -> dict[str, Any]:
    """The label, the days and, for a week, the hours. A row names its calendar and its event by their places in the answer."""
    events = sorted(
        ((event, _moment(event["start"]), _moment(event["end"]), [source, index])
         for source, calendar in enumerate(calendars) for index, event in enumerate(calendar["events"])),
        key=lambda item: (item[0]["rank"], item[1].astimezone(UTC)),
    )
    today = now.date()
    days = []
    timed: list[list[tuple[list[Any], float, float]]] = []
    first, last = _HOURS
    for day in _dates(span):
        rows, over = [], []
        for event, start, end, ref in events:
            if not _on(day, start, end):
                continue
            begins, ends = start.date() == day, end.date() == day
            row = [*ref, event["times"][0] if begins else event["times"][1] if ends else ""]
            rows.append(row)
            whole = len(event["start"]) == 10 or not (begins or ends)
            if view == "week" and not whole and calendars[ref[0]]["source"] not in hidden:
                top, until = (at.hour + at.minute / 60 if same else edge for at, same, edge in ((start, begins, 0.0), (end, ends, 24.0)))
                # One late event must not shrink every day: only what starts in the morning opens an earlier hour.
                first, last = min(first, math.floor(top)) if begins else first, max(last, math.ceil(until))
                over.append((row, top, until))
        timed.append(over)
        days.append({
            "date": str(day), "name": f"{day:%a}, {_words(day)}, {day.year}",
            "head": (f"{day:%a}", f"{day.month}/{day.day}" if view == "dates" else str(day.day)),
            "rows": rows, **({"out": True} if view == "month" and day.month != _month(view, span).month else {}),
        })
    here = span[0] <= today < span[1]
    anchor = _month(view, span) if view == "month" else span[0]
    page: dict[str, Any] = {
        "view": view, "label": _label(view, span), "days": days, "at": str(anchor),
        # Where a new event starts, and what another view opens on: the middle of a week names its month.
        "fresh": str(today if here else anchor), "near": str(today if here else anchor + 3 * _ONE if view == "week" else anchor),
    }
    if view == "dates":
        page["last"] = str(span[1] - _ONE)
    if view == "week":
        for over in timed:
            _place(over, (first, last))
        page["hours"] = [_hour(index) for index in range(first, last)]
        if here and first <= (hour := now.hour + now.minute / 60) <= last:
            page["now"] = f"{round((hour - first) / (last - first) * 100, 1):g}%"
    return page


def _dates(span: Window) -> Iterable[date]:
    return (span[0] + count * _ONE for count in range((span[1] - span[0]).days))
