"""boardFrame (OP1043 H12): the Vestaboard's current frame on Home board.

VestaboardConfigurationApp._publish_status publishes sensor.vestaboard_configuration_status
with state "ok" and ``current_frame``, a JSON string of 6 rows of 22 codes, beside the
queue, library, creators and automations. Only the derived 132-cell string and
bounded Board summary are retained for the exact Home publisher. Every frame and
value here is synthetic; no household data.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from panel_gateway.board_frame import (
    CELLS,
    CODE_TO_CHAR,
    COLOR_TO_CHAR,
    MAX_SOURCE_LEN,
    board_frame,
    valid_frame,
)
from panel_gateway.board_status import WAITS
from panel_gateway.connected import load_policy, project_view
from panel_gateway.policy import PolicyError
from panel_gateway.upstream import upstream_value
from tests.harness import Harness, async_test, of_type
from tests.test_connected import TEMP, _item, binding

BOARD = "sensor.vestaboard_configuration_status"
OTHER_BOARD = "sensor.synthetic_board_status"
KEY = "current_frame"
_PRIVATE: dict[str, object] = {
    "current_source": "synthetic_source",
    "current_ttl_expires": "2026-01-01T00:00:00+00:00",
    "queue": [{"frame_id": "q-0001", "characters": "[[1]]"}],
    "fallback_source": "synthetic_fallback",
    "fallback_frames": [{"source": "synthetic_fallback"}],
    "queue_sequence": ["synthetic_seq"],
    "library": '{"frames": [{"name": "Synthetic Library Frame"}]}',
    "creators": ["synthetic_creator"],
    "automations": [{"id": "synthetic_automation"}],
    "ai_art_preview": '{"prompt": "synthetic prompt"}',
    "sleeping": False,
    "sleep_end": None,
    "status": "ok",
    "friendly_name": "Synthetic Board Status",
}

# Synthetic codes for "HI" then red, violet and black cells; the rest blank.
_HI = [[0] * 22 for _ in range(6)]
_HI[0][:2] = [8, 9]
_HI[5][19:] = [63, 68, 70]
HI_CELLS = "HI" + " " * 127 + "afh"
assert len(HI_CELLS) == 132


def _json(grid: object, **kwargs: Any) -> str:
    return json.dumps(grid, **kwargs)


def _policy(*extra: dict[str, Any]) -> Any:
    data = binding()
    data["views"]["home"] += [
        _item("board", BOARD, "board", label="Board"),
        _item("board_weather", BOARD, "weather", label="Board elsewhere"),
        _item("other_board", OTHER_BOARD, "board", label="Other board"),
        *extra,
    ]
    return load_policy(data)


def _published(frame: object = None, **extra: object) -> dict[str, object]:
    return {**_PRIVATE, KEY: _json(_HI) if frame is None else frame, **extra}


def _model(state: str | None = "ok", raw: dict[str, object] | None = None) -> dict[str, Any]:
    attrs = raw if raw is not None else _published()
    states = {BOARD: state, OTHER_BOARD: "ok"} if state is not None else {OTHER_BOARD: "ok"}
    return project_view(_policy(), "home", states, {BOARD: attrs, OTHER_BOARD: attrs})


# --- frame policy ----------------------------------------------------------------------


def test_every_mapped_code_maps_literally_in_row_major_order() -> None:
    codes = sorted({**CODE_TO_CHAR, **COLOR_TO_CHAR})
    assert len(codes) == 65
    flat = (codes * 3)[:CELLS]
    grid = [flat[r * 22:(r + 1) * 22] for r in range(6)]
    expected = "".join({**CODE_TO_CHAR, **COLOR_TO_CHAR}[c] for c in flat)
    assert board_frame(_json(grid)) == expected
    assert expected.startswith(" ABCDEFGHIJKLMNOPQRSTUVWXYZ1234567890!@#$()-+&=;:'\"%,./?°abcdefgh")
    assert valid_frame(expected) and board_frame(_json(grid), strict=True) == expected


def test_card_tables_are_mirrored_exactly() -> None:
    assert CODE_TO_CHAR[0] == " " and CODE_TO_CHAR[36] == "0" and CODE_TO_CHAR[27] == "1"
    assert COLOR_TO_CHAR == {63: "a", 64: "b", 65: "c", 66: "d", 67: "e", 68: "f", 69: "g", 70: "h"}
    assert set(CODE_TO_CHAR) == {*range(43), 44, *range(46, 51), 52, 53, 54, 55, 56, 59, 60, 62}


@pytest.mark.parametrize("raw", [
    _json(_HI),
    _json(_HI, separators=(",", ":")),
    _json(_HI, indent=1),
    " \n" + _json(_HI) + "\t",
])
def test_valid_frames_in_any_json_spacing(raw: str) -> None:
    assert len(raw) <= MAX_SOURCE_LEN
    assert board_frame(raw) == HI_CELLS


def test_all_blanks_is_a_valid_frame() -> None:
    assert board_frame(_json([[0] * 22] * 6)) == " " * CELLS


def test_the_widest_canonical_frame_fits_the_bound() -> None:
    raw = _json([[70] * 22] * 6)
    assert len(raw) < MAX_SOURCE_LEN and board_frame(raw) == "h" * CELLS


def _with(value: object, row: int = 2, col: int = 7) -> list[list[object]]:
    grid: list[list[object]] = [list(r) for r in _HI]
    grid[row][col] = value
    return grid


@pytest.mark.parametrize("code", [43, 45, 51, 57, 58, 61, 71, 99])
def test_a_code_without_a_tile_is_one_empty_flap(code: int) -> None:
    frame = board_frame(_json(_with(code)))
    assert frame is not None and frame == board_frame(_json(_with(0)))
    assert board_frame(_json(_with(code)), strict=True) is None


@pytest.mark.parametrize("code", [-1, 100, 1000])
def test_a_number_that_is_no_code_rejects_the_whole_frame(code: int) -> None:
    assert board_frame(_json(_with(code))) is None


@pytest.mark.parametrize("raw", [
    # non-strict JSON
    _json(_with(True)), _json(_with(False)), _json(_with(None)), _json(_with(1.0)), _json(_with(8.5)),
    _json(_with("A")), _json(_with([8])), _json(_with({"c": 8})),
    _json(_HI).replace("8", "08", 1), _json(_HI).replace(" 0", " -0", 1), _json(_HI).replace("8", "8e0", 1),
    _json(_HI).replace("8", "NaN", 1), _json(_HI).replace("8", "Infinity", 1), _json(_HI).replace("8", "100", 1),
    _json(_HI) + ",", _json(_HI)[:-1], "[" + _json(_HI) + "]", _json(_HI) + _json(_HI),
    # wrong shape
    _json(_HI[:5]), _json([*_HI, [0] * 22]), _json([r[:21] for r in _HI]), _json([[*r, 0] for r in _HI]),
    _json([0] * 132), _json({"rows": _HI}), _json([]), _json([[]] * 6), "[[" * 300 + "]]" * 300,
    # not a bounded ASCII JSON string
    "", "   ", "null", "ok", _json(_HI).replace(" ", " ", 1), _json(_HI) + " " * MAX_SOURCE_LEN,
])
def test_malformed_sources_fail_closed(raw: str) -> None:
    assert board_frame(raw) is None


@pytest.mark.parametrize("value", [None, 0, 1.5, True, _HI, {"characters": _json(_HI)}, _json(_HI).encode()])
def test_non_string_sources_fail_closed(value: object) -> None:
    assert board_frame(value) is None


def test_upstream_retains_only_the_derived_cells() -> None:
    assert upstream_value(KEY, _json(_HI)) == HI_CELLS
    assert upstream_value(KEY, _json(_with(43))) == board_frame(_json(_with(0)))
    assert upstream_value(KEY, _json(_with(-1))) is None
    assert upstream_value(KEY, _HI) is None


# --- projection ------------------------------------------------------------------------


def test_board_projects_the_frame_and_only_normalized_status() -> None:
    model = _model()
    assert model["board"] == {
        "label": "Board", "group": "board", "kind": "sensor", "state": "ok",
        "attributes": {}, "boardFrame": HI_CELLS,
        "boardStatus": {"source": "Other source", "expires": 1767225600, "sleeping": False},
        "said": {"value": "Working", "detail": "", "tone": "on"},
    }
    text = repr(model)
    for private in ("synthetic_", "Synthetic", "q-0001", "[[", "2026-01-01", "prompt", "current_frame"):
        assert private not in text


def test_only_the_exact_publisher_under_home_board_carries_it() -> None:
    model = _model()
    assert "boardFrame" not in model["board_weather"]
    assert "boardFrame" not in model["other_board"]
    assert "boardStatus" not in model["board_weather"]
    assert "boardStatus" not in model["other_board"]
    assert HI_CELLS not in repr({k: v for k, v in model.items() if k != "board"})


@pytest.mark.parametrize("state", ["OK", "Ok", "error", "idle", "on", "unavailable", "unknown", "", None])
def test_frame_needs_an_ok_publisher(state: str | None) -> None:
    model = _model(state)
    assert "boardFrame" not in model["board"]
    assert "boardStatus" not in model["board"]
    if state in ("unavailable", "unknown", None):
        assert model["board"]["state"] is None


@pytest.mark.parametrize("raw", [
    dict(_PRIVATE),
    _published(""),
    _published("null"),
    _published(_json(_with(-1))),
    _published(_json(_HI[:5])),
    _published(_HI),
    {},
])
def test_missing_or_malformed_frame_falls_back_to_the_reading(raw: dict[str, object]) -> None:
    model = _model("ok", raw)
    assert "boardFrame" not in model["board"]
    assert model["board"]["state"] == "ok" and model["board"]["attributes"] == {}


def test_a_derived_looking_raw_string_is_not_passed_through() -> None:
    # A publisher cannot bypass the JSON policy by sending cells directly.
    model = _model("ok", _published(HI_CELLS))
    assert "boardFrame" not in model["board"]


def test_only_the_publisher_binding_retains_the_raw_key() -> None:
    policy = _policy(_item("board_input", "input_text.vestaboard_configuration_status", "board", label="Input"))
    assert policy.entity_attributes[BOARD] == {
        KEY, "current_source", "current_ttl_expires", "sleeping", "sleep_end", "queue_sequence", "automations",
        "current_frame_write",
    }
    assert KEY not in policy.entity_attributes[OTHER_BOARD]
    assert KEY not in policy.entity_attributes["input_text.vestaboard_configuration_status"]
    assert KEY not in policy.entity_attributes[TEMP]
    # Another domain with the publisher's object ID carries nothing.
    model = project_view(
        policy, "home", {"input_text.vestaboard_configuration_status": "ok"},
        {"input_text.vestaboard_configuration_status": _published()},
    )
    assert "boardFrame" not in model["board_input"]
    # The same publisher bound only outside Home board retains nothing.
    data = binding()
    data["views"]["home"].append(_item("board_weather", BOARD, "weather", label="Board elsewhere"))
    assert load_policy(data).entity_attributes[BOARD] == frozenset()
    # Board is a Home group: a room view cannot bind it.
    data = binding()
    data["views"]["rooms/shed"].append(_item("room_board", BOARD, "board"))
    with pytest.raises(PolicyError, match="item_group"):
        load_policy(data)
    # Read-only: no command surface.
    assert policy.actions == {} and policy.allowed_calls == frozenset()


def test_a_room_view_never_sees_the_frame() -> None:
    data = binding()
    data["views"]["home"].append(_item("board", BOARD, "board", label="Board"))
    data["views"]["rooms/shed"].append(_item("room_board", BOARD, "sensors", label="Board"))
    policy = load_policy(data)
    room = project_view(policy, "rooms/shed", {BOARD: "ok"}, {BOARD: _published()})
    assert "boardFrame" not in room["room_board"] and HI_CELLS not in repr(room)
    assert "boardStatus" not in room["room_board"]


def test_board_time_and_row_bounds() -> None:
    attrs: dict[str, object] = {
        "sleep_end": "24:00:00", "sleeping": "True", "current_ttl_expires": "2027-02-29T00:00:00+00:00",
        "current_source": None, "automations": [{"enabled": False}] * 33,
        "queue_sequence": [{"seq": True, "zone": "fallback", "source": "user"}],
    }
    assert "boardStatus" not in _model(raw=attrs)["board"]
    attrs["automations"] = [None, {"enabled": True, "id": "calendar_clock", "next_fire_time": 1735800900}]
    assert not _model(raw=attrs)["board"].get("boardStatus", {}).get("scheduled")
    for stamp in (False, None, -1, 1e12, "1735800000", float("nan")):
        attrs["automations"] = [{"enabled": True, "id": "calendar_clock", "next_fire_time": stamp}]
        assert not _model(raw=attrs)["board"].get("boardStatus", {}).get("scheduled")
    slots = [
        {"seq": i + 1, "zone": "pending", "source": "user", "est_display_in_s": 90} for i in range(33)
    ]
    attrs["queue_sequence"] = slots
    assert "sequence" not in _model(raw=attrs)["board"].get("boardStatus", {})
    attrs["queue_sequence"] = slots[:1]
    assert _model(raw=attrs)["board"]["boardStatus"]["sequence"] == [{"source": "Manual", "zone": "pending"}]


# --- live updates ----------------------------------------------------------------------


@async_test
async def test_updates_malformed_frames_and_losses_reach_the_panel() -> None:
    policy = _policy()
    blank = " " * CELLS
    async with Harness(states={BOARD: "ok", OTHER_BOARD: "ok", TEMP: "20"}, policy=policy) as h:
        h.ha.attributes = {BOARD: _published(), OTHER_BOARD: _published()}
        client = await h.client(view="home")
        (snap,) = client.drain()
        assert snap["model"]["board"]["boardFrame"] == HI_CELLS
        assert "boardFrame" not in snap["model"]["other_board"]
        text = json.dumps(snap)
        for private in ("Synthetic", "synthetic_", "q-0001", "current_frame", "prompt"):
            assert private not in text

        steps: list[tuple[dict[str, Any], str, str | None]] = [
            # A new frame without a state change.
            ({"c": {BOARD: {"+": {"a": {KEY: _json([[0] * 22] * 6)}}}}}, "ok", blank),
            # Unrelated attribute churn keeps the frame.
            ({"c": {BOARD: {"+": {"a": {"queue": [], "creators": []}}}}}, "ok", None),
            # A malformed frame removes the stale value instead of keeping it.
            ({"c": {BOARD: {"+": {"a": {KEY: _json(_with(-1))}}}}}, "ok", None),
            ({"c": {BOARD: {"+": {"a": {KEY: _json(_HI)}}}}}, "ok", HI_CELLS),
            # A removed key removes the value.
            ({"c": {BOARD: {"-": {"a": [KEY]}}}}, "ok", None),
            ({"c": {BOARD: {"+": {"a": {KEY: _json(_HI)}}}}}, "ok", HI_CELLS),
            # A non-ok state hides the frame; ok again restores the cached one.
            ({"c": {BOARD: {"+": {"s": "error"}}}}, "error", None),
            ({"c": {BOARD: {"+": {"s": "ok"}}}}, "ok", HI_CELLS),
        ]
        for event, state, expected in steps:
            h.ha.push_raw_event(event)
            await h.clock.advance(0)
            diffs = of_type(client.drain(), "diff")
            if event == steps[1][0]:
                # Only private keys changed: the panel model does not change at all.
                assert diffs == []
                continue
            (diff,) = diffs
            entry = diff["changes"]["board"]
            assert entry["state"] == state
            assert entry.get("boardFrame") == expected
            assert ("boardFrame" in entry) is (expected is not None)
            assert "other_board" not in diff["changes"]

        # Loss of the entity leaves no frame behind.
        h.ha.push_raw_event({"a": {BOARD: {"s": "unavailable", "a": _published()}}})
        await h.clock.advance(0)
        (gone,) = of_type(client.drain(), "diff")
        assert gone["changes"]["board"]["state"] is None and "boardFrame" not in gone["changes"]["board"]
        h.ha.push_raw_event({"r": [BOARD]})
        await h.clock.advance(0)
        for message in of_type(client.drain(), "diff"):
            assert "boardFrame" not in message["changes"].get("board", {})


@async_test
async def test_board_summary_follows_deltas_without_retaining_unapproved_fields() -> None:
    async with Harness(states={BOARD: "ok", TEMP: "20"}, policy=_policy()) as h:
        client = await h.client(view="home")
        client.drain()
        attrs = _published(
            current_source="calendar_summary_family", sleeping=True, sleep_end="07:00:00",
            queue_sequence=[
                {"seq": 1, "zone": "fallback", "source": "art_from_library", "source_label": "private",
                 "frame_id": "private", "est_display_in_s": 90.2},
                {"seq": 2, "zone": "pending", "source": "private", "est_display_in_s": 180},
            ],
            automations=[
                {"id": "weather_schedule", "name": "private", "enabled": True, "next_fire_time": 1735800900.1,
                 "config": {"template": "private"}, "preview_frame": "private"},
                {"id": "art_generated_by_ai", "enabled": False, "next_fire_time": 1735800200},
            ],
        )
        h.ha.push_raw_event({"a": {BOARD: {"s": "ok", "a": attrs, "lu": 1735800000, "lc": 1735790000}}})
        await h.clock.advance(0)
        (diff,) = of_type(client.drain(), "diff")
        observed = repr((diff, h.gateway.upstream.attributes.get(BOARD)))
        assert not any(word in observed for word in ("private", "template", "synthetic_"))
        summary = diff["changes"]["board"]["boardStatus"]
        assert summary == {
            "source": "Family calendar", "sleeping": True, "wake": "7:00 AM", "expires": 1767225600,
            "sequence": [
                {"source": "Art library", "zone": "fallback", "at": 1735800090},
                {"source": "Other source", "zone": "pending", "at": 1735800180},
            ],
            "scheduled": [{"source": "Weather", "at": 1735800900}],
        }
        h.ha.push_raw_event({"c": {BOARD: {
            "+": {"lu": 1735800210, "a": {"sleeping": False, "automations": [{"enabled": "false"}]}},
            "-": {"a": ["sleep_end", "current_ttl_expires"]},
        }}})
        await h.clock.advance(0)
        (diff,) = of_type(client.drain(), "diff")
        assert diff["changes"]["board"]["boardStatus"] == {
            "source": "Family calendar", "sleeping": False, "sequence": summary["sequence"],
        }
        h.ha.push_raw_event({"c": {BOARD: {"+": {"a": {"queue_sequence": [], "automations": []}}}}})
        await h.clock.advance(0)
        (diff,) = of_type(client.drain(), "diff")
        assert diff["changes"]["board"]["boardStatus"]["sequence"] == []
        assert diff["changes"]["board"]["boardStatus"]["scheduled"] == []
        # Why the frame does not hang there yet goes away with the write, and nothing but the known words comes through.
        for state, words in (("trying", WAITS["trying"]), ("written", None), ("asleep", WAITS["asleep"]), ("private", None), ("trying", WAITS["trying"]), (["trying"], None)):
            h.ha.push_raw_event({"c": {BOARD: {"+": {"a": {"current_frame_write": state}}}}})
            await h.clock.advance(0)
            (diff,) = of_type(client.drain(), "diff")
            assert diff["changes"]["board"]["boardStatus"].get("waits") == words
