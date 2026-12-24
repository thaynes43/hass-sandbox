"""What an ordinary row says of its own reading, in finished words (OP1463).

A row carries them as ``said``: its value, a line of detail, a tone, and a title where that is not
its label. A display draws them as they come, on Home, in a room and in a sheet.
A row goes without them where the display has more to say than its state:

* a door, a lock or a cover, which may be asked to move or be shown as last known,
* a timer, the heartbeat and a moment in time, whose words change by themselves,
* a thermostat, which has words of its own (``climate_facts``),
* a health check, which is one plain word: 26 of them would add a third to what they send,
* any reading that is missing, except that of a text: ``note`` says that the row is one, and is false for a missing
  one, so that a card divides its lines as it does when the text is there.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from typing import Any

from panel_gateway.room_glance import (
    _BINARY,
    _CONTACTS,
    _MOVES,
    _NUMBER,
    _QUIET,
    _plain,
    _rounded,
    _words,
)

SAID = "said"

# Groups whose state is a short text written to be read, not a measurement, and the kinds that never hold one.
_NOTES = frozenset({"lunch", "schedule", "countdown", "notifications"})
_SHAPED = frozenset({"light", "fan", "binary_sensor", "media_player"})
_OWN = frozenset({"climate", "timer", "calendar", "appdaemon", "checker", "dependency", *_MOVES})
_MOMENT = re.compile(r"\d{4}-\d\d-\d\dT\d", re.ASCII)
_SCALE = re.compile(r"°[CF]|K")
# A switch in words: nothing to read beside it.
_SWITCH = re.compile(r"(?:on|active|ok|ready|)", re.IGNORECASE)


def _figure(value: object) -> float | None:
    if isinstance(value, str) and _NUMBER.fullmatch(value.strip()):
        value = float(value)
    return value if type(value) in (int, float) and math.isfinite(value) else None  # type: ignore[arg-type, return-value]


def _with_unit(text: str, unit: object) -> str:
    return f"{text}{unit}" if isinstance(unit, str) and unit[:1] in ("°", "%") else f"{text} {unit}" if isinstance(unit, str) and unit else text


def _share(value: object, whole: int) -> str:
    """How bright, how fast or how loud, in whole percents, or nothing without a real share."""
    figure = _figure(value)
    if figure is None or not 0 <= figure <= whole:
        return ""
    # A lit lamp is never said to be off because of the rounding.
    return f"{_rounded(figure * 100 / whole) or int(figure > 0 and whole > 100)}%"


def _note(group: str, state: str, message: str | None, unit: object) -> dict[str, Any]:
    """The text as it was written. A blank one says so instead of leaving a gap."""
    text = state.strip()
    if group == "notifications" and message and _SWITCH.fullmatch(text):
        text = message
    figure = _figure(text)
    return {
        "value": "Nothing reported" if not text else text if figure is None else _with_unit(_plain(figure), unit),
        "detail": message if message and message != text else "", "tone": "idle", "note": True,
    }


def row_words(row: Mapping[str, Any]) -> dict[str, Any] | None:
    """One row's words, or nothing where the display finds them itself."""
    group, kind, state, sent = row["group"], row["kind"], row["state"], row["attributes"]
    if why := (row.get("schoolCard") or {}).get("note"):
        return {"value": why, "detail": "", "tone": "na", "note": True}
    device, unit = sent.get("device_class"), sent.get("unit_of_measurement")
    if kind in _OWN or (kind == "binary_sensor" and device in _CONTACTS) or (group == "health" and kind == "input_datetime"):
        return None
    message = sent.get("message")
    message = message if isinstance(message, str) and message else None
    if group in _NOTES and kind not in _SHAPED and device != "timestamp":
        if state is None:
            return {"value": "Unknown" if row.get("unknown") else "Unavailable", "detail": "", "tone": "na", "note": False}
        return _note(group, state, message, unit)
    if state is None:
        return None
    if group == "scenes" and kind == "scene":
        return {"value": state, "detail": "Last activated", "tone": "idle"}
    value, detail, tone = _words(state), "", "idle" if state in _QUIET else "on"
    if kind == "weather":
        tone, humidity = "idle", _share(sent.get("humidity"), 100)
        if (degrees := _figure(sent.get("temperature"))) is not None:
            scale = unit if isinstance(unit, str) and _SCALE.fullmatch(unit) else "°"  # Never converted, and never guessed.
            value, detail = _with_unit(_plain(degrees), scale), value
        detail = " · ".join(filter(None, (detail, humidity and f"{humidity} humidity")))
    elif kind in ("light", "fan"):
        if state == "on":
            detail = _share(sent.get("brightness"), 255) if kind == "light" else _share(sent.get("percentage"), 100)
    elif kind == "binary_sensor":
        pair = _BINARY.get(str(device), ("On", "Off"))
        value = pair[0] if state == "on" else pair[1] if state == "off" else value
    elif kind == "media_player":
        title, artist, volume = sent.get("media_title"), sent.get("media_artist"), _share(sent.get("volume_level"), 1)
        parts = [artist if isinstance(artist, str) else "", row["label"] if title else "", volume and f"Volume {volume}"]
        said = {"value": value, "detail": " · ".join(filter(None, parts)), "tone": "on" if state == "playing" else "idle"}
        return {"title": title, **said} if isinstance(title, str) and title else said
    elif group == "climate" and not re.search(r"[^\W_]", state):
        value, detail, tone = "Not reported", message or "", "na"  # Nothing in it can be read.
    elif device == "timestamp" or _MOMENT.match(state):
        return None
    else:
        detail = message or ""
        if (figure := _figure(state)) is not None:
            value, tone = _with_unit(_plain(figure), unit), "idle"
        elif group == "board" and kind == "sensor" and state == "ok":
            value = "Working"  # The connection to the board. A bare "ok" says nothing.
        elif group != "climate" or kind != "sensor" or re.search(r"[0-9]", state):
            value = _with_unit(value, unit)  # Beside a thermostat a word where a number belongs has no unit.
        if name := row.get("photoFilter"):
            # The filter on display names the row, and the state stays the value. Nothing says that it was chosen here.
            return {"title": name, "value": value, "detail": " · ".join(filter(None, ("Filter on display", message))), "tone": tone}
    return {"value": value, "detail": detail, "tone": tone}


def add_row_words(model: dict[str, Any]) -> None:
    """Put each row's words beside its reading. Last, when nothing about a row changes any more."""
    for row in model.values():
        if isinstance(row, dict) and "kind" in row and (said := row_words(row)):
            row[SAID] = said
