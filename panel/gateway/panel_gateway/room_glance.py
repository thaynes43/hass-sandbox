"""The finished words of a room's header (OP1449).

``room_facts`` says which readings a header names and in which phrase. Here each phrase gets
its value and its tone, so a display only leaves out what it hides and puts the headings in.
The words for a state are those the room's tiles use (client ``describe`` in view-model.ts):
both must say the same of one device.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from typing import Any

from panel_gateway.room_facts import LABEL_KEY, TEXT_KEY

GLANCE_KEY = "glance"
MAX_VALUE = 32

_NUMBER = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?", re.ASCII | re.IGNORECASE)
_BLANK = re.compile(r"[\x00-\x1f\x7f-\x9f\s\ufeff]+")
_QUIET = frozenset({"off", "idle", "closed", "locked", "standby", "paused", "clear", "not_home"})
_MOVES = {
    "lock": frozenset({"locked", "unlocked", "jammed", "open", "locking", "unlocking", "opening"}),
    "cover": frozenset({"open", "closed", "opening", "closing"}),
}
_OPENING = ("Open", "Closed")
_CONTACTS = {
    "door": _OPENING, "garage_door": _OPENING, "window": _OPENING, "opening": _OPENING, "lock": ("Unlocked", "Locked"),
}
_BINARY = {
    "motion": ("Motion", "Clear"), "occupancy": ("Occupied", "Clear"), "presence": ("Home", "Away"),
    "moisture": ("Wet", "Dry"), "smoke": ("Smoke", "Clear"), "gas": ("Gas", "Clear"), "problem": ("Problem", "OK"),
    "battery": ("Low", "Normal"), "connectivity": ("Connected", "Disconnected"), "running": ("Running", "Not running"),
}
_ANY = (0.0, math.inf)
# The span a measurement must fall in, by device class and unit. ``None`` takes any unit from zero up.
_SPANS: Mapping[str, Mapping[str, tuple[float, float]] | None] = {
    "illuminance": None,
    "temperature": {"°F": (-76, 212), "°C": (-60, 100)},
    "humidity": {"%": (0, 100)},
    "carbon_dioxide": {"ppm": (0, 1_000_000)},
    "volatile_organic_compounds_parts": {"ppb": (0, 1_000_000_000), "ppm": (0, 1_000_000)},
    "volatile_organic_compounds": {"µg/m³": _ANY, "mg/m³": _ANY, "ppb": (0, 1_000_000_000)},
}


def _brief(value: object) -> str:
    """One line, no longer than a header can carry."""
    text = _BLANK.sub(" ", value).strip(" ") if isinstance(value, str) else ""
    return text if len(text) <= MAX_VALUE else text[: MAX_VALUE - 1].rstrip(" ") + "…"


def _words(state: str) -> str:
    text = _BLANK.sub(" ", state.replace("_", " ")).strip(" ")
    return text[:1].upper() + text[1:]


def _rounded(value: float) -> int:
    """To the nearest whole number, a half upward, as every number on a display."""
    whole = math.floor(value)
    return whole + (value - whole >= 0.5)


def _plain(value: float) -> str:
    """At most one decimal, and none when it is zero."""
    short = _rounded(value * 10) / 10 if math.isfinite(value * 10) else value
    return str(int(short)) if short.is_integer() and abs(short) < 1e21 else repr(short)


def _measured(state: str, device: object, unit: object) -> tuple[str, str]:
    number = float(state.strip()) if _NUMBER.fullmatch(state.strip()) else math.nan
    value = number if math.isfinite(number) else None
    name = _brief(unit)
    known = isinstance(device, str) and device in _SPANS
    if value is not None and known:
        spans = _SPANS[str(device)]
        low, high = _ANY if spans is None else spans.get(name, (-math.inf, math.inf))
        value = value if low <= value <= high else None
    if value is None and (known or name):
        return "Unknown", "na"
    if value is not None and name in ("°F", "%"):
        return f"{_plain(float(_rounded(value)))}{name}", "idle"
    text = _words(state) if value is None else _plain(value)
    if isinstance(unit, str) and unit:
        text += unit if unit[0] in "°%" else f" {unit}"
    return text, "idle"


def _reading(row: Mapping[str, Any]) -> tuple[str, str]:
    """The value and the tone: ``on``, ``idle``, or ``na`` for a reading that is missing."""
    kind, state, device = row["kind"], row["state"], row["attributes"].get("device_class")
    if state is None:
        return ("Unknown" if row.get("unknown") is True else "Unavailable"), "na"
    if kind in _MOVES:
        pending = row.get("pending") if kind == "lock" else None
        if state not in _MOVES[kind]:
            return "Unknown", "na"
        return _words(pending or state), "idle" if not pending and state in ("locked", "closed") else "on"
    if kind == "binary_sensor":
        contact = _CONTACTS.get(device)
        if contact and state not in ("on", "off"):
            return "Unknown", "na"
        pair = contact or _BINARY.get(device, ("On", "Off"))
        value = pair[0] if state == "on" else pair[1] if state == "off" else _words(state)
    elif kind == "sensor":
        return _measured(state, device, row["attributes"].get("unit_of_measurement"))
    else:
        value = _words(state)
        if kind == "media_player":
            return value, "on" if state == "playing" else "idle"
    return value, "idle" if state in _QUIET else "on"


def _glance(row: Mapping[str, Any], phrase: str) -> dict[str, str]:
    group, words = phrase.split(": ", 1)
    value, tone = _reading(row)
    value = _brief(value) or "Unknown"
    if tone == "na":
        # A missing reading names what is missing. Its words around the value may not.
        return {"group": group, "text": f"{row[LABEL_KEY]} {value}", "tone": tone}
    # Colour marks what is lit, moving, playing, occupied or unlocked, not an open shade or a dark evening.
    quiet = (
        row["kind"] == "sensor" or words.endswith(("Dark", "Connected"))
        or (row["kind"] == "cover" and row["state"] == "open" and row["attributes"].get("device_class") != "garage")
    )
    tone = "idle" if quiet else "warm" if row["kind"] == "light" and tone == "on" else tone
    return {"group": group, "text": words.replace("{}", value), "tone": tone}


def add_room_glance(model: dict[str, Any]) -> None:
    """Put the finished words beside each phrase. Last, when a lock's request is known.

    The phrase itself stays for one release: a page opened before this one still reads it.
    """
    for row in model.values():
        if isinstance(row, dict) and (phrase := row.get(TEXT_KEY)) is not None:
            row[GLANCE_KEY] = _glance(row, phrase)
