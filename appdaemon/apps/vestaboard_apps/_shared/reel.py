"""A reel: more pictures of one frame, each at its own second. Pure Python, no AppDaemon.

An automation pushes one frame, and with it what the board shows next and when. The controller plays it by itself, so
a picture a second needs no event a second. A picture travels as the cells that differ from the one before.

A look is how the flaps get to a picture: one of the board's own transitions, with its parameters.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

#: The transitions of the Vestaboard local API.
STRATEGIES = ("column", "reverse-column", "edges-to-center", "row", "diagonal", "random")
#: More pictures than this are refused: a reel is for minutes, not for a day.
MAX_SHOTS = 200


@dataclass(frozen=True)
class Shot:
    """One picture: from the Unix time *at*, these cells, reached with this look (None = all flaps at once)."""

    at: float
    grid: list[list[int]]
    look: Optional[dict[str, Any]] = None


def clean_look(look: Any) -> Optional[dict[str, Any]]:
    """The look as the board takes it, or None when it is not one."""
    if not isinstance(look, dict) or look.get("strategy") not in STRATEGIES:
        return None
    clean: dict[str, Any] = {"strategy": look["strategy"]}
    for key in ("step_interval_ms", "step_size"):
        value = look.get(key)
        if isinstance(value, (int, float)) and value > 0:
            clean[key] = int(value)
    return clean


def pack(grid: list[list[int]], shots: list[Shot]) -> list[list[Any]]:
    """The shots that follow *grid*, each as ``[at, [[cell, code], ...], look]``."""
    packed, before = [], [code for row in grid for code in row]
    for shot in shots:
        cells = [code for row in shot.grid for code in row]
        packed.append([round(shot.at, 3), [[i, new] for i, (old, new) in enumerate(zip(before, cells)) if old != new], shot.look])
        before = cells
    return packed


def unpack(grid: list[list[int]], packed: Any) -> list[Shot]:
    """The other way round. Raises ValueError, TypeError or IndexError when it is not a reel."""
    if len(packed) > MAX_SHOTS:
        raise ValueError(f"{len(packed)} pictures, at most {MAX_SHOTS}")
    shots: list[Shot] = []
    width, cells = len(grid[0]), [code for row in grid for code in row]
    for at, changes, look in packed:
        cells = list(cells)
        for index, code in changes:
            if not 0 <= index < len(cells) or not 0 <= code <= 71:
                raise ValueError(f"no such cell or code: {index}, {code}")
            cells[index] = int(code)
        if shots and at < shots[-1].at:
            raise ValueError("the pictures are not in the order of time")
        shots.append(Shot(float(at), [cells[i:i + width] for i in range(0, len(cells), width)], clean_look(look)))
    return shots
