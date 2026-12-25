from __future__ import annotations

import ast
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from boardkeeper.flaps import COLOURS, COLUMNS, EMPTY, ROWS, SIGNS, Cells, DoesNotFit, picture, plain, sheet, words, wrap
from boardkeeper.sources.clock import Clock
from tests.day import MORNING


def rows(cells: Cells) -> list[str]:
    """As one would write it: small letters are colours, a dot is empty."""
    signs = {number: sign for sign, number in {**SIGNS, **COLOURS, ".": 0}.items()}
    signs[56] = "'full stop'"
    return ["".join(signs[flap] for flap in row) for row in cells]


def test_words_stand_in_the_middle() -> None:
    assert rows(words("Dinner\nis ready!")) == ["." * 22, "." * 22, "........DINNER........", "......IS.READY!.......", "." * 22, "." * 22]


def test_a_dot_is_empty_in_a_picture_and_a_full_stop_in_a_sentence() -> None:
    assert picture(["A.r" + 19 * "."] * ROWS)[0][:3] == (1, 0, COLOURS["r"])
    assert sheet(["A.r"] * ROWS)[0][9:13] == (1, SIGNS["."], COLOURS["r"], 0)


def test_lines_have_about_the_same_length() -> None:
    said = [row.strip(".") for row in rows(words("a long line of words, and the end")) if row.strip(".")]
    assert said == ["A.LONG.LINE.OF", "WORDS,.AND.THE.END"]
    assert wrap("if I can stop one heart from breaking, I shall not live in vain.") == [
        "if I can stop", "one heart from", "breaking, I shall", "not live in vain."]


def test_a_frame_covers_no_letter() -> None:
    made = rows(words("a b c d e f g h i j k l m n o p q r s t u v w x y z", frame="r"))
    assert made[0] == made[5] == "r" * 22 and all(row[0] == row[21] == "r" for row in made)
    assert "".join(made).replace(".", "").replace("r", "") == "ABCDEFGHIJKLMNOPQRSTUVWXYZ"


@pytest.mark.parametrize("text, frame", [("word " * 27, ""), ("x" * 23, ""), ("x" * 21, "b"), ("a\n" * 6 + "a", "")])
def test_what_does_not_fit_is_not_cut(text: str, frame: str) -> None:
    with pytest.raises(DoesNotFit):
        words(text, frame)


def test_the_most_that_fits() -> None:
    assert 0 not in [flap for row in words(("x" * 22 + "\n") * 5 + "x" * 22) for flap in row]


def test_a_sign_without_a_flap_is_an_error_and_a_curly_one_is_made_straight() -> None:
    with pytest.raises(ValueError, match="♥"):
        words("I ♥ you")
    assert words("don’t “go” – no") == words("don't \"go\" - no")
    assert words("") == EMPTY


def test_a_picture_needs_all_its_flaps() -> None:
    assert picture(["." * 22] * 5 + ["roygbvwk" + "." * 14])[5][:8] == tuple(range(63, 71))
    for wrong in (["." * 22] * 5, ["." * 21] * 6):
        with pytest.raises(ValueError):
            picture(wrong)
    with pytest.raises(ValueError, match="♥"):
        picture(["♥" * 22] * 6)


def test_the_flaps_are_the_same_as_those_of_the_controller() -> None:
    source = Path(__file__).resolve().parents[2] / "appdaemon/providers/vestaboard/character_encoding.py"
    if not source.exists():
        pytest.skip("only this folder is here")
    told: dict[str, dict[str, int]] = {}
    for node in ast.parse(source.read_text()).body:
        if isinstance(node, ast.AnnAssign) and node.value and isinstance(node.target, ast.Name) and node.target.id in {"_PUNCT", "COLOR_CODES"}:
            told[node.target.id] = ast.literal_eval(node.value)
    assert told["_PUNCT"] == {sign: number for sign, number in SIGNS.items() if not sign.isalnum() and sign != " "}
    assert list(told["COLOR_CODES"].values()) == list(COLOURS.values())
    assert [SIGNS[sign] for sign in "AZ190"] == [1, 26, 27, 35, 36]


def test_the_clock() -> None:
    card = Clock().offer(MORNING.replace(hour=16, minute=37), {})
    assert rows(card.cells) == [
        "SMTWTFS...............",
        "kkkkbbb..MONDAY.......",
        "bwbbbbb..JANUARY.5....",
        "bbbbbbb...............",
        "bbbbbbb..4:35.PM......",
        "bbbbbbb...............",
    ]
    later = Clock().draw(card, MORNING.replace(hour=16, minute=40), timedelta(minutes=3))
    assert rows(later)[4] == "bbbbbbb..4:40.PM......"


def test_the_clock_shows_every_day_of_every_month() -> None:
    for number in range(366 * 6):
        now = MORNING + timedelta(days=number)
        face = rows(Clock().draw(Clock().offer(now, {}), now, timedelta(0)))
        left = "".join(row[:7] for row in face)
        days = (datetime(now.year + now.month // 12, now.month % 12 + 1, 1) - datetime(now.year, now.month, 1)).days
        assert sum(sign in "roygbvw" for sign in left) == days, now
        assert len(face) == ROWS and len(face[0]) == COLUMNS


@pytest.mark.parametrize("text, told", [
    ("1½ cups", "1 1/2 CUPS"), ("½ cup", "1/2 CUP"), ("5² = 25", "5 2 = 25"), ("H₂O", "H2O"), ("Room ②", "ROOM 2"), ("10⁶", "10 6"), ("３ cats", "3 CATS")])
def test_a_number_from_outside_never_becomes_another_one(text: str, told: str) -> None:
    assert plain(text) == told
