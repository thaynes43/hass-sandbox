"""The keys that a room device offers, finished for the display (``PANEL_ROOM_DETAILS``).

``details["keys"]`` on a room item is a list of rows: ``{op?, name?, now?, tile?, all: [value, label, more?]}``.
With ``op`` a row is one command and each key a choice, and ``now`` is where the device is. Without it
each key's value is a command of its own. ``more`` has what few keys need: the arguments (``with``), a
drawing (``draw``), whether it is on, that it cannot be pressed now (``off``), a second line that says
what a press will do (``says``), what the tile says while the device gets there (``tell``), and what to
say when it never does (``miss``). ``tile`` puts a row on the device's tile as well, and ``fold`` keeps a
long one behind its name.

A display draws the rows and sends the pressed key back. It knows no device, no rule and no range, so
a new key costs it nothing. The commands that exist only here are called ``key_...`` for that.

The list is also the rule. Such a command is admitted only while exactly this key, with exactly these
arguments, is offered and can be pressed: at intake, and again just before the call goes out.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

Key = list[Any]
Row = dict[str, Any]

# Drawings on a grid of 24. A display puts them into its own frame.
_DRAWN = {
    "slats": "M4 4h16M4 9h16M4 14h16M4 19h16", "shut": "M4 4h16v16H4ZM4 9h16M4 14h16",
    "power": "M12 3v9M7 6a8 8 0 1 0 10 0", "minus": "M5 12h14", "plus": "M5 12h14M12 5v14",
    "play": "M7 4l13 8-13 8Z", "pause": "M8 5v14M16 5v14", "toggle": "M3 5l9 7-9 7ZM16 6v12M20.5 6v12",
    "previous": "M19 5 9 12l10 7ZM5 5v14", "next": "M5 5l10 7-10 7ZM19 5v14",
    "shuffle": "M4 7h3c5 0 5 10 10 10h3m-3-3 3 3-3 3M4 17h3c2 0 3-1.6 4-3.6M13 10.6c1-2 2-3.6 4-3.6h3m-3-3 3 3-3 3",
    "repeat": "M5 11V9a3 3 0 0 1 3-3h11m-3-3 3 3-3 3M19 13v2a3 3 0 0 1-3 3H5m3-3-3 3 3 3",
    "silent": "M4 9h4l5-4v14l-5-4H4ZM16.5 9.5l5 5m0-5-5 5",
}


def key(
    value: str, label: str, *, draw: str = "", given: Mapping[str, int | bool] | None = None,
    on: bool | None = None, ready: bool = True, tell: str = "", says: str = "", miss: str = "",
) -> Key:
    """One key. What it does not need stays off the wire."""
    more = {
        **({"with": dict(given)} if given else {}), **({"draw": _DRAWN[draw]} if draw else {}),
        **({} if on is None else {"on": on}), **({} if ready else {"off": True}), **({"tell": tell} if tell else {}),
        **({"says": says} if says else {}), **({"miss": miss} if miss else {}),
    }
    return [value, label, more] if more else [value, label]


def row(keys: Iterable[Key], *, op: str = "", name: str = "", now: str | None = None, tile: bool = False) -> list[Row]:
    """One row, or none when it has no key."""
    found = list(keys)
    if not found:
        return []
    return [{
        **({"op": op, "now": now} if op else {}), **({"name": name} if name else {}), **({"tile": True} if tile else {}), "all": found,
    }]


def _found(value: Any, command: str, args: Mapping[str, Any]) -> tuple[str, bool] | None:
    """The value of the key that sends this, and whether it can be pressed."""
    details = value.get("details") if isinstance(value, dict) else None
    rows = details.get("keys") if isinstance(details, dict) else None
    return next((
        (name, "off" not in more and ("op" not in line or name != line["now"]))
        for line in (rows if isinstance(rows, list) else [])
        for name, _label, more in ((*found, {})[:3] for found in line["all"])
        if line.get("op", name) == command and more.get("with", {}) == args
    ), None)


def offered(value: Any, command: str, args: Mapping[str, Any]) -> bool:
    """Whether the item's reading offers exactly this key, and it can be pressed."""
    return (_found(value, command, args) or ("", False))[1]


def offered_as(value: Any, command: str, args: Mapping[str, Any]) -> str | None:
    """What the pressed key stood for when it was sent."""
    return (_found(value, command, args) or (None, False))[0]
