"""Connected read-only policy (OP1119/OP1120): validation, projection and gateway integration.

Every binding here is synthetic: invented entity IDs and labels, no household data.
"""

from __future__ import annotations

import copy
import logging
from typing import Any

import pytest

from panel_gateway import connected
from panel_gateway.connected import VIEW_IDS, load_policy, project_view
from panel_gateway.policy import PolicyError
from tests.harness import Harness, async_test, of_type

TEMP = "sensor.synthetic_temp"
LIGHT = "light.synthetic_lamp"
GHOST = "sensor.synthetic_missing"


def _item(fid: str, entity: str, group: str, attributes: list[str] | None = None, label: str = "Item") -> dict[str, Any]:
    return {"id": fid, "entity": entity, "label": label, "group": group, "attributes": attributes or []}


def binding() -> dict[str, Any]:
    views: dict[str, list[dict[str, Any]]] = {
        "home": [
            _item("item_001", TEMP, "weather", ["unit_of_measurement", "temperature"], "Outside 🌡️ temp."),
            _item("item_002", GHOST, "health", [], "Missing one"),
        ]
    }
    for n, view_id in enumerate(VIEW_IDS[1:], start=10):
        views[view_id] = [_item(f"item_{n:03d}", LIGHT, "lights", ["brightness"], "Lamp, #1 (main)")]
    return {"version": 1, "views": views}


# --- load_policy ----------------------------------------------------------------------


def test_valid_binding_builds_a_read_only_everyday_policy() -> None:
    policy = load_policy(binding())
    assert tuple(policy.views) == VIEW_IDS and len(VIEW_IDS) == 13
    assert set(policy.profiles) == {"everyday"} and policy.profiles["everyday"].views == frozenset(VIEW_IDS)
    assert policy.actions == {} and policy.allowed_calls == frozenset()
    assert policy.entity_ids == {TEMP, GHOST, LIGHT}
    assert policy.entity_attributes[TEMP] == {"unit_of_measurement", "temperature"}
    assert policy.views["home"].features == ("item_001", "item_002")


def test_same_entity_in_different_views_with_different_ids() -> None:
    policy = load_policy(binding())
    assert len({policy.views[v].features[0] for v in VIEW_IDS[1:]}) == 12


@pytest.mark.parametrize(
    "label",
    ["A", "Driveway & Garage", "Bed, Bath, & Beyond", "Kids’ room — 2nd!", "👨‍👩‍👧 family", "x" * 80, "two  words"],
)
def test_plain_labels_with_punctuation_emoji_and_spaces_are_accepted(label: str) -> None:
    data = binding()
    data["views"]["home"][0]["label"] = label
    assert load_policy(data).features["item_001"].label == label  # type: ignore[attr-defined]


def _mutations() -> list[tuple[str, Any]]:
    return [
        ("not_dict", lambda d: []),
        ("extra_top", lambda d: {**d, "extra": 1}),
        ("version_bool", lambda d: {**d, "version": True}),
        ("version_2", lambda d: {**d, "version": 2}),
        ("missing_view", lambda d: (d["views"].pop("rooms/shed"), d)[1]),
        ("extra_view", lambda d: (d["views"].__setitem__("rooms/attic", d["views"]["rooms/shed"]), d)[1]),
        ("empty_view", lambda d: (d["views"].__setitem__("rooms/primary", []), d)[1]),
        ("view_not_list", lambda d: (d["views"].__setitem__("home", {}), d)[1]),
        ("too_many", lambda d: (d["views"].__setitem__("home", [_item(f"x{i}", TEMP, "weather") for i in range(129)]), d)[1]),
        ("extra_item_key", lambda d: (d["views"]["home"][0].__setitem__("icon", "x"), d)[1]),
        ("missing_item_key", lambda d: (d["views"]["home"][0].pop("group"), d)[1]),
        ("dup_id_across_views", lambda d: (d["views"]["rooms/shed"][0].__setitem__("id", "item_001"), d)[1]),
        ("bad_id_upper", lambda d: (d["views"]["home"][0].__setitem__("id", "Item_1"), d)[1]),
        ("bad_id_long", lambda d: (d["views"]["home"][0].__setitem__("id", "a" * 41), d)[1]),
        ("bad_id_digit", lambda d: (d["views"]["home"][0].__setitem__("id", "1item"), d)[1]),
        ("entity_no_dot", lambda d: (d["views"]["home"][0].__setitem__("entity", "sensortemp"), d)[1]),
        ("entity_upper", lambda d: (d["views"]["home"][0].__setitem__("entity", "Sensor.temp"), d)[1]),
        ("entity_double_us", lambda d: (d["views"]["home"][0].__setitem__("entity", "sensor.a__b"), d)[1]),
        ("entity_two_dots", lambda d: (d["views"]["home"][0].__setitem__("entity", "sensor.a.b"), d)[1]),
        ("entity_not_str", lambda d: (d["views"]["home"][0].__setitem__("entity", 5), d)[1]),
        ("label_long", lambda d: (d["views"]["home"][0].__setitem__("label", "x" * 81), d)[1]),
        ("label_blank", lambda d: (d["views"]["home"][0].__setitem__("label", "   "), d)[1]),
        ("label_newline", lambda d: (d["views"]["home"][0].__setitem__("label", "a\nb"), d)[1]),
        ("label_bidi", lambda d: (d["views"]["home"][0].__setitem__("label", "a" + chr(0x202E) + "b"), d)[1]),
        ("label_html", lambda d: (d["views"]["home"][0].__setitem__("label", "<b>hi</b>"), d)[1]),
        ("label_url", lambda d: (d["views"]["home"][0].__setitem__("label", "https://x.test"), d)[1]),
        ("label_entity", lambda d: (d["views"]["home"][0].__setitem__("label", LIGHT), d)[1]),
        ("home_room_group", lambda d: (d["views"]["home"][0].__setitem__("group", "lights"), d)[1]),
        ("room_home_group", lambda d: (d["views"]["rooms/shed"][0].__setitem__("group", "weather"), d)[1]),
        ("attr_unknown", lambda d: (d["views"]["home"][0].__setitem__("attributes", ["friendly_name"]), d)[1]),
        ("attr_dup", lambda d: (d["views"]["home"][0].__setitem__("attributes", ["humidity", "humidity"]), d)[1]),
        ("attr_not_list", lambda d: (d["views"]["home"][0].__setitem__("attributes", "humidity"), d)[1]),
    ]


@pytest.mark.parametrize(("name", "mutate"), _mutations(), ids=[m[0] for m in _mutations()])
def test_bad_binding_is_rejected_without_echoing_it(name: str, mutate: Any, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    data = mutate(copy.deepcopy(binding()))
    with pytest.raises(PolicyError) as info:
        load_policy(data)
    message = str(info.value)
    assert message.isidentifier()  # a fixed reason, never a value from the binding
    assert info.value.__cause__ is None and info.value.__context__ is None
    assert caplog.records == []


# --- project_view ---------------------------------------------------------------------


def test_projection_keeps_every_item_and_only_allowlisted_scalar_attributes() -> None:
    policy = load_policy(binding())
    attrs = {
        TEMP: {
            "temperature": 21.5,
            "unit_of_measurement": "°C",
            "friendly_name": "private name",
            "humidity": 40,  # allowlisted globally, not bound to this item
        }
    }
    model = project_view(policy, "home", {TEMP: "21.5"}, attrs)
    assert model == {
        "item_001": {
            "label": "Outside 🌡️ temp.",
            "group": "weather",
            "kind": "sensor",
            "state": "21.5",
            "attributes": {"temperature": 21.5, "unit_of_measurement": "°C"},
            "said": {"value": "21.5°C", "detail": "", "tone": "idle"},
            "facts": [["Unit", "°C"], ["Temperature", "21.5°"]],
        },
        "item_002": {"label": "Missing one", "group": "health", "kind": "sensor", "state": None, "attributes": {}},
    }


@pytest.mark.parametrize("state", ["unavailable", "unknown"])
def test_unavailable_or_unknown_is_null_with_no_attributes(state: str) -> None:
    policy = load_policy(binding())
    model = project_view(policy, "rooms/shed", {LIGHT: state}, {LIGHT: {"brightness": 200}})
    assert model["item_010"]["state"] is None and model["item_010"]["attributes"] == {}


@pytest.mark.parametrize(("name", "label", "expected"), [
    ("synthetic_lamp", "synthetic_lamp", "Synthetic Lamp"),
    ("outdoor_side_spotlight_2", "outdoor_side_spotlight_2", "Outdoor Side Spotlight 2"),
    ("synthetic_lamp", "Porch_LED", "Porch_LED"),
    ("synthetic_lamp", "Guest room LED", "Guest room LED"),
    ("synthetic_lamp", "study_reading_light", "study_reading_light"),
    ("synthetic_lamp", "Lamp #2", "Lamp #2"),
    ("simple", "simple", "simple"),
])
def test_room_labels_only_expand_matching_object_names(name: str, label: str, expected: str) -> None:
    data = binding()
    entity = f"light.{name}"
    data["views"]["rooms/shed"][0].update(entity=entity, label=label)
    policy = load_policy(data)
    assert policy.features["item_010"].entities == {entity}
    model = project_view(policy, "rooms/shed", {entity: "off"}, {})
    assert model["item_010"]["state"] == "off"
    assert model["item_010"]["label"] == expected
    assert project_view(policy, "rooms/shed", {}, {})["item_010"]["label"] == expected
    assert data["views"]["rooms/shed"][0]["label"] == label
    assert not policy.actions and not policy.allowed_calls


@pytest.mark.parametrize(("state", "expected", "unknown"), [
    ("2026-12-31T04:10:21.123456+00:00", "Dec 30, 2026 · 11:10 PM", False),
    ("2026-07-22T04:00:00Z", "Jul 22, 2026 · 12:00 AM", False),
    ("2026-03-08T07:00:00Z", "Mar 8, 2026 · 3:00 AM", False),
    ("2026-11-01T01:15:00-04:00", "Nov 1, 2026 · 1:15 AM", False),
    ("unknown", None, True),
    ("unavailable", None, False),
    (None, None, False),
    ("<bad>", None, True),
    ("2026-02-30T00:00:00Z", None, True),
    ("2026-02-03T01:02:00", None, True),
    ("2026-02-03T01:02:00+00:60", None, True),
])
def test_room_scene_activation_times(state: str | None, expected: str | None, unknown: bool) -> None:
    data = binding()
    key = "scene.synthetic_shade"
    data["views"]["rooms/shed"] = [_item("item_010", key, "scenes", label="Close shade")]
    policy = load_policy(data)
    row = project_view(policy, "rooms/shed", {key: state} if state is not None else {}, {})["item_010"]
    assert row["state"] == expected
    assert (row.get("unknown") is True) == unknown
    assert row["label"] == "Close shade" and not row["attributes"]
    assert not policy.actions and not policy.allowed_calls


def test_home_preserves_a_publisher_label_that_matches_its_object_name() -> None:
    data = binding()
    data["views"]["home"][0]["label"] = "synthetic_temp"
    assert project_view(load_policy(data), "home", {}, {})["item_001"]["label"] == "synthetic_temp"


def test_unknown_is_distinct_from_missing_without_reusing_attributes() -> None:
    data = binding()
    key = "climate.test_room"
    data["views"]["home"] = [_item("zone", key, "climate", ["target_temp_low", "target_temp_high"])]
    policy = load_policy(data)
    attrs = {key: {"target_temp_low": 65, "target_temp_high": 72, "temperature": 100}}
    assert project_view(policy, "home", {key: "heat_cool"}, attrs)["zone"]["attributes"] == {
        "target_temp_low": 65, "target_temp_high": 72,
    }
    for states in ({}, {key: "unavailable"}, {key: "unknown"}):
        item = project_view(policy, "home", states, attrs)["zone"]
        assert item["state"] is None and item["attributes"] == {}
        assert item.get("unknown", False) is (states.get(key) == "unknown")


def test_speaker_unknown_and_unavailable_drop_track_and_volume() -> None:
    data = binding()
    key = "media_player.test_speaker"
    data["views"]["home"] = [_item("speaker", key, "music", ["media_title", "volume_level"])]
    policy = load_policy(data)
    attrs = {key: {"media_title": "Paper Sails", "volume_level": 0.25}}
    assert project_view(policy, "home", {key: "paused"}, attrs)["speaker"]["attributes"] == attrs[key]
    assert project_view(policy, "home", {key: "idle"}, attrs)["speaker"]["attributes"] == {"volume_level": 0.25}
    for level in (-1, True, "quiet", 1.2):
        bad = {key: {"volume_level": level}}
        assert not project_view(policy, "home", {key: "playing"}, bad)["speaker"]["attributes"]
    for state in ("unknown", "unavailable"):
        item = project_view(policy, "home", {key: state}, attrs)["speaker"]
        assert item["state"] is None and item["attributes"] == {}
        assert item.get("unknown", False) is (state == "unknown")


def test_only_the_home_speaker_says_that_it_is_muted() -> None:
    data = binding()
    key = "media_player.test_speaker"
    data["views"]["home"] = [_item("speaker", key, "music", ["volume_level"])]
    data["views"]["rooms/shed"] = [_item("item_098", key, "media", ["volume_level"])]
    policy = load_policy(data)
    for state in ("playing", "idle"):
        for muted in (True, False, None, "on", 1):
            attrs = {key: {"volume_level": 0.25, "is_volume_muted": muted}}
            item = project_view(policy, "home", {key: state}, attrs)["speaker"]
            assert item["attributes"] == {"volume_level": 0.25}
            assert item.get("muted") is (True if muted is True else None)
            assert "muted" not in project_view(policy, "rooms/shed", {key: state}, attrs)["item_098"]
    lost = project_view(policy, "home", {key: "unavailable"}, {key: {"is_volume_muted": True}})["speaker"]
    assert "muted" not in lost


def test_unbounded_or_nested_attribute_values_are_dropped() -> None:
    policy = load_policy(binding())
    for bad in [float("nan"), float("inf"), 10**16, {"x": 1}, [1], None, "x" * 256]:
        model = project_view(policy, "rooms/shed", {LIGHT: "on"}, {LIGHT: {"brightness": bad}})
        assert model["item_010"]["attributes"] == {}
    model = project_view(policy, "rooms/shed", {LIGHT: "on"}, {LIGHT: {"brightness": True}})
    assert model["item_010"]["attributes"] == {"brightness": True}


def test_projection_rejects_unknown_view() -> None:
    with pytest.raises(PolicyError):
        project_view(load_policy(binding()), "rooms", {}, {})


def test_no_entity_ids_reach_the_model() -> None:
    policy = load_policy(binding())
    for view_id in VIEW_IDS:
        text = repr(project_view(policy, view_id, {TEMP: "1", LIGHT: "on"}, {}))
        assert "synthetic_" not in text


def _timer_binding() -> dict[str, Any]:
    data = binding()
    data["views"]["home"] += [
        _item("bell_b", "input_boolean.kitchen_timer_2_ringing", "timers", label="Alarm B"),
        _item("name_c", "input_text.kitchen_timer_3_name", "timers", label="Name C"),
        _item("reading_a", "timer.kitchen_timer_1", "timers", ["finishes_at"], "Reading A"),
        _item("name_b", "input_text.kitchen_timer_2_name", "timers", label="Name B"),
        _item("reading_c", "timer.kitchen_timer_3", "timers", ["remaining"], "Reading C"),
        _item("bell_a", "input_boolean.kitchen_timer_1_ringing", "timers", label="Alarm A"),
        _item("reading_b", "timer.kitchen_timer_2", "timers", label="Reading B"),
        _item("bell_c", "input_boolean.kitchen_timer_3_ringing", "timers", label="Alarm C"),
        _item("name_a", "input_text.kitchen_timer_1_name", "timers", label="Name A"),
    ]
    return data


@async_test
async def test_home_timer_names_follow_their_slots_in_snapshots_and_diffs() -> None:
    policy = load_policy(_timer_binding())
    states = {
        "timer.kitchen_timer_1": "active",
        "timer.kitchen_timer_2": "idle",
        "timer.kitchen_timer_3": "paused",
        "input_boolean.kitchen_timer_1_ringing": "off",
        "input_boolean.kitchen_timer_2_ringing": "on",
        "input_boolean.kitchen_timer_3_ringing": "off",
        "input_text.kitchen_timer_1_name": "  Steep tea  ",
        "input_text.kitchen_timer_2_name": "Toast",
        "input_text.kitchen_timer_3_name": "Let dough rest",
    }
    async with Harness(states=states, policy=policy) as h:
        finish = "2027-01-01T00:05:00+00:00"
        h.ha.attributes = {
            "timer.kitchen_timer_1": {"finishes_at": finish},
            "timer.kitchen_timer_3": {"remaining": "0:03:00"},
        }
        client = await h.client(view="home")
        (snap,) = client.drain()
        model = snap["model"]
        assert set(model) == set(policy.views["home"].features)
        assert h.ha.subscriptions[-1] == sorted({*states, TEMP, GHOST})
        assert model["reading_a"] == {
            "label": "Steep tea", "group": "timers", "kind": "timer", "state": "active",
            "attributes": {"finishes_at": finish}, "timerSlot": 1, "facts": [["Finishes", finish, "time"]],
        }
        assert model["reading_c"] == {
            "label": "Let dough rest", "group": "timers", "kind": "timer", "state": "paused",
            "attributes": {"remaining": "0:03:00"}, "timerSlot": 3, "facts": [["Remaining", "0:03:00"]],
        }
        assert model["bell_b"] == {
            "label": "Ringing · Toast", "group": "timers", "kind": "input_boolean", "state": "on", "attributes": {},
            "timerSlot": 2, "said": {"value": "On", "detail": "", "tone": "on"},
        }
        assert model["name_a"]["state"] == "  Steep tea  "
        assert model["reading_b"]["label"] == "Reading B"
        assert model["bell_a"]["label"] == "Alarm A" and model["bell_c"]["label"] == "Alarm C"
        assert all(entity not in repr(model) for entity in states)

        h.ha.push_raw_event({"c": {"input_text.kitchen_timer_1_name": {"+": {"s": "Herbal tea"}}}})
        await h.clock.advance(0)
        (renamed,) = of_type(client.drain(), "diff")
        assert set(renamed["changes"]) == {"name_a", "reading_a"}
        assert renamed["changes"]["reading_a"]["label"] == "Herbal tea"

        h.ha.push_raw_event({"r": ["input_text.kitchen_timer_1_name"]})
        h.ha.push_raw_event({"c": {"input_boolean.kitchen_timer_2_ringing": {"+": {"s": "off"}}}})
        await h.clock.advance(0)
        diffs = of_type(client.drain(), "diff")
        changes = {key: entry for diff in diffs for key, entry in diff["changes"].items()}
        assert all(diff["removed"] == [] for diff in diffs)
        assert changes["reading_a"]["label"] == "Reading A"
        assert changes["reading_a"]["state"] == "active"
        assert changes["name_a"]["state"] is None
        assert changes["bell_b"]["label"] == "Alarm B"
        assert changes["bell_b"]["state"] == "off"


@pytest.mark.parametrize("case", ["absent", "other_group", "other_view", "duplicate_name", "duplicate_timer", "duplicate_ring"])
def test_home_timer_names_require_one_complete_home_triplet(case: str) -> None:
    data = _timer_binding()
    home = data["views"]["home"]
    name = next(item for item in home if item["id"] == "name_a")
    if case == "absent":
        home.remove(name)
    elif case == "other_group":
        name["group"] = "notifications"
    elif case == "other_view":
        home.remove(name)
        data["views"]["rooms/shed"].append({**name, "group": "sensors"})
    else:
        duplicate_key = {"duplicate_name": "name_a", "duplicate_timer": "reading_a", "duplicate_ring": "bell_a"}[case]
        duplicate = next(item for item in home if item["id"] == duplicate_key)
        home.append({**duplicate, "id": "duplicate"})
    for domain, suffix, key in [("timer", "", "reading"), ("input_text", "_name", "name"), ("input_boolean", "_ringing", "bell")]:
        home.append(_item(f"{key}_outside_h9", f"{domain}.kitchen_timer_4{suffix}", "timers", label=f"{key} 4"))
    states = {
        "timer.kitchen_timer_1": "active",
        "timer.kitchen_timer_4": "active",
        "input_text.kitchen_timer_1_name": "Soup",
        "input_text.kitchen_timer_4_name": "Bake",
        "input_boolean.kitchen_timer_1_ringing": "on",
        "input_boolean.kitchen_timer_4_ringing": "on",
    }
    model = project_view(load_policy(data), "home", states, {})
    assert model["reading_a"]["label"] == "Reading A"
    assert model["bell_a"]["label"] == "Alarm A"
    assert model["reading_outside_h9"]["label"] == "reading 4"
    assert model["bell_outside_h9"]["label"] == "bell 4"
    assert model["bell_a"]["state"] == model["bell_outside_h9"]["state"] == "on"


@pytest.mark.parametrize("name", [
    "", "   ", " unavailable ", "Unknown", "Timer", "Timer 2", "Kitchen timer",
    "line\nbreak", "🍞\u202ehidden", "<em>unsafe</em>", "https://example.test", "x" * 81,
    "timer.kitchen_timer_1", "See sensor.synthetic_private", 42,
])
def test_home_timer_names_fail_closed_for_invalid_helper_states(name: Any) -> None:
    policy = load_policy(_timer_binding())
    model = project_view(policy, "home", {
        "timer.kitchen_timer_1": "active",
        "input_boolean.kitchen_timer_1_ringing": "on",
        "input_text.kitchen_timer_1_name": name,
    }, {})
    assert model["reading_a"]["label"] == "Reading A"
    assert model["bell_a"]["label"] == "Alarm A"
    assert "timer.kitchen_timer_1" not in repr(model) and "sensor.synthetic_private" not in repr(model)


def test_timer_name_with_a_decimal_is_preserved() -> None:
    model = project_view(load_policy(_timer_binding()), "home", {
        "timer.kitchen_timer_1": "active",
        "input_text.kitchen_timer_1_name": "Bake 1.5 lb loaf",
    }, {})
    assert model["reading_a"]["label"] == model["name_a"]["state"] == "Bake 1.5 lb loaf"


def test_module_constants_match_the_contract() -> None:
    assert len(connected.HOME_GROUPS) == 16 and len(connected.ROOM_GROUPS) == 9
    assert len(connected.ATTRIBUTE_KEYS) == 22
    assert {"target_temp_low", "target_temp_high"} <= connected.ATTRIBUTE_KEYS


# --- gateway integration --------------------------------------------------------------


def _harness() -> Harness:
    h = Harness(states={TEMP: "20", LIGHT: "on"}, policy=load_policy(binding()))
    h.ha.attributes = {TEMP: {"temperature": 20, "unit_of_measurement": "°C", "secret_attr": "x"}, LIGHT: {"brightness": 128}}
    return h


@async_test
async def test_gateway_snapshot_matches_project_view_and_subscribes_only_the_view() -> None:
    async with _harness() as h:
        c = await h.client(view="home")
        (snap,) = c.drain()
        assert snap["available"] is True
        assert h.ha.subscriptions[-1] == sorted([GHOST, TEMP])  # home only, never all of HA
        expected = project_view(
            h.config.policy,
            "home",
            {TEMP: "20"},
            {TEMP: {"temperature": 20, "unit_of_measurement": "°C", "secret_attr": "x"}},
        )
        assert snap["model"] == expected
        assert snap["model"]["item_002"]["state"] is None  # missing entity stays, as null
        assert "secret_attr" not in repr(snap) and "synthetic_" not in repr(snap)


@async_test
async def test_gateway_ingests_compact_changes_attribute_deltas_and_removals() -> None:
    async with _harness() as h:
        c = await h.client(view="home")
        c.drain()
        h.ha.push_raw_event({"c": {TEMP: {"+": {"a": {"temperature": 21, "secret_attr": "y"}, "c": "ctx-x"}}}})
        await h.clock.advance(0)
        (d1,) = of_type(c.drain(), "diff")
        assert d1["changes"]["item_001"]["attributes"] == {"temperature": 21, "unit_of_measurement": "°C"}
        assert d1["changes"]["item_001"]["state"] == "20"
        h.ha.push_raw_event({"c": {TEMP: {"-": {"a": ["unit_of_measurement"]}}}})
        await h.clock.advance(0)
        (d2,) = of_type(c.drain(), "diff")
        assert d2["changes"]["item_001"]["attributes"] == {"temperature": 21}
        h.ha.push_raw_event({"c": {TEMP: {"+": {"s": "unavailable", "c": {"id": "ctx-y"}}}}})
        await h.clock.advance(0)
        (d3,) = of_type(c.drain(), "diff")
        assert d3["changes"]["item_001"]["state"] is None and d3["changes"]["item_001"]["attributes"] == {}
        h.ha.push_raw_event({"a": {TEMP: {"s": "22", "a": {"temperature": 22}, "c": "ctx-z"}}})
        await h.clock.advance(0)
        (d4,) = of_type(c.drain(), "diff")
        assert d4["changes"]["item_001"]["state"] == "22"
        assert d4["changes"]["item_001"]["attributes"] == {"temperature": 22}  # `a` replaces attributes
        h.ha.push_raw_event({"c": {TEMP: {"+": {"s": 5}}}})  # invalid state: reads as missing
        await h.clock.advance(0)
        (d5,) = of_type(c.drain(), "diff")
        assert d5["changes"]["item_001"]["state"] is None
        h.ha.push_raw_event({"a": {TEMP: {"s": "23", "a": {"temperature": 23}}}})
        await h.clock.advance(0)
        assert of_type(c.drain(), "diff")[-1]["changes"]["item_001"]["state"] == "23"
        h.ha.push_raw_event({"r": [TEMP]})
        await h.clock.advance(0)
        diffs = of_type(c.drain(), "diff")
        assert diffs[-1]["changes"]["item_001"] == {
            "label": "Outside 🌡️ temp.",
            "group": "weather",
            "kind": "sensor",
            "state": None,
            "attributes": {},
        }
        assert diffs[-1]["removed"] == []  # the item stays in the model


@async_test
async def test_gateway_ignores_malformed_compact_events_and_out_of_scope_entities() -> None:
    async with _harness() as h:
        c = await h.client(view="home")
        c.drain()
        events: list[dict[str, Any]] = [
            {"c": {TEMP: "bad"}},
            {"c": {TEMP: {"+": "bad"}}},
            {"c": {TEMP: {"-": {"a": "temperature"}}}},
            {"a": {TEMP: "bad"}},
            {"r": "bad"},
            {"c": {LIGHT: {"+": {"s": "off"}}}},  # not in the home scope
            {"a": {"sensor.not_declared": {"s": "1"}}},
        ]
        for event in events:
            h.ha.push_raw_event(event)
        await h.clock.advance(0)
        assert of_type(c.drain(), "diff") == []
        assert "sensor.not_declared" not in h.gateway.upstream.states


@async_test
async def test_gateway_reconnect_replaces_state_and_attributes() -> None:
    async with _harness() as h:
        c = await h.client(view="home")
        c.drain()
        h.ha.go_down()
        await h.tick(c, 1)
        h.ha.states[TEMP] = "25"
        h.ha.attributes[TEMP] = {"temperature": 25}
        h.ha.up = True
        out = await h.tick(c, 4)
        snaps = [s for s in of_type(out, "snapshot") if s["available"]]
        assert snaps[-1]["model"]["item_001"]["state"] == "25"
        assert snaps[-1]["model"]["item_001"]["attributes"] == {"temperature": 25}


@async_test
async def test_gateway_rejects_every_command_on_the_read_only_policy() -> None:
    async with _harness() as h:
        c = await h.client(view="rooms/shed")
        (snap,) = c.drain()
        assert snap["model"]["item_010"]["attributes"] == {"brightness": 128}
        await c.send(
            {"type": "command", "requestId": "c1", "epoch": snap["epoch"], "actionId": "lamp.set", "args": {"on": True}}
        )
        assert of_type(c.drain(), "result") == [{"type": "result", "requestId": "c1", "status": "rejected"}]
        assert h.ha.service_calls == []


@async_test
async def test_read_only_updates_do_not_retain_command_history() -> None:
    async with _harness() as h:
        client = await h.client(view="home")
        client.drain()
        h.ha.push_raw_event({"c": {TEMP: {"+": {"s": "21", "c": "change"}}}})
        await h.clock.advance(0)
        (delta,) = of_type(client.drain(), "diff")
        assert delta["changes"]["item_001"]["state"] == "21"
        assert not h.gateway.upstream._observations


def test_only_the_home_movie_publisher_can_supply_sanitized_titles() -> None:
    data = binding()
    source = "sensor.media_dashboard_status"
    other = "sensor.media_dashboard_detail"
    data["views"]["home"] = [_item("catalog", source, "movies"), _item("more", other, "movies")]
    policy = load_policy(data)
    assert policy.entity_attributes[source] == {"categories"}
    assert "categories" not in policy.entity_attributes.get(other, ())
    attrs = {"categories": {"plex_movies": [
        {"title": "Shown", "poster": "x" * 70000},
        {"title": "Private", "private": True}, {"title": "Hidden", "hidden": True},
    ]}, "hidden_eligible": {"plex_shows": [{"title": "Unlisted"}]}}
    for state in ("ok", "partial", "error", "unavailable", "unknown", "idle"):
        states = {source: state, other: "ok"}
        raw = {source: attrs, other: attrs}
        view = project_view(policy, "home", states, raw)
        assert "movieRows" not in view["more"]
        assert "movieRows" not in policy.project("home", states, raw)["catalog"]
        if state in ("ok", "partial"):
            assert view["catalog"]["movieCategories"] == ["plex_movies"]
            assert view["catalog"]["movieRows"] == [
                {"category": "plex_movies", "title": "Shown", "year": "", "runtime": ""},
            ]
        else:
            assert "movieRows" not in view["catalog"]
    assert not policy.allowed_calls


def test_reported_empty_categories_differ_from_missing_or_malformed() -> None:
    data = binding()
    key = "sensor.media_dashboard_status"
    data["views"]["home"] = [_item("catalog", key, "movies")]
    attrs = {key: {"categories": {"plex_movies": [], "plex_shows": "error", "coming_soon": []}}}
    item = project_view(load_policy(data), "home", {key: "ok"}, attrs)["catalog"]
    assert item["movieRows"] == []
    assert item["movieCategories"] == ["plex_movies", "coming_soon"]

@pytest.mark.parametrize("state", ["unavailable", "unknown"])
def test_missing_door_reading_keeps_only_the_declared_contact_type(state: str) -> None:
    cfg = binding()
    door = "binary_sensor.test_door"
    cfg["views"]["home"].append(_item("door_001", door, "locks", ["device_class", "message"]))
    attrs = {door: {"device_class": "door", "message": "old"}}
    row = project_view(load_policy(cfg), "home", {door: state}, attrs)["door_001"]
    assert row["state"] is None and row.get("unknown", False) == (state == "unknown")
    assert row["attributes"] == {"device_class": "door"}
    cfg["views"]["home"][-1]["attributes"] = []
    assert not project_view(load_policy(cfg), "home", {door: state}, attrs)["door_001"]["attributes"]
