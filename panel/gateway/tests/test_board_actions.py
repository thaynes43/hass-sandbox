"""Board card actions (OP1417). Every frame, name and automation state here is made up."""

from __future__ import annotations

import ast
import asyncio
import copy
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from panel_gateway import board_actions as board
from panel_gateway.board_frame import board_frame, cell_codes, valid_frame
from panel_gateway.board_status import board_field

NOW = 1_800_000_000.0
APPS = Path(__file__).resolve().parents[3] / "appdaemon/apps/vestaboard_apps"
HELLO = ("MADE UP" + "a" * 3).ljust(132)
OTHER = "ANOTHER".ljust(132)
ALL = {"sort": "new", "creator": "", "stars": "0"}


def grid(frame: str) -> list[list[int]]:
    return cell_codes(frame)


def saved(key: str, name: str, frame: str = HELLO, **extra: Any) -> dict[str, Any]:
    return {
        "frame_id": key, "characters": grid(frame), "creator": "Someone", "created_at": NOW - 10, "rating": 3,
        "name": name, "category": "message", "template": None, "refresh_interval_minutes": None, **extra,
    }


def automation(key: str, on: bool = True, **config: Any) -> dict[str, Any]:
    return {
        "id": key, "name": "Raw name", "description": "Raw text", "enabled": on, "next_fire_time": NOW + 600.5,
        "preview_frame": json.dumps(grid(HELLO)), "config_schema": {"private": {"type": "text"}},
        "config": {"ttl_minutes": 10, "should_expire": True, "private": "keep out", **config},
    }


class Context:
    def __init__(self) -> None:
        self.states = {board.CONFIGURATION: "ok"}
        self.library: list[Any] = [saved("id-one", "First"), saved("id-two", "Picture", OTHER, category="art", created_at=NOW)]
        self.published: dict[str, Any] = {
            "creators": ["Ada", "Someone", "Anonymous"],
            "current_frame": json.dumps(grid(OTHER)), "current_frame_id": None, "current_frame_write": None, "current_source": "calendar_clock", "sleeping": False, "ai_art_preview": None, "ai_studio": None,
            "automations": [
                automation("calendar_clock", ttl_minutes=None, update_interval_minutes=1),
                automation("art_from_library", frequency_min_minutes=60, frequency_max_minutes=240, min_stars=2),
                automation("art_generated_by_ai"), automation("message_generated_by_ai"),
                automation("weather_schedule", time_list=["15:00:00", "07:30:00"]), automation("someone_elses_app"),
            ],
        }
        self.entities = frozenset({board.CONFIGURATION})
        self.now = NOW
        self.live = True
        self.calls: list[tuple[Any, ...]] = []
        self.failure: Exception | None = None

    @property
    def attributes(self) -> dict[str, dict[str, Any]]:
        return {board.CONFIGURATION: {"library": json.dumps(self.library), **self.published}}

    def valid(self) -> bool:
        return self.live

    async def peek(self, entities: frozenset[str]) -> Mapping[str, Any]:
        raise AssertionError("nothing here has live values")

    async def call(self, domain: str, service: str, target: str | None, data: dict[str, Any], *, response: bool = False) -> dict[str, Any]:
        self.calls.append((domain, service, target, data, response))
        if self.failure:
            raise self.failure
        return {"context": {"id": "made-up"}}


def ask(ctx: Context, **body: Any) -> dict[str, Any]:
    return asyncio.run(board.handle(ctx, body))


def refused(ctx: Context, code: str, **body: Any) -> None:
    with pytest.raises(ValueError) as error:
        ask(ctx, **body)
    assert str(error.value) == code
    assert ctx.calls == []


def sent(ctx: Context, **body: Any) -> tuple[str, dict[str, Any]]:
    assert ask(ctx, **body) == {"status": "sent"}
    assert len(ctx.calls) == 1
    domain, service, target, data, response = ctx.calls.pop()
    assert ((domain, service), target, response) == (board.RELAY, None, False)
    assert (domain, service) in board.SERVICES and data.keys() == {"command", "payload"}
    return data["command"], json.loads(data["payload"])


def rev(ctx: Context) -> str:
    return str(ask(ctx, op="read")["board"]["rev"])


def auto(ctx: Context, name: str) -> dict[str, Any]:
    return next(row for row in ask(ctx, op="read")["autos"] if row["auto"] == name)


def item(ctx: Context, category: str = "message") -> dict[str, Any]:
    return dict(ask(ctx, op="library", category=category, page=0, **ALL)["items"][0])


def test_read_reports_screen_values_and_no_source_identifiers() -> None:
    ctx = Context()
    result = ask(ctx, op="read")
    assert result["board"]["frame"] == OTHER and result["board"]["manual"] is False
    assert result["board"]["source"] == "clock"
    assert result["library"] == {"message": 1, "art": 1}
    assert result["grants"] == ["send", "library", "art", "message", "schedule"]
    assert [row["auto"] for row in result["autos"]] == ["clock", "art", "ai-art", "ai-message", "weather"]
    weather = auto(ctx, "weather")
    assert weather["settings"] == {"ttl_minutes": 10, "should_expire": True, "time_list": ["07:30", "15:00"]}
    assert weather["next"] == int(NOW + 600)
    text = json.dumps([result, ask(ctx, op="library", category="message", page=0, **ALL)])
    for private in ("sensor.", "calendar_clock", "id-one", "keep out", "Raw name", "someone_elses"):
        assert private not in text
    assert ctx.calls == []


def test_each_reported_setting_has_its_label_bounds_and_place() -> None:
    ctx = Context()
    number = {"min": 1, "max": 1440, "unit": "min"}
    assert auto(ctx, "art")["fields"] == [
        {"key": "ttl_minutes", "label": "Time on the board", **number},
        {"key": "frequency_min_minutes", "label": "Shortest wait between", **number, "longest": "frequency_max_minutes"},
        {"key": "frequency_max_minutes", "label": "Longest wait between", **number},
        {"key": "min_stars", "label": "Lowest rating", "min": 0, "max": 5, "unit": "stars"},
        {"key": "should_expire", "label": "Leave the board when time ends"},
    ]
    assert [(field["key"], field["label"]) for field in auto(ctx, "weather")["fields"]] == [
        ("time_list", "Show at"), ("ttl_minutes", "Time on the board"), ("should_expire", "Leave the board when time ends"),
    ]
    # A setting the app does not report has no control. Every setting an app may have has a label.
    assert "ttl_minutes" not in {field["key"] for field in auto(ctx, "clock")["fields"]}
    assert board._LABELS.keys() == {"time_list"}.union(*(kind.settings for kind in board._KINDS.values()))
    for row in ask(ctx, op="read")["autos"]:
        assert {field["key"] for field in row["fields"]} == row["settings"].keys()


def test_every_part_of_a_reading_has_the_type_the_screen_relies_on() -> None:
    ctx = Context()
    ctx.library.append(saved("id-odd", "", characters="bad", rating=9, category=None))
    broken = {"ai_art_preview": "broken", "current_frame": "broken", "current_source": "odd_app"}
    for change in ({}, broken, {"current_frame": None, "current_source": None}, {"automations": [None, {"id": 3}, automation("weather_schedule", ttl_minutes="5")]}):
        ctx.published.update(change)
        result = ask(ctx, op="read")
        assert result.keys() == {"board", "library", "creators", "art", "ai", "autos", "stay", "grants"}
        shown = result["board"]
        assert board._TOKEN.fullmatch(shown["rev"]) and type(shown["source"]) is str
        assert type(shown["sleeping"]) is bool and type(shown["manual"]) is bool
        assert shown["frame"] is None or valid_frame(shown["frame"])
        assert result["library"] == {"message": 2, "art": 1}
        assert all(type(text) is str for text in result["grants"] + result["creators"])
        assert ("art" in result["grants"]) is (ctx.published["ai_art_preview"] is None and any(row["auto"] == "ai-art" for row in result["autos"]))
        for row in result["autos"]:
            assert board._TOKEN.fullmatch(row["rev"]) and type(row["on"]) is bool and type(row["name"]) is str
            assert row["next"] is None or type(row["next"]) is int
            assert type(row["about"]) is str and (row["frame"] is None or valid_frame(row["frame"]))
            for field in row["fields"]:
                setting = row["settings"][field["key"]]
                if "min" in field:
                    assert type(setting) is int and field["min"] <= setting <= field["max"]
                elif field["key"] == "time_list":
                    assert setting and all(board._TIME.fullmatch(time) and len(time) == 5 for time in setting)
                else:
                    assert type(setting) is bool
    page = ask(ctx, op="library", category="message", page=0, **ALL)
    assert (page["category"], page["page"], page["pages"]) == ("message", 0, 1)
    odd = next(row for row in page["items"] if row["name"] == "Untitled")
    assert (odd["rating"], odd["frame"], odd["live"]) == (0, None, None)
    for row in page["items"]:
        assert board._TOKEN.fullmatch(row["item"]) and row["name"] and row["live"] is None
        assert type(row["rating"]) is int and (row["frame"] is None or valid_frame(row["frame"]))


@pytest.mark.parametrize("change", [
    lambda c: setattr(c, "live", False),
    lambda c: setattr(c, "entities", frozenset()),
    lambda c: c.states.update({board.CONFIGURATION: "unavailable"}),
    lambda c: c.states.clear(),
    lambda c: c.published.pop("sleeping"),
    lambda c: c.published.pop("current_source"),
    lambda c: c.published.pop("current_frame"),
    lambda c: c.published.update(current_frame=None, current_source="none"),  # before controller sync
    lambda c: c.published.update(current_source=None),
    lambda c: c.published.update(current_source=board_field("current_source", "user")),
    lambda c: c.published.update(sleeping=board_field("sleeping", False)),
])
def test_a_missing_publisher_or_lost_session_is_unavailable(change: Any) -> None:
    ctx = Context()
    current, chosen, clock = rev(ctx), item(ctx), auto(ctx, "clock")
    change(ctx)
    refused(ctx, "unavailable", op="read")
    refused(ctx, "unavailable", op="send", rev=current, frame=HELLO, minutes=5, stay=False)
    refused(ctx, "unavailable", op="delete", item=chosen["item"])
    refused(ctx, "unavailable", op="toggle", auto="clock", rev=clock["rev"], on=False)


UNMAPPED = json.dumps([[43] + [0] * 21] + [[0] * 22] * 5)  # a code without a tile


@pytest.mark.parametrize("raw", [None, "broken", "[]"])
@pytest.mark.parametrize(("source", "manual"), [("external", False), ("calendar_clock", False), ("user", True)])
def test_a_frame_that_cannot_be_drawn_hides_the_picture_and_not_the_controls(raw: str | None, source: str, manual: bool) -> None:
    ctx = Context()
    grants = ask(ctx, op="read")["grants"]
    ctx.published.update(current_frame=raw, current_source=source)
    read = ask(ctx, op="read")
    assert (read["board"]["frame"], read["board"]["manual"]) == (None, manual)
    assert read["grants"] == grants
    assert sent(ctx, op="send", rev=read["board"]["rev"], frame=HELLO, minutes=5, stay=False)[0] == "push_frame"
    assert sent(ctx, op="show", auto="clock", rev=auto(ctx, "clock")["rev"], board=read["board"]["rev"])[0] == "preview_automation"


def test_one_code_without_a_tile_hides_only_that_flap() -> None:
    ctx = Context()
    ctx.published.update(current_source="user", current_frame=json.dumps([[0] * 22] * 6))
    empty = ask(ctx, op="read")["board"]
    ctx.published.update(current_frame=UNMAPPED)
    assert ask(ctx, op="read")["board"] == {**empty, "rev": rev(ctx)}
    # It looks the same and is another message, so what was written over the first is not sent.
    refused(ctx, "conflict", op="send", rev=empty["rev"], frame=HELLO, minutes=5, stay=False)


def test_a_degree_sign_is_sent_and_read_as_its_tile() -> None:
    ctx = Context()
    shed = "SHED 27°".ljust(132)
    payload = sent(ctx, op="send", rev=rev(ctx), frame=shed, minutes=5, stay=False)[1]
    assert payload["frame"][0][:9] == [19, 8, 5, 4, 0, 28, 33, 62, 0]
    ctx.library = [saved("id-shed", "Shed", characters=payload["frame"])]
    assert item(ctx)["frame"] == shed


def test_a_message_that_cannot_be_drawn_is_never_replaced_unseen() -> None:
    ctx = Context()
    seen = rev(ctx)
    ctx.published.update(current_frame="broken", current_source="user")
    refused(ctx, "conflict", op="send", rev=seen, frame=HELLO, minutes=5, stay=False)
    seen = rev(ctx)
    ctx.published.update(current_frame=UNMAPPED)
    refused(ctx, "conflict", op="send", rev=seen, frame=HELLO, minutes=5, stay=False)


def test_an_explicitly_idle_controller_accepts_a_message() -> None:
    ctx = Context()
    ctx.published.update(current_source=None, current_frame=None)
    idle = ask(ctx, op="read")["board"]
    assert (idle["frame"], idle["source"], idle["manual"]) == (None, "", False)
    sent(ctx, op="send", rev=idle["rev"], frame=HELLO, minutes=5, stay=False)


@pytest.mark.parametrize("library", ["{", "null", '"text"', "[" * 5000, "x" * (board.FIELD_LIMITS["library"] + 1)])
def test_a_broken_library_leaves_the_editor_working(library: str) -> None:
    ctx = Context()

    class Broken(Context):
        @property
        def attributes(self) -> dict[str, dict[str, Any]]:
            return {board.CONFIGURATION: {"library": library, **self.published}}

    ctx = Broken()
    result = ask(ctx, op="read")
    assert result["library"] is None and "library" not in result["grants"]
    refused(ctx, "unavailable", op="library", category="message", page=0, **ALL)
    # Without the library a repeated name cannot be ruled out.
    refused(ctx, "unavailable", op="save", frame=HELLO, name="New", creator="Ada", category="message", rating=0)
    sent(ctx, op="send", rev=rev(ctx), frame=HELLO, minutes=5, stay=False)


def test_send_carries_exactly_the_previewed_cells() -> None:
    ctx = Context()
    command, payload = sent(ctx, op="send", rev=rev(ctx), frame=HELLO, minutes=30, stay=False)
    assert command == "push_frame"
    assert payload == {"frame": grid(HELLO), "ttl_minutes": 30, "should_expire": True, "own_time": True}
    assert board_frame(json.dumps(payload["frame"])) == HELLO
    assert sent(ctx, op="send", rev=rev(ctx), frame=HELLO, minutes=30, stay=True)[1]["should_expire"] is False


@pytest.mark.parametrize("patch", [
    {"frame": " " * 132}, {"frame": HELLO[1:]}, {"frame": HELLO + " "}, {"frame": HELLO.lower()}, {"frame": None},
    {"frame": grid(HELLO)}, {"frame": "{sensor.private}".ljust(132)}, {"frame": HELLO[:-1] + "\n"},
    {"minutes": 0}, {"minutes": 1441}, {"minutes": True}, {"minutes": 5.0}, {"minutes": "5"}, {"minutes": None},
    {"stay": 1}, {"stay": None}, {"rev": ""}, {"rev": None}, {"rev": "A" * 24}, {"rev": ["0" * 24]},
    {"template": "{sensor.private}"}, {"service": "script.other"}, {"op": "push_frame"}, {"op": ["send"]}, {"op": None},
])
def test_send_refuses_anything_but_the_exact_request(patch: dict[str, Any]) -> None:
    ctx = Context()
    refused(ctx, "rejected", **{"op": "send", "rev": rev(ctx), "frame": HELLO, "minutes": 5, "stay": False, **patch})


def test_every_operation_needs_its_exact_keys() -> None:
    ctx = Context()
    for op, keys in board._KEYS.items():
        refused(ctx, "rejected", op=op, **dict.fromkeys(keys), extra=1)
        if keys:
            refused(ctx, "rejected", op=op, **dict.fromkeys(sorted(keys)[1:]))
    bodies: tuple[Any, ...] = (None, [], "read")
    for body in bodies:
        with pytest.raises(ValueError, match="^rejected$"):
            asyncio.run(board.handle(ctx, body))


def test_a_clock_tick_keeps_the_revision_and_a_new_message_changes_it() -> None:
    ctx = Context()
    before = rev(ctx)
    ctx.published["current_frame"] = json.dumps(grid(HELLO))
    assert rev(ctx) == before
    ctx.published["current_source"] = "user"
    first = rev(ctx)
    assert ask(ctx, op="read")["board"]["source"] == "manual"
    assert first != before and ask(ctx, op="read")["board"]["manual"] is True
    refused(ctx, "conflict", op="send", rev=before, frame=HELLO, minutes=5, stay=False)
    ctx.published["current_frame"] = json.dumps(grid(OTHER))
    refused(ctx, "conflict", op="send", rev=first, frame=HELLO, minutes=5, stay=False)
    current = rev(ctx)
    ctx.published["sleeping"] = True
    refused(ctx, "conflict", op="send", rev=current, frame=HELLO, minutes=5, stay=False)


def test_a_saved_item_is_sent_by_its_own_record() -> None:
    ctx = Context()
    chosen = item(ctx)
    assert sent(ctx, op="send_saved", rev=rev(ctx), item=chosen["item"], minutes=15) == (
        "push_library_frame", {"frame_id": "id-one", "ttl_minutes": 15, "own_time": True})
    ctx.library[0]["characters"] = grid("CHANGED".ljust(132))
    refused(ctx, "conflict", op="send_saved", rev=rev(ctx), item=chosen["item"], minutes=15)
    refused(ctx, "rejected", op="send_saved", rev=rev(ctx), item="id-one", minutes=15)


def test_new_values_in_a_message_keep_the_revision_and_another_message_does_not() -> None:
    ctx = Context()
    ctx.published.update(current_source="user", current_frame_id="made-up-one")
    writing = rev(ctx)
    ctx.published["current_frame"] = json.dumps(grid("SHED 71".ljust(132)))
    assert sent(ctx, op="send", rev=writing, frame=HELLO, minutes=5, stay=False)[0] == "push_frame"
    # Somebody else's message is another one, also when it shows the same.
    ctx.published["current_frame_id"] = "made-up-two"
    refused(ctx, "conflict", op="send", rev=writing, frame=HELLO, minutes=5, stay=False)
    # Without an ID it still counts by what it says.
    for nothing in (None, "", 7, "external"):
        ctx.published["current_frame_id"] = nothing
        before = rev(ctx)
        ctx.published["current_frame"] = json.dumps(grid(f"SHED {nothing}".upper().ljust(132)))
        assert rev(ctx) != before
    # What another app put on the board has one ID for all of it, so two after each other count by what they say.
    ctx.published.update(current_source="external", current_frame_id="external", current_frame=json.dumps(grid(HELLO)))
    writing = rev(ctx)
    ctx.published["current_frame"] = json.dumps(grid(OTHER))
    refused(ctx, "conflict", op="send", rev=writing, frame=HELLO, minutes=5, stay=False)
    # An automation counts by its source alone, as before.
    ctx.published.update(current_source="calendar_clock", current_frame_id="three")
    before = rev(ctx)
    ctx.published["current_frame_id"] = "four"
    assert rev(ctx) == before
    assert "made-up" not in json.dumps(ask(ctx, op="read"))


def test_an_item_the_screen_cannot_preview_is_never_sent() -> None:
    ctx = Context()
    unknown = grid(HELLO)
    unknown[0][0] = 43
    ctx.library = [saved("id-odd", "Odd", characters=unknown)]
    odd = item(ctx)
    assert odd["frame"] is None
    refused(ctx, "rejected", op="send_saved", rev=rev(ctx), item=odd["item"], minutes=5)
    ctx.library = [saved("id-blank", "Blank", " " * 132)]
    refused(ctx, "rejected", op="send_saved", rev=rev(ctx), item=item(ctx)["item"], minutes=5)
    ctx.library = [saved("id-live", "Live", " " * 132, template="LOAD {sensor.made_up}")]
    assert item(ctx)["words"]["text"].startswith("LOAD [")
    sent(ctx, op="send_saved", rev=rev(ctx), item=item(ctx)["item"], minutes=5)


def test_library_pages_are_bounded_and_malformed_rows_are_left_out() -> None:
    ctx = Context()
    ctx.library = [saved(f"id-{at}", f"Item {at}", created_at=NOW + at) for at in range(19)] + [None, {}, {"frame_id": 3}]
    first = ask(ctx, op="library", category="message", page=0, **ALL)
    assert (first["pages"], len(first["items"]), first["items"][0]["name"]) == (3, 8, "Item 18")
    last = ask(ctx, op="library", category="message", page=99, **ALL)
    assert (last["page"], len(last["items"])) == (2, 3)
    assert ask(ctx, op="library", category="art", page=0, **ALL)["items"] == []
    for category, page in (("other", 0), ("message", -1), ("message", True), (["art"], 0)):
        refused(ctx, "rejected", op="library", category=category, page=page, **ALL)


def test_save_edit_and_delete() -> None:
    ctx = Context()
    fresh = "NEW".ljust(132)
    new = {"op": "save", "frame": fresh, "name": "New", "creator": "Ada", "category": "message", "rating": 0}
    command, payload = sent(ctx, **new | {"name": "Café 🎉", "category": "art", "rating": 4})
    assert (command, payload) == ("save_frame", {
        "frame": grid(fresh), "name": "Café 🎉", "creator": "Ada", "rating": 4, "category": "art"})
    # The app would rename the item that already holds these cells, or drop a repeated name.
    refused(ctx, "conflict", **new | {"frame": HELLO})
    refused(ctx, "conflict", **new | {"name": "fIRST"})
    for name in ("", " First", "a\nb", "x" * 101, None, 4, "\u200b"):
        refused(ctx, "rejected", **new | {"name": name})
    for creator in ("", "Anonymous", "Nobody", None, ["Ada"]):
        refused(ctx, "rejected", **new | {"creator": creator})
    # Who made an item already is known, also when the app no longer offers the name: the AI's artwork, somebody who left.
    refused(ctx, "rejected", **new | {"creator": "AI"})
    ctx.library.append(saved("ai", "Drawn", frame="DRAWN".ljust(132), creator="AI", category="art"))
    assert sent(ctx, **new | {"creator": "AI"})[1]["creator"] == "AI"
    chosen = item(ctx)["item"]
    change = {"op": "edit", "item": chosen, "frame": None, "name": "First", "creator": "Someone", "rating": 5}
    assert sent(ctx, **change) == ("update_frame", {"frame_id": "id-one", "name": "First", "rating": 5})
    # The cells and the creator go along only when they are changed.
    assert sent(ctx, **change | {"frame": fresh, "creator": "Guest"}) == (
        "update_frame", {"frame_id": "id-one", "name": "First", "rating": 5, "creator": "Guest", "frame": grid(fresh), "template": None, "refresh_interval_minutes": None})
    refused(ctx, "conflict", **change | {"name": "picture"})
    for wrong in ({"rating": 6}, {"creator": "Nobody"}, {"frame": " " * 132}, {"frame": "short"}):
        refused(ctx, "rejected", **change | wrong)
    assert sent(ctx, op="move", item=chosen) == ("move_frame", {"frame_id": "id-one", "category": "art"})
    assert sent(ctx, op="move", item=item(ctx, "art")["item"]) == ("move_frame", {"frame_id": "id-two", "category": "message"})
    assert sent(ctx, op="delete", item=chosen) == ("delete_frame", {"frame_id": "id-one"})
    ctx.library[0]["rating"] = 1
    refused(ctx, "conflict", op="delete", item=chosen)


def test_new_cells_of_an_item_with_live_values_never_leave_the_old_text_beside_them() -> None:
    ctx = Context()
    ctx.library = [saved("id-live", "Live", template="LOAD {sensor.made_up}")]
    change = {"op": "edit", "item": item(ctx)["item"], "name": "Load", "creator": "Someone", "rating": 3}
    # The board would fill in the old text and show that. Without a live part it is a plain message from now on.
    assert sent(ctx, **change, frame=OTHER) == ("update_frame", {
        "frame_id": "id-live", "name": "Load", "rating": 3, "frame": grid(OTHER), "template": None, "refresh_interval_minutes": None,
    })
    assert sent(ctx, **change, frame=None) == ("update_frame", {"frame_id": "id-live", "name": "Load", "rating": 3})


def test_a_write_is_there_when_the_library_has_exactly_that_item() -> None:
    ctx = Context()
    first = {"op": "saved", "name": "First", "creator": "Someone", "category": "message", "rating": 3, "frame": None}
    assert ask(ctx, **first) == {"saved": True} == ask(ctx, **first | {"frame": HELLO})
    for other in ({"name": "Fir"}, {"creator": "Ada"}, {"category": "art"}, {"rating": 4}, {"frame": OTHER}):
        assert ask(ctx, **first | other) == {"saved": False}, other
    ctx.library[0]["name"] = None
    assert ask(ctx, **first | {"name": "Untitled"}) == {"saved": True}
    ctx.library = []
    assert ask(ctx, **first) == {"saved": False}


def test_the_library_is_ordered_and_narrowed_as_on_the_card() -> None:
    ctx = Context()
    ctx.library = [
        saved("a", "Oldest", created_at=NOW - 200 * 86400, creator="Someone", rating=1),
        saved("b", "Middle", created_at=NOW - 3 * 86400, creator="ada", rating=5),
        saved("c", "Newest", created_at=NOW - 7200, creator="Anonymous", rating=0),
        saved("d", "Second", created_at=NOW - 86400, creator="Ada", rating=5, template="LOAD {sensor.made_up}"),
        saved("e", "Undated", created_at=None, creator=None, rating=5, category="art"),
    ]

    def names(**wanted: str) -> list[str]:
        return [row["name"] for row in ask(ctx, op="library", category="message", page=0, **ALL | wanted)["items"]]

    assert names() == ["Newest", "Second", "Middle", "Oldest"]
    assert names(sort="old") == ["Oldest", "Middle", "Second", "Newest"]
    assert names(sort="best") == ["Second", "Middle", "Oldest", "Newest"]
    assert names(sort="by") == ["Second", "Middle", "Newest", "Oldest"]
    assert names(stars="5") == ["Second", "Middle"] and names(stars="1", creator="Someone") == ["Oldest"]
    # Someone without a name is a guest, however that was saved. A name that is gone hides nothing.
    assert names(creator="Guest") == ["Newest"] and names(creator="Gone") == names()
    page = ask(ctx, op="library", category="message", page=0, sort="best", creator="Gone", stars="2")
    assert [(row["key"], row["label"], row["value"]) for row in page["filters"]] == [
        ("sort", "Order", "best"), ("creator", "Creator", ""), ("stars", "Rating", "2")]
    assert page["filters"][0]["options"] == [("new", "Newest"), ("old", "Oldest"), ("best", "Top rated"), ("by", "By creator")]
    assert page["filters"][1]["options"] == [
        ("", "All creators"), ("Ada", "Ada"), ("Someone", "Someone"), ("Guest", "Guest"), ("ada", "ada")]
    assert page["filters"][2]["options"] == [
        ("0", "Any rating"), ("1", "1 ★ and up"), ("2", "2 ★ and up"), ("3", "3 ★ and up"), ("4", "4 ★ and up"), ("5", "5 ★")]
    assert [row["note"] for row in ask(ctx, op="library", category="message", page=0, **ALL)["items"]] == [
        "Guest · 2 hours ago · Not rated", "Ada · 1 day ago · 5 ★ · live values", "ada · 3 days ago · 5 ★", "Someone · Jun 29, 2026 · 1 ★"]
    assert ask(ctx, op="library", category="art", page=0, **ALL)["items"][0]["note"] == "Guest · 5 ★"
    for wrong in ({"sort": "name"}, {"sort": ["new"]}, {"stars": "6"}, {"stars": 0}, {"stars": "01"}, {"creator": None}):
        refused(ctx, "rejected", op="library", category="message", page=0, **ALL | wrong)


@pytest.mark.parametrize("names", [None, "", "{", 7, {"Ada": 1}])
def test_without_a_list_of_people_an_item_is_from_a_guest(names: Any) -> None:
    ctx = Context()
    ctx.published["creators"] = names
    assert ask(ctx, op="read")["creators"] == ["Guest"]


def test_each_automation_shows_its_own_example_and_says_what_it_does() -> None:
    ctx = Context()
    assert (auto(ctx, "clock")["about"], auto(ctx, "clock")["frame"]) == ("Raw text", HELLO)
    for preview, about in ((None, None), ("{", "a\nb"), (json.dumps(grid(" " * 132)), 7), ("[]", "x" * 201)):
        ctx.published["automations"] = [automation("calendar_clock") | {"preview_frame": preview, "description": about}]
        assert (auto(ctx, "clock")["about"], auto(ctx, "clock")["frame"]) == ("", None)
    # An example that moves with the time does not make the settings out of date.
    first = auto(ctx, "clock")["rev"]
    ctx.published["automations"][0]["preview_frame"] = json.dumps(grid(OTHER))
    assert auto(ctx, "clock")["rev"] == first


def test_the_payload_survives_ha_reading_it_as_a_python_literal() -> None:
    ctx = Context()
    ask(ctx, op="save", frame="NEW".ljust(132), name='Say "hi" \\ 🎉', creator="Ada", category="art", rating=0)
    raw = ctx.calls[0][3]["payload"]
    assert ast.literal_eval(raw)["name"] == json.loads(raw)["name"] == 'Say "hi" \\ 🎉'


def test_ai_art_is_a_preview_until_it_is_sent() -> None:
    ctx = Context()
    assert sent(ctx, op="art", art=None, subject="a red kite") == ("generate_art", {"subject": "a red kite"})
    preview = {"characters": json.dumps(grid(HELLO)), "subject": "a red kite", "generated_at": NOW}
    ctx.published["ai_art_preview"] = json.dumps(preview)
    art = ask(ctx, op="read")["art"]
    assert (art["frame"], art["subject"]) == (HELLO, "a red kite")
    refused(ctx, "conflict", op="art", art=None, subject="a boat")
    refused(ctx, "conflict", op="art_clear", art="0" * 24)
    refused(ctx, "rejected", op="art_clear", art=None)
    for subject in ("", " a", "a\nb", "x" * 121, None):
        refused(ctx, "rejected", op="art", art=art["token"], subject=subject)
    assert sent(ctx, op="art_clear", art=art["token"]) == ("clear_art_preview", {})
    ctx.published["ai_art_preview"] = json.dumps({**preview, "characters": json.dumps(grid(" " * 132))})
    assert ask(ctx, op="read")["art"]["frame"] is None


@pytest.mark.parametrize("bad", [None, "null", "{", "{}", "x" * 4097])
def test_a_lost_preview_does_not_authorize_replacement_or_discard(bad: str | None) -> None:
    ctx = Context()
    if bad is None:
        ctx.published.pop("ai_art_preview")
    else:
        ctx.published["ai_art_preview"] = bad
    result = ask(ctx, op="read")
    assert "art" not in result["grants"] and "send" in result["grants"]
    refused(ctx, "unavailable", op="art", art=None, subject="a boat")
    refused(ctx, "unavailable", op="art_clear", art="0" * 24)


def test_ai_needs_its_own_app() -> None:
    ctx = Context()
    current = rev(ctx)
    assert sent(ctx, op="message", rev=current) == ("generate_ai_message", {})
    refused(ctx, "conflict", op="message", rev="0" * 24)
    ctx.published["automations"] = []
    assert ask(ctx, op="read")["grants"] == ["send", "library"]
    refused(ctx, "unavailable", op="message", rev=current)
    refused(ctx, "unavailable", op="art", art=None, subject="a boat")


def test_automations_change_only_from_the_state_that_was_read() -> None:
    ctx = Context()
    clock = auto(ctx, "clock")
    assert sent(ctx, op="toggle", auto="clock", rev=clock["rev"], on=False) == (
        "toggle_automation", {"automation_id": "calendar_clock", "enabled": False})
    refused(ctx, "rejected", op="toggle", auto="clock", rev=clock["rev"], on=True)
    refused(ctx, "rejected", op="toggle", auto="clock", rev=clock["rev"], on=0)
    assert sent(ctx, op="show", auto="clock", rev=clock["rev"], board=rev(ctx)) == (
        "preview_automation", {"automation_id": "calendar_clock"})
    refused(ctx, "conflict", op="show", auto="clock", rev=clock["rev"], board="0" * 24)
    for name in ("calendar_clock", "someone_elses_app", "", None, ["clock"]):
        refused(ctx, "rejected", op="toggle", auto=name, rev=clock["rev"], on=False)
    refused(ctx, "unavailable", op="toggle", auto="holidays", rev=clock["rev"], on=False)
    ctx.published["automations"][0]["next_fire_time"] = NOW + 5
    assert auto(ctx, "clock")["rev"] == clock["rev"]
    ctx.published["automations"][0]["enabled"] = False
    refused(ctx, "conflict", op="toggle", auto="clock", rev=clock["rev"], on=False)


def test_settings_are_typed_bounded_and_ordered() -> None:
    ctx = Context()
    art, weather = auto(ctx, "art")["rev"], auto(ctx, "weather")["rev"]
    assert sent(ctx, op="settings", auto="art", rev=art, set={"min_stars": 0, "should_expire": False}) == (
        "set_automation_config", {"automation_id": "art_from_library", "config": {"min_stars": 0, "should_expire": False}})
    assert sent(ctx, op="settings", auto="weather", rev=weather, set={"time_list": ["18:05", "06:00"]})[1]["config"] == {
        "time_list": ["06:00:00", "18:05:00"]}
    invalid: tuple[Any, ...] = (
        {}, None, [], {"enabled": False}, {"private": 1}, {"automation_id": "calendar_clock"}, {"min_stars": 6}, {"min_stars": True},
        {"ttl_minutes": None}, {"ttl_minutes": 0}, {"should_expire": 1}, {"time_list": ["06:00"]},
        # Checked against the published other half of the pair.
        {"frequency_min_minutes": 241}, {"frequency_max_minutes": 59}, {"frequency_min_minutes": 5, "frequency_max_minutes": 4},
    )
    for changes in invalid:
        refused(ctx, "rejected", op="settings", auto="art", rev=art, set=changes)
    for times in ([], ["6:00"], ["24:00"], ["06:00", "06:00:00"], [600], "06:00", ["06:00\n"], [f"{hour:02}:00" for hour in range(13)]):
        refused(ctx, "rejected", op="settings", auto="weather", rev=weather, set={"time_list": times})


def test_authorization_is_checked_at_dispatch_and_after_the_reply() -> None:
    class Expiring(Context):
        remaining = 0

        def valid(self) -> bool:
            self.remaining -= 1
            return self.remaining >= 0

    ctx = Expiring()
    ctx.remaining = 1
    request = {"op": "send", "rev": rev(ctx), "frame": HELLO, "minutes": 5, "stay": False}
    ctx.remaining = 1
    refused(ctx, "unavailable", **request)
    ctx.remaining = 2
    with pytest.raises(ValueError, match="^unconfirmed$"):
        ask(ctx, **request)
    assert len(ctx.calls) == 1


def test_a_failed_call_is_not_retried_and_says_nothing_more() -> None:
    for failure, code in ((ValueError("rejected"), "rejected"), (ValueError("unavailable"), "unconfirmed"), (ValueError("script.private failed"), "unconfirmed")):
        ctx = Context()
        current = rev(ctx)
        ctx.failure = failure
        with pytest.raises(ValueError) as error:
            ask(ctx, op="send", rev=current, frame=HELLO, minutes=5, stay=False)
        assert str(error.value) == code and error.value.__cause__ is None and len(ctx.calls) == 1


def test_reading_and_refusing_leave_the_cache_alone() -> None:
    ctx = Context()
    before = copy.deepcopy(ctx.published)
    ask(ctx, op="read")
    refused(ctx, "rejected", op="settings", auto="weather", rev=auto(ctx, "weather")["rev"], set={"time_list": []})
    assert ctx.published == before


# The deployed apps. A changed command, bound or ID there must fail here first.


def _literal(node: ast.expr | None) -> Any:
    assert node is not None
    return ast.literal_eval(node)


def test_commands_and_relay_match_the_configuration_app() -> None:
    source = (APPS / "vestaboard_configuration/vestaboard_configuration_app.py").read_text()
    tree = ast.parse(source)
    dispatch = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "_dispatch_command")
    handlers = next(n for n in ast.walk(dispatch) if isinstance(n, ast.Dict))
    assert board._COMMANDS <= {_literal(key) for key in handlers.keys if key}
    assert f'RELAY_SCRIPT_ID = "{board.RELAY[1]}"' in source
    assert f'SENSOR_ENTITY = "{board.CONFIGURATION}"' in source
    assert board.FIELDS == {board.CONFIGURATION: frozenset(Context().attributes[board.CONFIGURATION])}
    publisher = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "_publish_status")
    attrs = next(n.value for n in ast.walk(publisher) if isinstance(n, ast.Assign)
                 and isinstance(n.targets[0], ast.Name) and n.targets[0].id == "attrs")
    assert isinstance(attrs, ast.Dict)
    assert board.FIELDS[board.CONFIGURATION] <= {_literal(k) for k in attrs.keys if k}


def test_settings_match_each_apps_schema() -> None:
    production = (APPS.parent / "apps-prod.yaml").read_text()
    modules = {
        "clock": "calendar_clock/calendar_clock", "messages": "messages_from_library/messages_from_library",
        "art": "art_from_library/art_from_library", "ai-art": "ai_art_generator/ai_art_generator",
        "ai-message": "ai_message_generator/ai_message_generator", "family": "calendar_summary/calendar_summary",
        "hot-tub": "calendar_summary/calendar_summary", "holidays": "calendar_summary/calendar_summary",
        "weather": "weather_schedule/weather_schedule",
    }
    assert modules.keys() == board._KINDS.keys()
    for name, module in modules.items():
        kind = board._KINDS[name]
        assert f"\n{kind.id}:\n" in production
        tree = ast.parse((APPS / f"automations/{module}_app.py").read_text())
        method = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "get_config_schema")
        schema = _literal(next(n for n in ast.walk(method) if isinstance(n, ast.Return)).value)
        assert schema.pop("enabled")["type"] == "bool"
        assert (schema.pop("time_list", {}).get("type") == "time_list") is kind.times
        assert {key: (field["min"], field["max"]) if field["type"] == "int" else None for key, field in schema.items()} == dict(kind.settings), name
