from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from panel_gateway.countdown_rows import (
    MAX_ROWS,
    compact_countdown,
    compact_countdowns,
    countdown_rows,
    target_words,
)


def _entry(n: int, **extra: Any) -> dict[str, Any]:
    """A countdown as `CountdownApp._serialize_countdown` publishes it (synthetic)."""
    entry: dict[str, Any] = {
        "id": f"id-{n:04d}",
        "title": f"Event {n}",
        "target_datetime": "2026-12-25T07:30",
        "image_prompt": "a synthetic prompt",
        "image_filename": f"countdown_{n}.png",
        "text_style": {},
        "hidden": False,
        "countdown_text": "10D 2H 5M",
        "image_url": f"/local/countdown-app/countdown_{n}.png",
        "image_version": 1765700000,
    }
    entry.update(extra)
    return entry


def _attrs(
    entries: list[dict[str, Any]], active: dict[str, Any] | None
) -> dict[str, Any]:
    return {
        "active_countdown": dict(active) if active is not None else {},
        "countdowns": entries,
        "visible_count": len(entries),
        "active_index": 0,
        "rotation_interval_s": 15,
        "friendly_name": "Countdown Status",
    }


def test_rows_have_exact_shape_order_and_active_flag() -> None:
    entries = [
        _entry(1, title="  Winter break  ", countdown_text="3D 4H 5M"),
        _entry(
            2,
            title="Bake sale",
            countdown_text="NOW",
            target_datetime="2026-12-14T09:00",
        ),
        _entry(
            3,
            title="Recital",
            countdown_text="40D 0H 1M",
            target_datetime="2027-01-23T18:15:00",
        ),
    ]
    rows = countdown_rows(_attrs(entries, entries[1]))
    assert rows == [
        {
            "title": "Winter break",
            "text": "3D 4H 5M",
            "target": "2026-12-25T07:30",
            "active": False,
        },
        {
            "title": "Bake sale",
            "text": "NOW",
            "target": "2026-12-14T09:00",
            "active": True,
        },
        {
            "title": "Recital",
            "text": "40D 0H 1M",
            "target": "2027-01-23T18:15",
            "active": False,
        },
    ]
    for row in rows:
        assert set(row) == {"title", "text", "target", "active"}
        assert type(row["active"]) is bool


def test_active_follows_active_countdown_not_raw_active_index() -> None:
    entries = [_entry(1), _entry(2, hidden=True), _entry(3), _entry(4)]
    attrs = _attrs(entries, entries[3])
    # The publisher's raw active_index counts visible rows modulo and keeps
    # incrementing, so it never indexes `countdowns` directly.
    attrs["active_index"] = 1
    rows = countdown_rows(attrs)
    assert [row["title"] for row in rows] == ["Event 1", "Event 3", "Event 4"]
    assert [row["active"] for row in rows] == [False, False, True]


def test_no_active_when_active_countdown_is_empty_or_unmatched() -> None:
    entries = [_entry(1), _entry(2)]
    assert [r["active"] for r in countdown_rows(_attrs(entries, None))] == [
        False,
        False,
    ]
    missing = _attrs(entries, None)
    del missing["active_countdown"]
    assert [r["active"] for r in countdown_rows(missing)] == [False, False]
    stranger = _entry(9)
    assert [r["active"] for r in countdown_rows(_attrs(entries, stranger))] == [
        False,
        False,
    ]
    assert [
        r["active"] for r in countdown_rows(_attrs(entries, _entry(1) | {"id": 7}))
    ] == [False, False]


def test_active_pointing_at_hidden_or_expired_entry_is_not_shown() -> None:
    hidden = _entry(1, hidden=True)
    expired = _entry(2, countdown_text="")
    entries = [hidden, expired, _entry(3)]
    for active in (hidden, expired):
        rows = countdown_rows(_attrs(entries, active))
        assert rows == [
            {
                "title": "Event 3",
                "text": "10D 2H 5M",
                "target": "2026-12-25T07:30",
                "active": False,
            }
        ]


def test_duplicate_ids_mark_only_the_exact_published_entry() -> None:
    first = _entry(1, id="dup", title="First")
    second = _entry(2, id="dup", title="Second")
    rows = countdown_rows(_attrs([first, second], second))
    assert [r["active"] for r in rows] == [False, True]
    # Ambiguous id with no exact copy: mark nothing rather than guess.
    rows = countdown_rows(
        _attrs([first, second], second | {"countdown_text": "1D 0H 0M"})
    )
    assert [r["active"] for r in rows] == [False, False]


def test_active_without_id_matches_only_an_identical_entry() -> None:
    entry = _entry(1)
    del entry["id"]
    assert [r["active"] for r in countdown_rows(_attrs([entry], entry))] == [True]
    assert [
        r["active"] for r in countdown_rows(_attrs([entry], entry | {"title": "X"}))
    ] == [False]


def test_hidden_expired_and_private_entries_are_dropped() -> None:
    entries = [
        _entry(1, hidden=True),
        _entry(2, hidden="yes"),
        _entry(3, countdown_text=""),
        _entry(4, private=True),
        _entry(5, private="1"),
        _entry(6, private=False),
        _entry(7, hidden=False),
        _entry(8, countdown_text=None),
    ]
    del entries[7]["countdown_text"]
    rows = countdown_rows(_attrs(entries, None))
    assert [row["title"] for row in rows] == ["Event 6", "Event 7"]


@pytest.mark.parametrize(
    "bad",
    [
        {"title": "token=sample"},
        {"title": "Camera 192.0.2.1"},
        {"title": "0123456789abcdef01234567"},
        {"title": "line\nbreak"},
        {"title": "   "},
        {"title": ""},
        {"title": None},
        {"title": 42},
        {"title": "x" * 2000},
        {"countdown_text": "<i>NOW</i>"},
        {"countdown_text": "x" * 41},
        {"countdown_text": 5},
        {"target_datetime": "not a date"},
        {"target_datetime": 20261225},
        {"target_datetime": "2026-12-25T07:30" + " " * 100},
    ],
)
def test_malformed_or_unsafe_entries_are_dropped(bad: dict[str, Any]) -> None:
    entries = [_entry(1, **bad), _entry(2)]
    rows = countdown_rows(_attrs(entries, entries[0]))
    assert rows == [
        {
            "title": "Event 2",
            "text": "10D 2H 5M",
            "target": "2026-12-25T07:30",
            "active": False,
        }
    ]


@pytest.mark.parametrize("words", [
    "Party at 7 p.m.", "Trip, e.g. beach", "example.com launch", "See https://example.test", "Mom & Dad <3", "👨‍👩‍👧 reunion",
])
def test_a_countdown_is_shown_whatever_a_person_wrote(words: str) -> None:
    raw = _entry(1, title=words, subtitle=words)
    for source in (raw, compact_countdown(raw)):
        row, = countdown_rows({"countdowns": [source], "active_countdown": source})
        assert (row["title"], row["subtitle"], row["active"]) == (words, words, True)


def test_non_mapping_entries_are_dropped() -> None:
    attrs = _attrs([_entry(1)], None)
    attrs["countdowns"] = ["Event", None, 3, ["x"], _entry(2)]
    assert [row["title"] for row in countdown_rows(attrs)] == ["Event 2"]


@pytest.mark.parametrize(
    "attrs",
    [
        {},
        {"countdowns": None},
        {"countdowns": "unavailable"},
        {"countdowns": {"0": {"title": "Event"}}},
        {"countdowns": []},
        {"countdowns": [{}] * 1025},
    ],
)
def test_unavailable_or_malformed_attributes_yield_no_rows(
    attrs: dict[str, Any],
) -> None:
    assert countdown_rows(attrs) == []


def test_missing_target_is_empty_string() -> None:
    entry = _entry(1)
    del entry["target_datetime"]
    other = _entry(2, target_datetime="")
    other_none = _entry(3, target_datetime=None)
    rows = countdown_rows(_attrs([entry, other, other_none], None))
    assert [row["target"] for row in rows] == ["", "", ""]


def test_target_is_new_york_wall_time_not_utc() -> None:
    entries = [
        _entry(1, target_datetime="2026-12-25T12:00:00+00:00"),
        _entry(2, target_datetime="2026-07-04T21:30:00Z"),
        _entry(3, target_datetime="2026-12-25"),
        _entry(4, target_datetime="2026-12-25T07:30:45.123456"),
    ]
    rows = countdown_rows(_attrs(entries, None))
    assert [row["target"] for row in rows] == [
        "2026-12-25T07:00",
        "2026-07-04T17:30",
        "2026-12-25T00:00",
        "2026-12-25T07:30",
    ]


@pytest.mark.parametrize(("target", "words"), [
    ("", {}), ("2031-12-16T00:00", {"day": "Tue, Dec 16"}), ("2031-12-16T00:01", {"day": "Tue, Dec 16", "time": " · 12:01 AM"}),
    ("2031-03-09T02:30", {"day": "Sun, Mar 9", "time": " · 2:30 AM"}), ("2031-01-05T12:00", {"day": "Sun, Jan 5", "time": " · 12:00 PM"}),
    ("2032-02-29T23:59", {"day": "Sun, Feb 29, 2032", "time": " · 11:59 PM"}), ("2030-12-14T00:00", {"day": "Sat, Dec 14, 2030"}),
    ("0050-12-14T09:00", {"day": "Wed, Dec 14, 50", "time": " · 9:00 AM"}), ("9999-12-31T00:00", {"day": "Fri, Dec 31, 9999"}),
])
def test_a_target_reads_as_written_with_its_year_when_that_is_another(target: str, words: dict[str, str]) -> None:
    assert target_words(target, datetime(2031, 12, 14, 17, tzinfo=UTC)) == words


def test_the_year_is_that_of_the_house() -> None:
    # Four hours after midnight UTC it is still the evening before in New York.
    for hour, day in ((4, "Thu, Jan 1, 2032"), (5, "Thu, Jan 1")):
        assert target_words("2032-01-01T00:00", datetime(2032, 1, 1, hour, 30, tzinfo=UTC)) == {"day": day}


def test_title_is_capped_at_80_utf16_units_without_splitting_pairs() -> None:
    rows = countdown_rows(_attrs([_entry(1, title="a" * 100)], None))
    assert rows[0]["title"] == "a" * 80
    # 79 ASCII units then an astral emoji (2 UTF-16 units) must not be split.
    rows = countdown_rows(
        _attrs([_entry(1, title="b" * 79 + "\U0001f389" + "c")], None)
    )
    assert rows[0]["title"] == "b" * 79
    rows = countdown_rows(
        _attrs([_entry(1, title="b" * 78 + "\U0001f389" + "c")], None)
    )
    assert rows[0]["title"] == "b" * 78 + "\U0001f389"
    rows = countdown_rows(_attrs([_entry(1, title="  " + "d" * 79 + "  e")], None))
    assert rows[0]["title"] == "d" * 79


def test_output_carries_no_metadata_paths_prompts_or_ids() -> None:
    rows = countdown_rows(_attrs([_entry(1)], _entry(1)))
    flat = repr(rows)
    for leaked in (
        "id-0001",
        "prompt",
        "/local",
        ".png",
        "ffd24a",
        "1765700000",
    ):
        assert leaked not in flat


def test_rows_are_bounded_and_keep_the_active_entry() -> None:
    assert MAX_ROWS == 32
    entries = [_entry(n) for n in range(40)]
    rows = countdown_rows(_attrs(entries, None))
    assert [row["title"] for row in rows] == [f"Event {n}" for n in range(32)]

    rows = countdown_rows(_attrs(entries, entries[37]))
    assert len(rows) == 32
    assert [row["title"] for row in rows] == [f"Event {n}" for n in range(31)] + [
        "Event 37"
    ]
    assert [row["active"] for row in rows] == [False] * 31 + [True]

    rows = countdown_rows(_attrs(entries, entries[5]))
    assert len(rows) == 32 and rows[5]["active"] is True


def test_bound_counts_only_visible_entries() -> None:
    entries = [_entry(n, hidden=True) for n in range(10)] + [
        _entry(n) for n in range(10, 42)
    ]
    rows = countdown_rows(_attrs(entries, None))
    assert [row["title"] for row in rows] == [f"Event {n}" for n in range(10, 42)]


def test_input_is_not_mutated() -> None:
    entries = [_entry(1), _entry(2, hidden=True)]
    attrs = _attrs(entries, entries[0])
    snapshot = repr(attrs)
    countdown_rows(attrs)
    assert repr(attrs) == snapshot


@pytest.mark.parametrize("flag", ["hidden", "private"])
def test_hidden_active_sharing_a_visible_id_highlights_nothing(flag: str) -> None:
    secret = _entry(1, title="Secret", **{flag: True})
    shown = _entry(2, id="id-0001", title="Shown")
    rows = countdown_rows(_attrs([secret, shown], secret))
    assert [r["title"] for r in rows] == ["Shown"]
    assert not any(r["active"] for r in rows)
    # The visible twin is still featured when it is the active one.
    rows = countdown_rows(_attrs([secret, shown], shown))
    assert rows[0]["active"] is True


def test_expired_active_highlights_nothing() -> None:
    gone = _entry(1, countdown_text="")
    rows = countdown_rows(_attrs([gone, _entry(2)], gone))
    assert not any(r["active"] for r in rows)


def test_compaction_keeps_rows_and_active_match_but_drops_metadata() -> None:
    entries = [_entry(1, hidden=True), _entry(2, countdown_text=""), _entry(3), _entry(4)]
    raw = _attrs(entries, entries[3])
    compact = {
        "countdowns": compact_countdowns(raw["countdowns"]),
        "active_countdown": compact_countdown(raw["active_countdown"]),
    }
    assert countdown_rows(compact) == countdown_rows(raw)
    assert countdown_rows(compact)[-1]["active"] is True
    flat = str(compact)
    for dropped in ("image_prompt", "image_url", "Event 1", "Event 2"):
        assert dropped not in flat


STYLED = {
    "font_size": "39", "title_size": 19, "color": "#F1C9FE", "position_y": 88, "title_position_y": 4, "text_shadow": "false",
}
STYLE = {"size": 39, "titleSize": 19, "position": 88, "titlePosition": 4, "color": "#f1c9fe", "shadow": False}


@pytest.mark.parametrize(("published", "expected"), [
    (STYLED, STYLE),
    # Entries older than a setting use what the wall card uses; its title then stays at the top.
    ({"font_size": 50}, {"size": 50, "titleSize": 24, "position": 70, "color": "#ffd24a", "shadow": True}),
    ({**STYLED, "title_position_y": None}, {k: v for k, v in STYLE.items() if k != "titlePosition"}),
    ({**STYLED, "prompt": "x"}, STYLE),  # nothing else travels
])
def test_a_row_carries_the_saved_text_style_from_the_published_and_the_cached_entry(
    published: dict[str, Any], expected: dict[str, Any]
) -> None:
    entries = [_entry(1, text_style=published), _entry(2, text_style=published)]
    compact = compact_countdowns(entries)
    assert compact is not None and "prompt" not in str(compact)
    for source in (entries, compact):
        rows = countdown_rows({"countdowns": source, "active_countdown": source[1]})
        assert [row["style"] for row in rows] == [expected, expected]
        assert [row["active"] for row in rows] == [False, True]


@pytest.mark.parametrize("bad", [
    None, "x", [], {}, {**STYLED, "color": "url(x)"}, {**STYLED, "font_size": 81}, {**STYLED, "font_size": True},
    {**STYLED, "position_y": -1}, {**STYLED, "title_size": "1e1"}, {**STYLED, "text_shadow": "maybe"},
])
def test_an_unsafe_text_style_is_left_out_and_never_costs_the_row(bad: object) -> None:
    entry = _entry(1, text_style=bad)
    compact = compact_countdown(entry)
    assert compact is not None and "text_style" not in compact
    for source in (entry, compact):
        rows = countdown_rows({"countdowns": [source], "active_countdown": entry})
        assert len(rows) == 1 and "style" not in rows[0] and rows[0]["active"] is True


def test_compaction_never_makes_an_invalid_field_valid() -> None:
    for field, value in (
        ("title", "t" * 2000), ("title", 7), ("countdown_text", ["1D"]), ("target_datetime", "x" * 2000),
    ):
        compact = compact_countdown(_entry(1, **{field: value}))
        assert compact is not None and compact[field] is False
        assert countdown_rows({"countdowns": [compact], "active_countdown": {}}) == []
    assert compact_countdown(_entry(1, id="i" * 300))["id"] is False  # type: ignore[index]
    assert compact_countdown(_entry(1, hidden="yes")) == {"id": "id-0001", "hidden": True}
    assert compact_countdown({}) == {}
    assert compact_countdown("x") is None
    assert compact_countdowns({"a": 1}) is None
    assert compact_countdowns([_entry(1)] * 1025) is None


def test_plain_subtitle_is_kept_and_a_bad_one_never_costs_the_row() -> None:
    def rows(value: object) -> list[dict[str, str | bool]]:
        raw = _entry(1, subtitle=value)
        shown = countdown_rows(_attrs([raw], raw))
        # The cached form gives the same rows as the published one.
        cached = {"countdowns": compact_countdowns([raw]), "active_countdown": compact_countdown(raw)}
        assert countdown_rows(cached) == shown
        assert len(shown) == 1 and shown[0]["active"] is True
        return shown

    assert rows("  Bring a coat ")[0]["subtitle"] == "Bring a coat"
    assert rows("s" * 200)[0]["subtitle"] == "s" * 120
    assert rows("s" * 119 + "\U0001f389")[0]["subtitle"] == "s" * 119
    for bad in (
        None, "", "  ", 7, ["x"], "x" * 2000, "a\nb", "secret=sample", "0123456789abcdef01234567",
    ):
        assert "subtitle" not in rows(bad)[0]


def test_hidden_subtitle_is_never_cached_and_a_dropped_one_keeps_the_active_match() -> None:
    for extra in ({"hidden": True}, {"private": True}, {"countdown_text": ""}):
        assert "Secret" not in repr(compact_countdown(_entry(1, subtitle="Secret", **extra)))
    # Over the size bound the list drops its optional fields while the active copy keeps them.
    twins = [_entry(1, id="dup", title="First", subtitle="One"), _entry(2, id="dup", title="Second", subtitle="Two")]
    small = compact_countdowns(twins, art=False)
    assert "Two" not in repr(small)
    rows = countdown_rows({"countdowns": small, "active_countdown": compact_countdown(twins[1])})
    assert [row["active"] for row in rows] == [False, True]
