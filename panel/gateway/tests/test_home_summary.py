"""Home summary integration. No raw AppDaemon objects reach a display."""

from __future__ import annotations

from typing import Any

import pytest

from panel_gateway.connected import load_policy, project_view
from panel_gateway.policy import PolicyError
from tests.harness import Harness, async_test, of_type
from tests.test_connected import TEMP, binding

SOURCE = "sensor.test_countdown"
PICKER = "input_text.selected"
MENU = "sensor.test_lunch"


def _config() -> dict[str, Any]:
    config = binding()
    for entity, key, group in [
        (SOURCE, "event", "countdown"),
        (MENU, "lunch", "lunch"),
        (PICKER, "schools", "lunch"),
    ]:
        config["views"]["home"].append(
            {
                "id": key,
                "label": key.title(),
                "group": group,
                "entity": entity,
                "attributes": [],
            }
        )
    return config


def test_uses_nested_data_only_in_approved_groups() -> None:
    policy = load_policy(_config())
    attr = {
        "active_countdown": {
            "title": "Break",
            "countdown_text": "2D",
            "image_url": "private",
        }
    }
    model = project_view(
        policy, "home", {SOURCE: "running", TEMP: "12"}, {SOURCE: attr, TEMP: attr}
    )
    assert "Break" in model["event"]["state"] and "2D" in model["event"]["state"]
    assert model["item_001"]["state"] == "12"
    assert model["event"]["attributes"] == {}
    assert "private" not in str(model)
    unavailable = project_view(policy, "home", {SOURCE: "unavailable"}, {SOURCE: attr})
    assert unavailable["event"]["state"] is None


@async_test
async def test_compact_delta_replaces_then_removes_summary() -> None:
    async with Harness(states={SOURCE: "ready"}, policy=load_policy(_config())) as h:
        c = await h.client(view="home")
        c.drain()
        payload = {
            "title": "Birthday",
            "countdown_text": "1D",
            "image": "must stay private",
        }
        h.ha.push_raw_event(
            {"c": {SOURCE: {"+": {"a": {"active_countdown": payload}}}}}
        )
        await h.clock.advance(0)
        (update,) = of_type(c.drain(), "diff")
        assert "Birthday" in update["changes"]["event"]["state"]
        assert "private" not in str(update)
        h.ha.push_raw_event({"c": {SOURCE: {"-": {"a": ["active_countdown"]}}}})
        await h.clock.advance(0)
        (update,) = of_type(c.drain(), "diff")
        assert "Birthday" not in str(update)


def test_nested_objects_are_limited_and_not_passed_as_scalars() -> None:
    policy = load_policy(_config())
    attrs = {
        SOURCE: {
            "active_countdown": {
                "title": "Break",
                "countdown_text": "2D",
                "extra": "x" * 70_000,
            }
        }
    }
    model = project_view(policy, "home", {SOURCE: "running"}, attrs)
    assert "Break" not in str(model)
    assert model["event"]["attributes"] == {}


def test_school_visibility_requires_one_positive_season_and_hides_selection() -> None:
    for count, reading, visible in [
        (0, "on", False),
        (2, "on", False),
        (1, "on", True),
        (1, "off", False),
        (1, "unknown", False),
    ]:
        data = _config()
        rows = data["views"]["home"]
        states = {PICKER: '["Not for display"]', "sensor.rotation": "ok", MENU: "ok"}
        rows.append(
            {
                "id": "rotation",
                "label": "Rotation",
                "group": "schedule",
                "entity": "sensor.rotation",
                "attributes": [],
            }
        )
        for i in range(count):
            eid = f"binary_sensor.season_{i}"
            states[eid] = reading
            rows.append(
                {
                    "id": f"season_{i}",
                    "group": "lunch",
                    "label": "Season",
                    "entity": eid,
                    "attributes": [],
                }
            )
        policy = load_policy(data)
        assert PICKER in policy.view_entities("home")
        attrs = {
            "sensor.rotation": {
                "today": {"date": "2026-12-15", "day": 3},
                "next": None,
                "days": {"2026-12-15": {"classes": [{"short": "Gym"}]}},
            }
        }
        model = project_view(policy, "home", states, attrs)
        assert "Not for display" not in str(model)
        assert "schools" not in model and "season_0" not in model
        assert ("Gym" in str(model["rotation"]["state"])) is visible
        assert model["lunch"]["state"] is None
        if not visible:
            assert model["rotation"]["state"] is None


@pytest.mark.parametrize("alias_view", ["home", "rooms/shed"])
def test_school_inputs_cannot_be_rebound_as_display_rows(alias_view: str) -> None:
    data = _config()
    data["views"][alias_view].append(
        {
            "id": "alias",
            "group": "weather" if alias_view == "home" else "sensors",
            "label": "Alias",
            "entity": PICKER,
            "attributes": [],
        }
    )
    with pytest.raises(PolicyError, match="private_input"):
        load_policy(data)
