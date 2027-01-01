"""The moving part of the New Year countdown: fireworks that change, transitions, and the rolling last minute.

Pure Python, no AppDaemon. ``scenes.py`` has the pictures that stand still, this module the films: a picture and the
ones that follow it, each at its own second. The controller plays them (``_shared/reel.py``).

* Until five minutes before midnight each step has its own firework. Every minute it changes its shape and its
  colors. When a step of five minutes comes, the whole board turns to color and then opens on the new time.
* The last minute rolls over the board: each second one number lands beside the one before, ten in a row, and what it
  leaves behind turns to color. The colors draw the new year. The last ten stand in
  a line at the bottom, and each second the first of them becomes an exclamation mark.
* A flap only turns forward and a digit needs seconds to come round, so no place could count 60, 59, 58. Here every
  number has a place of its own, and its flaps start ``lead_s`` before it is due.
* At midnight red and orange turn to gold and the rest goes dark. That is a few flaps, so it is there at once.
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

#: From the wipe to the new picture: the flaps have come round and the colors stand for a moment.
WIPE_S = 9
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

#: The roll is announced so long before midnight. The words have settled and can be read before the first number.
ROLL_S = 78
#: And once more, between two numbers, in case the first push got lost.
ROLL_AGAIN_S = 61.5
#: A number keeps its place so long after it has landed. Then its flaps turn to color.
_STAYS_S = 1
#: The last ten stand in a line by now. They start long before, because nothing else may turn beside them.
_LINE_S = 17
#: What is a few flaps away starts so long before its second: midnight, and each of the last ten.
REVEAL_S = 0.4
#: The gold year stands alone for so long, then the wish turns in.
WISH_S = 4
#: Behind the numbers. From green, blue or violet it is a few flaps to dark.
_NIGHT_SKY = "GBV"
#: The year in the colors. From red or orange it is a flap or two to gold.
_YEAR_COLORS = "ROOR"


def _year_cells(year: int) -> dict[tuple[int, int], int]:
    """The cells of the tall year in rows 0 to 4, each with the number of its digit."""
    return {(row, 1 + 5 * place + col): place for place, digit in enumerate(str(year))
            for row, line in enumerate(scenes._DIGITS[digit]) for col, cell in enumerate(line) if cell == "X"}


def _trail(year: int) -> Grid:
    digits = _year_cells(year)
    return _board(["".join(_YEAR_COLORS[digits[row, col]] if (row, col) in digits else _NIGHT_SKY[(col + 2 * row) // 3 % 3]
                           for col in range(COLS)) for row in range(ROWS - 1)] + ["." * COLS])


def _place(number: int) -> tuple[int, int]:
    """Where a number from 60 to 11 lands: its row and first column."""
    row, nth = divmod(60 - number, 10)
    return row, 1 + 2 * nth


def _last_ten(grid: Grid, left: int) -> None:
    """10 9 8 7 6 5 4 3 2 1 in the bottom row. Those that are over are exclamation marks, so the first number that is
    left is the time that is left. From a digit it is at most ten flaps to the mark."""
    text = " ".join(str(number) if number <= left else "!" * len(str(number)) for number in range(10, 0, -1))
    scenes._write(grid, ROWS - 1, text, 0, COLS)


def _announce(year: int) -> Grid:
    rows = ["." * COLS for _ in range(ROWS)]
    rows[1] = rows[4] = ("ROYGBV" * 4)[:COLS]
    grid = _board(rows)
    scenes._write(grid, 2, "THE LAST MINUTE", 0, COLS)
    scenes._write(grid, 3, f"OF {year - 1}", 0, COLS)
    return grid


def rolling(left_s: float, year: int, lead_s: float) -> Grid:
    """What the flaps turn to *left_s* before midnight: the numbers that are on their way or just landed, behind them
    the colors, before them the dark (first the announcement, until the numbers come near), and below the last ten."""
    grid = _announce(year) if left_s - lead_s > 58 else _board(["." * COLS for _ in range(ROWS)])
    trail = _trail(year)
    for number in range(60, 10, -1):
        if number < left_s - lead_s:
            break  # not yet
        row, col = _place(number)
        if number < left_s + _STAYS_S:
            for offset, char in enumerate(str(number)):
                grid[row][col + offset] = CHAR_TO_CODE[char]
        else:
            first, last = 0 if col == 1 else col, COLS if col == 19 else col + 2
            grid[row][first:last] = trail[row][first:last]
    if left_s <= _LINE_S:
        _last_ten(grid, math.floor(left_s))
    return grid


def midnight(year: int, colors: str = "YYYY", wish: bool = True) -> Grid:
    """The year in gold where the colors drew it. Below it HAPPY NEW YEAR, or first what the last ten have become."""
    digits = _year_cells(year)
    grid = _board(["".join(colors[digits[row, col]] if (row, col) in digits else "." for col in range(COLS))
                   for row in range(ROWS - 1)] + ["." * COLS])
    if wish:
        scenes._write(grid, ROWS - 1, "HAPPY NEW YEAR", 0, COLS)
    else:
        _last_ten(grid, 0)
    return grid


def midnight_film(midnight_at: float, year: int) -> Film:
    return Film(midnight(year, wish=False), None, (Shot(midnight_at + WISH_S, midnight(year), _look("edges-to-center", 100)),))


def roll_film(midnight_at: float, year: int, lead_s: float) -> Film:
    """The announcement, a number every second from 60 to 1, and midnight."""
    starts = [number + lead_s for number in range(60, 10, -1)]  # a number starts, and another becomes color
    after = [left for left in (starts[-1] - n for n in range(1, 11)) if left > 10 + REVEAL_S]  # the last ones become color
    strikes = [left + REVEAL_S for left in range(9, 0, -1)]
    rolls = [left for left in starts + after if left > strikes[0] + 0.5]
    reel = [Shot(midnight_at - left, rolling(left if left >= 10 else math.floor(left), year, lead_s))
            for left in rolls + strikes]
    return Film(_announce(year), _look("edges-to-center", 100), (*reel, Shot(midnight_at - REVEAL_S, midnight(year, wish=False))))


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
