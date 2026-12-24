"""photoFilter (OP1256): the wall photo frame's displayed filter name on Home photos.

PhotoFrameViewerApp._publish_sensor_state publishes sensor.wall_display_photo_frame_status
with state "playing" or "paused" and ``displaying_filter_name`` beside image URLs,
generation IDs and timing. Only that one key is retained, only for the exact publisher
bound under Home photos. Every name here is invented; no household data.
"""

from __future__ import annotations

from typing import Any

import pytest

from panel_gateway.connected import load_policy, photo_filter, project_view
from panel_gateway.policy import PolicyError
from tests.harness import Harness, async_test, of_type
from tests.test_connected import TEMP, _item, binding

FRAME = "sensor.wall_display_photo_frame_status"
OTHER_FRAME = "sensor.synthetic_photo_frame_status"
KEY = "displaying_filter_name"
_PRIVATE = {
    "image_url": "/local/synthetic/frame.jpg?v=1",
    "cache_bust": 7,
    "paused": "false",
    "interval_seconds": 30,
    "pause_auto_resume_s": 600,
    "pause_resume_at": None,
    "current_gen": "gen-0000",
    "friendly_name": "Synthetic Photo Frame",
}


def _policy(*extra: dict[str, Any]) -> Any:
    data = binding()
    data["views"]["home"] += [
        _item("frame", FRAME, "photos", label="Photo frame"),
        _item("frame_weather", FRAME, "weather", label="Frame elsewhere"),
        _item("other_frame", OTHER_FRAME, "photos", label="Other frame"),
        *extra,
    ]
    return load_policy(data)


def _published(name: object = "Beach Days", **extra: object) -> dict[str, object]:
    return {**_PRIVATE, KEY: name, **extra}


def _model(state: str | None = "playing", raw: dict[str, object] | None = None) -> dict[str, Any]:
    attrs = raw if raw is not None else _published()
    states = {FRAME: state, OTHER_FRAME: "playing"} if state is not None else {OTHER_FRAME: "playing"}
    return project_view(_policy(), "home", states, {FRAME: attrs, OTHER_FRAME: attrs})


# --- name policy -----------------------------------------------------------------------


@pytest.mark.parametrize("name", [
    "Beach Days", "Sea & Sky", "Road (B&W)",
    "Kids’ Art — 2024!",
    "Mom & Dad's 40th (Anniversary)",
    "Trip: Lake Week",
    "St. Patrick's Day",
    "Café Noël",
    "東京 旅行",
    "Ünïcödé 🎉",
    "👨‍👩‍👧 Family",
    "Birthday #3, part 2?",
    "x" * 80,
    "😀" * 40,
])
def test_benign_names_pass_whole(name: str) -> None:
    assert photo_filter(name) == name
    assert photo_filter(f"  {name}\t") == name


@pytest.mark.parametrize("value", [None, 1, 1.5, True, [], {}, ["Beach"], {"name": "Beach"}, b"Beach"])
def test_non_string_names_are_absent(value: object) -> None:
    assert photo_filter(value) is None


@pytest.mark.parametrize("name", [
    "", "   ", "\t\n", "\u200d \u200c", "\ufe0f",
    "unknown", "Unavailable", "none", "NULL",
    "x" * 81, "😀" * 40 + "x", " " + "x" * 81,
    # URLs and URI schemes
    "https://example.test/album", "See www.example.test", "example.test", "mailto:someone",
    "javascript:alert", "data:text", "Visit 192.0.2.1",
    # Reject ambiguous single-slash labels too, consistent with the client.
    "Summer/Fall", "photos/list", "\ud800", "bad\udfff",
    # paths
    "/media/photos", "/local/frame", "./album", "../album", "~/Pictures", "photos/2024/beach",
    "C:\\Pictures", "a\\b", "//server/share",
    # markup and templates
    "<b>Beach</b>", "Beach <script>", "&lt;b&gt;", "&#60;", "{{ states('x') }}", "`code`",
    # controls and invisible formatting
    "Beach\x00", "Beach\nDays", "Beach\x7f", "Beach\u202eDays", "Beach\u2066", "Beach\u200bDays",
    "Beach\ufeff", "Beach\u2028Days", "Beach\ue000", "Beach\U000E0041",
    # identifiers
    "sensor.wall_display_photo_frame_status", "input_select.photo_album", "camera.front",
    "photo_frame_album", "Album album_id", "v1.2", "e.g. lake", "made_up lower case",
    "57a96470-a794-4a94-99b8-394fbdcb8141", "Album 57A96470-A794-4A94-99B8-394FBDCB8141",
    "a1b2c3d4e5f6a7b8c9d0", "Token abcdef0123456789xyz", "deadbeefcafe1234", "Album 1234567890",
    # image names
    "IMG_1234", "IMG-1234", "img1234", "DSC01234", "PXL_20240101_123456", "beach.jpg",
    "Beach.JPEG", "clip.mov", "photo.heic", "Screenshot2024", "Screenshot_1",
])
def test_unsafe_or_overlong_names_are_absent_not_truncated(name: str) -> None:
    assert photo_filter(name) is None


# --- projection ------------------------------------------------------------------------


@pytest.mark.parametrize("state", ["playing", "paused"])
def test_frame_projects_only_the_filter_name(state: str) -> None:
    model = _model(state)
    assert model["frame"] == {
        "label": "Photo frame", "group": "photos", "kind": "sensor", "state": state,
        "attributes": {}, "photoFilter": "Beach Days",
        "said": {
            "title": "Beach Days", "value": state.capitalize(), "detail": "Filter on display",
            "tone": "on" if state == "playing" else "idle",
        },
    }
    text = repr(model)
    for private in ("frame.jpg", "/local", "gen-0000", "cache_bust", "interval_seconds", "Synthetic Photo Frame"):
        assert private not in text


def test_only_the_exact_publisher_under_home_photos_carries_it() -> None:
    model = _model()
    assert "photoFilter" not in model["frame_weather"]
    assert "photoFilter" not in model["other_frame"]
    assert "Beach Days" not in repr({k: v for k, v in model.items() if k != "frame"})


@pytest.mark.parametrize("state", ["idle", "error", "on", "Playing", "unavailable", "unknown", "", None])
def test_filter_needs_a_playing_or_paused_publisher(state: str | None) -> None:
    model = _model(state)
    assert "photoFilter" not in model["frame"]
    if state in ("unavailable", "unknown", None):
        assert model["frame"]["state"] is None


@pytest.mark.parametrize("raw", [
    dict(_PRIVATE),
    _published(None),
    _published(""),
    _published("IMG_0001.jpg"),
    _published("x" * 81),
    _published(["Beach Days"]),
    {},
])
def test_missing_or_unsafe_filter_fails_closed(raw: dict[str, object]) -> None:
    model = _model("playing", raw)
    assert "photoFilter" not in model["frame"]
    assert model["frame"]["state"] == "playing" and model["frame"]["attributes"] == {}


def test_only_the_publisher_binding_retains_the_raw_key() -> None:
    policy = _policy(_item("frame_status", "input_select.synthetic_photo_album", "photos", label="Album"))
    # OP1310: the server-only image reference is retained beside it, for this binding only.
    assert policy.entity_attributes[FRAME] == {KEY, "image_url"}
    assert "image_url" not in policy.entity_attributes[OTHER_FRAME]
    assert "image_url" not in policy.entity_attributes[TEMP]
    assert KEY not in policy.entity_attributes[OTHER_FRAME]
    assert KEY not in policy.entity_attributes["input_select.synthetic_photo_album"]
    assert KEY not in policy.entity_attributes[TEMP]
    # The same publisher bound only outside Home photos retains nothing.
    data = binding()
    data["views"]["home"].append(_item("frame_weather", FRAME, "weather", label="Frame elsewhere"))
    assert load_policy(data).entity_attributes[FRAME] == frozenset()
    # Photos is a Home group: a room view cannot bind it.
    data = binding()
    data["views"]["rooms/shed"].append(_item("room_frame", FRAME, "photos"))
    with pytest.raises(PolicyError, match="item_group"):
        load_policy(data)
    # Read-only: no command surface.
    assert policy.actions == {} and policy.allowed_calls == frozenset()


def test_a_room_view_never_sees_the_filter() -> None:
    data = binding()
    data["views"]["home"].append(_item("frame", FRAME, "photos", label="Photo frame"))
    data["views"]["rooms/shed"].append(_item("room_frame", FRAME, "sensors", label="Frame"))
    policy = load_policy(data)
    room = project_view(policy, "rooms/shed", {FRAME: "playing"}, {FRAME: _published()})
    assert "photoFilter" not in room["room_frame"] and "Beach Days" not in repr(room)


# --- live updates ----------------------------------------------------------------------


@async_test
async def test_renames_stale_values_and_state_loss_reach_the_panel() -> None:
    policy = _policy()
    async with Harness(states={FRAME: "playing", OTHER_FRAME: "playing", TEMP: "20"}, policy=policy) as h:
        h.ha.attributes = {FRAME: _published(), OTHER_FRAME: _published()}
        client = await h.client(view="home")
        (snap,) = client.drain()
        assert snap["model"]["frame"]["photoFilter"] == "Beach Days"
        assert "photoFilter" not in snap["model"]["other_frame"]
        for private in ("frame.jpg", "gen-0000", "cache_bust", "pause_resume_at"):
            assert private not in repr(snap)

        steps: list[tuple[dict[str, Any], str, str | None]] = [
            # A rename without a state change (late batch_ready).
            ({"c": {FRAME: {"+": {"a": {KEY: "Snow Days"}}}}}, "playing", "Snow Days"),
            # Unrelated attribute churn keeps the name.
            ({"c": {FRAME: {"+": {"s": "paused", "a": {"paused": "true", "cache_bust": 8}}}}}, "paused", "Snow Days"),
            # An unsafe rename removes the stale value instead of keeping it.
            ({"c": {FRAME: {"+": {"a": {KEY: "IMG_0002.jpg"}}}}}, "paused", None),
            ({"c": {FRAME: {"+": {"a": {KEY: "Garden"}}}}}, "paused", "Garden"),
            # A removed key removes the value.
            ({"c": {FRAME: {"-": {"a": [KEY]}}}}, "paused", None),
            ({"c": {FRAME: {"+": {"s": "playing", "a": {KEY: "Garden"}}}}}, "playing", "Garden"),
        ]
        for event, state, expected in steps:
            h.ha.push_raw_event(event)
            await h.clock.advance(0)
            (diff,) = of_type(client.drain(), "diff")
            entry = diff["changes"]["frame"]
            assert entry["state"] == state
            assert entry.get("photoFilter") == expected
            assert ("photoFilter" in entry) is (expected is not None)
            assert "other_frame" not in diff["changes"]

        # A non-display state, then loss of the entity, leave no name behind.
        h.ha.push_raw_event({"c": {FRAME: {"+": {"s": "idle"}}}})
        await h.clock.advance(0)
        (idle,) = of_type(client.drain(), "diff")
        assert idle["changes"]["frame"]["state"] == "idle" and "photoFilter" not in idle["changes"]["frame"]
        h.ha.push_raw_event({"a": {FRAME: {"s": "unavailable", "a": _published()}}})
        await h.clock.advance(0)
        (gone,) = of_type(client.drain(), "diff")
        assert gone["changes"]["frame"]["state"] is None and "photoFilter" not in gone["changes"]["frame"]
        h.ha.push_raw_event({"r": [FRAME]})
        await h.clock.advance(0)
        for message in of_type(client.drain(), "diff"):
            assert "photoFilter" not in message["changes"].get("frame", {})
