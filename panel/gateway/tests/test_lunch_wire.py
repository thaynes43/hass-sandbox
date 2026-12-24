"""What an open Lunch sheet is answered is whole, bounded and plain (OP1463).

The sheet draws an answer as it comes and only looks whether it has months, and schools for the
editor. This states the contract, as the display once checked it, and holds it against hostile
publications. The rows of the views have theirs in ``test_home_wire.py``. All schools are made up.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections import Counter
from typing import Any

import pytest

from panel_gateway import lunch_actions
from tests.test_home_wire import _NUMBERS, _House, _plain
from tests.test_lunch_actions import MENU, SELECTION, Context
from tests.test_school_wire import _ODD


def check_lunch(answer: dict[str, Any], op: str) -> None:
    assert {"revision", "months"} <= set(answer) <= {"revision", "months", "choices", "waiting", "note"}
    assert re.fullmatch("[a-f0-9]{32}", answer["revision"]) and type(answer["months"]) is list and len(answer["months"]) <= 32
    for row in answer["months"]:
        assert set(row) == {"title", "month", "previous", "next"} and type(row["previous"]) is type(row["next"]) is bool
        _plain(row["title"], 80)
        assert re.fullmatch(r"(?!0000)[0-9]{4}-(0[1-9]|1[0-2])", row["month"])
    assert len({row["title"] for row in answer["months"]}) == len(answer["months"])
    # Only the editor is told which schools are chosen: always at least one, and each has a name of its own.
    assert ("choices" in answer) == (op in ("settings", "save"))
    if op in ("settings", "save"):
        assert type(answer["choices"]) is list and len(answer["choices"]) <= 32
        for choice in answer["choices"]:
            assert set(choice) == {"title", "selected"} and type(choice["selected"]) is bool
            _plain(choice["title"], 80)
        assert len({choice["title"] for choice in answer["choices"]}) == len(answer["choices"])
        assert any(choice["selected"] for choice in answer["choices"])
    assert answer.get("waiting", True) is True
    _plain(answer.get("note", "-"), 80)


def _school(house: _House, n: int) -> dict[str, Any]:
    pointers = ["a" * 24, "B" * 24, None]
    return {
        "name": house.pick([f"School {n}"], (house.pick(["x" * 81, "School 0"]), house.pick(["", " ", "Name\u202e", "a\nb", " Padded"])), 0.03),
        "month": house.pick([1, 5, 12, house.pick([1], (0, 13), 0.2)], (*_ODD, *_NUMBERS, "12")),
        "year": house.pick([2031, 2032, 9999, house.pick([1], (0, 10_000), 0.2)], (*_ODD, *_NUMBERS)),
        "prev_month_id": house.pick(pointers, (*_ODD, *_NUMBERS, "x" * 24)), "next_month_id": house.pick(pointers, (*_ODD, *_NUMBERS, "x" * 24)),
        "days": house.pick([[]], _ODD, 0.02), "hidden": house.pick([False, False, True], _ODD, 0.02), "private": house.pick([False], (True, *_ODD), 0.02),
        "fetch_status": house.pick(["ok"], ("error", *_ODD), 0.02),
    }


def _menus(house: _House) -> Context:
    ctx = Context()
    ctx.schools = [_school(house, n) for n in range(house.rng.choice([1, 2, 3, 4]))]
    ctx.attributes = {MENU: {"schools": house.pick([ctx.schools], _ODD, 0.02)}}
    names = [school["name"] for school in ctx.schools if type(school["name"]) is str]
    chosen = [name for name in names if house.rng.random() < 0.7]
    ctx.states[SELECTION] = house.pick([json.dumps(chosen)], ("", "[]", "{}", "[1]", json.dumps([*chosen, "Gone"]), "x" * 300), 0.05)
    return ctx


def test_every_answer_about_the_lunch_menus_is_whole_and_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lunch_actions, "_CONFIRM_SECONDS", 0)
    seen: Counter[str] = Counter()

    def ask(ctx: Context, op: str, **body: Any) -> dict[str, Any]:
        try:
            answer = asyncio.run(lunch_actions.handle(ctx, {"op": op, **body}))
        except ValueError:
            seen["refused"] += 1  # The display gets a code and no answer.
            return {}
        check_lunch(answer, op)
        seen.update([op, *answer, *(name for row in answer["months"] for name in ("previous", "next") if row[name])])
        return answer

    for seed in range(1000):
        monkeypatch.setattr(lunch_actions, "_fetch", None)
        house = _House(seed)
        ctx = _menus(house)
        try:
            ask(ctx, "read")
            choices = ask(ctx, "settings").get("choices", ())
            other = [n for n, choice in enumerate(choices) if not choice["selected"]] or [0]
            ctx.selection = json.dumps([choices[n]["title"] for n in other]) if choices else None
            monkeypatch.setattr(lunch_actions, "_CONFIRM_SECONDS", 5)
            saved = ask(ctx, "save", revision=lunch_actions._read(ctx).revision, indices=other) if choices else {}
            monkeypatch.setattr(lunch_actions, "_CONFIRM_SECONDS", 0)
            for row in saved.get("months", ())[:1]:
                ask(ctx, "month", revision=saved["revision"], school=row["title"], direction="next")
                ask(ctx, "read", wait=True)
        except AssertionError as error:
            raise AssertionError(f"house {seed}: {error}") from error
    assert not {"read", "settings", "save", "month", "refused", "choices", "waiting", "note", "previous", "next"} - set(seen)
    ctx = Context()
    for many, answered in ((32, True), (33, False)):
        ctx.schools[:] = [{"name": f"School {n}", "days": []} for n in range(many)]
        ctx.states[SELECTION] = '["School 1"]'
        assert bool(ask(ctx, "settings")) is answered
