"""Synthetic publisher and helper states. These tests never contact HA."""

import asyncio
import json
from collections.abc import Callable, Iterator
from typing import Any

import pytest

from panel_gateway import lunch_actions as lunch
from panel_gateway.card_context import Refused

MENU = "sensor.school_lunch_menu"
SEASON = "binary_sensor.school_lunch_in_season"
SELECTION = "input_text.school_lunch_selected_schools"


@pytest.fixture(autouse=True)
def nothing_sent_for() -> Iterator[None]:
    lunch._fetch = None
    yield
    lunch._fetch = None


class Context:
    def __init__(self) -> None:
        self.live = True
        self.dispatched = False
        self.failure: ValueError | None = None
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
        if self.failure:
            raise self.failure
        self.calls.append((domain, service, target, data))
        self.dispatched = True
        if self.selection is not None:
            self.states[SELECTION] = self.selection
        if self.move:
            self.publish(*self.move)
        return {"context": {"id": "never sent"}}

    def publish(self, year: int, month: int, previous: str = "d" * 24, following: str = "e" * 24) -> None:
        """A menu names its neighbours, never itself."""
        self.schools[0].update(year=year, month=month, prev_month_id=previous, next_month_id=following)

    def run(self, op: str, **params: Any) -> dict[str, Any]:
        return asyncio.run(lunch.handle(self, {"op": op, **params}))

    def revision(self) -> str:
        return str(self.run("read")["revision"])


def test_a_reading_names_only_visible_schools_and_only_settings_says_which_are_selected() -> None:
    ctx = Context()
    report = ctx.run("read")
    assert report == {
        "revision": ctx.revision(),
        "months": [
            {"title": "North", "month": "2031-12", "previous": True, "next": True},
            {"title": "South", "month": "2031-05", "previous": True, "next": False},
        ],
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
    assert [row["title"] for row in result["months"]] == ["North", "South"]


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


def test_a_school_nobody_selected_can_be_browsed_too() -> None:
    ctx = Context()
    ctx.run("month", revision=ctx.revision(), school="South", direction="previous")
    ((domain, service, _, data),) = ctx.calls
    assert (domain, service, json.loads(data["payload"])["school"]) == ("script", "school_lunch_relay", "South")
    # Browsing changes nobody's selection.
    assert ctx.states[SELECTION] == '["North"]'


def test_no_injected_arguments_unlisted_schools_or_untrusted_pointers() -> None:
    ctx = Context()
    month = {"school": "North", "direction": "previous", "revision": ctx.revision()}
    cases: list[dict[str, Any]] = [
        {"direction": "somewhere"}, {"direction": 0}, {"school": []}, {"school": "Ghost"},
        {"school": "Hidden"}, {"school": "Private"}, {"menu_id": "b" * 24}, {"service": "other"}, {"revision": None},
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
    # A menu of the other direction is not the one that was asked for.
    ctx.move = (2031, 11)
    result = ctx.run("month", revision=ctx.revision(), school="North", direction="next")
    assert result["waiting"] is True and result["months"][0]["month"] == "2031-11"
    assert len(ctx.calls) == 2
    with pytest.raises(ValueError, match="^busy$"):
        ctx.run("month", revision=ctx.revision(), school="North", direction="next")
    assert len(ctx.calls) == 2


def test_delayed_helper_confirmation_does_not_send_a_second_write(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = Context()

    async def publish(delay: float) -> None:
        assert delay > 0 and len(ctx.calls) == 1
        ctx.states[SELECTION] = '["South"]'

    monkeypatch.setattr(asyncio, "sleep", publish)
    result = ctx.run("save", revision=ctx.revision(), indices=[1])
    assert result == ctx.run("settings")
    assert len(ctx.calls) == 1


WAITING = {"waiting": True, "note": "The menu is still on its way."}
LOST = {"note": "The menu did not arrive. Try again."}


class Wall:
    """The house on a clock that only waiting moves."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, ctx: Context | None = None) -> None:
        self.ctx = ctx or Context()
        self.at = 1000.0
        self.began = self.at
        self.plan: list[tuple[float, Callable[[], None]]] = []
        monkeypatch.setattr(lunch, "_clock", lambda: self.at)
        monkeypatch.setattr(asyncio, "sleep", self.sleep)

    async def sleep(self, delay: float) -> None:
        assert delay > 0
        self.at += delay
        while self.plan and self.plan[0][0] <= self.at - self.began:
            self.plan.pop(0)[1]()

    def after(self, seconds: float, news: Callable[[], None]) -> None:
        self.plan.append((seconds, news))

    def tap(self, direction: str = "next") -> dict[str, Any]:
        return self.ctx.run("month", revision=self.ctx.revision(), school="North", direction=direction)

    def follow(self) -> dict[str, Any]:
        return self.ctx.run("read", wait=True)

    @property
    def passed(self) -> float:
        return round(self.at - self.began, 1)


def month(result: dict[str, Any]) -> str:
    return str(result["months"][0]["month"])


def january(ctx: Context) -> Callable[[], None]:
    return lambda: ctx.publish(2032, 1)


def test_a_menu_that_is_there_at_once_answers_the_tap(monkeypatch: pytest.MonkeyPatch) -> None:
    wall = Wall(monkeypatch)
    wall.ctx.move = (2032, 1)
    result = wall.tap()
    assert (month(result), wall.passed) == ("2032-01", 0)
    assert not {"waiting", "note"} & result.keys()
    # The next tap has a menu of its own to send for.
    wall.ctx.move = (2032, 2)
    assert month(wall.tap()) == "2032-02"
    assert len(wall.ctx.calls) == 2


def test_a_menu_after_eight_seconds_still_answers_the_tap(monkeypatch: pytest.MonkeyPatch) -> None:
    wall = Wall(monkeypatch)
    wall.after(8, january(wall.ctx))
    result = wall.tap()
    assert month(result) == "2032-01" and 8 <= wall.passed < 8.5
    assert not {"waiting", "note"} & result.keys()
    assert len(wall.ctx.calls) == 1


def test_a_menu_after_twenty_seconds_is_followed_without_a_second_command(monkeypatch: pytest.MonkeyPatch) -> None:
    wall = Wall(monkeypatch)
    wall.after(20, january(wall.ctx))
    result = wall.tap()
    # The controls stay: this is an answer with a line, not a failure.
    assert result == {**wall.ctx.run("read"), **WAITING}
    assert month(result) == "2031-12" and 11 <= wall.passed < 11.5
    result = wall.follow()
    assert month(result) == "2032-01" and 20 <= wall.passed < 20.5
    assert not {"waiting", "note"} & result.keys()
    assert len(wall.ctx.calls) == 1


def test_a_menu_that_never_comes_gives_the_buttons_back_after_thirty_seconds(monkeypatch: pytest.MonkeyPatch) -> None:
    wall = Wall(monkeypatch)
    result = wall.tap()
    rounds = 0
    while "waiting" in result:
        assert result["note"] == WAITING["note"]
        result = wall.follow()
        rounds += 1
    assert result == {**wall.ctx.run("read"), **LOST}
    assert 30 <= wall.passed < 30.5 and rounds == 2
    assert len(wall.ctx.calls) == 1
    # A display that opens Lunch afterwards did not ask, and is told nothing.
    assert not {"waiting", "note"} & wall.ctx.run("read").keys()
    # Asking again is the person's own tap. The late first answer ends on the same month.
    wall.ctx.move = (2032, 1)
    assert month(wall.tap()) == "2032-01"
    assert [call[3] for call in wall.ctx.calls] == [wall.ctx.calls[0][3]] * 2


def test_a_second_tap_is_refused_on_every_display_until_the_menu_is_there(monkeypatch: pytest.MonkeyPatch) -> None:
    wall = Wall(monkeypatch)
    wall.tap()
    for direction in ("next", "previous"):
        with pytest.raises(ValueError, match="^busy$"):
            wall.tap(direction)
    # A display that opens Lunch now is told at once, and the settings open.
    before = wall.at
    assert wall.ctx.run("read") == wall.ctx.run("read") | WAITING
    assert "choices" in wall.ctx.run("settings")
    assert wall.at == before
    assert len(wall.ctx.calls) == 1


def test_a_refresh_in_between_is_not_taken_for_the_menu(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = Context()
    # October was browsed to. November was sent for, and a refresh publishes December first.
    ctx.publish(2031, 10, "9" * 24, "a" * 24)
    wall = Wall(monkeypatch, ctx)
    wall.after(3, lambda: ctx.publish(2031, 12, "a" * 24, "b" * 24))
    wall.after(6, lambda: ctx.publish(2031, 11, "8" * 24, "7" * 24))
    result = wall.tap()
    assert month(result) == "2031-11" and 6 <= wall.passed < 6.5
    assert len(ctx.calls) == 1


def test_a_source_that_fails_for_a_moment_does_not_end_the_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    wall = Wall(monkeypatch)
    ctx = wall.ctx
    wall.after(2, lambda: ctx.states.update({MENU: "error"}))
    wall.after(5, january(ctx))
    wall.after(5, lambda: ctx.states.update({MENU: "ok"}))
    assert month(wall.tap()) == "2032-01"


def test_a_lost_source_or_link_ends_the_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    wall = Wall(monkeypatch)
    wall.after(2, lambda: wall.ctx.states.update({MENU: "error"}))
    with pytest.raises(ValueError, match="^unavailable$"):
        wall.tap()
    assert 11 <= wall.passed < 11.5
    wall.ctx.states[MENU] = "ok"
    wall.after(13, lambda: setattr(wall.ctx, "live", False))
    with pytest.raises(ValueError, match="^unavailable$"):
        wall.follow()
    assert 13 <= wall.passed < 13.5
    assert len(wall.ctx.calls) == 1


def test_a_school_that_is_gone_ends_the_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    wall = Wall(monkeypatch)

    def leave() -> None:
        wall.ctx.states[SELECTION] = '["South"]'
        wall.ctx.schools[:] = [row for row in wall.ctx.schools if row["name"] != "North"]

    wall.after(4, leave)
    result = wall.tap()
    assert [row["title"] for row in result["months"]] == ["South"]
    assert not {"waiting", "note"} & result.keys()


def test_a_command_that_was_not_sent_leaves_nothing_to_wait_for(monkeypatch: pytest.MonkeyPatch) -> None:
    wall = Wall(monkeypatch)
    wall.ctx.failure = ValueError("unavailable")
    with pytest.raises(ValueError, match="^unavailable$"):
        wall.tap()
    assert wall.ctx.calls == [] and "waiting" not in wall.ctx.run("read")


def test_a_menu_that_comes_after_all_is_shown_and_ends_the_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    wall = Wall(monkeypatch)
    result = wall.tap()
    while "waiting" in result:
        result = wall.follow()
    assert result["note"] == LOST["note"]
    january(wall.ctx)()
    for later in (wall.ctx.run("read"), wall.follow()):
        assert month(later) == "2032-01" and not {"waiting", "note"} & later.keys()
    assert len(wall.ctx.calls) == 1


def test_a_refused_command_fails_at_once_and_leaves_nothing_to_wait_for(monkeypatch: pytest.MonkeyPatch) -> None:
    wall = Wall(monkeypatch)
    wall.ctx.dispatched = True
    wall.ctx.failure = Refused("unconfirmed")
    with pytest.raises(ValueError, match="^rejected$"):
        wall.tap()
    assert wall.passed == 0 and not {"waiting", "note"} & wall.ctx.run("read").keys()
    # The next tap is a new one.
    wall.ctx.failure = None
    wall.ctx.move = (2032, 1)
    assert month(wall.tap()) == "2032-01"


def test_a_lost_answer_is_watched_and_never_sent_again(monkeypatch: pytest.MonkeyPatch) -> None:
    wall = Wall(monkeypatch)
    ctx = wall.ctx

    async def lost(*args: Any, **kwargs: Any) -> dict[str, Any]:
        ctx.calls.append(args[:4])
        ctx.dispatched = True
        raise ValueError("unconfirmed")

    monkeypatch.setattr(ctx, "call", lost)
    wall.after(7, january(ctx))
    assert month(wall.tap()) == "2032-01"
    assert len(ctx.calls) == 1


def test_a_slow_save_confirms_within_the_answer_and_is_never_sent_again(monkeypatch: pytest.MonkeyPatch) -> None:
    wall = Wall(monkeypatch)
    revision = wall.ctx.revision()
    wall.after(8, lambda: wall.ctx.states.update({SELECTION: '["South"]'}))
    result = wall.ctx.run("save", revision=revision, indices=[1])
    assert [row["selected"] for row in result["choices"]] == [False, True]
    assert 8 <= wall.passed < 8.5
    with pytest.raises(ValueError, match="^unconfirmed$"):
        wall.ctx.run("save", revision=wall.ctx.revision(), indices=[0, 1])
    assert 19 <= wall.passed < 19.5
    assert len(wall.ctx.calls) == 2


def test_only_a_read_can_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    wall = Wall(monkeypatch)
    for op, wait in (("read", False), ("read", 1), ("read", None), ("settings", True)):
        with pytest.raises(ValueError, match="^rejected$"):
            wall.ctx.run(op, wait=wait)
    # With nothing on its way there is nothing to wait for.
    assert wall.follow() == wall.ctx.run("read") and wall.passed == 0
    assert lunch.SHARED == {"read", "settings"}
