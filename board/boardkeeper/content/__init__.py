"""What comes with the program: lists with one thing in a line, its parts between bars, and our own drawings."""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache
from importlib.resources import files

from boardkeeper.flaps import ROWS


def lines(name: str) -> tuple[tuple[str, ...], ...]:
    return tuple(tuple(part.strip() for part in line.split("|")) for line in _read(name) if line.strip() and not line.startswith("#"))


@dataclass(frozen=True)
class Drawing:
    name: str
    #: Other words for the same thing.
    words: tuple[str, ...]
    #: The months of its season. None is all year.
    months: tuple[int, ...]
    rows: tuple[str, ...]


@cache
def drawings() -> tuple[Drawing, ...]:
    told = [line for line in _read("drawings") if not line.startswith("#")]
    made = list[Drawing]()
    for first in range(0, len(told), 1 + ROWS):
        name, words, months = (part.strip() for part in told[first].split("|"))
        made.append(Drawing(name, tuple(filter(None, words.split(", "))), tuple(map(int, months.split())), tuple(told[first + 1 : first + 1 + ROWS])))
    return tuple(made)


def _read(name: str) -> list[str]:
    return files(__name__).joinpath(f"{name}.txt").read_text(encoding="utf-8").splitlines()
