"""What the program that keeps the board tells, and what a display gets of it (OP1513).

``read_board`` and ``read_kinds`` take its answers apart and refuse one that is not whole: a half understood board is
worse than none. ``status`` is ``boardStatus`` in Home's item of the board for the displays that may act: why it hangs
there, what comes and when, and the keys. All words and times are made here, so a display only draws them.
``glance`` is the same for every other display: what kind of card hangs there and what kinds come. It has no title,
because that can be a message that still waits or an event of the calendar, and no key.

A card has a key over there that can hold the title of an event. A display gets ``Card.token`` instead.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from itertools import pairwise
from typing import Any

from panel_gateway.board_frame import board_frame
from panel_gateway.history_view import clock

#: So many of those that come are drawn. The last row says how many more there are.
_MAX_ROWS = 40
_MAX_TEXT = 1000
_QUEUE = re.compile(r"[0-9a-f]{24}", re.ASCII)
_HOUR = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", re.ASCII)
#: This card is there when nothing else wants the board, so nobody can take it off.
_CLOCK = "clock"
#: The longest name of a card, in signs.
_LONG = 44

Hours = tuple[str, str]


@dataclass(frozen=True)
class Card:
    key: str
    source: str
    name: str
    title: str
    #: A person sent it.
    person: bool

    @property
    def token(self) -> str:
        return token("card", self.key)

    @property
    def called(self) -> str:
        """What it is, in a few words. The title of a riddle or a quote is the whole text, which would be too much."""
        whole = not self.name or ":" in self.name or self.title.startswith(self.name)
        text = self.title if whole or ":" in self.title else f"{self.name}: {self.title}"
        return text if len(text) <= _LONG else text[:_LONG - 1].rstrip() + "…" if whole else self.name

    @property
    def kind(self) -> str:
        """The same without a word of what is on it. One that a person has called up keeps the name of its source."""
        return self.name or ("A message" if self.person else "A card")


@dataclass(frozen=True)
class Waiting:
    card: Card
    #: When it goes up if nobody does anything. None if that is hours away.
    at: datetime | None
    #: It was there and goes on.
    back: bool
    #: Its time is over before it can come. Only a person can show it.
    lost: bool = False


@dataclass(frozen=True)
class Coming:
    at: datetime
    awake: bool
    #: It was there and goes on.
    back: bool
    #: Another one with its name was there today, or somebody has looked at it.
    again: bool
    #: One can see it now. A reminder of something that starts later cannot be true yet.
    look: bool
    card: Card | None


@dataclass(frozen=True)
class Board:
    #: The day there, as 2026-01-05.
    day: str
    awake: bool
    why: str
    frame: str
    quiet: Hours | None
    #: None if the board has no card about the school.
    no_school: bool | None
    #: While the board sleeps this is what waits for the morning.
    shown: Card | None
    interrupted: tuple[Waiting, ...]
    #: What people let wait, in their order.
    line: tuple[Waiting, ...]
    coming: tuple[Coming, ...]
    #: Another one when something else waits.
    queue: str

    @property
    def waiting(self) -> tuple[Waiting, ...]:
        """All that waits, at night with what goes on in the morning."""
        first = () if self.awake or self.shown is None else (Waiting(self.shown, None, False),)
        return (*first, *self.interrupted, *self.line)

    @property
    def until(self) -> datetime | None:
        """When something else goes up, or the board wakes. None if that is hours away."""
        return self.coming[0].at if self.coming else None

    @property
    def rev(self) -> str:
        """Another one when a message would replace something else. The clock may go on meanwhile."""
        card = self.shown
        return token("board", card and (card.key if card.person else card.source), self.awake)

    @property
    def message(self) -> str:
        """Another one when somebody has sent something else. What comes by itself does not count."""
        return token("message", self.shown.key if self.shown and self.shown.person else None)

    @property
    def asleep(self) -> str:
        return "The board sleeps" + (f" until {of_day(self.quiet[1])}." if self.quiet else ".")


@dataclass(frozen=True)
class Kind:
    """A source of cards with its four settings, as they are told over there."""

    key: str
    name: str
    last: datetime | None
    setting: Mapping[str, Any]

    @property
    def token(self) -> str:
        return kind_token(self.key)

    @property
    def rev(self) -> str:
        return token("setting", self.key, self.setting)


def token(*facts: object) -> str:
    return hashlib.sha256(json.dumps(facts, sort_keys=True).encode()).hexdigest()[:24]


def kind_token(source: str) -> str:
    return token("source", source)


# What it tells. An error if that is not what it says.


def _text(value: object) -> str:
    if not isinstance(value, str) or len(value) > _MAX_TEXT:
        raise ValueError("text")
    return " ".join("".join(sign if sign.isprintable() else " " for sign in value).split())


def _key(value: object) -> str:
    if not isinstance(value, str) or not 0 < len(value) <= _MAX_TEXT:
        raise ValueError("key")
    return value


def _flag(value: object) -> bool:
    if type(value) is not bool:
        raise ValueError("flag")
    return value


def _time(value: object) -> datetime:
    at = datetime.fromisoformat(value) if isinstance(value, str) else None
    if at is None or at.tzinfo is None:
        raise ValueError("time")
    return at


def _hours(value: object) -> Hours | None:
    if value is None:
        return None
    if not isinstance(value, list) or len(value) != 2 or not all(isinstance(at, str) and _HOUR.fullmatch(at) for at in value):
        raise ValueError("hours")
    return value[0], value[1]


def _rows(value: object) -> list[dict[str, Any]]:
    if not isinstance(value, list) or not all(isinstance(row, dict) for row in value):
        raise ValueError("rows")
    return value


def _card(told: Mapping[str, Any]) -> Card:
    return Card(_key(told["card"]), _text(told["source"]), _text(told["name"]), _text(told["title"]) or "A card", _flag(told["person"]))


def _waiting(value: object) -> tuple[Waiting, ...]:
    return tuple(Waiting(_card(row), None if row["at"] is None else _time(row["at"]), _flag(row["back"]), _flag(row["lost"])) for row in _rows(value))


def read_board(told: Mapping[str, Any]) -> Board:
    """``ValueError``, ``LookupError`` or ``TypeError`` if it is not whole."""
    frame, shown, no_school, queue = board_frame(json.dumps(told["cells"])), told["shown"], told["no_school"], told["queue"]
    if frame is None or not isinstance(queue, str) or not _QUEUE.fullmatch(queue):
        raise ValueError("cells")
    return Board(
        _time(told["now"]).date().isoformat(), _flag(told["awake"]), _text(told["why"]), frame, _hours(told["quiet"]), None if no_school is None else _flag(no_school),
        _card(shown) if shown else None,
        _waiting(told["interrupted"]), _waiting(told["line"]),
        tuple(
            Coming(_time(row["at"]), _flag(row["awake"]), _flag(row["back"]), _flag(row["again"]), _flag(row["look"]), _card(row) if row["card"] else None)
            for row in _rows(told["next"])
        ),
        queue,
    )


def read_kinds(told: Mapping[str, Any]) -> list[Kind]:
    kinds = []
    for row in _rows(told["sources"]):
        setting = {name: row["setting"][name] for name in ("on", "minutes", "rest", "hours")}
        _flag(setting["on"])
        _hours(setting["hours"])
        if any(type(value) not in (int, float) for value in (setting["minutes"] or 0, setting["rest"])):
            raise ValueError("minutes")
        kinds.append(Kind(_key(row["source"]), _text(row["name"]), None if row["last"] is None else _time(row["last"]), setting))
    return kinds


# What a display gets.


def hour(at: datetime, now: datetime) -> str:
    """``8:05 AM``, with the weekday when it is not today."""
    return clock(at.timestamp(), now.timestamp())


def at_hour(at: datetime, now: datetime) -> str:
    """``at 8:05 AM`` or ``Tue at 6:00 AM``, inside a sentence."""
    *day, time, half = hour(at, now).split()
    return " ".join((*day, "at", time, half))


def of_day(at: str) -> str:
    """``21:30`` as people say it."""
    hours = int(at[:2])
    return f"{hours % 12 or 12}{at[2:]} {'AM' if hours < 12 else 'PM'}"


#: The list is still the one of this program when it is away. The controller's own would be another board's.
_AWAY: dict[str, Any] = {"plan": {"why": "", "keys": [], "rows": [{"name": "Unavailable", "note": ""}], "all": []}}


def _times(board: Board) -> dict[str, Any]:
    told: dict[str, Any] = {"sleeping": not board.awake}
    if board.until:
        told["expires"] = int(board.until.timestamp())
    if not board.awake:
        told |= {"source": "The board sleeps", **({"wake": of_day(board.quiet[1])} if board.quiet else {})}
    return told


def glance(board: Board | None, now: datetime) -> dict[str, Any]:
    """For a display that only looks. What does not come by itself is of use only to somebody who can call it up."""
    if board is None:
        return _AWAY
    board = replace(board, interrupted=tuple(one for one in board.interrupted if not one.lost), line=tuple(one for one in board.line if not one.lost))
    rows = [{"name": row["name"], "note": row["note"]} for row in _rows_of(board, now, lambda card: card.kind)]
    return {"source": board.shown.kind if board.shown else "Nothing", **_times(board), "plan": {"why": "", "keys": [], "rows": rows, "all": []}}


def status(board: Board | None, now: datetime) -> dict[str, Any]:
    """For the displays that may act."""
    if board is None:
        return _AWAY
    told = {**_times(board), "plan": _plan(board, now)}
    if not board.awake:
        wake = f" until {of_day(board.quiet[1])}" if board.quiet else ""
        return {**told, "now": "Asleep" + wake}
    told["source"] = line = board.shown.called if board.shown else "Nothing"
    if board.until:
        line += f", until {hour(board.until, now)}"
        if follows := board.coming[0].card:
            line += f". Then {follows.called}"
    # One line for whoever sends something: what is there, until when, and what comes then.
    return {**told, "now": line}


# A key is what stands on it, what it asks before it does that, and what it sends. Without the last it has nothing to do and
# stays in its place.
_Key = tuple[str, str, str | None]


def _rows_of(board: Board, now: datetime, name: Callable[[Card], str]) -> list[dict[str, Any]]:
    """What comes and what waits, each with its time and with what can be done about it. A row for which that is nothing has no ``id``: it is
    there to read."""
    shown, waiting = board.shown, {one.card.key: one for one in board.waiting}
    line = [one.card for one in board.line]
    pairs = [(first, after, f"earlier {after.token} {first.token}") for first, after in pairwise(line)]
    sooner, later = {after.key: does for _, after, does in pairs}, {first.key: does for first, _, does in pairs}

    def row(card: Card, at: datetime | None, back: bool, again: bool = False, look: bool = False) -> dict[str, Any]:
        one, hangs = waiting.pop(card.key, None), board.awake and card == shown
        if one and one.lost:
            note = "Does not come back by itself"
        elif back or one and one.back:
            note = f"Continues {at_hour(at, now) if at else 'later'}"
        elif one:
            note = f"Waits · {hour(at, now)}" if at else "Waits"
        else:
            note = f"Again {at_hour(at, now)}" if again and at else hour(at, now) if at else ""
        up = None if hangs or not board.awake else f"show {card.token}" if one else f"look {card.token}" if look else None
        does = [up, sooner.get(card.key), later.get(card.key), f"remove {card.token}" if one or hangs and card.source != _CLOCK else None]
        return {"name": name(card), "note": note, **({"id": card.token, "does": does} if any(does) else {})}

    rows, there = [], set()
    for one in board.coming:
        if one.card is None:
            rows.append({"name": "Nothing" if one.awake else "The board sleeps", "note": hour(one.at, now)})
        elif one.card.key not in there:  # the clock comes again and again
            there.add(one.card.key)
            rows.append(row(one.card, one.at, one.back, one.again, one.look))
    rows += [row(one.card, one.at, one.back) for one in list(waiting.values())]
    if more := len(rows[_MAX_ROWS:]):
        rows[_MAX_ROWS:] = [{"name": f"And {more} more", "note": ""}]
    return rows or [{"name": "Nothing", "note": ""}]


def _plan(board: Board, now: datetime) -> dict[str, Any]:
    """Why it hangs there, what comes, and the keys: for the board, for the row that somebody has chosen, and for all that waits."""
    shown, rows = board.shown, _rows_of(board, now, lambda card: card.called)
    keys: list[_Key] = [("Skip this one", "", f"remove {shown.token}" if board.awake and shown and shown.source != _CLOCK else None)]
    if board.no_school is not None:
        # Its answer covers what hangs there. So it is about this day and this message, and another one ends the question.
        about = f"school {board.day} {board.message}"
        keys.append(("There is school today", "Is there school today?", about) if board.no_school else ("No school today", "No school today?", f"no_{about}"))
    every: list[_Key] = [
        ("Show it now", "", None), ("Sooner", "", None), ("Later", "", None), ("Remove", "", None),
        ("Clear the queue", "Remove all that waits?", f"empty {board.queue}" if board.waiting else None),
    ]
    tip = "Tap a card to change it" if any("id" in row for row in rows) else ""
    return {"why": board.why if board.awake else "", "tip": tip, "keys": keys, "rows": rows, "all": every}
