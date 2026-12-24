"""On-demand calendar ranges and event changes for the wall panel.

A week entry key is a display key, never an event identity. Read HA's REST
calendar endpoint because calendar.get_events omits UID and recurrence ID.
Re-read the same source and window before dispatch.

Home Assistant can change an event in place only where the calendar offers it, and even
there a series loses its earlier dates or keeps its old length. So everything but one
plain event becomes a new event first, and the old one goes only once that exists.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
from collections import Counter, defaultdict
from collections.abc import Awaitable, Callable, Iterable, Mapping
from contextlib import suppress
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from itertools import islice
from types import ModuleType
from typing import Any, Protocol, TypeGuard

from panel_gateway import calendar_layout as sheet
from panel_gateway import calendar_rules as rules
from panel_gateway.calendar_feed import HOME_ZONE, CalendarFetcher, CalendarFetchError
from panel_gateway.card_context import Refused
from panel_gateway.connected import (
    calendar_display_text,
    calendar_display_title,
    calendar_title,
)
from panel_gateway.protocol import ProtocolError, _no_dupes, _reject_constant
from panel_gateway.room_power import item_key


class CardContext(Protocol):
    @property
    def states(self) -> Mapping[str, str]: ...
    @property
    def attributes(self) -> Mapping[str, Mapping[str, Any]]: ...
    @property
    def entities(self) -> frozenset[str]: ...
    @property
    def now(self) -> float: ...
    def valid(self) -> bool: ...
    async def call(
        self, domain: str, service: str, target: str | None, data: dict[str, Any], *, response: bool = False
    ) -> dict[str, Any]: ...
    async def change_calendar_event(
        self, target: str, action: str, uid: str, recurrence_id: str | None, event: dict[str, str] | None,
        *, onward: bool = False,
    ) -> None: ...
    async def add_calendar_series(self, target: str, event: dict[str, str], rule: str) -> None: ...


# Bind only the Home feed's existing opaque keys. Neither a browser nor
# another mapped calendar can opt itself in by choosing a source label.
_KEYS = {
    "family": ("Family", "item_26aa2d059f8c981c7b19be71"),
    "holidays": ("Holidays", "item_ccc930ba3f8bb41eb76e0a33"),
    "maintenance": ("Hot tub", "item_0601ffaadfd38f8322ad33ec"),
}
Sources = dict[str, tuple[str, str]]


def for_home(entities: Iterable[str], fetcher: CalendarFetcher | None) -> ModuleType:
    mapped = {item_key("home", entity): entity for entity in entities if entity.startswith("calendar.")}
    sources = {alias: (label, mapped[key]) for alias, (label, key) in _KEYS.items() if key in mapped}
    sent: dict[str, _Sent] = {}
    began: float | None = None

    async def handle(ctx: CardContext, body: dict[str, Any]) -> dict[str, Any]:
        nonlocal began
        began = ctx.now if began is None else began
        again = False
        if isinstance(body, dict) and "again" in body:
            # The display got no clear answer to this same request. A gateway that has just started does not
            # know whether the one before it sent the event, so it only looks for it.
            again = body["again"] is True and ctx.now < began + _MAY_APPEAR
            body = {key: value for key, value in body.items() if key != "again"}
        try:
            return await _handle(ctx, body, sources, fetcher, sent, again)
        except ValueError as exc:
            # The display shows these words. A read, or a sheet that has closed, has nobody to tell.
            if not isinstance(body, dict) or body.get("op") == "read" or _earlier(body) or not ctx.valid():
                raise
            return {"confirmed": False, "text": exc.text if isinstance(exc, _Told) else _SAID.get(str(exc), _SAID["unconfirmed"])}

    async def read_view(ctx: CardContext, body: dict[str, Any]) -> dict[str, Any]:
        if fetcher is None:
            raise ValueError("unavailable")
        return await _read(ctx, datetime.fromtimestamp(ctx.now, HOME_ZONE), body, sources, fetcher, viewer=True)

    module = ModuleType(__name__)
    targets = frozenset(target for _, target in sources.values())
    module.__dict__.update(
        handle=handle, read_view=read_view, TARGETS=targets, SERVICES=SERVICES,
        FIELDS={target: frozenset({"supported_features"}) for target in targets},
    )
    return module


# HA CalendarEntityFeature: CREATE_EVENT, DELETE_EVENT, UPDATE_EVENT.
_ACTIONS = {"create": 1, "delete": 2, "edit": 4}
SERVICES = frozenset({("calendar", "create_event")})
_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_LOCAL = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}")
_AWARE = re.compile(_LOCAL.pattern + r"(?::[0-9]{2}(?:\.[0-9]{1,6})?)?(?:Z|[+-][0-9]{2}:[0-5][0-9])")
_WINDOW = frozenset({"start", "end"})
_TEXT = {"title": "summary", "location": "location", "notes": "description"}
# A cap of the panel on what it saves; Google's API reference names no maximum. A longer text that is already there
# is shown whole, and it stays as it is unless someone changes that text.
_CAP = {"title": 1024, "location": 1024, "notes": 8192}
_WHOLE = 65_536
# What a change to a repeating event takes: the choice, what a deletion does, its button, and what an edit does.
_SCOPES = (
    ("one", "Only this one", "Deletes this date only. The others stay.", "Delete this one", "Changes this date only."),
    ("future", "This and later", "Deletes this date and every later one. Earlier ones stay.", "Delete this and later",
     "Changes this date and every later one. Dates changed or deleted on their own follow the rule again."),
    ("all", "Whole series", "Deletes every date of this series, past and future.", "Delete the whole series",
     "Changes every date, past and future. Dates changed or deleted on their own follow the rule again."),
)
# What the form offers. The browser draws these lists and sends the chosen words back.
_CHOICES = {
    "scopes": _SCOPES,
    "repeats": (("", "Never"), ("DAILY", "Daily", "days"), ("WEEKLY", "Weekly", "weeks"), ("MONTHLY", "Monthly", "months"), ("YEARLY", "Yearly", "years")),
    "weekdays": tuple(rules.WEEKDAYS.items()),
    "ends": (("", "Never"), ("until", "On a date"), ("count", "After a number")),
}
_FORM = frozenset({"title", "location", "notes", "allDay", "start", "end", "from", "to", "repeat", "every", "days", "ends", "limit"})
_SAID = {
    "conflict": "Not changed. This event has changed in the meantime, or it is gone. Go back and look at it again.",
    "rejected": "Not saved. The calendar does not allow this.",
    "unavailable": "Not saved. The calendar does not answer. Try again.",
    "refused": "Not saved. The calendar did not take it.",
    "unconfirmed": "Not confirmed. Check the calendar, then try again.",
}


class _Told(ValueError):
    """Why something was not done, in words for the person at the display."""

    def __init__(self, text: str, code: str = "rejected") -> None:
        super().__init__(code)
        self.text = text


_MAX_VIEW = 100_000
# Stands for a text that a page did not get. An edit that sends it back changes nothing there.
_HIDDEN = "[not shown]"
_ONE = timedelta(days=1)
# How far ahead a series is read before and after a part of it is deleted, and how many of its dates may need
# a command of their own. Each one takes up to a second, and the answer must leave before the request ends.
_QUARTER, _QUARTERS = _ONE * 92, 8
_MOST_ALONE = 6
Window = tuple[date, date]
Identity = tuple[str, str | None]
_Step = tuple[str, str | None, bool]


def _day(value: object) -> date:
    if isinstance(value, str) and _DAY.fullmatch(value):
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    raise ValueError("rejected")


def _reachable(window: Window, today: date) -> bool:
    return 1 <= (window[1] - window[0]).days <= sheet.MAX_DAYS and (today - window[0]).days <= 730 and (window[1] - today).days <= 731


def _window(body: dict[str, Any], today: date) -> Window:
    window = _day(body["start"]), _day(body["end"])
    if not _reachable(window, today):
        raise ValueError("rejected")
    return window


def _asked(body: dict[str, Any], today: date) -> tuple[str, Window | None]:
    """The view and its dates, or none when they are too far away or too many. Without a word it is this month."""
    if body.keys() == {"op", "start", "end"}:
        return "dates", _window(body, today)
    view, go, hidden = body.get("view", "month"), body.get("go", 0), body.get("hidden", [])
    if (
        not body.keys() <= {"op", "view", "at", "last", "go", "hidden"} or view not in sheet.VIEWS or ("last" in body) != (view == "dates")
        or type(go) is not int or abs(go) > 1 or not isinstance(hidden, list) or not all(isinstance(name, str) for name in hidden)
    ):
        raise ValueError("rejected")
    at, last = _day(body["at"]) if "at" in body else today, _day(body["last"]) if "last" in body else None
    with suppress(ValueError, OverflowError):
        if _reachable(window := sheet.window(view, at, go, last), today):
            return view, window
    return view, None


def _midnight(day: date) -> datetime:
    return datetime.combine(day, time(), HOME_ZONE)


def _local(value: str) -> datetime:
    """A datetime-local input must name exactly one real New York minute."""
    if _LOCAL.fullmatch(value):
        try:
            wall = datetime.fromisoformat(value)
            here = wall.replace(tzinfo=HOME_ZONE)
            if here.utcoffset() == here.replace(fold=1).utcoffset():
                return here
        except ValueError:
            pass
    raise ValueError("rejected")


def _point(value: object) -> tuple[datetime, bool]:
    if isinstance(value, dict) and len(value) == 1:
        if "date" in value:
            return _midnight(_day(value["date"])), True
        if isinstance(stamp := value.get("dateTime"), str) and _AWARE.fullmatch(stamp):
            return datetime.fromisoformat(stamp).astimezone(HOME_ZONE), False
    raise ValueError("unavailable")


def _digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:32]


def _plain(value: object) -> str:
    return str(value or "").replace("\r\n", "\n").strip()


def _date_words(at: datetime) -> str:
    return f"{at:%a, %b} {at.day}, {at.year}"


def _clock(at: datetime, *, short: bool = False) -> str:
    half, hour = "AM" if at.hour < 12 else "PM", at.hour % 12 or 12
    if short:
        return f"{hour}{f':{at.minute:02}' if at.minute else ''}{half.lower()}"
    return f"{hour}:{at.minute:02} {half}"


def _identifier(value: object) -> TypeGuard[str]:
    return isinstance(value, str) and bool(re.fullmatch(r"[!-~]{1,512}", value))


@dataclass(frozen=True)
class _Event:
    raw: dict[str, Any]
    fields: dict[str, str]
    recurring: bool
    editable: bool

    @property
    def display_title(self) -> str:
        return self.fields["title"] or calendar_display_title(self.raw.get("summary"), _WHOLE) or ""

    @property
    def day(self) -> date:
        return date.fromisoformat(self.fields["start"][:10])

    @property
    def content(self) -> tuple[str, ...]:
        """What two events have in common when they are the same event."""
        return self.fields["start"], self.fields["end"], *(_plain(self.raw.get(name)) for name in _TEXT.values())

    def shown(self) -> dict[str, str]:
        """Text for reading. It is never written back: what nobody changed keeps what Home Assistant holds."""
        return {
            "title": self.display_title,
            **{key: self.fields[key] or calendar_display_text(self.raw.get(_TEXT[key]), _WHOLE) for key in ("location", "notes")},
        }

    def moments(self) -> tuple[object, ...]:
        """The dates and times as the form shows them."""
        start, end = self.fields["start"], self.fields["end"]
        if len(start) == 10:
            return True, start, str(date.fromisoformat(end) - _ONE)
        return False, start[:10], end[:10], start[11:16], end[11:16]

    def words(self, source: str) -> dict[str, object]:
        """What the month, the day and the event say about its time, and its place in a day."""
        whole = len(self.fields["start"]) == 10
        start, end = (
            _midnight(date.fromisoformat(value)) if whole else datetime.fromisoformat(value).astimezone(HOME_ZONE)
            for value in (self.fields["start"], self.fields["end"])
        )
        if whole:
            end -= _ONE
        many = start.date() != end.date()
        # The zone is named only when the clock changes during the event.
        zones = ["" if start.utcoffset() == end.utcoffset() else f" {at.tzname()}" for at in (start, end)]
        first, last = (
            " · ".join([_date_words(at)] * many + [_clock(at) + zone] * (not whole)) for at, zone in zip((start, end), zones, strict=True)
        )
        span = f"{first} – {last}"
        return {
            "day": "" if many else _date_words(start),
            "when": span if not whole else f"All day · {span}" if many else "All day",
            "times": ("", "") if whole else (_clock(start, short=True), "until " + _clock(end, short=True)),
            # As on Home: whole days first and household chores last.
            "rank": 2 if source == "maintenance" else 0 if whole else 1,
        }

    def identity(self) -> Identity | None:
        uid, occurrence = self.raw.get("uid"), self.raw.get("recurrence_id")
        if not _identifier(uid) or (self.recurring and not _identifier(occurrence)):
            return None
        return uid, occurrence


def _event(raw: dict[str, Any], window: Window) -> _Event | None:
    start, day = _point(raw["start"])
    end, end_day = _point(raw["end"])
    instant = start.astimezone(UTC)
    finish = end.astimezone(UTC)
    if day != end_day or instant > finish or (day and instant == finish):
        raise ValueError("unavailable")
    # Some holiday providers include midnight on the following month. Drop
    # valid out-of-range entries without hiding the entire calendar.
    if start >= _midnight(window[1]) or (end <= _midnight(window[0]) and start < _midnight(window[0])):
        return None
    fields = {key: calendar_title(raw.get(name), _WHOLE) or "" for key, name in _TEXT.items()}
    for key, point in (("start", start), ("end", end)):
        fields[key] = point.date().isoformat() if day else point.isoformat()
    recurring = any(raw.get(key) is not None for key in (
        "recurrence_id", "rrule", "recurring_event_id", "recurrence", "recurring", "recurrence_range",
    ))
    event = _Event(raw, fields, recurring, instant < finish)
    return event if event.display_title else _Event(raw, fields, recurring, False)


def _require_source(ctx: CardContext, target: str) -> None:
    if not ctx.valid() or target not in ctx.entities or ctx.states.get(target) not in ("on", "off"):
        raise ValueError("unavailable")


def _features(ctx: CardContext, target: str) -> int:
    _require_source(ctx, target)
    flags = ctx.attributes.get(target, {}).get("supported_features")
    return flags if type(flags) is int and flags >= 0 else 0


async def _fetch(ctx: CardContext, fetcher: CalendarFetcher, target: str, window: Window) -> list[_Event]:
    _require_source(ctx, target)
    try:
        raw = await fetcher.fetch(target, _midnight(window[0]).isoformat(), _midnight(window[1]).isoformat())
        _require_source(ctx, target)
        if not isinstance(raw, bytes) or len(raw) > 262_144:
            raise ValueError("unavailable")
        rows = json.loads(raw.decode("utf-8"), object_pairs_hook=_no_dupes, parse_constant=_reject_constant)
        if not isinstance(rows, list) or len(rows) > 500 or not all(isinstance(row, dict) for row in rows):
            raise ValueError("unavailable")
        return [event for row in rows if (event := _event(row, window)) is not None]
    except (CalendarFetchError, ProtocolError, KeyError, TypeError, ValueError, OverflowError, RecursionError):
        raise ValueError("unavailable") from None


def _unique_identities(events: list[_Event]) -> set[Identity]:
    """A repeated UID must name distinct, fully identified occurrences throughout."""
    rows = Counter(uid for event in events if _identifier(uid := event.raw.get("uid")))
    ids = {identity for event in events if (identity := event.identity()) is not None}
    distinct = Counter(uid for uid, _ in ids)
    return {
        (uid, occurrence) for uid, occurrence in ids
        if rows[uid] == distinct[uid] and (rows[uid] == 1 or (uid, None) not in ids)
    }


def _project(source: str, window: Window, events: list[_Event], features: int) -> dict[str, Any]:
    """Never infer an identity from a summary, a time, a list index or an HA state."""
    ids = _unique_identities(events)
    rows = []
    for event in events:
        identity = event.identity()
        unique = identity is not None and identity in ids
        # Where a calendar cannot change an event, a new one takes the place of the old.
        edit = unique and event.editable and (bool(features & 4) or features & 3 == 3)
        remove = unique and bool(event.display_title) and bool(features & 2)
        rule = rules.read(event.raw.get("rrule"))
        revision = _digest([source, *map(str, window), event.raw]) if edit or remove else None
        rows.append({
            **event.fields, **event.shown(), **event.words(source), "recurring": event.recurring, "repeat": rule.words() if rule else "",
            "revision": revision, "edit": edit, "remove": remove,
            **({"rule": rule.form(event.day) if rule else "KEEP"} if edit and event.recurring else {}),
        })
    return {
        "available": True, "create": bool(features & 1), "events": rows,
        **({} if features & 4 else {"replaces": "Saving replaces the event. Guests and reminders are not kept."}),
        "revision": _digest([source, *map(str, window), sorted(_digest(event.raw) for event in events)]),
    }


def _viewer_projection(source: str, events: list[_Event]) -> dict[str, Any]:
    """Only the week feed's display fields. Never derive a revision from private data."""
    rows = [{
        "title": event.display_title, "start": event.fields["start"], "end": event.fields["end"], **event.words(source),
        "recurring": event.recurring, "repeat": "", "location": "", "notes": "", "revision": None, "edit": False, "remove": False,
    } for event in events]
    return {"available": True, "create": False, "events": rows, "revision": None}


async def _read(
    ctx: CardContext, now: datetime, body: dict[str, Any], sources: Sources, fetcher: CalendarFetcher, *, viewer: bool,
) -> dict[str, Any]:
    if body.get("op") != "read":
        raise ValueError("rejected")
    today = now.date()
    view, window = _asked(body, today)
    if window is None:
        return {"text": f"Choose 1 to {sheet.MAX_DAYS} days within two years of today."}
    calendars = []
    for source, (label, target) in sources.items():
        if target not in ctx.entities:
            continue
        try:
            events = await _fetch(ctx, fetcher, target, window)
            shown = _viewer_projection(source, events) if viewer else _project(source, window, events, _features(ctx, target))
            # A very busy calendar loses its longest notes before it loses its events.
            over = len(json.dumps(shown)) - _MAX_VIEW
            for event in sorted(shown["events"], key=lambda row: len(row["notes"]), reverse=True):
                if over <= 0:
                    break
                over -= len(json.dumps(event["notes"])) - len(json.dumps(_HIDDEN))
                event["notes"] = _HIDDEN
            # Narrower windows remain usable on very busy calendars.
            if over > 0:
                raise ValueError("unavailable")
        except ValueError:
            shown = {"available": False, "create": False, "events": [], "revision": None}
        calendars.append({"source": source, "label": label, **shown})
    if not ctx.valid() or not any(row["available"] for row in calendars):
        raise ValueError("unavailable")
    into = [(row["source"], row["label"]) for row in calendars if row["create"]]
    return {
        "start": str(window[0]), "end": str(window[1]), "today": str(today), "calendars": calendars,
        **sheet.layout(view, window, calendars, now, body.get("hidden", ())),
        **({} if viewer else {**_CHOICES, "into": into}),
    }


@dataclass(frozen=True)
class _Draft:
    """An event as it goes to Home Assistant, with its written repeat rule or none."""
    data: dict[str, str]
    rule: str = ""

    @property
    def day(self) -> date:
        return date.fromisoformat(self.data["dtstart"][:10])

    @property
    def window(self) -> Window:
        """Its first day is enough to find it."""
        return self.day, self.day + _ONE

    @property
    def sent(self) -> dict[str, str]:
        """Home Assistant takes no event whose start and end have different offsets, as over the night of a clock
        change. It reads UTC as the same moments."""
        start, end = datetime.fromisoformat(self.data["dtstart"]), datetime.fromisoformat(self.data["dtend"])
        if start.utcoffset() == end.utcoffset():
            return self.data
        return {**self.data, "dtstart": start.astimezone(UTC).isoformat(), "dtend": end.astimezone(UTC).isoformat()}

    @property
    def content(self) -> tuple[str, ...]:
        return self.data["dtstart"], self.data["dtend"], *(_plain(self.data[name]) for name in _TEXT.values())

    def matches(self, row: _Event) -> bool:
        return row.content == self.content and row.recurring == bool(self.rule) and rules.same(row.raw.get("rrule"), self.rule)

    def already(self, row: _Event) -> bool:
        """Whether this row stands for the event. One date is no series, but a date of a series is that event."""
        rule = row.raw.get("rrule")
        return row.content == self.content and (not self.rule or (row.recurring and (not rule or rules.same(rule, self.rule))))


def _words(key: str, value: object, base: _Event | None) -> str:
    """One text of the form. What nobody changed stays exactly as Home Assistant holds it."""
    if not isinstance(value, str):
        raise ValueError("rejected")  # noqa: TRY004 - fixed card error contract
    text, held = _plain(value), str(base.raw.get(_TEXT[key]) or "") if base else ""
    if base is not None and text in (base.shown()[key].strip(), _HIDDEN):
        return held
    limit = _CAP[key]
    if key == "title":
        if not text:
            raise _Told("Enter a title.")
        if calendar_title(text, limit) != text:
            raise _Told(f"Not saved. Use at most {limit} plain characters for the title, without links.")
        return text
    if len(text) > limit:
        raise _Told(f"Not saved. The {key} can have {limit} characters.")
    # Line by line, so that a link that is not shown survives a change next to it.
    lines, kept = [], defaultdict[str, list[str]](list)
    for line in held.splitlines():
        kept[calendar_display_text(line, _WHOLE)].append(line)
    if text.split("\n").count(_HIDDEN) not in (0, len(kept[_HIDDEN])):
        raise _Told("Not saved. Keep every line that says “[not shown]”, or remove all of them.")
    for line in text.split("\n"):
        if not kept[line] and calendar_display_text(line, _WHOLE) == _HIDDEN:
            raise _Told(f"Not saved. This display cannot save links or codes in the {key}.")
        lines.append(kept[line].pop(0) if kept[line] else calendar_display_text(line, _WHOLE))
    return "\n".join(lines).strip()


def _moments(form: Mapping[str, Any], base: _Event | None, today: date) -> tuple[str, str]:
    """Start and end as Home Assistant takes them, an all-day end exclusive."""
    given = (True, form["start"], form["end"]) if form["allDay"] is True else (False, *(form[key] for key in ("start", "end", "from", "to")))
    if base is not None and given == base.moments():
        return base.fields["start"], base.fields["end"]
    if not all(isinstance(value, str) for value in given[1:]):
        raise ValueError("rejected")
    try:
        first, last = _day(form["start"]), _day(form["end"])
        if form["allDay"] is True:
            start, end = str(first), str(last + _ONE)
        else:
            begin, finish = _local(f"{first}T{form['from']}"), _local(f"{last}T{form['to']}")
            start, end = begin.isoformat(), finish.isoformat()
    except (ValueError, OverflowError):
        raise _Told("Not saved. Enter full dates and times. A time that the clock change skips or repeats does not work.") from None
    if last < first or (form["allDay"] is not True and begin >= finish):
        raise _Told("Not saved. The end must come after the start.")
    if abs((first - today).days) > 3660 or (last - first).days > 3660:
        raise _Told("Not saved. Choose dates within ten years.")
    return start, end


def _draft(form: object, today: date, base: _Event | None = None, series: str = "", *, single: bool = False) -> _Draft:
    if not isinstance(form, dict) or form.keys() != _FORM or type(form["allDay"]) is not bool:
        raise ValueError("rejected")
    text = {name: _words(key, form[key], base) for key, name in _TEXT.items()}
    start, end = _moments(form, base, today)
    draft = _Draft({**text, "dtstart": start, "dtend": end})
    timed = len(start) > 10
    if single:
        return draft
    if form["repeat"] == "KEEP":
        if not series:
            raise _Told("Not saved. The calendar does not say how this series repeats. Choose “This and later” and how it repeats, or change only this one.")
        return _Draft(draft.data, rules.kept(series, timed=timed))
    try:
        rule = rules.wanted(form)
    except ValueError:
        raise _Told("Not saved. Repeat every 1 to 99, up to 9999 times or until a date.") from None
    if rule is None:
        return draft
    if rule.until and rule.until < draft.day:
        raise _Told("Not saved. The last date comes before the first.")
    return _Draft(draft.data, rule.on(draft.day).text(timed=timed))


def _ruled(row: _Event) -> datetime | None:
    """Where the rule put this date of a series. Its ID says so, also after somebody has moved it."""
    try:
        at = datetime.fromisoformat(str(row.raw.get("recurrence_id") or "").rsplit("_", 1)[-1])
    except ValueError:
        return None
    return at.astimezone(HOME_ZONE) if at.tzinfo else at.replace(tzinfo=HOME_ZONE)


def _crossed(row: _Event, chosen: _Event) -> bool:
    """Somebody moved this date over the chosen one, so it is shown on the other side of it than the rule put it."""
    first, at = chosen.fields["start"][:16], _ruled(row)
    if at is None or row.identity() == chosen.identity():
        return False
    return (f"{at:%Y-%m-%dT%H:%M}" >= first) != (row.fields["start"][:16] >= first)


def _part(events: Iterable[_Event], chosen: _Event, scope: str) -> list[_Event]:
    """The dates of one series that a change takes. A date counts by where it is shown now.

    To delete this and later ("future") takes every date that is shown there. To change them ("rest") leaves alone
    what somebody moved there from before the chosen date.
    """
    if scope == "one":
        return [chosen]
    first = chosen.fields["start"][:16]
    return [
        row for row in events if row.raw.get("uid") == chosen.raw["uid"]
        and (scope == "all" or row.fields["start"][:16] >= first)
        and not (scope == "rest" and _crossed(row, chosen))
    ]


async def _acknowledged(command: Awaitable[Any]) -> bool:
    """Whether Home Assistant said that it did it. An error that rules the write out is raised."""
    try:
        await command
    except Refused as exc:
        # An unexpected error can follow a finished write. It answers nothing, as silence does.
        if exc.code not in (None, "unknown_error"):
            raise ValueError("refused") from None
        return False
    except ValueError as exc:
        # Any other error came before the write.
        if str(exc) != "unconfirmed":
            raise
        return False
    return True


async def _around(ctx: CardContext, fetcher: CalendarFetcher, target: str, chosen: _Event) -> list[_Event]:
    """The dates from three months before this one to two years after it, in reads small enough for a busy calendar."""
    starts = [chosen.day + _QUARTER * n for n in range(-1, _QUARTERS)]
    pages = await asyncio.gather(*(_fetch(ctx, fetcher, target, (start, start + _QUARTER)) for start in starts))
    # An event over the end of one read is in the next one too.
    return list({row.identity() or id(row): row for rows in pages for row in rows}.values())


def _short_day_before(row: _Event) -> bool:
    at, day = _point(row.raw["start"])
    return not day and at.astimezone(UTC) - (at - _ONE).astimezone(UTC) < _ONE


async def _steps(ctx: CardContext, fetcher: CalendarFetcher, target: str, chosen: _Event, scope: str) -> tuple[list[_Step], list[_Event]]:
    """The commands that delete that part, most of it with the first, and the moved dates that are to stay.

    What cannot be done as a whole is refused here.
    """
    uid, occurrence = chosen.identity() or ("", None)
    if scope in ("one", "all"):
        return [(uid, None if scope == "all" else occurrence, False)], []
    known = _part(await _around(ctx, fetcher, target, chosen), chosen, "all")
    part = sorted(_part(known, chosen, scope), key=lambda row: row.fields["start"][:16])
    # Home Assistant ends a series only at a date that still follows its rule. One that was changed on its own
    # stays behind, has no rule and needs a command.
    ruled = [row for row in part if row.raw.get("rrule")]
    if not any(row.raw.get("rrule") for row in known):
        # No date has one when the series has a second line beside its rule, such as left-out dates. Then most
        # dates are alike and lie where their own IDs say. A few can be all that is left of a series that has
        # ended, changed in the same way. To end it there would bring back the dates before. So no more than can
        # go alone do so, unless they are too far apart for all to be known, as in a yearly series.
        def kind(row: _Event) -> tuple[str, ...]:
            return row.fields["end"][10:16], *row.content[2:]

        still = [row for row in part if _ruled(row) == _point(row.raw["start"])[0]]
        usual = Counter(map(kind, still)).most_common(1)
        alike = [row for row in still if kind(row) == usual[0][0]]
        ruled = alike if len(alike) > _MOST_ALONE or alike and alike[-1].day - chosen.day > _ONE * 300 else []
    alone = [row for row in part if row not in ruled]
    if ruled and _short_day_before(ruled[0]):
        # Google's library ends a series 24 hours before this date. Over the change to summer time that
        # takes the day before as well, so this one goes alone and the series ends at the next. It is the first
        # to go: the end of the series may have taken one of the others, and then nothing after that one goes.
        alone.insert(0, ruled.pop(0))
    if not part:
        raise ValueError("conflict")
    if len(alone) > _MOST_ALONE:
        raise _Told("Not changed. Too many later dates of this series were changed on their own. Use the calendar app for this.")
    moved = [row for row in known if row not in part and _crossed(row, chosen)]
    if ruled:
        # The end of a series counts by the rule. A calendar may drop a date that the rule put behind it, also
        # when somebody moved that one to a day before.
        cut = _point(ruled[0].raw["start"])[0]
        if ahead := [row for row in moved if (at := _ruled(row)) and at >= cut]:
            raise _Told(f"Not changed. Dates that were moved before this one could get lost: {_days(ahead)}. Use the calendar app for this.")
    return [
        (*identity, onward) for row, onward in [*((row, True) for row in ruled[:1]), *((row, False) for row in alone)]
        if (identity := row.identity())
    ], moved


def _days(rows: Iterable[_Event]) -> str:
    return "; ".join(_date_words(_midnight(day)) for day in sorted({row.day for row in rows}))


def _told_of(moved: list[_Event], left: set[Identity | None]) -> str:
    """What became of the dates that somebody had moved over the chosen one."""
    stay, lost = [row for row in moved if row.identity() in left], [row for row in moved if row.identity() not in left]
    return (f" Dates that were moved on their own stay where they are: {_days(stay)}." if stay else "") + (
        f" Dates that were moved on their own are gone too: {_days(lost)}." if lost else "")


async def _delete(ctx: CardContext, target: str, steps: list[_Step]) -> None:
    for number, (uid, occurrence, onward) in enumerate(steps):
        try:
            if not await _acknowledged(ctx.change_calendar_event(target, "delete", uid, occurrence, None, onward=onward)):
                return
        except ValueError:
            if not number:
                raise
            return  # Something is gone already. The next read tells how much.


def _deletion(
    at: float, fetcher: CalendarFetcher, target: str, window: Window, before: list[_Event], chosen: _Event, scope: str, moved: list[_Event],
) -> _Sent:
    """The deletion of that part of an event: how to see that it arrived, and what is left to do and to say then."""
    uid, goes = chosen.raw["uid"], {row.identity() for row in _part(before, chosen, scope)}
    kept = Counter(row.identity() for row in before if row.raw.get("uid") == uid and row.identity() not in goes)
    loose = {row.identity() for row in moved}

    def gone(after: list[_Event]) -> bool:
        # Losing other dates is not success. One that was moved over the chosen one is told of. After "This and
        # later" a few that were changed on their own may still be there. They are looked for below.
        rows = Counter(row.identity() for row in after if row.raw.get("uid") == uid)
        rest, late = rows - kept, {row.identity() for row in _part(after, chosen, scope)} if scope not in ("one", "all") else set()
        return (
            (kept - rows).keys() <= loose and all(row.identity() is not None for row in after)
            and rest.keys() <= late and chosen.identity() not in rest and rest.total() <= _MOST_ALONE
        )

    async def rest(ctx: CardContext, started: float) -> str:
        if scope in ("one", "all"):
            return ""
        try:
            # Only a date changed in a way that Home Assistant does not show can still be there.
            left = _part(rows := await _around(ctx, fetcher, target, chosen), chosen, scope)
            if 0 < len(left) <= _MOST_ALONE and asyncio.get_running_loop().time() < started + _LAST_READ / 2:
                with suppress(ValueError):
                    await _delete(ctx, target, [(*identity, False) for row in left if (identity := row.identity())])
                left = _part(rows := await _around(ctx, fetcher, target, chosen), chosen, scope)
        except ValueError:
            raise ValueError("unconfirmed") from None
        if left:
            first = min(left, key=lambda row: row.day).day
            raise _Told(f"Not finished. Later dates of this series are still there, the first on {_date_words(_midnight(first))}.")
        return _told_of(moved, {row.identity() for row in rows})

    return _Sent(at, target, window, gone, rest=rest)


async def _take_out(ctx: CardContext, fetcher: CalendarFetcher, deletion: _Sent, steps: list[_Step], started: float) -> str:
    """Deletes that part, and says what became of the dates that were moved over the chosen one."""
    await _delete(ctx, deletion.target, steps)
    if not await _confirm(ctx, fetcher, deletion, started + _LAST_READ):
        raise ValueError("unconfirmed")
    assert deletion.rest is not None
    return await deletion.rest(ctx, started)


async def _first_day(ctx: CardContext, fetcher: CalendarFetcher, target: str, member: _Event, series: str, started: float) -> date:
    """The first date of a series, which Home Assistant does not name.

    The rule says where earlier dates would lie, so a few one-day reads find where they begin.
    """
    rule = rules.read(series)
    if rule is None:
        raise _Told("Not saved. This repeat rule is too special to change as a whole. Choose “This and later”.")

    async def shown(start: date, days: int = 1) -> set[date]:
        """The dates in that time, each where the rule put it. Another one can have been moved there."""
        if asyncio.get_running_loop().time() > started + _LAST_READ / 2:
            raise ValueError("unavailable")
        rows = await _fetch(ctx, fetcher, target, (start, start + _ONE * days))
        return {(_ruled(row) or _midnight(row.day)).date() for row in rows if row.raw.get("uid") == member.raw["uid"] and row.day >= start}

    async def reaches(day: date, steps: int) -> bool:
        # A few dates can have been deleted on their own.
        days = [*islice(rule.earlier(day, steps), 3)]
        return any(at in there for at, there in zip(days, await asyncio.gather(*map(shown, days)), strict=True))

    first = member.day
    while True:
        known, beyond = 0, 1
        while await reaches(first, beyond):
            known, beyond = beyond, beyond * 2
        while beyond - known > 1:
            middle = (known + beyond) // 2
            known, beyond = (middle, beyond) if await reaches(first, middle) else (known, middle)
        first = next(rule.earlier(first, known), first)
        # Earlier ones on another weekday of the rule, before a longer gap, or moved on their own.
        spans = await asyncio.gather(*(shown(first - _ONE * 120 * n, 120) for n in (1, 2, 3)))
        before = min(day for days in (*spans, {first}) for day in days)
        if before == first:
            return first
        first = before


def _from(draft: _Draft, start: date) -> _Draft:
    """The same event on another first day, at the same time of day."""
    data, shift = dict(draft.data), start - draft.day
    for key in ("dtstart", "dtend"):
        value = data[key]
        day = date.fromisoformat(value[:10]) + shift
        data[key] = str(day) if len(value) == 10 else _local(f"{day}T{value[11:16]}").isoformat()
    return _Draft(data, draft.rule)


async def _place(ctx: CardContext, fetcher: CalendarFetcher, target: str, chosen: _Event, place: date) -> date:
    """Where a kept rule goes on from a date that was moved on its own: at the first of these dates by the rule.

    From the day it was moved to, a weekly rule would begin a week later.
    """
    known = _part(await _around(ctx, fetcher, target, chosen), chosen, "all")
    part = _part(known, chosen, "rest")
    days = {row.identity(): at.date() for row in known if (at := _ruled(row))}
    if any(days.get(row.identity(), place) > place for row in known if row not in part):
        raise _Told("Not saved. This date was moved past a later one of its series. Choose how it repeats, or change only this one.")
    return min([place, *(day for row in part if (day := days.get(row.identity(), place)) >= chosen.day)])


def _whole(draft: _Draft, chosen: _Event, first: date) -> _Draft:
    """The changed series from its own first date on, as far from there as this date was moved.

    That is the first day from which the rule also reaches the day in the form. In a series of every
    second week, a start one week off would miss it and move all the other dates.
    """
    moved, rule = draft.day - chosen.day, rules.read(draft.rule)
    start = first + moved
    if not moved or rule is None:
        return _from(draft, start)
    if rule.unit == "WEEKLY":
        # Whole weeks move every weekday of the rule. Less than that moves only this one, within its week or out of it.
        weeks = _ONE * 7 * int(moved / (_ONE * 7))
        start = max(start, rule.week(first) + (rule.week(draft.day) - rule.week(chosen.day))) if moved < weeks else first + weeks
    elif rule.unit != "DAILY":
        # Months differ in length, so count in months and not in days.
        months = first.year * 12 + first.month + (draft.day.year - chosen.day.year) * 12 + draft.day.month - chosen.day.month - 1
        start = date(months // 12, months % 12 + 1, 1)
    days = (start + _ONE * n for n in range((draft.day - start).days))
    return _from(draft, next((day for day in days if rule.fits(day) and rule.has(day, draft.day)), draft.day))


# Seconds between the reads after a write, and when the last may start, counted from the
# request. The answer must leave before the card request ends at 12 seconds.
_PAUSES = (0, 1, 1, 2, 2, 2, 2)
_LAST_READ = 10.0
# HA polls Google every 15 minutes. Until then an event its first sync missed can still appear.
_MAY_APPEAR = 16 * 60


@dataclass(frozen=True)
class _Sent:
    """A change that went to HA once, and how to see that it arrived."""
    at: float
    target: str
    window: Window
    arrived: Callable[[list[_Event]], bool]
    # An event that replaces another one is asked for again until the old one is gone.
    replaces: bool = False
    # It never went out: the calendar did not answer before, or refused it.
    unsent: bool = False
    # A deletion: what is left to do and to say when the next tap finds that it has arrived.
    rest: Callable[[CardContext, float], Awaitable[str]] | None = None


async def _confirm(ctx: CardContext, fetcher: CalendarFetcher, change: _Sent, last: float) -> bool:
    loop = asyncio.get_running_loop()
    for pause in _PAUSES:
        if loop.time() + pause > last:
            break
        await asyncio.sleep(pause)
        try:
            async with asyncio.timeout_at(last + 1):
                events = await _fetch(ctx, fetcher, change.target, change.window)
        except (ValueError, TimeoutError):
            # A failed read says nothing about the change. A closed sheet ends the wait.
            if not ctx.valid():
                break
            continue
        if change.arrived(events):
            return True
    return False


def _settle(sent: dict[str, _Sent], target: str, rows: list[_Event]) -> None:
    """What has arrived is an ordinary event again. It may be deleted and then added once more."""
    for key in [key for key, event in sent.items() if event.target == target and not event.replaces and not event.rest and event.arrived(rows)]:
        del sent[key]


def _sending(target: str, draft: _Draft, old: _Event | None) -> str:
    return _digest([target, *draft.content, draft.rule, *((old.identity() or ()) if old else ())])


async def _add(
    ctx: CardContext, fetcher: CalendarFetcher, sent: dict[str, _Sent], target: str, label: str, draft: _Draft,
    old: _Event | None, last: float, again: bool,
) -> tuple[bool, bool]:
    """Send a new event once from any display, whatever its page showed. Asking again only looks for it.

    Returns whether it is there, and whether Home Assistant said that it saved it.
    """
    uid, key = old.raw["uid"] if old else None, _sending(target, draft, old)

    def new(row: _Event) -> bool:
        return uid is None or row.raw.get("uid") != uid

    saved, change = False, sent.get(key)
    if change is None or change.unsent:
        # Only what this gateway knows nothing of may have gone out before it started.
        again = again and change is None
        unsent = _Sent(ctx.now, target, draft.window, lambda rows: False, unsent=True)
        if not again:
            sent[key] = unsent
        there = await _fetch(ctx, fetcher, target, draft.window)
        _settle(sent, target, there)
        if not again and any(new(row) and draft.already(row) for row in there):
            raise _Told(f"Not saved. This event is already in {label}.", "conflict")
        if not _features(ctx, target) & 1:
            raise ValueError("rejected")
        # Exactly one attempt. Even an ACK is not a confirmed result.
        change = sent[key] = _Sent(
            ctx.now, target, draft.window, lambda rows: sum(new(row) and draft.matches(row) for row in rows) == 1, old is not None,
        )
        try:
            if draft.rule and not again:
                saved = await _acknowledged(ctx.add_calendar_series(target, draft.sent, draft.rule))
            elif not again:
                kind = "date" if len(draft.data["dtstart"]) == 10 else "date_time"
                saved = await _acknowledged(ctx.call("calendar", "create_event", target, {
                    f"start_{kind}": draft.sent["dtstart"], f"end_{kind}": draft.sent["dtend"],
                    **{name: draft.data[name] for name in _TEXT.values()},
                }))
        except ValueError:
            sent[key] = unsent
            raise
    arrived = await _confirm(ctx, fetcher, change, last)
    if arrived and old is None:
        sent.pop(key, None)
    return arrived, saved


def _earlier(body: dict[str, Any]) -> bool:
    """A request of the client before this one, which reads errors as status codes. Remove after one release."""
    return ("into" if body.get("op") == "create" else "scope") not in body


def _as_form(body: dict[str, Any]) -> dict[str, Any]:
    """The same request as a form: one event without a repeat rule, or one date of a series."""
    event = body.get("event")
    if body.get("op") == "delete":
        return {**body, "scope": "one"}
    if not isinstance(event, dict) or event.keys() != _WINDOW.union(_TEXT) or not all(isinstance(value, str) for value in event.values()):
        raise ValueError("rejected")
    day = _DAY.fullmatch(event["start"]) is not None
    form = {
        **{key: event[key] for key in _TEXT}, "allDay": day, "start": event["start"][:10],
        "end": str(_day(event["end"]) - _ONE) if day else event["end"][:10], "from": event["start"][11:], "to": event["end"][11:],
        "repeat": "", "every": 1, "days": [], "ends": "", "limit": "",
    }
    rest = {key: value for key, value in body.items() if key != "event"}
    if body["op"] == "edit":
        return {**rest, "form": form, "scope": "one"}
    if body.keys() != _BASE | {"op", "event"}:
        raise ValueError("rejected")
    return {"op": "create", "into": [body["source"]], "form": form}


_BASE = frozenset({"source", "revision", "start", "end"})
# For each action what its request must have, and what it may have as well.
_ASKED: dict[str, tuple[frozenset[str], frozenset[str]]] = {
    "create": (frozenset({"into", "form"}), _BASE),
    "edit": (_BASE | {"form", "scope"}, frozenset({"into"})),
    "delete": (_BASE | {"confirm", "scope"}, frozenset()),
}


async def _handle(
    ctx: CardContext, body: dict[str, Any], sources: Sources, fetcher: CalendarFetcher | None, sent: dict[str, _Sent],
    again: bool = False,
) -> dict[str, Any]:
    started = asyncio.get_running_loop().time()
    if fetcher is None:
        raise ValueError("unavailable")
    if not isinstance(body, dict) or not isinstance(op := body.get("op"), str):
        raise ValueError("rejected")  # noqa: TRY004 - fixed card error contract
    now = datetime.fromtimestamp(ctx.now, HOME_ZONE)
    today = now.date()
    if op == "read":
        return await _read(ctx, now, body, sources, fetcher, viewer=False)

    if op in _ASKED and _earlier(body):
        body = _as_form(body)
    required, optional = _ASKED.get(op, (frozenset(), frozenset()))
    if not required or not required <= body.keys() or body.keys() - required - {"op"} not in (frozenset(), optional):
        raise ValueError("rejected")
    scope = body.get("scope", "one")
    if scope not in ("one", "future", "all") or (op == "delete" and body["confirm"] is not True):
        raise ValueError("rejected")
    into = body.get("into", [body.get("source")])
    if not isinstance(into, list) or not 0 < len(into) <= len(sources) or not all(isinstance(name, str) and name in sources for name in into) or len(set(into)) != len(into):
        raise ValueError("rejected")
    for old in [old for old, event in sent.items() if event.at + _MAY_APPEAR < ctx.now]:
        del sent[old]

    chosen: _Event | None = None
    if "source" in body:
        if not isinstance(source := body["source"], str) or source not in sources:
            raise ValueError("rejected")
        if not isinstance(body["revision"], str) or not re.fullmatch(r"[a-f0-9]{32}", body["revision"]):
            raise ValueError("rejected")
        window, target = _window(body, today), sources[source][1]
        features = _features(ctx, target)
        if (op == "delete" and not features & 2) or (op == "edit" and not (features & 4 or features & 3 == 3)):
            raise ValueError("rejected")
        before = await _fetch(ctx, fetcher, target, window)
        _settle(sent, target, before)
        view = _project(source, window, before, features)
        allowed = {"create": "revision", "edit": "edit", "delete": "remove"}[op]
        matches = [row for row, shown in zip(before, view["events"], strict=True)
                   if shown["revision"] == body["revision"] and shown[allowed]]
        tap = f"{op} {scope} {body['revision']}"
        if len(matches) != 1 or (matches[0].identity() is None) or (scope != "one" and not matches[0].recurring):
            if (deletion := sent.get(tap)) and deletion.rest and deletion.arrived(before):
                # The display lost its link while the event was being deleted, and asks once more.
                return {"confirmed": True, "text": "Deleted." + await deletion.rest(ctx, started)}
            if op == "delete":  # Perhaps by the same person's first tap. So nothing here says "not deleted".
                raise _Told("This event is already gone, or it has changed in the meantime. Go back and look at it again.", "conflict")
            raise ValueError("conflict")
        chosen = matches[0]
        if _features(ctx, target) != features:
            raise ValueError("rejected")

    if op == "delete":
        assert chosen is not None
        steps, moved = await _steps(ctx, fetcher, target, chosen, scope)
        sent[tap] = _deletion(ctx.now, fetcher, target, window, before, chosen, scope, moved)
        try:
            told = await _take_out(ctx, fetcher, sent[tap], steps, started)
        except ValueError as exc:
            if str(exc) == "refused":
                del sent[tap]  # It was not deleted.
            raise
        return {"confirmed": True, "text": "Deleted." + told}

    labels = {name: sources[name] for name in into}
    if any(not _features(ctx, entity) & 1 for _, entity in labels.values()) and not (op == "edit" and into == [source] and features & 4):
        raise ValueError("rejected")
    if op == "create":
        return await _create(ctx, fetcher, sent, list(labels.values()), _draft(body["form"], today, chosen), started, again)

    assert chosen is not None
    # A date that was changed on its own no longer carries the rule. Another one of the series does.
    member = chosen if chosen.raw.get("rrule") else next((row for row in _part(before, chosen, "all") if row.raw.get("rrule")), chosen)
    series = member.raw.get("rrule") or ""
    draft = _draft(body["form"], today, chosen, series, single=chosen.recurring and scope == "one")
    stays, known, rule = into == [source], rules.read(series), rules.read(draft.rule)
    keeps, fits = body["form"]["repeat"] == "KEEP", known is not None and known.fits(draft.day)
    if known and rule == known.on(chosen.day) and (fits or draft.day == chosen.day):
        draft, keeps = _Draft(draft.data, rules.kept(series, timed=len(draft.data["dtstart"]) > 10)), True
    if stays and draft.content == chosen.content and (scope == "one" and not draft.rule or rules.same(series, draft.rule)):
        raise _Told("Nothing has changed.")
    # In place only for one event. A series that no longer repeats loses its other dates below.
    if stays and features & 4 and not draft.rule and (scope == "one" or not chosen.recurring):
        identity = chosen.identity()
        assert identity is not None
        await _acknowledged(ctx.change_calendar_event(target, "edit", *identity, draft.sent))

        def changed(after: list[_Event]) -> bool:
            current = [row for row in after if row.identity() == identity]
            return identity in _unique_identities(after) and len(current) == 1 and current[0].content == draft.content

        if not await _confirm(ctx, fetcher, _Sent(ctx.now, target, draft.window, changed), started + _LAST_READ):
            raise ValueError("unconfirmed")
        return {"confirmed": True, "text": "Event saved."}

    place = at.date() if (at := _ruled(chosen)) else chosen.day
    if scope == "future" and keeps and draft.day != chosen.day and not fits:
        raise _Told("Not saved. This day does not fit how the series repeats. Choose how it repeats.")
    if scope == "future" and keeps and draft.day == chosen.day != place:
        place = await _place(ctx, fetcher, target, chosen, place)
        draft = _from(draft, place)
    if scope == "all" and draft.rule:
        draft = _whole(draft, chosen, await _first_day(ctx, fetcher, target, member, series, started))
    elif scope == "future" and "COUNT=" in draft.rule:
        # The number counts the whole series, so the dates that stay have used some of it.
        if known is None or rule is None or rule.count is None:
            raise _Told("Not saved. Choose another repeat rule for this one.")
        left = rule.count - known.dates_before(await _first_day(ctx, fetcher, target, member, series, started), place)
        if left < 1:
            raise _Told("Not saved. This series already has that many earlier dates.")
        draft = _Draft(draft.data, replace(rule, count=left).text(timed=len(draft.data["dtstart"]) > 10))
    return await _replace(ctx, fetcher, sent, list(labels.values()), draft, target, window, before, chosen, scope, started, again)


async def _create(
    ctx: CardContext, fetcher: CalendarFetcher, sent: dict[str, _Sent], into: list[tuple[str, str]], draft: _Draft, started: float,
    again: bool,
) -> dict[str, Any]:
    results: list[tuple[str, bool, str]] = []
    waits: list[bool] = []

    async def one(label: str, target: str) -> None:
        try:
            there, _ = await _add(ctx, fetcher, sent, target, label, draft, None, started + _LAST_READ, again)
            waits.append(not there)
            # False is a promise: this event was sent, and trying again only looks for it.
            results.append((label, there, "Event saved." if there else "Not confirmed. It was sent and may still appear. Trying again only checks."))
        except ValueError as exc:
            if len(into) == 1:
                raise
            # Asking again for all of them finds the first one in its place.
            exists = isinstance(exc, _Told)
            results.append((label, exists, "Already there." if exists else _SAID.get(str(exc), _SAID["unconfirmed"])))

    for label, target in into:
        await one(label, target)
    confirmed = all(ok for _, ok, _ in results)
    text = results[0][2] if len(results) == 1 else " ".join(f"{label}: {said}" for label, _, said in results)
    return {"confirmed": confirmed, "text": text, **({"open": True} if any(waits) else {})}


async def _replace(
    ctx: CardContext, fetcher: CalendarFetcher, sent: dict[str, _Sent], into: list[tuple[str, str]], draft: _Draft,
    target: str, window: Window, before: list[_Event], chosen: _Event, scope: str, started: float, again: bool,
) -> dict[str, Any]:
    """The changed event first. The old one goes when the new one is there, or Home Assistant said that it saved it."""
    scope = "rest" if scope == "future" else scope
    # Known before anything is sent: whether the old one can go as a whole.
    steps, moved = await _steps(ctx, fetcher, target, chosen, scope)
    for label, entity in into:
        there, saved = await _add(ctx, fetcher, sent, entity, label, draft, chosen, started + _LAST_READ / 2, again)
        if not there and not saved:
            return {"confirmed": False, "open": True, "text": "Not confirmed. The change was sent and may still appear. The old event stays until then. Trying again only checks."}
    try:
        told = await _take_out(ctx, fetcher, _deletion(ctx.now, fetcher, target, window, before, chosen, scope, moved), steps, started)
    except _Told as exc:
        return {"confirmed": False, "open": True, "text": f"The changed event is saved. {exc.text}"}
    except ValueError:
        return {"confirmed": False, "open": True, "text": "The changed event is saved, but the old one is still there. Try again, or delete the old one."}
    for _, entity in into:
        # Only this change. Another display may still have to remove its own old event.
        sent.pop(_sending(entity, draft, chosen), None)
    return {"confirmed": True, "text": "Event saved." + told}
