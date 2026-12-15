"""boardFrame (OP1043 H12): the Vestaboard's current frame on Home board.

VestaboardConfigurationApp._publish_status publishes sensor.vestaboard_configuration_status
with state "ok" and ``current_frame``, a JSON string of 6 rows of 22 codes, beside the
queue, library, creators and automations. Only that one key is retained, as the derived
132-cell string, only for the exact publisher bound under Home board. Every frame and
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
)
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
    assert len(codes) == 64
    flat = (codes * 3)[:CELLS]
    grid = [flat[r * 22:(r + 1) * 22] for r in range(6)]
    expected = "".join({**CODE_TO_CHAR, **COLOR_TO_CHAR}[c] for c in flat)
    assert board_frame(_json(grid)) == expected
    assert expected.startswith(" ABCDEFGHIJKLMNOPQRSTUVWXYZ1234567890!@#$()-+&=;:'\"%,./?abcdefgh")


def test_card_tables_are_mirrored_exactly() -> None:
    assert CODE_TO_CHAR[0] == " " and CODE_TO_CHAR[36] == "0" and CODE_TO_CHAR[27] == "1"
    assert COLOR_TO_CHAR == {63: "a", 64: "b", 65: "c", 66: "d", 67: "e", 68: "f", 69: "g", 70: "h"}
    assert set(CODE_TO_CHAR) == {*range(43), 44, *range(46, 51), 52, 53, 54, 55, 56, 59, 60}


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


@pytest.mark.parametrize("code", [-1, 43, 45, 51, 57, 58, 61, 62, 71, 99])
def test_reserved_and_unknown_codes_reject_the_whole_frame(code: int) -> None:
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
    assert upstream_value(KEY, _json(_with(43))) is None
    assert upstream_value(KEY, _HI) is None


# --- projection ------------------------------------------------------------------------


def test_board_projects_only_the_frame() -> None:
    model = _model()
    assert model["board"] == {
        "label": "Board", "group": "board", "kind": "sensor", "state": "ok",
        "attributes": {}, "boardFrame": HI_CELLS,
    }
    text = repr(model)
    for private in ("synthetic_", "Synthetic", "q-0001", "[[", "2026-01-01", "prompt", "current_frame"):
        assert private not in text


def test_only_the_exact_publisher_under_home_board_carries_it() -> None:
    model = _model()
    assert "boardFrame" not in model["board_weather"]
    assert "boardFrame" not in model["other_board"]
    assert HI_CELLS not in repr({k: v for k, v in model.items() if k != "board"})


@pytest.mark.parametrize("state", ["OK", "Ok", "error", "idle", "on", "unavailable", "unknown", "", None])
def test_frame_needs_an_ok_publisher(state: str | None) -> None:
    model = _model(state)
    assert "boardFrame" not in model["board"]
    if state in ("unavailable", "unknown", None):
        assert model["board"]["state"] is None


@pytest.mark.parametrize("raw", [
    dict(_PRIVATE),
    _published(""),
    _published("null"),
    _published(_json(_with(43))),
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
    assert policy.entity_attributes[BOARD] == {KEY}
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
            ({"c": {BOARD: {"+": {"a": {"queue": [], "sleeping": True}}}}}, "ok", None),
            # A malformed frame removes the stale value instead of keeping it.
            ({"c": {BOARD: {"+": {"a": {KEY: _json(_with(62))}}}}}, "ok", None),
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
