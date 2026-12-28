"""Board preview (OP1043 H12): the Vestaboard's current frame as 132 display cells.

``VestaboardConfigurationApp`` publishes ``sensor.vestaboard_configuration_status``
with state ``"ok"`` and ``current_frame``, a JSON string of 6 rows of 22 integer
codes. Each code maps exactly as the configuration card's ``CODE_TO_CHAR`` (code 0
is a space) and ``COLOR_MAP`` (codes 63..70 become the letters ``a``..``h``: red,
orange, yellow, green, blue, violet, white, black). Code 62, the degree sign of the
6 by 22 board, has no key on the card. The result is one 132-character string in
row-major order.

A code without a tile is an empty flap, as on the card. Anything else fails closed to
``None``: a non-string, an empty or oversized source, non-strict JSON (booleans,
floats, NaN, signed or padded numbers) or the wrong shape. With ``strict`` a code
without a tile does too, so nobody saves a frame back without a tile that they could
not see. A frame of all blanks is valid. The raw JSON is
never retained; the upstream caches only the derived string.
"""

from __future__ import annotations

import json
import re

ROWS = 6
COLUMNS = 22
CELLS = ROWS * COLUMNS
# Canonical json.dumps of a full frame is at most 538 characters; allow spacing.
MAX_SOURCE_LEN = 1024

_LETTERS = {code: chr(ord("A") + code - 1) for code in range(1, 27)}
_DIGITS = {code: str(code - 26) for code in range(27, 36)}
CODE_TO_CHAR: dict[int, str] = {
    0: " ",
    **_LETTERS,
    **_DIGITS,
    36: "0",
    37: "!", 38: "@", 39: "#", 40: "$", 41: "(", 42: ")", 44: "-",
    46: "+", 47: "&", 48: "=", 49: ";", 50: ":", 52: "'", 53: '"',
    54: "%", 55: ",", 56: ".", 59: "/", 60: "?", 62: "°",
}
# COLOR_MAP 63..70 (red, orange, yellow, green, blue, violet, white, black).
COLOR_TO_CHAR: dict[int, str] = {code: "abcdefgh"[code - 63] for code in range(63, 71)}
_CELL = {**CODE_TO_CHAR, **COLOR_TO_CHAR}
_CODE = {char: code for code, char in _CELL.items()}
_FRAME = re.compile(r"[ A-Z0-9!@#$()\-+&=;:'\"%,./?a-h°]{" + str(CELLS) + "}")


class _NotStrict(ValueError):
    pass


def _code(literal: str) -> int:
    # Only unsigned decimal literals of at most two digits can be a mapped code.
    if not (literal.isascii() and literal.isdigit() and len(literal) <= 2):
        raise _NotStrict
    return int(literal)


def _reject(_: str) -> object:
    raise _NotStrict


def board_frame(raw: object, *, strict: bool = False) -> str | None:
    """The published frame as 132 cells, or ``None`` when it is not exactly one."""
    if not isinstance(raw, str) or not raw.strip() or len(raw) > MAX_SOURCE_LEN or not raw.isascii():
        return None
    try:
        grid = json.loads(raw, parse_int=_code, parse_float=_reject, parse_constant=_reject)
    except (ValueError, RecursionError):
        return None
    if type(grid) is not list or len(grid) != ROWS:
        return None
    cells: list[str] = []
    for row in grid:
        if type(row) is not list or len(row) != COLUMNS:
            return None
        for code in row:
            if type(code) is not int or strict and code not in _CELL:
                return None
            cells.append(_CELL.get(code, " "))
    return "".join(cells)


def valid_frame(value: object) -> bool:
    """Whether ``value`` is already a derived 132-cell frame string."""
    return isinstance(value, str) and _FRAME.fullmatch(value) is not None


def cell_codes(frame: str) -> list[list[int]]:
    """The six rows of codes that a whole frame of cells was made from."""
    codes = [_CODE[cell] for cell in frame]
    return [codes[at:at + COLUMNS] for at in range(0, CELLS, COLUMNS)]
