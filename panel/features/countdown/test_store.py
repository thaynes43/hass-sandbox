"""Tests for the local countdown store (OP1296); temporary files only."""

from __future__ import annotations

import copy
import os
import sqlite3
import tempfile
import threading
import unittest
import uuid
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Any
from unittest import mock

from server.source import run
from server.store import MAX_COUNTDOWNS, Conflict, Store

NOW = datetime(2026, 12, 15, 9, 30)


def _save(
    revision: int,
    cid: str = "",
    title: str = "Trip",
    subtitle: str = "",
    target: str = "2026-12-20T08:00",
) -> dict[str, Any]:
    return {
        "command": "save_countdown",
        "revision": revision,
        "payload": {
            "id": cid,
            "title": title,
            "subtitle": subtitle,
            "target_datetime": target,
        },
    }


def _delete(revision: int, cid: str) -> dict[str, Any]:
    return {"command": "delete_countdown", "revision": revision, "payload": {"id": cid}}


def _interval(revision: int, seconds: Any) -> dict[str, Any]:
    return {
        "command": "set_rotation_interval",
        "revision": revision,
        "payload": {"seconds": seconds},
    }


class StoreCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.path = self.dir / "countdown.sqlite3"
        self.store = Store(self.path)

    def assertUnchanged(self, before: Mapping[str, object]) -> None:
        self.assertEqual(self.store.read(), before)
        self.assertEqual(Store(self.path).read(), before)


class Initialize(StoreCase):
    def test_new_store_is_empty(self) -> None:
        self.assertEqual(
            self.store.read(),
            {
                "revision": 0,
                "active_index": 0,
                "rotation_interval_s": 15,
                "countdowns": [],
            },
        )
        self.assertTrue(self.path.is_file())

    def test_reopen_does_not_reset(self) -> None:
        self.store.apply(_interval(0, 30))
        self.assertEqual(Store(self.path).read()["rotation_interval_s"], 30)
        self.assertEqual(Store(self.path).read()["revision"], 1)

    def test_bad_paths(self) -> None:
        with self.assertRaises(TypeError):
            Store(str(self.path))  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            Store(Path(":memory:"))
        with self.assertRaises(ValueError):
            Store(self.dir / "missing" / "x.sqlite3")
        self.assertFalse((self.dir / "missing").exists())

    def test_unknown_schema_version_refused(self) -> None:
        other = self.dir / "other.sqlite3"
        conn = sqlite3.connect(other)
        conn.execute("PRAGMA user_version = 7")
        conn.close()
        with self.assertRaises(ValueError):
            Store(other)

    def test_only_the_database_file_is_created(self) -> None:
        self.store.apply(_save(0))
        self.store.read()
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), [self.path.name])

    @unittest.skipUnless(Path("/proc/self/fd").is_dir(), "needs /proc")
    def test_connections_closed_after_every_operation(self) -> None:
        def open_handles() -> int:
            count = 0
            for fd in os.listdir("/proc/self/fd"):
                try:
                    target = os.readlink(f"/proc/self/fd/{fd}")
                except OSError:
                    continue
                count += target.startswith(str(self.path))
            return count

        self.assertEqual(open_handles(), 0)
        self.store.apply(_save(0))
        self.assertEqual(open_handles(), 0)
        with self.assertRaises(Conflict):
            self.store.apply(_save(0))
        self.assertEqual(open_handles(), 0)
        self.store.read()
        self.assertEqual(open_handles(), 0)


class Save(StoreCase):
    def test_create_assigns_uuid_and_increments_once(self) -> None:
        model = self.store.apply(_save(0, title="  Beach  ", subtitle=" sun "))
        self.assertEqual(model["revision"], 1)
        [row] = model["countdowns"]
        self.assertEqual(str(uuid.UUID(row["id"])), row["id"])
        self.assertEqual(row["title"], "Beach")
        self.assertEqual(row["subtitle"], " sun ")
        self.assertEqual(row["target_datetime"], "2026-12-20T08:00")
        self.assertEqual(self.store.read(), model)

    def test_order_is_creation_order_and_update_keeps_position(self) -> None:
        rev = 0
        for name in ("a", "b", "c"):
            rev = self.store.apply(_save(rev, title=name))["revision"]
        ids = [r["id"] for r in self.store.read()["countdowns"]]
        model = self.store.apply(
            _save(rev, ids[0], title="A2", subtitle="x", target="2027-01-01T00:00")
        )
        self.assertEqual([r["id"] for r in model["countdowns"]], ids)
        self.assertEqual([r["title"] for r in model["countdowns"]], ["A2", "b", "c"])
        self.assertEqual(model["countdowns"][0]["target_datetime"], "2027-01-01T00:00")
        self.assertEqual(model["revision"], 4)
        # Deleting the last row and creating another still appends at the end.
        model = self.store.apply(_delete(4, ids[2]))
        model = self.store.apply(_save(5, title="d"))
        self.assertEqual([r["title"] for r in model["countdowns"]], ["A2", "b", "d"])

    def test_identical_save_still_increments(self) -> None:
        cid = self.store.apply(_save(0))["countdowns"][0]["id"]
        self.assertEqual(self.store.apply(_save(1, cid))["revision"], 2)

    def test_create_ids_are_distinct(self) -> None:
        a = self.store.apply(_save(0))
        b = self.store.apply(_save(1))
        self.assertNotEqual(a["countdowns"][0]["id"], b["countdowns"][1]["id"])

    def test_unknown_or_deleted_id_conflicts(self) -> None:
        cid = self.store.apply(_save(0))["countdowns"][0]["id"]
        self.store.apply(_delete(1, cid))
        before = self.store.read()
        with self.assertRaises(Conflict):
            self.store.apply(_save(2, cid))
        with self.assertRaises(Conflict):
            self.store.apply(_save(2, str(uuid.uuid4())))
        self.assertUnchanged(before)

    def test_text_limits(self) -> None:
        ok = [
            ("x" * 80, ""),
            ("  " + "x" * 80 + "  ", "y" * 120),
            ("été ☃", "multi word subtitle"),
            ("\U0001f389" * 40, "\U0001f389" * 60),
        ]
        rev = 0
        for title, subtitle in ok:
            with self.subTest(title=title):
                rev = self.store.apply(_save(rev, title=title, subtitle=subtitle))[
                    "revision"
                ]
        bad: list[tuple[Any, Any]] = [
            ("", ""),
            ("   ", ""),
            ("x" * 81, ""),
            ("\U0001f389" * 41, ""),
            ("ok", "y" * 121),
            ("ok", "\U0001f389" * 61),
            ("line\nbreak", ""),
            ("ok", "tab\there"),
            ("nul\x00", ""),
            ("\ud800", ""),
            (None, ""),
            ("ok", None),
            (5, ""),
            (["x"], ""),
        ]
        before = self.store.read()
        for title, subtitle in bad:
            with self.subTest(title=title, subtitle=subtitle):
                with self.assertRaises(ValueError) as ctx:
                    self.store.apply(_save(rev, title=title, subtitle=subtitle))
                self.assertNotIsInstance(ctx.exception, Conflict)
        self.assertUnchanged(before)

    def test_target_must_be_exact_real_civil_minute(self) -> None:
        good = ["2026-12-20T08:00", "2028-02-29T23:59", "0001-01-01T00:00"]
        rev = 0
        for target in good:
            with self.subTest(target=target):
                rev = self.store.apply(_save(rev, target=target))["revision"]
        bad: list[Any] = [
            "2026-12-20",
            "2026-12-20T08:00:00",
            "2026-12-20 08:00",
            "2026-12-20T8:00",
            "2026-12-20T08:00Z",
            "2026-12-20T08:00+01:00",
            "2027-02-29T08:00",
            "2026-13-01T00:00",
            "2026-04-31T00:00",
            "2026-12-20T24:00",
            "2026-12-20T23:60",
            "0000-01-01T00:00",
            "２026-12-20T08:00",
            "2026-12-20T08:00\n",
            " 2026-12-20T08:00",
            "2026-12-20t08:00",
            "",
            None,
            20261220,
        ]
        before = self.store.read()
        for target in bad:
            with self.subTest(target=target), self.assertRaises(ValueError):
                self.store.apply(_save(rev, target=target))
        self.assertUnchanged(before)

    def test_id_format(self) -> None:
        cid = self.store.apply(_save(0))["countdowns"][0]["id"]
        before = self.store.read()
        for bad in (
            cid.upper(),
            cid.replace("-", ""),
            "{" + cid + "}",
            "urn:uuid:" + cid,
            " " + cid,
            "1; DROP TABLE countdowns",
            None,
            1,
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError) as ctx:
                self.store.apply(_save(1, bad))  # type: ignore[arg-type]
            self.assertNotIsInstance(ctx.exception, Conflict)
        self.assertUnchanged(before)

    def test_row_cap(self) -> None:
        rev = 0
        for _ in range(MAX_COUNTDOWNS):
            rev = self.store.apply(_save(rev))["revision"]
        before = self.store.read()
        with self.assertRaises(ValueError):
            self.store.apply(_save(rev))
        self.assertUnchanged(before)
        cid = before["countdowns"][0]["id"]
        self.assertEqual(
            self.store.apply(_save(rev, cid, title="u"))["revision"], rev + 1
        )


class Delete(StoreCase):
    def test_delete_at_last_cursor_keeps_the_last_surviving_row(self) -> None:
        for rev, name in enumerate(("First", "Second", "Third")):
            self.store.apply(_save(rev, title=name))
        # Simulate an already-rotated list. The editor does not move the cursor.
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("UPDATE settings SET active_index = 2 WHERE id = 1")
        last = self.store.read()["countdowns"][-1]["id"]
        snapshot = self.store.apply(_delete(3, last))
        self.assertEqual(snapshot["active_index"], 1)
        self.assertEqual(snapshot["countdowns"][snapshot["active_index"]]["title"], "Second")
        self.assertUnchanged(snapshot)

    def test_delete_removes_only_that_row(self) -> None:
        rev = 0
        for name in ("a", "b", "c"):
            rev = self.store.apply(_save(rev, title=name))["revision"]
        ids = [r["id"] for r in self.store.read()["countdowns"]]
        model = self.store.apply(_delete(rev, ids[1]))
        self.assertEqual([r["id"] for r in model["countdowns"]], [ids[0], ids[2]])
        self.assertEqual(model["revision"], rev + 1)

    def test_delete_twice_conflicts(self) -> None:
        cid = self.store.apply(_save(0))["countdowns"][0]["id"]
        self.store.apply(_delete(1, cid))
        before = self.store.read()
        with self.assertRaises(Conflict):
            self.store.apply(_delete(2, cid))
        self.assertUnchanged(before)

    def test_delete_requires_existing_uuid(self) -> None:
        with self.assertRaises(ValueError) as ctx:
            self.store.apply(_delete(0, ""))
        self.assertNotIsInstance(ctx.exception, Conflict)
        with self.assertRaises(Conflict):
            self.store.apply(_delete(0, str(uuid.uuid4())))
        self.assertEqual(self.store.read()["revision"], 0)


class Interval(StoreCase):
    def test_bounds(self) -> None:
        rev = 0
        for seconds in (1, 120, 15, 15):
            rev = self.store.apply(_interval(rev, seconds))["revision"]
            self.assertEqual(self.store.read()["rotation_interval_s"], seconds)
        self.assertEqual(rev, 4)
        before = self.store.read()
        for bad in (0, 121, -1, 15.0, "15", True, None, 2**63):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.store.apply(_interval(rev, bad))
        self.assertUnchanged(before)


class EditShape(StoreCase):
    def test_malformed_edits_refused(self) -> None:
        good = _save(0)
        cases: list[Any] = [
            None,
            [],
            "save_countdown",
            {},
            {**good, "extra": 1},
            {k: v for k, v in good.items() if k != "revision"},
            {**good, "command": "SAVE_COUNTDOWN"},
            {**good, "command": "rename"},
            {**good, "revision": "0"},
            {**good, "revision": 0.0},
            {**good, "revision": False},
            {**good, "revision": -1},
            {**good, "payload": None},
            {**good, "payload": {**good["payload"], "image": "x.png"}},
            {**good, "payload": {"title": "t", "subtitle": "", "target_datetime": ""}},
            {**_delete(0, str(uuid.uuid4())), "payload": {"id": "", "confirm": True}},
            {**_interval(0, 15), "payload": {"seconds": 15, "id": ""}},
            {**_interval(0, 15), "payload": {"id": ""}},
        ]
        for edit in cases:
            with self.subTest(edit=edit), self.assertRaises(ValueError) as ctx:
                self.store.apply(edit)
            self.assertNotIsInstance(ctx.exception, Conflict)
        self.assertUnchanged(
            {
                "revision": 0,
                "active_index": 0,
                "rotation_interval_s": 15,
                "countdowns": [],
            }
        )

    def test_edit_not_mutated_and_result_not_aliased(self) -> None:
        edit = _save(0, title="  t  ")
        snapshot = copy.deepcopy(edit)
        model = self.store.apply(edit)
        self.assertEqual(edit, snapshot)
        model["countdowns"].clear()
        self.assertEqual(len(self.store.read()["countdowns"]), 1)


class Revisions(StoreCase):
    def test_stale_and_future_revisions_conflict_without_retry(self) -> None:
        self.store.apply(_save(0))
        before = self.store.read()
        for rev in (0, 2, 99):
            with self.subTest(rev=rev), self.assertRaises(Conflict):
                self.store.apply(_interval(rev, 30))
        self.assertUnchanged(before)

    def test_interleaved_clients(self) -> None:
        other = Store(self.path)
        model = self.store.apply(_save(0, title="mine"))
        with self.assertRaises(Conflict):
            other.apply(_save(0, title="theirs"))
        cid = model["countdowns"][0]["id"]
        # A client that saw revision 1 deletes; a stale editor of the row loses.
        other.apply(_delete(1, cid))
        with self.assertRaises(Conflict):
            self.store.apply(_save(1, cid, title="edit"))
        self.assertEqual(self.store.read()["countdowns"], [])
        self.assertEqual(self.store.read()["revision"], 2)

    def test_concurrent_writers_one_wins(self) -> None:
        writers = 2
        barrier = threading.Barrier(writers, timeout=10)

        def write(n: int) -> str:
            store = Store(self.path)
            barrier.wait()
            try:
                store.apply(_save(0, title=f"w{n}"))
                return "ok"
            except Conflict:
                return "conflict"

        with ThreadPoolExecutor(max_workers=writers) as pool:
            results = list(pool.map(write, range(writers)))
        self.assertEqual(sorted(results), ["conflict"] * (writers - 1) + ["ok"])
        model = self.store.read()
        self.assertEqual(model["revision"], 1)
        self.assertEqual(len(model["countdowns"]), 1)


class Rollback(StoreCase):
    def test_failure_after_revision_bump_rolls_back(self) -> None:
        existing = self.store.apply(_save(0))["countdowns"][0]["id"]
        before = self.store.read()
        with (
            mock.patch("uuid.uuid4", return_value=uuid.UUID(existing)),
            self.assertRaises(sqlite3.IntegrityError),
        ):
            self.store.apply(_save(1, title="dup"))
        self.assertUnchanged(before)
        self.assertEqual(self.store.apply(_save(1))["revision"], 2)

    def test_failure_while_building_result_rolls_back(self) -> None:
        before = self.store.read()
        with (
            mock.patch.object(Store, "_model", side_effect=RuntimeError("boom")),
            self.assertRaises(RuntimeError),
        ):
            self.store.apply(_interval(0, 60))
        self.assertUnchanged(before)


class SourceRoundTrip(StoreCase):
    def test_store_rows_feed_the_candidate(self) -> None:
        rev = 0
        for title, target in (
            ("Past", "2026-12-10T08:00"),
            ("Soon", "2026-12-15T11:45"),
            ("Today", "2026-12-15T09:00"),
            ("Later", "2026-12-25T09:30"),
        ):
            rev = self.store.apply(_save(rev, title=title, target=target))["revision"]
        model = Store(self.path).read()
        rows: list[dict[str, Any]] = [dict(r) for r in model["countdowns"]]
        out = run(rows, NOW, model["active_index"])
        attrs = out["attributes"]
        self.assertEqual(
            [(e["title"], e["countdown_text"]) for e in attrs["countdowns"]],
            [
                ("Past", ""),
                ("Soon", "0D 2H 15M"),
                ("Today", "NOW"),
                ("Later", "10D 0H 0M"),
            ],
        )
        self.assertEqual(
            [e["id"] for e in attrs["countdowns"]],
            [r["id"] for r in model["countdowns"]],
        )
        self.assertEqual(out["state"], "0D 2H 15M")
        self.assertEqual(attrs["visible_count"], 3)
        rotated = run(rows, NOW, attrs["active_index"], rotate=True)
        self.assertEqual(rotated["attributes"]["active_countdown"]["title"], "Today")
        self.assertNotIn("subtitle", attrs["countdowns"][0])


if __name__ == "__main__":
    unittest.main()
