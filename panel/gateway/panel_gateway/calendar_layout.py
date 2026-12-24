"""Which dates the calendar sheet shows, and where each event stands on them.

The display draws what it gets: days with their words, the rows of each day with the time of
their cell, and for a week the place of every timed event over the hours. It sends back the
view, a date in it, and whether to go one step on or back.

While those dates cannot be read, the sheet shows the next seven days of the Home feed. `stand_in`
lays them out the same way and sends them with Home, so that they are there without an answer.

`home_card` lists the same events for the calendar's card on Home.
"""
from __future__ import annotations

import math
from collections.abc import Collection, Iterable, Mapping, Sequence
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from panel_gateway.calendar_feed import HOME_ZONE

# The panel's name of a calendar, its label, and its item on Home.
SOURCES = {
    "family": ("Family", "item_26aa2d059f8c981c7b19be71"),
    "holidays": ("Holidays", "item_ccc930ba3f8bb41eb76e0a33"),
    "maintenance": ("Hot tub", "item_0601ffaadfd38f8322ad33ec"),
}
VIEWS = ("month", "week", "list", "dates")
MAX_DAYS = 42
# Home's card begins a further day while it lists fewer events than this.
_CARD_ROWS = 4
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


def date_words(at: datetime) -> str:
    return f"{at:%a, %b} {at.day}, {at.year}"


def _clock(at: datetime, *, short: bool = False) -> str:
    half, hour = "AM" if at.hour < 12 else "PM", at.hour % 12 or 12
    if short:
        return f"{hour}{f':{at.minute:02}' if at.minute else ''}{half.lower()}"
    return f"{hour}:{at.minute:02} {half}"


def time_words(source: str, start_text: str, end_text: str) -> dict[str, object]:
    """What the month, the day and the event say about its time, and its place in a day."""
    whole = len(start_text) == 10
    start, end = _moment(start_text), _moment(end_text)
    if whole:
        end -= _ONE
    many = start.date() != end.date()
    # The zone is named only when the clock changes during the event.
    zones = ["" if start.utcoffset() == end.utcoffset() else f" {at.tzname()}" for at in (start, end)]
    first, last = (
        " · ".join([date_words(at)] * many + [_clock(at) + zone] * (not whole)) for at, zone in zip((start, end), zones, strict=True)
    )
    span = first if start == end else f"{first} – {last}"
    return {
        "day": "" if many else date_words(start),
        "when": span if not whole else f"All day · {span}" if many else "All day",
        "times": ("", "") if whole else (_clock(start, short=True), "until " + _clock(end, short=True)),
        # As on Home: whole days first and household chores last.
        "rank": 2 if source == "maintenance" else 0 if whole else 1,
    }


def shown_event(source: str, title: str, start: str, end: str, *, recurring: bool = False) -> dict[str, Any]:
    """An event for a display that only looks: never its place or notes."""
    return {
        "title": title, "start": start, "end": end, **time_words(source, start, end),
        "recurring": recurring, "repeat": "", "location": "", "notes": "", "revision": None, "edit": False, "remove": False,
    }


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


def _times(attributes: Mapping[str, Any]) -> tuple[str, str] | None:
    """Start and end of an entry of the Home feed. An entity's own state names them by the house's clock and without a zone."""
    texts, points = [], []
    for name in ("start_time", "end_time"):
        try:
            at = datetime.fromisoformat(text := str(attributes.get(name)))
            if len(text) > 10 and at.tzinfo is None:
                text = at.replace(tzinfo=HOME_ZONE).isoformat()
            # An event without an end may name the last day there is. Nothing can count with a day that has none beside it.
            for days in (-2, 2):
                (point := _moment(text)) + days * _ONE
        except (ValueError, OverflowError):
            break
        texts.append(text)
        points.append(point)
    if not texts:
        return None
    # By the moment. Two times of one zone compare by the clock on the wall, which shows an hour in November twice.
    if len(texts) == 1 or points[0].timestamp() > points[1].timestamp() or (len(texts[0]) == 10) != (len(texts[1]) == 10):
        points[1:], texts[1:] = [points[0]], [texts[0]]
    if all(at.time() == time() for at in points):
        # An entity's own state gives a whole day from midnight to midnight.
        first, last = (at.date() for at in points)
        return str(first), str(max(last, first + _ONE))
    return texts[0], texts[1]


def stand_in(entries: Mapping[str, Iterable[Mapping[str, Any]]], now: datetime) -> dict[str, Any] | None:
    """The next seven days from the entries of each Home calendar, by the item's key, or None when none has a reading."""
    now = now.astimezone(HOME_ZONE)
    # The line of the time now would otherwise change what Home sends every minute.
    now = now.replace(minute=now.minute // 15 * 15)
    span = now.date(), now.date() + 7 * _ONE
    names = {key: (source, label) for source, (label, key) in SOURCES.items()}
    calendars = []
    for key, items in entries.items():
        rows = [row for row in items if row["kind"] == "calendar"]
        if not rows:
            continue
        source, label = names.get(key, (key, rows[0]["label"]))
        events = []
        read = [row for row in rows if row["state"] in ("on", "off")]
        for row in read:
            attributes, on = row["attributes"], row["state"] == "on"
            title = str(attributes.get("message") or "")
            times = _times(attributes)
            if times and any(_on(day, _moment(times[0]), _moment(times[1])) for day in _dates(span)):
                events.append(shown_event(source, title, *times, recurring=bool(attributes.get("recurring"))))
            elif on or (title and not times):
                # It is on, and no time says until when. Or it says how many more there are.
                events.append({**shown_event(source, title, str(span[0]), str(span[0] + _ONE)), "when": "Now" if on else "Not listed here"})
        calendars.append({
            "source": source, "label": label, "available": bool(read), "create": False, "events": events, "revision": None,
        })
    if not any(calendar["available"] for calendar in calendars):
        return None
    return {
        "start": str(span[0]), "end": str(span[1]), "today": str(span[0]), "calendars": calendars, **layout("week", span, calendars, now),
    }


def _short_day(day: date, today: date) -> str:
    return f"{day:%a}" if day - today < 7 * _ONE else _words(day)


def _card_words(start: datetime, end: datetime | None, whole: bool, active: bool, day: date, today: date) -> tuple[str, str]:
    """When an event is, in full and for a narrow card: its hours, what is left of it, or its last day."""
    # An event that ends at midnight is not on the new day.
    last = start.date() if end is None else max(start.date(), (end - timedelta(microseconds=1)).date())
    from_, to = (_clock(at).replace(":00", "") for at in (start, end or start))
    if last > day and (whole or active):
        words = f"until {_short_day(last, today)}"
    elif whole:
        words = "All day"
    elif active:
        words = "Now" if end is None else f"until {to}"
    elif end is None:
        words = from_
    elif last != day:
        return f"{from_} – {_short_day(end.date(), today)} {to}", from_
    else:
        # A range within one half of the day names it once.
        return f"{from_[:-3] if from_[-2:] == to[-2:] else from_} – {to}", from_
    return words, words


def home_card(entries: Mapping[str, Mapping[str, Any]], now: datetime) -> dict[str, Any] | None:
    """What the calendar's card on Home lists of the entries of its group, or None when none of them is a calendar.

    Whole days: a day is begun while fewer than four events are listed, and then listed to its end. The words
    hold until the next event begins or ends, or the day does. `CalendarFeed` has the card sent anew then.
    """
    if not any(entry["kind"] == "calendar" for entry in entries.values()):
        return None
    now = now.astimezone(HOME_ZONE)
    today = now.date()
    found: list[tuple[tuple[Any, ...], date, dict[str, Any]]] = []
    down = []
    partial = False
    for key, entry in sorted(entries.items()):
        label, state, attributes = entry["label"], entry["state"], entry["attributes"]
        if state in (None, "unavailable", "unknown"):
            down.append(label)
            continue
        message = str(attributes.get("message") or "").strip()
        times, on = _times(attributes), state == "on"
        if entry["kind"] != "calendar" or state not in ("on", "off") or not (times or on):
            # A line that says how many more there are, or something that is no event. An empty calendar is neither.
            partial = partial or entry["kind"] != "calendar" or state != "off" or bool(message or attributes.get("start_time"))
            continue
        if times is None:
            day, active, words, order = today, True, ("Now", "Now"), math.inf
        else:
            start, until = _moment(times[0]), _moment(times[1])
            # By the moment, as in `_times`: the clock on the wall shows an hour in November twice.
            order, over, at_now = start.timestamp(), until.timestamp(), now.timestamp()
            end = until if over > order else None
            active = on if end is None else order <= at_now < over
            if not active and (over <= at_now if end else start.date() < today):
                continue
            day = today if active else max(start.date(), today)
            words = _card_words(start, end, len(times[0]) == 10, active, day, today)
        # What is on now comes first in its day, and a household chore after what people have to be at.
        found.append(((day, label.lower().startswith("hot tub"), not active, order, not on), day, {
            "key": key, "label": label, "title": message or label, "when": words[0], "short": words[1], "tone": "on" if active else "idle",
        }))
    found.sort(key=lambda item: item[0])
    days: list[dict[str, Any]] = []
    for at, (_, day, row) in enumerate(found):
        if not days or days[-1]["iso"] != str(day):
            if at >= _CARD_ROWS:
                break
            days.append({"iso": str(day), "name": f"{day:%a}", "number": day.day, "today": day == today, "rows": []})
        days[-1]["rows"].append({**row, "at": at})
    # `events` counts what is not listed too, and with `partial` there are more than that.
    return {"days": days, "events": len(found), "down": ", ".join(down), "partial": partial}


def _dates(span: Window) -> Iterable[date]:
    return (span[0] + count * _ONE for count in range((span[1] - span[0]).days))
