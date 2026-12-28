"""The main dish of a day, out of what a school kitchen writes into its menu.

The first of the choices is the main dish, but it comes with all that lies beside it: "Star Puffs, Leaves, Ring". Some
begin with the building that has it, "A/B/C Puffs" or "Hillside: Puffs". If nobody has said which building is ours, there is no dish
then. Rather none than a wrong one.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Sequence

from boardkeeper.flaps import plain

#: No line and no dish ends with one of these.
_SMALL = {"A", "AN", "THE", "OF", "OR", "AND", "&", "WITH", "ON", "OVER", "IN", "FOR", "TO", "-"}
#: What stands beside it, but not what it is.
_BESIDE = ("WITH", "ON", "OVER", "IN", "-")
#: Whole grain and whole wheat say nothing to a child.
_KITCHEN = {"WG", "WW"}
_BUILDINGS = re.compile(r"[A-Z](?:/[A-Z])+\b")
#: Names that are written out, also one after the other: "MAY SURPRISE: HILLSIDE: Puffs, OAK AND ELM: Rings".
_NAMED = re.compile(r"(?:^|(?<=[,:;]))\s*([^,:;()]+?)\s*:")
#: "Manager's choice", a school, a date: no dish.
_NO_DISH = re.compile(r"\b(?:CHOICE|SCHOOL|ELEMENTARY|MIDDLE|HIGH)\b|\d")


def dish(choices: Sequence[str], first: int, second: int, building: Collection[str] = ()) -> list[str]:
    """One line or two, of so many letters. None if nobody can tell what it is. *building* is how the menu writes ours. If there is no *second*
    line only what is a dish of its own counts, and not "extra long"."""
    words = _main(of_building(choices, building))
    # "Ribbons with Stars or Comets": all of it, then without what is after "or", then without what is after "with".
    ends = {len(words), *(words.index(small) for small in _BESIDE if small in words)}
    if "OR" in words and words.index("OR") > 1:  # of "Star or Comet Puffs" nobody can cut anything off
        ends.add(words.index("OR"))
    shortest = words[: min(ends)]
    if second and not {"OR", "AND", "&"} & {*shortest}:
        ends |= {*range(2, len(shortest))}  # rather "Baked Moon Pie" than nothing
    return next((lines for end in sorted(ends, reverse=True) if (lines := _lines(_bare(words[:end]), first, second))), [])


def of_building(choices: Sequence[str], building: Collection[str]) -> Sequence[str]:
    """What our building has. If the menu does not name it, that is all of the menu, and it may be for another one."""
    ours, texts = {_line(name) for name in building}, [_line(choice) for choice in choices]
    if texts and _BUILDINGS.match(texts[0]):  # elsewhere "R/F" is no building
        for text in texts:
            if (group := _BUILDINGS.match(text)) and ours & {*group[0].split("/")}:
                return [text[group.end() :].lstrip(" :")]
    for text in texts:
        names = [*_NAMED.finditer(text)]
        for name, after in zip(names, [*names[1:], None], strict=False):
            if ours & {name[1], *(part for part in re.split(r" AND | ?[&/] ?", name[1]) if len(part) > 1)}:
                return [text[name.end() : after.start() if after else None]]
    return choices


def _line(text: str) -> str:
    return " ".join(plain(text).split())


def _main(choices: Sequence[str]) -> list[str]:
    heads = [re.split(r"[,(]", plain(choice))[0] for choice in choices]
    if not heads or _BUILDINGS.match(heads[0]) or _NO_DISH.search(heads[0]):
        return []
    what, colon, more = heads[0].partition(":")
    if colon and (":" in more or len(what.split()) < 2 or any(":" in head for head in heads[1:])):
        return []  # a building. "Ribbon Bar: ..." is alone on its day and has two words
    return [word for word in re.findall(r"HOT DOGS?|\S+", what) if word not in _KITCHEN]


def _bare(words: list[str]) -> list[str]:
    while words and words[-1] in _SMALL:
        words = words[:-1]
    return words


def _lines(words: list[str], first: int, second: int) -> list[str]:
    """As many words as there is room for in the first line, and the rest in the second. If possible no line ends in a small word."""
    ways = [(" ".join(words[:end]), " ".join(words[end:])) for end in range(len(words), -1, -1)]
    fitting = [(line, rest) for line, rest in ways if len(line) <= first and len(rest) <= second]
    good = [(line, rest) for line, rest in fitting if not rest or line.rsplit(" ", 1)[-1] not in _SMALL]
    return [line for line in (good or fitting or [("", "")])[0] if line]
