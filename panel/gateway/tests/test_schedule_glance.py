"""scheduleGlance (OP1043 H11): today and next from the published school schedule.

Every name, note and date here is invented; no household data.
"""

from __future__ import annotations

import ast
import copy
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest

from panel_gateway.connected import load_policy, project_view
from panel_gateway.policy import Policy
from panel_gateway.schedule_glance import KNOWN_ICONS, schedule_glance
from panel_gateway.schedule_week import schedule_week
from panel_gateway.summaries import summary
from tests.harness import Harness, async_test, of_type
from tests.test_connected import _item
from tests.test_home_summary import SCHEDULE, SEASON, _config

APP = Path(__file__).resolve().parents[3] / "appdaemon/apps/school_schedule_app/school_schedule_app.py"
# Monday 2025-03-10, noon in New York (daylight time began the day before).
NOW = datetime(2025, 3, 10, 16, tzinfo=UTC)
ROW_KEYS = {"date", "day", "note", "icons"}


def _cls(name: str, icon: str | None = None, **extra: object) -> dict[str, object]:
    row: dict[str, object] = {"course": f"{name} 6", "short": name, "room": "R1", **extra}
    if icon is not None:
        row["icon"] = icon
    return row


def _published() -> dict[str, Any]:
    """The shape SchoolScheduleApp._build_attributes publishes, with invented values."""
    return {
        "school": "Sample West",
        "cycle_length": 6,
        "dates": {"2025-03-10": 2, "2025-03-11": 3},
        "closures": {"2025-03-14": "Made-up closure"},
        "notes": {"2025-03-10": "Early release"},
        "days": {
            "2025-03-10": {
                "day": 2,
                "note": "Early release",
                "classes": [
                    _cls("Math", "mdi:calculator-variant"),
                    _cls("Science", "mdi:flask"),
                    _cls("Lunch", "mdi:food", hidden="true"),
                    _cls("Woodshop", "mdi:school"),
                    _cls("Art", "mdi:palette"),
                ],
            },
        },
        "cycle": {
            "2": [_cls("Never used", "mdi:music")],
            "3": [_cls("History", "mdi:earth"), _cls("Advisory", "mdi:account-group", hidden="true"), _cls("PE", "mdi:run")],
        },
        "today": {"date": "2025-03-10", "day": 2, "note": "Early release"},
        "next": {"date": "2025-03-11", "day": 3},
        "last_updated": "2025-03-10T05:00:00-04:00",
        "sources": {"powerschool": {"status": "error", "error": "Private diagnostic"}},
        "friendly_name": "Private School Schedule",
        "icon": "mdi:calendar-clock",
    }


def _glance(attrs: dict[str, Any], now: datetime = NOW, state: str | None = "ok") -> Any:
    return schedule_glance(attrs, now=now, source_state=state)


EXPECTED = [
    {"date": "2025-03-10", "day": 2, "note": "Early release", "icons": ["calculator-variant", "flask", "school", "palette"]},
    {"date": "2025-03-11", "day": 3, "note": "", "icons": ["earth", "run"]},
]


# --- shape and icons -------------------------------------------------------------------


def test_today_then_next_in_the_exact_row_shape() -> None:
    rows = _glance(_published())
    assert rows == EXPECTED
    for row in rows:
        assert set(row) == ROW_KEYS
        assert type(row["date"]) is str and (row["day"] is None or type(row["day"]) is int)
        assert type(row["note"]) is str and all(type(icon) is str for icon in row["icons"])
    text = repr(rows)
    for private in ("Private", "room", "Lunch", "Advisory", "mdi:", "Never used", "closure"):
        assert private not in text


def test_known_icons_are_exactly_the_publisher_rules_without_prefix() -> None:
    tree = ast.parse(APP.read_text(encoding="utf-8"))
    rules = next(
        node.value for node in ast.walk(tree)
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name)
        and node.target.id == "DEFAULT_ICON_RULES" and node.value is not None
    )
    icons = {rule["icon"] for rule in ast.literal_eval(rules)}
    assert all(icon.startswith("mdi:") for icon in icons)
    assert KNOWN_ICONS == {icon.removeprefix("mdi:") for icon in icons}
    assert "school" not in KNOWN_ICONS


@pytest.mark.parametrize("icon", [
    None, "", "flask", "mdi:", "mdi:school", "mdi:rocket", "MDI:flask", "mdi:Flask", "mdi:flask ",
    "mdi:<script>", "mdi:flask\u200b", "https://example.test/icon.png", 7, ["mdi:flask"], {"icon": "mdi:flask"},
])
def test_unknown_or_arbitrary_icons_become_school_for_a_safe_name(icon: object) -> None:
    attrs = _published()
    attrs["days"]["2025-03-10"]["classes"] = [{"short": "Robotics Lab", "icon": icon}]
    (today, _) = _glance(attrs)
    assert today["icons"] == ["school"]


@pytest.mark.parametrize("hide", [
    {"hidden": "true"}, {"hidden": True}, {"hidden": "TRUE"}, {"hidden": 1}, {"hide_on_calendars": "1"},
    {"private": True}, {"private": "true"}, {"private": None},
])
def test_hidden_and_private_classes_are_omitted(hide: dict[str, object]) -> None:
    attrs = _published()
    attrs["days"]["2025-03-10"]["classes"] = [_cls("Secret", "mdi:violin", **hide), _cls("Band", "mdi:trumpet")]
    assert _glance(attrs)[0]["icons"] == ["trumpet"]
    for shown in ({"hidden": "false"}, {"hidden": False}, {"private": False}, {"private": "false"}):
        attrs["days"]["2025-03-10"]["classes"][0] = _cls("Orchestra", "mdi:violin", **shown)
        assert _glance(attrs)[0]["icons"] == ["violin", "trumpet"]


# --- class precedence ------------------------------------------------------------------


def test_class_precedence_is_by_date_then_summary_then_cycle() -> None:
    attrs = _published()
    attrs["today"]["classes"] = [_cls("Health", "mdi:heart-pulse")]
    assert _glance(attrs)[0]["icons"] == EXPECTED[0]["icons"]
    attrs["days"]["2025-03-10"]["classes"] = []
    assert _glance(attrs)[0]["icons"] == ["heart-pulse"]
    del attrs["today"]["classes"]
    assert _glance(attrs)[0]["icons"] == ["music"]


def test_a_populated_all_hidden_list_never_falls_through() -> None:
    attrs = _published()
    attrs["days"]["2025-03-10"]["classes"] = [_cls("Lunch", "mdi:food", hidden="true")]
    attrs["today"]["classes"] = [_cls("Health", "mdi:heart-pulse")]
    assert _glance(attrs) == [{**EXPECTED[0], "icons": []}, EXPECTED[1]]
    # The same for an all-hidden summary list in front of the rotation.
    attrs["days"]["2025-03-10"]["classes"] = []
    attrs["today"]["classes"] = [_cls("Advisory", "mdi:account-group", private=True)]
    assert _glance(attrs) == [{**EXPECTED[0], "icons": []}, EXPECTED[1]]


def test_nine_visible_classes_fit_and_a_tenth_omits_the_glance() -> None:
    attrs = _published()
    classes = [_cls(f"Course {n}", "mdi:cog") for n in range(9)]
    attrs["days"]["2025-03-10"]["classes"] = [*classes, _cls("Lunch", "mdi:food", hidden="true")]
    assert _glance(attrs)[0]["icons"] == ["cog"] * 9
    attrs["days"]["2025-03-10"]["classes"] = [*classes, _cls("Course 9", "mdi:cog")]
    assert _glance(attrs) is None


@pytest.mark.parametrize("classes", [
    {"course": "Science"},
    "Science",
    [None],
    ["Science"],
    [_cls("Math", "mdi:calculator-variant"), {"icon": "mdi:flask", "room": "Private room"}],
    [{"short": "", "course": "", "icon": "mdi:flask"}],
    [{"short": "sensor.private_class", "icon": "mdi:flask"}],
    [{"short": "<b>Science</b>", "icon": "mdi:flask"}],
    [{"course": "https://example.test/class", "icon": "mdi:flask"}],
    [{"course": "Science\u202e", "icon": "mdi:flask"}],
    [{"course": "Science &amp; Lab", "icon": "mdi:flask"}],
    [{"course": "x" * 1025, "icon": "mdi:flask"}],
    [_cls("Math", "mdi:calculator-variant")] * 33,
])
def test_a_visible_class_that_cannot_be_named_safely_omits_the_glance(classes: object) -> None:
    attrs = _published()
    attrs["days"]["2025-03-10"]["classes"] = classes
    assert _glance(attrs) is None


def test_a_safe_course_backs_an_unsafe_short_label() -> None:
    attrs = _published()
    attrs["days"]["2025-03-10"]["classes"] = [{"short": "sensor.private_class", "course": "Science", "icon": "mdi:flask"}]
    assert _glance(attrs)[0]["icons"] == ["flask"]


# --- notes, holidays, dates ------------------------------------------------------------


def test_holiday_today_keeps_its_published_note() -> None:
    attrs = _published()
    del attrs["days"]["2025-03-10"]
    attrs["today"] = {"date": "2025-03-10", "note": "Spring holiday"}
    assert _glance(attrs) == [{"date": "2025-03-10", "day": None, "note": "Spring holiday", "icons": []}, EXPECTED[1]]


def test_next_may_be_beyond_the_week_and_carries_its_note() -> None:
    attrs = _published()
    attrs["today"] = {"date": "2025-03-10", "note": "No school"}
    del attrs["days"]["2025-03-10"]
    attrs["next"] = {"date": "2025-03-31", "day": 3, "note": "Classes resume"}
    rows = _glance(attrs)
    assert rows == [
        {"date": "2025-03-10", "day": None, "note": "No school", "icons": []},
        {"date": "2025-03-31", "day": 3, "note": "Classes resume", "icons": ["earth", "run"]},
    ]
    # The sheet has the seven dates and that first day back.
    assert [row["date"] for row in schedule_week(attrs, now=NOW, source_state="ok", season=True)][-2:] == ["2025-03-16", "2025-03-31"]


def test_a_hollow_row_is_dropped_never_shown_as_no_school() -> None:
    attrs = _published()
    del attrs["days"]["2025-03-10"]
    attrs["today"] = {"date": "2025-03-10"}
    assert _glance(attrs) == [EXPECTED[1]]
    attrs["today"] = {"date": "", "note": None}
    assert _glance(attrs) == [EXPECTED[1]]
    # A dated row with a day keeps it even without classes; it never says "no school".
    attrs["today"] = {"date": "2025-03-10", "day": 4}
    assert _glance(attrs) == [{"date": "2025-03-10", "day": 4, "note": "", "icons": []}, EXPECTED[1]]


@pytest.mark.parametrize(("now", "today"), [
    # Spring forward: 23:59 EST and 00:00 EDT are both before the 02:00 change.
    (datetime(2025, 3, 9, 4, 59, tzinfo=UTC), "2025-03-08"),
    (datetime(2025, 3, 9, 5, 0, tzinfo=UTC), "2025-03-09"),
    (datetime(2025, 3, 10, 3, 59, tzinfo=UTC), "2025-03-09"),
    (datetime(2025, 3, 10, 4, 0, tzinfo=UTC), "2025-03-10"),
    # Fall back: midnight EDT, then midnight EST after the 25-hour day.
    (datetime(2025, 11, 2, 3, 59, tzinfo=UTC), "2025-11-01"),
    (datetime(2025, 11, 2, 4, 0, tzinfo=UTC), "2025-11-02"),
    (datetime(2025, 11, 3, 4, 59, tzinfo=UTC), "2025-11-02"),
    (datetime(2025, 11, 3, 5, 0, tzinfo=UTC), "2025-11-03"),
    # An aware clock in another zone is read in New York.
    (datetime.fromisoformat("2025-11-03T01:30:00+01:00"), "2025-11-02"),
])
def test_today_is_the_new_york_civil_date(now: datetime, today: str) -> None:
    attrs = {
        "days": {today: {"day": 1, "classes": [_cls("Science", "mdi:flask")]}},
        "cycle": {},
        "today": {"date": today, "day": 1},
        "next": {"date": "2025-12-01", "day": 2},
    }
    assert _glance(attrs, now=now) == [
        {"date": today, "day": 1, "note": "", "icons": ["flask"]},
        {"date": "2025-12-01", "day": 2, "note": "", "icons": []},
    ]
    later = datetime.fromtimestamp(now.timestamp() + 60, UTC)
    tomorrow_boundary = _glance(attrs, now=later)
    # One minute later is still the same civil date unless we were at 23:59.
    if now.astimezone(UTC).minute == 59:
        # The day that is over leaves at once; the publisher adds the new one seconds later.
        assert tomorrow_boundary == [{"date": "2025-12-01", "day": 2, "note": "", "icons": []}]
    else:
        assert tomorrow_boundary == _glance(attrs, now=now)


@pytest.mark.parametrize("change", [
    {"today": {"date": "2025-03-08", "day": 2}},  # a publisher that missed a whole day
    {"today": {"date": "2025-03-11", "day": 3}},
    {"next": {"date": "2025-03-10", "day": 2}},  # not strictly future
    {"next": {"date": "2025-03-09", "day": 2}},
    {"today": {"date": "2025-3-10", "day": 2}},
    {"today": {"date": "20250310", "day": 2}},
    {"next": {"date": "2025-02-30", "day": 3}},
    {"next": {"date": "2025-03-11T00:00", "day": 3}},
    {"next": {"date": 20250311, "day": 3}},
    {"next": {"date": None, "day": 3}},
    {"next": {"date": "", "day": 3}},  # an unplaceable day
    {"next": {"day": 3}},
])
def test_a_stale_misplaced_or_undated_row_omits_the_whole_glance(change: dict[str, Any]) -> None:
    attrs = {**_published(), **change}
    assert _glance(attrs) is None


@pytest.mark.parametrize("note", [
    "input_text.private_schedule", "<strong>Unsafe</strong>", "See https://example.test", "example.test",
    "Fish &amp; chips", "Line\nbreak", "Bidi\u202e", "x" * 81, "🎨" * 41, 7, ["note"],
])
def test_a_note_that_cannot_be_shown_whole_and_safely_omits_the_glance(note: object) -> None:
    attrs = _published()
    attrs["next"]["note"] = note
    assert _glance(attrs) is None


def test_note_limit_is_eighty_utf16_units() -> None:
    attrs = _published()
    attrs["next"]["note"] = "🎨" * 40
    assert _glance(attrs)[1]["note"] == "🎨" * 40
    attrs["next"]["note"] = "x" * 80
    assert _glance(attrs)[1]["note"] == "x" * 80
    attrs["next"]["note"] = "  Snow make-up day  "
    assert _glance(attrs)[1]["note"] == "Snow make-up day"


def test_conflicting_published_values_omit_rather_than_lose_one() -> None:
    attrs = _published()
    attrs["today"]["note"] = "Assembly"
    assert _glance(attrs) is None  # two different notes for one date
    attrs = _published()
    attrs["days"]["2025-03-10"]["day"] = 4
    assert _glance(attrs) is None  # two different days for one date
    attrs = _published()
    attrs["days"]["2025-03-10"].pop("note")
    assert _glance(attrs) == EXPECTED  # one source alone is enough


@pytest.mark.parametrize("day", [0, 7, 99, -1, True, False, "2", 2.0, []])
def test_day_must_be_one_to_six(day: object) -> None:
    attrs = _published()
    attrs["today"]["day"] = day
    attrs["days"]["2025-03-10"].pop("day")
    assert _glance(attrs) is None


# --- source gates and malformed input --------------------------------------------------


@pytest.mark.parametrize("state", [None, "unknown", "unavailable", "error", "failed", "stale", "OK", ""])
def test_only_ok_or_partial_sources(state: str | None) -> None:
    assert _glance(_published(), state=state) is None
    assert _glance(_published(), state="partial") == EXPECTED


def test_naive_clock_fails_closed() -> None:
    assert _glance(_published(), now=NOW.replace(tzinfo=None)) is None


@pytest.mark.parametrize("damage", [
    lambda a: a.pop("today"),
    lambda a: a.pop("next"),
    lambda a: a.update(today=None),
    lambda a: a.update(next="2025-03-11"),
    lambda a: a.update(today=["2025-03-10"]),
    lambda a: a.pop("days"),
    lambda a: a.update(days=[]),
    lambda a: a["days"].update({"2025-03-10": None}),
    lambda a: a["days"].update({"2025-03-10": "Day 2"}),
    lambda a: a.pop("cycle"),  # next needs the rotation
    lambda a: a.update(cycle=[]),
    lambda a: a["cycle"].update({"3": "History"}),
    lambda a: a["today"].update(hidden="true"),
    lambda a: a["next"].update(private=True),
    lambda a: a["days"]["2025-03-10"].update(hidden=True),
    lambda a: a["days"].update({"2025-03-11": {"hide_on_calendars": "1"}}),
])
def test_invalid_partial_or_hidden_sources_omit_the_whole_glance(damage: Any) -> None:
    attrs = _published()
    damage(attrs)
    assert _glance(attrs) is None


def test_a_day_off_or_an_unknown_rotation_is_a_reading_and_nothing_at_all_is_not() -> None:
    # The last day of the year: a day off, and the publisher's own words for no next day.
    off = {"date": "2025-03-10", "note": "No school"}
    attrs: dict[str, Any] = {"days": {}, "cycle": {}, "today": off, "next": {"date": "", "note": "No school days scheduled"}}
    assert _glance(attrs) == [{"date": "2025-03-10", "day": None, "note": "No school", "icons": []}]
    # A rotation the calendar missed keeps its classes without a number.
    attrs = {
        "days": {"2025-03-11": {"classes": [_cls("Science", "mdi:flask")]}}, "cycle": {},
        "today": {"date": "2025-03-10", "day": 1}, "next": {"date": "2025-03-11"},
    }
    assert _glance(attrs) == [
        {"date": "2025-03-10", "day": 1, "note": "", "icons": []},
        {"date": "2025-03-11", "day": None, "note": "", "icons": ["flask"]},
    ]
    assert _glance({"days": {}, "cycle": {}, "today": {"date": "2025-03-10"}, "next": {"date": ""}}) is None


def _break(today: str, turned: bool = True) -> dict[str, Any]:
    """The publisher during an invented break: early release on the 23rd, back on the 5th."""
    classes = [_cls("Science", "mdi:flask"), _cls("Art", "mdi:palette")]
    published = today if turned else date.fromisoformat(today).replace(day=int(today[-2:]) - 1).isoformat()
    summaries = {
        "2025-12-23": {"date": "2025-12-23", "day": 2, "note": "Early release"},
        "2026-01-05": {"date": "2026-01-05", "day": 3},
        "2026-01-06": {"date": "2026-01-06", "day": 4},
    }
    later = [stamp for stamp in summaries if stamp > published]
    return {
        "days": {}, "cycle": {"2": classes, "3": classes, "4": classes},
        "today": summaries.get(published, {"date": published, "note": "Winter Break --No School"}),
        "next": summaries[later[0]] if later else {"date": "", "note": "No school days scheduled"},
    }


@pytest.mark.parametrize("today", ["2025-12-24", "2025-12-25", "2025-12-27", "2025-12-31", "2026-01-01", "2026-01-04"])
def test_every_day_of_a_break_shows_the_reason_and_the_first_day_back(today: str) -> None:
    for hour in (5, 12, 23):
        now = datetime.fromisoformat(f"{today}T{hour:02d}:00:00-05:00")
        assert _glance(_break(today), now=now) == [
            {"date": today, "day": None, "note": "Winter Break --No School", "icons": []},
            {"date": "2026-01-05", "day": 3, "note": "", "icons": ["flask", "palette"]},
        ]


def test_midnight_never_loses_the_card_while_the_publisher_still_says_yesterday() -> None:
    # Into the break: the early release is over, and the first day back is still right.
    rows = _glance(_break("2025-12-24", turned=False), now=datetime(2025, 12, 24, 5, 0, 5, tzinfo=UTC))
    assert [row["date"] for row in rows] == ["2026-01-05"]
    # Back to school: what was next is today.
    rows = _glance(_break("2026-01-05", turned=False), now=datetime(2026, 1, 5, 5, 0, 5, tzinfo=UTC))
    assert [(row["date"], row["day"]) for row in rows] == [("2026-01-05", 3)]
    rows = _glance(_break("2026-01-05"), now=datetime(2026, 1, 5, 5, 1, tzinfo=UTC))
    assert [(row["date"], row["day"]) for row in rows] == [("2026-01-05", 3), ("2026-01-06", 4)]


def test_inputs_are_not_mutated_and_old_projections_are_unchanged() -> None:
    attrs = _published()
    before = copy.deepcopy(attrs)
    week = schedule_week(attrs, now=NOW, source_state="ok", season=True)
    text = summary("schedule", attrs, now=NOW, source_state="ok")
    assert _glance(attrs) == EXPECTED
    assert attrs == before
    assert schedule_week(attrs, now=NOW, source_state="ok", season=True) == week
    assert summary("schedule", attrs, now=NOW, source_state="ok") == text
    assert text == "2025-03-10 Day 2 — Math, Science, Woodshop, Art — Early release · 2025-03-11 Day 3 — History, PE"


# --- connected projection --------------------------------------------------------------


@pytest.fixture
def glance_policy(monkeypatch: pytest.MonkeyPatch) -> Policy:
    clock = Mock(wraps=datetime)
    clock.now.return_value = NOW
    monkeypatch.setattr("panel_gateway.connected.datetime", clock)
    return load_policy(_config(SEASON))


STATES = {SEASON: "on", SCHEDULE: "ok"}


@pytest.mark.parametrize("flag", [True, "true", 1, None, "invalid"])
def test_private_class_absent_from_all_surfaces(glance_policy: Policy, flag: object) -> None:
    attrs = _published()
    attrs["days"]["2025-03-10"]["classes"].append(_cls("NeverShow", "mdi:run", private=flag))
    actual = project_view(glance_policy, "home", STATES, {SCHEDULE: attrs})
    baseline = project_view(glance_policy, "home", STATES, {SCHEDULE: _published()})
    assert actual == baseline


@pytest.mark.parametrize("flags", [{"private": True}, {"hide_on_calendars": True}, {"private": "yes"}])
@pytest.mark.parametrize("marked", ["days", "today", "cycle"])
def test_a_class_that_is_private_once_shows_on_no_other_day(glance_policy: Policy, marked: str, flags: dict[str, object]) -> None:
    """Its unmarked copies are on the next school day, on later dates, in the rotation and on a date that borrows it."""
    copy = _cls("Counsel", "mdi:run", period="6B4", teacher="Doe, Jane")
    math = _cls("Algebra", "mdi:calculator-variant", period="6B1")
    attrs = _published()
    attrs["cycle"] = {str(day): [math, copy] for day in range(1, 7)}
    attrs["today"]["classes"] = [math]
    attrs["next"]["classes"] = [copy, math]
    attrs["dates"]["2025-03-12"] = 4
    attrs["days"]["2025-03-14"] = {"date": "2025-03-14", "day": 5, "classes": [copy]}
    lists: dict[str, list[dict[str, object]]] = {
        "days": attrs["days"]["2025-03-10"]["classes"], "today": attrs["today"]["classes"], "cycle": attrs["cycle"]["6"],
    }
    lists[marked].append(copy | flags)
    before = repr(attrs)
    model = project_view(glance_policy, "home", STATES, {SCHEDULE: attrs})["rotation"]
    assert not {"Counsel", "Doe", "'run'"} & {word for word in ("Counsel", "Doe", "'run'") if word in repr(model)}
    # What stands beside it stays, and a date with nothing else does not borrow the rotation.
    assert [block["name"] for block in model["scheduleCycle"]["days"][0]] == ["Algebra"]
    borrowed, alone = [day for day in model["schoolDays"] if day["date"] in ("2025-03-12", "2025-03-14")]
    assert [block["name"] for block in borrowed["classes"]] == ["Algebra"]
    assert alone["title"] == "Day 5" and "classes" not in alone and "Algebra" not in alone["text"]
    assert repr(attrs) == before


@pytest.mark.parametrize("source", ["today", "days"])
def test_private_date_does_not_fall_through_to_another_source(glance_policy: Policy, source: str) -> None:
    attrs = _published()
    row = attrs["today"] if source == "today" else attrs["days"]["2025-03-10"]
    row["private"] = True
    model = project_view(glance_policy, "home", STATES, {SCHEDULE: attrs})["rotation"]
    assert "scheduleGlance" not in model
    assert "Math" not in str(model)
    assert "Early release" not in str(model)
    assert "History" in str(model)


@pytest.mark.parametrize("key", ["today", "next"])
@pytest.mark.parametrize("flag", ["private", "hidden"])
def test_hidden_duplicate_suppresses_the_date_in_every_view(
    glance_policy: Policy, key: str, flag: str,
) -> None:
    attrs = _published()
    attrs["next"] = dict(attrs["today"])
    attrs[key][flag] = True
    model = project_view(glance_policy, "home", STATES, {SCHEDULE: attrs})["rotation"]
    assert "scheduleGlance" not in model
    assert "Math" not in str(model)
    assert "Early release" not in str(model)


def test_home_schedule_sensor_carries_the_glance_beside_existing_fields(glance_policy: Policy) -> None:
    model = project_view(glance_policy, "home", STATES, {SCHEDULE: _published()})
    rotation = model["rotation"]
    assert rotation["scheduleGlance"] == EXPECTED
    assert rotation["state"] == summary("schedule", _published(), now=NOW, source_state="ok")
    assert rotation["schoolDays"] == schedule_week(_published(), now=NOW, source_state="ok", season=True)
    assert rotation["attributes"] == {}
    assert set(rotation) == {
        "label", "group", "kind", "state", "attributes", "schoolDays", "scheduleGlance", "scheduleSheet", "schoolCard", "schoolUpdated", "said",
    }
    # Of a source that failed only the mark leaves, never its error.
    assert rotation["schoolUpdated"] == "Sample West · 6-day rotation · Updated Mar 10, 5:00 AM · PowerSchool ✗"
    # The sheet names the school in that line, and nothing else does.
    assert repr(model).count("Sample West") == 1
    for private in ("Private", "powerschool", "calendar-clock", "mdi:"):
        assert private not in repr(model)
    partial = project_view(glance_policy, "home", {**STATES, SCHEDULE: "partial"}, {SCHEDULE: _published()})
    assert partial["rotation"]["state"].startswith("Partial · ")
    assert partial["rotation"]["scheduleGlance"] == EXPECTED
    assert {row["status"] for row in partial["rotation"]["schoolDays"]} == {"partial"}
    # Read-only: the glance adds no command surface.
    assert glance_policy.actions == {} and glance_policy.allowed_calls == frozenset()


def test_a_day_out_of_season_says_so_and_keeps_only_the_listings(glance_policy: Policy) -> None:
    def first(states: dict[str, str]) -> tuple[dict[str, Any], list[str]]:
        model = project_view(glance_policy, "home", states, {SCHEDULE: _published()})["rotation"]
        assert "schoolOut" not in model
        return model, [row["text"] for row in model["schoolCard"]["rows"]]

    model, texts = first({SEASON: "off", SCHEDULE: "ok"})
    assert (model["state"], model["attributes"], model["scheduleGlance"]) == (None, {}, EXPECTED)
    assert texts[0] == "No school" and len(texts) == 2
    # The reason never depends on the publisher, and a source that failed adds no listing.
    for state in ("unavailable", "error"):
        model, texts = first({SEASON: "off", SCHEDULE: state})
        assert model["state"] is None and "scheduleGlance" not in model
        assert texts == ["No school", f"{model['label']} is not updating"]
    # In season nothing says so. A season nobody reported is a fault.
    assert "No school" not in first({SEASON: "on", SCHEDULE: "ok"})[1]
    for season in ({SEASON: "unknown"}, {SEASON: "unavailable"}, {}):
        model, texts = first({**season, SCHEDULE: "ok"})
        assert texts == [] and model["schoolCard"]["note"] == f"{model['label']} is not updating"


@pytest.mark.parametrize("states", [
    {SEASON: "unknown", SCHEDULE: "ok"},
    {SCHEDULE: "ok"},
    {SEASON: "on", SCHEDULE: "error"},
    {SEASON: "on", SCHEDULE: "stale"},
    {SEASON: "on", SCHEDULE: "unavailable"},
    {SEASON: "on"},
])
def test_season_and_source_gates_remove_the_glance(glance_policy: Policy, states: dict[str, str]) -> None:
    model = project_view(glance_policy, "home", states, {SCHEDULE: _published()})
    assert "scheduleGlance" not in model["rotation"]
    assert "calculator-variant" not in repr(model)


def test_no_glance_without_a_readable_published_summary(glance_policy: Policy) -> None:
    attrs = _published()
    # The glance alone could name this class by course; the summary rejects the URL label.
    attrs["days"]["2025-03-10"]["classes"] = [{"short": "https://example.test", "course": "Science", "icon": "mdi:flask"}]
    assert _glance(attrs) is not None
    model = project_view(glance_policy, "home", STATES, {SCHEDULE: attrs})
    assert model["rotation"]["state"] is None
    assert "scheduleGlance" not in model["rotation"]


def test_only_the_home_schedule_summary_source_carries_it(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = Mock(wraps=datetime)
    clock.now.return_value = NOW
    monkeypatch.setattr("panel_gateway.connected.datetime", clock)
    data = _config(SEASON)
    data["views"]["home"] += [
        _item("as_weather", SCHEDULE, "weather", label="Rotation elsewhere"),
        _item("as_lunch", "sensor.other_lunch", "lunch", label="Lunch source"),
        _item("as_text", "input_text.rotation", "schedule", label="Rotation text"),
    ]
    data["views"]["rooms/shed"].append(_item("room_rotation", SCHEDULE, "sensors", label="Rotation"))
    policy = load_policy(data)
    attributes = {SCHEDULE: _published(), "sensor.other_lunch": _published(), "input_text.rotation": _published()}
    states = {**STATES, "sensor.other_lunch": "ok", "input_text.rotation": "ok"}
    model = project_view(policy, "home", states, attributes)
    assert model["rotation"]["scheduleGlance"] == EXPECTED
    for key in ("as_weather", "as_lunch", "as_text"):
        assert "scheduleGlance" not in model[key]
    room = project_view(policy, "rooms/shed", states, attributes)
    assert "scheduleGlance" not in room["room_rotation"] and "calculator-variant" not in repr(room)


@async_test
async def test_live_updates_replace_and_remove_the_glance(glance_policy: Policy) -> None:
    async with Harness(states=dict(STATES), policy=glance_policy) as h:
        h.ha.attributes = {SCHEDULE: _published()}
        client = await h.client(view="home")
        (snap,) = of_type(client.drain(), "snapshot")
        assert snap["model"]["rotation"]["scheduleGlance"] == EXPECTED
        assert "Private" not in repr(snap)

        changed = _published()["next"] | {"note": "Field trip"}
        steps: list[tuple[dict[str, Any], Any]] = [
            # A new next note replaces the glance.
            ({"c": {SCHEDULE: {"+": {"a": {"next": changed}}}}}, [EXPECTED[0], {**EXPECTED[1], "note": "Field trip"}]),
            # A missing dated list is unknown, not empty: the glance goes, nothing is invented.
            ({"c": {SCHEDULE: {"-": {"a": ["days"]}}}}, None),
            ({"c": {SCHEDULE: {"+": {"a": {"days": _published()["days"]}}}}}, [EXPECTED[0], {**EXPECTED[1], "note": "Field trip"}]),
            # A degraded source removes it; recovery restores it.
            ({"c": {SCHEDULE: {"+": {"s": "error"}}}}, None),
            ({"c": {SCHEDULE: {"+": {"s": "partial"}}}}, [EXPECTED[0], {**EXPECTED[1], "note": "Field trip"}]),
            # A hidden today removes the whole glance.
            ({"c": {SCHEDULE: {"+": {"a": {"today": _published()["today"] | {"hidden": "true"}}}}}}, None),
            ({"c": {SCHEDULE: {"+": {"a": {"today": _published()["today"]}}}}}, [EXPECTED[0], {**EXPECTED[1], "note": "Field trip"}]),
            # A season nobody can read removes it.
            ({"c": {SEASON: {"+": {"s": "unavailable"}}}}, None),
        ]
        for event, expected in steps:
            h.ha.push_raw_event(event)
            await h.clock.advance(0)
            (diff,) = of_type(client.drain(), "diff")
            entry = diff["changes"]["rotation"]
            assert entry.get("scheduleGlance") == expected
            assert ("scheduleGlance" in entry) is (expected is not None)

        h.ha.push_raw_event({"r": [SCHEDULE]})
        await h.clock.advance(0)
        for message in of_type(client.drain(), "diff"):
            assert "scheduleGlance" not in message["changes"].get("rotation", {})


def test_cycle_numbers_its_periods_and_excludes_private_classes(glance_policy: Policy) -> None:
    attrs = _published()
    attrs["cycle"] = {
        "1": [
            _cls("Gym", "mdi:run", period="6B1", teacher="Doe, Jane", student_id="Private"),
            _cls("Science", "mdi:flask", period="6B3"),
            _cls("Gym", "mdi:run", period="6B4"),
            _cls("Lunch", "mdi:food", period="6B5", hidden="true", teacher="Lunch, X", room=None),
            _cls("Private", "mdi:run", period="6B6", private=True),
            _cls("Private", "mdi:run", period="6B7", hide_on_calendars="1"),
            _cls("Private", "mdi:run", period="bad code"),
        ],
        "6": [_cls("Lab", "mdi:unknown", period="A", short="Lab 6"), _cls("PRIVATE", "mdi:food", period="B"),
              _cls("Advisory", "mdi:account-group", period="6PA", hidden=True), _cls("Advisory", period="ADV", hidden="true")],
        "7": [_cls("Private", "mdi:run", period="6B1")],
    }
    states = {**STATES, SCHEDULE: "partial"}
    entry = project_view(glance_policy, "home", states, {SCHEDULE: attrs})["rotation"]
    gym = {"name": "Gym", "icon": "run", "who": "R1", "course": "Gym 6"}
    advisory = {"name": "Advisory", "quiet": True, "who": "R1", "course": "Advisory 6"}
    assert entry["scheduleCycle"] == {
        "status": "partial",
        # ADV, 6B1, 6B3, 6B4, 6B5, 6PA and A: the order of the school day. A private class leaves no gap.
        "periods": 7,
        "days": [
            [
                {**gym, "period": "2", "who": "Doe, Jane · R1"},
                {"name": "Science", "period": "3", "icon": "flask", "who": "R1", "course": "Science 6"},
                {**gym, "period": "4"},
                {"name": "Lunch", "period": "5", "icon": "food", "quiet": True, "course": "Lunch 6"},
            ],
            [], [], [], [],
            [
                {"name": "Lab 6", "period": "7", "icon": "school", "who": "R1"},
                {**advisory, "period": "6", "icon": "account-group"}, {**advisory, "period": "1", "icon": "school"},
            ],
        ],
    }
    # The Home card stays with the classes the publisher does not mark.
    assert not {"Lunch", "Advisory"} & set(str(entry["state"]).replace(",", "").split())
    assert "Private" not in repr(entry)
    for changes in ({SEASON: "unknown"}, {SCHEDULE: "unavailable"}, {SCHEDULE: "error"}):
        model = project_view(glance_policy, "home", {**states, **changes}, {SCHEDULE: attrs})
        assert "scheduleCycle" not in model["rotation"]


def test_cycle_cannot_restore_a_hidden_date_or_class(glance_policy: Policy) -> None:
    attrs = _published()
    attrs["days"]["2025-03-10"]["classes"][2]["private"] = "true"
    attrs["cycle"] = {"2": [_cls("Lunch", "mdi:food", period="5"), _cls("Science", "mdi:flask", period="6")]}

    def rotation() -> dict[str, Any]:
        return dict(project_view(glance_policy, "home", STATES, {SCHEDULE: attrs})["rotation"])

    assert [row["name"] for row in rotation()["scheduleCycle"]["days"][1]] == ["Science"]
    assert "Lunch" not in repr(rotation())
    attrs["today"]["hidden"] = "true"
    assert "scheduleCycle" not in rotation()
    del attrs["today"]["hidden"]
    attrs["cycle"]["2"] = [_cls("Science", "mdi:flask", period="6")] * 33
    assert "scheduleCycle" not in rotation()
    assert "schoolDays" in rotation()


def _with_unmarked_copy() -> dict[str, Any]:
    attrs = _published()
    attrs["days"]["2025-03-10"]["classes"][2]["private"] = "true"
    attrs["cycle"]["2"] = [
        _cls("Lunch", "mdi:food", period="6B5"),
        _cls("Math", "mdi:calculator-variant", period="6B6"),
    ]
    return attrs


@pytest.mark.parametrize("key", ["days", "today", "next", "cycle"])
@pytest.mark.parametrize("damage", ["oversized", "list", "null", "invalid_json"])
def test_rejected_privacy_input_blocks_all_schedule_projections(
    glance_policy: Policy, key: str, damage: str,
) -> None:
    attrs = _with_unmarked_copy()
    if damage == "oversized":
        row = attrs["days"]["2025-03-10"] if key == "days" else attrs[key]
        row["padding"] = "X" * 65_537
    elif damage == "invalid_json":
        attrs[key]["invalid"] = float("nan")
    else:
        attrs[key] = [] if damage == "list" else None
    entry = project_view(glance_policy, "home", STATES, {SCHEDULE: attrs})["rotation"]
    assert "Lunch" not in repr(entry)
    assert entry["state"] is None and entry["attributes"] == {}
    assert not {"schoolDays", "scheduleGlance", "scheduleCycle"}.intersection(entry)


@pytest.mark.parametrize("damaged", [None, "bad", {"classes": "bad"}, {"classes": [None]}])
def test_invalid_dated_row_cannot_expose_the_cycle(glance_policy: Policy, damaged: object) -> None:
    attrs = _with_unmarked_copy()
    attrs["days"]["2025-03-10"] = damaged
    entry = project_view(glance_policy, "home", STATES, {SCHEDULE: attrs})["rotation"]
    assert entry["state"] is None and "Lunch" not in repr(entry)
    assert not {"schoolDays", "scheduleGlance", "scheduleCycle"}.intersection(entry)


@async_test
async def test_live_rejected_schedule_field_persists_until_replacement_or_removal(glance_policy: Policy) -> None:
    attrs = _with_unmarked_copy()
    async with Harness(states=dict(STATES), policy=glance_policy) as h:
        h.ha.attributes = {SCHEDULE: attrs}
        client = await h.client(view="home")
        (snapshot,) = of_type(client.drain(), "snapshot")
        original = snapshot["model"]["rotation"]
        assert "Lunch" not in repr(original)
        assert {"schoolDays", "scheduleGlance", "scheduleCycle"}.issubset(original)

        bad_days = copy.deepcopy(attrs["days"])
        bad_days["2025-03-10"]["padding"] = "X" * 65_537
        h.ha.push_raw_event({"c": {SCHEDULE: {"+": {"a": {"days": bad_days}}}}})
        await h.clock.advance(0)
        (diff,) = of_type(client.drain(), "diff")
        suppressed = diff["changes"]["rotation"]
        assert suppressed["state"] is None and "Lunch" not in repr(suppressed)
        assert not {"schoolDays", "scheduleGlance", "scheduleCycle"}.intersection(suppressed)
        assert "padding" not in repr(h.gateway.upstream.attributes[SCHEDULE])

        h.ha.push_raw_event({"c": {SCHEDULE: {"+": {"s": "partial"}}}})
        await h.clock.advance(0)
        assert not of_type(client.drain(), "diff")
        h.ha.push_raw_event({"c": {SCHEDULE: {"+": {"s": "ok", "a": {"days": attrs["days"]}}}}})
        await h.clock.advance(0)
        (recovered,) = of_type(client.drain(), "diff")
        assert recovered["changes"]["rotation"] == original

        h.ha.push_raw_event({"c": {SCHEDULE: {"+": {"a": {"next": "invalid"}}}}})
        await h.clock.advance(0)
        (rejected,) = of_type(client.drain(), "diff")
        assert rejected["changes"]["rotation"] == suppressed
        h.ha.push_raw_event({"c": {SCHEDULE: {"-": {"a": ["next"]}}}})
        await h.clock.advance(0)
        (removed,) = of_type(client.drain(), "diff")
        restored = removed["changes"]["rotation"]
        assert "Math" in restored["state"] and "Lunch" not in repr(restored)
        assert "scheduleCycle" in restored and "scheduleGlance" not in restored
