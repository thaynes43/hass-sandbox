"""
Detection summary store (Python-only persistence).

This module provides a small in-process store with optional JSON persistence on disk.
Multiple AppDaemon apps in the same process can publish and consume "SummaryBundle"
objects keyed by bundle_key (e.g. "garage").
"""

from __future__ import annotations

import json
import os
import threading
import time
from collections import OrderedDict
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional


def _utc_iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except Exception:
        return default


@dataclass(frozen=True)
class StoreConfig:
    state_path: Path
    max_bundles_per_key: int = 100


class DetectionSummaryStore:
    """
    Thread-safe store with:
    - in-memory access (fast)
    - JSON persistence (durable across AppDaemon restarts)
    - wait/notify for consumers (Condition variable)
    """

    def __init__(self, config: Optional[StoreConfig] = None):
        default_state_path = Path(
            os.environ.get(
                "DETECTION_SUMMARY_STATE_PATH",
                str(Path(__file__).resolve().parent / "_state" / "detection_summary_store.json"),
            )
        )
        self._config = config or StoreConfig(state_path=default_state_path)
        self._lock = threading.RLock()
        self._cv = threading.Condition(self._lock)
        self._data: dict[str, Any] = {"version": 1, "bundles": {}}
        # bundle_key -> run_ids finalized without a bundle (skipped or failed), oldest
        # first. In memory only: waiters live in this process, and so do the run_ids
        # they wait for (OP1542).
        self._skipped_runs: dict[str, "OrderedDict[str, float]"] = {}
        # bundle_key -> run_ids to mark consumed as soon as they publish (OP1542).
        self._consume_on_publish: dict[str, "OrderedDict[str, float]"] = {}
        self._load()

    # --- persistence -----------------------------------------------------

    def _load(self) -> None:
        path = self._config.state_path
        try:
            if not path.exists():
                return
            raw = path.read_text(encoding="utf-8")
            parsed = json.loads(raw)
            if isinstance(parsed, dict) and "bundles" in parsed:
                self._data = parsed
        except Exception:
            # If corrupted, keep memory store working; next save will overwrite.
            return

    def _save(self) -> None:
        path = self._config.state_path
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(self._data, indent=2, sort_keys=True), encoding="utf-8")
        os.replace(tmp, path)

    # --- public API ------------------------------------------------------

    def publish_bundle(self, bundle_key: str, bundle: dict[str, Any]) -> None:
        """
        Publish a new SummaryBundle under bundle_key.
        Bundle is deep-copied so callers can mutate their copy safely.
        """
        created_at_epoch = _safe_float(bundle.get("created_at_epoch"), default=time.time())
        bundle = deepcopy(bundle)
        bundle.setdefault("created_at_epoch", created_at_epoch)
        bundle.setdefault("created_at_utc", _utc_iso(created_at_epoch))
        bundle.setdefault("bundle_key", bundle_key)
        bundle.setdefault("consumed", False)

        with self._cv:
            pending = self._consume_on_publish.get(bundle_key)
            if pending and pending.pop(str(bundle.get("run_id") or ""), None) is not None:
                bundle["consumed"] = True
                bundle["consumed_at_utc"] = _utc_iso(time.time())
            bundles = self._data.setdefault("bundles", {}).setdefault(bundle_key, [])
            bundles.append(bundle)
            # Keep newest first and cap length
            bundles.sort(key=lambda b: _safe_float(b.get("created_at_epoch")), reverse=True)
            del bundles[self._config.max_bundles_per_key :]
            try:
                self._save()
            finally:
                # The bundle is in memory even if the disk write fails; wake waiters.
                self._cv.notify_all()

    def get_best_bundle(
        self,
        bundle_key: str,
        window_start_epoch: float,
        window_end_epoch: float,
        *,
        include_consumed: bool = False,
        max_age_s: Optional[float] = None,
    ) -> Optional[dict[str, Any]]:
        """
        Return the best eligible bundle (highest score; tie-breaker newest).
        """
        now = time.time()
        with self._lock:
            bundles: list[dict[str, Any]] = self._data.get("bundles", {}).get(bundle_key, []) or []
            eligible: list[dict[str, Any]] = []
            for b in bundles:
                created = _safe_float(b.get("created_at_epoch"))
                if created < window_start_epoch or created > window_end_epoch:
                    continue
                if (not include_consumed) and b.get("consumed"):
                    continue
                if max_age_s is not None and (now - created) > max_age_s:
                    continue
                eligible.append(b)

            if not eligible:
                return None

            def score(bundle: dict[str, Any]) -> float:
                best = bundle.get("best") or {}
                return _safe_float(best.get("score"))

            eligible.sort(
                key=lambda b: (score(b), _safe_float(b.get("created_at_epoch"))),
                reverse=True,
            )
            return deepcopy(eligible[0])

    def wait_for_bundle(
        self,
        bundle_key: str,
        window_start_epoch: float,
        window_end_epoch: float,
        timeout_s: float,
        *,
        include_consumed: bool = False,
        max_age_s: Optional[float] = None,
    ) -> Optional[dict[str, Any]]:
        """
        Wait up to timeout_s for an eligible bundle to appear.
        """
        deadline = time.time() + max(0.0, timeout_s)
        with self._cv:
            while True:
                found = self.get_best_bundle(
                    bundle_key,
                    window_start_epoch,
                    window_end_epoch,
                    include_consumed=include_consumed,
                    max_age_s=max_age_s,
                )
                if found:
                    return found
                remaining = deadline - time.time()
                if remaining <= 0:
                    return None
                self._cv.wait(timeout=remaining)

    def get_bundle_by_run_id(
        self,
        bundle_key: str,
        run_id: str,
        *,
        include_consumed: bool = False,
    ) -> Optional[dict[str, Any]]:
        """
        Return a bundle by run_id (deep-copied), or None.

        If include_consumed is False (default), consumed bundles are ignored.
        """
        with self._lock:
            bundles: list[dict[str, Any]] = self._data.get("bundles", {}).get(bundle_key, []) or []
            for b in bundles:
                if str(b.get("run_id")) != str(run_id):
                    continue
                if (not include_consumed) and b.get("consumed"):
                    continue
                return deepcopy(b)
        return None

    def mark_run_skipped(self, bundle_key: str, run_id: str) -> None:
        """
        Record that run_id was finalized without a bundle and wake every waiter.

        A skipped run (no subjects) or a failed build publishes nothing, so a
        ``wait_for_run_id`` for it returns None at once instead of at its timeout
        (OP1542). The record is bounded per bundle_key and kept in memory only.
        """
        run_id = str(run_id or "")
        if not run_id:
            return
        with self._cv:
            skipped = self._skipped_runs.setdefault(bundle_key, OrderedDict())
            skipped.pop(run_id, None)
            skipped[run_id] = time.time()
            while len(skipped) > self._config.max_bundles_per_key:
                skipped.popitem(last=False)
            self._cv.notify_all()

    def run_skipped(self, bundle_key: str, run_id: str) -> bool:
        """Whether run_id was finalized without a bundle (see ``mark_run_skipped``)."""
        with self._lock:
            return str(run_id or "") in (self._skipped_runs.get(bundle_key) or {})

    def wait_for_run_id(
        self,
        bundle_key: str,
        run_id: str,
        *,
        timeout_s: float,
        include_consumed: bool = False,
    ) -> Optional[dict[str, Any]]:
        """
        Wait up to timeout_s for a specific run_id to appear.

        Returns None at once when the run was finalized without a bundle
        (``run_skipped``), whether before or during the wait.
        """
        deadline = time.time() + max(0.0, float(timeout_s))
        with self._cv:
            while True:
                found = self.get_bundle_by_run_id(bundle_key, run_id, include_consumed=include_consumed)
                if found:
                    return found
                if self.run_skipped(bundle_key, run_id):
                    return None
                remaining = deadline - time.time()
                if remaining <= 0:
                    return None
                self._cv.wait(timeout=remaining)

    def mark_consumed(self, bundle_key: str, run_id: str) -> bool:
        """
        Mark a bundle as consumed (idempotent). Returns True if found.
        """
        with self._cv:
            bundles: list[dict[str, Any]] = self._data.get("bundles", {}).get(bundle_key, []) or []
            for b in bundles:
                if str(b.get("run_id")) == str(run_id):
                    if not b.get("consumed"):
                        b["consumed"] = True
                        b["consumed_at_utc"] = _utc_iso(time.time())
                        self._save()
                        self._cv.notify_all()
                    return True
            return False

    def consume_on_publish(self, bundle_key: str, run_id: str) -> None:
        """
        Mark run_id consumed now if it is published, else as soon as it publishes.

        A consumer that passes over a run still processing (it sent another run
        for the event instead) uses this, so the run is treated exactly as if that
        consumer had waited for it and sent it (OP1542). Bounded per bundle_key,
        memory only.
        """
        run_id = str(run_id or "")
        if not run_id:
            return
        with self._cv:
            if self.mark_consumed(bundle_key, run_id):
                return
            pending = self._consume_on_publish.setdefault(bundle_key, OrderedDict())
            pending.pop(run_id, None)
            pending[run_id] = time.time()
            while len(pending) > self._config.max_bundles_per_key:
                pending.popitem(last=False)

    def cleanup(self, retention_hours: float) -> None:
        """
        Prune bundles older than retention_hours.
        """
        cutoff = time.time() - (max(0.0, retention_hours) * 3600.0)
        with self._cv:
            bundles_by_key: dict[str, list[dict[str, Any]]] = self._data.get("bundles", {}) or {}
            changed = False
            for key, bundles in list(bundles_by_key.items()):
                new_bundles = [b for b in bundles if _safe_float(b.get("created_at_epoch")) >= cutoff]
                if len(new_bundles) != len(bundles):
                    bundles_by_key[key] = new_bundles
                    changed = True
            if changed:
                self._save()
                self._cv.notify_all()


# Module-level shared store instance (shared across apps in the same AD process).
STORE = DetectionSummaryStore()

