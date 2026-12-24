"""One device's day as a display draws it: finished paths, places in percent and words.

``picture`` turns what ``room_history`` read into rows a display only has to show. Places are in
percent of the span drawn, times are the house's own, in the 12-hour form of every clock the gateway
writes, and the words for a state are those of the device's tile (``room_glance``).

* ``note``: the lowest and highest reading, what the changes add up to or that there is none, and how
  long ago the device changed.
* ``line``: up to three paths in a 300 by 100 box: the area, the line and a thermostat's targets.
* ``bars``: ``[left, width, fill, word, ink]`` for each state. A narrow one has no word, and a rest
  without one is left out, as it looks like the bar behind it.
* ``marks``: ``[place, hour]`` at 12 and 6 on the clock.
* ``points``: ``[end, text]`` in order: what a finger reads that is before ``end``.
* ``rows``: ``[fill, word, when]`` for each change, the newest first. After a very busy day the last one only
  says how many came before.

A fill and the ink on it are roles of the display's theme (``LOOKS``): ``idle`` for a rest, the hatched ``na`` for no
state, ``warm`` and ``cool`` for what a thermostat does, and ``s0`` to ``s3`` for every other word, in the
order they came.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from itertools import pairwise
from typing import Any

from panel_gateway.board_frame import CELLS
from panel_gateway.calendar_feed import HOME_ZONE
from panel_gateway.room_glance import _NUMBER, _QUIET, _reading, _words
from panel_gateway.state_history import DAY, Run, Series

# A machine that has finished is at rest, whatever it calls that.
_DONE = re.compile(r"power_off|end|ready|done|complete|initial", re.ASCII | re.IGNORECASE)
_MOMENT = re.compile(r"\d{4}-\d\d-\d\dT\d", re.ASCII)
_SKIES = {
    "partlycloudy": "Partly cloudy", "partlycloudy-night": "Partly cloudy", "lightning-rainy": "Lightning and rain",
    "snowy-rainy": "Snow and rain", "windy-variant": "Windy and cloudy",
}
_ACTS = {"heating": "warm", "preheating": "warm", "cooling": "cool"}
_INK, _PAPER = "var(--ink)", "var(--surface)"
# In every palette, light and dark, a word is readable on its fill, and no fill passes for another.
_HATCH = f"color-mix(in oklab, var(--muted) 34%, {_PAPER})"
LOOKS = {
    "s0": ("var(--primary)", _PAPER), "warm": ("var(--warm)", _PAPER), "cool": ("var(--cool)", _PAPER), "idle": ("var(--high)", _INK),
    "s1": (f"color-mix(in oklab, var(--primary) 46%, {_PAPER})", _INK),
    "s2": (f"color-mix(in oklab, var(--primary) 84%, {_PAPER})", _PAPER),
    "s3": (f"color-mix(in oklab, var(--primary) 30%, {_INK})", _PAPER),
    # Hatched, because "not known" is no word like the others.
    "na": (f"repeating-linear-gradient(135deg, {_HATCH} 0 4px, {_PAPER} 4px 9px)", _INK),
}
# The letters a whole bar has room for, at the smaller display: across a sheet, in a device's own sheet, and
# where devices stand side by side. A word that does not fit its part of the bar is left out, never cut.
ACROSS, ALONE, BESIDE = 100, 46, 33

Say = Callable[[str], tuple[str, str]]


@dataclass(frozen=True)
class Day:
    """What was read. ``step`` and ``values`` are the line, ``aims`` its targets and ``runs`` the states.

    A very busy day is merged before ``exact``. ``counts`` says how often each state really came.
    """

    start: int
    step: int = 0
    values: Series = field(default_factory=list)
    aims: Sequence[Series] = ()
    runs: Sequence[Run] = ()
    counts: Mapping[str | None, int] = field(default_factory=dict)
    exact: float = 0


def clock(at: float, now: float) -> str:
    """``8:05 AM``, with the weekday when it is not today."""
    there, here = datetime.fromtimestamp(at, HOME_ZONE), datetime.fromtimestamp(now, HOME_ZONE)
    return there.strftime("%-I:%M %p" if there.date() == here.date() else "%a %-I:%M %p")


def _count(value: int, name: str) -> str:
    return f"{value} {name}{'' if value == 1 else 's'}"


def ago(at: float, now: float) -> str:
    """How long ago, as Home Assistant says it."""
    minutes = int((now - at) // 60)
    if minutes < 1:
        return "just now"
    return (_count(minutes, "minute") if minutes < 60 else _count(minutes // 60, "hour") if minutes < 1440
            else _count(minutes // 1440, "day")) + " ago"


def lasted(seconds: float) -> str:
    if seconds < 60:
        return f"{max(1, round(seconds))} s"
    hours, minutes = divmod(int(seconds // 60), 60)
    return " ".join(part for part in (hours and f"{hours} h", minutes and f"{minutes} min") if part)


def amount(value: float, unit: str) -> str:
    short = round(value, 1 if abs(value) < 100 else 0) + 0.0  # never "-0"
    return f"{short:,.1f}".removesuffix(".0") + ("" if unit[:1] in ("°", "%", "") else " ") + unit


def said(row: Mapping[str, Any], state: str) -> tuple[str, str]:
    """The word and the tone of a state the device had, as its tile would show them."""
    kind = row["kind"]
    if kind in ("climate", "weather"):  # their tiles show a temperature: here it is what they did
        return _SKIES.get(state) or _words(state.replace("-", " ")), "idle" if state in ("off", "idle") else "on"
    if _MOMENT.match(state):
        try:
            return datetime.fromisoformat(state).astimezone(HOME_ZONE).strftime("%a %-I:%M %p"), "idle"
        except ValueError:
            pass
    text, tone = _reading({**row, "state": state, "pending": None})
    if kind == "sensor" and tone == "idle" and not _NUMBER.fullmatch(state.strip()) and state.casefold() not in _QUIET:
        tone = "on"
    return text, "idle" if tone == "on" and _DONE.fullmatch(state) else tone


def _short(value: float) -> str:
    return f"{value:.1f}".removesuffix(".0")


def trace(values: Sequence[float | None], aims: Sequence[Series], *, from_zero: bool, width: float = 300) -> list[str]:
    """The area, the line and the targets. A gap starts a new run and a lone reading is a dot. It needs one reading."""
    known = [value for series in (values, *aims) for value in series if value is not None]
    low, high = min(known), max(known)
    # A steady reading stays a level line: a tenth of a degree must not fill the graph.
    span = max(high - low, abs(high) * 0.03, 1)
    ground = from_zero and low >= 0
    floor = 0 if ground else (low + high - span) / 2
    top = max(high, 1) if ground else floor + span
    step = width / (len(values) - 1)

    def y(value: float) -> str:
        return _short(96 - (value - floor) / (top - floor) * 90)

    def at(place: int) -> float:
        # The first or the last interval is often not recorded yet. That is no gap, so the line takes its place.
        early, late = place == 1 and values[0] is None, place == len(values) - 2 and values[-1] is None
        return (place - early + late) * step

    runs: list[list[tuple[float, float]]] = [[]]
    for place, value in enumerate(values):
        if value is None:
            runs.append([])
        else:
            runs[-1].append((at(place), 96 - (value - floor) / (top - floor) * 90))
    line = area = ""
    for run in filter(None, runs):
        first, last = run[0], run[-1]
        # Curves meet halfway between readings, so the line never passes a real high or low.
        path = f"M{_short(first[0])},{_short(first[1])}" + "".join(
            f"Q{_short(x)},{_short(level)} {_short((x + to[0]) / 2)},{_short((level + to[1]) / 2)}"
            for (x, level), to in pairwise(run[1:])
        ) + f"L{_short(last[0])},{_short(last[1])}"
        line += path
        if len(run) > 1:
            area += f"{path}V100H{_short(first[0])}Z"
    # A target stands until it is changed, so it moves in steps.
    target = "".join(
        ("V" if place and aim[place - 1] is not None else f"M{_short(place * step)},") + y(value)
        + f"H{_short(min(place + 1, len(values) - 1) * step)}"
        for aim in aims for place, value in enumerate(aim) if value is not None
    )
    return [area, line, target] if target else [area, line]


def hours(start: float, end: float) -> list[tuple[float, str]]:
    """12 and 6 on the wall clock between two moments, also on the days the clock changes."""
    found = []
    for at in range(int(start // 3600 + 1) * 3600, int(end), 3600):
        there, place = datetime.fromtimestamp(at, HOME_ZONE), round((at - start) / (end - start) * 100, 2)
        if there.hour % 6 == 0 and 3 < place < 97:  # at the very edge the words would leave the picture
            found.append((place, there.strftime("%-I %p")))
    return found


def _parts(day: Day, span: float) -> list[tuple[float, float, str | None]]:
    """Each state with its begin and end. The last one is still going on, and none begins after now."""
    return [(min(begin, span), min(end, span), word) for (begin, word), (end, _) in pairwise([*day.runs, (span, None)])]


def _changes(day: Day, parts: list[tuple[float, float, str | None]], now: float) -> tuple[list[tuple[str | None, str]], int]:
    """Each state that began in this day, the newest first, with when it began and how long it lasted.

    Only the newest is still going on. Its place says so and not the time: the house's clock can be a moment
    ahead, and a display reads again as soon as something changes. What was merged is no change that anybody
    saw, so it is only counted: the number says how many came before the ones listed.
    """
    listed = [
        (word, f"{clock(day.start + begin, now)} · {lasted(end - begin) if older else 'now'}")
        for older, (begin, end, word) in enumerate(reversed(parts)) if begin > 0 and begin >= day.exact
    ]
    return listed, sum(day.counts.values()) - 1 - len(listed) if day.exact else 0


def _earlier(count: int, name: str) -> list[tuple[str, str, str]]:
    return [("", _count(count, f"earlier {name}"), "")] if count > 0 else []


def _note(text: str, changed: int | None, now: float) -> str:
    return " · ".join(filter(None, (text, "" if changed is None else f"Changed {ago(changed, now)}")))


def messages(day: Day, now: float, *, changed: int | None) -> dict[str, Any]:
    """The day of the Vestaboard: its rows carry the 132 cells of each frame. A bar of frames says nothing."""
    listed, before = _changes(day, _parts(day, now - day.start), now)
    known = any(word for _, word in day.runs)
    note = _count(len(listed) + before, "message") if listed else "No new messages" if known else "No messages recorded"
    rows = [("", word or "Not reported", when) for word, when in listed]
    return {"note": _note(note, changed, now), "rows": rows + _earlier(before, "message")}


def picture(
    day: Day, say: Say, unit: str, now: float, *, changed: int | None, from_zero: bool, plain: bool, letters: int = ALONE,
) -> dict[str, Any]:
    """Everything one display shows of this day. ``plain`` is the line alone, for a tile that says the rest."""
    length = day.step * len(day.values)
    span = max(float(DAY), now - day.start) if day.runs else float(length)
    seen = [value for value in day.values if value is not None]
    answer: dict[str, Any] = {"note": ""}
    if seen:
        answer["line"] = trace(day.values, day.aims, from_zero=from_zero, width=300 * length / span)
    if plain:
        return answer if seen else {"note": "No readings for the last 3 hours"}

    def percent(seconds: float) -> float:
        return round(seconds / span * 100, 3)

    def at(seconds: float) -> str:
        return clock(day.start + seconds, now)

    told: dict[str | None, tuple[str, str]] = {None: ("Unavailable", "na")}
    looks: dict[str | None, str] = {None: "na"}
    parts = _parts(day, span)
    shade = 0
    for _, _, word in parts:
        if word is not None and word not in told:
            name, tone = say(word)
            # The display takes a text of CELLS characters for a frame of the Board.
            told[word] = name if len(name) < CELLS else name[: CELLS - 2] + "…", tone
            looks[word] = tone if tone != "on" else _ACTS.get(word) or f"s{shade % 4}"
            shade += looks[word].startswith("s")

    bars = [
        (percent(begin), percent(end - begin), looks[word],
         told[word][0] if (len(told[word][0]) + 1) * 100 < percent(end - begin) * letters else "")
        for begin, end, word in parts
    ]
    # Rests first: a short outage or change lies over them and stays visible.
    bars.sort(key=lambda bar: {"idle": 0, "na": 1}.get(bar[2], 2))
    note = ""
    busy = [(end - begin, word) for begin, end, word in parts if looks[word] not in ("idle", "na")]
    if seen:
        note = f"Low {amount(min(seen), unit)} · High {amount(max(seen), unit)}"
    elif day.values:
        note = "No readings"
    elif busy and len({word for _, word in busy}) == 1 and len(busy) < len(parts):
        # Only where one word says it: a washer has many.
        _, word = busy[0]
        times = day.counts[word] if day.exact else len(busy)
        note = f"{told[word][0]} {_count(times, 'time')}, {lasted(sum(long for long, _ in busy))} in all"

    points: list[tuple[float, str]] = []
    lines = [(place * day.step, (place + 1) * day.step, value) for place, value in enumerate(day.values if seen else ())]
    edges = sorted({end for _, end, _ in lines} | {end for _, end, _ in parts})
    begin, line, part = 0.0, 0, 0
    for edge in edges:
        while line < len(lines) and lines[line][1] <= begin:
            line += 1
        while part < len(parts) and parts[part][1] <= begin:
            part += 1
        word = told[parts[part][2]][0] if part < len(parts) else ""
        if line < len(lines):
            value = lines[line][2]
            text = [at(begin), "No reading" if value is None else amount(value, unit), word]
        elif parts[part][1] <= day.exact:
            text = [word, f"around {at(parts[part][0])}"]
        else:
            since, until, _ = parts[part]
            text = [word, f"{at(since) if since else 'before'} – {at(until) if until < span else 'now'}",
                    ("" if since else "over ") + lasted(until - since)]
        if edge > begin:
            points.append((percent(edge), " · ".join(filter(None, text))))
        begin = edge
    listed, before = _changes(day, parts, now)
    return answer | {
        "note": _note(note, changed, now),
        "bars": [(left, width, LOOKS[look][0], word, LOOKS[look][1]) for left, width, look, word in bars if look != "idle" or word],
        "marks": hours(day.start, day.start + span),
        "points": points,
        "rows": [(LOOKS[looks[word]][0], told[word][0], when) for word, when in listed] + _earlier(before, "change"),
    }
