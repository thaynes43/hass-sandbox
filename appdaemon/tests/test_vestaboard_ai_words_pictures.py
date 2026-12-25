"""What the AI is told, and what of its answers may go on the board. No AppDaemon, no network."""

from __future__ import annotations

import struct
import sys
import zlib
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "apps"))

from providers.vestaboard.character_encoding import _TILE_CODES, COLOR_CODES, decode_grid, tiles_to_grid
from providers.vestaboard.render import render_png
from vestaboard_apps._shared import ai_pictures, ai_words
from vestaboard_apps._shared.drawings import drawing_for, in_season, load_drawings

DRAWINGS = load_drawings()


def strict(schema: dict) -> None:
    """The rules of OpenAI's strict mode. It refuses a request that breaks one."""
    if schema["type"] == "object":
        assert schema["additionalProperties"] is False
        assert schema["required"] == list(schema["properties"])
        for part in schema["properties"].values():
            strict(part)
    elif schema["type"] == "array":
        strict(schema["items"])


@pytest.mark.parametrize("schema", [ai_words.SCHEMA, ai_pictures.SCHEMA])
def test_the_schemas_follow_the_strict_mode(schema):
    strict(schema)


# ------------------------------------------------------------------ messages


@pytest.mark.parametrize("text, border, shown", [
    ("\u201cHi\u201d \u2014 caf\u00e9\u2026", "red", '"HI" - CAFE...'),
    ("knock knock\nwho's there?", "none", "KNOCK KNOCK\nWHO'S THERE?"),
    ("  much   space \n\n here ", "blue", "MUCH SPACE\n\nHERE"),
    ("a" * 20, "blue", "A" * 20),
])
def test_text_is_written_with_what_the_board_has(text, border, shown):
    made, problem = ai_words.fitted(text, border)
    assert problem == "" and made["text"] == shown and made["border"] == border


def test_a_word_that_is_as_long_as_the_board_loses_the_border():
    made, _ = ai_words.fitted("x" * 22, "blue")
    assert (made["text"], made["border"]) == ("X" * 22, "none")


@pytest.mark.parametrize("text, problem", [
    ("I love you \u2764", "does not have"), ("", "empty"), ("!!!", "empty"), ("\u4f60\u597d", "empty"),
    ("x" * 23, "longer than a row of 22"), ("word " * 27, "needs 7 rows"), ("What the fuck", "not fit"),
])
def test_text_that_does_not_fit_is_refused_with_the_reason(text, problem):
    made, why = ai_words.fitted(text, "blue")
    assert made is None and problem in why


@pytest.mark.parametrize("text", ["Shiitake soup", "Class pass", "Moby Dick", "Scrap the plan", "Assess it"])
def test_harmless_words_are_not_taken_for_swearing(text):
    assert ai_words.fitted(text, "blue")[0]


def test_every_word_of_a_fitting_message_is_on_the_board():
    text = "The quick brown fox jumps over the lazy dog and naps"
    made, _ = ai_words.fitted(text, "green")
    rows = decode_grid(made["characters"]).split("\n")
    assert rows[0] == rows[5] == "G" * 22
    assert " ".join(" ".join(row[1:21] for row in rows[1:5]).split()) == text.upper()


def test_a_message_that_only_differs_in_punctuation_is_a_repetition():
    good, problems = ai_words.read_answer(
        {"messages": [{"text": "Be the ball, Danny", "border": "blue", "source": ""}, {"text": "New", "border": "x", "source": ""}]},
        ["BE THE BALL\nDANNY!"])
    assert [m["text"] for m in good] == ["NEW"] and "before" in problems[0]


@pytest.mark.parametrize("answer", [{}, {"messages": None}, {"messages": ["x", {}]}, {"messages": [{"text": 5}]}])
def test_a_broken_answer_is_no_message(answer):
    good, _ = ai_words.read_answer(answer, [])
    assert good == [] or good[0]["text"] == "5"


# ------------------------------------------------------------------ pictures


def test_the_examples_are_the_drawings_of_the_library():
    told = ai_pictures.instructions(DRAWINGS)
    assert "\n".join(next(d for d in DRAWINGS if d["name"] == "Duck")["rows"]) in told
    assert "{" not in told


@pytest.mark.parametrize("rows, problem", [
    (["." * 22] * 6, "too small"), (["R" * 22] * 6, "one color"), (["R" * 22] * 5, "5 rows"),
    (["R" * 22, "O" * 22, "Y" * 22, "G" * 22, "B" * 22, "V" * 22], "only stripes"),
    (["RRROOOYYYGGGBBBVVVWWWR"] * 6, "only stripes"), (["......RRWWRRWWRR......"] * 5 + ["." * 22], "only stripes"),
    (["....WWWWWWWWWWWWWW...."] * 4 + ["." * 22] * 2, "only stripes"),
    ([("ROYGBVW" * 5)[r:r + 22] for r in range(6)], "only stripes"),
    ([("RWW" * 9)[2 * r % 3:][:22] for r in range(6)], "only stripes"), (None, "0 rows"),
    (["R" * 21 + "x"] * 6, "row 1"), (["R" * 22] * 2 + ["." * 22] * 4, "too small"),
])
def test_what_is_no_picture_is_refused(rows, problem):
    good, problems = ai_pictures.read_answer({"pictures": [{"title": "x", "rows": rows}]})
    assert good == [] and problem in problems[0]


@pytest.mark.parametrize("verdict, left", [
    ({"order": [2, 3, 1], "clear": [3]}, "BC"), ({"order": [2], "clear": []}, "B"), ({"clear": [1, 3]}, "AC"),
    ({"order": "2", "clear": [9, 0, True]}, "A"), ({"order": [3, 3, 7, 1], "clear": [1, 2, 3]}, "CAB"),
])
def test_the_judge_orders_the_pictures_whatever_it_answers(verdict, left):
    pictures = [{"title": name} for name in "ABC"]
    assert "".join(p["title"] for p in ai_pictures.best_first(pictures, verdict)) == left


def _pixels(png: bytes) -> tuple[int, int, bytes]:
    width, height = struct.unpack(">II", png[16:24])
    size = struct.unpack(">I", png[33:37])[0]
    return width, height, zlib.decompress(png[41:41 + size])


def test_pictures_are_rendered_below_each_other_in_the_shape_of_the_board():
    red, blue = tiles_to_grid(["R" * 22] * 6), tiles_to_grid(["B" * 22] * 6)
    width, height, raw = _pixels(render_png(red, blue))
    assert (width, height) == (528, 246 * 2 + 24)
    assert 2.1 < 528 / 246 < 2.2  # the real board

    def at(x: int, y: int) -> tuple:
        start = y * (1 + width * 3) + 1 + x * 3
        return tuple(raw[start:start + 3])

    assert at(12, 20) == (218, 41, 28) and at(12, 246 + 24 + 20) == (32, 131, 213)
    assert at(0, 20) == (16, 17, 18) and at(12, 250) == (200, 200, 200)


# ------------------------------------------------------------------ drawings


def test_every_drawing_can_be_drawn_and_is_found_by_its_names():
    assert len(DRAWINGS) == 51
    for drawing in DRAWINGS:
        cells = {cell for row in drawing["characters"] for cell in row}
        assert cells <= {0, *COLOR_CODES.values()} and len(cells) > 1
        for name in (drawing["name"], *drawing.get("words", [])):
            assert drawing_for(name, DRAWINGS) is drawing, name


@pytest.mark.parametrize("wish, name", [
    ("a cat", "Cat"), ("CATS!", "Cat"), ("please draw me a big doggy", "Puppy"), ("Can you make a rocket ship?", "Rocket"),
    ("the sun", "Sun"), ("birthday cake", "Birthday cake"), ("buses", None), ("a cat on a boat", None), ("a red cat", None),
    ("horse", None), ("fire truck", None), ("", None), ("please", None), ("moss", None),
])
def test_only_a_wish_for_the_whole_drawing_gets_it(wish, name):
    found = drawing_for(wish, DRAWINGS)
    assert (found and found["name"]) == name


def test_a_drawing_with_a_season_stays_out_of_the_others():
    june = {d["name"] for d in in_season(DRAWINGS, 6)}
    december = {d["name"] for d in in_season(DRAWINGS, 12)}
    assert "Santa" in december - june and "Pumpkin" not in june | december and "Cat" in june & december
    santa = [d for d in DRAWINGS if d["name"] == "Santa"]
    assert in_season(santa, 6) == santa


HOUSE = (
    "..........RR..........",
    ".......RRRRRRRR.......",
    "....RRRRRRRRRRRRRR....",
    ".....WBBWWWWBBW.......",
    ".....WWWWOOWWWW.......",
    ".....WWWWOOWWWW.......",
)


def _read(title: str, *rows: str) -> tuple[list[str], list[str]]:
    good, problems = ai_pictures.read_answer({"pictures": [{"title": title, "rows": list(rows)}]})
    letters = {code: letter for letter, code in _TILE_CODES.items()}
    return ["".join(letters[cell] for cell in row) for row in good[0]["characters"]], problems


TREE = (
    "..........G...........",
    ".........GGG..........",
    "........GGGGG.........",
    ".......GGGGGGG........",
    "......GGGGGGGGG.......",
    "..........O...........",
)


@pytest.mark.parametrize("picture, long", [
    (HOUSE, {3: ".....WBBWWWWBBW.....GW"}),  # the first picture that hung on the board
    (HOUSE, {4: ".....WWWWOOWWWW.....VV", 5: ".....WWWWOOWWWW.....VV"}),  # as beside a princess when the models were compared
    (TREE, {4: "......GGGGGGGGG......W"}),
    (TREE, {2: ".......GGGGG.......RRR"}),
    (TREE, {2: ".......GGGGG.......RRR", 4: "......GGGGGGGGG......W"}),  # two pieces
    (("............R.........", *TREE[1:]), {4: "......GGGGGGGGG......W"}),  # what touches at a corner is one thing
])
def test_flaps_that_only_fill_up_a_miscounted_row_are_left_out(picture, long):
    drawn, problems = _read("x", *(long.get(at, row) for at, row in enumerate(picture)))
    ends = {at: len(row) - len(row.rstrip("RGVW")) for at, row in long.items()}
    assert drawn == [long[at][:-ends[at]] + "." * ends[at] if at in long else row for at, row in enumerate(picture)]
    assert problems == [f"Picture 1: a row was longer than it should be, {sum(ends.values())} flap(s) at its end left out."]


@pytest.mark.parametrize("name, rows", [
    ("a ball beside a player", (
        ".........OOO..........", "......ORRRRRRRO.......", "........RRRRR.........", "........BBBBBB........",
        "........OO...OOOWW....", ".......WWW.........WBW")),
    ("a ball farther away", (*HOUSE[:5], ".....WWWWOOWWWW....RBR")),
    ("a sun over a house", (
        ".........RR.........YY", ".......RRRRRR.......YY", ".....RRRRRRRRRR.......", "......WWWWWWWW........",
        "......WBWWWWBW........", "......WWWOOWWW........")),
    ("a moon over three rows", (
        ".........G..........WW", "........GGG........W..", ".......GGGGG.......WWW", "......GGGGGGG.........",
        ".....GGGGGGGGG........", ".........O............")),
    ("a star beside a tree", (TREE[0], "........GGG........Y..", *TREE[2:])),
    ("a star at the edge", (TREE[0], ".........GGG.........Y", *TREE[2:])),
    ("a ball over two rows", (*HOUSE[:4], ".....WWWWOOWWWW.....RR", "......WWWOOWWWW.....RR")),
    ("a bubble close to a fish", (
        "........BBBBBB........", "....BBBBBBBBBBBB......", "..BBBBBBBBBBBBBBBBB..W", "..BB.BBBBBBBBBBBB.....",
        ".....BBBBBBBBBB.......", "........BBBB..........")),
    ("a second thing", (*HOUSE[:4], "....WWWWOOWWWW....GGGG", "....WWWWOOWWWW....GGGG")),
    ("a tail", (
        ".....OO...OO..........", ".....OOOOOOO..........", ".....OGOOOGO..........", "...OOGGOOOOOOGGOO...OO",
        "...OOOOOORROOOOOO..OOO", "....OOOOOOOOOOOOOOOO..")),
    ("snow", (
        "W.........WW.......W..", "........WWWWWW........", "...W...WWOOWWW.......W", ".....W.WWWWWWWW.....W.",
        "......WWWWBBWWWWW.....", "...W..WWWWWWWWWW...W.W")),
    ("one more star", (HOUSE[0][:-1] + "Y", "Y" + HOUSE[1][1:], HOUSE[2], HOUSE[3][:-2] + "YY", *HOUSE[4:])),
    ("a thing that reaches the edge", (
        "....BBBBBB............", "...BBBBBBBB...........", "...BBBB...BBBBBBBBBBBB", "...BBBB...BBB.........",
        "...BBBB...BBB.........", "...BBBB...BBB.........")),
    ("a flag over the whole board", ("RRRRRRRRRRRRRRRRRRRRRR", *["...RRR...WWWW...RRRRRR"] * 5)),
])
def test_flaps_that_mean_something_stay(name, rows):
    drawn, problems = _read(name, *rows)
    assert drawn == list(rows) and problems == [], name


def test_no_drawing_of_ours_loses_a_flap():
    assert len(DRAWINGS) > 40
    for drawing in DRAWINGS:
        assert ai_pictures.tidy([list(row) for row in drawing["characters"]]) == 0, drawing["name"]


def test_only_mere_stripes_count_as_stripes_and_a_flag_may_be_that():
    # The checks are for what an AI answers. These two drawings of ours mean to be patterns.
    assert [d["name"] for d in load_drawings() if ai_pictures.problem_of(d["characters"])] == ["Rainbow stripes", "Checkerboard"]
    france = ["....BBBBWWWWWRRRR....."] * 6
    good, problems = ai_pictures.read_answer({"pictures": [{"title": "Flag of France", "rows": france}]})
    assert len(good) == 1 and not problems
