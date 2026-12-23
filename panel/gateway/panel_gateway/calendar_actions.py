"""On-demand calendar ranges and single-event actions for the wall panel.

A week entry key is a display key, never an event identity. Read HA's REST
calendar endpoint because calendar.get_events omits UID and recurrence ID.
Re-read the same source and window before dispatch.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from types import ModuleType
from typing import Any, Protocol, TypeGuard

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
    ) -> None: ...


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

    async def handle(ctx: CardContext, body: dict[str, Any]) -> dict[str, Any]:
        return await _handle(ctx, body, sources, fetcher, sent)

    async def read_view(ctx: CardContext, body: dict[str, Any]) -> dict[str, Any]:
        if fetcher is None:
            raise ValueError("unavailable")
        today = datetime.fromtimestamp(ctx.now, HOME_ZONE).date()
        return await _read(ctx, today, body, sources, fetcher, viewer=True)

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
# Longest text shown for reading. What can be written stays at the title limit.
_SHOWN = {"location": 240, "notes": 1000}
_UNITS = {"DAILY": "day", "WEEKLY": "week", "MONTHLY": "month", "YEARLY": "year"}
_WEEKDAYS = {"MO": "Mon", "TU": "Tue", "WE": "Wed", "TH": "Thu", "FR": "Fri", "SA": "Sat", "SU": "Sun"}
_MAX_DAYS = 42
_ONE = timedelta(days=1)
Window = tuple[date, date]
Identity = tuple[str, str | None]


def _day(value: object) -> date:
    if isinstance(value, str) and _DAY.fullmatch(value):
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    raise ValueError("rejected")


def _window(body: dict[str, Any], today: date) -> Window:
    if body == {"op": "read"}:
        # The month in whole weeks from Sunday, as the client's own months.
        first = today.replace(day=1)
        end = (first + timedelta(days=32)).replace(day=1)
        return first - timedelta(days=first.isoweekday() % 7), end + timedelta(days=-end.isoweekday() % 7)
    start, end = _day(body["start"]), _day(body["end"])
    if not 1 <= (end - start).days <= _MAX_DAYS or (today - start).days > 730 or (end - today).days > 731:
        raise ValueError("rejected")
    return start, end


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


def _repeat(rule: object) -> str:
    """A plain repeat rule in words, or nothing for one that needs more than a few."""
    if not isinstance(rule, str) or len(rule) > 200:
        return ""
    parts = dict(part.split("=", 1) for part in rule.split(";") if "=" in part)
    unit, every = _UNITS.get(parts.pop("FREQ", "")), parts.pop("INTERVAL", "1")
    days = [_WEEKDAYS.get(day) for day in parts.pop("BYDAY", "").split(",") if day]
    if unit is None or not re.fullmatch(r"[1-9][0-9]?", every) or not parts.keys() <= {"UNTIL", "COUNT", "WKST"}:
        return ""
    if days and (unit != "week" or None in days):
        return ""
    text = f"Every {unit}" if every == "1" else f"Every {every} {unit}s"
    return f"{text} on {', '.join(day for day in days if day)}" if days else text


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
        # Preserve strict fields for write eligibility and exact read-back.
        return self.fields["title"] or calendar_display_title(self.raw.get("summary")) or ""

    def shown(self) -> dict[str, str]:
        """Text for reading. An editable event has only what the strict fields hold."""
        return {
            "title": self.display_title,
            **{key: self.fields[key] or calendar_display_text(self.raw.get(_TEXT[key]), limit) for key, limit in _SHOWN.items()},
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
    fields = {key: calendar_title(raw.get(name)) or "" for key, name in _TEXT.items()}
    # Never edit a lossy projection, e.g. a hidden URL in the notes or an
    # ambiguous minute during the autumn clock change.
    exact = all((raw.get(name) if raw.get(name) is not None else "") == fields[key] for key, name in _TEXT.items())
    for key, point in (("start", start), ("end", end)):
        fields[key] = point.date().isoformat() if day else point.isoformat()
        if not day and (point.second or point.microsecond or point.utcoffset() != point.replace(fold=1-point.fold).utcoffset()):
            exact = False
    recurring = any(raw.get(key) is not None for key in (
        "recurrence_id", "rrule", "recurring_event_id", "recurrence", "recurring", "recurrence_range",
    ))
    return _Event(raw, fields, recurring, exact and instant < finish and bool(fields["title"]))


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
        edit = unique and event.editable and bool(features & 4)
        remove = unique and bool(event.fields["title"]) and bool(features & 2)
        revision = _digest([source, *map(str, window), event.raw]) if edit or remove else None
        rows.append({
            **event.fields, **event.shown(), "recurring": event.recurring, "repeat": _repeat(event.raw.get("rrule")),
            "revision": revision, "edit": edit, "remove": remove,
        })
    return {
        "available": True, "create": bool(features & 1), "events": rows,
        "revision": _digest([source, *map(str, window), sorted(_digest(event.raw) for event in events)]),
    }


def _viewer_projection(events: list[_Event]) -> dict[str, Any]:
    """Only the week feed's display fields. Never derive a revision from private data."""
    rows = [{
        "title": event.display_title, "start": event.fields["start"], "end": event.fields["end"],
        "recurring": event.recurring, "repeat": "", "location": "", "notes": "", "revision": None, "edit": False, "remove": False,
    } for event in events]
    return {"available": True, "create": False, "events": rows, "revision": None}


async def _read(
    ctx: CardContext, today: date, body: dict[str, Any], sources: Sources, fetcher: CalendarFetcher, *, viewer: bool,
) -> dict[str, Any]:
    if body.get("op") != "read" or body.keys() not in ({"op"}, {"op", "start", "end"}):
        raise ValueError("rejected")
    window = _window(body, today)
    calendars = []
    for source, (label, target) in sources.items():
        if target not in ctx.entities:
            continue
        try:
            events = await _fetch(ctx, fetcher, target, window)
            view = _viewer_projection(events) if viewer else _project(source, window, events, _features(ctx, target))
            # A very busy calendar loses the notes that nobody can edit before it loses its events.
            if len(json.dumps(view)) > 20000:
                for event in view["events"]:
                    if event["notes"] and not event["edit"]:
                        event["notes"] = "[not shown]"
            # Narrower windows remain usable on very busy calendars.
            if len(json.dumps(view)) > 20000:
                raise ValueError("unavailable")
        except ValueError:
            view = {"available": False, "create": False, "events": [], "revision": None}
        calendars.append({"source": source, "label": label, **view})
    if not ctx.valid() or not any(row["available"] for row in calendars):
        raise ValueError("unavailable")
    return {"start": str(window[0]), "end": str(window[1]), "today": str(today), "calendars": calendars}


def _draft(value: object, today: date, *, create: bool) -> tuple[dict[str, str], dict[str, str], Window]:
    if not isinstance(value, dict) or value.keys() != _WINDOW.union(_TEXT):
        raise ValueError("rejected")
    if not all(isinstance(v, str) for v in value.values()) or not value["title"]:
        raise ValueError("rejected")
    data: dict[str, str] = {}
    for key, name in _TEXT.items():
        text = value[key]
        if text and calendar_title(text) != text:
            raise ValueError("rejected")
        data[name] = text
    fields = dict(value)
    if _DAY.fullmatch(value["start"]):
        window = _window(value, today)
        time_key = "date"
    else:
        start, end = _local(value["start"]), _local(value["end"])
        if start >= end or end.year == 9999:
            raise ValueError("rejected")
        window = _window({"start": str(start.date()), "end": str(end.date() + _ONE)}, today)
        fields.update(start=start.isoformat(), end=end.isoformat())
        time_key = "date_time"
    if create:
        data[f"start_{time_key}"] = fields["start"]
        data[f"end_{time_key}"] = fields["end"]
    else:
        data.update(dtstart=fields["start"], dtend=fields["end"])
    return data, fields, window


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


async def _confirm(ctx: CardContext, fetcher: CalendarFetcher, target: str, change: _Sent, started: float) -> bool:
    loop = asyncio.get_running_loop()
    for pause in _PAUSES:
        if loop.time() + pause > started + _LAST_READ:
            break
        await asyncio.sleep(pause)
        try:
            async with asyncio.timeout_at(started + _LAST_READ + 1):
                events = await _fetch(ctx, fetcher, target, change.window)
        except (ValueError, TimeoutError):
            # A failed read says nothing about the change. A closed sheet ends the wait.
            if not ctx.valid():
                break
            continue
        if change.arrived(events):
            return True
    return False


async def _handle(
    ctx: CardContext, body: dict[str, Any], sources: Sources, fetcher: CalendarFetcher | None, sent: dict[str, _Sent],
) -> dict[str, Any]:
    started = asyncio.get_running_loop().time()
    if fetcher is None:
        raise ValueError("unavailable")
    if not isinstance(body, dict) or not isinstance(op := body.get("op"), str):
        raise ValueError("rejected")  # noqa: TRY004 - fixed card error contract
    today = datetime.fromtimestamp(ctx.now, HOME_ZONE).date()
    if op == "read":
        return await _read(ctx, today, body, sources, fetcher, viewer=False)

    keys = {"op", "source", "revision", "start", "end", "confirm" if op == "delete" else "event"}
    if op not in _ACTIONS or body.keys() != keys or not isinstance(source := body["source"], str) or source not in sources:
        raise ValueError("rejected")
    if not isinstance(body["revision"], str) or not re.fullmatch(r"[a-f0-9]{32}", body["revision"]):
        raise ValueError("rejected")
    window = _window(body, today)
    target = sources[source][1]
    bit = _ACTIONS[op]
    data: dict[str, str] = {}
    expected: dict[str, str] = {}
    after_window = window
    if op == "delete":
        if body["confirm"] is not True:
            raise ValueError("rejected")
    else:
        data, expected, after_window = _draft(body["event"], today, create=op == "create")
        if op == "create" and not window[0] <= after_window[0] < window[1]:
            raise ValueError("rejected")

    if not _features(ctx, target) & bit:
        raise ValueError("rejected")
    for old in [old for old, event in sent.items() if event.at + _MAY_APPEAR < ctx.now]:
        del sent[old]
    # A new event is sent once from any display, whatever its page showed. Asking again only looks for
    # it. An edit or a deletion can be sent twice without harm, so a failed one never has to wait.
    key = _digest([source, expected]) if op == "create" else ""
    change = sent.get(key)
    if change is None:
        before = await _fetch(ctx, fetcher, target, window)
        # What has arrived is an ordinary event again. It may be deleted and then added once more.
        for seen in [seen for seen, event in sent.items() if event.target == target and event.arrived(before)]:
            del sent[seen]
        view = _project(source, window, before, _features(ctx, target))
        identity: Identity | None = None
        if op == "create":
            if view["revision"] != body["revision"] or any(row.fields == expected for row in before):
                raise ValueError("conflict")
        else:
            matches = [row for row, shown in zip(before, view["events"], strict=True)
                       if shown["revision"] == body["revision"] and shown["edit" if op == "edit" else "remove"]]
            if len(matches) != 1 or (identity := matches[0].identity()) is None:
                raise ValueError("conflict")
            if op == "edit" and matches[0].fields == expected:
                raise ValueError("conflict")

        if not _features(ctx, target) & bit:
            raise ValueError("rejected")

        def arrived(after: list[_Event]) -> bool:
            if op == "create":
                return sum(row.fields == expected for row in after) == 1
            assert identity is not None
            if op == "edit":
                current = [row for row in after if row.identity() == identity]
                return (
                    identity in _unique_identities(after) and len(current) == 1
                    and current[0].editable and current[0].fields == expected
                )
            # For a single occurrence, losing the entire visible series is not success.
            prior = Counter(row.identity() for row in before if row.raw.get("uid") == identity[0])
            prior[identity] -= 1
            remaining = Counter(row.identity() for row in after if row.raw.get("uid") == identity[0])
            return remaining == prior and all(row.identity() is not None for row in after)

        # Exactly one attempt. Even an ACK is not a confirmed result.
        change = _Sent(ctx.now, target, after_window, arrived)
        if op == "create":
            sent[key] = change
        try:
            if op == "create":
                await ctx.call("calendar", "create_event", target, data)
            else:
                assert identity is not None
                await ctx.change_calendar_event(target, op, *identity, data if op == "edit" else None)
        except Refused as exc:
            # An unexpected error can follow a finished write. It answers nothing, as silence does.
            if exc.code not in (None, "unknown_error"):
                sent.pop(key, None)
                raise ValueError("unavailable") from None
        except ValueError as exc:
            # Any other error came before the write.
            if str(exc) != "unconfirmed":
                sent.pop(key, None)
                raise
    confirmed = await _confirm(ctx, fetcher, target, change, started)
    if confirmed:
        sent.pop(key, None)
    elif op != "create":
        raise ValueError("unconfirmed")
    # False is a promise: this event was sent, and trying again only looks for it.
    return {"confirmed": confirmed}
