"""Offline countdown relay vectors. No Home Assistant, storage or image provider."""

from __future__ import annotations

import asyncio
import json
import random
import re
from copy import deepcopy
from datetime import datetime
from typing import Any

import pytest

from panel_gateway import countdown_actions, photo_reference
from panel_gateway.countdown_actions import FIELDS, SERVICES, TARGETS, handle
from panel_gateway.countdown_rows import compact_countdowns

SENSOR = "sensor.countdown_status"


@pytest.fixture(autouse=True)
def at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without a change to see, the gateway looks once and does not wait."""
    monkeypatch.setattr(countdown_actions, "WAIT", 0)

UID = "12345678-aaaa-4000-8000-123456789abc"
OTHER = "12345678-aaaa-4000-8000-123456789def"


def entry(uid: str = UID) -> dict[str, Any]:
    return {
        "id": uid, "title": "Picnic", "subtitle": "At noon",
        "target_datetime": "2028-02-29T12:00", "countdown_text": "3D 2H 1M",
        "image_prompt": "Sunny\nmeadow", "hidden": False,
        "image_filename": f"{uid}.png", "image_url": f"/local/countdown/images/{uid}.png",
        "image_version": 100, "text_style": {"text_shadow": "false", "title_position_y": "0"},
    }


class Context:
    def __init__(self) -> None:
        self.entities = frozenset({SENSOR})
        self.states = {SENSOR: "idle"}
        self.items = [entry()]
        self.attrs: dict[str, Any] = {"rotation_interval_s": 15, "countdowns": self.items}
        self.attributes = {SENSOR: self.attrs}
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.error = ""
        self.checks = 10
        self.now = datetime(2028, 1, 5, 17, tzinfo=UTC).timestamp()

    def valid(self) -> bool:
        self.checks -= 1
        return self.checks >= 0

    async def call(
        self, domain: str, service: str, target: str | None, data: dict[str, Any],
        *, response: bool = False,
    ) -> dict[str, Any]:
        assert (domain, service, target, response) == ("script", "countdown_relay", None, False)
        assert set(data) == {"command", "payload"}
        self.calls.append((data["command"], json.loads(data["payload"])))
        if self.error:
            raise ValueError(self.error)
        return {"context": {"id": "withheld"}, "response": {"private": "withheld"}}

    def request(self, **body: Any) -> dict[str, Any]:
        return asyncio.run(handle(self, body))

    def read(self) -> dict[str, Any]:
        return self.request(op="read")

    def edit(self, op: str = "edit") -> dict[str, Any]:
        model = self.read()
        row = model["rows"][0]
        body = {"revision": model["revision"], "op": op, "key": row["key"]}
        if op == "delete":
            return dict(body, confirm=True)
        if op == "generate":
            return dict(body, prompt="Tall trees")
        return dict(body, draft=dict(row["draft"], title="New picnic"))


def test_editor_projection_and_private_boundaries() -> None:
    ctx = Context()
    assert FIELDS == {SENSOR: frozenset({"countdowns", "rotation_interval_s"})}
    assert SERVICES == {("script", "countdown_relay")} and not TARGETS
    ctx.items.append(dict(entry(OTHER), private=True, title="Withheld"))
    ctx.items[0]["countdown_text"] = ""
    model = ctx.read()
    assert set(model) == {"revision", "rows", "seconds", "canAdd"}
    row, = model["rows"]
    assert row["expired"] and not row["generating"] and len(row["art"]) == 24
    assert row["draft"] == {
        "title": "Picnic", "subtitle": "At noon", "target": "2028-02-29T12:00",
        "prompt": "Sunny\nmeadow",
        "style": {"size": 50, "titleSize": 24, "titlePosition": 0,
                  "position": 70, "color": "#ffd24a", "shadow": False},
    }
    for value in (SENSOR, UID, OTHER, "Withheld", "/local/", "image_url"):
        assert value not in json.dumps(model)
    assert not ctx.calls
    ctx.items[1].update(private=False, hidden=True)
    assert ctx.read() == model
    ctx.items[0]["image_url"] = entry(OTHER)["image_url"]
    assert ctx.read()["rows"][0]["art"] is None


@pytest.mark.parametrize("op", ["add", "auto", "edit", "generate", "delete", "interval"])
def test_exact_calls_never_confirm_on_ack(op: str) -> None:
    ctx = Context()
    body = ctx.edit()
    payload: dict[str, Any] = {
        "title": "New picnic", "subtitle": "At noon", "target_datetime": "2028-02-29T12:00",
        "image_prompt": "Sunny\nmeadow",
        "text_style": {"font_size": 50, "title_size": 24, "title_position_y": 0,
                       "position_y": 70, "color": "#ffd24a", "text_shadow": False},
    }
    command = "save_countdown"
    if op in ("auto", "add"):
        body.pop("key")
        body.update(op="add", generate=op == "auto")
        if op == "auto":
            payload["auto_generate"] = True
        ctx.items.clear()
        body["revision"] = ctx.read()["revision"]
    elif op == "edit":
        payload["id"] = UID
    elif op == "interval":
        command, payload = "set_rotation_interval", {"seconds": 120}
        body = {"op": op, "seconds": 120, "revision": body["revision"]}
    elif op == "delete":
        body = ctx.edit(op)
        command, payload = "delete_countdown", {"id": UID}
    else:
        body = ctx.edit(op)
        command, payload = "generate_image", {"id": UID, "prompt": "Tall trees"}
    assert ctx.request(**body) == {"requested": True}
    assert ctx.calls == [(command, payload)]


@pytest.mark.parametrize("change", [
    {"title": "Changed"}, {"image_prompt": "New"}, {"generating": True},
    {"image_version": 300}, {"text_style": {"text_shadow": True}},
    {"hidden": True}, {"id": OTHER, "image_filename": ""}, {"countdown_text": ""},
])
def test_dirty_or_replaced_row_invalidates_delete(change: dict[str, Any]) -> None:
    ctx = Context()
    delete = ctx.edit("delete")
    ctx.items[0].update(change)
    with pytest.raises(ValueError, match="^conflict$"):
        ctx.request(**delete)
    assert not ctx.calls


def test_clock_does_not_stale_editor_but_rotation_setting_and_reorder_do() -> None:
    ctx = Context()
    ctx.items.append(entry(OTHER))
    body = ctx.edit()
    ctx.items[0]["countdown_text"] = "NOW"
    ctx.attrs["active_index"] = 1
    assert ctx.read()["revision"] == body["revision"]
    ctx.items.reverse()
    with pytest.raises(ValueError, match="^conflict$"):
        ctx.request(**body)
    ctx.items.reverse()
    ctx.attrs["rotation_interval_s"] = 1
    with pytest.raises(ValueError, match="^conflict$"):
        ctx.request(**body)
    assert not ctx.calls


@pytest.mark.parametrize("picture", [True, False])
def test_a_restarted_gateway_knows_the_rows_again_and_refuses_what_was_sent_to_the_last_one(
    picture: bool, monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx = Context()
    # The name of a picture is another in each process. That alone must not be what refuses.
    if not picture:
        del ctx.items[0]["image_url"]
    before, late = ctx.read(), ctx.edit()
    monkeypatch.setattr(photo_reference, "_KEY", b"another process")
    after = ctx.read()
    assert [row["key"] for row in after["rows"]] == [row["key"] for row in before["rows"]]
    assert after["revision"] != before["revision"]
    assert UID not in repr(after)
    with pytest.raises(ValueError, match="^conflict$"):
        ctx.request(**late)
    assert not ctx.calls


@pytest.mark.parametrize("bad", [
    {"op": "read", "extra": 0}, {"op": []}, {"op": "save_countdown"},
    {"key": UID}, {"key": []}, {"revision": None}, {"revision": True},
    {"command": "delete_countdown"}, {"id": UID}, {"service": "other"},
    {"payload": "{}"}, {"target": SENSOR}, {"generate": True}, {"draft": None},
])
def test_no_passthrough_fields(bad: dict[str, Any]) -> None:
    ctx = Context()
    with pytest.raises(ValueError, match="^rejected$"):
        ctx.request(**(ctx.edit() | bad))
    assert not ctx.calls


@pytest.mark.parametrize(("field", "value"), [
    ("target", "2027-02-29T12:00"), ("target", "2027-02-28T24:00"),
    ("target", "2028-02-29T12:00Z"), ("target", "2028-02-29T12:00:00"),
    ("title", "  "), ("title", "x" * 256), ("subtitle", "😀" * 128), ("target", ""),
    ("prompt", "x" * 16_385), ("title", "password: sample"), ("prompt", "bad\0text"),
    ("title", "two\nlines"),
    ("title", "\ud800"), ("subtitle", 1), ("style", {}), ("id", OTHER),
    ("style.shadow", 1), ("style.shadow", "false"), ("style.titlePosition", -1),
    ("style.position", 101), ("style.titleSize", 41), ("style.size", "20"),
    ("style.size", 19), ("style.size", 30.0), ("style.color", "url(x)"),
    ("style.color", "#00000000"), ("style.unknown", 3),
])
def test_strict_drafts(field: str, value: object) -> None:
    ctx = Context()
    body = ctx.edit()
    target = body["draft"]["style"] if field.startswith("style.") else body["draft"]
    target[field.split(".")[-1]] = value
    with pytest.raises(ValueError, match="^rejected$"):
        ctx.request(**body)
    assert not ctx.calls


@pytest.mark.parametrize("value", [None, False, 1, "yes", {}, []])
def test_delete_requires_explicit_true(value: object) -> None:
    ctx = Context()
    body = ctx.edit("delete")
    body["confirm"] = value
    with pytest.raises(ValueError, match="^rejected$"):
        ctx.request(**body)
    body.pop("confirm")
    with pytest.raises(ValueError, match="^rejected$"):
        ctx.request(**body)
    assert not ctx.calls


@pytest.mark.parametrize("value", [True, 1.0, 0, 121, 15, "1", None])
def test_interval_rejects_wrong_type_range_or_no_change(value: object) -> None:
    ctx = Context()
    with pytest.raises(ValueError, match="^rejected$"):
        ctx.request(op="interval", seconds=value, revision=ctx.read()["revision"])
    assert not ctx.calls


@pytest.mark.parametrize("op", ["edit", "generate", "delete"])
def test_in_progress_blocks_other_actions_on_same_row(op: str) -> None:
    ctx = Context()
    ctx.items[0]["generating"] = True
    with pytest.raises(ValueError, match="^busy$"):
        ctx.request(**ctx.edit(op))
    assert not ctx.calls


def test_generation_needs_explicit_boolean_and_prompt() -> None:
    ctx = Context()
    body = ctx.edit()
    body.pop("key")
    body.update(op="add", generate=1)
    with pytest.raises(ValueError, match="^rejected$"):
        ctx.request(**body)
    body.update(generate=True)
    body["draft"]["prompt"] = " "
    with pytest.raises(ValueError, match="^rejected$"):
        ctx.request(**body)
    with pytest.raises(ValueError, match="^rejected$"):
        ctx.request(**(ctx.edit("generate") | {"prompt": ""}))
    assert not ctx.calls


def test_incomplete_ambiguous_or_unsafe_cache_cannot_authorize_edits() -> None:
    ctx = Context()
    body = ctx.edit("delete")
    for items in (
        None, [None], [entry(), dict(entry(), private=True)], compact_countdowns(ctx.items),
        [dict(entry(), id="../other")], [dict(entry(), image_filename="../other")], [entry()] * 101,
    ):
        ctx.attrs["countdowns"] = items
        with pytest.raises(ValueError, match="^unavailable$"):
            ctx.request(**body)
    assert not ctx.calls


_ODD: tuple[Any, ...] = (
    None, "", " ", "unknown", "unavailable", 0, -1, 7, 41, 101, 1e400, float("nan"), True, "true", "false", "12", [], {},
    "x" * 81, "x" * 5000, "🎨" * 60, "Picnic\n", "Half\ud800", "<b>x</b>", "sensor.sample", "https://example.invalid", "2028-02-30T12:00", "2028-02-29",
    "2028-02-29T12:00:00", "NOW", "3D 2H 1M", "3D 2H", "#FFCC00", "red", "../other",
)
_OPAQUE = re.compile("[a-f0-9]{24}", re.ASCII)


def _check_editor(model: dict[str, Any]) -> None:
    """What the editor takes as it comes."""
    assert set(model) == {"revision", "seconds", "rows", "canAdd"} and type(model["canAdd"]) is bool
    assert _OPAQUE.fullmatch(model["revision"]) and type(model["seconds"]) is int and 1 <= model["seconds"] <= 120
    assert len(model["rows"]) <= 100 and len({row["key"] for row in model["rows"]}) == len(model["rows"])
    for row in model["rows"]:
        assert set(row) - {"locked"} == {"key", "draft", "generating", "art", "expired", "remaining"}
        assert row.get("locked", "Too long to edit here") in ("Too long to edit here", "Cannot be shown here")
        assert _OPAQUE.fullmatch(row["key"]) and (row["art"] is None or _OPAQUE.fullmatch(row["art"]))
        assert type(row["generating"]) is bool and row["expired"] is (row["remaining"] == "")
        assert re.fullmatch(r"(?:NOW|[0-9]{1,7}D [0-9]{1,2}H [0-9]{1,2}M)?", row["remaining"], re.ASCII)
        draft = row["draft"]
        assert set(draft) == {"title", "subtitle", "target", "prompt", "style"}
        for name, limit in (("title", 255), ("subtitle", 255), ("prompt", 16_384)):
            assert type(draft[name]) is str and len(draft[name].encode("utf-16-le")) <= 2 * limit
            assert not re.search("[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]", draft[name])
            assert name == "prompt" or not re.search("[\n\t]", draft[name])
        # A row that names nothing at all can still be deleted, and one without a date can be given one.
        assert draft["title"] == draft["title"].strip() and draft["subtitle"] == draft["subtitle"].strip()
        assert draft["target"] == "" or (
            re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d", draft["target"], re.ASCII) and datetime.fromisoformat(draft["target"])
        )
        assert "locked" not in row or "" in (draft["title"], draft["subtitle"], draft["prompt"])
        style = draft["style"]
        assert set(style) == {"size", "titleSize", "position", "titlePosition", "color", "shadow"}
        assert re.fullmatch("#[0-9a-f]{6}", style["color"], re.ASCII) and type(style["shadow"]) is bool
        for name, low, high in (("size", 20, 80), ("titleSize", 10, 40), ("position", 0, 100), ("titlePosition", 0, 100)):
            assert type(style[name]) is int and low <= style[name] <= high


def test_an_editor_leaves_whole_and_checked_or_not_at_all() -> None:
    """The display draws the editor as it comes. It no longer reads the fields a second time."""
    rng, sent, refused = random.Random(7), 0, 0
    fields = [*entry(), "generating", "private"]
    styles = ["color", "text_shadow", "font_size", "title_size", "position_y", "title_position_y"]
    for _ in range(3000):
        ctx = Context()
        ctx.items.append(entry(OTHER))
        for _ in range(rng.choice((0, 1, 1, 2))):
            item, kind = rng.choice(ctx.items), rng.random()
            if kind < 0.6:
                item[rng.choice(fields)] = rng.choice(_ODD)
            elif kind < 0.9:
                item["text_style"] = {**entry()["text_style"], rng.choice(styles): rng.choice(_ODD)}
            else:
                ctx.attrs["rotation_interval_s"] = rng.choice(_ODD)
        try:
            model = ctx.read()
        except ValueError as error:
            assert str(error) == "unavailable"
            refused += 1
        else:
            _check_editor(model)
            sent += 1
    assert sent > 500 and refused > 500


def test_epoch_mapping_and_availability_checked_at_dispatch() -> None:
    ctx = Context()
    body = ctx.edit()
    for state in ("unavailable", "unknown", ""):
        ctx.states[SENSOR] = state
        with pytest.raises(ValueError, match="^unavailable$"):
            ctx.request(**body)
    ctx.states[SENSOR] = "idle"
    ctx.entities = frozenset()
    with pytest.raises(ValueError, match="^unavailable$"):
        ctx.request(**body)
    ctx.entities = frozenset({SENSOR})
    ctx.checks = 1
    with pytest.raises(ValueError, match="^unavailable$"):
        ctx.request(**body)
    assert not ctx.calls


def test_ambiguous_failure_has_no_details_or_replay() -> None:
    ctx = Context()
    body = ctx.edit("generate")
    original = deepcopy(body)
    ctx.error = "untrusted upstream detail"
    with pytest.raises(ValueError, match="^unconfirmed$"):
        ctx.request(**body)
    assert len(ctx.calls) == 1 and original == body
    ctx.error = ""
    ctx.checks = 2
    with pytest.raises(ValueError, match="^unconfirmed$"):
        ctx.request(**body)
    assert len(ctx.calls) == 2


@pytest.mark.parametrize("prompt", [
    "Sky " * 258 + "\n" + "Wind " * 352 + "🌞",  # 1032-unit first line, 2795 units total.
    " " + "Sky " * 4095 + "🌞\n",  # 16384 UTF-16 units including outer whitespace.
])
def test_long_published_prompt_survives_edit_and_generation(prompt: str) -> None:
    ctx = Context()
    ctx.items[0]["image_prompt"] = prompt
    body = ctx.edit()
    assert body["draft"]["prompt"] == prompt
    assert ctx.request(**body) == {"requested": True}
    assert ctx.calls[-1][1]["image_prompt"] == prompt
    assert ctx.request(**(ctx.edit("generate") | {"prompt": prompt})) == {"requested": True}
    assert ctx.calls[-1] == ("generate_image", {"id": UID, "prompt": prompt})


@pytest.mark.parametrize("words", [
    "Party at 7 p.m.", "Trip, e.g. beach", "www.example.com", "https://example.com/a-page-with-a-very-long-name-of-many-words",
    "Mom & Dad <3", "Fish &amp; chips", "Lunch 12/24", "Top secret: a surprise", "👨‍👩‍👧 reunion", SENSOR,
])
def test_a_person_may_write_anything_and_the_row_stays_editable(words: str) -> None:
    ctx = Context()
    ctx.items[0].update(title=words, subtitle=words, image_prompt=words + "\n\t" + words)
    body = ctx.edit()
    assert body["draft"] == dict(body["draft"], title="New picnic", subtitle=words, prompt=words + "\n\t" + words)
    body["draft"]["title"] = words + "!"
    assert ctx.request(**body) == {"requested": True}
    sent = ctx.calls[-1][1]
    assert (sent["title"], sent["subtitle"], sent["image_prompt"]) == (words + "!", words, words + "\n\t" + words)
    assert ctx.request(**(ctx.edit("generate") | {"prompt": words})) == {"requested": True}


@pytest.mark.parametrize("field", ["title", "subtitle", "image_prompt"])
@pytest.mark.parametrize("withheld", [
    "token=sample", "secret=sample", "secret:sample", "Bearer synthetic", "a1" * 20, "\x00", "\r", "\ud800", "\u202e",
    "192.0.2.1", OTHER,
])
def test_a_withheld_text_is_never_sent_and_costs_only_its_own_row(field: str, withheld: str) -> None:
    ctx = Context()
    text = "Sky " * 40 + withheld + " clouds"
    body = ctx.edit()
    body["draft"]["prompt" if field == "image_prompt" else field] = text
    with pytest.raises(ValueError, match="^rejected$"):
        ctx.request(**body)
    ctx.checks = 100
    ctx.items[0][field] = text
    ctx.items.append(entry(OTHER))
    model = ctx.read()
    row, other = model["rows"]
    assert row["locked"] == "Cannot be shown here" and "locked" not in other
    assert row["draft"]["prompt" if field == "image_prompt" else field] == ""
    assert json.dumps(withheld)[1:-1] not in json.dumps(model)
    for op in ("edit", "generate"):
        with pytest.raises(ValueError, match="^rejected$"):
            ctx.request(**ctx.edit(op))
    assert not ctx.calls
    # Deleting needs no text. It names the row by its key alone, and still asks to be confirmed.
    with pytest.raises(ValueError, match="^rejected$"):
        ctx.request(op="delete", revision=model["revision"], key=row["key"], confirm=False)
    assert ctx.request(op="delete", revision=model["revision"], key=row["key"], confirm=True) == {"requested": True}
    assert ctx.calls == [("delete_countdown", {"id": UID})]


def test_a_row_without_a_usable_date_or_style_can_be_repaired() -> None:
    ctx = Context()
    ctx.checks = 100
    new = {"size": 50, "titleSize": 24, "titlePosition": 8, "position": 70, "color": "#ffd24a", "shadow": True}
    ctx.items[0].update(target_datetime="soon", countdown_text="", text_style={"color": "url(bad)"}, subtitle=None)
    body = ctx.edit()
    assert (body["draft"]["target"], body["draft"]["style"], body["draft"]["subtitle"]) == ("", new, "")
    with pytest.raises(ValueError, match="^rejected$"):
        ctx.request(**body)
    body["draft"]["target"] = "2028-02-29T12:00"
    assert ctx.request(**body) == {"requested": True}
    # A date with seconds or a zone of its own is shown as the time at home.
    for saved in ("2028-02-29T12:00:30", "2028-02-29T17:00:00+00:00"):
        ctx.items[0]["target_datetime"] = saved
        assert ctx.read()["rows"][0]["draft"]["target"] == "2028-02-29T12:00"


def test_a_prompt_with_a_web_address_is_shown_edited_and_deleted_like_any_other() -> None:
    ctx = Context()
    ctx.items[0]["image_prompt"] = "Like https://example.com/pictures/lake.jpg?size=2 at dusk"
    row = ctx.read()["rows"][0]
    assert "locked" not in row and row["draft"]["prompt"] == ctx.items[0]["image_prompt"]
    assert ctx.request(**ctx.edit()) == ctx.request(**ctx.edit("delete")) == {"requested": True}
    assert [name for name, _ in ctx.calls] == ["save_countdown", "delete_countdown"]
    assert ctx.calls[0][1]["image_prompt"] == ctx.items[0]["image_prompt"]


@pytest.mark.parametrize("op", ["edit", "generate"])
def test_oversized_publisher_prompt_protects_only_that_row(op: str) -> None:
    ctx = Context()
    ctx.items.append(entry(OTHER))
    ctx.items[0]["image_prompt"] = "🌞" * 8192 + "!"
    model = ctx.read()
    locked, other = model["rows"]
    assert locked["locked"] == "Too long to edit here" and locked["draft"]["prompt"] == ""
    assert "🌞" not in json.dumps(model, ensure_ascii=False)
    with pytest.raises(ValueError, match="^rejected$"):
        ctx.request(**ctx.edit(op))
    assert not ctx.calls
    assert ctx.request(
        op="edit", revision=model["revision"], key=other["key"],
        draft=dict(other["draft"], title="Editable"),
    ) == {"requested": True}
    assert ctx.calls[-1][1]["id"] == OTHER
    assert ctx.request(**ctx.edit("delete")) == {"requested": True}
    assert ctx.calls[-1] == ("delete_countdown", {"id": UID})


@pytest.mark.parametrize("op", ["edit", "generate"])
def test_editor_rejects_over_limit_utf16_even_in_generation(op: str) -> None:
    ctx = Context()
    body = ctx.edit(op)
    (body if op == "generate" else body["draft"])["prompt"] = "🌞" * 8192 + "!"
    with pytest.raises(ValueError, match="^rejected$"):
        ctx.request(**body)
    assert not ctx.calls
