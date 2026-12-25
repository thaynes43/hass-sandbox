"""Lists that come with the program: one thing in a line, its parts between bars."""

from __future__ import annotations

from importlib.resources import files


def lines(name: str) -> tuple[tuple[str, ...], ...]:
    told = files(__name__).joinpath(f"{name}.txt").read_text(encoding="utf-8").splitlines()
    return tuple(tuple(part.strip() for part in line.split("|")) for line in told if line.strip() and not line.startswith("#"))
