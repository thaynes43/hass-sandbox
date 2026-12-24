from __future__ import annotations

from typing import Any

import pytest

from panel_gateway.connected import load_policy, project_view
from panel_gateway.photo_reference import photo_revision
from panel_gateway.policy import PolicyError
from panel_gateway.summaries import notification_paused, notification_rows, summary
from tests.harness import Harness, async_test, of_type
from tests.test_connected import TEMP, _item, _timer_binding, binding


@pytest.mark.parametrize("index", [True, False, -1, 1, 0.0, "0", None])
def test_notice_rows_require_an_in_bounds_integer_index(index: object) -> None:
    assert notification_rows({"notifications": [{"text": "Reminder"}], "active_index": index}) == []


def test_notice_rows_cap_preserves_order_and_keeps_a_late_active_row() -> None:
    notifications = [{"text": f"Reminder {i}"} for i in range(128)]
    attrs = {"notifications": notifications, "active_index": 127}
    assert notification_rows(attrs) == [
        *({"text": f"Reminder {i}", "active": False} for i in range(31)),
        {"text": "Reminder 127", "active": True},
    ]
    assert notification_rows({**attrs, "notifications": notifications + [notifications[0]]}) == []


@pytest.mark.parametrize("unsafe", [
    None,
    {"text": "Hidden reminder", "hidden": True},
    {"text": "Hidden reminder", "hide_on_calendars": "1"},
    {"text": "Private reminder", "private": True},
    {"text": "From sensor.synthetic_entity_1"},
    {"text": "Reference 57a96470-a794-4a94-99b8-394fbdcb8141"},
    {"text": "From source-secret", "source_id": "source-secret"},
    {"text": "Visit https://example.test"},
    {"text": "Visit /local/image.png"},
    {"text": "Visit 192.0.2.1"},
    {"text": "&lt;b&gt;Encoded HTML&lt;/b&gt;"},
    {"text": "<b>HTML</b>"},
    {"text": "Unsafe\u202econtrol"},
    {"text": "x" * 530 + " <b>Unsafe suffix</b>"},
])
def test_unsafe_active_notification_is_absent_from_detail_and_summary(unsafe: object) -> None:
    attrs = {"notifications": [unsafe, {"text": "Reminder"}], "active_index": 0}
    assert notification_rows(attrs) == [{"text": "Reminder", "active": False}]
    assert summary("notifications", attrs) is None


def test_notice_rows_limit_is_in_utf16_units() -> None:
    exact = "😀" * 256
    crosses_limit = "x" * 510 + "😀z"
    attrs = {"notifications": [{"text": exact}, {"text": crosses_limit}], "active_index": 1}
    assert notification_rows(attrs) == [
        {"text": exact, "active": False},
        {"text": "x" * 510 + "…", "active": True},
    ]
    assert summary("notifications", attrs) == "x" * 199 + "…"


def test_connected_notices_only_include_display_fields_from_summary_sensor() -> None:
    sensor = "sensor.synthetic_notices"
    switch = "input_boolean.synthetic_notices"
    data = binding()
    data["views"]["home"] += [
        _item("source", sensor, "notifications", label="Notifications"),
        _item("status", switch, "notifications", label="Notice status"),
    ]
    policy = load_policy(data)
    reported = {
        "notifications": [
            {"text": "  Water the plants  ", "hidden": "false", "id": "opaque-123"},
            {"text": "Check the oven", "image_url": "/local/private", "source_id": "opaque-456", "created_at": 1},
        ],
        "active_index": 1,
        "paused": True,
    }
    attrs = {sensor: reported, switch: reported}
    model = project_view(policy, "home", {sensor: "2 notifications", switch: "on"}, attrs)
    assert model["source"] == {
        "label": "Notifications", "group": "notifications", "kind": "sensor", "state": "Check the oven",
        "attributes": {}, "notices": [
            {"text": "Water the plants", "active": False},
            {"text": "Check the oven", "active": True},
        ],
        "notificationPaused": True, "said": {"value": "Check the oven", "detail": "", "tone": "idle", "note": True},
    }
    assert "notices" not in model["status"] and "notificationPaused" not in model["status"]

    for state in ("error", "failed", "stale", "unavailable", "unknown", None):
        states = {sensor: state} if state is not None else {}
        projection = project_view(policy, "home", states, attrs)
        assert "notices" not in projection["source"]
        assert "notificationPaused" not in projection["source"]
        assert projection["source"]["state"] == (state if state in {"error", "failed", "stale"} else None)


def test_timer_slots_only_appear_on_verified_timer_and_ringing_entries() -> None:
    data: dict[str, Any] = _timer_binding()
    home = data["views"]["home"]
    home[:] = [item for item in home if item["id"] != "name_b"]
    data["views"]["rooms/shed"].append(_item("room_timer", "timer.kitchen_timer_3", "sensors"))
    policy = load_policy(data)
    states = {"timer.kitchen_timer_1": "idle", "input_boolean.kitchen_timer_3_ringing": "off"}
    model = project_view(policy, "home", states, {})
    assert {key: value["timerSlot"] for key, value in model.items() if "timerSlot" in value} == {
        "reading_a": 1, "bell_a": 1, "reading_c": 3, "bell_c": 3,
    }
    assert "timerSlot" not in project_view(policy, "rooms/shed", states, {})["room_timer"]


# --- notificationPaused (OP1251) ------------------------------------------------------
# DashboardNotifyApp._update_sensor publishes ``paused: self._paused`` (a bool) beside
# ``notifications`` and ``active_index`` on sensor.dashboard_notify_status. Synthetic IDs here.

_PAUSE_SOURCE = "sensor.synthetic_notices"
_PAUSE_OTHER = "sensor.synthetic_weather"
_PAUSE_SWITCH = "input_boolean.synthetic_notices"
_MISTYPED_PAUSE = ["true", "false", "True", "on", "off", "", 1, 0, 1.0, None, [], {}, [True], {"paused": True}]


def _pause_policy() -> Any:
    data = binding()
    data["views"]["home"] += [
        _item("source", _PAUSE_SOURCE, "notifications", label="Notifications"),
        _item("status", _PAUSE_SWITCH, "notifications", label="Notice status"),
        _item("other", _PAUSE_OTHER, "weather", label="Weather"),
    ]
    return load_policy(data)


def _published(**extra: object) -> dict[str, object]:
    return {"notifications": [{"text": "Water the plants"}, {"text": "Check the oven"}], "active_index": 0, **extra}


@pytest.mark.parametrize("value", [True, False])
def test_notification_paused_reads_only_a_real_boolean(value: bool) -> None:
    assert notification_paused({"paused": value}) is value


@pytest.mark.parametrize("value", _MISTYPED_PAUSE)
def test_notification_paused_never_coerces_a_mistyped_flag(value: object) -> None:
    assert notification_paused({"paused": value}) is None
    assert notification_paused({}) is None


@pytest.mark.parametrize("value", [True, False])
def test_published_list_carries_the_publisher_pause_flag(value: bool) -> None:
    policy = _pause_policy()
    raw = _published(paused=value)
    attrs = {_PAUSE_SOURCE: raw, _PAUSE_SWITCH: raw, _PAUSE_OTHER: raw}
    states = {_PAUSE_SOURCE: "2 notifications", _PAUSE_SWITCH: "on", _PAUSE_OTHER: "sunny"}
    model = project_view(policy, "home", states, attrs)
    assert model["source"]["notificationPaused"] is value
    assert model["source"]["state"] == "Water the plants"
    assert model["source"]["attributes"] == {}  # the raw flag never leaks as an attribute
    assert len(model["source"]["notices"]) == 2
    for key in ("status", "other"):
        assert "notificationPaused" not in model[key] and "paused" not in repr(model[key])


@pytest.mark.parametrize("value", _MISTYPED_PAUSE)
def test_absent_or_mistyped_flag_leaves_notices_without_a_pause_reading(value: object) -> None:
    policy = _pause_policy()
    for raw in (_published(paused=value), _published()):
        model = project_view(policy, "home", {_PAUSE_SOURCE: "2 notifications"}, {_PAUSE_SOURCE: raw})
        assert model["source"]["notices"] and "notificationPaused" not in model["source"]


@pytest.mark.parametrize("raw", [
    {"notifications": [], "active_index": 0, "paused": True},  # producer's empty list
    {"notifications": [], "active_index": None, "paused": True},
    {"notifications": "Water the plants", "active_index": 0, "paused": True},
    {"notifications": {"0": {"text": "Water the plants"}}, "active_index": 0, "paused": True},
    {"notifications": [{"text": "Water"}], "active_index": 1, "paused": True},
    {"notifications": [{"text": "Water"}], "paused": True},
    {"active_index": 0, "paused": True},
    {"notifications": [{"text": "Private", "private": True}, None], "active_index": 0, "paused": False},
    {"notifications": [{"text": "Water"}] * 129, "active_index": 0, "paused": True},
    {"paused": True},
])
def test_flag_needs_a_published_list_with_a_visible_notice(raw: dict[str, object]) -> None:
    model = project_view(_pause_policy(), "home", {_PAUSE_SOURCE: "1 notification"}, {_PAUSE_SOURCE: raw})
    assert "notices" not in model["source"] and "notificationPaused" not in model["source"]


@pytest.mark.parametrize("state", ["error", "failed", "stale", "unavailable", "unknown", None])
def test_flag_needs_an_explicit_usable_source_state(state: str | None) -> None:
    states = {_PAUSE_SOURCE: state} if state is not None else {}
    model = project_view(_pause_policy(), "home", states, {_PAUSE_SOURCE: _published(paused=True)})
    assert "notificationPaused" not in model["source"] and "notices" not in model["source"]


def test_only_eligible_notice_sensors_retain_the_raw_pause_key() -> None:
    policy = _pause_policy()
    assert policy.entity_attributes[_PAUSE_SOURCE] == {"notifications", "active_index", "paused", "placeholder_url"}
    assert "paused" not in policy.entity_attributes[_PAUSE_SWITCH]
    assert "paused" not in policy.entity_attributes[_PAUSE_OTHER]
    # A notifications binding outside Home is rejected, so no room view can ask for it.
    data = binding()
    data["views"]["rooms/shed"].append(_item("room_notice", _PAUSE_SOURCE, "notifications"))
    with pytest.raises(PolicyError, match="item_group"):
        load_policy(data)
    # Read-only: the flag adds no command surface.
    assert policy.actions == {} and policy.allowed_calls == frozenset()


@async_test
async def test_pause_only_updates_reach_the_panel_without_a_summary_change() -> None:
    policy = _pause_policy()
    async with Harness(states={_PAUSE_SOURCE: "2 notifications", TEMP: "20"}, policy=policy) as h:
        h.ha.attributes = {_PAUSE_SOURCE: _published(paused=False, carousel_interval_s=30, pause_resume_at=None)}
        client = await h.client(view="home")
        (snap,) = client.drain()
        assert snap["model"]["source"]["notificationPaused"] is False
        assert "carousel_interval_s" not in repr(snap) and "pause_resume_at" not in repr(snap)
        summary_text = snap["model"]["source"]["state"]

        steps: list[tuple[dict[str, Any], bool | None]] = [
            ({"c": {_PAUSE_SOURCE: {"+": {"a": {"paused": True}}}}}, True),
            ({"c": {_PAUSE_SOURCE: {"+": {"a": {"paused": "false"}}}}}, None),
            ({"c": {_PAUSE_SOURCE: {"+": {"a": {"paused": False}}}}}, False),
            ({"c": {_PAUSE_SOURCE: {"-": {"a": ["paused"]}}}}, None),
            ({"c": {_PAUSE_SOURCE: {"+": {"a": {"paused": True}}}}}, True),
        ]
        for event, expected in steps:
            h.ha.push_raw_event(event)
            await h.clock.advance(0)
            (diff,) = of_type(client.drain(), "diff")
            entry = diff["changes"]["source"]
            assert entry["state"] == summary_text
            assert entry.get("notificationPaused") is expected
            assert ("notificationPaused" in entry) is (expected is not None)

        # The same flag after the list empties, or the source fails, is no reading.
        h.ha.push_raw_event({"c": {_PAUSE_SOURCE: {"+": {"a": {"notifications": [], "active_index": 0}}}}})
        await h.clock.advance(0)
        (emptied,) = of_type(client.drain(), "diff")
        assert "notificationPaused" not in emptied["changes"]["source"]
        h.ha.push_raw_event({"a": {_PAUSE_SOURCE: {"s": "unavailable", "a": _published(paused=True)}}})
        await h.clock.advance(0)
        (gone,) = of_type(client.drain(), "diff")
        assert gone["changes"]["source"]["state"] is None
        assert "notificationPaused" not in gone["changes"]["source"]

        await client.send({
            "type": "command", "requestId": "c1", "epoch": snap["epoch"],
            "actionId": "notifications.toggle_pause", "args": {},
        })
        assert of_type(client.drain(), "result") == [{"type": "result", "requestId": "c1", "status": "rejected"}]
        assert h.ha.service_calls == []
        assert h.ha.subscriptions[-1] == sorted({_PAUSE_SOURCE, _PAUSE_SWITCH, _PAUSE_OTHER, TEMP, "sensor.synthetic_missing"})


# --- priority and lifetime (OP1408) ---------------------------------------------------
# DashboardNotifyApp._publish_state sends these beside each text, times in epoch seconds.


def test_notice_rows_carry_the_published_priority_and_lifetime() -> None:
    item = {"text": "Water the plants", "priority": 50, "created_at": 1_900_000_000.75, "expires_at": 1_900_003_600.75,
            "class": "BasicTextImage", "id": "opaque-123", "source_id": "opaque-456"}
    assert notification_rows({"notifications": [item], "active_index": 0}) == [{
        "text": "Water the plants", "active": True, "priority": 50,
        "createdAt": 1_900_000_000, "expiresAt": 1_900_003_600,
    }]


@pytest.mark.parametrize("bad", [
    {"priority": True}, {"priority": "50"}, {"priority": 50.0}, {"priority": -1}, {"priority": 101}, {"priority": None},
    {"created_at": 1_900_000_000}, {"expires_at": 1_900_000_000},
    {"created_at": 1_900_000_001, "expires_at": 1_900_000_000},
    {"created_at": True, "expires_at": 1_900_000_000}, {"created_at": "1", "expires_at": 1_900_000_000},
    {"created_at": float("nan"), "expires_at": 1_900_000_000}, {"created_at": 1, "expires_at": float("inf")},
    {"created_at": 0, "expires_at": 1_900_000_000}, {"created_at": 1, "expires_at": 10**400},
])
def test_malformed_notice_metadata_is_dropped_without_losing_the_text(bad: dict[str, object]) -> None:
    attrs = {"notifications": [{"text": "Reminder", **bad}], "active_index": 0}
    assert notification_rows(attrs) == [{"text": "Reminder", "active": True}]


def test_metadata_never_reveals_a_hidden_notice_or_reaches_another_entry() -> None:
    lifetime = {"priority": 100, "created_at": 1_900_000_000, "expires_at": 1_900_003_600}
    raw = {"notifications": [{"text": "Private", "private": True, **lifetime}, {"text": "Reminder", **lifetime}], "active_index": 1}
    states = {_PAUSE_SOURCE: "2 notifications", _PAUSE_SWITCH: "on"}
    model = project_view(_pause_policy(), "home", states, {_PAUSE_SOURCE: raw, _PAUSE_SWITCH: raw})
    assert [row["text"] for row in model["source"]["notices"]] == ["Reminder"]
    assert "createdAt" not in repr(model["status"])


GARAGE = "A car pulled into the garage."


@pytest.mark.parametrize(("source", "text"), [
    ("garage", GARAGE),
    ("garage", "Garage: two people unloaded a car."),
    ("doorbell", "Someone rang the doorbell."),
    ("driveway", "A van stopped in the driveway."),
    ("porch", "A package is on the porch."),
])
def test_a_caption_may_use_the_ordinary_word_its_source_is_named_with(source: str, text: str) -> None:
    item = {"id": f"detection_{source}", "source_id": source, "text": text}
    attrs = {"notifications": [item], "active_index": 0}
    assert notification_rows(attrs) == [{"text": text, "active": True}]
    assert summary("notifications", attrs) == text


@pytest.mark.parametrize("identifier", [
    "detection_garage", "side-garage", "garage.door", "garage2", "Garage", "GARAGE", "gärage", "garage door",
    "qwrtpsdf", "xkcdqz", "abcdefghijklm", "go", "57a96470-a794-4a94-99b8-394fbdcb8141", "camera.garage",
])
def test_every_other_shape_of_source_name_still_withholds_its_notice(identifier: str) -> None:
    item = {"id": "unrelated-1", "source_id": identifier, "text": f"Seen by {identifier} today"}
    assert notification_rows({"notifications": [item], "active_index": 0}) == []


@pytest.mark.parametrize("extra", [
    {"id": "garage"},  # only a source may be an ordinary word, never the notice's own ID
    {"id": "garage", "source_id": "garage"},
    {"private": True}, {"private": "true"}, {"hidden": True}, {"hide_on_calendars": "1"},
    {"text": GARAGE + " See sensor.garage_door"},
    {"text": GARAGE + " See camera.garage"},
    {"text": GARAGE + " Reference 57a96470-a794-4a94-99b8-394fbdcb8141"},
    {"text": GARAGE + " Reference 0123456789abcdef01234567"},
    {"text": GARAGE + " Visit 192.0.2.1"},
    {"text": GARAGE + " Visit https://example.test"},
    {"text": GARAGE + " Visit /local/garage.png"},
    {"text": GARAGE + " From detection_garage", "id": "detection_garage"},
])
def test_an_ordinary_source_word_never_excuses_anything_else(extra: dict[str, object]) -> None:
    item = {"id": "detection_garage", "source_id": "garage", "text": GARAGE, **extra}
    assert notification_rows({"notifications": [item], "active_index": 0}) == []


def test_the_idle_picture_is_named_only_while_no_notice_is_shown() -> None:
    sensor = "sensor.synthetic_notices"
    path = "/local/dashboard-notify/no_notifications_1765700000.png?v=1765700001"
    data = binding()
    data["views"]["home"] += [_item("source", sensor, "notifications", label="Notifications")]
    policy = load_policy(data)

    def source(items: list[object], state: str = "0 notifications", idle: object = path) -> dict[str, object]:
        attrs = {sensor: {"notifications": items, "active_index": 0, "paused": False, "placeholder_url": idle}}
        model = project_view(policy, "home", {sensor: state}, attrs)
        assert "no_notifications" not in str(model) and "placeholder" not in str(model)
        return dict(model["source"])

    assert source([])["idleArt"] == photo_revision(path)
    assert source([{"text": "Withheld", "private": True}], "1 notification")["idleArt"] == photo_revision(path)
    assert "idleArt" not in source([{"text": "Shown"}], "1 notification")
    for other in (None, "", "/local/dashboard-notify/other.png", "/local/dashboard-notify/no_notifications_x.png",
                  "/local/dashboard-notify/../no_notifications_1.png", "https://example.test/no_notifications_1.png"):
        assert "idleArt" not in source([], idle=other)
    for state in ("unavailable", "unknown"):
        assert "idleArt" not in source([], state)
