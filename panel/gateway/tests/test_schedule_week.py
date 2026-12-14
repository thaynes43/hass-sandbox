from datetime import datetime

import pytest

from panel_gateway.schedule_week import schedule_week
from panel_gateway.summaries import summary

NOW = datetime.fromisoformat("2025-03-08T04:59:00+00:00")


def test_projects_the_published_schema_in_new_york_date_order() -> None:
    attrs = {
        "today": {"date": "2025-03-07", "note": "Early release", "day": 2},
        "next": {"date": "2025-03-10", "day": 3},
        "days": {
            "2025-03-14": {"day": 4},
            "2025-03-13": {"classes": [{"course": "Art"}]},
            "2025-03-07": {"classes": [{"short": "Math", "course": "Mathematics"}]},
            "2025-03-10": {"day": 3, "classes": [{"course": "Science"}]},
            "2025-03-06": {"day": 6},
        },
        "cycle": {"3": [{"course": "Recurring class"}]},
        "dates": {"2025-03-11": 4},
        "closures": {"2025-03-12": "Unapproved closure"},
        "notes": {"2025-03-08": "Unapproved note"},
        "school": "Private setting",
        "sources": {"powerschool": {"error": "Private response"}},
    }

    assert schedule_week(attrs, now=NOW, source_state="ok", season=True) == [
        {
            "date": "2025-03-07",
            "title": "Day 2",
            "text": "Math — Early release",
            "status": "normal",
        },
        {"date": "2025-03-10", "title": "Day 3", "text": "Science", "status": "normal"},
        {"date": "2025-03-13", "title": "Schedule", "text": "Art", "status": "normal"},
    ]
    after_midnight = datetime.fromisoformat("2025-03-08T05:00:00+00:00")
    assert schedule_week(attrs, now=after_midnight, source_state="ok", season=True) == [
        {"date": "2025-03-10", "title": "Day 3", "text": "Science", "status": "normal"},
        {"date": "2025-03-13", "title": "Schedule", "text": "Art", "status": "normal"},
        {"date": "2025-03-14", "title": "Day 4", "text": "", "status": "normal"},
    ]


def test_uses_cycle_for_a_published_day_and_preserves_note_only_rows() -> None:
    attrs = {
        "today": {"date": "2025-03-07", "note": "No school"},
        "next": {"date": "2025-03-10", "day": 1},
        "cycle": {
            "1": [
                {"short": "Geometry", "course": "Mathematics", "room": "Private room"},
                {"course": "History", "period": "Private period"},
                {"short": "Hidden recurring class", "hidden": "true"},
                {"course": "History"},
            ],
            "2": [{"course": "Rotation without a date"}],
        },
    }

    assert schedule_week(attrs, now=NOW, source_state="partial", season=True) == [
        {
            "date": "2025-03-07",
            "title": "Schedule",
            "text": "No school",
            "status": "partial",
        },
        {
            "date": "2025-03-10",
            "title": "Day 1",
            "text": "Geometry, History",
            "status": "partial",
        },
    ]


def test_hidden_and_unsafe_fields_never_reappear_from_cycle() -> None:
    attrs = {
        "today": {
            "date": "2025-03-07",
            "day": 1,
            "note": "input_text.private_schedule",
        },
        "next": {"date": "2025-03-08", "day": 2, "note": "<strong>Unsafe</strong>"},
        "days": {
            "2025-03-07": {"classes": [{"course": "Private", "hidden": "true"}]},
            "2025-03-08": {
                "classes": [
                    {"course": "Hidden boolean", "hidden": True},
                    {"course": "Hidden malformed", "hidden": "TRUE"},
                    {"short": "https://example.test/schedule", "course": "Reading"},
                    {"course": "Math\u202e"},
                    {"short": "sensor.school_02", "course": "History"},
                    {"course": "<i>Private</i>"},
                    {
                        "room": "Private room",
                        "id": "Private ID",
                        "icon": "Private icon",
                    },
                ],
            },
        },
        "cycle": {"1": [{"course": "Private"}], "2": [{"course": "Recurring class"}]},
    }

    assert schedule_week(attrs, now=NOW, source_state="ok", season=True) == [
        {"date": "2025-03-07", "title": "Day 1", "text": "", "status": "normal"},
        {
            "date": "2025-03-08",
            "title": "Day 2",
            "text": "Reading, History",
            "status": "normal",
        },
    ]


def test_handles_invalid_dates_rows_days_and_duplicate_publications() -> None:
    attrs = {
        "today": {"date": "2025-03-07", "day": True, "note": "Published note"},
        "next": {"date": "2025-03-07", "day": 3, "note": "Duplicate note"},
        "days": {
            "2025-03-07": {"day": 2, "classes": [None, {"course": "Science"}]},
            "2025-03-08": None,
            "2025-03-09": {"date": "2025-03-10", "day": 0, "note": []},
            "2025-03-10": {"day": "4", "note": "Published closure"},
            "2025-03-11": {"day": 99, "classes": {"course": "Invalid"}},
            "20250312": {"day": 5},
            "2025-02-30": {"day": 5},
        },
        "cycle": "invalid",
    }

    assert schedule_week(attrs, now=NOW, source_state="ok", season=True) == [
        {
            "date": "2025-03-07",
            "title": "Day 2",
            "text": "Science — Published note",
            "status": "normal",
        },
        {
            "date": "2025-03-10",
            "title": "Schedule",
            "text": "Published closure",
            "status": "normal",
        },
    ]
    assert (
        schedule_week(
            {
                "next": {"date": "", "note": "No school days scheduled"},
                "cycle": {"1": []},
            },
            now=NOW,
            source_state="partial",
            season=True,
        )
        == []
    )


@pytest.mark.parametrize(
    "state", [None, "unknown", "unavailable", "error", "unexpected"]
)
def test_unusable_source_state_has_no_rows(state: str | None) -> None:
    attrs = {"today": {"date": "2025-03-07", "day": 1}}
    assert schedule_week(attrs, now=NOW, source_state=state, season=True) == []


def test_season_gate_and_naive_clock_fail_closed() -> None:
    attrs = {"today": {"date": "2025-03-07", "day": 1}}
    assert schedule_week(attrs, now=NOW, source_state="ok", season=False) == []
    assert (
        schedule_week(
            attrs, now=NOW.replace(tzinfo=None), source_state="ok", season=True
        )
        == []
    )


def test_limits_the_window_and_text_in_utf16_units() -> None:
    attrs = {
        "days": {f"2025-03-{value:02}": {"note": "🎨" * 300} for value in range(6, 16)}
    }

    rows = schedule_week(attrs, now=NOW, source_state="ok", season=True)

    assert [row["date"] for row in rows] == [
        f"2025-03-{value:02}" for value in range(7, 14)
    ]
    for row in rows:
        assert len(row["title"].encode("utf-16-le")) <= 80 * 2
        assert len(row["text"].encode("utf-16-le")) <= 512 * 2
        assert row["text"] == "🎨" * 255 + "…"


@pytest.mark.parametrize("hidden", ["today", "dated"])
def test_hidden_date_cannot_leak_via_another_projection(hidden: str) -> None:
    stamp = "2025-03-07"
    today = {"date": stamp, "day": 1, "hidden": hidden == "today", "note": "Hidden note"}
    dated = {"hidden": hidden == "dated", "classes": [{"short": "Hidden class"}]}
    attrs = {"today": today, "days": {stamp: dated}}
    assert schedule_week(attrs, now=NOW, source_state="ok", season=True) == []
    assert summary("schedule", attrs, now=NOW, source_state="ok") is None
