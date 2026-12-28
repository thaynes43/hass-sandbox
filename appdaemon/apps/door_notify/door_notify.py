"""
Generic door open/close notifications.

Sends push notifications when a configured door entity reports open or closed.
Aggregates all open/close events within the consolidation window into a single
notification to avoid duplicate alerts when a door opens and closes multiple times
before a bundle is generated.

- 1 event: "Garage Door Opened" / "Garage Door Closed"
- 2 events: "Garage Door Opened & Closed" (was open for N seconds)
- 3+ events: "In the last N minutes, the Garage Door was opened and closed twice"

Each new state change cancels the pending timer and restarts it, so only one
notification fires per inactivity window.

Supports both cover entities (open/closed states) and binary_sensor entities
(on/off states) via config-driven state mapping (door_open_state / door_closed_state).
"""

import threading
import time
from collections import OrderedDict
from typing import Any, Optional

import hassapi as hass

from detection_summary_store import STORE as DETECTION_SUMMARY_STORE


class DoorNotify(hass.Hass):
    """Notify on door open/close via configurable entity type."""

    DEFAULTS = {
        "doors": [],  # must be configured per-instance; no default door entities
        "notify_services": [
            "notify.mobile_app_toms_iphone_15_pro",
            "notify.mobile_app_toms_iphone_air",
            "notify.mobile_app_kellies_iphone_air",
        ],
        "consolidation_delay": 180,  # seconds to wait for second transition
        # State values for this door entity type.
        # Covers use "open"/"closed" (default); binary_sensors use "on"/"off".
        "door_open_state": "open",
        "door_closed_state": "closed",
        # Detection summary attachment (optional)
        "ai_enabled": False,
        "ai_bundle_key": "garage",
        "ai_wait_timeout_s": 30,
        "ai_max_bundle_age_s": 120,
        "ai_window_pad_s": 5,
        # Event-driven coordination with DetectionSummary (preferred).
        "ai_use_detection_summary_events": True,
        "ai_run_started_lookback_s": 900,
        # Mobile deep-link when tapping the notification.
        # For custom dashboards: /<dashboard_url_path>/<view_path>
        # Example: /detection-summary/garage
        "notification_url": "/detection-summary/garage",
    }

    def initialize(self):
        """Register state listeners for each door."""
        self._pending = {}  # entity_id -> {state, timestamp, handle, door_name, from_display}
        self._latest_run_started: dict[str, dict[str, Any]] = {}
        # run_id -> door entities whose notification already sent that run (bounded).
        self._run_sent_by: "OrderedDict[str, set[str]]" = OrderedDict()
        self._run_sent_lock = threading.Lock()

        # State values for this door entity type (configurable for cover vs binary_sensor).
        self._open_state = str(self.args.get("door_open_state", self.DEFAULTS["door_open_state"]))
        self._closed_state = str(self.args.get("door_closed_state", self.DEFAULTS["door_closed_state"]))

        # Intermediate state map for _from_state_display.
        # Cover entities have "opening" -> "closed" and "closing" -> "open" transitions.
        # Binary sensors have no intermediate states.
        if self._open_state == "open" and self._closed_state == "closed":
            default_intermediate_map: dict[str, str] = {"opening": "closed", "closing": "open"}
        else:
            default_intermediate_map = {}
        self._intermediate_state_map: dict[str, str] = self.args.get(
            "intermediate_state_map", default_intermediate_map
        )

        doors = self.args.get("doors", self.DEFAULTS["doors"])
        self.log(
            f"Listening for {self._open_state!r}/{self._closed_state!r} on {doors}",
            level="INFO",
        )
        for entity_id in doors:
            self.log(f"Door entity: {entity_id} state={self.get_state(entity_id)!r}", level="DEBUG")
            self.listen_state(self._on_door_state, entity_id, new=self._open_state)
            self.listen_state(self._on_door_state, entity_id, new=self._closed_state)

        # Subscribe to detection-summary events so we can wait by run_id rather than time windows.
        if self._ai_enabled() and self._ai_use_events():
            self.listen_event(self._on_detection_summary_run_started, "detection_summary/run_started")

    def _ai_use_events(self) -> bool:
        return bool(
            self.args.get(
                "ai_use_detection_summary_events", self.DEFAULTS["ai_use_detection_summary_events"]
            )
        )

    def _ai_run_started_lookback_s(self) -> float:
        return float(self.args.get("ai_run_started_lookback_s", self.DEFAULTS["ai_run_started_lookback_s"]))

    def _on_detection_summary_run_started(self, event_name, data, kwargs) -> None:
        try:
            if not isinstance(data, dict):
                return
            bundle_key = str(data.get("bundle_key") or "")
            run_id = str(data.get("run_id") or "")
            started_ts = float(data.get("started_ts") or 0.0)
            if not bundle_key or not run_id:
                return
            # Every DetectionSummary instance fires this event. A run for another
            # bundle never lands in this app's store, so adopting it would make the
            # notification wait the full timeout for nothing (OP1249).
            if bundle_key != self._ai_bundle_key():
                return
            latest = getattr(self, "_latest_run_started", None)
            if latest is None:
                self._latest_run_started = {}
                latest = self._latest_run_started
            # Window-path waiters poll this to switch to a run that starts mid-wait.
            latest[bundle_key] = {"run_id": run_id, "started_ts": started_ts}

            # If we have a pending door notification within the consolidation window, attach this run_id
            # so the eventual notification (either consolidated or delayed) can wait deterministically.
            now = time.time()
            delay = float(self.args.get("consolidation_delay", self.DEFAULTS["consolidation_delay"]))
            pad = self._ai_window_pad_s()
            attached = 0
            for _eid, p in (self._pending or {}).items():
                ts = float(p.get("timestamp") or 0.0)
                if ts <= 0:
                    continue
                if (now - ts) > (delay + pad):
                    continue
                if started_ts and started_ts < (ts - pad):
                    continue
                if p.get("ai_run_id"):
                    continue
                p["ai_run_id"] = run_id
                p["ai_run_started_ts"] = started_ts
                attached += 1
            if attached:
                self.log(
                    f"AI summary(event): attached run_id={run_id} to {attached} pending door notification(s)",
                    level="INFO",
                )
        except Exception:
            return

    def _latest_run_id_raw(self, bundle_key: str) -> str:
        """The most recent run_started run_id for bundle_key, ignoring the lookback."""
        info = (getattr(self, "_latest_run_started", None) or {}).get(bundle_key) or {}
        return str(info.get("run_id") or "")

    def _get_latest_run_id(self, bundle_key: str) -> Optional[str]:
        info = getattr(self, "_latest_run_started", {}).get(bundle_key)
        if not info:
            return None
        run_id = str(info.get("run_id") or "")
        started_ts = float(info.get("started_ts") or 0.0)
        if not run_id:
            return None
        if started_ts > 0 and (time.time() - started_ts) > self._ai_run_started_lookback_s():
            return None
        return run_id

    def _on_door_state(self, entity_id, attribute, old, new, kwargs):
        """Handle door state change to open or closed.

        All events for a door are accumulated into a list.  Each new event cancels
        the existing consolidation timer and restarts it, so only ONE notification
        fires per inactivity window — regardless of how many open/close cycles occur
        before the timer expires.
        """
        self.log(f"Door state: {entity_id} {old!r} -> {new!r}", level="DEBUG")
        if not self._should_notify(old, new):
            self.log(f"Skipping notify: old={old!r} new={new!r}", level="DEBUG")
            return

        door_name = self._door_name(entity_id)
        from_display = self._from_state_display(old)
        now = time.time()

        pending = self._pending.get(entity_id)
        if pending:
            # Cancel the existing timer and append this event to the running list.
            if "handle" in pending:
                self.cancel_timer(pending["handle"])
            pending["events"].append({"state": new, "timestamp": now})
            pending["state"] = new
        else:
            # First event for this door: create the pending entry.
            pending = {
                "events": [{"state": new, "timestamp": now}],
                "state": new,
                "timestamp": now,  # first-event time; used by ai_run_id attachment logic
                "door_name": door_name,
                "from_display": from_display,
                "ai_run_id": None,
                "ai_run_started_ts": None,
            }
            self._pending[entity_id] = pending

        # (Re-)schedule the consolidation timer.
        delay = self.args.get("consolidation_delay", self.DEFAULTS["consolidation_delay"])
        handle = self.run_in(
            self._on_delay_expired,
            delay,
            entity_id=entity_id,
        )
        pending["handle"] = handle
        self.log(
            f"Door pending: {entity_id} state={new!r} events={len(pending['events'])} delay={float(delay):.0f}s",
            level="INFO",
        )

    def _on_delay_expired(self, kwargs):
        """Called when consolidation delay expires: send notification summarising all events."""
        entity_id = kwargs["entity_id"]
        pending = self._pending.pop(entity_id, None)
        if not pending:
            return
        events = pending.get("events") or []
        door_name = pending["door_name"]
        from_display = pending["from_display"]
        first_timestamp = pending["timestamp"]
        title, message = self._build_notification_from_events(door_name, events, from_display)
        window_start = first_timestamp - self._ai_window_pad_s()
        window_end = time.time()
        preferred_run_id = pending.get("ai_run_id")
        self._send_notifications_with_optional_ai_async(
            title,
            message,
            window_start_epoch=window_start,
            window_end_epoch=window_end,
            preferred_run_id=str(preferred_run_id) if preferred_run_id else None,
            door_entity_id=entity_id,
        )

    def _cancel_pending(self, entity_id: str) -> None:
        """Cancel pending timer for entity and remove from _pending."""
        pending = self._pending.pop(entity_id, None)
        if pending and "handle" in pending:
            self.cancel_timer(pending["handle"])

    def _should_notify(self, old: str, new: str) -> bool:
        """Skip unknown/unavailable or no actual state change."""
        if old is None or new is None:
            return False
        if old in ("unknown", "unavailable") or new in ("unknown", "unavailable"):
            return False
        return old != new

    def _door_name(self, entity_id: str) -> str:
        """Get display name: config override > HA friendly_name > entity_id."""
        door_names = self.args.get("door_names", {})
        if isinstance(door_names, dict) and entity_id in door_names:
            return door_names[entity_id]
        name = self.get_state(entity_id, attribute="friendly_name")
        return name if name else entity_id

    def _from_state_display(self, old: str) -> str:
        """Map intermediate states (e.g. opening/closing for covers) using configurable map."""
        if old is None:
            return "unknown"
        mapped = self._intermediate_state_map.get(old)
        if mapped is not None:
            return mapped
        return old

    def _format_duration(self, seconds: float) -> str:
        """Format seconds as 'n minutes and m seconds'."""
        total = int(round(seconds))
        mins, secs = divmod(total, 60)
        m = "minute" if mins == 1 else "minutes"
        s = "second" if secs == 1 else "seconds"
        return f"{mins} {m} and {secs} {s}"

    def _build_consolidated_notification(
        self, door_name: str, was_open: bool, duration_secs: float
    ) -> tuple[str, str]:
        """Build (title, message) for consolidated open->closed or closed->open."""
        duration_str = self._format_duration(duration_secs)
        if was_open:
            title = f"{door_name} Opened & Closed"
            message = f"{door_name} was open for {duration_str} before it closed."
        else:
            title = f"{door_name} Closed & Opened"
            message = f"{door_name} was closed for {duration_str} before it opened."
        return title, message

    def _state_label(self, raw_state: str) -> str:
        """Map raw state values to human-readable labels (e.g., 'on' → 'open')."""
        if raw_state == self._open_state:
            return "open"
        if raw_state == self._closed_state:
            return "closed"
        return raw_state

    def _build_notification(self, door_name: str, to_state: str, from_display: str) -> tuple[str, str]:
        """Build (title, message) for the notification."""
        action = "Opened" if to_state == self._open_state else "Closed"
        title = f"{door_name} {action}"
        message = f"{door_name} is now {self._state_label(to_state)} (was {self._state_label(from_display)})."
        return title, message

    def _build_notification_from_events(
        self,
        door_name: str,
        events: list[dict],
        from_display: str,
    ) -> tuple[str, str]:
        """Dispatch to the right notification builder based on how many events accumulated."""
        if not events:
            # Defensive fallback — should never happen.
            return f"{door_name} Activity", f"{door_name} had door activity."
        if len(events) == 1:
            return self._build_notification(door_name, events[0]["state"], from_display)
        if len(events) == 2:
            first, second = events
            was_open = first["state"] == self._open_state
            duration_secs = second["timestamp"] - first["timestamp"]
            return self._build_consolidated_notification(door_name, was_open=was_open, duration_secs=duration_secs)
        # 3+ events: produce an aggregated summary.
        activity_secs = events[-1]["timestamp"] - events[0]["timestamp"]
        return self._build_multi_event_notification(door_name, events, activity_secs)

    def _build_multi_event_notification(
        self, door_name: str, events: list[dict], activity_secs: float
    ) -> tuple[str, str]:
        """Build a phone-friendly summary for 3+ open/close events within a single window.

        Examples
        --------
        2 opens + 2 closes   → "In the last 3 minutes, the Garage Door was opened and closed twice."
        2 opens + 1 close    → "In the last minute, the Garage Door was opened and closed, then left open."
        3 opens + 2 closes   → "In the last 5 minutes, the Garage Door was opened and closed twice, then left open."
        """
        open_count = sum(1 for e in events if e["state"] == self._open_state)
        close_count = sum(1 for e in events if e["state"] == self._closed_state)

        def _count_phrase(n: int) -> str:
            return {1: "once", 2: "twice"}.get(n, f"{n} times")

        # Time qualifier
        if activity_secs < 60:
            time_phrase = "a short time"
        elif activity_secs < 120:
            time_phrase = "the last minute"
        else:
            mins = int(round(activity_secs / 60))
            time_phrase = f"the last {mins} minutes"

        if open_count == close_count:
            # Equal opens and closes: symmetric cycles.
            action = f"opened and closed {_count_phrase(open_count)}"
        elif open_count == close_count + 1:
            # Ends open.
            if close_count == 0:
                action = f"opened {_count_phrase(open_count)}"
            else:
                action = f"opened and closed {_count_phrase(close_count)}, then left open"
        elif close_count == open_count + 1:
            # Ends closed.
            if open_count == 0:
                action = f"closed {_count_phrase(close_count)}"
            else:
                action = f"closed and opened {_count_phrase(open_count)}, then left closed"
        else:
            # Unexpected imbalance — generic fallback.
            action = f"changed state {len(events)} times"

        title = f"{door_name} Multiple Events"
        message = f"In {time_phrase}, the {door_name} was {action}."
        return title, message

    def _send_notifications(
        self,
        title: str,
        message: str,
        image_web_path: Optional[str] = None,
        *,
        run_id: Optional[str] = None,
    ) -> None:
        """Send notification to all configured services."""
        services = self.args.get("notify_services", self.DEFAULTS["notify_services"])
        notification_url = str(self.args.get("notification_url", self.DEFAULTS["notification_url"]) or "").strip()
        self.log(f"Sending notification: {title!r} to {len(services)} service(s)", level="INFO")
        for svc in services:
            # notify.mobile_app_xxx -> notify/mobile_app_xxx
            service = svc.replace(".", "/", 1) if "." in svc else f"notify/{svc}"
            data: dict[str, Any] = {}
            if image_web_path:
                data["image"] = image_web_path
            # Home Assistant Companion App deep-link (works across iOS/Android; keep both keys for compatibility).
            if notification_url:
                data["url"] = notification_url
                data["clickAction"] = notification_url
            if data:
                self.call_service(service, title=title, message=message, data=data)
            else:
                self.call_service(service, title=title, message=message)

    def _ai_enabled(self) -> bool:
        return bool(self.args.get("ai_enabled", self.DEFAULTS["ai_enabled"]))

    def _ai_bundle_key(self) -> str:
        return str(self.args.get("ai_bundle_key", self.DEFAULTS["ai_bundle_key"]))

    def _ai_wait_timeout_s(self) -> float:
        return float(self.args.get("ai_wait_timeout_s", self.DEFAULTS["ai_wait_timeout_s"]))

    def _ai_max_bundle_age_s(self) -> float:
        return float(self.args.get("ai_max_bundle_age_s", self.DEFAULTS["ai_max_bundle_age_s"]))

    def _ai_window_pad_s(self) -> float:
        return float(self.args.get("ai_window_pad_s", self.DEFAULTS["ai_window_pad_s"]))

    def _append_ai_summary(self, message: str, summary: Optional[str]) -> str:
        summary = (summary or "").strip()
        if not summary:
            return message
        return f"{message}\n\n{summary}"

    def _summary_from_bundle(self, bundle: dict, run_id: str) -> dict:
        """Build the {run_id, summary, image, ...} result for a bundle (generated image only).

        ``notify_image_url`` names this run's own image (a ``/media/local/...``
        media-source URL), so a late or retried fetch on the phone still gets this
        event's picture. ``image_url`` is the mutable ``/api/camera_proxy/<camera>``
        and is only the fallback, for bundles published without a notify image.
        """
        best = bundle.get("best") or {}
        generated = bundle.get("generated_image") or {}
        if not isinstance(generated, dict):
            generated = {}
        run_narrative = bundle.get("run_narrative") or {}
        notify_url = str(generated.get("notify_image_url") or "").strip()
        gen_url = str(generated.get("image_url") or "").strip()
        gen_web_path = str(generated.get("image_web_path") or "").strip()
        run_summary = ""
        if isinstance(run_narrative, dict):
            run_summary = str(run_narrative.get("run_summary") or "").strip()
        return {
            "run_id": run_id,
            "summary": run_summary or (best.get("summary") or ""),
            "image_url": gen_url,
            "image_web_path": gen_web_path,
            "notify_image_url": notify_url,
            "image": notify_url or gen_url or gen_web_path,
        }

    @staticmethod
    def _image_kind(result: dict) -> str:
        if result.get("notify_image_url"):
            return "run"
        if result.get("image"):
            return "camera_proxy"
        return "none"

    _RUN_SENT_MAX = 100

    def _run_sent_lock_obj(self) -> threading.Lock:
        lock = getattr(self, "_run_sent_lock", None)
        if lock is None:
            lock = threading.Lock()
            self._run_sent_lock = lock
        return lock

    def _record_run_sent(self, run_id: str, door_entity_id: Optional[str]) -> None:
        """Remember that this door's notification used run_id (bounded, thread-safe)."""
        if not run_id or not door_entity_id:
            return
        with self._run_sent_lock_obj():
            sent = getattr(self, "_run_sent_by", None)
            if sent is None:
                sent = OrderedDict()
                self._run_sent_by = sent
            doors = sent.pop(run_id, set())
            doors.add(door_entity_id)
            sent[run_id] = doors
            while len(sent) > self._RUN_SENT_MAX:
                sent.popitem(last=False)

    def _door_already_sent_run(self, run_id: str, door_entity_id: Optional[str]) -> bool:
        if not run_id or not door_entity_id:
            return False
        with self._run_sent_lock_obj():
            return door_entity_id in (getattr(self, "_run_sent_by", None) or {}).get(run_id, set())

    @staticmethod
    def _seen_until(bundle: dict) -> float:
        """When the run stopped capturing (capture end, else publish time; 0 if unknown)."""
        seen_until = bundle.get("capture_ended_epoch")
        if seen_until is None:
            seen_until = bundle.get("created_at_epoch")
        try:
            return float(seen_until or 0.0)
        except (TypeError, ValueError):
            return 0.0

    def _consumed_run_usable(
        self,
        bundle: dict,
        run_id: str,
        *,
        window_start_epoch: float,
        attached: bool,
        door_entity_id: Optional[str],
        quiet: bool = False,
    ) -> bool:
        """Whether a run found with include_consumed=True may be used for this notification.

        Two doors can share one camera bundle (the two garage doors share one
        DoorNotify instance and the "garage" bundle), so the other door's
        notification may already have consumed this event's run (OP1249).

        - unconsumed: usable.
        - this same door already sent it, or passed it over while it was still
          processing (OP1542): not usable. A run that this door's previous
          notification sent must not be sent again, even when it published after
          the next event began.
        - attached to this notification (run_started during its window), or its
          capture was still running when this event began: it saw this event; usable.
          Capture time, not publish time: a slow run can publish after the next
          event begins although it only saw the previous one.
        - otherwise it belongs to an earlier event: not usable.
        """

        if not bundle.get("consumed"):
            return True

        def _log(msg: str) -> None:
            if not quiet:
                self.log(msg, level="INFO")

        if self._door_already_sent_run(run_id, door_entity_id):
            _log(f"AI summary: run_id={run_id} already sent or passed over for {door_entity_id}; not reusing it")
            return False
        if attached or self._seen_until(bundle) >= float(window_start_epoch):
            self.log(
                f"AI summary: run_id={run_id} already consumed by another notification for this event; reusing it",
                level="INFO",
            )
            return True
        _log(f"AI summary: run_id={run_id} was consumed for an earlier event; not reusing it")
        return False

    def _consumed_window_bundle(
        self,
        bundle_key: str,
        window_start_epoch: float,
        window_end_epoch: float,
        *,
        max_age_s: float,
        door_entity_id: Optional[str],
    ) -> Optional[dict]:
        """Window search that also accepts a bundle another notification consumed for this event.

        The two garage doors can both be in the window search; whichever marks a
        bundle consumed first would otherwise leave the other text-only (OP1249).
        """
        bundle = DETECTION_SUMMARY_STORE.get_best_bundle(
            bundle_key,
            window_start_epoch,
            window_end_epoch,
            include_consumed=True,
            max_age_s=max_age_s,
        )
        if not bundle:
            return None
        run_id = str(bundle.get("run_id") or "")
        if self._consumed_run_usable(
            bundle,
            run_id,
            window_start_epoch=window_start_epoch,
            attached=False,
            door_entity_id=door_entity_id,
            quiet=True,
        ):
            return bundle
        return None

    def _window_bundle(
        self,
        bundle_key: str,
        window_start_epoch: float,
        window_end_epoch: float,
        *,
        max_age_s: float,
        door_entity_id: Optional[str],
    ) -> Optional[dict]:
        """A published bundle usable for this notification, without waiting.

        Prefers an unconsumed bundle in the window, then one another notification
        consumed for this event (see ``_consumed_window_bundle``).
        """
        return DETECTION_SUMMARY_STORE.get_best_bundle(
            bundle_key,
            window_start_epoch,
            window_end_epoch,
            include_consumed=False,
            max_age_s=max_age_s,
        ) or self._consumed_window_bundle(
            bundle_key,
            window_start_epoch,
            window_end_epoch,
            max_age_s=max_age_s,
            door_entity_id=door_entity_id,
        )

    @staticmethod
    def _run_skipped(bundle_key: str, run_id: str) -> bool:
        """Whether the store says run_id was finalized without a bundle (OP1542).

        A store without that signal (a test double) only loses the early exit.
        """
        check = getattr(DETECTION_SUMMARY_STORE, "run_skipped", None)
        return bool(run_id and check is not None and check(bundle_key, run_id))

    @staticmethod
    def _consume_on_publish(bundle_key: str, run_id: str) -> None:
        """Have the store consume run_id when it publishes (OP1542; no-op for a test double)."""
        consume = getattr(DETECTION_SUMMARY_STORE, "consume_on_publish", None)
        if consume is not None:
            consume(bundle_key, run_id)

    def _find_event_run_bundle(
        self,
        bundle_key: str,
        run_id: str,
        *,
        window_start_epoch: float,
        attached: bool,
        door_entity_id: Optional[str] = None,
    ) -> tuple[Optional[dict], bool]:
        """Look up the run chosen for this notification, consumed or not.

        Returns ``(bundle, wait)``: the bundle when it is usable for this
        notification (see ``_consumed_run_usable``); ``(None, False)`` when it was
        published but is not usable, or was finalized without a bundle (skipped),
        so the caller goes straight to the window search instead of waiting the
        full timeout for a run that will never come back; ``(None, True)`` when it
        is not published yet (still processing), so the caller may wait for it.
        """
        bundle = DETECTION_SUMMARY_STORE.get_bundle_by_run_id(bundle_key, run_id, include_consumed=True)
        if not bundle:
            if self._run_skipped(bundle_key, run_id):
                self.log(
                    f"AI summary(event): run_id={run_id} was finalized with no bundle; not waiting for it",
                    level="INFO",
                )
                return None, False
            return None, True
        if self._consumed_run_usable(
            bundle,
            run_id,
            window_start_epoch=window_start_epoch,
            attached=attached,
            door_entity_id=door_entity_id,
        ):
            return bundle, False
        return None, False

    def _get_detection_summary(
        self,
        window_start_epoch: float,
        window_end_epoch: float,
        *,
        preferred_run_id: Optional[str] = None,
        door_entity_id: Optional[str] = None,
    ) -> Optional[dict]:
        """
        If enabled, fetch or wait briefly for a detection summary bundle and return:
        {summary, image, image_url, image_web_path, notify_image_url, run_id}.

        ``door_entity_id`` names the door this notification is for; a run this door
        already sent is never sent again (see ``_consumed_run_usable``).
        """
        if not self._ai_enabled():
            return None

        t0 = time.time()
        bundle_key = self._ai_bundle_key()
        max_age_s = self._ai_max_bundle_age_s()
        # The event path's run when it was finalized without a bundle (OP1542).
        skipped_run_id = ""

        # Event-driven path: if we have (or later discover) a run_id, wait specifically for that run_id.
        if self._ai_use_events():
            attached_run_id = (preferred_run_id or "").strip()
            run_id = attached_run_id or self._get_latest_run_id(bundle_key)
            if run_id:
                self.log(
                    f"AI summary(event): start bundle_key={bundle_key} run_id={run_id} "
                    f"attached={bool(attached_run_id)} timeout_s={self._ai_wait_timeout_s():.0f}",
                    level="INFO",
                )
                bundle, should_wait = self._find_event_run_bundle(
                    bundle_key,
                    run_id,
                    window_start_epoch=window_start_epoch,
                    attached=bool(attached_run_id),
                    door_entity_id=door_entity_id,
                )
                if not bundle and should_wait and not attached_run_id:
                    # The latest run is only a guess (no run_started during this
                    # event) and is still processing. A run already published in this
                    # window is what the window search would send after the wait
                    # anyway; send it now rather than wait for a run that may be
                    # skipped (OP1542). An attached run is this event's own run, so it
                    # is still awaited; a skip of it ends the wait at once.
                    published = self._window_bundle(
                        bundle_key,
                        window_start_epoch,
                        window_end_epoch,
                        max_age_s=max_age_s,
                        door_entity_id=door_entity_id,
                    )
                    published_run_id = str((published or {}).get("run_id") or "")
                    # Only a run that was still capturing when this event began saw it.
                    if published_run_id and self._seen_until(published) >= float(window_start_epoch):
                        self.log(
                            f"AI summary(event): run_id={run_id} is still processing; using run_id={published_run_id} "
                            f"already published in this window",
                            level="INFO",
                        )
                        # Treat the passed-over run as if this notification had sent it:
                        # consumed when it publishes and recorded for this door, so no
                        # later event of this door gets its picture, and the other door
                        # reuses it only if it saw that door's event (review of PR #581).
                        self._record_run_sent(run_id, door_entity_id)
                        self._consume_on_publish(bundle_key, run_id)
                        bundle, run_id, should_wait = published, published_run_id, False
                if not bundle and should_wait:
                    timeout_s = self._ai_wait_timeout_s()
                    if timeout_s > 0:
                        self.log(
                            f"AI summary(event): waiting bundle_key={bundle_key} run_id={run_id} timeout_s={timeout_s:.0f}",
                            level="INFO",
                        )
                        # The run is still processing, so whatever publishes is this
                        # event's run even if a sibling door's notification consumes it first.
                        bundle = DETECTION_SUMMARY_STORE.wait_for_run_id(
                            bundle_key,
                            run_id,
                            timeout_s=timeout_s,
                            include_consumed=True,
                        )
                        if bundle and not self._consumed_run_usable(
                            bundle,
                            run_id,
                            window_start_epoch=window_start_epoch,
                            attached=bool(attached_run_id),
                            door_entity_id=door_entity_id,
                        ):
                            bundle = None
                        elif not bundle and self._run_skipped(bundle_key, run_id):
                            self.log(
                                f"AI summary(event): run_id={run_id} was finalized with no bundle after "
                                f"waited={time.time()-t0:.3f}s; ending the wait",
                                level="INFO",
                            )
                if bundle:
                    DETECTION_SUMMARY_STORE.mark_consumed(bundle_key, run_id)
                    self._record_run_sent(run_id, door_entity_id)
                    result = self._summary_from_bundle(bundle, run_id)
                    self.log(
                        f"AI summary(event): run_id={run_id} waited={time.time()-t0:.3f}s "
                        f"image={self._image_kind(result)}",
                        level="INFO",
                    )
                    return result
                if self._run_skipped(bundle_key, run_id):
                    skipped_run_id = run_id

        bundle = self._window_bundle(
            bundle_key,
            window_start_epoch,
            window_end_epoch,
            max_age_s=max_age_s,
            door_entity_id=door_entity_id,
        )

        if (
            not bundle
            and skipped_run_id
            and self._run_skipped(bundle_key, self._latest_run_id_raw(bundle_key) or skipped_run_id)
        ):
            # This event's run was skipped and the latest run_started (if any newer
            # one came) was skipped too, so nothing is processing and no bundle is
            # coming: send without waiting (OP1542).
            self.log(
                f"AI summary(window): run_id={skipped_run_id} was finalized with no bundle and no newer run "
                f"is processing; not waiting bundle_key={bundle_key}",
                level="INFO",
            )
        elif not bundle:
            timeout_s = self._ai_wait_timeout_s()
            if timeout_s > 0:
                self.log(
                    f"AI summary(window): waiting bundle_key={bundle_key} timeout_s={timeout_s:.0f} "
                    f"window=({window_start_epoch:.0f},{window_end_epoch:.0f})",
                    level="INFO",
                )
                # IMPORTANT:
                # The detection-summary bundle may be published *after* this door-event window_end_epoch
                # (e.g. door close notification fires before LLM/image processing finishes).
                # When we choose to wait, extend the eligible window to include bundles published
                # during the wait interval.
                wait_window_end = max(float(window_end_epoch), time.time()) + float(timeout_s)

                # If events are enabled, a run_started can arrive during this wait; switch to
                # waiting for that run_id. Each waiter compares against the run it saw when it
                # started waiting. (A shared Event cleared by one waiter could swallow the
                # other garage door's switch.)
                deadline = time.time() + float(timeout_s)
                slice_s = 2.0
                use_events = self._ai_use_events()
                baseline_run_id = self._latest_run_id_raw(bundle_key) if use_events else ""
                # Whether the run keeping this wait alive was still processing when it began.
                baseline_processing = bool(baseline_run_id) and not self._run_skipped(bundle_key, baseline_run_id)

                while time.time() < deadline and not bundle:
                    remaining = deadline - time.time()
                    this_wait = min(slice_s, max(0.0, remaining))
                    if this_wait <= 0:
                        break

                    bundle = DETECTION_SUMMARY_STORE.wait_for_bundle(
                        bundle_key,
                        window_start_epoch,
                        wait_window_end,
                        timeout_s=this_wait,
                        include_consumed=False,
                        max_age_s=max_age_s,
                    ) or self._consumed_window_bundle(
                        bundle_key,
                        window_start_epoch,
                        wait_window_end,
                        max_age_s=max_age_s,
                        door_entity_id=door_entity_id,
                    )
                    if bundle or not use_events:
                        continue

                    run_id = self._latest_run_id_raw(bundle_key)
                    if baseline_processing and run_id == baseline_run_id and self._run_skipped(bundle_key, run_id):
                        # The run this wait was for was finalized with no bundle, and
                        # no newer run started: nothing more can arrive (OP1542).
                        self.log(
                            f"AI summary(window): run_id={run_id} was finalized with no bundle after "
                            f"waited={time.time()-t0:.3f}s; ending the window wait",
                            level="INFO",
                        )
                        break
                    if run_id and run_id != baseline_run_id:
                        self.log(
                            f"AI summary(switch): run_started observed during window-wait; switching to run_id={run_id}",
                            level="INFO",
                        )
                        # This run started while this notification waited, so it
                        # belongs to this event even if a sibling door consumed it.
                        bundle = DETECTION_SUMMARY_STORE.wait_for_run_id(
                            bundle_key,
                            run_id,
                            timeout_s=max(0.0, deadline - time.time()),
                            include_consumed=True,
                        )
                        if bundle and not self._consumed_run_usable(
                            bundle,
                            run_id,
                            window_start_epoch=window_start_epoch,
                            attached=True,
                            door_entity_id=door_entity_id,
                        ):
                            bundle = None
                        break

        if not bundle:
            self.log(
                f"AI summary: none (bundle_key={bundle_key} window=({window_start_epoch:.0f},{window_end_epoch:.0f}) "
                f"max_age_s={max_age_s:.0f} waited={time.time()-t0:.3f}s)",
                level="DEBUG",
            )
            return None

        best = bundle.get("best") or {}
        run_id = str(bundle.get("run_id", ""))
        # Mark consumed so the next door event prefers a fresh bundle.
        if run_id:
            DETECTION_SUMMARY_STORE.mark_consumed(bundle_key, run_id)
            self._record_run_sent(run_id, door_entity_id)

        # Generated image only (notifications use the illustration).
        result = self._summary_from_bundle(bundle, run_id)
        self.log(
            f"AI summary: run_id={run_id} waited={time.time()-t0:.3f}s summary_len={len(str(best.get('summary') or ''))} "
            f"image={self._image_kind(result)}",
            level="INFO",
        )
        return result

    def _send_notifications_with_optional_ai_async(
        self,
        title: str,
        message: str,
        *,
        window_start_epoch: float,
        window_end_epoch: float,
        preferred_run_id: Optional[str] = None,
        door_entity_id: Optional[str] = None,
    ) -> None:
        """
        Avoid blocking AppDaemon callback threads while waiting for DetectionSummary bundles.
        Fetch/wait in a background thread, then schedule the actual HA notify calls back
        on the AppDaemon thread via run_in(..., 0).
        """

        if not self._ai_enabled():
            self._send_notifications(title, message)
            return

        self.log(
            f"AI notify: background fetch start window=({window_start_epoch:.0f},{window_end_epoch:.0f}) "
            f"bundle_key={self._ai_bundle_key()} use_events={self._ai_use_events()} timeout_s={self._ai_wait_timeout_s():.0f} "
            f"preferred_run_id={(preferred_run_id or '')!r}",
            level="INFO",
        )

        def _worker():
            ai = self._get_detection_summary(
                window_start_epoch,
                window_end_epoch,
                preferred_run_id=preferred_run_id,
                door_entity_id=door_entity_id,
            )

            # Prefer generated image when available, otherwise best image.
            image = ""
            run_id = ""
            if ai:
                image = (ai.get("image") or "").strip()
                run_id = str(ai.get("run_id") or "").strip()
            final_title = title
            final_message = message
            final_image = image
            if ai:
                final_message = self._append_ai_summary(message, ai.get("summary"))

            # Schedule notify back on AD thread.
            self.run_in(
                self._send_notifications_async_callback,
                0,
                title=final_title,
                message=final_message,
                image=final_image,
                run_id=run_id,
            )

        t = threading.Thread(target=_worker, name=f"door_notify_{self._ai_bundle_key()}_ai")
        t.daemon = True
        t.start()

    def _send_notifications_async_callback(self, kwargs):
        title = kwargs.get("title") or ""
        message = kwargs.get("message") or ""
        image = (kwargs.get("image") or "").strip()
        run_id = (kwargs.get("run_id") or "").strip()
        self._send_notifications(title, message, image_web_path=image if image else None, run_id=run_id if run_id else None)
