"""A short name in letters that are as high as the board, made of coloured flaps."""

from __future__ import annotations

from boardkeeper.flaps import COLUMNS

HIGH = 5
_PARTY = "rybgov"
_LETTERS = {letter: rows.split() for letter, rows in {
    "A": ".#. #.# ### #.# #.#", "B": "##. #.# ##. #.# ##.", "C": ".## #.. #.. #.. .##", "D": "##. #.# #.# #.# ##.", "E": "### #.. ##. #.. ###",
    "F": "### #.. ##. #.. #..", "G": ".## #.. #.# #.# .##", "H": "#.# #.# ### #.# #.#", "I": "# # # # #", "J": "..# ..# ..# #.# .#.",
    "K": "#.# #.# ##. #.# #.#", "L": "#.. #.. #.. #.. ###", "M": "#...# ##.## #.#.# #...# #...#", "N": "#..# ##.# #.## #..# #..#", "O": "### #.# #.# #.# ###",
    "P": "##. #.# ##. #.. #..", "Q": "### #.# #.# ### ..#", "R": "##. #.# ##. #.# #.#", "S": ".## #.. .#. ..# ##.", "T": "### .#. .#. .#. .#.",
    "U": "#.# #.# #.# #.# ###", "V": "#.# #.# #.# #.# .#.", "W": "#...# #...# #.#.# ##.## #...#", "X": "#.# #.# .#. #.# #.#", "Y": "#.# #.# .#. .#. .#.",
    "Z": "### ..# .#. #.. ###",
}.items()}  # fmt: skip


def large(name: str) -> list[str] | None:
    """Five lines as `sheet` takes them, each letter in another colour. None if it is too long or has another sign in it."""
    if not name or not set(name) <= _LETTERS.keys():
        return None
    rows = [" ".join(_LETTERS[letter][row].replace("#", _PARTY[place % 6]) for place, letter in enumerate(name)).replace(".", " ") for row in range(HIGH)]
    return rows if len(rows[0]) <= COLUMNS else None
