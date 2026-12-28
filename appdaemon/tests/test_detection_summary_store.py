"""Unit tests for detection_summary_store."""

from __future__ import annotations

import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "apps"))

from detection_summary_store import DetectionSummaryStore, StoreConfig


def _bundle(run_id: str, ts: float, score: float) -> dict:
    return {
        "run_id": run_id,
        "created_at_epoch": ts,
        "best": {"score": score, "summary": f"s{score}", "image_web_path": f"/local/x/{run_id}.jpg"},
        "consumed": False,
    }


def test_publish_and_get_best_bundle_by_score_and_time_window():
    with TemporaryDirectory() as td:
        store = DetectionSummaryStore(
            config=StoreConfig(state_path=Path(td) / "store.json", max_bundles_per_key=50)
        )
        base = 1000.0
        store.publish_bundle("garage", _bundle("a", base + 1, 1))
        store.publish_bundle("garage", _bundle("b", base + 2, 9))
        store.publish_bundle("garage", _bundle("c", base + 3, 5))

        best = store.get_best_bundle("garage", base, base + 10)
        assert best is not None
        assert best["run_id"] == "b"


def test_mark_consumed_excludes_by_default():
    with TemporaryDirectory() as td:
        store = DetectionSummaryStore(
            config=StoreConfig(state_path=Path(td) / "store.json", max_bundles_per_key=50)
        )
        base = 1000.0
        store.publish_bundle("garage", _bundle("a", base + 1, 1))
        store.publish_bundle("garage", _bundle("b", base + 2, 9))

        assert store.mark_consumed("garage", "b") is True
        best = store.get_best_bundle("garage", base, base + 10)
        assert best is not None
        assert best["run_id"] == "a"

        best_including = store.get_best_bundle("garage", base, base + 10, include_consumed=True)
        assert best_including is not None
        assert best_including["run_id"] == "b"


def test_cleanup_prunes_old_entries():
    with TemporaryDirectory() as td:
        store = DetectionSummaryStore(
            config=StoreConfig(state_path=Path(td) / "store.json", max_bundles_per_key=50)
        )
        now = time.time()
        store.publish_bundle("garage", _bundle("old", now - 10 * 3600, 9))
        store.publish_bundle("garage", _bundle("new", now - 60, 1))

        store.cleanup(retention_hours=1)
        best = store.get_best_bundle("garage", now - 24 * 3600, now)
        assert best is not None
        assert best["run_id"] == "new"


def test_get_bundle_by_run_id_respects_include_consumed():
    with TemporaryDirectory() as td:
        store = DetectionSummaryStore(
            config=StoreConfig(state_path=Path(td) / "store.json", max_bundles_per_key=50)
        )
        base = 1000.0
        store.publish_bundle("garage", _bundle("a", base + 1, 1))
        assert store.mark_consumed("garage", "a") is True

        assert store.get_bundle_by_run_id("garage", "a") is None
        got = store.get_bundle_by_run_id("garage", "a", include_consumed=True)
        assert got is not None
        assert got["run_id"] == "a"



# --- OP1542: a run finalized without a bundle ends wait_for_run_id at once ---------


def _store(td: str, *, max_bundles_per_key: int = 50) -> DetectionSummaryStore:
    return DetectionSummaryStore(
        config=StoreConfig(state_path=Path(td) / "store.json", max_bundles_per_key=max_bundles_per_key)
    )


def test_wait_for_run_id_returns_none_at_once_for_a_run_already_skipped():
    with TemporaryDirectory() as td:
        store = _store(td)
        store.mark_run_skipped("garage", "527441c0")

        def _no_wait(*a, **kw):
            raise AssertionError("waited for a run that was already skipped")

        store._cv.wait = _no_wait
        assert store.wait_for_run_id("garage", "527441c0", timeout_s=180, include_consumed=True) is None
        assert store.run_skipped("garage", "527441c0")


def test_skip_during_the_wait_wakes_the_waiter_with_no_bundle():
    """No threads or sleeps: the skip lands while the waiter is inside its wait."""
    with TemporaryDirectory() as td:
        store = _store(td)
        waits = []

        def _skip_arrives(timeout=None):
            waits.append(timeout)
            store.mark_run_skipped("garage", "r-skip")

        store._cv.wait = _skip_arrives
        assert store.wait_for_run_id("garage", "r-skip", timeout_s=180) is None
        assert len(waits) == 1 and waits[0] > 170


def test_skip_wakes_a_waiter_blocked_on_another_thread():
    """The real condition variable: a blocked 180 s waiter returns as soon as the run is skipped."""
    import threading

    with TemporaryDirectory() as td:
        store = _store(td)
        in_wait = threading.Event()
        real_wait = store._cv.wait

        def _wait_and_signal(timeout=None):
            in_wait.set()  # still holding the lock; mark_run_skipped can only run once we release it
            return real_wait(timeout)

        store._cv.wait = _wait_and_signal
        out = {}

        def _waiter():
            t = time.monotonic()
            out["got"] = store.wait_for_run_id("garage", "r-skip", timeout_s=180)
            out["elapsed"] = time.monotonic() - t

        th = threading.Thread(target=_waiter, daemon=True)
        th.start()
        assert in_wait.wait(timeout=10)
        store.mark_run_skipped("garage", "r-skip")
        th.join(timeout=10)

        assert not th.is_alive()
        assert out["got"] is None
        assert out["elapsed"] < 10


def test_a_published_run_is_still_returned_and_other_runs_are_not_skipped():
    with TemporaryDirectory() as td:
        store = _store(td)
        store.publish_bundle("garage", _bundle("a6828bfe", 1000.0, 8))
        store.mark_run_skipped("garage", "527441c0")

        got = store.wait_for_run_id("garage", "a6828bfe", timeout_s=0)
        assert got is not None and got["run_id"] == "a6828bfe"
        assert not store.run_skipped("garage", "a6828bfe")
        # Skips are per bundle_key.
        assert not store.run_skipped("front_door", "527441c0")


def test_skipped_runs_are_bounded_per_key_and_not_persisted():
    with TemporaryDirectory() as td:
        store = _store(td, max_bundles_per_key=3)
        for i in range(5):
            store.mark_run_skipped("garage", f"r{i}")
        assert not store.run_skipped("garage", "r0")
        assert not store.run_skipped("garage", "r1")
        assert all(store.run_skipped("garage", f"r{i}") for i in (2, 3, 4))
        # Memory only: the state file is not written for a skip.
        assert not (Path(td) / "store.json").exists()
        # An empty run_id is ignored.
        store.mark_run_skipped("garage", "")
        assert not store.run_skipped("garage", "")


def test_publish_wakes_waiters_even_if_the_disk_write_fails():
    """Review of PR #581: the bundle is in memory, so a waiter must not sleep out its timeout."""
    import pytest

    with TemporaryDirectory() as td:
        store = _store(td)
        woken = []

        def _disk_full():
            raise OSError("disk full")

        store._save = _disk_full
        real_notify = store._cv.notify_all
        store._cv.notify_all = lambda: (woken.append(True), real_notify())
        with pytest.raises(OSError):
            store.publish_bundle("garage", _bundle("a6828bfe", 1000.0, 8))
        assert woken == [True]
        assert store.get_bundle_by_run_id("garage", "a6828bfe") is not None


def test_consume_on_publish_consumes_a_run_when_it_publishes():
    """OP1542: a run a notification passed over is consumed as if it had been sent."""
    with TemporaryDirectory() as td:
        store = _store(td)
        store.consume_on_publish("garage", "527441c0")
        store.publish_bundle("garage", _bundle("527441c0", 1000.0, 5))
        store.publish_bundle("garage", _bundle("other", 1001.0, 1))

        assert store.get_bundle_by_run_id("garage", "527441c0") is None
        got = store.get_bundle_by_run_id("garage", "527441c0", include_consumed=True)
        assert got is not None and got["consumed"] is True and got.get("consumed_at_utc")
        assert store.get_best_bundle("garage", 0, 2000)["run_id"] == "other"
        # Persisted like any consumed bundle.
        reloaded = _store(td)
        assert reloaded.get_bundle_by_run_id("garage", "527441c0") is None


def test_consume_on_publish_of_a_published_run_consumes_it_now_and_is_bounded():
    with TemporaryDirectory() as td:
        store = _store(td, max_bundles_per_key=2)
        store.publish_bundle("garage", _bundle("a6828bfe", 1000.0, 8))
        store.consume_on_publish("garage", "a6828bfe")
        assert store.get_bundle_by_run_id("garage", "a6828bfe") is None

        for i in range(3):
            store.consume_on_publish("garage", f"r{i}")
        store.publish_bundle("garage", _bundle("r0", 1001.0, 1))  # evicted from the pending record
        assert store.get_bundle_by_run_id("garage", "r0") is not None
        store.consume_on_publish("front_door", "r9")
        store.publish_bundle("garage", _bundle("r9", 1002.0, 1))  # pending is per bundle_key
        assert store.get_bundle_by_run_id("garage", "r9") is not None
