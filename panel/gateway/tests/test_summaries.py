from __future__ import annotations

from datetime import datetime

import pytest

from panel_gateway.summaries import KEYS, summary


def test_summary_attribute_allowlist() -> None:
    assert KEYS == {
        "countdown": {"active_countdown"},
        "notifications": {"notifications", "active_index"},
        "lunch": {"schools", "show_tomorrow_after"},
        "schedule": {"today", "next"},
    }
    assert summary("other", {"text": "unrelated"}) is None


def test_countdown_uses_only_active_title_and_remaining_text() -> None:
    attrs = {
        "active_countdown": {
            "title": "  Bake sale  ",
            "countdown_text": "3 days",
            "subtitle": "unrelated",
            "image_url": "https://example.test/image.png",
        },
        "countdowns": [{"title": "Other event", "countdown_text": "14 days"}],
    }
    assert summary("countdown", attrs) == "Bake sale — 3 days"
    for title, shown in (
        ("Party at 7 p.m., see example.com", "Party at 7 p.m., see example.com — 3 days"), ("token=sample", None), ("  ", None),
        ("x" * 1025, None),
    ):
        assert summary("countdown", {"active_countdown": {"title": title, "countdown_text": "3 days"}}) == shown
    assert summary("countdown", {"active_countdown": None}) is None
    assert summary("countdown", {"active_countdown": {"title": "Event"}}) is None


def test_notification_uses_only_the_active_message_text() -> None:
    attrs = {
        "notifications": [
            {"text": "Inactive message"},
            {
                "text": "Piano lesson at 3:40",
                "image_url": "https://example.test/image.png",
            },
        ],
        "active_index": 1,
        "placeholder_url": "https://example.test/placeholder.png",
    }
    assert summary("notifications", attrs) == "Piano lesson at 3:40"
    assert summary("notifications", {**attrs, "notifications": []}) is None
    assert (
        summary(
            "notifications",
            {key: val for key, val in attrs.items() if key != "active_index"},
        )
        is None
    )


@pytest.mark.parametrize("index", [True, -1, 2, "0", None])
def test_notification_rejects_invalid_index(index: object) -> None:
    assert (
        summary(
            "notifications",
            {"notifications": [{"text": "Message"}], "active_index": index},
        )
        is None
    )


@pytest.mark.parametrize(
    "text",
    [
        "<b>HTML</b>",
        "&#60;img src=x&#62;",
        "Visit https://example.test",
        "See //example.test",
        "See /local/photo",
        "See example.test",
        "javascript:alert(1)",
        "control\u202emarker",
        "line one\nline two",
        "x" * 1025,
        "  ",
        123,
    ],
)
def test_notification_rejects_unsafe_or_invalid_text(text: object) -> None:
    assert (
        summary("notifications", {"notifications": [{"text": text}], "active_index": 0})
        is None
    )


def test_notification_bounds_output_and_collection_size() -> None:
    notification = {"text": "é" * 300}
    attrs = {"notifications": [notification], "active_index": 0}
    assert summary("notifications", attrs) == "é" * 199 + "…"
    assert (
        summary("notifications", {**attrs, "notifications": [notification] * 129})
        is None
    )


def menu_day(day: int, month: int, year: int, name: str) -> dict[str, object]:
    return {
        "day": day,
        "month": month,
        "year": year,
        "items": [
            {"role": "option", "name": name},
            {"role": "includes", "name": "Fruit"},
        ],
    }


def lunch_attrs() -> dict[str, object]:
    return {
        "show_tomorrow_after": "15:30:00",
        "schools": [
            {"name": "Sample East", "days": [{"private": "Unselected detail"}]},
            {
                "name": "Sample West",
                "days": [
                    menu_day(27, 6, 2024, "Wrong year"),
                    menu_day(30, 6, 2025, "Monday special"),
                    menu_day(27, 6, 2025, "Friday special"),
                    menu_day(1, 7, 2025, "Tuesday special"),
                ],
            },
        ],
    }


@pytest.mark.parametrize(
    ("now", "target", "special"),
    [
        ("2025-06-27T19:29:59+00:00", "2025-06-27", "Friday special"),
        ("2025-06-27T19:30:00+00:00", "2025-06-30", "Monday special"),
        ("2025-06-28T11:00:00+00:00", "2025-06-30", "Monday special"),
        ("2025-06-30T01:00:00+00:00", "2025-06-30", "Monday special"),
        ("2025-06-30T19:30:00+00:00", "2025-07-01", "Tuesday special"),
    ],
)
def test_lunch_uses_eastern_cutoff_and_rolls_to_the_exact_menu_date(
    now: str, target: str, special: str
) -> None:
    assert (
        summary(
            "lunch",
            lunch_attrs(),
            selection='["Sample West"]',
            now=datetime.fromisoformat(now),
        )
        == f"{target} · Sample West — {special} with Fruit"
    )


@pytest.mark.parametrize(
    "selection",
    [
        None,
        "unavailable",
        '"Sample West"',
        '["Sample West", true]',
        '["sample west"]',
        "[]",
    ],
)
def test_lunch_requires_a_valid_selection_without_falling_back(
    selection: str | None,
) -> None:
    assert (
        summary(
            "lunch",
            lunch_attrs(),
            selection=selection,
            now=datetime.fromisoformat("2025-06-27T12:00:00+00:00"),
        )
        is None
    )


def test_lunch_requires_a_reliable_clock_cutoff_and_exact_date() -> None:
    attrs = lunch_attrs()
    selection = '["Sample West"]'
    assert summary("lunch", attrs, selection=selection) is None
    assert (
        summary("lunch", attrs, selection=selection, now=datetime(2025, 6, 27)) is None
    )
    now = datetime.fromisoformat("2025-06-27T12:00:00+00:00")
    assert (
        summary(
            "lunch",
            {**attrs, "show_tomorrow_after": "27:00:00"},
            selection=selection,
            now=now,
        )
        is None
    )
    assert summary(
        "lunch",
        {**attrs, "show_tomorrow_after": "00:00:00"},
        selection=selection,
        now=now,
    ) == ("2025-06-30 · Sample West — Monday special with Fruit")
    assert (
        summary(
            "lunch",
            attrs,
            selection=selection,
            now=datetime.fromisoformat("2026-06-27T12:00:00+00:00"),
        )
        is None
    )


def test_schedule_uses_only_supplied_dates_days_notes_and_visible_class_names() -> None:
    today = {"date": "2025-07-04", "day": None, "note": "Holiday"}
    attrs = {
        "today": today,
        "next": {
            "date": "2025-07-07",
            "day": 2,
            "note": "Early release",
            "classes": [
                {
                    "short": "Math",
                    "course": "Mathematics",
                    "icon": "https://example.test/icon",
                },
                {"course": "History"},
                {"short": "Hidden period", "hidden": "true"},
            ],
        },
        "dates": {"2025-07-05": 6},
    }
    assert (
        summary("schedule", attrs)
        == "2025-07-04 — Holiday · 2025-07-07 Day 2 — Math, History — Early release"
    )
    assert summary("schedule", {"today": today, "next": None}) == "2025-07-04 — Holiday"
    assert summary("schedule", {"today": None, "next": None}) is None


@pytest.mark.parametrize(
    "today",
    [
        {"date": "2025-02-30", "day": 2},
        {"date": "2025-07-04", "day": True},
        {"date": "2025-07-04", "day": 2, "classes": ["Math"]},
        {"date": "2025-07-04", "day": 2, "note": []},
        {"day": 2},
    ],
)
def test_schedule_rejects_malformed_rows(today: dict[str, object]) -> None:
    assert summary("schedule", {"today": today, "next": None}) is None


@pytest.mark.parametrize("status", ["stale", "error", None, True])
def test_lunch_summary_marks_stale_contributors_and_recovers(status: object) -> None:
    west = {
        "name": "West", "days": [menu_day(27, 6, 2025, "Pasta")],
        "fetch_status": status,
    }
    east = {
        "name": "East", "days": [menu_day(27, 6, 2025, "Soup")],
        "fetch_status": "ok",
    }
    attrs = {"schools": [west, east], "show_tomorrow_after": "15:30:00"}
    now = datetime.fromisoformat("2025-06-27T12:00:00+00:00")
    result = summary("lunch", attrs, selection='["West", "East"]', now=now, source_state="ok")
    assert result == "Stale · 2025-06-27 · West — Pasta with Fruit · East — Soup with Fruit"
    # An unselected stale school does not qualify the selected fresh meal.
    assert summary("lunch", attrs, selection='["East"]', now=now) == (
        "2025-06-27 · East — Soup with Fruit"
    )
    west["fetch_status"] = "ok"
    assert summary("lunch", attrs, selection='["West"]', now=now) == (
        "2025-06-27 · West — Pasta with Fruit"
    )


def test_lunch_summary_ignores_stale_noncontributors_and_keeps_error_compatibility() -> None:
    attrs = {
        "schools": [
            {"name": "West", "days": [menu_day(27, 6, 2025, "Pasta")]},
            {"name": "East", "days": [], "fetch_status": "stale"},
            {"name": "Hidden", "days": [menu_day(27, 6, 2025, "Soup")],
             "fetch_status": "stale", "hidden": True},
        ],
        "show_tomorrow_after": "15:30:00",
    }
    now = datetime.fromisoformat("2025-06-27T12:00:00+00:00")
    expected = "2025-06-27 · West — Pasta with Fruit"
    selection = '["West", "East", "Hidden"]'
    assert summary("lunch", attrs, selection=selection, now=now) == expected
    assert summary("lunch", attrs, selection=selection, now=now, source_state="error") == (
        f"Stale · {expected}"
    )


@pytest.mark.parametrize("hidden_first", [True, False])
@pytest.mark.parametrize("scope", ["school", "day"])
@pytest.mark.parametrize("flag", [{"hidden": True}, {"hide_on_calendars": "1"}])
def test_lunch_summary_withholds_hidden_duplicates_but_keeps_other_schools(
    hidden_first: bool, scope: str, flag: dict[str, object],
) -> None:
    day = menu_day(27, 6, 2025, "Withheld")
    west: dict[str, object] = {"name": "West", "days": [day], "fetch_status": "stale"}
    record = west if scope == "school" else day
    copies = [record, {**record, **flag}]
    if hidden_first:
        copies.reverse()
    schools = copies if scope == "school" else [{**west, "days": copies}]
    east = {"name": "East", "days": [menu_day(27, 6, 2025, "Soup")]}
    attrs = {"schools": [*schools, east], "show_tomorrow_after": "15:30:00"}
    now = datetime.fromisoformat("2025-06-27T12:00:00+00:00")
    assert summary("lunch", attrs, selection='["West"]', now=now) is None
    assert summary("lunch", attrs, selection='["West", "East"]', now=now) == (
        "2025-06-27 · East — Soup with Fruit"
    )


def test_notice_only_lunch_day() -> None:
    day = {"year": 2025, "month": 6, "day": 27, "items": [], "notice": "Bring lunch"}
    attrs = {
        "schools": [{"name": "West", "days": [day]}],
        "show_tomorrow_after": "12:00:00",
    }
    result = summary(
        "lunch",
        attrs,
        selection='["West"]',
        now=datetime.fromisoformat("2025-06-27T12:00:00+00:00"),
    )
    assert result and "Bring lunch" in result


def test_menu_keeps_notice_alongside_options() -> None:
    day = {
        "year": 2025, "month": 6, "day": 27, "notice": "Early release",
        "items": [{"role": "option", "name": "Pasta"}],
    }
    result = summary(
        "lunch",
        {"schools": [{"name": "West", "days": [day]}], "show_tomorrow_after": "12:00:00"},
        selection='["West"]',
        now=datetime.fromisoformat("2025-06-27T12:00:00+00:00"),
    )
    assert result and "Early release — Pasta" in result
