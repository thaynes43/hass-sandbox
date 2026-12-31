"""What the New Year countdown draws. Pure Python, no AppDaemon.

A countdown frame is a firework on the left and the time that is left on the right. The firework grows at a few
moments of the evening and stands still in between, so a step turns only the flaps of the numbers. The last minute
burns down a fuse of color tiles, and a color goes dark in a few flaps. Midnight has the whole board: the new year in
digits as tall as the board.

A flap is 1.7 times as tall as it is wide, so a burst that is two columns wide for every row it is tall looks round.
"""

from __future__ import annotations

import math

from providers.vestaboard.character_encoding import CHAR_TO_CODE, COLS, ROWS, tiles_to_grid

#: The firework has the first columns, the words the columns after the gap.
FIRE_COLS = 9
TEXT_AT = FIRE_COLS + 1
TEXT_COLS = COLS - TEXT_AT  # 12

# Each firework is drawn in the first nine columns: ". dark, R red, O orange, Y yellow, B blue, V violet, W white".
# The bottom row is the trail of the shell that went up, or falling sparks.
_FIREWORKS: dict[str, tuple[str, ...]] = {
    "burst": (
        "W...W...W",
        "..O.Y.O..",
        "WOYYWYYOW",
        "..O.Y.O..",
        "W...W...W",
        "....O....",
    ),
    "fuller": (
        "Y.W.Y.W.Y",
        ".O.OYO.O.",
        "WOYYWYYOW",
        ".O.OYO.O.",
        "Y.W.Y.W.Y",
        "....O....",
    ),
    "colored": (
        "R.W.Y.W.B",
        ".O.OYO.O.",
        "VOYYWYYOV",
        ".O.OYO.O.",
        "B.W.Y.W.R",
        "....O....",
    ),
    "big": (
        "R.W.Y.W.B",
        "WO.OYO.OW",
        "VOYYWYYOV",
        "WO.OYO.OW",
        "B.W.Y.W.R",
        ".Y..O..Y.",
    ),
    "finale": (
        "RYW.Y.WYB",
        "WO.OYO.OW",
        "VOYYWYYOV",
        "WO.OYO.OW",
        "BYW.Y.WYR",
        ".V.YOY.B.",
    ),
}

#: The firework with so many seconds left or less: it is a full burst from the start, has more sparks at six hours,
#: colored tips at three, sparks between its rays at one hour, and is biggest in the last five minutes.
_GROWS: tuple[tuple[int, str], ...] = (
    (6 * 3600, "fuller"), (3 * 3600, "colored"), (3600, "big"), (300, "finale"),
)

# Digits as tall as the board below a row of words: four flaps wide and five rows tall.
_DIGITS: dict[str, tuple[str, ...]] = {
    "0": ("XXXX", "X..X", "X..X", "X..X", "XXXX"),
    "1": ("..X.", ".XX.", "..X.", "..X.", ".XXX"),
    "2": ("XXXX", "...X", "XXXX", "X...", "XXXX"),
    "3": ("XXXX", "...X", ".XXX", "...X", "XXXX"),
    "4": ("X..X", "X..X", "XXXX", "...X", "...X"),
    "5": ("XXXX", "X...", "XXXX", "...X", "XXXX"),
    "6": ("XXXX", "X...", "XXXX", "X..X", "XXXX"),
    "7": ("XXXX", "...X", "..X.", ".X..", ".X.."),
    "8": ("XXXX", "X..X", "XXXX", "X..X", "XXXX"),
    "9": ("XXXX", "X..X", "XXXX", "...X", "XXXX"),
}

# A small burst for each side of the words, mirrored on the right.
_SIDE_BURSTS: tuple[tuple[str, ...], ...] = (
    ("W.Y.W", ".OYO.", "YYWYY", ".OYO.", "W.Y.W", "..O.."),
    ("R.Y.B", ".WYW.", "YYWYY", ".WYW.", "V.Y.R", "..W.."),
)

#: The colors of the year's digits in the scenes after midnight, one letter for each digit.
_TALL_COLORS = ("YYYY", "ROYW", "BVRY", "WROY")


#: "59 MINUTES" is the longest line of hours or minutes.
_COUNT_WIDTH = 10


def _write(grid: list[list[int]], row: int, text: str, start: int = TEXT_AT, width: int = TEXT_COLS) -> None:
    """Put *text* in the middle of the columns from *start*. Every letter has to be on the board's wheel."""
    if len(text) > width:
        raise ValueError(f"{text!r} is wider than {width}")
    col = start + (width - len(text)) // 2
    for offset, char in enumerate(text):
        if char != " ":
            grid[row][col + offset] = CHAR_TO_CODE[char]


def _tiles(rows: list[list[str]]) -> list[list[int]]:
    return tiles_to_grid(["".join(row) for row in rows])


def _dark() -> list[list[str]]:
    return [["."] * COLS for _ in range(ROWS)]


# ---------------------------------------------------------------------------
# Before midnight
# ---------------------------------------------------------------------------


def stage(left_s: int) -> str:
    """The firework for *left_s* seconds to midnight."""
    name = "burst"
    for limit, bigger in _GROWS:
        if left_s <= limit:
            name = bigger
    return name


def _unit(count: int, word: str) -> str:
    """The number right-aligned in two columns, so that the word stands still when the number gets shorter."""
    return f"{count:>2} {word}" if count == 1 else f"{count:>2} {word}S"


def left_lines(left_s: int) -> tuple[str, ...]:
    """The words for *left_s* seconds. Minutes are counted up, so the last of them says 1 MINUTE and never 0."""
    if left_s > 300:
        hours, minutes = divmod(math.ceil(left_s / 60), 60)
        return tuple(text for text in (hours and _unit(hours, "HOUR"), minutes and _unit(minutes, "MINUTE")) if text)
    if left_s > 60:
        minutes, seconds = divmod(left_s, 60)
        return f"{minutes}:{seconds:02d}", "TO GO"
    return str(left_s), "SECOND" if left_s == 1 else "SECONDS"


def fuse(left_s: int) -> list[tuple[int, str]]:
    """The last minute burns a fuse along the bottom, one tile for every five seconds, with a spark at its end."""
    length = min(TEXT_COLS, max(1, math.ceil(left_s / 5)))
    return [(TEXT_AT + col, "W" if col == length - 1 else "O") for col in range(length)]


def countdown(left_s: int) -> list[list[int]]:
    """The frame for *left_s* whole seconds to midnight."""
    rows = _dark()
    for row, line in enumerate(_FIREWORKS[stage(left_s)]):
        rows[row][:FIRE_COLS] = line
    if left_s <= 60:
        for col, color in fuse(left_s):
            rows[ROWS - 1][col] = color
    grid = _tiles(rows)
    _write(grid, 0, "COUNTDOWN")
    _write(grid, 1, "TO NEW YEAR")
    for offset, text in enumerate(left_lines(left_s)):
        if left_s > 300:  # hours and minutes: the numbers in one column, the words beside them
            _write(grid, 3 + offset, text.ljust(_COUNT_WIDTH), TEXT_AT + 1, _COUNT_WIDTH)
        else:
            _write(grid, 3 + offset, text)
    return grid


# ---------------------------------------------------------------------------
# Midnight and after
# ---------------------------------------------------------------------------


def tall_year(year: int, colors: str) -> list[list[int]]:
    """HAPPY NEW YEAR above the year in digits of five rows, each digit in its own color."""
    rows = _dark()
    col = 1
    for digit, color in zip(str(year), colors):
        for row, line in enumerate(_DIGITS[digit]):
            for offset, cell in enumerate(line):
                if cell == "X":
                    rows[1 + row][col + offset] = color
        col += 5
    grid = _tiles(rows)
    _write(grid, 0, "HAPPY NEW YEAR", 0, COLS)
    return grid


def year_between_bursts(year: int, colors: int) -> list[list[int]]:
    """HAPPY / NEW YEAR / the year in the middle, a burst on each side."""
    rows = _dark()
    for row, line in enumerate(_SIDE_BURSTS[colors % len(_SIDE_BURSTS)]):
        rows[row][:5] = line
        rows[row][COLS - 5:] = line[::-1]
    grid = _tiles(rows)
    _write(grid, 1, "HAPPY", 0, COLS)
    _write(grid, 2, "NEW YEAR", 0, COLS)
    _write(grid, 4, str(year), 0, COLS)
    return grid


def midnight(year: int) -> list[list[int]]:
    """The first frame of the year, in gold."""
    return tall_year(year, _TALL_COLORS[0])


def cheers(year: int) -> list[list[int]]:
    """Twenty seconds later the same words in other colors. They also bring the midnight frame if that one got lost."""
    return tall_year(year, _TALL_COLORS[1])


def afterglow(number: int, year: int) -> list[list[int]]:
    """Scene *number* after midnight (1 at five past, 2 at ten past, ...). Each looks different from the one before."""
    if number % 2:
        return year_between_bursts(year, number // 2)
    return tall_year(year, _TALL_COLORS[(number // 2 + 1) % len(_TALL_COLORS)])
