"""Board card actions through the deployed Vestaboard relay (OP1417).

The only call this module can make is the configuration card's own relay script with
one of the commands in ``_COMMANDS`` and a payload built here. A request never supplies
a service, a command name, an automation ID, a library ID or a message template.

``read`` and ``library`` report what the publishers say now. Every write names the
reading it was decided on: the board (``rev``), a library item (``item``), an automation
(``auto`` and ``rev``) or the AI picture (``art``). A reading that has changed is a
``conflict``. The relay answers before the controller acts, so a write only ever returns
``{"status": "sent"}``. The screen reads again to see whether it took effect.

Several facts about the deployed apps shape this:

* The controller stamps every manual frame with one source, and a manual frame that
  replaces another keeps the first one's start time, unless it says ``own_time``. AppDaemon
  before 1.33.0 does not know that word, so there ``board.manual`` warns the screen.
* While the board sleeps the controller accepts frames but writes none of them.
* ``preview_automation`` and ``generate_ai_message`` put a frame on the real board. Only
  ``generate_art`` makes a preview.
* A library send always leaves the board when its time ends.

AI makes a message or a picture for an idea on the configuration app's desk (``board_ideas``). It
never reaches the board from there: the screen shows it and sends the cells like any others.
``make`` carries a number of the screen's own, under which the reading then shows how it goes, so
a lost answer loses nothing. ``art``, ``art_clear`` and ``message`` are for a screen that has not
loaded the new page yet.

A message can hold live values (``board_readings``). ``for_home`` adds them for the readings of
one policy. ``readings`` is their picker, a step for each request, and ``library`` tells what saved
messages hold and draws them with their values now. A request names readings, and only this side
turns a name into a placeholder. The cells the display laid out go with it, for the library's picture.
The unit in a placeholder is saved for good, so it is the last one the entity told. A reading whose unit
nobody has told since the gateway started is ``unavailable``, and nothing is written.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from types import ModuleType
from typing import Any, Protocol

from panel_gateway import board_ideas, board_status
from panel_gateway.board_frame import (
    CELLS,
    COLUMNS,
    board_frame,
    cell_codes,
    valid_frame,
)
from panel_gateway.board_readings import (
    AS_SAVED,
    MAX_READINGS,
    MAX_TEXT,
    OTHER,
    UNREAD,
    Reading,
    Source,
    State,
    as_text,
    drawn,
    frame_text,
    has_values,
    named_in,
    offered,
    placeholders,
    put,
    readings,
    saved_places,
    says_how,
    shortened,
    source_of,
    template,
    tiles,
    told,
    value_of,
)
from panel_gateway.calendar_feed import HOME_ZONE
from panel_gateway.history_view import ago
from panel_gateway.policy import Policy, last_changed_seconds
from panel_gateway.state_history import DAY


class CardContext(Protocol):
    """The part of ``panel_gateway.card_context.CardContext`` used here."""

    @property
    def states(self) -> Mapping[str, str]: ...
    @property
    def attributes(self) -> Mapping[str, Mapping[str, Any]]: ...
    @property
    def entities(self) -> frozenset[str]: ...
    @property
    def now(self) -> float: ...
    def valid(self) -> bool: ...
    async def peek(self, entities: frozenset[str]) -> Mapping[str, State]: ...
    async def call(
        self, domain: str, service: str, target: str | None, data: dict[str, Any], *, response: bool = False
    ) -> dict[str, Any]: ...


CONFIGURATION = "sensor.vestaboard_configuration_status"
RELAY = ("script", "vestaboard_configuration_relay")

SERVICES: frozenset[tuple[str, str]] = frozenset({RELAY})
TARGETS: frozenset[str] = frozenset()
# The configuration app mirrors the controller, so its one sensor, already mapped for the
# Board's display, is enough.
FIELDS: dict[str, frozenset[str]] = {
    CONFIGURATION: frozenset({"library", "creators", "current_frame", "current_frame_id", "current_frame_write", "current_source", "sleeping", "automations", "ai_art_preview", "ai_studio"}),
}
# The largest raw value this module will read, in characters of JSON.
FIELD_LIMITS: dict[str, int] = {"library": 524_288, "creators": 4096, "automations": 131_072, "ai_art_preview": 4096, "ai_studio": 65_536}

PAGE = 8
MAX_LIBRARY = 2000
MAX_MINUTES = 1440
MAX_NAME = 100
MAX_ABOUT = 200
MAX_SUBJECT = 120
MAX_TIMES = 12
MAX_EVERY = 60
BLANK = " " * CELLS
# The card's own word for a creator who gave no name.
GUEST = "Guest"
_UNNAMED = frozenset({"", "Anonymous", GUEST})

# The library's orders, as the card names them.
_SORTS = {"new": "Newest", "old": "Oldest", "best": "Top rated", "by": "By creator"}

_COMMANDS = frozenset({
    "push_frame", "push_library_frame", "save_frame", "update_frame", "move_frame", "delete_frame", "generate_art",
    "clear_art_preview", "generate_ai_message", "preview_automation", "toggle_automation", "set_automation_config",
    "ai_make", "ai_stop", "ai_keep_idea", "ai_forget_idea",
})
_TOKEN = re.compile(r"[0-9a-f]{24}", re.ASCII)
_REQUEST = re.compile(r"[0-9a-z]{6,32}", re.ASCII)
_EXTERNAL = "external"  # the source and the ID of what another app put on the board
_TIME = re.compile(r"((?:[01][0-9]|2[0-3]):[0-5][0-9])(?::[0-5][0-9])?", re.ASCII)

# The settings each automation publishes for its own card, with that card's bounds.
_MINUTES = (1, MAX_MINUTES)
_COMMON: dict[str, tuple[int, int] | None] = {"ttl_minutes": _MINUTES, "should_expire": None}
_FREQUENCY = {"frequency_min_minutes": _MINUTES, "frequency_max_minutes": _MINUTES}
_CALENDAR = {
    **_COMMON, "time_before_event_hours": (1, 720), "reminder_threshold_minutes": _MINUTES,
    "force_push_at_reminder": None, "rotation_floor_minutes": (1, 60),
    "cooldown_min_minutes": _MINUTES, "cooldown_max_minutes": _MINUTES,
}
_PAIRS = (("frequency_min_minutes", "frequency_max_minutes"), ("cooldown_min_minutes", "cooldown_max_minutes"))


# The settings as the screen shows them, in this order: the label, and what a number counts.
_LABELS: dict[str, tuple[str, str]] = {
    "time_list": ("Show at", ""),
    "ttl_minutes": ("Time on the board", "min"),
    "frequency_min_minutes": ("Shortest wait between", "min"),
    "frequency_max_minutes": ("Longest wait between", "min"),
    "min_stars": ("Lowest rating", "stars"),
    "update_interval_minutes": ("Update every", "min"),
    "time_before_event_hours": ("Start before event", "hours"),
    "reminder_threshold_minutes": ("Remind before event", "min"),
    "rotation_floor_minutes": ("Least time per event", "min"),
    "cooldown_min_minutes": ("Shortest break", "min"),
    "cooldown_max_minutes": ("Longest break", "min"),
    "should_expire": ("Leave the board when time ends", ""),
    "force_push": ("Interrupt what is showing", ""),
    "force_push_at_reminder": ("Interrupt for reminders", ""),
}


@dataclass(frozen=True)
class _Kind:
    id: str
    name: str
    settings: Mapping[str, tuple[int, int] | None]
    times: bool = False


# Screen name for each automation. The app's own ID stays on this side.
_KINDS: dict[str, _Kind] = {
    "clock": _Kind("calendar_clock", "Calendar clock", {**_COMMON, "update_interval_minutes": (1, 60)}),
    "messages": _Kind("messages_from_library", "Message library", {**_COMMON, **_FREQUENCY, "min_stars": (0, 5)}),
    "art": _Kind("art_from_library", "Art library", {**_COMMON, **_FREQUENCY, "min_stars": (0, 5)}),
    "ai-art": _Kind("art_generated_by_ai", "AI art", {**_COMMON, **_FREQUENCY}),
    "ai-message": _Kind("message_generated_by_ai", "AI message", {**_COMMON, **_FREQUENCY}),
    "family": _Kind("calendar_summary_family", "Family calendar", _CALENDAR),
    "hot-tub": _Kind("calendar_summary_hot_tub_maintenance", "Hot tub maintenance", _CALENDAR),
    "holidays": _Kind("calendar_summary_holidays", "Holidays", _CALENDAR),
    "weather": _Kind("weather_schedule", "Weather", {**_COMMON, "force_push": None}, times=True),
}


# What is on the board, in screen names. An app this screen does not know is "other".
_SOURCES = {**{kind.id: name for name, kind in _KINDS.items()}, "user": "manual", "external": "external", "": ""}


def _token(*facts: object) -> str:
    return hashlib.sha256(json.dumps(facts, sort_keys=True, default=str).encode()).hexdigest()[:24]


def _bounded(key: str, value: object) -> object:
    if isinstance(value, str):
        return value if len(value) <= FIELD_LIMITS[key] else None
    try:
        return value if len(json.dumps(value, allow_nan=False)) <= FIELD_LIMITS[key] else None
    except (TypeError, ValueError, RecursionError):
        return None


def _parsed(key: str, value: object) -> object:
    value = _bounded(key, value)
    if not isinstance(value, str):
        return value
    try:
        return json.loads(value)
    except (ValueError, RecursionError):
        return None


def _cells(grid: object) -> str | None:
    """A published grid, as JSON text or rows, as 132 cells."""
    if isinstance(grid, list):
        try:
            grid = json.dumps(grid, allow_nan=False)
        except (TypeError, ValueError, RecursionError):
            return None
    return board_frame(grid, strict=True)


def _text(value: object, limit: int) -> str | None:
    """One trimmed line of printable text."""
    if not isinstance(value, str) or not 0 < len(value) <= limit or value != value.strip() or not value.isprintable():
        return None
    return value


def _whole(value: object, low: int, high: int) -> int | None:
    return value if type(value) is int and low <= value <= high else None


@dataclass(frozen=True)
class _Item:
    token: str
    id: str
    name: str
    category: str
    by: str
    rating: int
    frame: str | None
    template: str | None
    every: int | None
    created: float

    @property
    def live(self) -> bool:
        return has_values(self.template)

    @property
    def title(self) -> str:
        return self.name[:MAX_NAME] or "Untitled"


@dataclass(frozen=True)
class _Auto:
    kind: _Kind
    rev: str
    on: bool
    settings: dict[str, Any]
    next: int | None
    about: str
    frame: str | None


@dataclass(frozen=True)
class _Board:
    rev: str
    frame: str | None
    source: str
    sleeping: bool
    manual: bool


_Live = tuple[str, int | None]  # a template, and the minutes between two fillings
_Forms = dict[Source, str]  # the placeholder of each reading, as its entity last said how to write it


def _published(ctx: CardContext, apart: bool = False) -> Mapping[str, Any]:
    """What the configuration app says. The controller has to be there as well, if it is the one that keeps the board."""
    if not ctx.valid() or CONFIGURATION not in ctx.entities or ctx.states.get(CONFIGURATION) != "ok":
        raise ValueError("unavailable")
    published = ctx.attributes.get(CONFIGURATION, {})
    if not apart:
        _controller(published)
    return published


def _controller(published: Mapping[str, Any]) -> _Board:
    sleeping = published.get("sleeping")
    if type(sleeping) is not bool or "current_source" not in published or "current_frame" not in published:
        raise ValueError("unavailable")

    # Before the first controller sync the configuration app reports "none", and nothing
    # yet says the controller is listening. True idle is an explicit null pair.
    # A frame that cannot be drawn hides only the picture. The source still says whose it is, so the controls keep working.
    source, raw = published["current_source"], published["current_frame"]
    frame = board_frame(raw)
    if source is None and raw is None:
        source = ""
    elif not isinstance(source, str) or not source or source == "none":
        raise ValueError("unavailable")

    manual = source == "user"
    # A clock tick must not refuse a message being written, so an automation counts only
    # by its source. Someone's own message counts by the controller's ID for it, which it keeps
    # while its live values change. AppDaemon before 1.32.0 tells none: then by what it says.
    # So does one from outside the controller, which has the same ID as the next of its kind.
    known = published.get("current_frame_id")
    named = manual and isinstance(known, str) and known not in ("", _EXTERNAL)
    return _Board(
        rev=_token("board", source, sleeping, known if named else str(raw) if manual or source == _EXTERNAL else ""), frame=frame,
        source=source, sleeping=sleeping, manual=manual,
    )


def _creator(value: object) -> str:
    name = value.strip() if isinstance(value, str) else ""
    return GUEST if name in _UNNAMED else name[:MAX_NAME]


def _creators(published: Mapping[str, Any]) -> list[str]:
    """Who can have made an item: the people the app was set up with, in its order."""
    names = _parsed("creators", published.get("creators"))
    found = [_creator(name) for name in names] if isinstance(names, list) else []
    return list(dict.fromkeys([*found, GUEST]))


def _library(published: Mapping[str, Any]) -> list[_Item]:
    rows = _parsed("library", published.get("library"))
    if not isinstance(rows, list) or len(rows) > MAX_LIBRARY:
        raise ValueError("unavailable")
    items: list[_Item] = []
    for row in rows:
        if not isinstance(row, dict) or not isinstance(key := row.get("frame_id"), str) or not key:
            continue
        name, rating, created = row.get("name"), row.get("rating"), row.get("created_at")
        items.append(_Item(
            token=_token("item", row), id=key, name=name.strip() if isinstance(name, str) else "",
            category="art" if row.get("category") == "art" else "message", by=_creator(row.get("creator")),
            rating=_whole(rating, 0, 5) or 0, frame=_cells(row.get("characters")),
            template=row["template"] if isinstance(row.get("template"), str) and row["template"] else None,
            every=_whole(row.get("refresh_interval_minutes"), 1, MAX_EVERY),
            created=float(created) if isinstance(created, (int, float)) and not isinstance(created, bool) else 0.0,
        ))
    return sorted(items, key=lambda item: item.created, reverse=True)


def _setting(kind: _Kind, key: str, value: object) -> object:
    """``value`` as this setting's exact type, or ``None``."""
    if key == "time_list":
        if not kind.times or not isinstance(value, list) or not 0 < len(value) <= MAX_TIMES:
            return None
        times = [match.group(1) if isinstance(item, str) and (match := _TIME.fullmatch(item)) else "" for item in value]
        return sorted(times) if all(times) and len(set(times)) == len(times) else None
    if key not in kind.settings:
        return None
    bounds = kind.settings[key]
    if bounds is None:
        return value if type(value) is bool else None
    return _whole(value, *bounds)


def _fields(auto: _Auto) -> list[dict[str, Any]]:
    """What the screen needs to show and check each reported setting before it asks for a change."""
    fields: list[dict[str, Any]] = []
    for key, (label, unit) in _LABELS.items():
        if key not in auto.settings:
            continue
        field: dict[str, Any] = {"key": key, "label": label}
        if (bounds := auto.kind.settings.get(key)) is not None:
            field.update(min=bounds[0], max=bounds[1], unit=unit)
        if (longest := dict(_PAIRS).get(key)) is not None:
            field["longest"] = longest
        fields.append(field)
    return fields


def _autos(published: Mapping[str, Any]) -> dict[str, _Auto]:
    rows = _parsed("automations", published.get("automations"))
    if not isinstance(rows, list):
        return {}
    by_id = {row["id"]: row for row in rows if isinstance(row, dict) and isinstance(row.get("id"), str)}
    autos: dict[str, _Auto] = {}
    for name, kind in _KINDS.items():
        row = by_id.get(kind.id)
        if row is None or type(on := row.get("enabled")) is not bool:
            continue
        config = row.get("config")
        config = config if isinstance(config, dict) else {}
        settings: dict[str, Any] = {}
        for key in (*kind.settings, *(("time_list",) if kind.times else ())):
            if (value := _setting(kind, key, config.get(key))) is not None:
                settings[key] = value
        about, frame = row.get("description"), _cells(row.get("preview_frame"))
        autos[name] = _Auto(
            kind, _token("auto", kind.id, on, settings), on, settings, last_changed_seconds(row.get("next_fire_time")),
            about=_text(about, MAX_ABOUT) or "", frame=None if frame == BLANK else frame,
        )
    return autos


def _art(published: Mapping[str, Any]) -> dict[str, Any] | None:
    # Explicit null means no preview. Missing or unreadable data cannot grant
    # permission to overwrite an existing picture.
    if "ai_art_preview" not in published:
        raise ValueError("unavailable")
    if published["ai_art_preview"] is None:
        return None
    raw = _parsed("ai_art_preview", published["ai_art_preview"])
    if not isinstance(raw, dict) or (frame := _cells(raw.get("characters"))) is None:
        raise ValueError("unavailable")
    subject = raw.get("subject")
    return {
        "token": _token("art", raw), "subject": subject[:MAX_SUBJECT] if isinstance(subject, str) else "",
        # The generator publishes a blank frame when every attempt failed.
        "frame": None if frame == BLANK else frame,
    }


def _shelf(published: Mapping[str, Any]) -> dict[str, Any]:
    """What does not depend on who keeps the board."""
    try:
        items = _library(published)
        counts: dict[str, int] | None = {
            category: sum(item.category == category for item in items) for category in ("message", "art")
        }
    except ValueError:
        counts = None  # The editor still works when the library is missing.
    return {"stay": "Then stay until replaced", "library": counts, "creators": _creators(published), "ai": _studio(published) or {"off": board_ideas.NO_DESK}}


def _read(ctx: CardContext) -> dict[str, Any]:
    published = _published(ctx)
    board, autos, shelf = _controller(published), _autos(published), _shelf(published)
    grants = ["send"]
    if shelf["library"] is not None:
        grants.append("library")
    try:
        art = _art(published)
    except ValueError:
        art = None
    else:
        if "ai-art" in autos:
            grants.append("art")
    if "ai-message" in autos:
        grants.append("message")
    if autos:
        grants.append("schedule")
    desk = shelf["ai"]
    for kind, name in board_ideas.AUTOS.items():
        if kind in desk and (auto := autos.get(name)):
            desk[kind]["when"] = board_ideas.by_itself(kind, auto.kind.name, auto.on, auto.next, ctx.now)
    # Why the frame does not hang there yet, whoever chose it. Empty once the board has it, and with an AppDaemon before 1.33.1,
    # which does not tell. Of that one only the sleep is known, which may have begun before the frame or after it.
    state = published.get("current_frame_write")
    waits = board_status.WAITS.get(state, "") if isinstance(state, str) else ""
    if board.sleeping and state != "written":
        waits = board_status.WAITS["asleep"] if waits else board_ideas.ASLEEP
    warn = board_ideas.ASLEEP if board.sleeping else board_ideas.SHORTER if board.manual and "off" in desk else ""
    return {
        "board": {
            "rev": board.rev, "frame": board.frame, "sleeping": board.sleeping,
            "source": _SOURCES.get(board.source, "other"),
            "manual": board.manual, "warn": warn, "waits": waits,
            # What is said of a send once this frame is chosen and nothing waits. Without a word of the write only so much is known.
            "done": "It is on the board now." if state in ("written", *board_status.WAITS) else "Sent. Check the board.",
        },
        **shelf,
        "art": art,
        "autos": [
            {
                "auto": name, "name": auto.kind.name, "about": auto.about, "frame": auto.frame, "rev": auto.rev, "on": auto.on, "next": auto.next,
                "settings": auto.settings, "fields": _fields(auto), "show": "Show 30 s", "off": "Turn off and remove?",
            }
            for name, auto in autos.items()
        ],
        "grants": grants,
    }


def _note(item: _Item, now: float) -> str:
    """Who made it and when, and how it is rated."""
    if now - item.created < 30 * DAY:
        made = ago(item.created, now)
    else:
        made = f"{(at := datetime.fromtimestamp(item.created, HOME_ZONE)):%b} {at.day}, {at.year}" if item.created else ""
    rated = f"{item.rating} ★" if item.rating else "Not rated"
    return " · ".join(filter(None, (item.by, made, rated, "live values" if item.live else "")))


async def _page(ctx: CardContext, body: Mapping[str, Any], house: tuple[Reading, ...], forms: _Forms, apart: bool) -> dict[str, Any]:
    category, page, sort, stars = body["category"], _whole(body["page"], 0, MAX_LIBRARY), body["sort"], body["stars"]
    if category not in ("message", "art") or page is None or not isinstance(sort, str) or sort not in _SORTS:
        raise ValueError("rejected")
    if not isinstance(stars, str) or stars not in tuple("012345") or not isinstance(by := body["creator"], str):
        raise ValueError("rejected")
    published = _published(ctx, apart)
    found = _library(published)
    # Everyone the app knows, then anyone else who made something. A name that is gone hides nothing.
    people = list(dict.fromkeys([*_creators(published), *(item.by for item in found)]))
    by = by if by in people else ""
    items = [item for item in found if item.category == category and item.rating >= int(stars) and by in ("", item.by)]
    # They come newest first, and each other order keeps that among equals.
    if sort == "old":
        items.reverse()
    elif sort != "new":
        items.sort(key=lambda item: (-item.rating, "") if sort == "best" else (0, item.by.casefold()))
    pages = max(1, -(-len(items) // PAGE))
    page = min(page, pages - 1)
    items = items[page * PAGE:(page + 1) * PAGE]
    opened = await _opened(ctx, house, forms, [item for item in items if item.live], found, apart)
    return {
        "category": category, "page": page, "pages": pages,
        "filters": [
            {"key": "sort", "label": "Order", "value": sort, "options": list(_SORTS.items())},
            {"key": "creator", "label": "Creator", "value": by, "options": [("", "All creators"), *((name, name) for name in people)]},
            {"key": "stars", "label": "Rating", "value": stars, "options": [
                ("0", "Any rating"), *((str(least), f"{least} ★" + (" and up" if least < 5 else "")) for least in range(1, 6))]},
        ],
        "items": [
            {
                "item": item.token, "name": item.title, "by": item.by, "rating": item.rating,
                "note": _note(item, ctx.now), "frame": item.frame, "words": frame_text(item.frame) if category == "message" else None, "live": None,
                **opened.get(item.token, {}),
            }
            for item in items
        ],
    }


def _frame(value: object) -> str:
    if not isinstance(value, str) or not valid_frame(value) or value == BLANK:
        raise ValueError("rejected")
    return value


def _minutes(value: object) -> int:
    if (minutes := _whole(value, 1, MAX_MINUTES)) is None:
        raise ValueError("rejected")
    return minutes


def _expect(token: object, current: str) -> None:
    if not isinstance(token, str) or not _TOKEN.fullmatch(token):
        raise ValueError("rejected")
    if token != current:
        raise ValueError("conflict")


def _find(items: list[_Item], token: object) -> _Item:
    if not isinstance(token, str) or not _TOKEN.fullmatch(token):
        raise ValueError("rejected")
    # The token covers the whole saved record, so an item edited since it was read is gone.
    found = [item for item in items if item.token == token]
    if len(found) != 1:
        raise ValueError("conflict")
    return found[0]


def _name(value: object, items: list[_Item], own: str = "") -> str:
    name = _text(value, MAX_NAME)
    if name is None:
        raise ValueError("rejected")
    # The app drops a repeated name without a report.
    if any(item.name.casefold() == name.casefold() and item.id != own for item in items):
        raise ValueError("conflict")
    return name


def _maker(value: object, published: Mapping[str, Any], items: list[_Item]) -> str:
    """One of the people, or whoever made an item already: a copy of the AI's artwork is still the AI's."""
    if not isinstance(value, str) or value not in [*_creators(published), *(item.by for item in items)]:
        raise ValueError("rejected")
    return value


def _saved(ctx: CardContext, body: Mapping[str, Any], live: _Live | None, apart: bool) -> bool:
    """The library's item that is exactly this. A name is there once, so this shows a write took effect."""
    return any(
        (item.title, item.by, item.category, item.rating) == (body["name"], body["creator"], body["category"], body["rating"])
        and (body["frame"] is None or body["frame"] == item.frame and (not item.live if live is None else (item.template, item.every) == live))
        for item in _library(_published(ctx, apart))
    )


def _learn(forms: _Forms, rows: Iterable[Reading], states: Mapping[str, State]) -> None:
    """Keep how each reading is written, for when its entity is away and a message with it is saved."""
    forms.update({reading.source: value[0] for reading in rows if says_how(reading, states) and (value := told(reading, states))})


async def _pick(ctx: CardContext, house: tuple[Reading, ...], forms: _Forms, body: Mapping[str, Any]) -> dict[str, Any]:
    """One step of the picker. The empty key lists the cards and rooms, the key of one its readings, and the key of a reading puts it in the text."""
    key, before, after = body["key"], body["before"], body["after"]
    if not all(isinstance(value, str) and len(value) <= MAX_TEXT for value in (key, before, after)):
        raise ValueError("rejected")
    groups = list(dict.fromkeys(reading.group for reading in house))
    if not key:
        return {"rows": [(group, group, "") for group in groups]}
    rows = [reading for reading in house if key in (reading.group, f"[{reading.name}]")]
    if not rows:
        raise ValueError("rejected")
    states = await ctx.peek(frozenset(reading.entity for reading in rows))
    _learn(forms, rows, states)
    listed = [reading for reading in rows if key not in groups or offered(reading, states)]
    values = [(reading.name, value[1]) for reading in listed if (value := told(reading, states)) is not None]
    if key in groups:
        # Read like the labels beside them. The board has capitals only.
        return {"rows": [("", "‹ All", key), *((f"[{name}]", name, value[:1].upper() + value[1:]) for name, value in values)]}
    # A device on two cards is one reading.
    if not values:
        raise ValueError("unavailable")
    before, after = put(before, after, values[0][0])
    return {"before": before, "after": after, "values": [(name, tiles(value)) for name, value in values[:1]]}


async def _opened(
    ctx: CardContext, house: tuple[Reading, ...], forms: _Forms, items: list[_Item], library: list[_Item], apart: bool
) -> dict[str, dict[str, Any]]:
    """What stands in saved messages with live values, by their token: the text in names, its values now and the cells they make.

    A value that no display shows, or that cannot be read now, is None. The message is sent all the same, unless another
    program keeps the board: that one gets the cells, and fills in nothing.
    """
    places = {place: name for name, place in saved_places((item.template for item in library), house).items()}
    known = {reading.source: reading for reading in reversed(house)}
    here = {place for item in items for place in placeholders(item.template or "")}
    states: Mapping[str, State] = {}
    if seen := frozenset(source_of(place)[0] for place in here if source_of(place) in known):
        with contextlib.suppress(ValueError):
            states = await ctx.peek(seen)
    _learn(forms, (reading for reading in known.values() if reading.entity in states), states)
    values: dict[str, str | None] = {}
    for place in here:
        reading = known.get(source_of(place))
        value = None
        if reading and reading.entity in states:
            value = value_of(place, states)
            # Written as this gateway writes it, it is the reading of the picker.
            if forms.get(reading.source) == place:
                places[place] = reading.name
        values[places[place]] = value
    opened = {}
    for item in items:
        text = as_text(item.template or "", places)
        found = [(name, tiles(values[name])) for name in named_in(text) if name in values]
        shown = text
        for name, value in shortened(text, dict(found)).items():
            shown = shown.replace(f"[{name}]", value)
        border = item.frame[0] if item.frame and item.frame[0] in "abcdefgh" and item.frame[:COLUMNS] == item.frame[0] * COLUMNS else ""
        opened[item.token] = {
            "frame": drawn(shown, border),
            "words": {"text": text, "border": border},
            "live": {
                "every": item.every, "values": found,
                "note": (f"New values when it is sent, then every {item.every} min." if item.every and not apart else "Live values are filled in when it is sent.")
                + ("" if all(values[name] is not None for name, _ in found) else f" {UNREAD} cannot be read right now." if apart
                   else f" The board fills in {UNREAD}, which cannot be read here."),
            },
        }
    return opened


async def _live(ctx: CardContext, house: tuple[Reading, ...], forms: _Forms, live: object, apart: bool) -> _Live:
    """The template for a text with names in it, and how often it is filled in again (never: only when it is sent)."""
    if not isinstance(live, dict) or live.keys() != {"text", "every"} or not isinstance(text := live["text"], str):
        raise ValueError("rejected")
    every, names = live["every"], named_in(text)
    if (every is not None and _whole(every, 1, MAX_EVERY) is None) or len(text) > MAX_TEXT or len(names) > MAX_READINGS:
        raise ValueError("rejected")
    published = _published(ctx, apart)
    # A saved message keeps the placeholders it was written with, also those this gateway has no reading for.
    saved = saved_places((item.template for item in _library(published)), house)
    places = {name: saved[name] for name in names if name in saved}
    if any(name.startswith(OTHER) or AS_SAVED in name for name in names if name not in saved):
        raise ValueError("conflict")  # the message it was copied from is another one now
    if fresh := [reading for reading in house if reading.name in names]:
        states = await ctx.peek(frozenset(reading.entity for reading in fresh))
        _learn(forms, fresh, states)
        # What is saved stays, so a value is never written without the unit that nobody has told here yet.
        if any(reading.source not in forms for reading in fresh):
            raise ValueError("unavailable")
        places.update({reading.name: forms[reading.source] for reading in fresh})
    if not places:
        raise ValueError("rejected")
    return template(text, places), every


def _auto(published: Mapping[str, Any], body: Mapping[str, Any]) -> _Auto:
    name = body["auto"]
    if not isinstance(name, str) or name not in _KINDS:
        raise ValueError("rejected")
    auto = _autos(published).get(name)
    if auto is None:
        raise ValueError("unavailable")
    _expect(body["rev"], auto.rev)
    return auto


def _changes(auto: _Auto, raw: object) -> dict[str, Any]:
    if not isinstance(raw, dict) or not raw:
        raise ValueError("rejected")
    changes: dict[str, Any] = {}
    for key, value in raw.items():
        if not isinstance(key, str) or (checked := _setting(auto.kind, key, value)) is None:
            raise ValueError("rejected")
        changes[key] = checked
    merged = {**auto.settings, **changes}
    if any(low in merged and high in merged and merged[low] > merged[high] for low, high in _PAIRS):
        raise ValueError("rejected")
    if "time_list" in changes:
        changes["time_list"] = [time + ":00" for time in changes["time_list"]]
    return changes


async def _filled(ctx: CardContext, house: tuple[Reading, ...], forms: _Forms, frame: str | None, live: _Live) -> str | None:
    """The cells of a message with its live values as they are now. None if one of them cannot be read."""
    item = _Item("", "", "", "message", GUEST, 0, frame, *live, created=0)
    opened = (await _opened(ctx, house, forms, [item], _library(_published(ctx, True)), True))[""]
    return None if any(value == UNREAD for _, value in opened["live"]["values"]) else opened["frame"]


# Every request's exact keys, beside ``op``.
_KEYS: dict[str, frozenset[str]] = {
    "read": frozenset(),
    "library": frozenset({"category", "page", "sort", "creator", "stars"}),
    "saved": frozenset({"name", "creator", "category", "rating", "frame"}),
    "send": frozenset({"rev", "frame", "minutes", "stay"}),
    "send_saved": frozenset({"rev", "item", "minutes"}),
    "save": frozenset({"frame", "name", "creator", "category", "rating"}),
    "edit": frozenset({"item", "frame", "name", "creator", "rating"}),
    "move": frozenset({"item"}),
    "delete": frozenset({"item"}),
    "art": frozenset({"art", "subject"}),
    "art_clear": frozenset({"art"}),
    "message": frozenset({"rev"}),
    "ideas": frozenset(),
    "make": frozenset({"kind", "idea", "id"}),
    "stop": frozenset({"kind", "id"}),
    "keep": frozenset({"kind", "idea", "on", "auto"}),
    "show": frozenset({"auto", "rev", "board"}),
    "toggle": frozenset({"auto", "rev", "on"}),
    "settings": frozenset({"auto", "rev", "set"}),
    "readings": frozenset({"key", "before", "after"}),
}
# These can say what live values the cells were made from. Without it they have none.
_WITH_LIVE = frozenset({"send", "save", "edit", "saved"})
# These only read, and may wait for Home Assistant meanwhile. No other display waits for them, and no change is refused.
_SHARED = frozenset({"readings", "library", "ideas", "saved"})


def _studio(published: Mapping[str, Any]) -> dict[str, Any] | None:
    return board_ideas.studio(_parsed("ai_studio", published.get("ai_studio")), _cells)


def _ask_ai(op: str, published: Mapping[str, Any], body: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    kind = body["kind"]
    if kind not in board_ideas.KINDS:
        raise ValueError("rejected")
    if (desk := _studio(published)) is None:
        raise ValueError("unavailable")
    if op != "keep" and not (isinstance(body["id"], str) and _REQUEST.fullmatch(body["id"])):
        raise ValueError("rejected")
    if op == "stop":
        return "ai_stop", {"kind": kind, "request_id": body["id"]}
    if (idea := _text(body["idea"], board_ideas.MAX_IDEA)) is None:
        raise ValueError("rejected")
    if op == "make":
        return "ai_make", {"kind": kind, "idea": idea, "request_id": body["id"]}
    on, auto = body["on"], body["auto"]
    if type(on) is not bool or type(auto) is not bool or auto and not on:
        raise ValueError("rejected")
    if not on:
        return "ai_forget_idea", {"kind": kind, "idea": idea}
    known = {board_ideas.same(text) for text in desk[kind]["kept"]}
    if len(known) >= board_ideas.MAX_IDEAS and board_ideas.same(idea) not in known:
        raise ValueError("conflict")
    return "ai_keep_idea", {"kind": kind, "idea": idea, "by_itself": auto}


def _write(ctx: CardContext, op: str, body: Mapping[str, Any], live: _Live | None, apart: bool) -> tuple[str, dict[str, Any]]:
    """The one relay command this request stands for, checked against the current readings."""
    published = _published(ctx, apart)
    filled = {"template": live[0], "refresh_interval_minutes": live[1]} if live else {}
    if op == "send":
        frame, minutes, stay = _frame(body["frame"]), _minutes(body["minutes"]), body["stay"]
        if type(stay) is not bool:
            raise ValueError("rejected")
        _expect(body["rev"], _controller(published).rev)
        # Without live values the board shows exactly the cells that were previewed.
        return "push_frame", {"frame": cell_codes(frame), "ttl_minutes": minutes, "should_expire": not stay, "own_time": True, **filled}
    if op == "send_saved":
        minutes = _minutes(body["minutes"])
        item = _find(_library(published), body["item"])
        _expect(body["rev"], _controller(published).rev)
        if item.frame in (None, BLANK) and not item.live:
            raise ValueError("rejected")
        return "push_library_frame", {"frame_id": item.id, "ttl_minutes": minutes, "own_time": True}
    if op == "save":
        frame, category, rating = _frame(body["frame"]), body["category"], _whole(body["rating"], 0, 5)
        if category not in ("message", "art") or rating is None:
            raise ValueError("rejected")
        items = _library(published)
        name, by = _name(body["name"], items), _maker(body["creator"], published, items)
        # The app would rename the item that already holds these cells.
        if any(item.frame == frame for item in items):
            raise ValueError("conflict")
        return "save_frame", {
            "frame": cell_codes(frame), "name": name, "creator": by, "rating": rating, "category": category, **filled,
        }
    if op == "edit":
        items = _library(published)
        item, rating = _find(items, body["item"]), _whole(body["rating"], 0, 5)
        if rating is None:
            raise ValueError("rejected")
        changes: dict[str, Any] = {"frame_id": item.id, "name": _name(body["name"], items, item.id), "rating": rating}
        if body["creator"] != item.by:
            changes["creator"] = _maker(body["creator"], published, items)
        if body["frame"] is not None:
            # The text these cells were once written from goes too, and would win over them: the board would still fill in
            # live values that were taken out, and the original card would open and save the old words.
            changes |= {"frame": cell_codes(_frame(body["frame"])), **(filled or {"template": None, "refresh_interval_minutes": None})}
        return "update_frame", changes
    if op == "move":
        item = _find(_library(published), body["item"])
        return "move_frame", {"frame_id": item.id, "category": "message" if item.category == "art" else "art"}
    if op == "delete":
        return "delete_frame", {"frame_id": _find(_library(published), body["item"]).id}
    if op in ("art", "art_clear"):
        if "ai-art" not in _autos(published):
            raise ValueError("unavailable")
        art = _art(published)
        if op == "art":
            subject = _text(body["subject"], MAX_SUBJECT)
            if subject is None:
                raise ValueError("rejected")
            if body["art"] is None:
                if art is not None:
                    raise ValueError("conflict")
            else:
                _expect(body["art"], art["token"] if art else "")
            return "generate_art", {"subject": subject}
        _expect(body["art"], art["token"] if art else "")
        return "clear_art_preview", {}
    if op == "message":
        if "ai-message" not in _autos(published):
            raise ValueError("unavailable")
        _expect(body["rev"], _controller(published).rev)
        return "generate_ai_message", {}
    if op in ("make", "stop", "keep"):
        return _ask_ai(op, published, body)
    auto = _auto(published, body)
    if op == "show":
        _expect(body["board"], _controller(published).rev)
        return "preview_automation", {"automation_id": auto.kind.id}
    if op == "toggle":
        if type(body["on"]) is not bool or body["on"] is auto.on:
            raise ValueError("rejected")
        return "toggle_automation", {"automation_id": auto.kind.id, "enabled": body["on"]}
    return "set_automation_config", {"automation_id": auto.kind.id, "config": _changes(auto, body["set"])}


async def handle(
    ctx: CardContext, body: dict[str, Any], house: tuple[Reading, ...] = (), forms: _Forms | None = None, *, apart: bool = False,
) -> dict[str, Any]:
    """*apart*: another program keeps the board (``board_orders``). The library and AI do not need the controller then."""
    forms = {} if forms is None else forms
    op = body.get("op") if isinstance(body, dict) else None
    if not isinstance(op, str) or op not in _KEYS or body.keys() - ({"live"} if op in _WITH_LIVE else ()) != _KEYS[op] | {"op"}:
        raise ValueError("rejected")
    if op == "read":
        return _read(ctx)
    if op == "ideas":
        return board_ideas.suggestions(datetime.fromtimestamp(ctx.now, HOME_ZONE).month)
    if op == "readings":
        return await _pick(ctx, house, forms, body)
    if op == "library":
        return await _page(ctx, body, house, forms, apart)
    live = await _live(ctx, house, forms, body["live"], apart) if "live" in body else None
    if op == "saved":
        return {"saved": _saved(ctx, body, live, apart)}
    # Everything the request names is compared with the readings after the last wait.
    command, payload = _write(ctx, op, body, live, apart)
    if command not in _COMMANDS:
        raise ValueError("rejected")
    if not ctx.valid():
        raise ValueError("unavailable")
    try:
        # Not ASCII-escaped: HA may parse the payload as a Python literal, which would
        # turn an escaped emoji into two broken halves.
        await ctx.call(*RELAY, None, {"command": command, "payload": json.dumps(payload, ensure_ascii=False, separators=(",", ":"))})
    except ValueError as error:
        # HA can report an error after the relay has run in part, so only a request that was
        # never sent is a plain refusal.
        raise ValueError("rejected" if str(error) == "rejected" else "unconfirmed") from None
    if not ctx.valid():
        raise ValueError("unconfirmed")
    return {"status": "sent"}


def for_home(policy: Policy) -> ModuleType:
    """This module for the card endpoint, with the readings of ``policy`` for live values."""
    house = readings(policy)
    forms: _Forms = {}

    async def answer(ctx: CardContext, body: dict[str, Any]) -> dict[str, Any]:
        return await handle(ctx, body, house, forms)

    module = ModuleType(__name__)
    module.__dict__.update(handle=answer, SERVICES=SERVICES, TARGETS=TARGETS, FIELDS=FIELDS, SHARED=_SHARED)
    return module
