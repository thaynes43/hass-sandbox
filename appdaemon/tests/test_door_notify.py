"""
Unit tests for door_notify (DoorNotify) including DetectionSummaryStore integration.

Covers both cover entity behavior (open/closed states, backward-compat with former
garage_door_notify) and binary_sensor behavior (on/off states, bulkhead config).

These tests run without AppDaemon; we mock hassapi and stub the store and thread behavior.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Optional
from unittest.mock import MagicMock, patch

import pytest


# Mock hassapi before importing door_notify (tests run without AppDaemon)
class _MockHass:
    def __init__(self, ad, config):
        pass


mock_hass = MagicMock()
mock_hass.Hass = _MockHass
sys.modules["hassapi"] = mock_hass

# Ensure AppDaemon apps dir is importable (WSL/CI safe).
_APPS_DIR = Path(__file__).resolve().parents[1] / "apps"
if str(_APPS_DIR) not in sys.path:
    sys.path.insert(0, str(_APPS_DIR))

from door_notify.door_notify import DoorNotify  # noqa: E402


class _FakeStore:
    def __init__(self, *, bundle=None, wait_bundle=None):
        self._bundle = bundle
        self._wait_bundle = wait_bundle
        self.calls = []

    def get_best_bundle(self, *args, **kwargs):
        self.calls.append(("get_best_bundle", args, kwargs))
        return self._bundle

    def wait_for_bundle(self, *args, **kwargs):
        self.calls.append(("wait_for_bundle", args, kwargs))
        return self._wait_bundle

    def mark_consumed(self, *args, **kwargs):
        self.calls.append(("mark_consumed", args, kwargs))
        return True

    def get_bundle_by_run_id(self, *args, **kwargs):
        self.calls.append(("get_bundle_by_run_id", args, kwargs))
        return None

    def wait_for_run_id(self, *args, **kwargs):
        self.calls.append(("wait_for_run_id", args, kwargs))
        return self._wait_bundle


class _ImmediateThread:
    def __init__(self, *, target, name=None):
        self._target = target
        self.name = name
        self.daemon = True

    def start(self):
        self._target()


def _make_app(args: dict, *, friendly_name: str = "Garage Door") -> DoorNotify:
    """Create a DoorNotify instance with mocked AppDaemon methods.

    Sets _open_state, _closed_state, and _intermediate_state_map from args
    (matching the logic in initialize()) so tests can call methods directly
    without invoking initialize().
    """
    ad = MagicMock()
    config = MagicMock()
    app = DoorNotify(ad, config)
    app.args = args
    app.log = MagicMock()
    app.listen_state = MagicMock()
    app.run_in = MagicMock(return_value="handle-1")
    app.cancel_timer = MagicMock()
    app.call_service = MagicMock()
    app.get_state = MagicMock(return_value=friendly_name)
    app.list_namespaces = MagicMock(return_value=["default"])
    app._pending = {}
    # Mirror initialize() state-mapping logic so methods work without calling initialize().
    app._open_state = str(args.get("door_open_state", DoorNotify.DEFAULTS["door_open_state"]))
    app._closed_state = str(args.get("door_closed_state", DoorNotify.DEFAULTS["door_closed_state"]))
    if app._open_state == "open" and app._closed_state == "closed":
        app._intermediate_state_map = {"opening": "closed", "closing": "open"}
    else:
        app._intermediate_state_map = args.get("intermediate_state_map", {})
    return app


# ---------------------------------------------------------------------------
# Cover entity tests (backward-compatible with former garage_door_notify)
# ---------------------------------------------------------------------------

class TestDoorNotifyCovers:
    """Tests for cover-entity-based notifications (garage config, open/closed states)."""

    def _make_app(self, args: dict) -> DoorNotify:
        return _make_app(args)

    def test_should_notify_filters(self):
        app = self._make_app({})
        assert app._should_notify("closed", "open") is True
        assert app._should_notify("open", "open") is False
        assert app._should_notify("unknown", "open") is False
        assert app._should_notify(None, "open") is False

    def test_from_state_display_opening_closing(self):
        app = self._make_app({})
        assert app._from_state_display("opening") == "closed"
        assert app._from_state_display("closing") == "open"

    def test_from_state_display_passthrough(self):
        app = self._make_app({})
        assert app._from_state_display("open") == "open"
        assert app._from_state_display("closed") == "closed"
        assert app._from_state_display(None) == "unknown"

    def test_door_name_uses_config_override(self):
        app = self._make_app({"door_names": {"cover.ratgdov25i_4a0325_door": "Tesla Garage"}})
        assert app._door_name("cover.ratgdov25i_4a0325_door") == "Tesla Garage"
        # Falls back to friendly_name for unmapped entities
        assert app._door_name("cover.other_door") == "Garage Door"  # mock returns friendly_name

    def test_state_label_cover(self):
        app = self._make_app({})
        assert app._state_label("open") == "open"
        assert app._state_label("closed") == "closed"
        assert app._state_label("opening") == "opening"

    def test_build_notification_open(self):
        app = self._make_app({})
        title, message = app._build_notification("Garage Door", "open", "closed")
        assert title == "Garage Door Opened"
        assert "is now open" in message
        assert "was closed" in message

    def test_build_notification_closed(self):
        app = self._make_app({})
        title, message = app._build_notification("Garage Door", "closed", "open")
        assert title == "Garage Door Closed"
        assert "is now closed" in message
        assert "was open" in message

    def test_send_notifications_calls_services(self):
        app = self._make_app({"notify_services": ["notify.test_service"]})
        app._send_notifications("Title", "Message")
        app.call_service.assert_called_once_with(
            "notify/test_service",
            title="Title",
            message="Message",
            data={"url": "/detection-summary/garage", "clickAction": "/detection-summary/garage"},
        )

    def test_send_notifications_includes_image_when_provided(self):
        app = self._make_app({"notify_services": ["notify.test_service"]})
        app._send_notifications("Title", "Message", image_web_path="/api/camera_proxy/camera.best")
        app.call_service.assert_called_once_with(
            "notify/test_service",
            title="Title",
            message="Message",
            data={
                "image": "/api/camera_proxy/camera.best",
                "url": "/detection-summary/garage",
                "clickAction": "/detection-summary/garage",
            },
        )

    def test_send_notifications_includes_action_when_run_id_provided(self):
        app = self._make_app({"notify_services": ["notify.test_service"]})
        app._send_notifications("Title", "Message", run_id="run-123")
        app.call_service.assert_called_once_with(
            "notify/test_service",
            title="Title",
            message="Message",
            data={
                "url": "/detection-summary/garage",
                "clickAction": "/detection-summary/garage",
            },
        )

    def test_send_notifications_multiple(self):
        app = self._make_app({"notify_services": ["notify.svc1", "notify.svc2"]})
        app._send_notifications("T", "M")
        assert app.call_service.call_count == 2
        calls = [c[0][0] for c in app.call_service.call_args_list]
        assert "notify/svc1" in calls
        assert "notify/svc2" in calls

    def test_format_duration(self):
        app = self._make_app({})
        assert app._format_duration(0) == "0 minutes and 0 seconds"
        assert app._format_duration(45) == "0 minutes and 45 seconds"
        assert app._format_duration(60) == "1 minute and 0 seconds"
        assert app._format_duration(65) == "1 minute and 5 seconds"
        assert app._format_duration(125) == "2 minutes and 5 seconds"
        assert app._format_duration(1) == "0 minutes and 1 second"

    def test_build_consolidated_notification_was_open(self):
        app = self._make_app({})
        title, message = app._build_consolidated_notification("Tesla Garage", was_open=True, duration_secs=125)
        assert title == "Tesla Garage Opened & Closed"
        assert "was open for 2 minutes and 5 seconds" in message

    def test_build_consolidated_notification_was_closed(self):
        app = self._make_app({})
        title, message = app._build_consolidated_notification("Tesla Garage", was_open=False, duration_secs=45)
        assert title == "Tesla Garage Closed & Opened"
        assert "was closed for 0 minutes and 45 seconds" in message

    def test_delay_expires_sends_single_notification_when_ai_disabled(self):
        app = self._make_app({"notify_services": ["notify.test"], "ai_enabled": False})
        app._pending = {}
        app.run_in = MagicMock(return_value="handle_123")

        with patch("door_notify.door_notify.time.time", side_effect=[1000.0, 1000.0]):
            app._on_door_state("cover.door", None, "closed", "open", {})

        # Simulate delay expiry: call the callback (AppDaemon passes kwargs dict)
        cb = app.run_in.call_args[0][0]
        kw = app.run_in.call_args[1]
        cb(kw)

        app.call_service.assert_called_once()
        _, call_kwargs = app.call_service.call_args
        assert "Garage Door Opened" in call_kwargs["title"]
        assert "is now open" in call_kwargs["message"]

    def test_get_detection_summary_waits_then_consumes(self, monkeypatch):
        bundle = {
            "run_id": "r1",
            "best": {"summary": "Person in garage.", "image_url": "/api/camera_proxy/camera.best", "image_web_path": ""},
            "generated_image": {"image_url": "/api/camera_proxy/camera.gen"},
        }
        store = _FakeStore(bundle=None, wait_bundle=bundle)
        monkeypatch.setattr(sys.modules["door_notify.door_notify"], "DETECTION_SUMMARY_STORE", store)

        app = self._make_app(
            {"ai_enabled": True, "ai_bundle_key": "garage", "ai_wait_timeout_s": 5, "ai_max_bundle_age_s": 120}
        )
        got = app._get_detection_summary(10, 20)
        assert got is not None
        assert got["image"] == "/api/camera_proxy/camera.gen"
        # Wait call should extend the eligible window end by timeout_s
        wait_calls = [c for c in store.calls if c[0] == "wait_for_bundle"]
        assert wait_calls, "expected wait_for_bundle to be called"
        _, args, kwargs = wait_calls[0]
        # args: (bundle_key, window_start_epoch, window_end_epoch, timeout_s=...)
        assert args[1] == 10
        assert args[2] >= 25  # 20 + 5s extension at minimum
        assert any(c[0] == "mark_consumed" for c in store.calls)

    def test_pending_adopts_run_started_for_consolidation_window(self, monkeypatch):
        app = self._make_app(
            {
                "ai_enabled": True,
                "ai_bundle_key": "garage",
                "ai_use_detection_summary_events": True,
                "ai_window_pad_s": 5,
                "consolidation_delay": 300,
            }
        )
        # Create a pending door event
        app._pending["cover.door"] = {
            "state": "open",
            "timestamp": 100.0,
            "handle": "h",
            "door_name": "Garage Door",
            "from_display": "closed",
            "ai_run_id": None,
            "ai_run_started_ts": None,
        }
        monkeypatch.setattr(sys.modules["door_notify.door_notify"].time, "time", lambda: 120.0)

        # Simulate run_started arriving during consolidation window
        app._on_detection_summary_run_started(
            "detection_summary/run_started",
            {"bundle_key": "garage", "run_id": "r123", "started_ts": 115.0},
            {},
        )
        assert app._pending["cover.door"]["ai_run_id"] == "r123"

    def test_get_detection_summary_event_driven_waits_by_run_id(self, monkeypatch):
        bundle = {
            "run_id": "r99",
            "best": {"summary": "Person in garage.", "image_url": "/api/camera_proxy/camera.best", "image_web_path": ""},
            "generated_image": {"image_url": "/api/camera_proxy/camera.gen"},
        }
        store = _FakeStore(bundle=None, wait_bundle=bundle)
        monkeypatch.setattr(sys.modules["door_notify.door_notify"], "DETECTION_SUMMARY_STORE", store)

        app = self._make_app(
            {
                "ai_enabled": True,
                "ai_bundle_key": "garage",
                "ai_wait_timeout_s": 5,
                "ai_max_bundle_age_s": 120,
                "ai_use_detection_summary_events": True,
                "ai_run_started_lookback_s": 900,
            }
        )
        # Simulate that we observed a recent run_started event.
        app._latest_run_started = {"garage": {"run_id": "r99", "started_ts": 105.0}}
        monkeypatch.setattr(sys.modules["door_notify.door_notify"].time, "time", lambda: 110.0)

        got = app._get_detection_summary(10, 20)
        assert got is not None
        assert got["run_id"] == "r99"
        assert got["image"] == "/api/camera_proxy/camera.gen"
        assert any(c[0] == "wait_for_run_id" for c in store.calls)
        assert not any(c[0] == "wait_for_bundle" for c in store.calls)

    def test_on_delay_expired_schedules_async_send_with_ai(self, monkeypatch):
        # Force thread to run inline for determinism
        monkeypatch.setattr(sys.modules["door_notify.door_notify"].threading, "Thread", _ImmediateThread)

        bundle = {
            "run_id": "r2",
            "best": {"summary": "1 person standing center.", "image_url": "/api/camera_proxy/camera.best", "image_web_path": ""},
            "generated_image": {"image_url": "/api/camera_proxy/camera.gen"},
        }
        store = _FakeStore(bundle=bundle)
        monkeypatch.setattr(sys.modules["door_notify.door_notify"], "DETECTION_SUMMARY_STORE", store)

        app = self._make_app(
            {
                "ai_enabled": True,
                "ai_bundle_key": "garage",
                "ai_wait_timeout_s": 0,
                "ai_max_bundle_age_s": 120,
                "ai_window_pad_s": 0,
            }
        )
        app._send_notifications = MagicMock()

        entity_id = "cover.ratgdov25i_x_door"
        app._pending[entity_id] = {
            "events": [{"state": "open", "timestamp": 100.0}],
            "state": "open",
            "timestamp": 100.0,
            "handle": "handle-1",
            "door_name": "Garage Door",
            "from_display": "closed",
        }

        # run_in should call the callback immediately when delay==0
        def run_in_side_effect(cb, delay, **kw):
            assert delay == 0
            cb(kw)
            return "h"

        app.run_in.side_effect = run_in_side_effect
        monkeypatch.setattr(sys.modules["door_notify.door_notify"].time, "time", lambda: 110.0)

        app._on_delay_expired({"entity_id": entity_id})
        assert app._send_notifications.call_count == 1
        _, kwargs = app._send_notifications.call_args
        assert kwargs["image_web_path"] == "/api/camera_proxy/camera.gen"

    def test_consolidated_transition_cancels_timer_and_reschedules(self, monkeypatch):
        """Second transition within the window cancels old timer and restarts it; notification
        fires only when the rescheduled timer expires — not immediately on the second event."""
        monkeypatch.setattr(sys.modules["door_notify.door_notify"].threading, "Thread", _ImmediateThread)
        store = _FakeStore(bundle=None)
        monkeypatch.setattr(sys.modules["door_notify.door_notify"], "DETECTION_SUMMARY_STORE", store)

        app = self._make_app({"ai_enabled": False, "consolidation_delay": 300})
        app._send_notifications = MagicMock()

        entity_id = "cover.ratgdov25i_x_door"
        t = SimpleNamespace(now=1000.0)
        monkeypatch.setattr(sys.modules["door_notify.door_notify"].time, "time", lambda: t.now)

        # Capture run_in callbacks so we can trigger them manually.
        handle_holder: list = []

        def run_in_capture(cb, delay, **kw):
            handle_holder.append((cb, kw))
            return f"handle-{len(handle_holder)}"

        app.run_in = MagicMock(side_effect=run_in_capture)

        # First transition: open.
        app._on_door_state(entity_id, "state", "closed", "open", {})
        assert entity_id in app._pending
        assert len(app._pending[entity_id]["events"]) == 1

        # Second transition: close — should cancel old timer and restart, NOT send immediately.
        t.now = 1010.0
        app._on_door_state(entity_id, "state", "open", "closed", {})

        app.cancel_timer.assert_called_once()
        assert app._send_notifications.call_count == 0  # not sent yet
        assert len(app._pending[entity_id]["events"]) == 2

        # Trigger the rescheduled timer — now the consolidated notification fires.
        t.now = 1310.0
        last_cb, last_kw = handle_holder[-1]
        last_cb(last_kw)

        assert app._send_notifications.call_count == 1
        call_positional, _ = app._send_notifications.call_args
        assert "Opened & Closed" in call_positional[0]  # title

    def test_multiple_open_close_cycles_produce_single_notification(self, monkeypatch):
        """Open→close→open→close within consolidation window: exactly one notification sent."""
        monkeypatch.setattr(sys.modules["door_notify.door_notify"].threading, "Thread", _ImmediateThread)
        store = _FakeStore(bundle=None)
        monkeypatch.setattr(sys.modules["door_notify.door_notify"], "DETECTION_SUMMARY_STORE", store)

        app = self._make_app({"ai_enabled": False, "consolidation_delay": 300})
        app._send_notifications = MagicMock()

        entity_id = "cover.ratgdov25i_x_door"
        t = SimpleNamespace(now=1000.0)
        monkeypatch.setattr(sys.modules["door_notify.door_notify"].time, "time", lambda: t.now)

        handle_holder: list = []

        def run_in_capture(cb, delay, **kw):
            handle_holder.append((cb, kw))
            return f"handle-{len(handle_holder)}"

        app.run_in = MagicMock(side_effect=run_in_capture)

        # Four state changes: open → close → open → close
        transitions = [
            ("closed", "open", 1000.0),
            ("open", "closed", 1010.0),
            ("closed", "open", 1020.0),
            ("open", "closed", 1030.0),
        ]
        for old, new, ts in transitions:
            t.now = ts
            app._on_door_state(entity_id, "state", old, new, {})

        # Only one notification should exist; notification not sent yet.
        assert app._send_notifications.call_count == 0
        assert len(app._pending[entity_id]["events"]) == 4
        # cancel_timer called 3 times (once per follow-up event)
        assert app.cancel_timer.call_count == 3

        # Trigger the final timer → single aggregated notification.
        t.now = 1330.0
        last_cb, last_kw = handle_holder[-1]
        last_cb(last_kw)

        assert app._send_notifications.call_count == 1
        call_positional, _ = app._send_notifications.call_args
        # Multi-event title and message
        assert "Multiple Events" in call_positional[0]
        assert "twice" in call_positional[1]

    def test_build_multi_event_notification_symmetric_cycles(self):
        """2 opens + 2 closes → 'opened and closed twice'."""
        app = self._make_app({})
        events = [
            {"state": "open",   "timestamp": 1000.0},
            {"state": "closed", "timestamp": 1010.0},
            {"state": "open",   "timestamp": 1020.0},
            {"state": "closed", "timestamp": 1030.0},
        ]
        title, message = app._build_multi_event_notification("Garage Door", events, activity_secs=30.0)
        assert title == "Garage Door Multiple Events"
        assert "opened and closed twice" in message

    def test_build_multi_event_notification_ends_open(self):
        """2 opens + 1 close → 'opened and closed, then left open'."""
        app = self._make_app({})
        events = [
            {"state": "open",   "timestamp": 1000.0},
            {"state": "closed", "timestamp": 1010.0},
            {"state": "open",   "timestamp": 1020.0},
        ]
        title, message = app._build_multi_event_notification("Garage Door", events, activity_secs=20.0)
        assert title == "Garage Door Multiple Events"
        assert "left open" in message

    def test_build_multi_event_notification_time_phrases(self):
        """Time phrases reflect the activity duration correctly."""
        app = self._make_app({})
        events = [{"state": "open", "timestamp": 0.0}, {"state": "closed", "timestamp": 10.0}, {"state": "open", "timestamp": 20.0}]
        # < 60s → "a short time"
        _, msg = app._build_multi_event_notification("Door", events, activity_secs=20.0)
        assert "a short time" in msg
        # 60–119s → "the last minute"
        _, msg = app._build_multi_event_notification("Door", events, activity_secs=90.0)
        assert "the last minute" in msg
        # >= 120s → "the last N minutes"
        _, msg = app._build_multi_event_notification("Door", events, activity_secs=180.0)
        assert "the last 3 minutes" in msg

    def test_build_notification_from_events_delegates_correctly(self):
        """_build_notification_from_events dispatches based on event count."""
        app = self._make_app({})
        # 1 event → single notification
        title, _ = app._build_notification_from_events(
            "Garage Door", [{"state": "open", "timestamp": 0.0}], "closed"
        )
        assert title == "Garage Door Opened"

        # 2 events → consolidated notification
        title, _ = app._build_notification_from_events(
            "Garage Door",
            [{"state": "open", "timestamp": 0.0}, {"state": "closed", "timestamp": 10.0}],
            "closed",
        )
        assert title == "Garage Door Opened & Closed"

        # 3+ events → multi-event notification
        title, _ = app._build_notification_from_events(
            "Garage Door",
            [
                {"state": "open", "timestamp": 0.0},
                {"state": "closed", "timestamp": 10.0},
                {"state": "open", "timestamp": 20.0},
            ],
            "closed",
        )
        assert title == "Garage Door Multiple Events"


# ---------------------------------------------------------------------------
# Binary sensor tests (bulkhead config, on/off states)
# ---------------------------------------------------------------------------

class TestDoorNotifyBinarySensor:
    """Tests for binary_sensor-based door notifications (bulkhead config, on/off states)."""

    def _make_app(self, args: dict) -> DoorNotify:
        full_args = {
            "door_open_state": "on",
            "door_closed_state": "off",
            "notify_services": ["notify.test_service"],
            "notification_url": "/detection-summary/bulkhead",
            **args,
        }
        return _make_app(full_args, friendly_name="Bulkhead Door")

    def test_binary_sensor_open_transition_schedules_pending(self):
        """binary_sensor 'off' -> 'on' (door opened) schedules pending notification."""
        app = self._make_app({"ai_enabled": False})
        app._on_door_state("binary_sensor.usl_entry_contact", None, "off", "on", {})
        assert "binary_sensor.usl_entry_contact" in app._pending
        assert app._pending["binary_sensor.usl_entry_contact"]["state"] == "on"

    def test_binary_sensor_close_transition_schedules_pending(self):
        """binary_sensor 'on' -> 'off' (door closed) schedules pending notification."""
        app = self._make_app({"ai_enabled": False})
        app._on_door_state("binary_sensor.usl_entry_contact", None, "on", "off", {})
        assert "binary_sensor.usl_entry_contact" in app._pending
        assert app._pending["binary_sensor.usl_entry_contact"]["state"] == "off"

    def test_binary_sensor_no_intermediate_states(self):
        """binary_sensor has no intermediate states -- passthrough only."""
        app = self._make_app({})
        assert app._from_state_display("on") == "on"
        assert app._from_state_display("off") == "off"
        assert app._from_state_display(None) == "unknown"
        # Verify "opening"/"closing" are NOT mapped (unlike cover entities)
        assert app._from_state_display("opening") == "opening"
        assert app._from_state_display("closing") == "closing"

    def test_binary_sensor_state_label(self):
        """State labels map on/off to open/closed for human-readable messages."""
        app = self._make_app({})
        assert app._state_label("on") == "open"
        assert app._state_label("off") == "closed"
        assert app._state_label("something_else") == "something_else"

    def test_binary_sensor_door_name_override(self):
        """door_names config overrides HA friendly_name for ugly entity names."""
        app = self._make_app({
            "door_names": {
                "binary_sensor.shed_door_open_closed_sensor_window_door_is_open": "Shed Door",
            },
        })
        assert app._door_name("binary_sensor.shed_door_open_closed_sensor_window_door_is_open") == "Shed Door"
        # Unmapped entity falls back to friendly_name
        assert app._door_name("binary_sensor.usl_entry_contact") == "Bulkhead Door"

    def test_binary_sensor_build_notification_open(self):
        """'on' state maps to Opened action with human-readable labels."""
        app = self._make_app({})
        title, message = app._build_notification("Bulkhead Door", "on", "off")
        assert title == "Bulkhead Door Opened"
        assert "is now open" in message
        assert "was closed" in message

    def test_binary_sensor_build_notification_closed(self):
        """'off' state maps to Closed action with human-readable labels."""
        app = self._make_app({})
        title, message = app._build_notification("Bulkhead Door", "off", "on")
        assert title == "Bulkhead Door Closed"
        assert "is now closed" in message
        assert "was open" in message

    def test_binary_sensor_should_notify_filters(self):
        """Standard unknown/unavailable/same-state filtering applies."""
        app = self._make_app({})
        assert app._should_notify("off", "on") is True
        assert app._should_notify("on", "off") is True
        assert app._should_notify("on", "on") is False
        assert app._should_notify("unknown", "on") is False
        assert app._should_notify(None, "on") is False

    def test_binary_sensor_notification_url_in_data(self):
        """Notification uses bulkhead-specific URL."""
        app = self._make_app({"ai_enabled": False})
        app._send_notifications("Bulkhead Door Opened", "Bulkhead Door is now open (was closed).")
        app.call_service.assert_called_once_with(
            "notify/test_service",
            title="Bulkhead Door Opened",
            message="Bulkhead Door is now open (was closed).",
            data={
                "url": "/detection-summary/bulkhead",
                "clickAction": "/detection-summary/bulkhead",
            },
        )

    def test_binary_sensor_delay_expires_sends_notification(self, monkeypatch):
        """After consolidation delay, single open notification sent."""
        app = self._make_app({"ai_enabled": False})
        app._pending = {}
        app.run_in = MagicMock(return_value="handle_123")

        with patch("door_notify.door_notify.time.time", side_effect=[1000.0, 1000.0]):
            app._on_door_state("binary_sensor.usl_entry_contact", None, "off", "on", {})

        cb = app.run_in.call_args[0][0]
        kw = app.run_in.call_args[1]
        cb(kw)

        app.call_service.assert_called_once()
        _, call_kwargs = app.call_service.call_args
        assert "Bulkhead Door Opened" in call_kwargs["title"]
        assert "is now open" in call_kwargs["message"]

    def test_binary_sensor_consolidation_rapid_open_close(self, monkeypatch):
        """Rapid on->off: second event cancels old timer and restarts it; consolidated
        notification fires only when the rescheduled timer expires."""
        monkeypatch.setattr(sys.modules["door_notify.door_notify"].threading, "Thread", _ImmediateThread)
        store = _FakeStore(bundle=None)
        monkeypatch.setattr(sys.modules["door_notify.door_notify"], "DETECTION_SUMMARY_STORE", store)

        app = self._make_app({"ai_enabled": False, "consolidation_delay": 300})
        app._send_notifications = MagicMock()

        entity_id = "binary_sensor.usl_entry_contact"
        t = SimpleNamespace(now=1000.0)
        monkeypatch.setattr(sys.modules["door_notify.door_notify"].time, "time", lambda: t.now)

        handle_holder: list = []

        def run_in_capture(cb, delay, **kw):
            handle_holder.append((cb, kw))
            return f"handle-{len(handle_holder)}"

        app.run_in = MagicMock(side_effect=run_in_capture)

        # First: off -> on (door opened)
        app._on_door_state(entity_id, "state", "off", "on", {})
        assert entity_id in app._pending
        assert app._pending[entity_id]["state"] == "on"
        assert len(app._pending[entity_id]["events"]) == 1

        # Second: on -> off (door closed) within consolidation window — timer restarts, no immediate send.
        t.now = 1010.0
        app._on_door_state(entity_id, "state", "on", "off", {})

        app.cancel_timer.assert_called_once()
        assert app._send_notifications.call_count == 0  # not sent yet
        assert len(app._pending[entity_id]["events"]) == 2

        # Trigger the rescheduled timer.
        t.now = 1310.0
        last_cb, last_kw = handle_holder[-1]
        last_cb(last_kw)

        assert app._send_notifications.call_count == 1
        call_positional, _ = app._send_notifications.call_args
        assert "Opened & Closed" in call_positional[0]  # title

    def test_binary_sensor_consolidated_was_open_message(self, monkeypatch):
        """Consolidated notification correctly describes 'was open'."""
        app = self._make_app({})
        title, message = app._build_consolidated_notification("Bulkhead Door", was_open=True, duration_secs=30)
        assert title == "Bulkhead Door Opened & Closed"
        assert "was open for" in message

    def test_binary_sensor_ai_enrichment(self, monkeypatch):
        """AI enrichment attaches generated image when bundle available for bulkhead."""
        monkeypatch.setattr(sys.modules["door_notify.door_notify"].threading, "Thread", _ImmediateThread)

        bundle = {
            "run_id": "r-bulkhead-1",
            "best": {"summary": "Person at bulkhead.", "image_url": "", "image_web_path": ""},
            "generated_image": {"image_url": "/api/camera_proxy/camera.bulkhead_gen"},
        }
        store = _FakeStore(bundle=bundle)
        monkeypatch.setattr(sys.modules["door_notify.door_notify"], "DETECTION_SUMMARY_STORE", store)

        app = self._make_app(
            {
                "ai_enabled": True,
                "ai_bundle_key": "bulkhead",
                "ai_wait_timeout_s": 0,
                "ai_max_bundle_age_s": 120,
                "ai_window_pad_s": 0,
            }
        )
        app._send_notifications = MagicMock()

        entity_id = "binary_sensor.usl_entry_contact"
        app._pending[entity_id] = {
            "events": [{"state": "on", "timestamp": 100.0}],
            "state": "on",
            "timestamp": 100.0,
            "handle": "handle-1",
            "door_name": "Bulkhead Door",
            "from_display": "off",
        }

        def run_in_side_effect(cb, delay, **kw):
            assert delay == 0
            cb(kw)
            return "h"

        app.run_in.side_effect = run_in_side_effect
        monkeypatch.setattr(sys.modules["door_notify.door_notify"].time, "time", lambda: 110.0)

        app._on_delay_expired({"entity_id": entity_id})

        assert app._send_notifications.call_count == 1
        _, kwargs = app._send_notifications.call_args
        assert kwargs["image_web_path"] == "/api/camera_proxy/camera.bulkhead_gen"

    def test_binary_sensor_run_started_adopted_for_pending(self, monkeypatch):
        """run_started event during consolidation window is attached to pending."""
        app = self._make_app(
            {
                "ai_enabled": True,
                "ai_bundle_key": "bulkhead",
                "ai_use_detection_summary_events": True,
                "ai_window_pad_s": 5,
                "consolidation_delay": 300,
            }
        )
        app._pending["binary_sensor.usl_entry_contact"] = {
            "state": "on",
            "timestamp": 100.0,
            "handle": "h",
            "door_name": "Bulkhead Door",
            "from_display": "off",
            "ai_run_id": None,
            "ai_run_started_ts": None,
        }
        monkeypatch.setattr(sys.modules["door_notify.door_notify"].time, "time", lambda: 120.0)

        app._on_detection_summary_run_started(
            "detection_summary/run_started",
            {"bundle_key": "bulkhead", "run_id": "r-bh-99", "started_ts": 115.0},
            {},
        )
        assert app._pending["binary_sensor.usl_entry_contact"]["ai_run_id"] == "r-bh-99"


# ---------------------------------------------------------------------------
# OP1249: notifications arrive before thumbnails
# ---------------------------------------------------------------------------

from detection_summary_store import DetectionSummaryStore, StoreConfig  # noqa: E402

_GARAGE_AI_ARGS = {
    "ai_enabled": True,
    "ai_bundle_key": "garage",
    "ai_use_detection_summary_events": True,
    "ai_wait_timeout_s": 180,
    "ai_max_bundle_age_s": 900,
    "ai_window_pad_s": 5,
    "ai_run_started_lookback_s": 900,
    "consolidation_delay": 300,
}

_RUN_URL = "/media/local/detection-summary/garage/{run_id}.png"
_PROXY_URL = "/api/camera_proxy/camera.garage_detection_summary_generated"


def _garage_bundle(
    run_id: str,
    created_at: float,
    *,
    notify_url: bool = True,
    capture_ended: Optional[float] = None,
) -> dict:
    """A garage bundle; by default its capture ended 60 s before it was published."""
    generated = {"image_url": _PROXY_URL}
    if notify_url:
        generated["notify_image_url"] = _RUN_URL.format(run_id=run_id)
    return {
        "run_id": run_id,
        "created_at_epoch": created_at,
        "capture_ended_epoch": created_at - 60.0 if capture_ended is None else capture_ended,
        "best": {"summary": "One person by the car.", "score": 9.0},
        "run_narrative": {"run_summary": "One person walked to the car."},
        "generated_image": generated,
    }


def _real_store(tmp_path, monkeypatch, *, forbid_waits: bool = True) -> DetectionSummaryStore:
    """A real store on disk; by default any wait fails the test (no 180 s stalls)."""
    store = DetectionSummaryStore(StoreConfig(state_path=tmp_path / "store.json"))
    if forbid_waits:
        def _no_wait(*a, **kw):
            raise AssertionError(f"unexpected wait: args={a} kwargs={kw}")

        monkeypatch.setattr(store, "wait_for_run_id", _no_wait)
        monkeypatch.setattr(store, "wait_for_bundle", _no_wait)
    monkeypatch.setattr(sys.modules["door_notify.door_notify"], "DETECTION_SUMMARY_STORE", store)
    return store


class TestRunStartedBundleFilter:
    """Defect A: a run started for another bundle must not be adopted."""

    def _pending_garage(self, app):
        app._pending["cover.wagoneer"] = {
            "state": "open",
            "timestamp": 100.0,
            "handle": "h",
            "door_name": "Wagoneer Garage Door",
            "from_display": "closed",
            "ai_run_id": None,
            "ai_run_started_ts": None,
        }

    def test_other_bundle_run_is_not_attached(self, monkeypatch):
        app = _make_app(dict(_GARAGE_AI_ARGS))
        self._pending_garage(app)
        monkeypatch.setattr(sys.modules["door_notify.door_notify"].time, "time", lambda: 120.0)

        app._on_detection_summary_run_started(
            "detection_summary/run_started",
            {"bundle_key": "front_door", "run_id": "93cd547a", "started_ts": 115.0},
            {},
        )

        assert app._pending["cover.wagoneer"]["ai_run_id"] is None
        assert "front_door" not in getattr(app, "_latest_run_started", {})
        assert app._get_latest_run_id("front_door") is None
        # A window-path waiter must not switch to it either.
        assert app._latest_run_id_raw("garage") == ""

    def test_own_bundle_run_is_still_attached_after_a_foreign_one(self, monkeypatch):
        app = _make_app(dict(_GARAGE_AI_ARGS))
        self._pending_garage(app)
        monkeypatch.setattr(sys.modules["door_notify.door_notify"].time, "time", lambda: 120.0)

        app._on_detection_summary_run_started(
            "detection_summary/run_started",
            {"bundle_key": "front_door", "run_id": "foreign", "started_ts": 110.0},
            {},
        )
        app._on_detection_summary_run_started(
            "detection_summary/run_started",
            {"bundle_key": "garage", "run_id": "mine", "started_ts": 115.0},
            {},
        )

        assert app._pending["cover.wagoneer"]["ai_run_id"] == "mine"
        assert app._get_latest_run_id("garage") == "mine"


class TestConsumedRunForThisEvent:
    """Defect B: a summary another notification already consumed for this event is found."""

    def test_sibling_door_consumed_the_attached_run(self, tmp_path, monkeypatch):
        """The garage has two doors on one camera bundle; both notifications get the image."""
        store = _real_store(tmp_path, monkeypatch)
        now = time.time()
        window_start = now - 360.0
        store.publish_bundle("garage", _garage_bundle("fa0bdd36", now - 120.0))

        app = _make_app(dict(_GARAGE_AI_ARGS))
        tesla = app._get_detection_summary(
            window_start, now, preferred_run_id="fa0bdd36", door_entity_id="cover.tesla"
        )
        wagoneer = app._get_detection_summary(
            window_start + 40.0, now, preferred_run_id="fa0bdd36", door_entity_id="cover.wagoneer"
        )

        assert tesla is not None and wagoneer is not None
        assert tesla["run_id"] == wagoneer["run_id"] == "fa0bdd36"
        assert wagoneer["image"] == _RUN_URL.format(run_id="fa0bdd36")
        assert wagoneer["summary"] == "One person walked to the car."

    def test_attached_run_is_reused_even_if_published_before_the_window(self, tmp_path, monkeypatch):
        """run_started adoption already proved the run belongs to this event."""
        store = _real_store(tmp_path, monkeypatch)
        now = time.time()
        store.publish_bundle("garage", _garage_bundle("r-attached", now - 400.0))
        store.mark_consumed("garage", "r-attached")

        app = _make_app(dict(_GARAGE_AI_ARGS))
        got = app._get_detection_summary(now - 300.0, now, preferred_run_id="r-attached")

        assert got is not None and got["run_id"] == "r-attached"

    def test_latest_run_consumed_after_this_event_began_is_reused(self, tmp_path, monkeypatch):
        store = _real_store(tmp_path, monkeypatch)
        now = time.time()
        store.publish_bundle("garage", _garage_bundle("r-latest", now - 60.0))
        store.mark_consumed("garage", "r-latest")

        app = _make_app(dict(_GARAGE_AI_ARGS))
        app._latest_run_started = {"garage": {"run_id": "r-latest", "started_ts": now - 200.0}}
        got = app._get_detection_summary(now - 300.0, now)

        assert got is not None and got["run_id"] == "r-latest"

    def test_latest_run_consumed_before_this_event_is_skipped_without_waiting(self, tmp_path, monkeypatch):
        """An earlier notification's run is not reused, and nothing waits 180 s for it.

        The window search runs next; the test stops at its first wait.
        """

        class _StopAtWindowWait(Exception):
            pass


        store = _real_store(tmp_path, monkeypatch, forbid_waits=False)
        now = time.time()
        store.publish_bundle("garage", _garage_bundle("r-old", now - 500.0))
        store.mark_consumed("garage", "r-old")
        waits = []

        def _record_run_wait(*a, **kw):
            waits.append("run")
            return None

        def _stop_window_wait(*a, **kw):
            waits.append("window")
            raise _StopAtWindowWait

        monkeypatch.setattr(store, "wait_for_run_id", _record_run_wait)
        monkeypatch.setattr(store, "wait_for_bundle", _stop_window_wait)

        app = _make_app(dict(_GARAGE_AI_ARGS))
        app._latest_run_started = {"garage": {"run_id": "r-old", "started_ts": now - 600.0}}
        with pytest.raises(_StopAtWindowWait):
            app._get_detection_summary(now - 300.0, now)

        assert waits == ["window"]

    def test_same_door_never_resends_a_run_its_previous_notification_sent(self, tmp_path, monkeypatch):
        """Review finding on PR #368: open at T0 sends R1 (published after the close at T0+190
        began); the close notification must not send R1 again."""

        class _StopAtWindowWait(Exception):
            pass


        store = _real_store(tmp_path, monkeypatch, forbid_waits=False)
        now = time.time()
        t0 = now - 400.0
        # r1's capture ran until T0+195, past the close at T0+190, and published at T0+200.
        store.publish_bundle("garage", _garage_bundle("r1", t0 + 200.0, capture_ended=t0 + 195.0))
        waits = []

        def _stop_window_wait(*a, **kw):
            waits.append("window")
            raise _StopAtWindowWait

        monkeypatch.setattr(store, "wait_for_run_id", lambda *a, **kw: waits.append("run"))
        monkeypatch.setattr(store, "wait_for_bundle", _stop_window_wait)

        app = _make_app(dict(_GARAGE_AI_ARGS))
        opened = app._get_detection_summary(t0 - 5.0, t0 + 300.0, preferred_run_id="r1", door_entity_id="cover.wagoneer")
        assert opened["run_id"] == "r1"

        # The close (T0+190) has no attached run; the latest run is r1.
        app._latest_run_started = {"garage": {"run_id": "r1", "started_ts": t0 + 2.0}}
        with pytest.raises(_StopAtWindowWait):
            app._get_detection_summary(t0 + 185.0, now, door_entity_id="cover.wagoneer")
        assert waits == ["window"]

        # The other garage door may still use it for the same event.
        tesla = app._get_detection_summary(t0 + 185.0, now, door_entity_id="cover.tesla")
        assert tesla is not None and tesla["run_id"] == "r1"

    def test_awaited_run_already_sent_by_this_door_is_not_resent(self, monkeypatch):
        """A run that arrives consumed after the wait is checked like an immediate hit."""

        class _StopAtWindowWait(Exception):
            pass


        dup = dict(_garage_bundle("r-dup", time.time()), consumed=True)

        class _Store:
            def get_bundle_by_run_id(self, *a, **kw):
                return None  # still processing at lookup time

            def wait_for_run_id(self, *a, **kw):
                return dict(dup)

            def get_best_bundle(self, *a, **kw):
                return None

            def wait_for_bundle(self, *a, **kw):
                raise _StopAtWindowWait

            def mark_consumed(self, *a, **kw):
                return True

        monkeypatch.setattr(sys.modules["door_notify.door_notify"], "DETECTION_SUMMARY_STORE", _Store())
        app = _make_app(dict(_GARAGE_AI_ARGS))
        app._record_run_sent("r-dup", "cover.wagoneer")

        with pytest.raises(_StopAtWindowWait):
            app._get_detection_summary(0.0, time.time(), preferred_run_id="r-dup", door_entity_id="cover.wagoneer")
        got = app._get_detection_summary(0.0, time.time(), preferred_run_id="r-dup", door_entity_id="cover.tesla")
        assert got is not None and got["run_id"] == "r-dup"

    def test_sent_runs_are_bounded(self):
        app = _make_app(dict(_GARAGE_AI_ARGS))
        for i in range(DoorNotify._RUN_SENT_MAX + 20):
            app._record_run_sent(f"r{i}", "cover.wagoneer")
        assert len(app._run_sent_by) == DoorNotify._RUN_SENT_MAX
        assert not app._door_already_sent_run("r0", "cover.wagoneer")
        assert app._door_already_sent_run(f"r{DoorNotify._RUN_SENT_MAX + 19}", "cover.wagoneer")

    def test_run_captured_before_this_event_is_not_reused_even_if_published_after(self, tmp_path, monkeypatch):
        """Review finding: publish time is not proof the run saw this event; capture time is."""

        class _StopAtWindowWait(Exception):
            pass

        store = _real_store(tmp_path, monkeypatch, forbid_waits=False)
        now = time.time()
        t0 = now - 600.0
        # Tesla opens at T0; r-slow captures T0..T0+50 and publishes late, at T0+250.
        store.publish_bundle("garage", _garage_bundle("r-slow", t0 + 250.0, capture_ended=t0 + 50.0))
        app = _make_app(dict(_GARAGE_AI_ARGS))
        tesla = app._get_detection_summary(t0 - 5.0, t0 + 300.0, preferred_run_id="r-slow", door_entity_id="cover.tesla")
        assert tesla["run_id"] == "r-slow"

        def _stop(*a, **kw):
            raise _StopAtWindowWait

        monkeypatch.setattr(store, "wait_for_run_id", _stop)
        monkeypatch.setattr(store, "wait_for_bundle", _stop)
        # Wagoneer opens at T0+200 with no new run (cooldown): r-slow is not its picture.
        app._latest_run_started = {"garage": {"run_id": "r-slow", "started_ts": now - 100.0}}
        with pytest.raises(_StopAtWindowWait):
            app._get_detection_summary(t0 + 195.0, now, door_entity_id="cover.wagoneer")

    def test_unpublished_run_is_delivered_even_if_a_sibling_consumes_it_first(self, tmp_path, monkeypatch):
        """Real store, real wait: the run publishes while this notification waits, already consumed."""
        import threading as _threading

        store = _real_store(tmp_path, monkeypatch, forbid_waits=False)
        app = _make_app(dict(_GARAGE_AI_ARGS, ai_wait_timeout_s=10))
        now = time.time()
        out = {}

        def _waiter():
            t = time.time()
            out["got"] = app._get_detection_summary(
                now - 60.0, now, preferred_run_id="r-late", door_entity_id="cover.wagoneer"
            )
            out["elapsed"] = time.time() - t

        th = _threading.Thread(target=_waiter)
        th.start()
        time.sleep(0.2)
        late = _garage_bundle("r-late", time.time(), capture_ended=time.time() - 5.0)
        late["consumed"] = True  # the Tesla notification got it first
        store.publish_bundle("garage", late)
        app._record_run_sent("r-late", "cover.tesla")
        th.join(timeout=15)

        assert out["got"] is not None and out["got"]["run_id"] == "r-late"
        assert out["elapsed"] < 5.0

    def test_window_wait_switches_to_a_new_run_even_if_consumed(self, monkeypatch):
        """A run_started during the window wait is followed with include_consumed=True."""
        consumed = dict(_garage_bundle("r-new", time.time()), consumed=True)
        calls = {"wait_for_bundle": 0, "wait_for_run_id": []}
        app = _make_app(dict(_GARAGE_AI_ARGS, ai_wait_timeout_s=10))

        class _Store:
            def get_bundle_by_run_id(self, *a, **kw):
                return None

            def get_best_bundle(self, *a, **kw):
                return None

            def wait_for_bundle(self, *a, **kw):
                calls["wait_for_bundle"] += 1
                if calls["wait_for_bundle"] == 1:
                    # run_started arrives during the first slice
                    app._on_detection_summary_run_started(
                        "detection_summary/run_started",
                        {"bundle_key": "garage", "run_id": "r-new", "started_ts": time.time()},
                        {},
                    )
                return None

            def wait_for_run_id(self, bundle_key, run_id, *, timeout_s, include_consumed):
                calls["wait_for_run_id"].append(include_consumed)
                return dict(consumed) if include_consumed else None

            def mark_consumed(self, *a, **kw):
                return True

        monkeypatch.setattr(sys.modules["door_notify.door_notify"], "DETECTION_SUMMARY_STORE", _Store())
        got = app._get_detection_summary(time.time() - 60.0, time.time(), door_entity_id="cover.wagoneer")

        assert got is not None and got["run_id"] == "r-new"
        assert calls["wait_for_run_id"] == [True]
        assert calls["wait_for_bundle"] == 1

    def test_two_doors_in_the_window_search_both_get_the_bundle(self, tmp_path, monkeypatch):
        """Review finding: whichever marks the window bundle consumed first must not leave the other text-only."""
        store = _real_store(tmp_path, monkeypatch)
        now = time.time()
        store.publish_bundle("garage", _garage_bundle("r-win", now - 30.0))
        app = _make_app(dict(_GARAGE_AI_ARGS, ai_use_detection_summary_events=False, ai_wait_timeout_s=0))

        tesla = app._get_detection_summary(now - 300.0, now, door_entity_id="cover.tesla")
        wagoneer = app._get_detection_summary(now - 290.0, now, door_entity_id="cover.wagoneer")
        # Wagoneer's next notification does not send the same run again.
        again = app._get_detection_summary(now - 280.0, now, door_entity_id="cover.wagoneer")

        assert tesla["run_id"] == wagoneer["run_id"] == "r-win"
        assert again is None

    def test_unpublished_run_is_awaited_accepting_a_consumed_arrival(self, monkeypatch):
        bundle = _garage_bundle("r-processing", 0.0)
        store = _FakeStore(bundle=None, wait_bundle=bundle)
        monkeypatch.setattr(sys.modules["door_notify.door_notify"], "DETECTION_SUMMARY_STORE", store)

        app = _make_app(dict(_GARAGE_AI_ARGS))
        got = app._get_detection_summary(100.0, 400.0, preferred_run_id="r-processing")

        assert got is not None and got["run_id"] == "r-processing"
        lookups = [c for c in store.calls if c[0] == "get_bundle_by_run_id"]
        assert lookups and lookups[0][2]["include_consumed"] is True
        waits = [c for c in store.calls if c[0] == "wait_for_run_id"]
        assert waits and waits[0][2]["include_consumed"] is True


class TestStableNotificationImage:
    """Design fix: the push attaches this run's own image, not the mutable camera proxy."""

    def test_run_image_url_is_preferred_over_camera_proxy(self, tmp_path, monkeypatch):
        store = _real_store(tmp_path, monkeypatch)
        now = time.time()
        store.publish_bundle("garage", _garage_bundle("36b0389d", now - 30.0))

        app = _make_app(dict(_GARAGE_AI_ARGS))
        got = app._get_detection_summary(now - 300.0, now, preferred_run_id="36b0389d")

        assert got["image"] == "/media/local/detection-summary/garage/36b0389d.png"
        assert got["notify_image_url"] == got["image"]
        assert got["image_url"] == _PROXY_URL

    def test_window_path_also_prefers_the_run_image(self, tmp_path, monkeypatch):
        store = _real_store(tmp_path, monkeypatch)
        now = time.time()
        store.publish_bundle("garage", _garage_bundle("r-window", now - 30.0))

        app = _make_app(dict(_GARAGE_AI_ARGS, ai_use_detection_summary_events=False))
        got = app._get_detection_summary(now - 300.0, now)

        assert got["image"] == _RUN_URL.format(run_id="r-window")

    def test_bundle_without_run_image_falls_back_to_camera_proxy(self, tmp_path, monkeypatch):
        store = _real_store(tmp_path, monkeypatch)
        now = time.time()
        store.publish_bundle("garage", _garage_bundle("r-legacy", now - 30.0, notify_url=False))

        app = _make_app(dict(_GARAGE_AI_ARGS))
        got = app._get_detection_summary(now - 300.0, now, preferred_run_id="r-legacy")

        assert got["image"] == _PROXY_URL

    def test_push_payload_carries_the_run_image(self, tmp_path, monkeypatch):
        """End to end through _on_delay_expired: the notify call attaches the run URL."""
        monkeypatch.setattr(sys.modules["door_notify.door_notify"].threading, "Thread", _ImmediateThread)
        store = _real_store(tmp_path, monkeypatch)
        now = time.time()
        store.publish_bundle("garage", _garage_bundle("r-push", now - 30.0))

        app = _make_app(
            dict(_GARAGE_AI_ARGS, notify_services=["notify.mobile_app_test_phone"]),
            friendly_name="Wagoneer Garage Door",
        )

        def run_in_side_effect(cb, delay, **kw):
            cb(kw)
            return "h"

        app.run_in.side_effect = run_in_side_effect
        app._pending["cover.wagoneer"] = {
            "events": [{"state": "open", "timestamp": now - 300.0}],
            "state": "open",
            "timestamp": now - 300.0,
            "handle": "handle-1",
            "door_name": "Wagoneer Garage Door",
            "from_display": "closed",
            "ai_run_id": "r-push",
            "ai_run_started_ts": now - 290.0,
        }

        app._on_delay_expired({"entity_id": "cover.wagoneer"})

        assert app.call_service.call_count == 1
        args, kwargs = app.call_service.call_args
        assert args[0] == "notify/mobile_app_test_phone"
        assert kwargs["data"]["image"] == "/media/local/detection-summary/garage/r-push.png"
        assert "One person walked to the car." in kwargs["message"]
        assert app._door_already_sent_run("r-push", "cover.wagoneer")


# ---------------------------------------------------------------------------
# OP1542: a run finalized with no bundle must not hold the push back
# ---------------------------------------------------------------------------

_WAGONEER = "cover.ratgdov25i_dbfa50_door"
_TESLA = "cover.ratgdov25i_4a0325_door"
_RUN_PUBLISHED = "a6828bfe-daf7-4857-99a3-80d8645646cb"
_RUN_SKIPPED = "527441c0-828d-41b1-b9cc-4d5f137a8063"
_PHONES = [
    "notify.mobile_app_toms_iphone_15_pro",
    "notify.mobile_app_toms_iphone_air",
    "notify.mobile_app_kellies_iphone_air",
]


def _et(clock: str) -> float:
    """Epoch of an ET wall-clock time on 2026-12-28 (EST, UTC-5): 10:00:00 ET = 1798470000."""
    h, m, s = clock.split(":")
    return 1798470000.0 + (int(h) - 10) * 3600 + int(m) * 60 + float(s)


class _Clock:
    """Fake time.time(); tests move it by hand, nothing sleeps."""

    def __init__(self, t: float):
        self.t = t

    def __call__(self) -> float:
        return self.t


def _forbid(*a, **kw):
    raise AssertionError(f"unexpected wait: args={a} kwargs={kw}")


def _logged(app, text: str) -> bool:
    return any(text in str(c.args[0]) for c in app.log.call_args_list if c.args)


class TestSkippedRunDoesNotDelayTheAlert:
    """OP1542: on 2026-12-28 two garage alerts waited 180 s for run 527441c0, which was skipped."""

    def _app(self, monkeypatch, clock: _Clock) -> DoorNotify:
        monkeypatch.setattr(sys.modules["door_notify.door_notify"].time, "time", clock)
        monkeypatch.setattr(sys.modules["door_notify.door_notify"].threading, "Thread", _ImmediateThread)
        app = _make_app(
            dict(
                _GARAGE_AI_ARGS,
                doors=[_TESLA, _WAGONEER],
                door_names={_WAGONEER: "Wagoneer Garage Door", _TESLA: "Tesla Garage Door"},
                notify_services=list(_PHONES),
            )
        )

        def _run_in(cb, delay, **kw):
            if delay == 0:  # the push, scheduled back on the AppDaemon thread
                cb(kw)
                return "now"
            return f"timer-{kw.get('entity_id')}"

        app.run_in.side_effect = _run_in
        app.sent_at = []
        app.call_service.side_effect = lambda *a, **kw: app.sent_at.append((clock.t, a, kw))
        return app

    @staticmethod
    def _at(clock: _Clock):
        def at(t: str, fn, *args):
            clock.t = _et(t)
            fn(*args)

        return at

    def _replay_until_second_run(self, app, store, clock: _Clock) -> None:
        """2026-12-28 from the AppDaemon log, up to run_started of 527441c0 at 10:09:05."""
        at = self._at(clock)
        at(
            "10:03:08.03",
            app._on_detection_summary_run_started,
            "detection_summary/run_started",
            {"bundle_key": "garage", "run_id": _RUN_PUBLISHED, "started_ts": _et("10:03:08.03")},
            {},
        )
        at("10:03:36.99", app._on_door_state, _WAGONEER, "state", "opening", "open", {})
        at("10:03:48.79", app._on_door_state, _TESLA, "state", "opening", "open", {})
        at("10:04:33.86", app._on_door_state, _WAGONEER, "state", "closing", "closed", {})
        at("10:04:56.36", app._on_door_state, _TESLA, "state", "closing", "closed", {})
        # a6828bfe captured until 10:05:25 and published its run image at 10:07:20.
        at(
            "10:07:20.12",
            store.publish_bundle,
            "garage",
            _garage_bundle(_RUN_PUBLISHED, _et("10:07:20.12"), capture_ended=_et("10:05:25.85")),
        )
        at(
            "10:09:05.13",
            app._on_detection_summary_run_started,
            "detection_summary/run_started",
            {"bundle_key": "garage", "run_id": _RUN_SKIPPED, "started_ts": _et("10:09:05.13")},
            {},
        )
        # It started more than 305 s after both doors' first events, so neither adopted it.
        assert app._pending[_WAGONEER]["ai_run_id"] is None
        assert app._pending[_TESLA]["ai_run_id"] is None

    def test_replay_2026_12_28_sends_at_once_with_the_published_image(self, tmp_path, monkeypatch):
        """Times and run_ids from the AppDaemon log. Any store wait fails the test."""
        clock = _Clock(_et("10:03:08.03"))
        store = _real_store(tmp_path, monkeypatch)
        app = self._app(monkeypatch, clock)
        at = self._at(clock)
        self._replay_until_second_run(app, store, clock)

        # 10:09:34 Wagoneer's 300 s consolidation ends; 527441c0 is still processing.
        at("10:09:34.26", app._on_delay_expired, {"entity_id": _WAGONEER})
        # 10:09:38 527441c0 is finalized with no bundle (best_person_score 0 < 2).
        at("10:09:38.60", store.mark_run_skipped, "garage", _RUN_SKIPPED)
        # 10:09:56 Tesla's consolidation ends.
        at("10:09:56.37", app._on_delay_expired, {"entity_id": _TESLA})

        assert len(app.sent_at) == 2 * len(_PHONES)
        wagoneer, tesla = app.sent_at[: len(_PHONES)], app.sent_at[len(_PHONES):]
        for pushes, sent, door in ((wagoneer, "10:09:34.26", "Wagoneer"), (tesla, "10:09:56.37", "Tesla")):
            assert sorted(a[0] for _, a, _ in pushes) == sorted(s.replace(".", "/", 1) for s in _PHONES)
            for when, _args, kw in pushes:
                assert when == _et(sent)  # no wait at all, not 180 s
                assert kw["title"] == f"{door} Garage Door Opened & Closed"
                assert kw["data"]["image"] == _RUN_URL.format(run_id=_RUN_PUBLISHED)
                assert "One person walked to the car." in kw["message"]
        assert _logged(app, f"run_id={_RUN_SKIPPED} is still processing; using run_id={_RUN_PUBLISHED}")
        assert _logged(app, f"run_id={_RUN_SKIPPED} was finalized with no bundle; not waiting for it")

    def test_wait_ends_when_the_awaited_run_is_skipped_mid_wait(self, tmp_path, monkeypatch):
        """Nothing published in the window: the skip ends the wait and the push goes text-only."""
        clock = _Clock(_et("10:09:34.26"))
        store = _real_store(tmp_path, monkeypatch, forbid_waits=False)
        monkeypatch.setattr(store, "wait_for_bundle", _forbid)  # nor a window wait after it
        app = self._app(monkeypatch, clock)
        app._latest_run_started = {"garage": {"run_id": _RUN_SKIPPED, "started_ts": _et("10:09:05.13")}}
        waits = []

        def _skip_arrives(timeout=None):
            waits.append(timeout)
            clock.t = _et("10:09:38.60")
            store.mark_run_skipped("garage", _RUN_SKIPPED)

        store._cv.wait = _skip_arrives
        got = app._get_detection_summary(_et("10:03:31.99"), _et("10:09:34.26"), door_entity_id=_WAGONEER)

        assert got is None
        assert waits == [pytest.approx(180.0)]
        assert clock.t == _et("10:09:38.60")  # ended 4 s in
        assert _logged(app, f"run_id={_RUN_SKIPPED} was finalized with no bundle after")
        assert _logged(app, "no newer run is processing; not waiting bundle_key=garage")

    @pytest.mark.parametrize("attached", [True, False])
    def test_run_that_finishes_is_still_awaited_and_attached(self, tmp_path, monkeypatch, attached):
        clock = _Clock(_et("10:09:34.26"))
        store = _real_store(tmp_path, monkeypatch, forbid_waits=False)
        monkeypatch.setattr(store, "wait_for_bundle", _forbid)
        # An earlier event's run, published outside this window and already sent.
        store.publish_bundle("garage", _garage_bundle("r-earlier", _et("09:40:00")))
        store.mark_consumed("garage", "r-earlier")
        app = self._app(monkeypatch, clock)
        app._latest_run_started = {"garage": {"run_id": _RUN_SKIPPED, "started_ts": _et("10:09:05.13")}}
        waits = []

        def _publish_arrives(timeout=None):
            waits.append(timeout)
            clock.t = _et("10:11:04.26")
            store.publish_bundle(
                "garage", _garage_bundle(_RUN_SKIPPED, clock.t, capture_ended=_et("10:09:27.05"))
            )

        store._cv.wait = _publish_arrives
        got = app._get_detection_summary(
            _et("10:03:31.99"),
            _et("10:09:34.26"),
            preferred_run_id=_RUN_SKIPPED if attached else None,
            door_entity_id=_WAGONEER,
        )

        assert got is not None and got["run_id"] == _RUN_SKIPPED
        assert got["image"] == _RUN_URL.format(run_id=_RUN_SKIPPED)
        assert len(waits) == 1
        assert clock.t - _et("10:09:34.26") == pytest.approx(90.0)
        assert store.get_bundle_by_run_id("garage", _RUN_SKIPPED) is None  # consumed

    def test_passed_over_run_is_not_sent_later_for_a_newer_event(self, tmp_path, monkeypatch):
        """Review of PR #581 (S2): 527441c0 publishes at 10:10:30 instead of being skipped.

        Both pushes yield to a6828bfe while it processes, so it stays unconsumed.
        The Wagoneer's next event (10:15) must not get its 10:09 picture as the latest run.
        """

        class _StopAtWindowWait(Exception):
            pass

        clock = _Clock(_et("10:03:08.03"))
        store = _real_store(tmp_path, monkeypatch)
        app = self._app(monkeypatch, clock)
        at = self._at(clock)
        self._replay_until_second_run(app, store, clock)
        at("10:09:34.26", app._on_delay_expired, {"entity_id": _WAGONEER})
        at("10:09:56.37", app._on_delay_expired, {"entity_id": _TESLA})
        assert all(kw["data"]["image"] == _RUN_URL.format(run_id=_RUN_PUBLISHED) for _, _, kw in app.sent_at)
        at(
            "10:10:30.00",
            store.publish_bundle,
            "garage",
            _garage_bundle(_RUN_SKIPPED, _et("10:10:30.00"), capture_ended=_et("10:09:27.05")),
        )

        def _stop(*a, **kw):
            raise _StopAtWindowWait

        monkeypatch.setattr(store, "wait_for_bundle", _stop)
        clock.t = _et("10:20:00.00")  # 527441c0 is still inside the 900 s lookback
        with pytest.raises(_StopAtWindowWait):
            app._get_detection_summary(_et("10:14:55.00"), clock.t, door_entity_id=_WAGONEER)
        assert _logged(app, f"run_id={_RUN_SKIPPED} was consumed for an earlier event; not reusing it")
        # Consumed on publish, so only the capture-time rule for consumed runs can admit it.
        assert store.get_bundle_by_run_id("garage", _RUN_SKIPPED) is None
        assert store.get_bundle_by_run_id("garage", _RUN_SKIPPED, include_consumed=True) is not None

    def test_passed_over_run_publishing_inside_the_next_window_is_not_sent(self, tmp_path, monkeypatch):
        """Second advisory review of PR #581: the window search must not send it either.

        The Wagoneer opens again at 10:10:05; 527441c0 (captured 10:09:05-10:09:27) publishes at
        10:10:30, inside that window, but it never saw that event.
        """

        class _StopAtWindowWait(Exception):
            pass

        clock = _Clock(_et("10:03:08.03"))
        store = _real_store(tmp_path, monkeypatch)
        app = self._app(monkeypatch, clock)
        at = self._at(clock)
        self._replay_until_second_run(app, store, clock)
        at("10:09:34.26", app._on_delay_expired, {"entity_id": _WAGONEER})
        at("10:09:56.37", app._on_delay_expired, {"entity_id": _TESLA})
        at(
            "10:10:30.00",
            store.publish_bundle,
            "garage",
            _garage_bundle(_RUN_SKIPPED, _et("10:10:30.00"), capture_ended=_et("10:09:27.05")),
        )

        def _stop(*a, **kw):
            raise _StopAtWindowWait

        monkeypatch.setattr(store, "wait_for_bundle", _stop)
        clock.t = _et("10:15:35.00")
        with pytest.raises(_StopAtWindowWait):
            app._get_detection_summary(_et("10:10:00.00"), clock.t, door_entity_id=_WAGONEER)
        # The Tesla's next event, too: the run was captured before that event began.
        with pytest.raises(_StopAtWindowWait):
            app._get_detection_summary(_et("10:10:00.00"), clock.t, door_entity_id=_TESLA)

    def test_passed_over_run_that_saw_the_doors_next_event_is_sent_for_it(self, tmp_path, monkeypatch):
        """Independent re-review of PR #581 (N2): the door never sent the passed-over run, so a
        later event that run did capture still gets it, at once."""
        clock = _Clock(_et("10:03:08.03"))
        store = _real_store(tmp_path, monkeypatch)
        app = self._app(monkeypatch, clock)
        at = self._at(clock)
        self._replay_until_second_run(app, store, clock)
        at("10:09:34.26", app._on_delay_expired, {"entity_id": _WAGONEER})
        # 527441c0 keeps capturing until 10:12, through the Wagoneer reopening at 10:10:00.
        at(
            "10:14:00.00",
            store.publish_bundle,
            "garage",
            _garage_bundle(_RUN_SKIPPED, _et("10:14:00.00"), capture_ended=_et("10:12:00.00")),
        )
        clock.t = _et("10:15:00.00")

        got = app._get_detection_summary(_et("10:09:55.00"), clock.t, door_entity_id=_WAGONEER)

        assert got is not None and got["run_id"] == _RUN_SKIPPED
        assert got["image"] == _RUN_URL.format(run_id=_RUN_SKIPPED)

    def test_published_run_captured_before_this_event_does_not_replace_the_latest_run(
        self, tmp_path, monkeypatch
    ):
        """It published inside the window but stopped capturing before the door opened."""
        clock = _Clock(_et("10:09:34.26"))
        store = _real_store(tmp_path, monkeypatch, forbid_waits=False)
        monkeypatch.setattr(store, "wait_for_bundle", _forbid)
        store.publish_bundle("garage", _garage_bundle("r-before", _et("10:04:30.00"), capture_ended=_et("10:02:00.00")))
        app = self._app(monkeypatch, clock)
        app._latest_run_started = {"garage": {"run_id": _RUN_SKIPPED, "started_ts": _et("10:09:05.13")}}

        def _latest_publishes(timeout=None):
            clock.t = _et("10:10:34.26")
            store.publish_bundle("garage", _garage_bundle(_RUN_SKIPPED, clock.t, capture_ended=_et("10:09:27.05")))

        store._cv.wait = _latest_publishes
        got = app._get_detection_summary(_et("10:03:31.99"), _et("10:09:34.26"), door_entity_id=_WAGONEER)

        assert got is not None and got["run_id"] == _RUN_SKIPPED
        assert not _logged(app, "already published in this window")

    @pytest.mark.parametrize("outcome", ["publishes", "skipped"])
    def test_attached_run_still_processing_is_awaited_not_replaced(self, tmp_path, monkeypatch, outcome):
        """An attached run is this event's own run: a run published earlier in the window does not
        replace it while it processes. Its skip ends the wait, and the published run goes at once."""
        attached = "r-attached"
        clock = _Clock(_et("10:09:34.26"))
        store = _real_store(tmp_path, monkeypatch, forbid_waits=False)
        monkeypatch.setattr(store, "wait_for_bundle", _forbid)
        store.publish_bundle(
            "garage", _garage_bundle(_RUN_PUBLISHED, _et("10:07:20.12"), capture_ended=_et("10:05:25.85"))
        )
        app = self._app(monkeypatch, clock)
        app._latest_run_started = {"garage": {"run_id": attached, "started_ts": _et("10:07:40.00")}}
        waits = []

        def _run_ends(timeout=None):
            waits.append(timeout)
            clock.t = _et("10:10:34.26")
            if outcome == "publishes":
                store.publish_bundle("garage", _garage_bundle(attached, clock.t, capture_ended=_et("10:08:30.00")))
            else:
                store.mark_run_skipped("garage", attached)

        store._cv.wait = _run_ends
        got = app._get_detection_summary(
            _et("10:03:31.99"), _et("10:09:34.26"), preferred_run_id=attached, door_entity_id=_WAGONEER
        )

        assert len(waits) == 1
        assert clock.t == _et("10:10:34.26")
        expected = attached if outcome == "publishes" else _RUN_PUBLISHED
        assert got is not None and got["run_id"] == expected
        assert got["image"] == _RUN_URL.format(run_id=expected)

    def test_window_wait_ends_when_the_newer_run_it_waits_on_is_skipped(self, tmp_path, monkeypatch):
        """Advisory review on PR #581: the run keeping the window wait alive is skipped mid-wait."""
        clock = _Clock(_et("10:09:34.26"))
        store = _real_store(tmp_path, monkeypatch, forbid_waits=False)
        monkeypatch.setattr(store, "wait_for_run_id", _forbid)
        store.mark_run_skipped("garage", _RUN_SKIPPED)
        app = self._app(monkeypatch, clock)
        app._latest_run_started = {"garage": {"run_id": "r-newer", "started_ts": _et("10:09:30.00")}}
        slices = []

        def _newer_run_skipped(timeout=None):
            slices.append(timeout)
            clock.t += timeout
            store.mark_run_skipped("garage", "r-newer")

        store._cv.wait = _newer_run_skipped
        got = app._get_detection_summary(
            _et("10:03:31.99"), _et("10:09:34.26"), preferred_run_id=_RUN_SKIPPED, door_entity_id=_WAGONEER
        )

        assert got is None
        assert slices == [pytest.approx(2.0)]  # one 2 s slice, not 180 s
        assert clock.t == pytest.approx(_et("10:09:36.26"))
        assert _logged(app, "run_id=r-newer was finalized with no bundle after")
        assert _logged(app, "ending the window wait")

    def test_skipped_run_with_a_newer_run_processing_keeps_the_window_wait(self, tmp_path, monkeypatch):
        """Only "no run is processing" skips the window wait; a newer run may still publish."""

        class _StopAtWindowWait(Exception):
            pass

        clock = _Clock(_et("10:09:34.26"))
        store = _real_store(tmp_path, monkeypatch, forbid_waits=False)
        monkeypatch.setattr(store, "wait_for_run_id", _forbid)

        def _stop(*a, **kw):
            raise _StopAtWindowWait

        monkeypatch.setattr(store, "wait_for_bundle", _stop)
        store.mark_run_skipped("garage", _RUN_SKIPPED)
        app = self._app(monkeypatch, clock)
        app._latest_run_started = {"garage": {"run_id": "r-newer", "started_ts": _et("10:09:30.00")}}

        with pytest.raises(_StopAtWindowWait):
            app._get_detection_summary(
                _et("10:03:31.99"), _et("10:09:34.26"), preferred_run_id=_RUN_SKIPPED, door_entity_id=_WAGONEER
            )
        assert _logged(app, f"run_id={_RUN_SKIPPED} was finalized with no bundle; not waiting for it")
