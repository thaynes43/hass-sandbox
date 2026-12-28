"""The board itself: 6 rows of 22 flaps, and how words and pictures get on it."""

from __future__ import annotations

import unicodedata
from collections.abc import Sequence
from functools import lru_cache

ROWS, COLUMNS = 6, 22

Cells = tuple[tuple[int, ...], ...]

EMPTY: Cells = ((0,) * COLUMNS,) * ROWS

#: What a flap can show. The gaps are flaps that do not exist.
SIGNS = {
    " ": 0,
    **{letter: number for number, letter in enumerate("ABCDEFGHIJKLMNOPQRSTUVWXYZ1234567890!@#$()", 1)},
    "-": 44, "+": 46, "&": 47, "=": 48, ";": 49, ":": 50, "'": 52, '"': 53, "%": 54, ",": 55, ".": 56, "/": 59, "?": 60, "°": 62,
}  # fmt: skip
#: Colours, as they are written in a picture: red, orange, yellow, green, blue, violet, white, black.
COLOURS = {letter: number for number, letter in enumerate("roygbvwk", 63)}
_SIGN = {number: sign for sign, number in {**SIGNS, **COLOURS}.items()}
_THERE = _SIGN.keys()


#: Letters that do not fall apart into one of ours and an accent.
_LETTERS = str.maketrans({"Ø": "O", "Ł": "L", "Đ": "D", "Ð": "D", "Þ": "TH", "Æ": "AE", "Œ": "OE", "Ħ": "H", "Ŋ": "N"})


class DoesNotFit(ValueError):
    """The words are too many for the board. Nothing is cut off in silence."""


class NoFlap(ValueError):
    """The board has no flap for a sign. *args* are those signs."""


def cells(rows: Sequence[Sequence[int]]) -> Cells:
    """Six rows of 22 flaps, or an error."""
    made = tuple(tuple(row) for row in rows)
    if len(made) != ROWS or any(len(row) != COLUMNS for row in made):
        raise ValueError("the board has 6 rows of 22 flaps")
    if missing := {flap for row in made for flap in row} - _THERE:
        raise ValueError(f"there is no such flap: {sorted(missing)}")
    return made


def read(cells: Cells) -> list[str]:
    """The rows as one would write them. Small letters are colours."""
    return ["".join(_SIGN[flap] for flap in row) for row in cells]


# A look ahead asks this for the same titles at each minute of some hours.
@lru_cache(2000)
def plain(text: str) -> str:
    """Words from outside with signs that have a flap: É becomes E, and what the board cannot show is left out. A number stays the number
    that it was: 1½ becomes 1 1/2 and not 11/2."""
    text = _straight(text).translate(_LETTERS)
    text = "".join(f" {sign}" if unicodedata.category(sign) == "No" and before.isdecimal() else sign for before, sign in zip(" " + text, text, strict=False))
    text = unicodedata.normalize("NFKD", text).replace("\u2044", "/")
    known = (sign if sign in SIGNS or sign == "\n" else "" if unicodedata.combining(sign) else " " for sign in text)
    return "\n".join(" ".join(line.split()) for line in "".join(known).split("\n"))


def picture(rows: Sequence[str]) -> Cells:
    """A picture or a table: small letters are colours, all else is written as it is, a dot is empty."""
    return cells([_flaps(row.replace(".", " ")) for row in rows])


def sheet(lines: Sequence[str]) -> Cells:
    """Six lines, each in the middle. Small letters are colours, all else is written as it is, and a dot is a full stop."""
    return cells([_flaps(line.center(COLUMNS)) for line in lines])


def table(lines: Sequence[str]) -> Cells:
    """Up to six lines of words, from the left and from the top."""
    if len(lines) > ROWS or any(len(line) > COLUMNS for line in lines):
        raise DoesNotFit("\n".join(lines))
    return cells([[SIGNS[sign] for sign in _straight(line).ljust(COLUMNS)] for line in [*lines, *[""] * (ROWS - len(lines))]])


def words(text: str, frame: str = "") -> Cells:
    """Words in the middle of the board, in lines of about the same length. *frame* is a colour for the edge.

    A new line in the text is a new line on the board. A sign without a flap is an error and is not left out.
    """
    edge = 1 if frame else 0
    rows, columns = ROWS - 2 * edge, COLUMNS - 2 * edge
    text = _straight(text)
    if missing := {sign for sign in text if sign != "\n"} - SIGNS.keys():
        raise NoFlap("".join(sorted(missing)))
    lines = wrap(text, columns)
    if len(lines) > rows:
        raise DoesNotFit(text)
    above = edge + (rows - len(lines)) // 2
    grid = [[COLOURS[frame] if frame and (row in (0, ROWS - 1) or column in (0, COLUMNS - 1)) else 0 for column in range(COLUMNS)] for row in range(ROWS)]
    for row, line in enumerate(lines, above):
        left = edge + (columns - len(line)) // 2
        grid[row][left : left + len(line)] = [SIGNS[sign] for sign in line]
    return cells(grid)


def _flaps(line: str) -> list[int]:
    if missing := {*line} - COLOURS.keys() - SIGNS.keys():
        raise ValueError(f"there is no flap for {''.join(sorted(missing))}")
    return [COLOURS[sign] if sign in COLOURS else SIGNS[sign] for sign in line]


def _straight(text: str) -> str:
    return text.upper().translate(str.maketrans("’‘“”–—", "''\"\"--"))


def wrap(text: str, columns: int = COLUMNS) -> list[str]:
    """As few lines as possible, broken between words, and those of about the same length."""
    return [line for part in text.split("\n") for line in _even(part.split(), columns)]


def _even(words: list[str], columns: int) -> tuple[str, ...]:
    #: For the words from each place on: how many lines, how uneven they are, and the lines.
    best: list[tuple[int, int, tuple[str, ...]]] = [(0, 0, ())]
    for first in reversed(range(len(words))):
        starts = [(" ".join(words[first:end]), best[end - len(words) - 1]) for end in range(first + 1, len(words) + 1)]
        fitting = [(1 + count, len(line) ** 2 + uneven, (line, *lines)) for line, (count, uneven, lines) in starts if len(line) <= columns]
        if not fitting:
            raise DoesNotFit(words[first])
        best.insert(0, min(fitting))
    return best[0][2] or ("",)
