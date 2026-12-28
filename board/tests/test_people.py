"""Examples have made-up people only, all from one list."""

import ast
import re
from collections.abc import Iterator
from pathlib import Path

from preview.people import PEOPLE, RELATIVES

BOARD = Path(__file__).parents[1]
KNOWN = {word.lower() for name in (*PEOPLE, *RELATIVES) for word in name.split()}
#: So many files write "It's" or "Today's".
NOT_PEOPLE = {"it", "today", "what", "that", "there", "controller", "teachers", "manager", "star", "school", "robot", "year", "patrick"}  # the last one has a holiday


def told(tree: ast.Module) -> Iterator[str]:
    """What a program says, without what it says about itself."""
    about = {id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Expr)}
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in about:
            yield node.value


def words_of(text: str) -> set[str]:
    return set() if re.fullmatch(r"[a-z.]{22}", text) else {word.lower() for word in re.findall(r"[^\W\d_]{2,}", text)}


#: All other words of the made-up day. A new one comes in here only if nobody is called like that.
WORDS = words_of("""
    agenda america and are at be birthday books bus chess child chores cloudy club day dentist dinner drawings early family good
    great have hillside home is it its kind lakeside leaves lets library loves lunch messages moon movie my new night on partly person piano
    plants puffs rainbow rainy release riddle ring rings rocket salad sends sleeps snack somebody star stay sunshine surprise swimming
    table taps teachers th the to trip turn wait water welcome york you zoo
""")


def test_the_made_up_day_knows_no_other_people() -> None:
    said = {word for text in told(ast.parse((BOARD / "preview/demo.py").read_text())) for word in words_of(text)}
    assert not (said - KNOWN - WORDS), "a person belongs into preview/people.py, and any other word into WORDS"


def test_nobody_else_has_a_birthday_or_anything_of_his_own() -> None:
    files = [path for path in BOARD.rglob("*") if path.suffix in (".py", ".md", ".html") and not {".venv", "node_modules"} & {*path.parts}]
    assert len(files) > 20
    owners = {(owner.lower(), path.name) for path in files for owner in re.findall(r"\b([A-Z][^\W\d_]+)(?:['’]s\b|(?<=s)['’] )", path.read_text())}
    assert {owner for owner in owners if owner[0] not in KNOWN | NOT_PEOPLE} == set()
