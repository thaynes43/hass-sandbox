from datetime import datetime

import pytest

from panel_gateway.schedule_week import schedule_week
from panel_gateway.summaries import summary

NOW = datetime.fromisoformat("2025-03-08T04:59:00+00:00")


def off(stamp: str, title: str = "No school", status: str = "normal") -> dict[str, str]:
    return {"date": stamp, "title": title, "text": "No classes.", "status": status}


WEEKEND = [off("2025-03-08"), off("2025-03-09")]


def named(*names: str) -> list[dict[str, str]]:
    return [{"name": name, "icon": "school"} for name in names]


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
        "closures": {"2025-03-12": "Made-up Day--No School"},
        "notes": {"2025-03-08": "Unapproved note"},
        "school": "Private setting",
        "sources": {"powerschool": {"error": "Private response"}},
    }
    listed = [
        {"date": "2025-03-10", "title": "Day 3", "text": "Science", "status": "normal",
         "classes": [{"name": "Science", "icon": "school"}]},
        # The calendar counts the rotation on where the portal lists nothing yet.
        {"date": "2025-03-11", "title": "Day 4", "text": "", "status": "normal"},
        {"date": "2025-03-12", "title": "Made-up Day · No school", "text": "No classes.", "status": "normal"},
        {"date": "2025-03-13", "title": "Schedule", "text": "Art", "status": "normal",
         "classes": [{"name": "Art", "icon": "school"}]},
    ]

    assert schedule_week(attrs, now=NOW, source_state="ok", season=True) == [
        {
            "date": "2025-03-07",
            "title": "Day 2",
            "text": "Math — Early release",
            "status": "normal",
            "note": "Early release",
            "classes": [{"name": "Math", "icon": "school"}],
        },
        *WEEKEND,
        *listed,
    ]
    after_midnight = datetime.fromisoformat("2025-03-08T05:00:00+00:00")
    assert schedule_week(attrs, now=after_midnight, source_state="ok", season=True) == [
        *WEEKEND,
        *listed,
        {"date": "2025-03-14", "title": "Day 4", "text": "", "status": "normal"},
    ]


def test_uses_cycle_for_a_published_day_and_preserves_note_only_rows() -> None:
    attrs = {
        "today": {"date": "2025-03-07", "note": "No school"},
        "next": {"date": "2025-03-10", "day": 1},
        "cycle": {
            "1": [
                {"short": "Geometry", "course": "Mathematics", "room": "Room 4"},
                {"course": "History", "period": "Private period"},
                {"short": "Recurring lunch", "hidden": "true"},
                {"course": "History"},
            ],
            "2": [{"course": "Rotation without a date"}],
        },
    }

    assert schedule_week(attrs, now=NOW, source_state="partial", season=True) == [
        off("2025-03-07", status="partial"),
        off("2025-03-08", status="partial"),
        off("2025-03-09", status="partial"),
        {
            "date": "2025-03-10",
            "title": "Day 1",
            # The one-line summary keeps to the classes of the Home card.
            "text": "Geometry, History",
            "status": "partial",
            "classes": [
                {**named("Geometry")[0], "who": "Room 4"}, *named("History"),
                {**named("Recurring lunch")[0], "quiet": True}, *named("History"),
            ],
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
            "2025-03-07": {"classes": [{"course": "Private", "private": True}]},
            "2025-03-08": {
                "classes": [
                    {"course": "Private lesson", "private": "true"},
                    {"course": "Private copy", "hide_on_calendars": "1"},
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
            "classes": named("Reading", "History"),
        },
        off("2025-03-09"),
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
            "note": "Published note",
            "classes": named("Science"),
        },
        *WEEKEND,
        {
            "date": "2025-03-10",
            "title": "Schedule",
            "text": "Published closure",
            "status": "normal",
            "note": "Published closure",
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
        "days": {f"2025-03-{value:02}": {"day": 1, "note": "🎨" * 300} for value in range(6, 16)}
    }

    rows = schedule_week(attrs, now=NOW, source_state="ok", season=True)

    assert [row["date"] for row in rows] == [
        f"2025-03-{value:02}" for value in range(7, 14)
    ]
    for row in rows:
        assert len(str(row["title"]).encode("utf-16-le")) <= 80 * 2
        assert len(str(row["text"]).encode("utf-16-le")) <= 512 * 2
        assert row["text"] == "🎨" * 255 + "…"


@pytest.mark.parametrize("hidden", ["today", "dated"])
def test_hidden_date_cannot_leak_via_another_projection(hidden: str) -> None:
    stamp = "2025-03-07"
    today = {"date": stamp, "day": 1, "hidden": hidden == "today", "note": "Hidden note"}
    dated = {"hidden": hidden == "dated", "classes": [{"short": "Hidden class"}]}
    attrs = {"today": today, "days": {stamp: dated}}
    rows = schedule_week(attrs, now=NOW, source_state="ok", season=True)
    assert rows == WEEKEND and "idden" not in repr(rows)
    assert summary("schedule", attrs, now=NOW, source_state="ok") is None


def test_classes_keep_published_order_and_repeats_with_teacher_room_and_period_row() -> None:
    attrs = {
        "today": {"date": "2025-03-07", "day": 1, "note": "Early release"},
        "days": {
            "2025-03-07": {
                "classes": [
                    {"short": "Math", "period": "6B1", "start": "08:15", "end": "09:05", "icon": "mdi:earth",
                     "teacher": "Doe, Jane", "room": "R1", "student_id": "Private ID"},
                    {"course": "Lunch", "period": "6B2", "hidden": "true", "teacher": "Lunch, X", "room": "Hall"},
                    {"course": "Private class", "period": "6B2", "private": "true", "teacher": "Private teacher"},
                    {"course": "History", "period": "6B3", "start": "11:45", "end": "12:25", "teacher": "<b>Doe</b>"},
                    {"short": "Math", "period": "6B4", "start": "12:25", "end": "13:15", "room": "sensor.room_1"},
                ]
            }
        },
        "cycle": {
            "1": [{"course": "Wrong fallback", "period": "6B3"}, {"course": "Advisory", "period": "ADV", "hidden": "true"}],
            "2": [{"course": "Math", "period": "6B1"}, {"course": "Other", "period": "6PA"}],
        },
    }
    row = schedule_week(attrs, now=NOW, source_state="ok", season=True)[0]
    assert row == {
        "date": "2025-03-07", "title": "Day 1", "status": "normal",
        "text": "Math, History — Early release", "note": "Early release",
        "classes": [
            {"name": "Math", "icon": "earth", "period": "2", "who": "Doe, Jane · R1", "time": "8:15–9:05 AM"},
            # PowerSchool's stand-in for a teacher only repeats the name. A period of no rotation day has no row.
            {"name": "Lunch", "icon": "school", "who": "Hall", "quiet": True},
            {"name": "History", "icon": "school", "period": "3", "time": "11:45 AM–12:25 PM"},
            {"name": "Math", "icon": "school", "time": "12:25–1:15 PM"},
        ],
    }


def test_the_first_day_back_follows_a_week_that_ends_in_a_break() -> None:
    def seen(attrs: dict[str, object], now: str) -> list[tuple[object, object]]:
        rows = schedule_week(attrs, now=datetime.fromisoformat(now), source_state="ok", season=True)
        return [(str(row["date"])[5:], row["title"]) for row in rows]

    dates = {"2031-12-22": 5, "2031-12-23": 6, "2032-01-05": 1, "2032-01-06": 2}
    attrs: dict[str, object] = {
        "today": {"date": "2031-12-22", "day": 5}, "next": {"date": "2031-12-23", "day": 6}, "dates": dates,
        "closures": {f"2031-12-{day}": "Winter break" for day in (24, 25, 26, 29, 30, 31)}, "cycle": {"1": [{"short": "Art"}]},
    }
    weekend = [("12-27", "No school"), ("12-28", "No school")]
    assert seen(attrs, "2031-12-22T12:00:00-05:00") == [
        ("12-22", "Day 5"), ("12-23", "Day 6"), *((f"12-{day}", "Winter break · No school") for day in (24, 25, 26)),
        *weekend, ("01-05", "Day 1"),
    ]
    # Its classes come from the rotation, and it is found through the publisher's next day as well.
    attrs |= {"dates": {}, "closures": {}, "today": {"date": "2031-12-24", "note": "No School"},
              "next": {"date": "2032-01-05", "day": 1}}
    assert seen(attrs, "2031-12-24T12:00:00-05:00") == [
        *((f"12-{day}", "No school") for day in range(24, 31)), ("01-05", "Day 1"),
    ]
    assert schedule_week(attrs, now=datetime.fromisoformat("2031-12-24T12:00:00-05:00"), source_state="ok", season=True)[-1][
        "classes"] == named("Art")
    # With school on the last weekday the strip stays at seven days, and a day nobody lists is no first day.
    attrs |= {"dates": {f"2031-12-{day}": day % 6 + 1 for day in (24, 25, 26, 29, 30, 31)}, "today": {}, "next": {}}
    assert len(seen(attrs, "2031-12-24T12:00:00-05:00")) == 7
    attrs["dates"] = {"2031-12-24": 1, "bad": 2, "2032-01-05": 9, "2032-02-30": 1, "20320105": 1}
    assert seen(attrs, "2031-12-24T12:00:00-05:00") == [("12-24", "Day 1"), *weekend]


def test_today_is_a_day_off_while_the_household_says_so() -> None:
    attrs = {"today": {"date": "2025-03-07", "day": 1}, "next": {"date": "2025-03-10", "day": 2}}
    rows = schedule_week(attrs, now=NOW, source_state="ok", season=True, out=True)
    assert rows == [off("2025-03-07"), *WEEKEND, {"date": "2025-03-10", "title": "Day 2", "text": "", "status": "normal"}]


@pytest.mark.parametrize(
    ("start", "end"),
    [("8:00", "09:00"), ("24:00", "25:00"), ("08:60", "09:00"),
     ("09:00", "08:00"), ("08:00", "08:00"), ("23:00", "01:00"),
     ("08:00", None), (800, "09:00"), ("08:00 AM", "09:00 AM"),
     ("08:00\n", "09:00"), ("０８:００", "09:00")],
)
def test_invalid_clock_pairs_are_omitted_without_hiding_class(start: object, end: object) -> None:
    attrs = {"today": {"date": "2025-03-07", "day": 1}, "cycle": {
        "1": [{"course": "Reading", "period": "6B1", "start": start, "end": end}]
    }}
    row = schedule_week(attrs, now=NOW, source_state="ok", season=True)[0]
    assert row["classes"] == [{"name": "Reading", "icon": "school", "period": "1"}]


@pytest.mark.parametrize("period", [None, True, 1, "Private period", "A209 room", "1<script>",
                                     "sensor.private", "A" * 17, "6B1\n", "６Ｂ１"])
def test_period_is_only_a_bounded_ascii_token(period: object) -> None:
    block = {"course": "Art", "period": period}
    attrs = {"today": {"date": "2025-03-07", "classes": [block]}, "cycle": {"1": [block]}}
    assert schedule_week(attrs, now=NOW, source_state="ok", season=True)[0]["classes"] == named("Art")


def test_class_texts_are_bounded_in_utf16_units() -> None:
    attrs = {"today": {"date": "2025-03-07", "day": 1, "note": "🎨" * 300}, "cycle": {
        "1": [{"short": "🎨" * 32, "teacher": "é" * 64, "room": "R" * 65, "period": "A" * 16,
               "start": "00:00", "end": "12:59"}] * 32
    }}
    row = schedule_week(attrs, now=NOW, source_state="ok", season=True)[0]
    assert row["note"] == "🎨" * 255 + "…"
    assert row["classes"] == [
        {"name": "🎨" * 32, "icon": "school", "period": "1", "who": "é" * 64, "time": "12:00 AM–12:59 PM"}
    ] * 32

    attrs["cycle"] = {"1": [{"short": "🎨" * 33, "course": "Science"}]}
    assert schedule_week(attrs, now=NOW, source_state="ok", season=True)[0]["classes"] == named("Science")


def test_too_many_classes_or_only_unsafe_names_add_no_detail() -> None:
    for classes in ([{"course": "Art"}] * 33, [{"course": "🎨" * 33}],
                    [{"short": "sensor.private", "course": "<b>Private</b>"}]):
        attrs = {"today": {"date": "2025-03-07", "day": 1, "classes": classes}}
        assert "classes" not in schedule_week(attrs, now=NOW, source_state="ok", season=True)[0]
