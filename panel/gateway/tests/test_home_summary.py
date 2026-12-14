"""Home summary integration. No raw AppDaemon objects reach a display."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from unittest.mock import Mock

import pytest

from panel_gateway.connected import load_policy, project_view
from panel_gateway.policy import Policy, PolicyError
from tests.harness import Harness, async_test, of_type
from tests.test_connected import TEMP, binding

SOURCE = "sensor.test_countdown"
PICKER = "input_text.selected"
MENU = "sensor.test_lunch"
SCHEDULE = "sensor.rotation"
SEASON = "binary_sensor.school_season"
SELECTED = '["Sample West"]'


def _config(*seasons: str) -> dict[str, Any]:
    config = binding()
    for entity, key, group in [
        (SOURCE, "event", "countdown"),
        (MENU, "lunch", "lunch"),
        (PICKER, "schools", "lunch"),
        (SCHEDULE, "rotation", "schedule"),
        *((entity, f"season_{i}", "lunch") for i, entity in enumerate(seasons)),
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
    for failure in ("error", "failed", "stale"):
        model = project_view(policy, "home", {SOURCE: failure}, {SOURCE: attr})
        assert model["event"]["state"] == failure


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
        seasons = [f"binary_sensor.season_{i}" for i in range(count)]
        states = {PICKER: '["Not for display"]', SCHEDULE: "ok", MENU: "ok"}
        states.update(dict.fromkeys(seasons, reading))
        policy = load_policy(_config(*seasons))
        assert PICKER in policy.view_entities("home")
        attrs = {
            SCHEDULE: {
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


@pytest.fixture
def school_policy(monkeypatch: pytest.MonkeyPatch) -> Policy:
    # Saturday in the school's time zone. Monday is the only valid lunch date.
    clock = Mock(wraps=datetime)
    clock.now.return_value = datetime(2025, 6, 28, 12, tzinfo=UTC)
    monkeypatch.setattr("panel_gateway.connected.datetime", clock)
    return load_policy(_config(SEASON))


def _school_attributes(day: int = 30, item: str = "Pasta") -> dict[str, dict[str, Any]]:
    return {
        MENU: {
            "show_tomorrow_after": "15:30:00",
            "schools": [
                {"name": "Unselected School", "days": []},
                {
                    "name": "Sample West",
                    "days": [{
                        "year": 2025, "month": 6, "day": day,
                        "items": [{"name": item, "role": "option"}],
                    }],
                },
            ],
        },
        SCHEDULE: {
            "today": {"date": "2025-06-30", "day": 3},
            "days": {"2025-06-30": {"classes": [
                {"short": "Gym"}, {"short": "Hidden Period", "hidden": "true"},
            ]}},
            "sources": {"portal": {"status": "error", "error": "Private diagnostic"}},
        },
    }


@async_test
async def test_school_state_only_deltas_show_degradation_then_recover(school_policy: Policy) -> None:
    states = {SEASON: "on", PICKER: SELECTED, MENU: "ok", SCHEDULE: "ok"}
    async with Harness(states=states, policy=school_policy) as h:
        h.ha.attributes = _school_attributes()
        client = await h.client(view="home")
        (snapshot,) = of_type(client.drain(), "snapshot")
        model = snapshot["model"]
        lunch = "2025-06-30 · Sample West — Pasta"
        rotation = "2025-06-30 Day 3 — Gym"
        assert model["lunch"]["state"] == lunch
        assert model["rotation"]["state"] == rotation
        assert "schools" not in model and "season_0" not in model

        h.ha.push_raw_event({"c": {MENU: {"+": {"s": "error"}}, SCHEDULE: {"+": {"s": "partial"}}}})
        await h.clock.advance(0)
        (degraded,) = of_type(client.drain(), "diff")
        assert degraded["changes"] == {
            "lunch": {
                **model["lunch"], "state": f"Stale · {lunch}", "attributes": {},
                "schoolDays": [{**model["lunch"]["schoolDays"][0], "status": "stale"}],
            },
            "rotation": {
                **model["rotation"], "state": f"Partial · {rotation}", "attributes": {},
                "schoolDays": [{**model["rotation"]["schoolDays"][0], "status": "partial"}],
            },
        }

        h.ha.push_raw_event({"c": {MENU: {"+": {"s": "ok"}}, SCHEDULE: {"+": {"s": "ok"}}}})
        await h.clock.advance(0)
        (recovered,) = of_type(client.drain(), "diff")
        assert recovered["changes"] == {key: model[key] for key in ("lunch", "rotation")}


@pytest.mark.parametrize(
    ("season", "selection", "state", "day", "item", "expected"),
    [
        ("off", SELECTED, "error", 30, "Pasta", None),
        ("on", "[]", "error", 30, "Pasta", "error"),
        ("on", '["Another School"]', "error", 30, "Pasta", "error"),
        ("on", SELECTED, "error", 27, "Pasta", "error"),
        ("on", SELECTED, "error", 30, "<script>", "error"),
        ("on", SELECTED, "unavailable", 30, "Pasta", None),
        ("on", SELECTED, "unknown", 30, "Pasta", None),
        ("on", SELECTED, None, 30, "Pasta", None),
    ],
)
def test_lunch_fallback_requires_safe_selected_target_date_data(
    school_policy: Policy, season: str, selection: str, state: str | None,
    day: int, item: str, expected: str | None,
) -> None:
    states = {SEASON: season, PICKER: selection}
    if state is not None:
        states[MENU] = state
    model = project_view(school_policy, "home", states, _school_attributes(day, item))
    assert model["lunch"]["state"] == expected
    assert model["lunch"]["attributes"] == {}


def test_school_status_prefixes_fit_summary_caps(school_policy: Policy) -> None:
    states = {SEASON: "on", PICKER: SELECTED, MENU: "error", SCHEDULE: "partial"}
    attributes = _school_attributes(item="P" * 256)
    attributes[SCHEDULE]["today"]["note"] = "N" * 256
    model = project_view(school_policy, "home", states, attributes)
    for key, prefix in (("lunch", "Stale · 2025-06-30"), ("rotation", "Partial · 2025-06-30")):
        text = model[key]["state"]
        assert text.startswith(prefix) and text.endswith("…") and len(text) == 200


def test_schedule_partial_requires_usable_data_and_positive_season(school_policy: Policy) -> None:
    model = project_view(school_policy, "home", {SEASON: "on", SCHEDULE: "partial"}, {})
    assert model["rotation"]["state"] is None
    model = project_view(school_policy, "home", {SEASON: "off", SCHEDULE: "partial"}, _school_attributes())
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


def test_countdown_list_is_gated_and_matches_the_active_row() -> None:
    policy = load_policy(_config())
    active = {"id": "q", "countdown_text": "NOW", "title": "Party", "prompt": "NeverShow"}
    hidden = {"id": "p", "countdown_text": "1D", "title": "NeverShow", "hidden": True}
    attrs = {SOURCE: {"active_countdown": active, "countdowns": [hidden, active]}}

    def entry(state: str) -> dict[str, Any]:
        return dict(project_view(policy, "home", {SOURCE: state}, attrs)["event"])

    assert entry("NOW")["countdowns"] == [{"title": "Party", "text": "NOW", "active": True, "target": ""}]
    assert "NeverShow" not in str(entry("NOW"))
    for state in ("unavailable", "error", "failed", "stale", "unknown", "idle"):
        assert "countdowns" not in entry(state)
    attrs[SOURCE]["active_countdown"] = hidden
    assert "NeverShow" not in str(entry("1D"))
