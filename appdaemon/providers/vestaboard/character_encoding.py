"""Vestaboard character encoding utilities.

Maps characters to Vestaboard character codes and provides helpers to convert
text to the 6x22 integer grid that the Vestaboard local API expects.

Reference: https://docs.vestaboard.com/characters
"""

from __future__ import annotations

# Board dimensions
ROWS = 6
COLS = 22

# ---------------------------------------------------------------------------
# Character -> code mapping
# ---------------------------------------------------------------------------

# Letters A-Z: 1-26
_LETTERS: dict[str, int] = {chr(ord("A") + i): i + 1 for i in range(26)}

# Digits 1-9: 27-35, 0: 36
_DIGITS: dict[str, int] = {str(d): 26 + d for d in range(1, 10)}
_DIGITS["0"] = 36

# Punctuation
_PUNCT: dict[str, int] = {
    "!": 37,
    "@": 38,
    "#": 39,
    "$": 40,
    "(": 41,
    ")": 42,
    "-": 44,
    "+": 46,
    "&": 47,
    "=": 48,
    ";": 49,
    ":": 50,
    "'": 52,
    '"': 53,
    "%": 54,
    ",": 55,
    ".": 56,
    "/": 59,
    "?": 60,
    "°": 62,  # the 6x22 board only: a Vestaboard Note has a heart there
}

CHAR_TO_CODE: dict[str, int] = {**_LETTERS, **_DIGITS, **_PUNCT}

# Reverse mapping
CODE_TO_CHAR: dict[int, str] = {v: k for k, v in CHAR_TO_CODE.items()}

# ---------------------------------------------------------------------------
# Color codes
# ---------------------------------------------------------------------------

COLOR_CODES: dict[str, int] = {
    "red": 63,
    "orange": 64,
    "yellow": 65,
    "green": 66,
    "blue": 67,
    "violet": 68,
    "white": 69,
    "black": 70,
}

# ---------------------------------------------------------------------------
# Grid helpers
# ---------------------------------------------------------------------------


def blank_grid() -> list[list[int]]:
    """Return a 6x22 grid filled with zeros (blank/black cells)."""
    return [[0] * COLS for _ in range(ROWS)]


_COLOR_CODE_SET = set(COLOR_CODES.values())


def detect_border_color(grid: list[list[int]]) -> int | None:
    """Detect if a grid has a solid color border (rows 0/5 + cols 0/21).

    Returns the color code if a border is detected, None otherwise.
    A border is detected when row 0 is entirely a single color tile.
    """
    if not grid or len(grid) < ROWS:
        return None
    row0 = grid[0]
    if len(row0) != COLS:
        return None
    candidate = row0[0]
    if candidate not in _COLOR_CODE_SET:
        return None
    if all(cell == candidate for cell in row0):
        return candidate
    return None


def apply_border(grid: list[list[int]], color: int) -> list[list[int]]:
    """Apply a solid color border to a grid (rows 0/5 filled, cols 0/21 on rows 1-4)."""
    grid[0] = [color] * COLS
    grid[ROWS - 1] = [color] * COLS
    for r in range(1, ROWS - 1):
        grid[r][0] = color
        grid[r][COLS - 1] = color
    return grid


def encode_char(char: str) -> int:
    """Convert a single character to its Vestaboard code.

    Lowercase letters are uppercased before lookup.  Unsupported characters
    (including space) return 0 (blank cell).
    """
    return CHAR_TO_CODE.get(char.upper(), 0)


def encode_text(text: str) -> list[list[int]]:
    """Encode a string into a 6x22 grid character by character.

    Characters are placed left-to-right, top-to-bottom.  The grid is
    truncated to 6*22 = 132 characters.  Remaining cells are 0.
    """
    grid = blank_grid()
    for idx, ch in enumerate(text):
        if idx >= ROWS * COLS:
            break
        row, col = divmod(idx, COLS)
        grid[row][col] = encode_char(ch)
    return grid


# Reverse lookup for color codes → short labels for logging
_COLOR_CODE_LABELS: dict[int, str] = {
    63: "R",  # red
    64: "O",  # orange
    65: "Y",  # yellow
    66: "G",  # green
    67: "B",  # blue
    68: "V",  # violet
    69: "W",  # white
    70: "K",  # black
}


_TILE_CODES: dict[str, int] = {".": 0, **{label: code for code, label in _COLOR_CODE_LABELS.items()}}


def tiles_to_grid(rows: list[str]) -> list[list[int]]:
    """A picture written as six rows of 22 letters, as a grid.

    A letter is a color tile (``ROYGBVW``, ``K`` for black) and a dot is a blank flap.
    Raises ``ValueError`` naming the row when one has another length or letter.
    """
    if not isinstance(rows, list) or len(rows) != ROWS:
        raise ValueError(f"{len(rows) if isinstance(rows, list) else 0} rows instead of {ROWS}")
    for number, row in enumerate(rows, 1):
        if not isinstance(row, str) or len(row) != COLS or set(row) - set(_TILE_CODES):
            raise ValueError(f"row {number} is not {COLS} letters of {''.join(_TILE_CODES)}: {row!r}")
    return [[_TILE_CODES[letter] for letter in row] for row in rows]


def decode_grid(grid: list[list[int]]) -> str:
    """Convert a 6x22 grid back to a human-readable 6-line string.

    Code 0 is rendered as a space.  Color tile codes (63-70) are rendered
    as single-letter labels: R=red, O=orange, Y=yellow, G=green, B=blue,
    V=violet, W=white, K=black.  Unknown codes are rendered as ``?``.
    """
    lines: list[str] = []
    for row in grid:
        chars: list[str] = []
        for code in row:
            if code == 0:
                chars.append(" ")
            elif code in _COLOR_CODE_LABELS:
                chars.append(_COLOR_CODE_LABELS[code])
            else:
                chars.append(CODE_TO_CHAR.get(code, "?"))
        lines.append("".join(chars))
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Word-wrap layout helper
# ---------------------------------------------------------------------------


def _wrap_words(words: list[str], width: int) -> list[str]:
    """Wrap a list of words to lines of at most *width* characters."""
    lines: list[str] = []
    current = ""
    for word in words:
        if not current:
            current = word
        elif len(current) + 1 + len(word) <= width:
            current += " " + word
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def text_to_grid(
    message: str,
    justify: str = "center",
    align: str = "center",
    border: int | None = None,
) -> list[list[int]]:
    """Word-wrap *message* into a 6x22 grid with alignment control.

    Parameters
    ----------
    message:
        The text to render.
    justify:
        Horizontal alignment of each line: ``"left"``, ``"center"``, or
        ``"right"``.
    align:
        Vertical placement of the text block: ``"top"``, ``"center"``, or
        ``"bottom"``.
    border:
        A color code for a one-tile border.  The text is then laid out in the
        4x20 cells inside it, so the border never covers a letter.

    Lines wrap between words.  A word longer than a line is cut at its end.
    The block is vertically placed according to *align*; excess lines are
    dropped silently.
    """
    edge = 0 if border is None else 1
    rows, cols = ROWS - 2 * edge, COLS - 2 * edge

    # Split on newlines first, then word-wrap each paragraph
    raw_lines: list[str] = []
    for paragraph in message.split("\n"):
        words = paragraph.split()
        if not words:
            raw_lines.append("")
            continue
        wrapped = _wrap_words(words, cols)
        raw_lines.extend(wrapped)

    # Hard-clip lines that exceed column width (safety net)
    clipped: list[str] = [line[:cols] for line in raw_lines]

    # Limit to ROWS lines (drop overflow)
    text_lines = clipped[:rows]
    n_lines = len(text_lines)

    # Vertical offset
    if align == "top":
        start_row = edge
    elif align == "bottom":
        start_row = edge + rows - n_lines
    else:  # center (default)
        start_row = edge + (rows - n_lines) // 2

    grid = blank_grid()

    for i, line in enumerate(text_lines):
        row_idx = start_row + i
        line_len = len(line)
        if justify == "left":
            col_offset = edge
        elif justify == "right":
            col_offset = edge + cols - line_len
        else:  # center (default)
            col_offset = edge + (cols - line_len) // 2

        for j, ch in enumerate(line):
            grid[row_idx][col_offset + j] = encode_char(ch)

    return grid if border is None else apply_border(grid, border)
