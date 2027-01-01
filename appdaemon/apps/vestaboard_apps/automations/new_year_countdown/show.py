"""The moving part of the New Year countdown: fireworks that change, transitions, and the last minute.

Pure Python, no AppDaemon. ``scenes.py`` has the pictures that stand still, this module the films: a picture and the
ones that follow it, each at its own second. The controller plays them (``_shared/reel.py``).

* Until five minutes before midnight each step has its own firework. Every minute it changes its shape and its
  colors. When a step of five minutes comes, the whole board turns to color and then opens on the new time.
* The board shows one picture in about 15 seconds, however many it says yes to. So nothing can send it 60, 59, 58. But
  it turns one picture as slowly as it is told, column by column. The last minute is 60 and 45 in tall digits, then
  GET READY above ``10 9 8 7 6 5 4 3 2 1``. The last picture wipes that line away, a number a second, and draws the
  year in gold above it. Each picture can be read by itself.
"""

from __future__ import annotations

import math
from typing import Any, NamedTuple, Optional

from providers.vestaboard.character_encoding import CHAR_TO_CODE, COLS, ROWS, tiles_to_grid
from vestaboard_apps._shared.reel import Shot
from vestaboard_apps.automations.new_year_countdown import scenes

Grid = list[list[int]]
Look = Optional[dict[str, Any]]


class Film(NamedTuple):
    grid: Grid
    look: Look = None
    reel: tuple[Shot, ...] = ()

    def at(self, now: float) -> "Film":
        """What is left of it at *now*."""
        due = [shot for shot in self.reel if shot.at <= now]
        return Film(due[-1].grid, None, self.reel[len(due):]) if due else self


# ---------------------------------------------------------------------------
# Transitions
# ---------------------------------------------------------------------------


def _look(strategy: str, interval_ms: int, size: int = 1) -> dict[str, Any]:
    return {"strategy": strategy, "step_interval_ms": interval_ms, "step_size": size}


#: To a new picture. Each takes about two seconds until its last flap starts.
_OPENINGS = (
    _look("edges-to-center", 180), _look("column", 90), _look("diagonal", 80), _look("reverse-column", 90),
    _look("row", 350), _look("random", 100, 7),
)
#: The firework alone changes: a sparkle.
_SPARKLE = _look("random", 120, 6)

# ---------------------------------------------------------------------------
# Fireworks
# ---------------------------------------------------------------------------

# Nine columns wide. The letters are places in a palette: a the heart, b around it, c outside, d the tips.
_SHAPES: tuple[tuple[str, ...], ...] = (
    ("d...d...d", "..c.b.c..", "dcbbabbcd", "..c.b.c..", "d...d...d", "....b...."),  # a burst
    ("..ddddd..", ".d..c..d.", "d..bab..d", ".d..c..d.", "..ddddd..", "....b...."),  # a ring
    ("....a....", "..cbabc..", ".cb.b.bc.", "cb..c..bc", "c..d.d..c", "d..d.d..d"),  # a willow
    ("d.c.d....", ".bab.....", "c.a.c.c.d", ".bab..bab", "d.c.dcbab", "..b...c.d"),  # two at once
    ("....d....", "..d.c.d..", ".dcbabcd.", "d.cbabc.d", "..d.c.d..", ".b..d..b."),  # a star
    ("d.c.d.c.d", ".b.c.b.c.", "c.b.a.b.c", ".c.b.c.b.", "d.c.d.c.d", "....b...."),  # crackle
    ("....a....", "...bab...", "..cbabc..", "....c....", "..d.c.d..", ".d..d..d."),  # a rocket
    ("dcd.b.dcd", "cd.cbc.dc", "b.cbabc.b", "cd.cbc.dc", "dcd.b.dcd", ".b..b..b."),  # a crown
)
# Five columns wide, one on each side of the words.
_SMALL: tuple[tuple[str, ...], ...] = (
    ("d.c.d", ".bab.", "cbabc", ".bab.", "d.c.d", "..b.."),
    ("..d..", ".cbc.", "dbabd", ".cbc.", "..d..", ".b.b."),
    ("d...d", "c.b.c", ".bab.", "c.b.c", "d...d", "..c.."),
)
#: heart, inner, outer, tips
_PALETTES = ("WYOR", "WYBV", "YRVB", "WGBY", "RWBR", "YGWO", "WVRY", "OYGB", "WBVR", "YORW", "WRYG")


def _paint(lines: tuple[str, ...], palette: str) -> list[str]:
    return ["".join(palette["abcd".index(cell)] if cell != "." else "." for cell in line) for line in lines]


def _fire(art: int, shapes: tuple[tuple[str, ...], ...]) -> list[str]:
    return _paint(shapes[art * 5 % len(shapes)], _PALETTES[art * 4 % len(_PALETTES)])


def _board(rows: list[str]) -> Grid:
    return tiles_to_grid(rows)


def countdown(left_s: int, art: Optional[int] = None) -> Grid:
    """The time that is left beside a firework. *art* picks the firework: another one every minute. The words stand
    left, right or in the middle, for five minutes at a time."""
    minutes = math.ceil(left_s / 60)
    if art is None:
        art = minutes if left_s > 300 else 1000 + left_s // 30
    place = math.ceil(minutes / 5) % 3
    if place == 2:
        fire = _fire(art, _SMALL)
        rows, text_at = [line + "." * 12 + line[::-1] for line in fire], 5
    elif place == 1:
        rows, text_at = ["." * 13 + line for line in _fire(art, _SHAPES)], 0
    else:
        rows, text_at = [line + "." * 13 for line in _fire(art, _SHAPES)], scenes.TEXT_AT
    grid = _board(rows)
    scenes._write(grid, 0, "COUNTDOWN", text_at)
    scenes._write(grid, 1, "TO NEW YEAR", text_at)
    for offset, text in enumerate(scenes.left_lines(left_s)):
        scenes._write(grid, 3 + offset, text.ljust(10) if left_s > 300 else text, text_at)
    return grid


# ---------------------------------------------------------------------------
# The wipe of every five minutes
# ---------------------------------------------------------------------------

#: From the wipe to the new picture. The board would not take it sooner.
WIPE_S = 18
_STRIPES = ("ROYGBV", "WBVBW", "RWB", "YOROY", "BGYGB", "VRVW")


def wipe(number: int) -> Grid:
    """The whole board in color, each time in another pattern."""
    colors = _STRIPES[number % len(_STRIPES)]

    def band(row: int, col: int) -> int:
        kind = number % 5
        if kind == 0:
            return col // 2  # upright
        if kind == 1:
            return (col + 2 * row) // 3  # aslant
        if kind == 2:
            return min(row, ROWS - 1 - row, col // 2, (COLS - 1 - col) // 2)  # frames
        if kind == 3:
            return abs(2 * col - COLS + 1) // 4 + abs(2 * row - ROWS + 1) // 2  # a diamond
        return row  # level
    return _board(["".join(colors[band(row, col) % len(colors)] for col in range(COLS)) for row in range(ROWS)])


def sparkles(left_s: int, write_at: float, until: float) -> tuple[Shot, ...]:
    """Another firework every minute beside the same words, until the next step."""
    if left_s <= 300:
        return ()
    count = max(0, math.ceil((until - 20 - write_at) / 60) - 1)
    return tuple(Shot(write_at + 60 * n, countdown(left_s, math.ceil(left_s / 60) - n), _SPARKLE) for n in range(1, count + 1))


def count_film(left_s: int, write_at: float, until: float) -> Film:
    """A step of the countdown, written at *write_at*. *until* is the write of the next one."""
    if left_s <= 300:
        return Film(countdown(left_s))  # to the second: all flaps at once
    minutes = math.ceil(left_s / 60)
    opening = _OPENINGS[(minutes // 5 if minutes % 5 == 0 else minutes) % len(_OPENINGS)]
    if minutes % 5:
        return Film(countdown(left_s), opening)
    number = minutes // 5
    opens = Shot(write_at + WIPE_S, countdown(left_s), opening)
    return Film(wipe(number), _OPENINGS[(number + 1) % len(_OPENINGS)], (opens, *sparkles(left_s, write_at, until)))


# ---------------------------------------------------------------------------
# The last minute
# ---------------------------------------------------------------------------

#: The pictures of the last minute: 60 and 45 in tall digits, GET READY above the last ten numbers, and the sweep.
SIXTY, FORTY_FIVE, READY, SWEEP = range(4)
#: The seconds left when the board begins to sweep. A column takes half a second, a number two columns: 9 is the first
#: number when 9 seconds are left, and the last one goes at midnight.
SWEEP_AT = 9.5
_SWEEP = _look("column", 500)
_LAST_TEN = "10 9 8 7 6 5 4 3 2 1"


def _tall_seconds(seconds: int, colors: str) -> Grid:
    """Two tall digits, and nothing beside them but a band of color at each edge."""
    digits = [scenes._DIGITS[digit] for digit in str(seconds)]
    lines = [".".join(digit[row] for digit in digits).replace("X", colors[0]) for row in range(ROWS - 1)]
    grid = _board([(colors[1] * 3 + "...." + line).ljust(COLS - 3, ".") + colors[1] * 3 for line in lines] + ["." * COLS])
    scenes._write(grid, ROWS - 1, "SECONDS", 0, COLS)
    return grid


def last_minute(part: int, year: int) -> Grid:
    """Picture *part* of the last minute, as it stands when its last flap has turned."""
    if part == SIXTY:
        return _tall_seconds(60, "YB")
    if part == FORTY_FIVE:
        return _tall_seconds(45, "YR")
    if part == SWEEP:
        return _tall(year, "YYYY")
    stripe = ("ROYGBV" * 4)[:COLS]
    grid = _board([stripe, "." * COLS, "." * COLS, "." * COLS, stripe[::-1], "." * COLS])
    scenes._write(grid, 2, "GET READY", 0, COLS)
    for col, char in enumerate(_LAST_TEN):
        grid[ROWS - 1][col] = CHAR_TO_CODE[char] if char != " " else 0
    return grid


def roll_film(part: int, year: int, since_s: float = 0) -> Film:
    """Picture *part* of the last minute, *since_s* after the board began with it: who comes late to the sweep joins it
    where it is, and it stands still there."""
    if part != SWEEP:
        return Film(last_minute(part, year))
    if since_s <= 0:
        return Film(last_minute(part, year), _SWEEP)
    over = math.floor(2 * since_s) + 1
    return Film([new[:over] + old[over:] for new, old in zip(last_minute(SWEEP, year), last_minute(READY, year))])


def _year_cells(year: int) -> dict[tuple[int, int], int]:
    """The cells of the tall year in rows 0 to 4, each with the number of its digit."""
    return {(row, 1 + 5 * place + col): place for place, digit in enumerate(str(year))
            for row, line in enumerate(scenes._DIGITS[digit]) for col, cell in enumerate(line) if cell == "X"}


def _tall(year: int, colors: str) -> Grid:
    digits = _year_cells(year)
    return _board(["".join(colors[digits[row, col]] if (row, col) in digits else "." for col in range(COLS))
                   for row in range(ROWS - 1)] + ["." * COLS])


def midnight(year: int, colors: str = "YYYY") -> Grid:
    """The year as the sweep has drawn it, and HAPPY NEW YEAR below."""
    grid = _tall(year, colors)
    scenes._write(grid, ROWS - 1, "HAPPY NEW YEAR", 0, COLS)
    return grid


# ---------------------------------------------------------------------------
# After midnight
# ---------------------------------------------------------------------------

#: So often a new scene in the first minutes, and later.
PARTY_S, LATER_S = 20, 60


def party(number: int, year: int) -> Grid:
    """Scene *number* after midnight: the tall year in other colors, then the wish between two fireworks."""
    if number % 2 == 0:
        return midnight(year, ("ROYW", "BVRY", "WROY", "GYOR", "VBGY")[number // 2 % 5])
    fire = _fire(number, _SMALL)
    grid = _board([line + "." * 12 + line[::-1] for line in fire])
    scenes._write(grid, 1, "HAPPY", 0, COLS)
    scenes._write(grid, 2, "NEW YEAR", 0, COLS)
    scenes._write(grid, 4, f"{year}", 0, COLS)
    return grid


def party_film(number: int, year: int, write_at: float, until: float) -> Film:
    """The scenes from *write_at* until the next step. *number* 0 is the first after midnight."""
    every, first = (PARTY_S, 0) if number == 0 else (LATER_S, 20 + 5 * number)
    count = max(1, math.ceil((until - every / 2 - write_at) / every))
    shots = [Shot(write_at + every * n, party(first + n, year), _OPENINGS[(first + n) % len(_OPENINGS)]) for n in range(count)]
    return Film(shots[0].grid, shots[0].look, tuple(shots[1:]))
