from __future__ import annotations

from typing import Any

import pytest

from panel_gateway.connected import load_policy, project_view
from panel_gateway.summaries import notification_rows, summary
from tests.test_connected import _item, _timer_binding, binding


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
    }
    assert "notices" not in model["status"]

    for state in ("error", "failed", "stale", "unavailable", "unknown", None):
        states = {sensor: state} if state is not None else {}
        projection = project_view(policy, "home", states, attrs)
        assert "notices" not in projection["source"]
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
