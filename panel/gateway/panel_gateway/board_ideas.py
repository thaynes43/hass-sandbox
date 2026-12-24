"""What the Board suggests, and what AI made for it (OP1484).

``suggestions`` are the ready drawings, the ready words and the ideas for AI, in the order and with
the small pictures the screen shows. They are the same for every home. The drawings are those of the
controller's own library (``board_drawings.json``, a copy that a test compares).

``studio`` is the AI desk of the configuration app (``ai_studio``) in screen words. A request that
failed gets one sentence that says why and what to do. AppDaemon before 1.33.0 has no desk. Then the
screen says so and everything else goes on working.
"""

from __future__ import annotations

import base64
import json
import logging
import struct
import zlib
from collections.abc import Callable, Mapping
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

from panel_gateway.board_frame import COLUMNS, ROWS, valid_frame
from panel_gateway.calendar_feed import HOME_ZONE

log = logging.getLogger("panel_gateway")

KINDS = ("picture", "message")
AUTOS = {"picture": "ai-art", "message": "ai-message"}
# What the AI apps save: so many letters in an idea, and so many ideas of a kind.
MAX_IDEA, MAX_IDEAS = 120, 24
_MAX_TEXT = 160
# The colors of the flaps by their letter, then a flap without one and the board behind them. As in BoardFrame.svelte.
_PALETTE = ["da291c", "fa7400", "fcb81b", "1f9a44", "2083d5", "702f8a", "ffffff", "000000", "26282a", "101112"]
_FLAP, _BOARD = 8, 9
_BORDERS = {"red": "a", "orange": "b", "yellow": "c", "green": "d", "blue": "e", "violet": "f", "white": "g"}
_TILES = str.maketrans(".ROYGBVWK", " abcdefgh")

ASLEEP = "The board is asleep. It will not change until it wakes."
# The controller has chosen the frame and the board has not taken it. It tries again after 5 seconds, and then ever later.
WAITS = "The board does not answer. It is tried again by itself."
# Only an AppDaemon without the desk still counts the time of a message from the one before it.
SHORTER = "A message sent by hand is showing. Yours keeps its start time, so it can end early."
NO_DESK = "AI ideas come with the next update of the board. Everything else works."
_TRY = {"picture": "The pictures here still work.", "message": "The ready words still work."}
_WHY: dict[str, dict[str, str]] = {
    "limit": {
        "picture": "AI has drawn enough for today. It is back tomorrow.",
        "message": "AI has written enough for today. It is back tomorrow.",
    },
    "off": dict.fromkeys(KINDS, "AI is switched off right now."),
    "unsuitable": {"picture": "AI does not draw that. Try another idea.", "message": "AI does not write that. Try another idea."},
    "unfit": {"picture": "AI found no good picture for that. Try other words.", "message": "AI found nothing good for that. Try other words."},
    "busy": dict.fromkeys(KINDS, "AI is busy with two others. Try again soon."),
    "down": dict.fromkeys(KINDS, "AI did not answer. Try again."),
}
# After these no idea helps today.
_TODAY = ("limit", "off")
# Nobody did anything wrong. It stands over the reason, and where an idea would be typed.
DONE = "AI is done for today"

# Outlines on a 24 by 24 grid, drawn by the screen in the color of the words' border.
_SUN = "M12 7a5 5 0 1 0 0 10 5 5 0 0 0 0-10ZM12 1v2m0 18v2M1 12h2m18 0h2M4 4l1.5 1.5m13 13L20 20M4 20l1.5-1.5m13-13L20 4"
_HEART = "M12 21C5 15.5 2 12 2 8.3 2 5.3 4.4 3 7.4 3c1.8 0 3.5.8 4.6 2.1C13.1 3.8 14.8 3 16.6 3 19.6 3 22 5.3 22 8.3c0 3.7-3 7.2-10 12.7Z"
_MOON = "M20 14.5A8.5 8.5 0 1 1 9.5 4a7.5 7.5 0 0 0 10.5 10.5Z"
_CAKE = "M3 21h18v-8H3ZM3 17q3 2 6 0t6 0 6 0M8 13V9m4 4V9m4 4V9M8 5v.1M12 5v.1M16 5v.1"
_PLATE = "M4 3v5q0 3 3 3t3-3V3M7 3v18M19 3q-4 1-4 9h4ZM19 12v9"
_STAR = "M12 2l3 7 7 .5-5.5 4.7 1.8 7.3L12 17.5l-6.3 4 1.8-7.3L2 9.5 9 9Z"
_LAUGH = "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18ZM7 13h10a5 5 0 0 1-10 0ZM8 9.5q1-1.5 2 0m4 0q1-1.5 2 0"
_ASK = "M8 8a4 4 0 1 1 6 3.5c-1.5 1-2 1.5-2 3.5m0 4v.1"
_BULB = "M9 18h6m-5 3h4M8 15a6.5 6.5 0 1 1 8 0q-1 1-1 3H9q0-2-1-3Z"
_FILM = "M4 4h16a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1ZM8 4v16m8-16v16M3 9h5m-5 6h5m8-6h5m-5 6h5"
_HUG = "M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8ZM4 21q0-7 8-7t8 7M9.5 8q2.5 2 5 0"
_PEN = "M4 20l1-5L16 4l4 4L9 19ZM13 7l4 4"
_GIFT = "M4 11h16v10H4ZM3 7h18v4H3ZM12 7v14M12 7q-6 0-5-3t5 3q4-6 5-3t-5 3"

# What the tile says, the words for the board, the color around them, and the outline.
_WORDS = [
    ("Good morning", "Good morning!\nHave a great day", "c", _SUN),
    ("I love you", "I love you!", "f", _HEART),
    ("Good night", "Good night\nSleep tight", "e", _MOON),
    ("Happy birthday", "Happy birthday!", "b", _CAKE),
    ("Dinner is ready", "Dinner is ready!", "d", _PLATE),
    ("Well done", "Well done!\nI am proud of you", "c", _STAR),
]
# What AI is asked for, which is also what the tile says. It makes a new one each time.
_IDEAS = {
    "message": [
        ("A joke", _LAUGH), ("A riddle", _ASK), ("A fun fact", _BULB),
        ("A movie quote", _FILM), ("Kind words", _HUG), ("A tiny poem", _PEN),
    ],
    "picture": [("AI surprise", _GIFT)],
}


def _image(frame: str) -> str:
    """The frame as a small PNG: 132 upright flaps with the board between them."""
    empty = bytes([_BOARD]) * (COLUMNS * 9 + 2)
    lines = [empty, empty]
    for row in range(ROWS):
        flaps = [ord(cell) - 97 if cell in "abcdefgh" else _FLAP for cell in frame[row * COLUMNS:(row + 1) * COLUMNS]]
        flap = bytes([_BOARD]) + b"".join(bytes([_BOARD, *[color] * 7, _BOARD]) for color in flaps) + bytes([_BOARD])
        lines += [flap] * 12 + [empty] * 3

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    png = b"\x89PNG\r\n\x1a\n" + b"".join((
        chunk(b"IHDR", struct.pack(">IIBBBBB", len(empty), len(lines), 8, 3, 0, 0, 0)),
        chunk(b"PLTE", bytes.fromhex("".join(_PALETTE))),
        chunk(b"IDAT", zlib.compress(b"".join(b"\0" + line for line in lines), 9)), chunk(b"IEND", b""),
    ))
    return "data:image/png;base64," + base64.b64encode(png).decode()


@lru_cache(maxsize=2)
def suggestions(month: int) -> dict[str, Any]:
    """The lists of the screen in this month. What belongs to a season comes first in it and is away in the others."""
    drawings = json.loads(Path(__file__).with_name("board_drawings.json").read_text(encoding="utf-8"))
    shown = [drawing for drawing in drawings if month in drawing.get("months", [month])]
    shown.sort(key=lambda drawing: "months" not in drawing)
    pictures = []
    for drawing in shown:
        frame = "".join(drawing["rows"]).translate(_TILES)
        pictures.append((drawing["name"], frame, _image(frame)))
    return {"pictures": pictures, "words": _WORDS, "ideas": _IDEAS}


def _made(kind: str, raw: object, cells: Callable[[object], str | None]) -> dict[str, Any] | None:
    if not isinstance(raw, dict) or not isinstance(key := raw.get("request_id"), str):
        return None
    request: dict[str, Any] = {"id": key, "busy": raw.get("status") == "working"}
    if request["busy"]:
        return request
    frame = cells(raw.get("characters")) if raw.get("status") == "ready" else None
    if frame is None or not valid_frame(frame) or not frame.strip():
        reason = str(raw.get("reason"))
        reason = reason if reason in _WHY else "down"
        why = _WHY[reason][kind] + (f" {_TRY[kind]}" if reason in _TODAY else "")
        # `over`: the same idea ends the same way, so the display offers no other try.
        failed = {**request, "why": why, "over": reason in _TODAY or reason == "unsuitable"}
        return {**failed, "head": DONE} if reason == "limit" else failed
    request["frame"] = frame
    text, source = raw.get("text"), raw.get("from")
    if kind == "message" and isinstance(text, str) and len(text) <= _MAX_TEXT:
        request["words"] = {"text": text, "border": _BORDERS.get(str(raw.get("border")), "")}
    request["from"] = source if isinstance(source, str) and len(source) <= MAX_IDEA and source.isprintable() else ""
    return request


def by_itself(kind: str, name: str, on: bool, due: float | None, now: float) -> tuple[str, str]:
    """What the automation ``name`` does with a saved idea: before it may use the idea, and after."""
    if not on:
        after = f"It waits: {name} is off in Automations."
    elif due is None or due <= now:
        after = f"This idea is one of those AI picks from for its next {kind}."
    else:
        at, here = (datetime.fromtimestamp(seconds, HOME_ZONE) for seconds in (due, now))
        days = (at.date() - here.date()).days
        day = "" if not days else "tomorrow " if days == 1 else f"{at:%A} "
        after = f"The next {kind} of AI comes {day}at {at:%-I:%M %p}. This idea is one of those it picks from."
    return f"AI can also put a new {kind} like this on the board now and then.", after


def same(idea: str) -> str:
    """One idea however it is typed, as the AI apps compare them."""
    return " ".join(idea.lower().split())


@lru_cache
def _left_out(kind: str, count: int) -> None:
    """Said once and not with each reading, which an open popup asks for every few seconds."""
    log.warning("board: %d saved ideas for a %s cannot be shown and are left out", count, kind)


def _kept(ideas: list[Any]) -> dict[str, bool]:
    """The saved ideas and whether AI uses each by itself. One that the app would not save today is left out, and so is a second one like it."""
    kept, seen = {}, set()
    for idea in ideas:
        text = idea.get("text") if isinstance(idea, dict) else None
        text = " ".join(text.split()) if isinstance(text, str) else ""
        if 0 < len(text) <= MAX_IDEA and text.isprintable() and same(text) not in seen:
            seen.add(same(text))
            kept[text] = idea.get("by_itself") is True
    return kept


def studio(raw: object, cells: Callable[[object], str | None]) -> dict[str, Any] | None:
    """The AI desk for the screen: what was asked for lately and the saved ideas, by kind. None when there is no desk."""
    if not isinstance(raw, Mapping):
        return None
    desk = {}
    for kind in KINDS:
        part = raw.get(kind)
        part = part if isinstance(part, dict) else {}
        requests, ideas = part.get("requests"), part.get("ideas")
        ideas = ideas if isinstance(ideas, list) else []
        kept = _kept(ideas)
        if len(kept) < len(ideas):
            _left_out(kind, len(ideas) - len(kept))
        desk[kind] = {
            "asked": [made for request in (requests if isinstance(requests, list) else []) if (made := _made(kind, request, cells))],
            "kept": kept,
            # Nothing more can be asked for until midnight. AppDaemon counts anew then.
            **({"out": DONE} if part.get("left") == 0 else {}),
        }
    return desk

