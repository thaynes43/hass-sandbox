"""Every menu the lunch sensor holds, projected for the week comparison and month view."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta

import pytest

from panel_gateway.lunch_week import lunch_menus

WEDNESDAY = date(2025, 10, 29)
NOW = datetime.fromisoformat("2025-10-29T14:00:00+00:00")
BOTH = '["Sample West", "Sample East"]'


def menu_day(stamp: date, *names: str, **fields: object) -> dict[str, object]:
    return {
        "year": stamp.year, "month": stamp.month, "day": stamp.day,
        "items": [{"name": name, "role": "option"} for name in names], **fields,
    }


def school(name: str, *days: object, **fields: object) -> dict[str, object]:
    return {"name": name, "days": list(days), **fields}


def menus(*schools: object, **changes: object) -> dict[str, object] | None:
    options: dict[str, object] = {"selection": BOTH, "now": NOW, "source_state": "ok", "season": True, **changes}
    return lunch_menus({"schools": list(schools), "show_tomorrow_after": "15:30:00"}, **options)  # type: ignore[arg-type]


def test_every_supplied_date_and_blank_school_is_kept_without_internal_fields() -> None:
    result = menus(
        school(
            "Sample West",
            menu_day(date(2025, 11, 28), "Later"),
            menu_day(WEDNESDAY - timedelta(days=2), "Pasta", "Soup", notice="Early release", items=[
                {"name": "Pasta", "role": "option", "id": "internal"}, {"name": "Soup", "role": "option"},
                {"name": "Fruit", "role": "includes"}, {"name": "Milk", "role": "includes"},
            ]),
            menu_day(date(2025, 11, 4), notice="No school"),
            menu_day(WEDNESDAY),
            prev_month_id="internal", next_month_id="internal", last_successful_fetch="internal",
        ),
        school("Sample East"),
        school("Not Selected", menu_day(WEDNESDAY, "Rice"), next_month_id="internal"),
        school("Not Selected, hidden", menu_day(WEDNESDAY, "Private"), hidden=True),
        school("Not Selected, private", menu_day(WEDNESDAY, "Private"), private=True),
        {"name": "Not Selected, unreadable", "days": "Private"},
    )
    assert result == {"target": "2025-10-29", "schools": [
        {"title": "Sample West", "status": "normal", "days": [
            {"date": "2025-10-27", "notice": "Early release", "options": ["Pasta", "Soup"], "includes": ["Fruit", "Milk"]},
            {"date": "2025-11-04", "notice": "No school"},
            {"date": "2025-11-28", "options": ["Later"]},
        ]},
        {"title": "Sample East", "status": "normal", "days": []},
        # The sheet can open it. The mark keeps it out of the week and off Home.
        {"title": "Not Selected", "status": "normal", "days": [{"date": "2025-10-29", "options": ["Rice"]}], "other": True},
    ]}
    # With nothing selected there is no sheet to add it to.
    assert menus(school("Not Selected", menu_day(WEDNESDAY, "Rice")), selection="[]") is None


def test_past_the_cap_the_selected_schools_keep_their_days() -> None:
    days = [menu_day(WEDNESDAY + timedelta(days=offset), "Rice") for offset in range(120)]
    result = menus(*(school(name, *days) for name in ("Not Selected", "Sample West", "Sample East")))
    assert result is not None
    assert [len(row["days"]) for row in result["schools"]] == [16, 120, 120]  # type: ignore[attr-defined]


def test_target_follows_the_cutoff_and_the_weekend() -> None:
    west = school("Sample West", menu_day(WEDNESDAY, "Pasta"))
    for now, target in (("2025-10-29T19:30:00+00:00", "2025-10-30"), ("2025-10-31T19:30:00+00:00", "2025-11-03")):
        result = menus(west, now=datetime.fromisoformat(now))
        assert result is not None and result["target"] == target


def test_status_belongs_to_each_school_and_an_aggregate_failure_marks_all() -> None:
    def statuses(*schools: object, **changes: object) -> list[object]:
        result = menus(*schools, **changes)
        assert result is not None
        return [row["status"] for row in result["schools"]]  # type: ignore[attr-defined]

    day = menu_day(WEDNESDAY, "Pasta")
    west, east = school("Sample West", day, fetch_status="stale"), school("Sample East", day, fetch_status="ok")
    assert statuses(west, east) == ["stale", "normal"]
    assert statuses(west, east, source_state="error") == ["stale", "stale"]
    assert statuses(school("Sample West", day), school("Sample East", day)) == ["normal", "normal"]
    assert statuses(school("Sample West", day, fetch_status=None), east) == ["stale", "normal"]
    # Selected, but not reported, malformed or ambiguous.
    assert statuses(east) == ["normal", "unavailable"]
    assert statuses({"name": "Sample West", "days": "bad"}, east) == ["unavailable", "normal"]
    assert statuses(east, east, west) == ["unavailable", "stale"]


def test_unpublished_selection_text_never_becomes_a_school_title() -> None:
    result = menus(
        school("Selected school 1"),
        selection=json.dumps(["Family note", "Selected school 1", "Former school"]),
    )
    assert result == {"target": "2025-10-29", "schools": [
        {"title": "Selected school 1", "status": "normal", "days": []},
        {"title": "Selected school 2", "status": "unavailable", "days": []},
        {"title": "Selected school 3", "status": "unavailable", "days": []},
    ]}


def test_a_placeholder_never_takes_the_name_of_a_published_school() -> None:
    result = menus(
        school("Selected school 1", menu_day(WEDNESDAY, "Rice")), school("Sample West"),
        selection=json.dumps(["Sample West", "Absent"]),
    )
    assert result is not None
    assert [(row["title"], row["status"], row.get("other")) for row in result["schools"]] == [  # type: ignore[attr-defined]
        ("Selected school 1", "normal", True), ("Sample West", "normal", None), ("Selected school 2", "unavailable", None),
    ]


def test_hidden_school_is_neither_named_nor_counted_as_missing() -> None:
    result = menus(
        school("Withheld", hidden=True),
        school("Withheld", menu_day(WEDNESDAY, "Private")),
        school("Also withheld", hide_on_calendars="1"),
        selection=json.dumps(["Withheld", "Also withheld", "Absent"]),
    )
    assert result == {"target": "2025-10-29", "schools": [
        {"title": "Selected school 1", "status": "unavailable", "days": []},
    ]}


def test_unreadable_days_are_marked_and_hidden_ones_stay_hidden() -> None:
    result = menus(school(
        "Sample West",
        menu_day(WEDNESDAY, "https://example.test"),
        menu_day(WEDNESDAY + timedelta(days=1), "One"),
        menu_day(WEDNESDAY + timedelta(days=1), "Two"),
        menu_day(WEDNESDAY + timedelta(days=2), "sensor.private_menu"),
        menu_day(WEDNESDAY + timedelta(days=5), "Hidden", hidden=True),
        menu_day(WEDNESDAY + timedelta(days=6), "Pasta", month=13),
        menu_day(WEDNESDAY + timedelta(days=7), items=[{"name": "Pasta", "role": "other"}]),
        menu_day(WEDNESDAY + timedelta(days=8), "Good"),
        "malformed",
    ), school("Sample East", menu_day(WEDNESDAY, "Hidden school"), hidden=True))
    assert result is not None
    assert result["schools"] == [{"title": "Sample West", "status": "normal", "days": [
        {"date": "2025-10-29", "unreadable": True},
        {"date": "2025-10-30", "unreadable": True},
        {"date": "2025-10-31", "unreadable": True},
        {"date": "2025-11-05", "unreadable": True},
        {"date": "2025-11-06", "options": ["Good"]},
    ]}]


@pytest.mark.parametrize("visibility", [(True, True), (True, False), (False, True), (False, False, True, False)])
def test_hidden_duplicate_withholds_the_date_in_any_order(visibility: tuple[bool, ...]) -> None:
    result = menus(school(
        "Sample West",
        menu_day(WEDNESDAY, "Pasta"),
        *(menu_day(date(2025, 11, 3), "Withheld", hidden=hidden) for hidden in visibility),
    ))
    assert result is not None
    assert result["schools"][0]["days"] == [{"date": "2025-10-29", "options": ["Pasta"]}]  # type: ignore[index]


@pytest.mark.parametrize("changes", [
    {"season": False}, {"source_state": "unavailable"}, {"source_state": None}, {"source_state": "stale"},
    {"selection": None}, {"selection": "[]"}, {"selection": "bad"}, {"now": datetime(2025, 10, 29)},
])
def test_closed_gates_and_unusable_inputs_send_nothing(changes: dict[str, object]) -> None:
    assert menus(school("Sample West", menu_day(WEDNESDAY, "Pasta")), **changes) is None


def test_malformed_attributes_send_nothing() -> None:
    cases: list[dict[str, object]] = [{}, {"schools": "bad", "show_tomorrow_after": "15:30:00"}, {"schools": []}]
    for attrs in cases:
        assert lunch_menus(attrs, selection=BOTH, now=NOW, source_state="ok", season=True) is None


def test_size_is_bounded_and_the_cut_is_visible_or_furthest_away() -> None:
    long = menus(school("Sample West", menu_day(WEDNESDAY, "A" * 1000, "🍎" * 200, "Never")))
    assert long is not None
    options = long["schools"][0]["days"][0]["options"]  # type: ignore[index]
    assert options == ["A" * 1000, "🍎" * 11 + "…"]

    names = [f"School {index}" for index in range(4)]
    days = [menu_day(WEDNESDAY + timedelta(days=index), "Pasta") for index in range(-20, 80)]
    many = menus(*(school(name, *days) for name in names), selection=json.dumps(names))
    assert many is not None
    kept = [[day["date"] for day in row["days"]] for row in many["schools"]]  # type: ignore[attr-defined]
    assert sum(map(len, kept)) == 256
    assert all(WEDNESDAY.isoformat() in dates and dates == sorted(dates) for dates in kept)
    assert max(max(dates) for dates in kept) < "2026-01-16"
