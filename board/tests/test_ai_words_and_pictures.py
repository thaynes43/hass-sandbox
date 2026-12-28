"""What can hang on the board of all that an AI writes and draws, and our own drawings."""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from struct import unpack
from typing import Any

import pytest

from boardkeeper.ai import Piece, pictures, words
from boardkeeper.content import drawings
from boardkeeper.flaps import COLUMNS, ROWS, SIGNS, picture
from boardkeeper.sources.drawings import Drawings
from tests.day import MORNING
from tests.test_flaps import rows


@pytest.mark.parametrize("form", [words.FORM, pictures.FORM, pictures.look("x", [Piece("a", picture(["y" * COLUMNS] * ROWS))]).form])
def test_the_forms_are_strict(form: Any) -> None:
    """The AI takes a form only if each thing in it is needed and nothing else is allowed."""
    if form.get("type") == "object":
        assert form["additionalProperties"] is False and form["required"] == list(form["properties"])
        for inner in form["properties"].values():
            test_the_forms_are_strict(inner)
    if form.get("type") == "array":
        test_the_forms_are_strict(form["items"])


def one(text: str, border: str = "none") -> tuple[list[Piece], list[str]]:
    return words.read({"messages": [{"text": text, "border": border, "source": ""}]}, ())


@pytest.mark.parametrize("text, title", [
    ("  Two   spaces ", "Two spaces"), ("“Curly” isn’t — a problem…", "“Curly” isn’t — a problem..."), ("Café at 9", "Café at 9"), ("Why?\nBecause!", "Why? Because!")])
def test_text_is_written_with_the_flaps_that_are_there(text: str, title: str) -> None:
    pieces, problems = one(text)
    assert [piece.title for piece in pieces] == [title] and not problems
    assert {*"".join(rows(pieces[0].cells))} - {"."} <= {*"".join(rows(((*SIGNS.values(),),)))}


@pytest.mark.parametrize("text, problem", [
    ("", "was empty"), ("!!!", "was empty"), ("I ♥ you", "♥"), ("a" * 23, "longer than a row"), ("many words " * 15, "needs more than 6 rows"), ("Oh shit", "not fit for the family"),
    ("5² is 25", "²"), ("10⁶ stars", "⁶"), ("Take 1½ cups", "½"), ("② cats", "②")])
def test_what_cannot_hang_there_says_why(text: str, problem: str) -> None:
    pieces, problems = one(text)
    assert not pieces and problem in problems[0]


def test_a_message_loses_its_frame_and_never_a_word() -> None:
    text = "The quick brown fox jumps over the lazy dog and then it takes a long nap in the sun"
    (piece,), _ = one(text, "red")
    assert piece.frame == "" and " ".join("".join(row.replace(".", " ").center(24)) for row in rows(piece.cells)).split() == text.upper().split()
    (piece,), _ = one("Short", "red")
    assert piece.frame == "r" and rows(piece.cells)[0] == "r" * COLUMNS


@pytest.mark.parametrize("text", ["Scunthorpe is a town", "Pass the grass", "Crab apples", "A cockatoo", "Assess the class", "Hello shell", "He'll be back", "An assistant", "Arsenal 1"])
def test_words_that_only_look_like_swearing_are_none(text: str) -> None:
    assert one(text)[0]


@pytest.mark.parametrize("text", ["You dumbass", "Jackass!", "Kick ass", "A pain in the arse", "WTF", "What the hell", "Sh!t", "A$$", "D@mn", "Goddamn it", "a smart-ass"])
def test_words_that_no_child_should_read_aloud(text: str) -> None:
    assert not one(text)[0]


@pytest.mark.parametrize("told", [{}, {"messages": None}, {"messages": "x"}, {"messages": [None, 5, {}]}])
def test_a_broken_answer_is_no_message(told: Any) -> None:
    assert words.read(told, ())[0] == [] and pictures.read({"pictures": told.get("messages")}, ())[0] == []


def test_the_examples_in_the_task_are_drawings_of_ours_and_each_row_is_complete() -> None:
    shown = pictures.TASK.split("# Four good ones\n")[1].split("\n")
    assert len(shown) == 4 * 7 and all(re.fullmatch(r"[.ROYGBVW]{22}", row) for number, row in enumerate(shown) if number % 7)


def test_every_drawing_is_a_picture_with_a_name_of_its_own() -> None:
    names = [name.lower() for drawing in drawings() for name in (drawing.name, *drawing.words)]
    assert len(drawings()) == 51 and len({*names}) == len(names)
    for drawing in drawings():
        assert len(drawing.rows) == ROWS and picture(drawing.rows) and all(1 <= month <= 12 for month in drawing.months)
        for name in (drawing.name, *drawing.words):
            found = pictures.our_own(f"please draw me a {name}")
            assert found and found.title == drawing.name, name


@pytest.mark.parametrize("wish, title", [("CATS", "Cat"), ("a cat on a boat", None), ("not a cat", None), ("", None), ("a", None), ("Grandpa's boat", None), ("two dogs", None)])
def test_only_a_wish_for_just_that_gets_our_drawing(wish: str, title: str | None) -> None:
    found = pictures.our_own(wish)
    assert (found.title if found else None) == title


def test_the_one_that_looks_sees_upright_flaps_with_gaps() -> None:
    boards = [picture(["r" * COLUMNS] * ROWS), picture(["." * COLUMNS] * (ROWS - 1) + ["b" * COLUMNS])]
    image = pictures.png(boards)
    wide, high, depth, kind = unpack(">IIBB", image[16:26])
    assert image.startswith(b"\x89PNG") and (depth, kind) == (8, 2)
    assert wide == 24 * COLUMNS and high == 2 * 41 * ROWS + 24


def test_a_drawing_comes_in_its_months_only() -> None:
    source, seen, names = Drawings(), dict[str, datetime](), set[str]()
    for number in range(60):
        now = MORNING + timedelta(minutes=number)
        if (card := source.offer(now, seen)) is None:
            break
        assert card.source == source.key and source.draw(card, now, timedelta(0)) == card.cells
        seen[card.key] = now
        names.add(card.title)
    assert "Snowman" in names and not {"Pumpkin", "Santa", "Easter egg"} & names
    assert names == {one.name for one in drawings() if not one.months or 1 in one.months}
