"""Title details, Like, Dismiss, Restore and Refresh for the Movies sheet (OP1420).

Every command goes to the media dashboard's own relay script, exactly as its Home
Assistant card sends it, and AppDaemon stays the only caller of the movie services::

    get_detail    {"id": ...}         like / unlike       {"id": ...}
    dismiss       {"id": ...}         undo_dismiss        {"id": ...}
    refresh       {"source": "all"}

A hidden title is on no card, so Home never sends it. Only the answers here name it, with
its poster, to a display that may restore it (see :func:`hidden_art`).

A browser never sees a media ID. Each listed title gets an opaque ``key``, random per
process, and a request may name only a key that is in the publisher's lists at that
moment. A write is reported as done only when the publisher's next list shows it; the
relay's acknowledgement proves nothing. Nothing is retried.

``sensor.media_dashboard_detail`` is one shared slot for every display, and AppDaemon
merges each new title's attributes over the last one's. A fact the new title does not
have therefore stays behind from another film. :func:`_facts` leaves out any fact that
cannot be told apart from such a leftover.
"""

from __future__ import annotations

import asyncio
import json
import math
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Protocol

from panel_gateway.art_reference import ART_KEY, art_revision
from panel_gateway.movie_rows import (
    _MAX_REVENUE,
    CATEGORIES,
    _category_rows,
    _clip,
    _count,
    _day,
    _runtime,
    title_lines,
)
from panel_gateway.photo_reference import photo_revision
from panel_gateway.summaries import _SCHOOL_ZONE, _InvalidField, _plain

STATUS = "sensor.media_dashboard_status"
DETAIL = "sensor.media_dashboard_detail"
RELAY = ("script", "media_dashboard_relay")

FIELDS: dict[str, frozenset[str]] = {
    STATUS: frozenset({"categories", "hidden_eligible", "showtimes_date", "last_updated"}),
    DETAIL: frozenset({
        "summary", "director", "tagline", "certification", "genres", "revenue", "runtime_min",
        "showtimes", "showtimes_date",
    }),
}
SERVICES: frozenset[tuple[str, str]] = frozenset({RELAY})
TARGETS: frozenset[str] = frozenset()
# Neither changes a list. Details can take ten seconds, and a Like or a Dismiss does not wait for them.
SHARED = frozenset({"read", "detail"})

# The route ends a request at 12 s and the relay call may take 5 s of that.
WAIT = 6.0
POLL = 0.05
# A refresh asks three movie services for whole lists, so all displays share one a minute.
REFRESH_EVERY = 60.0
# How long an answer without a synopsis stands: the movie service may have failed that time.
THIN = 600.0

_ID = re.compile(r"(?:tmdb|plex)-[0-9]{1,12}", re.ASCII)
_KEY = re.compile(r"[0-9a-f]{24}", re.ASCII)
_MAX_ITEMS = 128
_MAX_ENTRIES = 256
_MAX_DAYS = 8
_MAX_THEATERS = 12
_MAX_TIMES = 40
_MAX_KNOWN = 128
_TEXT = (("director", 80), ("tagline", 160), ("certification", 16), ("genres", 80))
_SHAPES: dict[str, frozenset[str]] = {
    "read": frozenset({"op"}),
    "refresh": frozenset({"op"}),
    "detail": frozenset({"op", "key"}),
    "dismiss": frozenset({"op", "key"}),
    "restore": frozenset({"op", "key"}),
    "like": frozenset({"op", "key", "on"}),
}


class CardContext(Protocol):
    """The part of ``panel_gateway.card_context.CardContext`` this module uses."""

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
        self, domain: str, service: str, target: str | None, data: dict[str, Any], *, response: bool = False,
    ) -> dict[str, Any]: ...


@dataclass(frozen=True)
class _Title:
    id: str
    row: dict[str, str]
    liked: bool
    poster: str | None = None
    details: Mapping[str, str] = field(default_factory=dict)

    def sent(self) -> dict[str, Any]:
        row = {name: self.row[name] for name in ("category", "title", "year")}
        return {"key": photo_revision(self.id), **row, "liked": self.liked}

    def hidden(self) -> dict[str, Any]:
        """A hidden title is in no row of Home, so its picture and its line come with it."""
        note = self.details.get("subtitle", "").replace("· Added", "·") or self.row["year"]
        return {**self.sent(), ART_KEY: art_revision(self.poster), "note": note}


@dataclass(frozen=True)
class _Lists:
    listed: tuple[_Title, ...]
    hidden: tuple[_Title, ...]
    showtimes_date: str
    updated: int | None

    @property
    def shown(self) -> frozenset[str]:
        return frozenset(title.id for title in self.listed)

    @property
    def away(self) -> frozenset[str]:
        return frozenset(title.id for title in self.hidden)

    def liked(self, item: str) -> bool | None:
        return next((title.liked for title in self.listed if title.id == item), None)


@dataclass(frozen=True)
class _Known:
    """One title's answer, valid while the day, the showtimes and its shelf stay the same."""

    basis: tuple[str, str, bool]
    facts: dict[str, str]
    showtimes: dict[str, Any]
    until: float


_known: dict[str, _Known] = {}
_refreshed: list[float] = []
# The title that is being asked for. All of them share the one slot.
_asking: list[str] = []


def _titles(raw: object, *, hidden: bool = False) -> tuple[_Title, ...]:
    """The titles as Home lists them, each with its own ID. Home's rules decide what is kept."""
    found: list[_Title] = []
    for slug in CATEGORIES:
        items = raw.get(slug) if isinstance(raw, Mapping) else None
        if not isinstance(items, list) or len(items) > _MAX_ITEMS:
            continue
        seen: set[tuple[str, str]] = set()
        for item in items:
            if not isinstance(item, Mapping) or (hidden and item.get("hidden") is not True):
                continue
            rows, art, details = _category_rows(slug, [{**item, "hidden": False} if hidden else item])
            if not rows:
                continue
            # Home shows the first of two rows that look the same, so only that one can be named.
            name = (" ".join(rows[0]["title"].casefold().split()), rows[0]["year"])
            if name in seen:
                continue
            seen.add(name)
            identifier = item.get("id")
            if isinstance(identifier, str) and _ID.fullmatch(identifier):
                found.append(_Title(identifier, rows[0], item.get("liked") is True, art[0], details[0]))
    return tuple(found)


def hidden_art(fields: Mapping[str, Mapping[str, object]]) -> dict[str, str]:
    """The posters of the hidden titles, by the revision that only :func:`handle` tells a display."""
    titles = _titles(fields.get(STATUS, {}).get("hidden_eligible"), hidden=True)
    return {revision: title.poster for title in titles if title.poster and (revision := art_revision(title.poster))}


def _updated(raw: object, now: float) -> int | None:
    """The publisher writes its own local time without a zone."""
    if not isinstance(raw, str) or len(raw) > 32:
        return None
    try:
        stamp = datetime.fromisoformat(raw)
        seconds = (stamp if stamp.tzinfo else stamp.replace(tzinfo=_SCHOOL_ZONE)).timestamp()
    except (ValueError, OverflowError):
        return None
    return int(seconds) if 0 < seconds <= now + 60 else None


def _lists(ctx: CardContext) -> _Lists | None:
    attrs = ctx.attributes.get(STATUS, {})
    categories = attrs.get("categories")
    if ctx.states.get(STATUS) not in ("ok", "partial") or not isinstance(categories, Mapping):
        return None
    return _Lists(
        _titles(categories), _titles(attrs.get("hidden_eligible"), hidden=True),
        _day(attrs.get("showtimes_date")), _updated(attrs.get("last_updated"), ctx.now),
    )


def _snapshot(ctx: CardContext, lists: _Lists) -> dict[str, Any]:
    actions = ["like", "dismiss", "restore", "refresh"]
    if DETAIL in ctx.entities:
        actions.insert(0, "detail")
    return {
        "titles": [title.sent() for title in lists.listed],
        "hidden": [title.hidden() for title in lists.hidden],
        "updated": lists.updated,
        "actions": actions,
    }


def _line(value: object, units: int) -> str:
    try:
        return _clip(_plain(" ".join(value.split()) if isinstance(value, str) else value), units)
    except _InvalidField:
        return ""


def _synopsis(value: object) -> str:
    """Prose on one line. It is not held to a label's rules, which refuse "end.Next" as a site name."""
    if not isinstance(value, str) or len(value) > 16_384:
        return ""
    text = "".join(char for char in " ".join(value.split()) if char.isprintable())
    return "" if re.search(r"[<>]|://", text) else _clip(text, 1000)


def _facts(item: str, after: Mapping[str, Any], before_id: str | None, before: Mapping[str, Any]) -> dict[str, str]:
    """The facts this publication proves are the title's own; the client keeps its row's for the rest.

    An unchanged value may be the previous film's. The synopsis is the exception when the
    slot already held this title: every source supplies one, so it was overwritten then.
    """
    def own(name: str) -> object:
        value = after.get(name)
        return None if name in before and before[name] == value else value

    found = {name: _line(own(name), units) for name, units in _TEXT}
    found["summary"] = _synopsis(after.get("summary") if before_id == item else own("summary"))
    found["revenue"] = _count(own("revenue"), _MAX_REVENUE)
    found["runtime"] = _runtime(own("runtime_min"))
    return {name: text for name, text in found.items() if text}


def _showtimes(raw: object) -> dict[str, Any]:
    """Days in order, each theater once a day with its own times. A bad entry costs only itself."""
    source = raw if isinstance(raw, Mapping) else {}
    entries = source.get("entries")
    days: dict[str, dict[str, list[str]]] = {}
    for entry in entries[:_MAX_ENTRIES] if isinstance(entries, list) else []:
        if not isinstance(entry, Mapping) or not isinstance(entry.get("times"), list):
            continue
        day, theater = _day(entry.get("date")), _line(entry.get("cinema_name"), 80)
        times = [text for value in entry["times"][:_MAX_TIMES] if (text := _line(value, 16))]
        if not (day and theater and times):
            continue
        listed = days.setdefault(day, {}).setdefault(theater, [])
        listed.extend(text for text in times if text not in listed)
        del listed[_MAX_TIMES:]
    return {
        "note": _line(source.get("note"), 200),
        "days": [
            {"date": day, "theaters": [
                {"name": name, "times": times} for name, times in list(theaters.items())[:_MAX_THEATERS]
            ]}
            for day, theaters in sorted(days.items())
        ],
    }


def _today(ctx: CardContext) -> date:
    return datetime.fromtimestamp(ctx.now, _SCHOOL_ZONE).date()


def _answer(ctx: CardContext, title: _Title, known: _Known) -> dict[str, Any]:
    today = _today(ctx).isoformat()
    days = [day for day in known.showtimes["days"] if day["date"] >= today][:_MAX_DAYS]
    return {
        "key": photo_revision(title.id),
        # The lines are those of the whole title: what this answer could not vouch for is as in its row.
        "facts": {**known.facts, "lines": title_lines(title.row, {**title.details, **known.facts})},
        "showtimes": {"note": known.showtimes["note"], "days": days},
    }


async def _relay(ctx: CardContext, command: str, payload: dict[str, str]) -> None:
    """The card's own call: one command and its JSON text."""
    await ctx.call(*RELAY, None, {"command": command, "payload": json.dumps(payload, separators=(",", ":"))})


async def _until(ctx: CardContext, done: Callable[[], bool]) -> bool:
    """Whether the publisher showed it in time. A lost connection leaves the outcome unknown."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + WAIT
    while True:
        if not ctx.valid():
            raise ValueError("unconfirmed")
        if done():
            return True
        if loop.time() >= deadline:
            return False
        await asyncio.sleep(POLL)


async def _detail(ctx: CardContext, lists: _Lists, title: _Title) -> dict[str, Any]:
    if DETAIL not in ctx.entities:
        raise ValueError("unavailable")
    item = title.id
    playing = any(each.id == item and each.row["category"] == "in_theaters" for each in lists.listed)
    basis = (_today(ctx).isoformat(), lists.showtimes_date, playing)
    known = _known.get(item)
    if known is not None and known.basis == basis and ctx.now < known.until:
        # Answered already: ask neither AppDaemon nor, through it, the movie service again.
        return _answer(ctx, title, known)

    def answer() -> Mapping[str, Any] | None:
        """What the slot holds now, when that is this title with the current showtimes."""
        attrs = dict(ctx.attributes.get(DETAIL, {}))
        if ctx.states.get(DETAIL) != item or _day(attrs.get("showtimes_date")) != lists.showtimes_date:
            return None
        shows = attrs.get("showtimes")
        # A film that is playing always gets times or a note; without either this is an older answer.
        if playing and not (isinstance(shows, Mapping) and (shows.get("entries") or shows.get("note"))):
            return None
        return attrs

    before_id, before = ctx.states.get(DETAIL), dict(ctx.attributes.get(DETAIL, {}))
    attrs = answer()
    if attrs is None or not attrs.get("summary"):
        await _relay(ctx, "get_detail", {"id": item})
        # An identical answer changes nothing in HA, so when the wait ends it is taken as it stands.
        await _until(ctx, lambda: (new := answer()) is not None and (before_id != item or new != before))
        attrs = answer()
    if attrs is None:
        raise ValueError("unconfirmed")
    facts = _facts(item, attrs, before_id, before)
    known = _Known(basis, facts, _showtimes(attrs.get("showtimes")), math.inf if "summary" in facts else ctx.now + THIN)
    _known.pop(item, None)
    while len(_known) >= _MAX_KNOWN:
        del _known[next(iter(_known))]
    _known[item] = known
    return _answer(ctx, title, known)


async def _write(
    ctx: CardContext, command: str, item: str, done: Callable[[_Lists], bool],
) -> dict[str, Any]:
    await _relay(ctx, command, {"id": item})

    def shown() -> bool:
        lists = _lists(ctx)
        return lists is not None and done(lists)

    lists = _lists(ctx) if await _until(ctx, shown) else None
    if lists is None:
        raise ValueError("unconfirmed")
    return _snapshot(ctx, lists)


async def _refresh(ctx: CardContext, lists: _Lists) -> dict[str, Any]:
    if _refreshed and 0 <= ctx.now - _refreshed[0] < REFRESH_EVERY:
        raise ValueError("busy")
    _refreshed[:] = [ctx.now]
    try:
        await _relay(ctx, "refresh", {"source": "all"})
    except ValueError as error:
        if str(error) == "unavailable":  # Home Assistant never took it, so it costs no turn.
            _refreshed.clear()
        raise
    # The three lists arrive over the next minute. Accepted is all that is known now.
    return {"requested": True, **_snapshot(ctx, _lists(ctx) or lists)}


async def handle(ctx: CardContext, body: dict[str, Any]) -> dict[str, Any]:
    op = body.get("op")
    if type(op) is not str or op not in _SHAPES or body.keys() != _SHAPES[op]:
        raise ValueError("rejected")
    if op == "like" and type(body["on"]) is not bool:
        raise ValueError("rejected")
    key = body.get("key", "")
    if "key" in body and (type(key) is not str or not _KEY.fullmatch(key)):
        raise ValueError("rejected")
    while op == "detail" and _asking:
        await asyncio.sleep(POLL)
    lists = _lists(ctx) if ctx.valid() else None
    if lists is None:
        raise ValueError("unavailable")
    if op == "read":
        return _snapshot(ctx, lists)
    if op == "refresh":
        return await _refresh(ctx, lists)

    source = lists.hidden if op == "restore" else lists.listed
    title = next((title for title in source if photo_revision(title.id) == key), None)
    if title is None:
        # Not on that list any more: another display, or a newer list, got there first.
        raise ValueError("conflict")
    if op == "detail":
        _asking.append(title.id)
        try:
            return await _detail(ctx, lists, title)
        finally:
            _asking.clear()
    item = title.id
    if op == "like":
        on: bool = body["on"]
        if lists.liked(item) is on:
            return _snapshot(ctx, lists)
        return await _write(ctx, "like" if on else "unlike", item, lambda new: new.liked(item) is on)

    # Both lists are capped, so a title can leave one without room for it in the other.
    # Then its going must be the only loss: a new list from a refresh is not the answer.
    if op == "dismiss":
        return await _write(ctx, "dismiss", item, lambda new: item not in new.shown and (
            item in new.away or lists.shown - new.shown == {item}
        ))
    return await _write(ctx, "undo_dismiss", item, lambda new: item not in new.away and (
        item in new.shown or lists.away - new.away == {item}
    ))
