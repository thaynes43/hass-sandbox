"""The moving part of the New Year countdown: fireworks that change, transitions, and the last minute.

Pure Python, no AppDaemon. ``scenes.py`` has the pictures that stand still, this module the films: a picture and the
ones that follow it, each at its own second. The controller plays them (``_shared/reel.py``).

* Until five minutes before midnight each step has its own firework. Every minute it changes its shape and its
  colors. When a step of five minutes comes, the whole board turns to color and then opens on the new time.
* The board shows one picture in about 15 seconds, however many it says yes to. So nothing can send it 60, 59, 58. But
  one picture may take its time: the board turns it column by column, at the pace it is told. The last minute is three
  such sweeps. A picture has a number in each column, and every second the next column turns: its number becomes
  color, and below it a later number comes up. The first number that is left is the time that is left. The last sweep
  draws the year in gold.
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

#: The pictures of the last minute by the number of sweeps: the seconds left when the board begins to turn to it, and
#: the picture. Each picture after the first is a sweep, 22 columns in 22 seconds, and the next begins when it is done.
#: One sweep alone is the way out should the board not take them one after the other.
ROLLS = {3: ((84, 0), (64, 1), (42, 2), (20, 3)), 1: ((44, 2), (20, 3))}
#: Every second the next column. The board keeps that time by itself.
_SWEEP = _look("column", 1000)
#: The number in column 0 of the pictures 0, 1 and 2. A number stands upright in its column, in two rows of its own.
_FIRST = (65, 43, 21)
_TRAIL = "ROYGBV"


def _numbers(part: int, year: int) -> Grid:
    """Picture *part*: the numbers that are left, first to last, color where numbers were, dark where more will come.
    The picture after the last number is the year in gold."""
    if part == len(_FIRST):
        return _tall(year, "YYYY")
    grid = _board(["".join(_TRAIL[(col // 2 + row) % 6] for col in range(COLS)) if row < 2 * part else "." * COLS
                   for row in range(ROWS)])
    for col in range(COLS):
        number = _FIRST[part] - col
        if 1 <= number <= 60:
            for row, char in enumerate(f"{number:2d}"):
                grid[2 * part + row][col] = CHAR_TO_CODE[char] if char != " " else 0
    if part == 0:
        scenes._write(grid, 4, "THE LAST MINUTE", 0, COLS)
        scenes._write(grid, 5, f"OF {year - 1}", 0, COLS)
    return grid


def roll_film(part: int, year: int, sweeps: int = 3, since_s: float = 0) -> Film:
    """Picture *part* of the last minute, *since_s* after the board began with it. Who comes late to a sweep gets its
    last picture at once, from which the next sweep starts. Only the last sweep is joined where it is, and stands still
    there: the year must not come early."""
    if part == ROLLS[sweeps][0][1] or 0 < since_s and part < len(_FIRST):
        return Film(_numbers(part, year), _look("column", 90))
    if since_s <= 0:
        return Film(_numbers(part, year), _SWEEP)
    over = math.floor(since_s) + 1
    return Film([new[:over] + old[over:] for new, old in zip(_numbers(part, year), _numbers(part - 1, year))])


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
