"""Synthetic publisher and helper states. These tests never contact HA."""

import asyncio
import json
from typing import Any

import pytest

from panel_gateway import lunch_actions as lunch

MENU = "sensor.school_lunch_menu"
SEASON = "binary_sensor.school_lunch_in_season"
SELECTION = "input_text.school_lunch_selected_schools"


class Context:
    def __init__(self) -> None:
        self.live = True
        self.states = {MENU: "ok", SEASON: "on", SELECTION: '["North"]'}
        self.entities = frozenset(self.states)
        self.schools: list[dict[str, Any]] = [
            {"name": "North", "month": 12, "year": 2031, "prev_month_id": "a" * 24,
             "next_month_id": "b" * 24, "days": [{"notice": "never sent"}]},
            {"name": "South", "month": 5, "year": 2031, "prev_month_id": "c" * 24,
             "days": [{"notice": "never sent"}]},
            {"name": "Hidden", "hidden": True}, {"name": "Private", "private": True},
        ]
        self.attributes = {MENU: {"schools": self.schools}}
        self.calls: list[tuple[str, str, str | None, dict[str, Any]]] = []
        self.selection: str | None = None
        self.move: tuple[int, int] | None = None

    def valid(self) -> bool:
        return self.live

    async def call(
        self, domain: str, service: str, target: str | None,
        data: dict[str, Any], *, response: bool = False,
    ) -> dict[str, Any]:
        assert not response
        self.calls.append((domain, service, target, data))
        if self.selection is not None:
            self.states[SELECTION] = self.selection
        if self.move:
            self.schools[0].update(year=self.move[0], month=self.move[1])
        return {"context": {"id": "never sent"}}

    def run(self, op: str, **params: Any) -> dict[str, Any]:
        return asyncio.run(lunch.handle(self, {"op": op, **params}))

    def revision(self) -> str:
        return str(self.run("read")["revision"])


def test_only_settings_exposes_eligible_unselected_labels() -> None:
    ctx = Context()
    report = ctx.run("read")
    assert report == {
        "revision": ctx.revision(),
        "months": [{"title": "North", "month": "2031-12", "previous": True, "next": True}],
    }
    assert ctx.run("settings") == {**report, "choices": [
        {"title": "North", "selected": True}, {"title": "South", "selected": False},
    ]}
    assert ctx.calls == []
    assert lunch.SERVICES == {("script", "school_lunch_relay")}
    assert not lunch.TARGETS


@pytest.mark.parametrize("selection", [
    "", "unknown", "unavailable", "null", "{}", "[]", '["North", "North"]',
    '["Hidden"]', '["Private"]', '["North","Ghost"]', '["North",[]]',
])
def test_missing_or_ambiguous_helper_never_discloses_settings(selection: str) -> None:
    ctx = Context()
    ctx.states[SELECTION] = selection
    with pytest.raises(ValueError, match="^unavailable$"):
        ctx.run("settings")
    assert ctx.calls == []


@pytest.mark.parametrize("bad", [
    {"name": "South"}, {"name": "North", "hidden": True}, {"name": " Test"},
    {"name": "sensor.example"}, {"name": "b" * 24}, {"name": "https://invalid.example"},
    {"name": "North", "fetch_status": "error"}, {"days": None}, {"days": [None] * 129},
])
def test_invalid_publication_blocks_control(bad: dict[str, Any]) -> None:
    ctx = Context()
    revision = ctx.revision()
    ctx.schools[0].update(bad)
    with pytest.raises(ValueError, match="^unavailable$"):
        ctx.run("save", revision=revision, indices=[1])
    assert ctx.calls == []


def test_requires_mapped_sources_active_epoch_positive_season_and_fresh_source() -> None:
    ctx = Context()
    revision = ctx.revision()
    for entity in ctx.states:
        ctx.entities = frozenset(ctx.states) - {entity}
        with pytest.raises(ValueError, match="^unavailable$"):
            ctx.run("settings")
    ctx.entities = frozenset(ctx.states)
    for entity, state in [(MENU, "error"), (MENU, "unknown"), (SEASON, "off"), (SEASON, "unknown")]:
        old = ctx.states[entity]
        ctx.states[entity] = state
        with pytest.raises(ValueError, match="^unavailable$"):
            ctx.run("save", revision=revision, indices=[1])
        ctx.states[entity] = old
    ctx.live = False
    with pytest.raises(ValueError, match="^unavailable$"):
        ctx.run("settings")
    assert ctx.calls == []


@pytest.mark.parametrize("indices", [None, [], {}, "1", [True], [1.0], [-1], [2], [0], [1, 1], [1, 0], ["South"]])
def test_only_new_nonempty_canonical_selection(indices: Any) -> None:
    ctx = Context()
    with pytest.raises(ValueError, match="^rejected$"):
        ctx.run("save", revision=ctx.revision(), indices=indices)
    assert ctx.calls == []


def test_helper_limit_counts_publisher_json_escaping() -> None:
    ctx = Context()
    ctx.schools[1]["name"] = "í" * 60
    with pytest.raises(ValueError, match="^rejected$"):
        ctx.run("save", revision=ctx.revision(), indices=[1])
    assert ctx.calls == []


def test_save_uses_source_titles_and_confirms_against_helper() -> None:
    ctx = Context()
    ctx.selection = '["South"]'
    result = ctx.run("save", revision=ctx.revision(), indices=[1])
    assert ctx.calls == [("script", "school_lunch_relay", None, {
        "command": "select_schools", "payload": json.dumps({"schools": ["South"]}),
    })]
    assert result == ctx.run("settings")
    assert result["choices"] == [{"title": "North", "selected": False}, {"title": "South", "selected": True}]
    assert [row["title"] for row in result["months"]] == ["South"]


def test_changed_selection_roster_or_source_pointer_invalidates_editor() -> None:
    ctx = Context()
    revision = ctx.revision()
    ctx.states[SELECTION] = '["South"]'
    with pytest.raises(ValueError, match="^conflict$"):
        ctx.run("save", revision=revision, indices=[0, 1])
    ctx.states[SELECTION] = '["North"]'
    ctx.schools.reverse()
    with pytest.raises(ValueError, match="^conflict$"):
        ctx.run("save", revision=revision, indices=[0, 1])
    ctx.schools.reverse()
    ctx.schools[0]["next_month_id"] = "e" * 24
    with pytest.raises(ValueError, match="^conflict$"):
        ctx.run("month", revision=revision, school="North", direction="next")
    assert ctx.calls == []


@pytest.mark.parametrize(("direction", "pointer", "target", "stamp"), [
    ("previous", "a", (2031, 10), "2031-10"), ("next", "b", (2032, 1), "2032-01"),
])
def test_month_follows_only_publisher_links_including_skipped_months(
    direction: str, pointer: str, target: tuple[int, int], stamp: str,
) -> None:
    ctx = Context()
    ctx.move = target
    result = ctx.run("month", revision=ctx.revision(), school="North", direction=direction)
    assert ctx.calls == [("script", "school_lunch_relay", None, {
        "command": "fetch_month", "payload": json.dumps({"school": "North", "menu_id": pointer * 24}),
    })]
    assert result == ctx.run("read")
    assert result["months"][0]["month"] == stamp


def test_no_injected_arguments_unselected_schools_or_untrusted_pointers() -> None:
    ctx = Context()
    month = {"school": "North", "direction": "previous", "revision": ctx.revision()}
    cases: list[dict[str, Any]] = [
        {"direction": "somewhere"}, {"direction": 0}, {"school": []}, {"school": "South"},
        {"school": "Hidden"}, {"menu_id": "b" * 24}, {"service": "other"}, {"revision": None},
    ]
    for params in cases:
        with pytest.raises(ValueError, match="^rejected$"):
            ctx.run("month", **(month | params))
    for pointer in ["unknown", "x" * 24, None, 123, "https://other.example", "../path"]:
        ctx.schools[0]["prev_month_id"] = pointer
        assert not ctx.run("read")["months"][0]["previous"]
        with pytest.raises(ValueError, match="^rejected$"):
            ctx.run("month", revision=ctx.revision(), school="North", direction="previous")
    with pytest.raises(ValueError, match="^rejected$"):
        ctx.run("read", extra=1)
    assert ctx.calls == []


def test_ack_without_matching_publication_is_never_success_or_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lunch, "_CONFIRM_SECONDS", 0.001)
    ctx = Context()
    with pytest.raises(ValueError, match="^unconfirmed$"):
        ctx.run("save", revision=ctx.revision(), indices=[1])
    assert len(ctx.calls) == 1
    with pytest.raises(ValueError, match="^unconfirmed$"):
        ctx.run("month", revision=ctx.revision(), school="North", direction="next")
    assert len(ctx.calls) == 2
    ctx.move = (2031, 11)
    with pytest.raises(ValueError, match="^unconfirmed$"):
        ctx.run("month", revision=ctx.revision(), school="North", direction="next")
    assert len(ctx.calls) == 3


def test_delayed_helper_confirmation_does_not_send_a_second_write(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = Context()

    async def publish(delay: float) -> None:
        assert delay > 0 and len(ctx.calls) == 1
        ctx.states[SELECTION] = '["South"]'

    monkeypatch.setattr(lunch.asyncio, "sleep", publish)
    result = ctx.run("save", revision=ctx.revision(), indices=[1])
    assert result == ctx.run("settings")
    assert len(ctx.calls) == 1
