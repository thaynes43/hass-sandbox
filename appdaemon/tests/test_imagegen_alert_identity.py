"""OP1566: Image Gen alert identity, end to end through the real code.

The real :class:`ImageGenHealthChecker` produces each state's check results
(ComfyUI client mocked), the production ``alerting`` block is read from
``apps/apps-prod.yaml``, and the real :class:`AlertmanagerBridge` turns them
into alerts.  Alertmanager's fingerprint is a hash of the label set and
nothing else, so the label sets asserted here are the fingerprint inputs.

"Before" is the ``alerting`` block on main before OP1566.  A checker with
only ``alertname`` takes the bridge's legacy path, which
``test_alertmanager_bridge.TestUnchangedDefaultContract`` pins byte for byte
to the pre-OP1566 bridge, so these "before" label sets are what main sends.
"""

from __future__ import annotations

import asyncio
import datetime
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from unittest.mock import AsyncMock, MagicMock

import pytest
import yaml

from conftest import closing_create_task

mock_hass = MagicMock()
mock_hass.Hass = type("_MockHass", (), {"__init__": lambda self, *a, **kw: None})
sys.modules["hassapi"] = mock_hass

_repo_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_repo_root / "apps"))
sys.path.insert(0, str(_repo_root))

from health_checks.checker_apps.imagegen_health_checker.imagegen_health_checker import (  # noqa: E402
    API_CHECK,
    QUEUE_CHECK,
    ImageGenHealthChecker,
)
from health_checks.shared.alertmanager_bridge import (  # noqa: E402
    SOURCE_LABEL,
    AlertmanagerBridge,
)
from providers.ai_providers.comfyui.comfyui_status_client import (  # noqa: E402
    ComfyUIStatusError,
)

_APPS_PROD = _repo_root / "apps" / "apps-prod.yaml"

# The imagegen ``alerting`` block on main before OP1566.
OLD_ALERTING: Dict[str, Any] = {"alertname": "ImageGenQueueStuck"}

# Production gate values (apps-prod.yaml health_check_controller, 2026-12-29;
# imagegen has no alert_for_overrides entry).
PROD_FOR_SECONDS = {"critical": 300, "warning": 600}
PROD_IMPROVE_HOLD_S = 900
POLL_S = 120

# The cluster's one Alertmanager inhibit rule (haynes-ops, checked for OP1566).
INHIBIT_EQUAL = ("alertname", "namespace")


def _prod_alerting() -> Dict[str, Any]:
    with _APPS_PROD.open(encoding="utf-8") as fh:
        apps = yaml.safe_load(fh)
    return apps["imagegen_health_checker"]["alerting"]


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def _app(url: Optional[str] = "http://comfyui.test:8188") -> ImageGenHealthChecker:
    app = ImageGenHealthChecker(MagicMock(), MagicMock())
    app.args = {
        "checker_id": "imagegen",
        "checker_name": "Image Gen",
        "check_interval_s": POLL_S,
        "queue_stuck_after_s": 1800,
        "unreachable_after_s": 900,
        "alerting": _prod_alerting(),
    }
    if url:
        app.args["comfyui_url"] = url
    for name in ("get_state", "set_state", "listen_event", "fire_event",
                 "run_in", "run_every", "log"):
        setattr(app, name, MagicMock())
    app.create_task = closing_create_task()
    app.initialize()
    return app


def _poll(
    app: ImageGenHealthChecker,
    *,
    unreachable_for_s: Optional[float] = None,
    queue: int = 0,
    stuck_for_s: float = 0.0,
) -> List[Dict[str, str]]:
    """One real poll with the detection clocks set ``*_for_s`` in the past."""
    now = datetime.datetime.now()
    client = MagicMock()
    if unreachable_for_s is not None:
        client.fetch_queue_remaining = AsyncMock(
            side_effect=ComfyUIStatusError("connection refused")
        )
        app._unreachable_since = (
            now - datetime.timedelta(seconds=unreachable_for_s)
            if unreachable_for_s > 0
            else None
        )
    else:
        client.fetch_queue_remaining = AsyncMock(return_value=queue)
        app._last_queue_value = queue if queue else None
        app._queue_unchanged_since = now - datetime.timedelta(seconds=stuck_for_s)
    if app._client is not None:
        app._client = client
    return _run(app._poll_comfyui())


def _snapshot_entry(results: List[Dict[str, str]], alerting: Dict[str, Any]) -> Dict[str, Any]:
    """The controller's resolved view of one report (same aggregate rule)."""
    statuses = {r["status"] for r in results}
    aggregate = next(
        (s for s in ("critical", "degraded", "warning", "unknown") if s in statuses),
        "ok",
    )
    return {
        "name": "Image Gen",
        "status": aggregate,
        "checks": [dict(r, last_changed=None) for r in results],
        # The registration payload is JSON on the HA event bus.
        "alerting": json.loads(json.dumps(alerting)),
        "repair_state": None,
    }


def _labels_for(results: List[Dict[str, str]], alerting: Dict[str, Any]) -> List[Dict[str, str]]:
    """Label sets the bridge raises for one report (no gates)."""
    client = MagicMock()
    client.post_alerts = AsyncMock()
    bridge = AlertmanagerBridge(client)
    _run(bridge.sync({"imagegen": _snapshot_entry(results, alerting)}))
    return sorted(
        (dict(alert["labels"]) for alert in bridge.active_alerts.values()),
        key=lambda labels: labels["alertname"],
    )


def _state_results(state: str) -> List[Dict[str, str]]:
    if state == "not_configured":
        return _run(_app(url=None)._poll_comfyui())
    app = _app()
    return {
        "healthy": lambda: _poll(app, queue=0),
        "busy": lambda: _poll(app, queue=3, stuck_for_s=600),
        "unreachable_warning": lambda: _poll(app, unreachable_for_s=300),
        "unreachable_critical": lambda: _poll(app, unreachable_for_s=1000),
        "queue_stuck": lambda: _poll(app, queue=3, stuck_for_s=1900),
    }[state]()


def _labels(alertname: str, severity: str, **extra: str) -> Dict[str, str]:
    return {
        "alertname": alertname,
        "severity": severity,
        "source": SOURCE_LABEL,
        "checker": "imagegen",
        **extra,
    }


def _inhibits(source: Dict[str, str], target: Dict[str, str]) -> bool:
    """Alertmanager's inhibit rule: critical over warning, equal labels.

    A label missing on both sides compares equal, as in Alertmanager.
    """
    return (
        source.get("severity") == "critical"
        and target.get("severity") == "warning"
        and all(source.get(name, "") == target.get(name, "") for name in INHIBIT_EQUAL)
    )


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


class TestProductionConfig:
    def test_prod_alerting_block(self):
        assert _prod_alerting() == {
            "alertname": "ImageGenQueueStuck",
            "check_alertnames": {API_CHECK: "ImageGenUnreachable"},
            "labels": {"namespace": "ai"},
        }

    def test_mapped_check_names_are_checks_the_checker_reports(self):
        reported = {r["name"] for r in _state_results("healthy")}
        assert reported == {API_CHECK, QUEUE_CHECK}
        assert set(_prod_alerting()["check_alertnames"]) <= reported

    def test_registration_forwards_the_block_unchanged(self):
        app = _app()
        app._register()
        payload = json.loads(app.fire_event.call_args.kwargs["payload"])
        assert payload["alerting"] == _prod_alerting()


# ---------------------------------------------------------------------------
# Identity: label sets (the fingerprint inputs) before and after, per state
# ---------------------------------------------------------------------------

IDENTITY_TABLE: List[Tuple[str, List[Dict[str, str]], List[Dict[str, str]]]] = [
    ("healthy", [], []),
    ("busy", [], []),
    (
        "unreachable_warning",
        [_labels("ImageGenQueueStuck", "warning")],
        [_labels("ImageGenUnreachable", "warning", namespace="ai")],
    ),
    (
        "unreachable_critical",
        [_labels("ImageGenQueueStuck", "critical")],
        [_labels("ImageGenUnreachable", "critical", namespace="ai")],
    ),
    (
        "queue_stuck",
        [_labels("ImageGenQueueStuck", "critical")],
        [_labels("ImageGenQueueStuck", "critical", namespace="ai")],
    ),
    (
        "not_configured",
        [_labels("ImageGenQueueStuck", "critical")],
        [_labels("ImageGenUnreachable", "critical", namespace="ai")],
    ),
]


class TestAlertIdentity:
    @pytest.mark.parametrize(
        "state, before, after", IDENTITY_TABLE, ids=[row[0] for row in IDENTITY_TABLE]
    )
    def test_label_set_before_and_after(self, state, before, after):
        results = _state_results(state)

        assert _labels_for(results, OLD_ALERTING) == before
        assert _labels_for(results, _prod_alerting()) == after

    def test_each_label_set_keeps_the_label_order_on_the_wire(self):
        (labels,) = _labels_for(_state_results("queue_stuck"), _prod_alerting())
        assert list(labels) == ["alertname", "severity", "source", "checker", "namespace"]

    def test_the_checker_never_reports_both_failures_at_once(self):
        # While the API check fails, Queue Progress is unknown, so the two
        # checks never fail in the same report.  The two *alerts* can still
        # overlap while the old name is in its recovery hold (see
        # TestChristmasTimeline), and the bridge raises both independently
        # if a checker ever does report both failing — see
        # TestCheckAlertnames.test_both_failing_at_once_raise_two_independent_alerts.
        for state, *_ in IDENTITY_TABLE:
            failing = [
                r["name"] for r in _state_results(state)
                if r["status"] not in ("ok", "unknown")
            ]
            assert len(failing) <= 1, state


class TestInhibitRule:
    def test_critical_unreachable_still_inhibits_its_warning(self):
        (warning,) = _labels_for(_state_results("unreachable_warning"), _prod_alerting())
        (critical,) = _labels_for(_state_results("unreachable_critical"), _prod_alerting())

        assert warning["alertname"] == critical["alertname"] == "ImageGenUnreachable"
        assert warning["namespace"] == critical["namespace"] == "ai"
        assert _inhibits(critical, warning)

    def test_before_the_change_the_same_pair_was_inhibited_too(self):
        (warning,) = _labels_for(_state_results("unreachable_warning"), OLD_ALERTING)
        (critical,) = _labels_for(_state_results("unreachable_critical"), OLD_ALERTING)

        assert "namespace" not in warning and "namespace" not in critical
        assert _inhibits(critical, warning)

    def test_a_stuck_queue_does_not_inhibit_an_unreachable_warning(self):
        (stuck,) = _labels_for(_state_results("queue_stuck"), _prod_alerting())
        (warning,) = _labels_for(_state_results("unreachable_warning"), _prod_alerting())

        assert not _inhibits(stuck, warning)


# ---------------------------------------------------------------------------
# Timeline with production gates: a stuck queue, then ComfyUI unreachable
# ---------------------------------------------------------------------------

def _timeline(alerting: Dict[str, Any]) -> List[Tuple[int, List[Tuple[str, str, str]]]]:
    """Poll every 120 s and return each post as (t, [(name, severity, kind)]).

    t=0..479 queue stuck past its threshold; t=480..2039 ComfyUI
    unreachable (warning, then critical once down > 900 s); t>=2040 healthy.
    """
    client = MagicMock()
    client.post_alerts = AsyncMock()
    clock = {"now": datetime.datetime(2026, 12, 25, 10, 0, tzinfo=datetime.timezone.utc)}
    start = clock["now"]
    bridge = AlertmanagerBridge(
        client,
        default_for_seconds=PROD_FOR_SECONDS,
        now_fn=lambda: clock["now"],
        improve_hold_s=PROD_IMPROVE_HOLD_S,
    )
    app = _app()
    events: List[Tuple[int, List[Tuple[str, str, str]]]] = []
    for t in range(0, 3240, POLL_S):
        clock["now"] = start + datetime.timedelta(seconds=t)
        if t < 480:
            results = _poll(app, queue=3, stuck_for_s=1900 + t)
        elif t < 2040:
            results = _poll(app, unreachable_for_s=t - 480)
        else:
            results = _poll(app, queue=0)
        before = len(client.post_alerts.await_args_list)
        _run(bridge.sync({"imagegen": _snapshot_entry(results, alerting)}))
        for call in client.post_alerts.await_args_list[before:]:
            events.append((t, [
                (
                    a["labels"]["alertname"],
                    a["labels"]["severity"],
                    "resolved" if "endsAt" in a else "firing",
                )
                for a in call.args[0]
            ]))
    assert bridge.active_alerts == {} and bridge.pending_alerts == {}
    return events


class TestChristmasTimeline:
    def test_after_unreachable_is_its_own_alert_with_its_own_gates(self):
        # The streams are not coupled: the stuck alert's recovery hold ends
        # (t=1440) before the unreachable critical clears its escalation
        # gate (t=1800), so no critical is firing for those 360 s while the
        # ImageGenUnreachable warning is up.  Documented and accepted in the
        # PR; per-name gates and holds are the existing ones, unchanged.
        assert _timeline(_prod_alerting()) == [
            (360, [("ImageGenQueueStuck", "critical", "firing")]),
            (1080, [("ImageGenUnreachable", "warning", "firing")]),
            (1440, [("ImageGenQueueStuck", "critical", "resolved")]),
            (1800, [
                ("ImageGenUnreachable", "warning", "resolved"),
                ("ImageGenUnreachable", "critical", "firing"),
            ]),
            (3000, [("ImageGenUnreachable", "critical", "resolved")]),
        ]

    def test_before_the_unreachable_failure_hid_inside_the_stuck_alert(self):
        # The stuck alert's de-escalation hold was still running when the
        # unreachable check went critical, so one ImageGenQueueStuck alert
        # covered both failures and nothing new reached the responder.
        assert _timeline(OLD_ALERTING) == [
            (360, [("ImageGenQueueStuck", "critical", "firing")]),
            (3000, [("ImageGenQueueStuck", "critical", "resolved")]),
        ]
