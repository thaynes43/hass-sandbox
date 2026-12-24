"""The hand-made drawings in ``art_library.json``, and which of them a wish names.

Each entry has a ``name``, the picture as six ``rows`` of letters (see ``tiles_to_grid``),
other ``words`` for the same thing, and the ``months`` it belongs to when it has a season.
Pure Python, no AppDaemon.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Optional

from providers.vestaboard.character_encoding import tiles_to_grid

LIBRARY_PATH = Path(__file__).resolve().parents[1] / "automations" / "art_from_library" / "art_library.json"

# Words of a wish that say nothing about what to draw.
_FILLER = frozenset(
    "a an the my some please draw me us make paint show picture drawing image art pixel of for with "
    "i want would like to see can you could it is nice cute pretty little big cool".split()
)


def load_drawings(path: Path = LIBRARY_PATH) -> list[Any]:
    """Every drawing, with its grid as ``characters``. Raises when the file is no list."""
    with open(path, "r", encoding="utf-8") as fh:
        library = json.load(fh)
    if not isinstance(library, list):
        raise ValueError("Art library must be a list of frames")
    for entry in library:
        if isinstance(entry, dict) and "rows" in entry:
            entry["characters"] = tiles_to_grid(entry["rows"])
    return library


def in_season(drawings: list[Any], month: int) -> list[Any]:
    """Those for the whole year and for *month*, or all when that leaves none."""
    return [d for d in drawings if not isinstance(d, dict) or month in d.get("months", [month])] or drawings


def _plain(text: str) -> str:
    words = [w for w in re.sub(r"[^a-z0-9]+", " ", text.lower().replace("'", "")).split() if w not in _FILLER]
    if words and len(words[-1]) > 3 and words[-1].endswith("s") and not words[-1].endswith("ss"):
        words[-1] = words[-1][:-1]
    return " ".join(words)


def drawing_for(wish: str, drawings: list[Any]) -> Optional[dict]:
    """The drawing that is all of what the wish asks for: "a cat", but not "a cat on a boat"."""
    wanted = _plain(wish)
    if not wanted:
        return None
    for drawing in drawings:
        if any(_plain(name) == wanted for name in (drawing["name"], *drawing.get("words", []))):
            return drawing
    return None
