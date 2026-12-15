"""Tests for the native countdown candidate (OP1287); synthetic rows only."""

from __future__ import annotations

import copy
import unittest
from datetime import UTC, datetime, timedelta
from typing import Any

from server.source import UnsupportedTarget, run

NOW = datetime(2026, 12, 15, 9, 30, 0)


def _iso(delta: timedelta) -> str:
    return (NOW + delta).isoformat()


def _row(cid: str, delta: timedelta | None = None, **extra: Any) -> dict[str, Any]:
    row: dict[str, Any] = {"id": cid, "title": f"Event {cid}"}
    if delta is not None:
        row["target_datetime"] = _iso(delta)
    row.update(extra)
    return row


def _text(target: str) -> str:
    out = run([{"id": "a", "title": "A", "target_datetime": target}], NOW, 0)
    return str(out["attributes"]["countdowns"][0]["countdown_text"])


class TextBoundaries(unittest.TestCase):
    def test_counting_down_format(self) -> None:
        self.assertEqual(
            _text(_iso(timedelta(days=3, hours=4, minutes=5, seconds=59))), "3D 4H 5M"
        )
        self.assertEqual(_text(_iso(timedelta(hours=23, minutes=59))), "0D 23H 59M")

    def test_sub_second_ahead_is_still_counting(self) -> None:
        self.assertEqual(_text(_iso(timedelta(microseconds=1))), "0D 0H 0M")
        self.assertEqual(
            _text(_iso(timedelta(seconds=59, microseconds=999999))), "0D 0H 0M"
        )
        self.assertEqual(_text(_iso(timedelta(minutes=1))), "0D 0H 1M")

    def test_exact_target_is_now(self) -> None:
        self.assertEqual(_text(_iso(timedelta(0))), "NOW")

    def test_now_window_closes_at_24_hours(self) -> None:
        self.assertEqual(
            _text(_iso(-timedelta(days=1) + timedelta(microseconds=1))), "NOW"
        )
        self.assertEqual(_text(_iso(-timedelta(days=1))), "")
        self.assertEqual(_text(_iso(-timedelta(days=400))), "")

    def test_far_targets(self) -> None:
        # The publisher truncates float seconds: 8000 years out, .999999 s rounds up
        # into the next minute (exact integer flooring would give 29M).
        self.assertTrue(_text("9999-12-31T23:59:59.999999").endswith(" 14H 30M"))
        self.assertEqual(_text("0001-01-01T00:00:00"), "")

    def test_date_only_target(self) -> None:
        self.assertEqual(_text("2026-12-16"), "0D 14H 30M")

    def test_absent_empty_malformed_targets_are_expired(self) -> None:
        rows: list[dict[str, Any]] = [
            {"id": "a", "title": "A"},
            {"id": "b", "title": "B", "target_datetime": ""},
            {"id": "c", "title": "C", "target_datetime": None},
            {"id": "d", "title": "D", "target_datetime": "not a date"},
            {"id": "e", "title": "E", "target_datetime": "2026-13-40T99:00"},
            {"id": "f", "title": "F", "target_datetime": 20261216},
        ]
        out = run(rows, NOW, 0)
        self.assertEqual(
            [e["countdown_text"] for e in out["attributes"]["countdowns"]], [""] * 6
        )
        self.assertEqual(out["state"], "idle")

    def test_offset_target_is_refused(self) -> None:
        for target in (
            "2026-12-16T00:00:00+00:00",
            "2026-12-16T00:00:00Z",
            "2026-12-16T00:00-05:00",
        ):
            with self.subTest(target=target), self.assertRaises(UnsupportedTarget):
                _text(target)

    def test_offset_target_on_hidden_row_is_still_refused(self) -> None:
        row = {
            "id": "a",
            "title": "A",
            "target_datetime": "2026-12-16T00:00+01:00",
            "hidden": True,
        }
        with self.assertRaises(UnsupportedTarget):
            run([row], NOW, 0)


class Projection(unittest.TestCase):
    def test_only_contract_fields_and_fresh_text(self) -> None:
        row = _row(
            "a",
            timedelta(hours=2),
            hidden=False,
            private=True,
            countdown_text="stale",
            image_filename="x.png",
            prompt="anything",
        )
        entry = run([row], NOW, 0)["attributes"]["countdowns"][0]
        self.assertEqual(
            entry,
            {
                "id": "a",
                "title": "Event a",
                "target_datetime": row["target_datetime"],
                "hidden": False,
                "private": True,
                "countdown_text": "0D 2H 0M",
            },
        )

    def test_flags_omitted_when_absent(self) -> None:
        entry = run([_row("a", timedelta(hours=1))], NOW, 0)["attributes"][
            "countdowns"
        ][0]
        self.assertEqual(
            set(entry), {"id", "title", "target_datetime", "countdown_text"}
        )

    def test_order_hidden_and_expired_rows_retained(self) -> None:
        rows = [
            _row("x", -timedelta(days=2)),
            _row("y", timedelta(hours=1), hidden=True),
            _row("z", timedelta(hours=3)),
        ]
        attrs = run(rows, NOW, 0)["attributes"]
        self.assertEqual([e["id"] for e in attrs["countdowns"]], ["x", "y", "z"])
        self.assertEqual(attrs["visible_count"], 1)
        self.assertEqual(attrs["active_countdown"]["id"], "z")

    def test_inputs_not_mutated_and_outputs_not_aliased(self) -> None:
        rows = [_row("a", timedelta(hours=1), private=False)]
        before = copy.deepcopy(rows)
        out = run(rows, NOW, 0)
        self.assertEqual(rows, before)
        attrs = out["attributes"]
        self.assertEqual(attrs["active_countdown"], attrs["countdowns"][0])
        self.assertIsNot(attrs["active_countdown"], attrs["countdowns"][0])
        self.assertIsNot(attrs["countdowns"][0], rows[0])


class Visibility(unittest.TestCase):
    def test_hidden_rows_skipped(self) -> None:
        rows = [
            _row("a", timedelta(hours=1), hidden=True),
            _row("b", timedelta(hours=2), hidden=False),
        ]
        out = run(rows, NOW, 0)
        self.assertEqual(out["state"], "0D 2H 0M")
        self.assertEqual(out["attributes"]["active_countdown"]["id"], "b")
        self.assertEqual(out["attributes"]["visible_count"], 1)

    def test_private_does_not_hide(self) -> None:
        out = run([_row("a", timedelta(hours=1), private=True)], NOW, 0)
        self.assertEqual(out["attributes"]["visible_count"], 1)
        self.assertEqual(out["attributes"]["active_countdown"]["id"], "a")

    def test_now_rows_are_visible(self) -> None:
        out = run([_row("a", -timedelta(hours=5))], NOW, 0)
        self.assertEqual(out["state"], "NOW")


class Idle(unittest.TestCase):
    def test_idle_shapes(self) -> None:
        cases: list[list[dict[str, Any]]] = [
            [],
            [_row("a", timedelta(hours=1), hidden=True)],
            [_row("a", -timedelta(days=3)), _row("b")],
        ]
        for rows in cases:
            with self.subTest(n=len(rows)):
                out = run(rows, NOW, 7)
                self.assertEqual(out["state"], "idle")
                self.assertEqual(out["attributes"]["active_countdown"], {})
                self.assertEqual(out["attributes"]["visible_count"], 0)
                self.assertEqual(out["attributes"]["active_index"], 7)
                self.assertEqual(len(out["attributes"]["countdowns"]), len(rows))

    def test_idle_rotation_leaves_cursor(self) -> None:
        self.assertEqual(run([], NOW, 5, rotate=True)["attributes"]["active_index"], 5)


class Cursor(unittest.TestCase):
    def setUp(self) -> None:
        self.rows = [
            _row("a", timedelta(hours=1)),
            _row("h", timedelta(hours=2), hidden=True),
            _row("b", timedelta(hours=3)),
            _row("c", timedelta(hours=4)),
        ]

    def test_cursor_wraps_over_visible_without_reduction(self) -> None:
        out = run(self.rows, NOW, 4)
        self.assertEqual(out["attributes"]["active_index"], 4)
        self.assertEqual(out["attributes"]["active_countdown"]["id"], "b")  # 4 % 3 == 1

    def test_rotation_advances_and_wraps(self) -> None:
        ids = []
        index = 0
        for _ in range(4):
            out = run(self.rows, NOW, index, rotate=True)
            index = out["attributes"]["active_index"]
            ids.append(out["attributes"]["active_countdown"]["id"])
        self.assertEqual(ids, ["b", "c", "a", "b"])
        self.assertEqual(index, 1)

    def test_rotation_reduces_large_cursor(self) -> None:
        out = run(self.rows, NOW, 10, rotate=True)
        self.assertEqual(out["attributes"]["active_index"], 2)  # (10 + 1) % 3
        self.assertEqual(out["attributes"]["active_countdown"]["id"], "c")

    def test_single_visible_rotation(self) -> None:
        out = run([_row("a", timedelta(hours=1))], NOW, 0, rotate=True)
        self.assertEqual(out["attributes"]["active_index"], 0)


class Bounds(unittest.TestCase):
    def test_1024_rows(self) -> None:
        rows = [
            _row(f"r{i}", timedelta(minutes=i + 1), hidden=i % 3 == 0)
            for i in range(1024)
        ]
        out = run(rows, NOW, 1000)
        attrs = out["attributes"]
        visible = [r for r in rows if not r["hidden"]]
        self.assertEqual(attrs["visible_count"], len(visible))
        self.assertEqual(
            attrs["active_countdown"]["id"], visible[1000 % len(visible)]["id"]
        )
        self.assertEqual(len(attrs["countdowns"]), 1024)

    def test_deterministic(self) -> None:
        rows = [_row("a", timedelta(hours=1)), _row("b", timedelta(days=9))]
        self.assertEqual(run(rows, NOW, 1, rotate=True), run(rows, NOW, 1, rotate=True))

    def test_negative_cursor(self) -> None:
        self.assertEqual(run([], NOW, -1)["attributes"]["active_index"], -1)

    def test_invalid_arguments(self) -> None:
        with self.assertRaises(TypeError):
            run([], NOW, True)
        with self.assertRaises(TypeError):
            run([], NOW.replace(tzinfo=UTC), 0)
        with self.assertRaises(TypeError):
            run([["not", "a", "dict"]], NOW, 0)  # type: ignore[list-item]


if __name__ == "__main__":
    unittest.main()
