from __future__ import annotations

import json
from datetime import date, datetime, timedelta

import pytest

from panel_gateway.lunch_week import lunch_week

FRIDAY = date(2025, 6, 27)
FRIDAY_AFTER_CUTOFF = datetime.fromisoformat("2025-06-27T19:30:00+00:00")
MONDAY = FRIDAY + timedelta(days=3)
SELECTED = '["Sample West"]'


def menu_day(stamp: date, name: str = "Pasta", **fields: object) -> dict[str, object]:
    return {
        "year": stamp.year,
        "month": stamp.month,
        "day": stamp.day,
        "items": [{"name": name, "role": "option"}],
        **fields,
    }


def school(name: str, *days: object, **fields: object) -> dict[str, object]:
    return {"name": name, "days": list(days), **fields}


def week(
    *schools: object,
    selection: str | None = SELECTED,
    now: datetime = FRIDAY_AFTER_CUTOFF,
    source_state: str | None = "ok",
    season: bool = True,
    cutoff: object = "15:30:00",
) -> list[dict[str, str]]:
    return lunch_week(
        {"schools": list(schools), "show_tomorrow_after": cutoff},
        selection=selection,
        now=now,
        source_state=source_state,
        season=season,
    )


def test_week_starts_on_local_today_and_only_includes_reported_dates() -> None:
    schools = [
        school("Sample East", menu_day(FRIDAY, "Other school")),
        school(
            "Sample West",
            menu_day(FRIDAY + timedelta(days=7), "Outside window"),
            menu_day(FRIDAY + timedelta(days=6), "Window end"),
            menu_day(FRIDAY.replace(year=2024), "Wrong year"),
            menu_day(MONDAY, notice="Early release", items=[]),
            menu_day(
                FRIDAY,
                notice="Special",
                items=[
                    {"name": "Pasta", "role": "option", "id": "internal"},
                    {"name": "Salad", "role": "option"},
                    {"name": "Fruit", "role": "includes"},
                ],
                url="https://example.test",
            ),
            next_month_id="internal",
        ),
    ]
    # This is Saturday in UTC and Friday in New York.
    assert week(*schools, now=datetime.fromisoformat("2025-06-28T02:00:00+00:00")) == [
        {
            "date": "2025-06-27",
            "title": "Sample West",
            "text": "Special — Pasta, Salad with Fruit",
            "menuLines": "Special\n1. Pasta\n2. Salad\nIncludes: Fruit",
            "status": "normal",
        },
        {
            "date": "2025-06-30",
            "title": "Sample West",
            "text": "Early release",
            "status": "normal",
        },
        {
            "date": "2025-07-03",
            "title": "Sample West",
            "text": "Window end",
            "status": "normal",
        },
    ]
    after_midnight = week(
        *schools, now=datetime.fromisoformat("2025-06-28T04:00:00+00:00")
    )
    assert [row["date"] for row in after_midnight] == [
        "2025-06-30",
        "2025-07-03",
        "2025-07-04",
    ]


@pytest.mark.parametrize(
    "selection",
    [
        None,
        "unavailable",
        "[]",
        '["sample west"]',
        '["Sample West ", "Sample West"]',
        '["Sample West", true]',
        '"Sample West"',
        '["Sample West", "<school>"]',
    ],
)
def test_invalid_or_missing_selection_has_no_fallback(selection: str | None) -> None:
    assert week(school("Sample West", menu_day(FRIDAY)), selection=selection) == []


@pytest.mark.parametrize(
    "source_state", [None, "unknown", "unavailable", "failed", "stale", "other"]
)
def test_unavailable_or_unrecognized_source_never_exposes_retained_rows(
    source_state: str | None,
) -> None:
    assert (
        week(school("Sample West", menu_day(FRIDAY)), source_state=source_state) == []
    )


def test_only_known_error_marks_retained_matching_rows_stale() -> None:
    west = school("Sample West", menu_day(FRIDAY), menu_day(MONDAY, "Pizza"))
    assert [
        (row["text"], row["status"]) for row in week(west, source_state="error")
    ] == [("Pasta", "stale"), ("Pizza", "stale")]
    assert (
        week(
            school("Sample West", menu_day(FRIDAY.replace(year=2024))),
            source_state="error",
        )
        == []
    )
    assert week(west, season=False, source_state="error") == []
    assert week(west, season=False) == []


def test_bad_cutoff_and_naive_clock_fail_closed() -> None:
    west = school("Sample West", menu_day(FRIDAY))
    assert week(west, cutoff=None) == []
    assert week(west, cutoff="24:00:00") == []
    assert week(west, now=datetime(2025, 6, 27)) == []


def test_partial_refresh_marks_only_the_failed_school_stale_without_extra_fields() -> None:
    west = school(
        "Sample West", menu_day(FRIDAY), fetch_status="stale",
        last_successful_fetch="2025-06-26T05:00:00-04:00",
    )
    east = school(
        "Sample East", menu_day(FRIDAY, "Soup"), fetch_status="ok",
        last_successful_fetch="2025-06-27T05:00:00-04:00",
    )
    rows = week(west, east, selection='["Sample West", "Sample East"]')
    assert [(row["title"], row["status"]) for row in rows] == [
        ("Sample West", "stale"), ("Sample East", "normal"),
    ]
    assert all(set(row) == {"date", "title", "text", "status"} for row in rows)
    west["fetch_status"] = "ok"
    assert all(
        row["status"] == "normal"
        for row in week(west, east, selection='["Sample West", "Sample East"]')
    )


def test_aggregate_failure_overrides_school_success_and_old_publishers_still_work() -> None:
    fresh = school("Sample West", menu_day(FRIDAY), fetch_status="ok")
    assert week(fresh, source_state="error")[0]["status"] == "stale"
    legacy = school("Sample West", menu_day(FRIDAY))
    assert week(legacy)[0]["status"] == "normal"
    assert week(legacy, source_state="error")[0]["status"] == "stale"
    assert week(fresh, season=False) == []
    assert week(fresh, selection='["Sample East"]') == []


@pytest.mark.parametrize("status", [None, True, False, 0, "unknown", "error", {}, []])
def test_unrecognized_school_fetch_status_cannot_claim_freshness(status: object) -> None:
    rows = week(school("Sample West", menu_day(FRIDAY), fetch_status=status))
    assert rows[0]["status"] == "stale"


@pytest.mark.parametrize(
    "bad_text",
    [
        "<p>Secret</p>",
        "https://example.test",
        "example.test",
        "sensor.example_1",
        "477e520f799eef24fcc155ae",
        "A&copy;",
        "Unsafe\u202ePasta",
        "A\nB",
        "A" * 1025,
    ],
)
def test_unsafe_and_overlong_rows_are_omitted_without_losing_other_dates(
    bad_text: str,
) -> None:
    west = school(
        "Sample West", menu_day(FRIDAY, bad_text), menu_day(MONDAY, "🍎" * 256)
    )
    result = week(west)
    assert [(row["date"], row["text"]) for row in result] == [
        ("2025-06-30", "🍎" * 256)
    ]


def test_title_uses_utf16_limit_and_invalid_school_does_not_hide_valid_school() -> None:
    maximum = "🍎" * 40
    oversized = "🍎" * 41
    assert week(
        school(oversized, menu_day(FRIDAY)),
        school(maximum, menu_day(FRIDAY)),
        selection=json.dumps([oversized, maximum]),
    ) == [{"date": "2025-06-27", "title": maximum, "text": "Pasta", "status": "normal"}]


def test_long_menus_show_a_bounded_preview_and_every_item_must_be_valid() -> None:
    west = school(
        "Sample West",
        menu_day(
            FRIDAY,
            "A" * 256,
            notice="B" * 256,
        ),
        menu_day(MONDAY, items=[{"role": "option", "name": "Pasta"}, {}]),
        menu_day(FRIDAY + timedelta(days=4), notice="Bring lunch", items=[]),
    )
    assert week(west) == [
        {
            "date": FRIDAY.isoformat(),
            "title": "Sample West",
            "text": "B" * 256 + " — " + "A" * 252 + "…",
            "status": "normal",
        },
        {
            "date": "2025-07-01",
            "title": "Sample West",
            "text": "Bring lunch",
            "status": "normal",
        },
    ]


def test_ambiguous_days_and_schools_and_hidden_inputs_are_omitted() -> None:
    west = school(
        "Sample West",
        menu_day(FRIDAY, "Duplicate date"),
        menu_day(FRIDAY, "Duplicate date"),
        menu_day(FRIDAY + timedelta(days=1), hidden=True),
        menu_day(FRIDAY + timedelta(days=2), items=[]),
        menu_day(
            MONDAY,
            items=[
                {"name": "Hidden", "role": "option", "hidden": "true"},
                {"name": "Also hidden", "role": "option", "hide_on_calendars": "1"},
                {"name": "Visible", "role": "option"},
            ],
        ),
        menu_day(FRIDAY + timedelta(days=4), "Malformed", day=True),
    )
    rows = week(
        west,
        school("Hidden School", menu_day(MONDAY), hidden=True),
        school("Duplicate School", menu_day(MONDAY)),
        school("Duplicate School", menu_day(MONDAY, "Different")),
        selection='["Sample West", "Hidden School", "Duplicate School"]',
    )
    assert rows == [
        {
            "date": "2025-06-30",
            "title": "Sample West",
            "text": "Visible",
            "status": "normal",
        },
    ]


@pytest.mark.parametrize(
    ("now", "target"),
    [
        (datetime.fromisoformat("2025-06-27T19:29:59+00:00"), FRIDAY),
        (FRIDAY_AFTER_CUTOFF, MONDAY),
        (datetime.fromisoformat("2025-06-28T12:00:00+00:00"), MONDAY),
    ],
)
def test_overflow_keeps_the_cutoff_target_and_preserves_chronological_order(
    now: datetime, target: date
) -> None:
    names = [f"School {index}" for index in range(16)]
    days = [FRIDAY + timedelta(days=index) for index in range(7)]
    rows = week(
        *(school(name, *(menu_day(day) for day in days)) for name in names),
        selection=json.dumps(names),
        now=now,
    )
    assert len(rows) == 28
    assert [row["date"] for row in rows] == sorted(row["date"] for row in rows)
    assert [row["title"] for row in rows if row["date"] == target.isoformat()] == names


@pytest.mark.parametrize("key", ["year", "month", "day"])
def test_out_of_range_component_preserves_other_days(key: str) -> None:
    broken = menu_day(FRIDAY, "NeverShow")
    broken[key] = 10**20
    rows = week(school("Sample West", broken, menu_day(MONDAY)))
    assert [row["text"] for row in rows] == ["Pasta"]

def test_preview_does_not_split_an_emoji() -> None:
    rows = week(school("Sample West", menu_day(FRIDAY, "🍎" * 257)))
    assert rows[0]["text"] == "🍎" * 255 + "…"


def test_menu_lines_keep_published_option_boundaries_for_both_schools() -> None:
    rows = week(
        school(
            "Sample West",
            menu_day(
                MONDAY,
                notice="Special menu",
                items=[
                    {"role": "option", "name": "Main, sides", "id": "internal"},
                    {"role": "option", "name": "Sandwich"},
                    {"role": "option", "name": "Hidden option", "hidden": True},
                    {"role": "includes", "name": "Fruit"},
                    {"role": "includes", "name": "Milk"},
                    {"role": "includes", "name": "Hidden side", "hide_on_calendars": "1"},
                ],
            ),
        ),
        school(
            "Sample East",
            menu_day(MONDAY, items=[
                {"role": "option", "name": "Soup"},
                {"role": "option", "name": "Salad"},
            ]),
        ),
        selection='["Sample West", "Sample East"]',
    )
    assert rows == [
        {
            "date": MONDAY.isoformat(),
            "title": "Sample West",
            "text": "Special menu — Main, sides, Sandwich with Fruit, Milk",
            "menuLines": "Special menu\n1. Main, sides\n2. Sandwich\nIncludes: Fruit & Milk",
            "status": "normal",
        },
        {
            "date": MONDAY.isoformat(),
            "title": "Sample East",
            "text": "Soup, Salad",
            "menuLines": "1. Soup\n2. Salad",
            "status": "normal",
        },
    ]


def test_single_visible_option_and_notice_only_keep_the_original_row_shape() -> None:
    rows = week(school(
        "Sample West",
        menu_day(FRIDAY, notice="Bring lunch", items=[]),
        menu_day(MONDAY, items=[
            {"role": "option", "name": "Pasta"},
            {"role": "option", "name": "Hidden", "hidden": True},
            {"role": "includes", "name": "Fruit"},
        ]),
    ))
    assert [row["text"] for row in rows] == ["Bring lunch", "Pasta with Fruit"]
    assert all(set(row) == {"date", "title", "text", "status"} for row in rows)


@pytest.mark.parametrize("suffix", ["", "A"])
def test_menu_lines_use_utf16_limit_and_overflow_only_drops_optional_field(suffix: str) -> None:
    first = "🍎" * 251 + suffix
    rows = week(school("Sample West", menu_day(MONDAY, items=[
        {"role": "option", "name": first},
        {"role": "option", "name": "Pie"},
    ])))
    assert rows[0]["text"] == f"{first}, Pie"
    if suffix:
        assert "menuLines" not in rows[0]
    else:
        assert rows[0]["menuLines"] == f"1. {first}\n2. Pie"
        assert len(rows[0]["menuLines"].encode("utf-16-le")) == 1024


@pytest.mark.parametrize("bad_item", [
    {"role": "option", "name": "sensor.private_menu"},
    {"role": "includes", "name": "https://example.test"},
    {"role": "option", "name": "Unvalidated\nline"},
    {"role": "other", "name": "Unexpected role"},
])
def test_menu_lines_never_bypass_visible_item_validation(bad_item: dict[str, object]) -> None:
    rows = week(school(
        "Sample West",
        menu_day(FRIDAY, items=[
            {"role": "option", "name": "Pasta"},
            {"role": "option", "name": "Soup"},
            bad_item,
        ]),
        menu_day(MONDAY),
    ))
    assert rows == [{
        "date": MONDAY.isoformat(), "title": "Sample West", "text": "Pasta", "status": "normal",
    }]
