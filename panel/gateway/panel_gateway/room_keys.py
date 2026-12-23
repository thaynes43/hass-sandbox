"""The keys that a room device offers, finished for the display (``PANEL_ROOM_DETAILS``).

``details["keys"]`` on a room item is a list of rows: ``{op?, name?, now?, tile?, all: [value, label, more?]}``.
With ``op`` a row is one command and each key a choice, and ``now`` is where the device is. Without it
each key's value is a command of its own. ``more`` has what few keys need: the arguments (``with``), a
drawing (``draw``), whether it is on, that it cannot be pressed now (``off``), and what the tile says
while the device gets there (``tell``). ``tile`` puts a row on the device's tile as well.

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
    "sound": "M4 9h4l5-4v14l-5-4H4ZM16.5 9a4.5 4.5 0 0 1 0 6M19 6.5a8 8 0 0 1 0 11", "silent": "M4 9h4l5-4v14l-5-4H4ZM16.5 9.5l5 5m0-5-5 5",
}


def key(
    value: str, label: str, *, draw: str = "", given: Mapping[str, int | bool] | None = None,
    on: bool | None = None, ready: bool = True, tell: str = "",
) -> Key:
    """One key. What it does not need stays off the wire."""
    more = {
        **({"with": dict(given)} if given else {}), **({"draw": _DRAWN[draw]} if draw else {}),
        **({} if on is None else {"on": on}), **({} if ready else {"off": True}), **({"tell": tell} if tell else {}),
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


def offered(value: Any, command: str, args: Mapping[str, Any]) -> bool:
    """Whether the item's reading offers exactly this key, and it can be pressed."""
    details = value.get("details") if isinstance(value, dict) else None
    rows = details.get("keys") if isinstance(details, dict) else None
    return isinstance(rows, list) and any(
        line.get("op", name) == command and more.get("with", {}) == args and "off" not in more and ("op" not in line or name != line["now"])
        for line in rows for name, _label, more in ((*found, {})[:3] for found in line["all"])
    )
