"""Unit tests for AlertmanagerBridge.

The bridge is pure decision logic — no HTTP and no real Home Assistant
access. We inject an AsyncMock client (``post_alerts``) and drive the
bridge via ``_run(bridge.sync(snapshot))``, where ``snapshot`` maps
checker_id → {"name", "status", "checks", "alerting", "repair_state"}.
"""

from __future__ import annotations

import asyncio
import datetime
import sys
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# ---------------------------------------------------------------------------
# Mock hassapi before importing the app package (convention — the bridge
# itself is hassapi-free, but health_checks modules may pull it in).
# ---------------------------------------------------------------------------
mock_hass = MagicMock()
mock_hass.Hass = type("_MockHass", (), {"__init__": lambda self, *a, **kw: None})
sys.modules["hassapi"] = mock_hass

_repo_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_repo_root / "apps"))
sys.path.insert(0, str(_repo_root))

from health_checks.shared.alertmanager_bridge import (
    AlertmanagerBridge,
    SOURCE_LABEL,
    default_alertname,
)

_MOD = "health_checks.shared.alertmanager_bridge"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_bridge() -> tuple[AlertmanagerBridge, MagicMock, MagicMock]:
    """Return (bridge, client, log) with an AsyncMock post_alerts client."""
    client = MagicMock()
    client.post_alerts = AsyncMock()
    log = MagicMock()
    bridge = AlertmanagerBridge(client, log_fn=log)
    return bridge, client, log


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def _make_gated_bridge(
    default_for_seconds,
    for_overrides=None,
    repair_hold_cap_s=1800,
    improve_hold_s=0,
):
    """Bridge with a for-duration gate and a manually-advanceable clock.

    Returns (bridge, client, log, advance) where ``advance(seconds)`` moves
    the injected clock forward so the for-duration gate can be driven
    deterministically.  ``repair_hold_cap_s`` (default 1800, matching the
    bridge default) controls how long an active auto-repair may withhold a
    due critical promotion — pass 0 to disable the hold entirely.
    ``improve_hold_s`` (default 0, matching the bridge default) is how long
    a resolve/de-escalation must be sustained before it is applied.
    """
    client = MagicMock()
    client.post_alerts = AsyncMock()
    log = MagicMock()
    clock = {"now": datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc)}

    def now_fn():
        return clock["now"]

    bridge = AlertmanagerBridge(
        client,
        log_fn=log,
        default_for_seconds=default_for_seconds,
        for_overrides=for_overrides,
        now_fn=now_fn,
        repair_hold_cap_s=repair_hold_cap_s,
        improve_hold_s=improve_hold_s,
    )

    def advance(seconds):
        clock["now"] = clock["now"] + datetime.timedelta(seconds=seconds)

    return bridge, client, log, advance


def _checker(
    status: str = "critical",
    name: str = "Westford Spa",
    checks: List[Dict[str, Any]] | None = None,
    alerting: Dict[str, Any] | None = None,
    repair_state: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    """Build a single resolved-snapshot checker entry."""
    if checks is None:
        if status == "ok":
            checks = [{"name": "Gateway Ping", "status": "ok", "detail": "5ms"}]
        else:
            checks = [{"name": "Gateway Ping", "status": status, "detail": "timeout"}]
    return {
        "name": name,
        "status": status,
        "checks": checks,
        "alerting": alerting or {},
        "repair_state": repair_state or {},
    }


def _batches(client: MagicMock) -> List[List[Dict[str, Any]]]:
    """All alert batches posted so far (one list per post_alerts await)."""
    return [c.args[0] for c in client.post_alerts.await_args_list]


def _split_alerting() -> Dict[str, Any]:
    """The fixed owner-condition contract used by scoped health checkers."""
    return {
        "conditions": {
            "physical": {
                "alertname": "CigarsUnhealthy",
                "labels": {"scope": "host"},
            },
            "technical": {"alertname": "CigarsTelemetryFailure"},
        },
    }


def _split_checker(checks: List[Dict[str, Any]]) -> Dict[str, Any]:
    """A resolved Cigar checker whose bridge splits result categories."""
    return _checker(
        "critical",
        name="Cigars",
        checks=checks,
        alerting=_split_alerting(),
    )


# ---------------------------------------------------------------------------
# Tests — Raising alerts
# ---------------------------------------------------------------------------

class TestRaise:
    def test_critical_posts_one_alert_with_labels_and_annotations(self):
        bridge, client, _log = _make_bridge()

        _run(bridge.sync({"spa": _checker("critical")}))

        client.post_alerts.assert_awaited_once()
        batch = _batches(client)[0]
        assert len(batch) == 1
        alert = batch[0]
        assert alert["labels"] == {
            "alertname": "WestfordSpaUnhealthy",
            "severity": "critical",
            "source": SOURCE_LABEL,
            "checker": "spa",
        }
        assert alert["labels"]["source"] == "appdaemon-health-check"
        assert alert["annotations"]["summary"] == "Westford Spa health check is critical"
        assert alert["annotations"]["description"] == "Gateway Ping: timeout"
        assert alert.get("startsAt")
        assert "endsAt" not in alert
        assert "spa" in bridge.active_alerts

    def test_warning_maps_to_warning_severity(self):
        bridge, client, _log = _make_bridge()

        _run(bridge.sync({"spa": _checker("warning")}))

        alert = _batches(client)[0][0]
        assert alert["labels"]["severity"] == "warning"

    def test_degraded_maps_to_warning_severity(self):
        bridge, client, _log = _make_bridge()

        _run(bridge.sync({"spa": _checker("degraded")}))

        alert = _batches(client)[0][0]
        assert alert["labels"]["severity"] == "warning"

    def test_ok_does_not_post(self):
        bridge, client, _log = _make_bridge()

        _run(bridge.sync({"spa": _checker("ok")}))

        client.post_alerts.assert_not_awaited()
        assert bridge.active_alerts == {}

    def test_unknown_does_not_post(self):
        bridge, client, _log = _make_bridge()

        _run(bridge.sync({"spa": _checker("unknown")}))

        client.post_alerts.assert_not_awaited()
        assert bridge.active_alerts == {}


# ---------------------------------------------------------------------------
# Tests — Resolving alerts
# ---------------------------------------------------------------------------

class TestResolve:
    def test_critical_to_ok_posts_resolve(self):
        bridge, client, _log = _make_bridge()
        _run(bridge.sync({"spa": _checker("critical")}))
        firing = _batches(client)[0][0]
        original_starts_at = firing["startsAt"]
        original_labels = dict(firing["labels"])
        client.post_alerts.reset_mock()

        _run(bridge.sync({"spa": _checker("ok")}))

        client.post_alerts.assert_awaited_once()
        batch = _batches(client)[0]
        assert len(batch) == 1
        resolved = batch[0]
        assert resolved["labels"] == original_labels
        assert resolved["startsAt"] == original_starts_at
        assert resolved.get("endsAt")
        assert "spa" not in bridge.active_alerts

    def test_checker_missing_from_snapshot_keeps_alert(self):
        bridge, client, _log = _make_bridge()
        _run(bridge.sync({"spa": _checker("critical")}))
        client.post_alerts.reset_mock()

        # spa vanished from the snapshot entirely — a dead checker must
        # stay visible, not silently resolve.
        _run(bridge.sync({"other": _checker("ok", name="Other")}))

        client.post_alerts.assert_not_awaited()
        assert "spa" in bridge.active_alerts


# ---------------------------------------------------------------------------
# Tests — Severity escalation (label identity change)
# ---------------------------------------------------------------------------

class TestEscalation:
    def test_warning_to_critical_resolves_old_and_raises_new_in_one_batch(self):
        bridge, client, _log = _make_bridge()

        # Note: _resolved_copy evaluates the .get() default eagerly, so the
        # second sync consumes 3 timestamps (discarded default, endsAt,
        # fresh startsAt) — provide enough values for all calls.
        with patch(
            f"{_MOD}._utcnow_iso", side_effect=["T1", "T2", "T3", "T4", "T5"]
        ):
            _run(bridge.sync({"spa": _checker("warning")}))
            client.post_alerts.reset_mock()
            _run(bridge.sync({"spa": _checker("critical")}))

        client.post_alerts.assert_awaited_once()
        batch = _batches(client)[0]
        assert len(batch) == 2

        resolved, fresh = batch
        # Resolve of the OLD label set, with the old startsAt and endsAt set.
        assert resolved["labels"]["severity"] == "warning"
        assert resolved["startsAt"] == "T1"
        assert resolved.get("endsAt")
        # Fresh alert with the new labels and a NEW startsAt, still firing.
        assert fresh["labels"]["severity"] == "critical"
        assert fresh.get("startsAt")
        assert fresh["startsAt"] != resolved["startsAt"]
        assert "endsAt" not in fresh

        assert bridge.active_alerts["spa"]["labels"]["severity"] == "critical"


# ---------------------------------------------------------------------------
# Tests — Per-checker alerting config
# ---------------------------------------------------------------------------

class TestAlertingConfig:
    def test_disabled_never_fires(self):
        bridge, client, _log = _make_bridge()

        _run(bridge.sync({"spa": _checker("critical", alerting={"enabled": False})}))

        client.post_alerts.assert_not_awaited()
        assert bridge.active_alerts == {}

    def test_disabling_resolves_already_active_alert(self):
        bridge, client, _log = _make_bridge()
        _run(bridge.sync({"spa": _checker("critical")}))
        client.post_alerts.reset_mock()

        # Checker still critical, but alerting got disabled → desired is
        # None, so the active alert is resolved.
        _run(bridge.sync({"spa": _checker("critical", alerting={"enabled": False})}))

        client.post_alerts.assert_awaited_once()
        batch = _batches(client)[0]
        assert len(batch) == 1
        assert batch[0].get("endsAt")
        assert batch[0]["labels"]["alertname"] == "WestfordSpaUnhealthy"
        assert "spa" not in bridge.active_alerts

    def test_alertname_override_used(self):
        bridge, client, _log = _make_bridge()

        _run(
            bridge.sync(
                {
                    "protect": _checker(
                        "critical",
                        name="UniFi Protect",
                        alerting={"alertname": "ProtectEventStreamFrozen"},
                    )
                }
            )
        )

        alert = _batches(client)[0][0]
        assert alert["labels"]["alertname"] == "ProtectEventStreamFrozen"
        assert alert["labels"]["checker"] == "protect"


class TestConditionAlerts:
    """Physical/technical streams keep one UI checker but alert independently."""

    def test_mixed_failures_raise_two_independent_alerts(self):
        bridge, client, _log = _make_bridge()
        checker = _split_checker([
            {
                "name": "Tupperdor 01",
                "status": "critical",
                "detail": "humidity: 75.0 (above critical 74)",
                "alert_category": "physical",
            },
            {
                "name": "Jar 01",
                "status": "critical",
                "detail": "state: unavailable",
                "alert_category": "technical",
            },
        ])

        _run(bridge.sync({"cigar_humidity": checker}))

        batch = _batches(client)[0]
        assert {a["labels"]["alertname"] for a in batch} == {
            "CigarsUnhealthy", "CigarsTelemetryFailure"
        }
        physical = next(a for a in batch if a["labels"]["alertname"] == "CigarsUnhealthy")
        technical = next(a for a in batch if a["labels"]["alertname"] == "CigarsTelemetryFailure")
        assert physical["labels"]["scope"] == "host"
        assert "scope" not in technical["labels"]
        assert ("cigar_humidity", "physical") in bridge.active_alerts
        assert ("cigar_humidity", "technical") in bridge.active_alerts

    def test_condition_recovery_resolves_only_its_own_stream(self):
        bridge, client, _log = _make_bridge()
        both = _split_checker([
            {"name": "Humidity", "status": "critical", "detail": "75%", "alert_category": "physical"},
            {"name": "Sensor", "status": "critical", "detail": "unavailable", "alert_category": "technical"},
        ])
        _run(bridge.sync({"cigar_humidity": both}))
        client.post_alerts.reset_mock()

        technical_only = _split_checker([
            {"name": "Humidity", "status": "ok", "detail": "65%", "alert_category": "physical"},
            {"name": "Sensor", "status": "critical", "detail": "unavailable", "alert_category": "technical"},
        ])
        _run(bridge.sync({"cigar_humidity": technical_only}))

        (batch,) = _batches(client)
        assert len(batch) == 1
        assert batch[0]["labels"]["alertname"] == "CigarsUnhealthy"
        assert "endsAt" in batch[0]
        assert ("cigar_humidity", "physical") not in bridge.active_alerts
        assert ("cigar_humidity", "technical") in bridge.active_alerts

    def test_category_change_drops_old_pending_and_starts_new_gate(self):
        bridge, client, _log, advance = _make_gated_bridge({"critical": 300})
        physical = _split_checker([
            {"name": "Humidity", "status": "critical", "detail": "75%", "alert_category": "physical"},
        ])
        _run(bridge.sync({"cigar_humidity": physical}))
        assert ("cigar_humidity", "physical") in bridge.pending_alerts

        technical = _split_checker([
            {"name": "Humidity", "status": "critical", "detail": "unavailable", "alert_category": "technical"},
        ])
        advance(300)
        _run(bridge.sync({"cigar_humidity": technical}))
        assert ("cigar_humidity", "physical") not in bridge.pending_alerts
        assert ("cigar_humidity", "technical") in bridge.pending_alerts
        client.post_alerts.assert_not_awaited()

        advance(300)
        _run(bridge.sync({"cigar_humidity": technical}))
        (batch,) = _batches(client)
        assert batch[0]["labels"]["alertname"] == "CigarsTelemetryFailure"

    def test_streams_keep_severity_gates_and_recovery_holds_independent(self):
        bridge, client, _log, advance = _make_gated_bridge(
            {"critical": 300, "warning": 600}, improve_hold_s=900
        )
        mixed = _split_checker([
            {
                "name": "Humidity",
                "status": "critical",
                "detail": "75%",
                "alert_category": "physical",
            },
            {
                "name": "Sensor",
                "status": "warning",
                "detail": "intermittent telemetry",
                "alert_category": "technical",
            },
        ])

        # The two streams begin pending at the same report but honor their
        # own severity-specific gates.
        _run(bridge.sync({"cigar_humidity": mixed}))
        assert set(bridge.pending_alerts) == {
            ("cigar_humidity", "physical"),
            ("cigar_humidity", "technical"),
        }

        advance(300)
        _run(bridge.sync({"cigar_humidity": mixed}))
        assert ("cigar_humidity", "physical") in bridge.active_alerts
        assert ("cigar_humidity", "technical") in bridge.pending_alerts
        assert _batches(client)[0][0]["labels"]["severity"] == "critical"

        physical_recovered = _split_checker([
            {
                "name": "Humidity",
                "status": "ok",
                "detail": "65%",
                "alert_category": "physical",
            },
            {
                "name": "Sensor",
                "status": "warning",
                "detail": "intermittent telemetry",
                "alert_category": "technical",
            },
        ])
        advance(300)
        _run(bridge.sync({"cigar_humidity": physical_recovered}))
        assert ("cigar_humidity", "physical") in bridge.active_alerts
        assert ("cigar_humidity", "technical") in bridge.active_alerts
        assert _batches(client)[1][0]["labels"]["severity"] == "warning"

        # The physical recovery is held independently; the technical stream
        # remains firing rather than being resolved with it.
        advance(900)
        _run(bridge.sync({"cigar_humidity": physical_recovered}))
        resolution = _batches(client)[2][0]
        assert resolution["labels"]["alertname"] == "CigarsUnhealthy"
        assert "endsAt" in resolution
        assert ("cigar_humidity", "physical") not in bridge.active_alerts
        assert ("cigar_humidity", "technical") in bridge.active_alerts

    def test_ups_condition_uses_original_checker_override_immediately(self):
        bridge, client, _log, _advance = _make_gated_bridge(
            {"critical": 300}, for_overrides={"ups": {"critical": 0}}
        )
        checker = _checker(
            "critical",
            name="UPS",
            checks=[
                {"name": "APC Battery", "status": "critical", "detail": "40%", "alert_category": "physical"},
                {"name": "APC Load", "status": "critical", "detail": "unavailable", "alert_category": "technical"},
            ],
            alerting={
                "conditions": {
                    "physical": {"alertname": "UPSUnhealthy", "labels": {"scope": "host"}},
                    "technical": {"alertname": "UPSTelemetryFailure"},
                }
            },
        )

        _run(bridge.sync({"ups": checker}))

        assert ("ups", "physical") in bridge.active_alerts
        assert ("ups", "technical") in bridge.active_alerts
        assert bridge.pending_alerts == {}
        assert len(_batches(client)[0]) == 2

    def test_mute_and_forget_clear_all_condition_streams(self):
        bridge, client, _log = _make_bridge()
        firing = _split_checker([
            {"name": "Humidity", "status": "critical", "detail": "75%", "alert_category": "physical"},
            {"name": "Sensor", "status": "critical", "detail": "unavailable", "alert_category": "technical"},
        ])
        _run(bridge.sync({"cigar_humidity": firing}))
        client.post_alerts.reset_mock()

        muted = dict(firing)
        muted["alerting"] = {**firing["alerting"], "enabled": False}
        _run(bridge.sync({"cigar_humidity": muted}))
        (mute_batch,) = _batches(client)
        assert len(mute_batch) == 2
        assert all("endsAt" in alert for alert in mute_batch)
        assert bridge.active_alerts == {}

        client.post_alerts.reset_mock()
        _run(bridge.sync({"cigar_humidity": firing}))
        _run(bridge.forget("cigar_humidity", "checker removed"))
        assert bridge.active_alerts == {}
        assert bridge.pending_alerts == {}
        forget_batch = _batches(client)[-1]
        assert len(forget_batch) == 2
        assert all("endsAt" in alert for alert in forget_batch)

    def test_mute_bypasses_improvement_hold_for_every_condition(self):
        bridge, client, _log, _advance = _make_gated_bridge(
            {}, improve_hold_s=900
        )
        firing = _split_checker([
            {"name": "Humidity", "status": "critical", "detail": "75%", "alert_category": "physical"},
            {"name": "Sensor", "status": "critical", "detail": "unavailable", "alert_category": "technical"},
        ])
        _run(bridge.sync({"cigar_humidity": firing}))
        client.post_alerts.reset_mock()

        muted = dict(firing)
        muted["alerting"] = {**firing["alerting"], "enabled": False}
        _run(bridge.sync({"cigar_humidity": muted}))

        (batch,) = _batches(client)
        assert len(batch) == 2
        assert all("endsAt" in alert for alert in batch)
        assert bridge.active_alerts == {}
        assert bridge.pending_alerts == {}

    @pytest.mark.parametrize(
        "conditions",
        [
            {"physical": {"alertname": "bad"}},
            {
                "physical": {
                    "alertname": "CigarsUnhealthy",
                    "labels": {"scope": "host", "severity": "warning"},
                },
                "technical": {"alertname": "CigarsTelemetryFailure"},
            },
            {
                "physical": {
                    "alertname": "CigarsUnhealthy",
                    "labels": {"scope": "host"},
                },
                "technical": {
                    "alertname": "CigarsTelemetryFailure",
                    "labels": {"scope": "host"},
                },
            },
        ],
    )
    def test_invalid_conditions_fail_open_without_host_scope(self, conditions):
        bridge, client, log = _make_bridge()
        checker = _split_checker([
            {"name": "Humidity", "status": "critical", "detail": "75%", "alert_category": "physical"},
            {"name": "Sensor", "status": "critical", "detail": "unavailable", "alert_category": "technical"},
        ])
        _run(bridge.sync({"cigar_humidity": checker}))
        client.post_alerts.reset_mock()

        invalid = dict(checker)
        invalid["alerting"] = {
            # A malformed condition config must not make this legacy field a
            # responder-suppressing escape hatch.
            "labels": {"scope": "host"},
            "conditions": conditions,
        }
        _run(bridge.sync({"cigar_humidity": invalid}))

        batch = _batches(client)[0]
        firing = [alert for alert in batch if "endsAt" not in alert]
        assert len(firing) == 1
        assert firing[0]["labels"]["alertname"] == "CigarsUnhealthy"
        assert "scope" not in firing[0]["labels"]
        assert "cigar_humidity" in bridge.active_alerts
        assert any("responder-eligible aggregate" in str(call) for call in log.call_args_list)

    def test_bad_category_routes_to_responder_eligible_technical_stream(self):
        bridge, client, log = _make_bridge()
        checker = _split_checker([
            {"name": "Humidity", "status": "critical", "detail": "bad value", "alert_category": "bogus"},
        ])

        _run(bridge.sync({"cigar_humidity": checker}))

        alert = _batches(client)[0][0]
        assert alert["labels"]["alertname"] == "CigarsTelemetryFailure"
        assert "scope" not in alert["labels"]
        assert any("responder-eligible technical" in str(call) for call in log.call_args_list)


# ---------------------------------------------------------------------------
# Tests — default_alertname()
# ---------------------------------------------------------------------------

class TestDefaultAlertname:
    def test_camel_cases_name(self):
        assert default_alertname("Westford Spa", "spa") == "WestfordSpaUnhealthy"

    def test_empty_name_falls_back_to_checker_id(self):
        assert default_alertname("", "spa") == "SpaUnhealthy"

    def test_weird_chars_stripped(self):
        assert (
            default_alertname("fan/attic (2.4GHz)!", "fan")
            == "FanAttic24GHzUnhealthy"
        )

    def test_both_empty_falls_back_to_unknown(self):
        assert default_alertname("", "") == "UnknownCheckerUnhealthy"


# ---------------------------------------------------------------------------
# Tests — Description building
# ---------------------------------------------------------------------------

class TestDescription:
    def _description_for(self, checker: Dict[str, Any]) -> str:
        bridge, client, _log = _make_bridge()
        _run(bridge.sync({"spa": checker}))
        return _batches(client)[0][0]["annotations"]["description"]

    def test_joins_non_ok_checks(self):
        checks = [
            {"name": "Gateway Ping", "status": "critical", "detail": "timeout"},
            {"name": "Overall Connection", "status": "warning", "detail": "flapping"},
            {"name": "Staleness", "status": "ok", "detail": "fresh"},
            {"name": "Dependency", "status": "unknown", "detail": "upstream down"},
        ]
        desc = self._description_for(_checker("critical", checks=checks))
        assert desc == "Gateway Ping: timeout; Overall Connection: flapping"

    def test_check_without_detail_uses_status(self):
        checks = [{"name": "Gateway Ping", "status": "critical", "detail": ""}]
        desc = self._description_for(_checker("critical", checks=checks))
        assert desc == "Gateway Ping: critical"

    def test_fallback_when_no_failing_checks(self):
        checks = [{"name": "Gateway Ping", "status": "ok", "detail": "5ms"}]
        desc = self._description_for(_checker("critical", checks=checks))
        assert desc == "Westford Spa reported critical"

    def test_repair_in_progress_appended(self):
        desc = self._description_for(
            _checker("critical", repair_state={"status": "in_progress"})
        )
        assert desc == "Gateway Ping: timeout; auto-repair in progress"

    def test_repair_failed_with_detail_appended(self):
        desc = self._description_for(
            _checker(
                "critical",
                repair_state={"status": "failed", "detail": "Did not recover after 300s"},
            )
        )
        assert desc == "Gateway Ping: timeout; auto-repair FAILED: Did not recover after 300s"

    def test_repair_failed_without_detail(self):
        desc = self._description_for(
            _checker("critical", repair_state={"status": "failed", "detail": ""})
        )
        assert desc == "Gateway Ping: timeout; auto-repair FAILED"

    def test_truncated_to_600_chars_with_ellipsis(self):
        checks = [
            {"name": "Gateway Ping", "status": "critical", "detail": "x" * 700},
        ]
        desc = self._description_for(_checker("critical", checks=checks))
        assert len(desc) <= 600
        assert desc.endswith("…")
        assert desc.startswith("Gateway Ping: xxx")


# ---------------------------------------------------------------------------
# Tests — Same-identity refresh
# ---------------------------------------------------------------------------

class TestAnnotationRefresh:
    def test_annotations_refresh_without_new_post(self):
        bridge, client, _log = _make_bridge()
        checks_v1 = [{"name": "Gateway Ping", "status": "critical", "detail": "timeout 1s"}]
        _run(bridge.sync({"spa": _checker("critical", checks=checks_v1)}))
        original_starts_at = bridge.active_alerts["spa"]["startsAt"]
        client.post_alerts.reset_mock()

        checks_v2 = [{"name": "Gateway Ping", "status": "critical", "detail": "timeout 9s"}]
        _run(bridge.sync({"spa": _checker("critical", checks=checks_v2)}))

        # Same labels → no post; the re-post timer keeps it alive.
        client.post_alerts.assert_not_awaited()
        active = bridge.active_alerts["spa"]
        assert active["annotations"]["description"] == "Gateway Ping: timeout 9s"
        assert active["startsAt"] == original_starts_at


# ---------------------------------------------------------------------------
# Tests — repost_active()
# ---------------------------------------------------------------------------

class TestRepostActive:
    def test_reposts_all_firing_alerts_without_ends_at(self):
        bridge, client, _log = _make_bridge()
        _run(bridge.sync({
            "spa": _checker("critical"),
            "protect": _checker("warning", name="UniFi Protect"),
        }))
        client.post_alerts.reset_mock()

        _run(bridge.repost_active())

        client.post_alerts.assert_awaited_once()
        batch = _batches(client)[0]
        assert len(batch) == 2
        checkers = {a["labels"]["checker"] for a in batch}
        assert checkers == {"spa", "protect"}
        for alert in batch:
            assert "endsAt" not in alert
            assert alert.get("startsAt")
            # Posted entries are copies, not the live active dicts.
            assert alert is not bridge.active_alerts[alert["labels"]["checker"]]

    def test_no_post_when_nothing_active(self):
        bridge, client, _log = _make_bridge()

        _run(bridge.repost_active())

        client.post_alerts.assert_not_awaited()


class TestIgnoreForOverrides:
    def test_alerting_flag_uses_the_default_gate_not_the_override(self):
        bridge, client, _log, advance = _make_gated_bridge(
            {"critical": 300}, for_overrides={"ups": {"critical": 0}},
        )
        _run(bridge.sync({"ups": _checker(
            "critical", name="UPS", alerting={"ignore_for_overrides": True},
        )}))
        client.post_alerts.assert_not_awaited()
        assert "ups" in bridge.pending_alerts
        advance(300)
        _run(bridge.sync({"ups": _checker(
            "critical", name="UPS", alerting={"ignore_for_overrides": True},
        )}))
        client.post_alerts.assert_awaited_once()

    def test_without_the_flag_the_override_still_wins(self):
        bridge, client, _log, _advance = _make_gated_bridge(
            {"critical": 300}, for_overrides={"ups": {"critical": 0}},
        )
        _run(bridge.sync({"ups": _checker("critical", name="UPS")}))
        client.post_alerts.assert_awaited_once()


class TestForget:
    """forget(): a checker that left the controller for good (hass-sandbox#226)."""

    def test_resolves_a_firing_alert_now_despite_the_improvement_hold(self):
        bridge, client, _log, _advance = _make_gated_bridge({}, improve_hold_s=900)
        _run(bridge.sync({"spa": _checker("critical")}))
        client.post_alerts.reset_mock()

        _run(bridge.forget("spa", "app disabled"))

        (batch,) = _batches(client)
        assert batch[0]["labels"]["checker"] == "spa"
        assert "endsAt" in batch[0]
        assert bridge.active_alerts == {}
        client.post_alerts.reset_mock()
        _run(bridge.repost_active())
        client.post_alerts.assert_not_awaited()

    def test_drops_a_pending_alert_without_posting(self):
        bridge, client, _log, _advance = _make_gated_bridge({"critical": 300})
        _run(bridge.sync({"spa": _checker("critical")}))
        assert "spa" in bridge.pending_alerts

        _run(bridge.forget("spa"))

        assert bridge.pending_alerts == {}
        client.post_alerts.assert_not_awaited()

    def test_unknown_checker_is_a_no_op(self):
        bridge, client, _log = _make_bridge()
        _run(bridge.forget("nobody"))
        client.post_alerts.assert_not_awaited()


# ---------------------------------------------------------------------------
# Tests — Client failure tolerance
# ---------------------------------------------------------------------------

class TestClientFailure:
    def test_sync_does_not_raise_and_alert_stays_active(self):
        bridge, client, log = _make_bridge()
        client.post_alerts = AsyncMock(side_effect=Exception("alertmanager down"))

        # Must not raise.
        _run(bridge.sync({"spa": _checker("critical")}))

        # Unsent raise stays active so the next repost retries it.
        assert "spa" in bridge.active_alerts
        warning_calls = [
            c for c in log.call_args_list if c.kwargs.get("level") == "WARNING"
        ]
        assert len(warning_calls) >= 1

    def test_repost_does_not_raise_and_alert_stays_active(self):
        bridge, client, _log = _make_bridge()
        _run(bridge.sync({"spa": _checker("critical")}))
        client.post_alerts = AsyncMock(side_effect=Exception("alertmanager down"))

        # Must not raise.
        _run(bridge.repost_active())

        assert "spa" in bridge.active_alerts


# ---------------------------------------------------------------------------
# Tests — for-duration gate (flap suppression)
# ---------------------------------------------------------------------------

class TestForSecondsResolution:
    def test_default_by_severity(self):
        bridge, *_ = _make_gated_bridge({"critical": 300, "warning": 600})
        assert bridge._for_seconds("spa", "critical") == 300
        assert bridge._for_seconds("spa", "warning") == 600

    def test_unconfigured_severity_is_zero(self):
        bridge, *_ = _make_gated_bridge({"critical": 300})
        assert bridge._for_seconds("spa", "warning") == 0

    def test_bare_bridge_is_zero(self):
        bridge, _client, _log = _make_bridge()
        assert bridge._for_seconds("spa", "critical") == 0

    def test_override_wins_over_default(self):
        bridge, *_ = _make_gated_bridge(
            {"critical": 300, "warning": 600},
            for_overrides={"ups": {"critical": 0, "warning": 0}},
        )
        assert bridge._for_seconds("ups", "critical") == 0
        assert bridge._for_seconds("ups", "warning") == 0
        # A checker without an override still uses the default.
        assert bridge._for_seconds("spa", "critical") == 300

    def test_partial_override_falls_back_to_default(self):
        bridge, *_ = _make_gated_bridge(
            {"critical": 300, "warning": 600},
            for_overrides={"ups": {"critical": 0}},
        )
        assert bridge._for_seconds("ups", "critical") == 0
        # warning not overridden → default
        assert bridge._for_seconds("ups", "warning") == 600

    def test_non_numeric_config_coerces_to_zero(self):
        bridge, *_ = _make_gated_bridge({"critical": "nope"})
        assert bridge._for_seconds("spa", "critical") == 0


class TestForDurationGate:
    def test_blip_recovering_within_for_never_posts(self):
        bridge, client, _log, advance = _make_gated_bridge({"critical": 300})

        _run(bridge.sync({"spa": _checker("critical")}))
        # Withheld — pending, nothing posted yet.
        client.post_alerts.assert_not_awaited()
        assert "spa" in bridge.pending_alerts
        assert "spa" not in bridge.active_alerts

        advance(60)
        _run(bridge.sync({"spa": _checker("ok")}))

        # Recovered before the for-threshold → suppressed entirely: no raise,
        # and crucially no [RESOLVED] post either.
        client.post_alerts.assert_not_awaited()
        assert bridge.pending_alerts == {}
        assert bridge.active_alerts == {}

    def test_persisting_past_for_promotes_and_posts_once(self):
        bridge, client, _log, advance = _make_gated_bridge({"critical": 300})

        _run(bridge.sync({"spa": _checker("critical")}))
        client.post_alerts.assert_not_awaited()

        advance(300)
        _run(bridge.sync({"spa": _checker("critical")}))

        client.post_alerts.assert_awaited_once()
        batch = _batches(client)[0]
        assert len(batch) == 1
        alert = batch[0]
        assert alert["labels"]["severity"] == "critical"
        assert alert["labels"]["checker"] == "spa"
        assert alert.get("startsAt")
        assert "endsAt" not in alert
        assert "spa" in bridge.active_alerts
        assert "spa" not in bridge.pending_alerts

    def test_stays_pending_below_threshold_then_promotes(self):
        bridge, client, _log, advance = _make_gated_bridge({"critical": 300})

        _run(bridge.sync({"spa": _checker("critical")}))      # t=0   pending
        advance(200)
        _run(bridge.sync({"spa": _checker("critical")}))      # t=200 still pending
        client.post_alerts.assert_not_awaited()
        assert "spa" in bridge.pending_alerts

        advance(100)                                          # t=300
        _run(bridge.sync({"spa": _checker("critical")}))      # promote
        client.post_alerts.assert_awaited_once()
        assert "spa" in bridge.active_alerts

    def test_for_zero_posts_immediately(self):
        bridge, client, _log, _advance = _make_gated_bridge({"critical": 0})

        _run(bridge.sync({"spa": _checker("critical")}))

        client.post_alerts.assert_awaited_once()
        assert "spa" in bridge.active_alerts
        assert bridge.pending_alerts == {}

    def test_per_checker_override_pages_now_while_others_wait(self):
        bridge, client, _log, _advance = _make_gated_bridge(
            {"critical": 300},
            for_overrides={"ups": {"critical": 0}},
        )

        _run(
            bridge.sync(
                {
                    "ups": _checker("critical", name="UPS"),
                    "spa": _checker("critical"),
                }
            )
        )

        # UPS pages immediately; spa is withheld pending.
        client.post_alerts.assert_awaited_once()
        batch = _batches(client)[0]
        assert len(batch) == 1
        assert batch[0]["labels"]["checker"] == "ups"
        assert "ups" in bridge.active_alerts
        assert "spa" in bridge.pending_alerts
        assert "spa" not in bridge.active_alerts

    def test_warning_uses_its_own_longer_for(self):
        bridge, client, _log, advance = _make_gated_bridge(
            {"critical": 300, "warning": 600}
        )

        _run(bridge.sync({"spa": _checker("warning")}))       # t=0   pending
        advance(300)
        _run(bridge.sync({"spa": _checker("warning")}))       # t=300 < 600 → pending
        client.post_alerts.assert_not_awaited()

        advance(300)                                          # t=600
        _run(bridge.sync({"spa": _checker("warning")}))       # promote
        client.post_alerts.assert_awaited_once()
        assert bridge.active_alerts["spa"]["labels"]["severity"] == "warning"

    def test_escalation_while_pending_uses_new_severity_for(self):
        # Pending as warning (for=600); escalates to critical (for=300) after
        # 300s → promotes immediately under the shorter critical threshold.
        bridge, client, _log, advance = _make_gated_bridge(
            {"critical": 300, "warning": 600}
        )

        _run(bridge.sync({"spa": _checker("warning")}))       # t=0 pending(warning)
        advance(300)
        _run(bridge.sync({"spa": _checker("critical")}))      # t=300, crit for=300

        client.post_alerts.assert_awaited_once()
        alert = _batches(client)[0][0]
        assert alert["labels"]["severity"] == "critical"
        assert "spa" in bridge.active_alerts
        assert "spa" not in bridge.pending_alerts

    def test_repost_ignores_pending_alerts(self):
        bridge, client, _log, _advance = _make_gated_bridge({"critical": 300})
        _run(bridge.sync({"spa": _checker("critical")}))      # pending only
        client.post_alerts.reset_mock()

        _run(bridge.repost_active())

        # Nothing is active yet, so the keep-alive re-post does nothing.
        client.post_alerts.assert_not_awaited()
        assert "spa" in bridge.pending_alerts

    def test_disabled_alerting_drops_pending_without_post(self):
        bridge, client, _log, _advance = _make_gated_bridge({"critical": 300})
        _run(bridge.sync({"spa": _checker("critical")}))      # pending
        assert "spa" in bridge.pending_alerts

        _run(bridge.sync({"spa": _checker("critical", alerting={"enabled": False})}))

        # desired becomes None → pending dropped, nothing posted.
        client.post_alerts.assert_not_awaited()
        assert bridge.pending_alerts == {}
        assert bridge.active_alerts == {}


# ---------------------------------------------------------------------------
# Tests — Escalation for-duration gate (warning firing → critical)
# ---------------------------------------------------------------------------

def _drive_warning_firing(bridge, client, advance, checker_id="spa"):
    """Drive ``checker_id`` to a firing warning alert.

    Assumes a warning for-gate of 600s (the value used by every escalation
    test below): pending on the first sync, promoted to firing after 600s.
    """
    _run(bridge.sync({checker_id: _checker("warning")}))   # t=0   pending
    advance(600)
    _run(bridge.sync({checker_id: _checker("warning")}))   # t=600 promote


class TestEscalationGate:
    def test_firing_warning_annotations_stay_fresh_while_escalation_pending(self):
        """During a pending escalation the still-firing warning's annotations
        refresh each sync, so reposts carry the current failing checks."""
        bridge, client, _log, advance = _make_gated_bridge(
            {"critical": 300, "warning": 600}
        )
        _drive_warning_firing(bridge, client, advance)

        checks = [
            {"name": "Gateway Ping", "status": "critical", "detail": "timeout 9s"}
        ]
        _run(bridge.sync({"spa": _checker("critical", checks=checks)}))

        assert "spa" in bridge.pending_alerts
        active = bridge.active_alerts["spa"]
        assert active["labels"]["severity"] == "warning"
        assert active["annotations"]["description"] == "Gateway Ping: timeout 9s"

    def test_escalation_withheld_pending_while_warning_stays_firing(self):
        """A warning→critical escalation is withheld pending: no post, the
        warning keeps firing, and the checker enters pending_alerts."""
        bridge, client, _log, advance = _make_gated_bridge(
            {"critical": 300, "warning": 600}
        )
        _drive_warning_firing(bridge, client, advance)
        assert bridge.active_alerts["spa"]["labels"]["severity"] == "warning"
        client.post_alerts.reset_mock()

        _run(bridge.sync({"spa": _checker("critical")}))

        client.post_alerts.assert_not_awaited()
        assert bridge.active_alerts["spa"]["labels"]["severity"] == "warning"
        assert "spa" in bridge.pending_alerts

    def test_escalation_promotes_after_threshold_resolving_warning(self):
        """Once the critical escalation is sustained for its for-duration the
        warning is resolved and the critical raised in one 2-alert batch."""
        bridge, client, _log, advance = _make_gated_bridge(
            {"critical": 300, "warning": 600}
        )
        _drive_warning_firing(bridge, client, advance)

        _run(bridge.sync({"spa": _checker("critical")}))      # escalation pending
        client.post_alerts.reset_mock()
        advance(300)
        _run(bridge.sync({"spa": _checker("critical")}))      # promote

        client.post_alerts.assert_awaited_once()
        batch = _batches(client)[0]
        assert len(batch) == 2
        resolved, fresh = batch
        # Resolved copy of the firing warning.
        assert resolved["labels"]["severity"] == "warning"
        assert resolved.get("endsAt")
        # Fresh critical — still firing, new startsAt, no endsAt.
        assert fresh["labels"]["severity"] == "critical"
        assert fresh.get("startsAt")
        assert "endsAt" not in fresh

        assert bridge.active_alerts["spa"]["labels"]["severity"] == "critical"
        assert bridge.pending_alerts == {}

    def test_de_escalation_before_threshold_drops_pending_and_new_window(self):
        """De-escalating back to warning before promotion drops the pending
        escalation with no post; a later critical opens a NEW pending window
        (a short advance under threshold does not promote)."""
        bridge, client, _log, advance = _make_gated_bridge(
            {"critical": 300, "warning": 600}
        )
        _drive_warning_firing(bridge, client, advance)
        client.post_alerts.reset_mock()

        # Escalate to critical → pending.
        _run(bridge.sync({"spa": _checker("critical")}))
        assert "spa" in bridge.pending_alerts

        # Fall back to warning before the threshold → pending dropped.
        _run(bridge.sync({"spa": _checker("warning")}))
        client.post_alerts.assert_not_awaited()
        assert "spa" not in bridge.pending_alerts
        assert bridge.active_alerts["spa"]["labels"]["severity"] == "warning"

        # Re-escalate → brand-new pending window; a short advance under the
        # critical for-duration must not promote.
        _run(bridge.sync({"spa": _checker("critical")}))
        assert "spa" in bridge.pending_alerts
        advance(200)
        _run(bridge.sync({"spa": _checker("critical")}))

        client.post_alerts.assert_not_awaited()
        assert "spa" in bridge.pending_alerts
        assert bridge.active_alerts["spa"]["labels"]["severity"] == "warning"

    def test_de_escalation_is_immediate_no_pending(self):
        """critical firing → warning applies immediately: one 2-alert batch
        (resolve critical + raise warning), no pending phase."""
        bridge, client, _log, advance = _make_gated_bridge(
            {"critical": 300, "warning": 600}
        )
        # Promote to a firing critical first.
        _run(bridge.sync({"spa": _checker("critical")}))      # pending
        advance(300)
        _run(bridge.sync({"spa": _checker("critical")}))      # firing critical
        assert bridge.active_alerts["spa"]["labels"]["severity"] == "critical"
        client.post_alerts.reset_mock()

        _run(bridge.sync({"spa": _checker("warning")}))

        client.post_alerts.assert_awaited_once()
        batch = _batches(client)[0]
        assert len(batch) == 2
        resolved, fresh = batch
        assert resolved["labels"]["severity"] == "critical"
        assert resolved.get("endsAt")
        assert fresh["labels"]["severity"] == "warning"
        assert "endsAt" not in fresh
        assert bridge.active_alerts["spa"]["labels"]["severity"] == "warning"
        assert "spa" not in bridge.pending_alerts

    def test_recovery_while_escalation_pending_resolves_only_warning(self):
        """A checker that recovers to ok while a critical escalation is pending
        posts a single resolve for the firing warning; pending and active clear."""
        bridge, client, _log, advance = _make_gated_bridge(
            {"critical": 300, "warning": 600}
        )
        _drive_warning_firing(bridge, client, advance)

        _run(bridge.sync({"spa": _checker("critical")}))      # escalation pending
        assert "spa" in bridge.pending_alerts
        client.post_alerts.reset_mock()

        _run(bridge.sync({"spa": _checker("ok")}))

        client.post_alerts.assert_awaited_once()
        batch = _batches(client)[0]
        assert len(batch) == 1
        resolved = batch[0]
        assert resolved["labels"]["severity"] == "warning"
        assert resolved.get("endsAt")
        assert bridge.pending_alerts == {}
        assert bridge.active_alerts == {}

    # Bullet 6 (bare bridge / for=0: warning→critical re-raises immediately) is
    # covered by TestEscalation.test_warning_to_critical_resolves_old_and_raises
    # _new_in_one_batch above — intentionally not duplicated here.


# ---------------------------------------------------------------------------
# Tests — Repair hold (withhold critical promotion while auto-repair runs)
# ---------------------------------------------------------------------------

class TestRepairHold:
    def test_critical_held_while_repair_in_progress(self):
        """A due critical promotion is withheld while auto-repair is
        in_progress: still pending, nothing posted, past the for-threshold."""
        bridge, client, _log, advance = _make_gated_bridge({"critical": 300})
        rc = {"status": "in_progress"}

        _run(bridge.sync({"spa": _checker("critical", repair_state=rc)}))  # pending
        assert "spa" in bridge.pending_alerts
        client.post_alerts.assert_not_awaited()

        advance(300)
        _run(bridge.sync({"spa": _checker("critical", repair_state=rc)}))  # held

        client.post_alerts.assert_not_awaited()
        assert "spa" in bridge.pending_alerts
        assert "spa" not in bridge.active_alerts

    def test_hold_released_once_cap_reached(self):
        """Once total pending time reaches repair_hold_cap_s (1800s default) the
        critical promotes even though repair is still in_progress."""
        bridge, client, _log, advance = _make_gated_bridge({"critical": 300})
        rc = {"status": "in_progress"}

        _run(bridge.sync({"spa": _checker("critical", repair_state=rc)}))  # t=0 pending
        advance(300)
        _run(bridge.sync({"spa": _checker("critical", repair_state=rc)}))  # t=300 held
        client.post_alerts.assert_not_awaited()

        advance(1500)  # total pending elapsed = 1800 == cap
        _run(bridge.sync({"spa": _checker("critical", repair_state=rc)}))  # promote

        client.post_alerts.assert_awaited_once()
        batch = _batches(client)[0]
        assert len(batch) == 1
        assert batch[0]["labels"]["severity"] == "critical"
        assert "spa" in bridge.active_alerts
        assert "spa" not in bridge.pending_alerts

    def test_success_holds_then_recovery_suppresses_no_page(self):
        """The 2026-07-09 race: repair reports success one report before the
        checker's recovered (ok) status lands.  The hold must cover ``success``
        so the pending critical is not promoted on the stale critical snapshot
        — then the recovered report suppresses it with no page."""
        bridge, client, _log, advance = _make_gated_bridge({"critical": 300})

        _run(bridge.sync({
            "spa": _checker("critical", repair_state={"status": "in_progress"})
        }))  # pending
        advance(300)
        # Repair flips to success, but the checker snapshot is still the stale
        # 'critical' (its ok status rides the next report).  Must NOT promote.
        _run(bridge.sync({
            "spa": _checker("critical", repair_state={"status": "success"})
        }))
        client.post_alerts.assert_not_awaited()
        assert "spa" in bridge.pending_alerts
        assert "spa" not in bridge.active_alerts

        # Next report: checker actually recovered → pending dropped, no page.
        _run(bridge.sync({"spa": _checker("ok")}))
        client.post_alerts.assert_not_awaited()
        assert bridge.pending_alerts == {}
        assert bridge.active_alerts == {}

    def test_illusory_success_still_pages_at_cap(self):
        """A success that doesn't actually recover (checker stays critical)
        must not be held forever — the cap still forces the page."""
        bridge, client, _log, advance = _make_gated_bridge({"critical": 300})
        rc = {"status": "success"}

        _run(bridge.sync({"spa": _checker("critical", repair_state=rc)}))  # pending
        advance(300)
        _run(bridge.sync({"spa": _checker("critical", repair_state=rc)}))  # held
        client.post_alerts.assert_not_awaited()

        advance(1500)  # total pending == cap (1800s)
        _run(bridge.sync({"spa": _checker("critical", repair_state=rc)}))  # promote
        client.post_alerts.assert_awaited_once()
        assert "spa" in bridge.active_alerts

    def test_failed_repair_releases_hold_at_threshold(self):
        """A repair that fails releases the hold: the critical promotes at the
        for-threshold on the report where repair status becomes failed."""
        bridge, client, _log, advance = _make_gated_bridge({"critical": 300})

        _run(
            bridge.sync(
                {"spa": _checker("critical", repair_state={"status": "pending"})}
            )
        )  # pending
        advance(300)
        _run(
            bridge.sync(
                {"spa": _checker("critical", repair_state={"status": "failed"})}
            )
        )  # promote — repair no longer active

        client.post_alerts.assert_awaited_once()
        assert "spa" in bridge.active_alerts
        assert "spa" not in bridge.pending_alerts

    def test_warning_is_not_held_by_repair(self):
        """The repair hold only applies to critical: a warning promotes on
        schedule even while repair is in_progress."""
        bridge, client, _log, advance = _make_gated_bridge(
            {"critical": 300, "warning": 600}
        )
        rc = {"status": "in_progress"}

        _run(bridge.sync({"spa": _checker("warning", repair_state=rc)}))  # pending
        advance(600)
        _run(bridge.sync({"spa": _checker("warning", repair_state=rc)}))  # promote

        client.post_alerts.assert_awaited_once()
        assert bridge.active_alerts["spa"]["labels"]["severity"] == "warning"
        assert "spa" not in bridge.pending_alerts

    def test_recovery_while_held_never_posts(self):
        """A checker held by an active repair that then recovers to ok never
        pages: no post at all, pending cleared."""
        bridge, client, _log, advance = _make_gated_bridge({"critical": 300})
        rc = {"status": "in_progress"}

        _run(bridge.sync({"spa": _checker("critical", repair_state=rc)}))  # pending
        advance(300)
        _run(bridge.sync({"spa": _checker("critical", repair_state=rc)}))  # held
        _run(bridge.sync({"spa": _checker("ok")}))                         # recover

        client.post_alerts.assert_not_awaited()
        assert bridge.pending_alerts == {}
        assert bridge.active_alerts == {}

    def test_cap_zero_disables_hold(self):
        """repair_hold_cap_s=0 disables the hold entirely: the critical
        promotes at the for-threshold even with repair in_progress."""
        bridge, client, _log, advance = _make_gated_bridge(
            {"critical": 300}, repair_hold_cap_s=0
        )
        rc = {"status": "in_progress"}

        _run(bridge.sync({"spa": _checker("critical", repair_state=rc)}))  # pending
        advance(300)
        _run(bridge.sync({"spa": _checker("critical", repair_state=rc)}))  # promote

        client.post_alerts.assert_awaited_once()
        assert "spa" in bridge.active_alerts
        assert "spa" not in bridge.pending_alerts

    def test_for_zero_override_raises_immediately_despite_repair(self):
        """A checker with a for=0 override never enters the pending gate, so it
        can never be held — it raises immediately even with repair in_progress."""
        bridge, client, _log, _advance = _make_gated_bridge(
            {"critical": 300}, for_overrides={"x": {"critical": 0}}
        )
        rc = {"status": "in_progress"}

        _run(bridge.sync({"x": _checker("critical", repair_state=rc)}))

        client.post_alerts.assert_awaited_once()
        assert "x" in bridge.active_alerts
        assert "x" not in bridge.pending_alerts


# ---------------------------------------------------------------------------
# Tests — Improvement hold (resolve / de-escalation hysteresis)
# ---------------------------------------------------------------------------

class TestImprovementHold:
    """``alert_improve_hold_s`` — the mirror image of the for-duration gate.

    ``send_resolved: true`` on the Pushover receiver makes every resolve a
    page, so an oscillating checker paged twice per flap (2026-08-30/31: one
    flapping Wi-Fi fan = 18 pages overnight).  Holding the improvement until
    it is sustained turns a whole flapping incident into one FIRING page and
    one RESOLVED page.
    """

    def _hold_bridge(self, improve_hold_s=900):
        # for=0 so the alert fires on the first sync; the hold is what these
        # tests drive.
        return _make_gated_bridge(
            {"critical": 0, "warning": 0}, improve_hold_s=improve_hold_s
        )

    def test_default_bridge_has_no_hold(self):
        bridge, _client, _log = _make_bridge()
        assert bridge._improve_hold_s == 0

    def test_bad_hold_config_coerces_to_zero(self):
        for bad in ("nope", -30, None):
            bridge, *_ = _make_gated_bridge({"critical": 0}, improve_hold_s=bad)
            assert bridge._improve_hold_s == 0, f"improve_hold_s={bad!r}"

    def test_hold_zero_resolves_immediately(self):
        """The default is exactly the old act-immediately behaviour."""
        bridge, client, _log, _advance = self._hold_bridge(improve_hold_s=0)
        _run(bridge.sync({"spa": _checker("critical")}))
        client.post_alerts.reset_mock()

        _run(bridge.sync({"spa": _checker("ok")}))

        client.post_alerts.assert_awaited_once()
        batch = _batches(client)[0]
        assert len(batch) == 1
        assert batch[0].get("endsAt")
        assert bridge.active_alerts == {}

    def test_resolve_withheld_until_sustained_then_posted_once(self):
        bridge, client, _log, advance = self._hold_bridge()
        _run(bridge.sync({"spa": _checker("critical")}))       # fires
        client.post_alerts.reset_mock()

        _run(bridge.sync({"spa": _checker("ok")}))             # t=0 hold opens
        client.post_alerts.assert_not_awaited()
        assert bridge.active_alerts["spa"]["labels"]["severity"] == "critical"

        advance(600)
        _run(bridge.sync({"spa": _checker("ok")}))             # t=600 < 900
        client.post_alerts.assert_not_awaited()
        assert "spa" in bridge.active_alerts

        advance(300)
        _run(bridge.sync({"spa": _checker("ok")}))             # t=900 → apply

        client.post_alerts.assert_awaited_once()
        batch = _batches(client)[0]
        assert len(batch) == 1
        assert batch[0]["labels"]["severity"] == "critical"
        assert batch[0].get("endsAt")
        assert bridge.active_alerts == {}

        # ...and exactly once — later ok syncs post nothing.
        client.post_alerts.reset_mock()
        advance(900)
        _run(bridge.sync({"spa": _checker("ok")}))
        client.post_alerts.assert_not_awaited()

    def test_flap_inside_the_window_never_posts_again(self):
        """critical → ok → critical inside the hold: the improvement is
        discarded, so the original FIRING page is all that ever went out."""
        bridge, client, _log, advance = self._hold_bridge()
        _run(bridge.sync({"spa": _checker("critical")}))
        assert len(_batches(client)) == 1
        client.post_alerts.reset_mock()

        for _ in range(3):                       # 30 min of oscillation
            advance(300)
            _run(bridge.sync({"spa": _checker("ok")}))
            advance(300)
            _run(bridge.sync({"spa": _checker("critical")}))

        client.post_alerts.assert_not_awaited()
        assert bridge.active_alerts["spa"]["labels"]["severity"] == "critical"

        # Once the flapping really stops, one resolve — and only one.
        _run(bridge.sync({"spa": _checker("ok")}))      # window restarts here
        advance(900)
        _run(bridge.sync({"spa": _checker("ok")}))

        client.post_alerts.assert_awaited_once()
        assert _batches(client)[0][0].get("endsAt")
        assert bridge.active_alerts == {}

    def test_de_escalation_held_then_applied(self):
        """critical → warning: the critical keeps firing (with refreshed
        annotations) until the warning is sustained, then one resolve +
        re-raise batch."""
        bridge, client, _log, advance = self._hold_bridge()
        _run(bridge.sync({"spa": _checker("critical")}))
        client.post_alerts.reset_mock()

        checks = [
            {"name": "Gateway Ping", "status": "warning", "detail": "flapping 3s"}
        ]
        _run(bridge.sync({"spa": _checker("warning", checks=checks)}))

        client.post_alerts.assert_not_awaited()
        active = bridge.active_alerts["spa"]
        assert active["labels"]["severity"] == "critical"
        assert active["annotations"]["description"] == "Gateway Ping: flapping 3s"

        advance(900)
        _run(bridge.sync({"spa": _checker("warning")}))

        client.post_alerts.assert_awaited_once()
        batch = _batches(client)[0]
        assert len(batch) == 2
        resolved, fresh = batch
        assert resolved["labels"]["severity"] == "critical"
        assert resolved.get("endsAt")
        assert fresh["labels"]["severity"] == "warning"
        assert "endsAt" not in fresh
        assert bridge.active_alerts["spa"]["labels"]["severity"] == "warning"

    def test_escalation_back_to_firing_severity_discards_the_improvement(self):
        """A held de-escalation that climbs back to the firing severity is
        discarded: nothing is posted, and the next improvement starts a
        brand-new window."""
        bridge, client, _log, advance = self._hold_bridge()
        _run(bridge.sync({"spa": _checker("critical")}))
        client.post_alerts.reset_mock()

        _run(bridge.sync({"spa": _checker("warning")}))        # t=0 hold opens
        advance(600)
        _run(bridge.sync({"spa": _checker("critical")}))       # discarded
        client.post_alerts.assert_not_awaited()

        advance(600)                                           # >900s since t=0
        _run(bridge.sync({"spa": _checker("warning")}))        # new window

        client.post_alerts.assert_not_awaited()
        assert bridge.active_alerts["spa"]["labels"]["severity"] == "critical"

    def test_window_survives_a_warning_to_ok_transition(self):
        """The clock tracks "continuously better than the firing severity",
        so warning → ok keeps the same window instead of restarting it — and
        the intermediate warning is never raised."""
        bridge, client, _log, advance = self._hold_bridge()
        _run(bridge.sync({"spa": _checker("critical")}))
        client.post_alerts.reset_mock()

        _run(bridge.sync({"spa": _checker("warning")}))        # t=0 hold opens
        advance(600)
        _run(bridge.sync({"spa": _checker("ok")}))             # t=600 same window
        client.post_alerts.assert_not_awaited()
        assert bridge.active_alerts["spa"]["labels"]["severity"] == "critical"

        advance(300)
        _run(bridge.sync({"spa": _checker("ok")}))             # t=900 → apply

        client.post_alerts.assert_awaited_once()
        batch = _batches(client)[0]
        assert len(batch) == 1                                  # plain resolve
        assert batch[0]["labels"]["severity"] == "critical"
        assert batch[0].get("endsAt")
        assert bridge.active_alerts == {}

    def test_escalation_is_never_held(self):
        """The hold only ever withholds improvements — a warning that gets
        worse still promotes on the for-duration gate alone."""
        bridge, client, _log, advance = _make_gated_bridge(
            {"critical": 0, "warning": 0}, improve_hold_s=900
        )
        _run(bridge.sync({"spa": _checker("warning")}))
        client.post_alerts.reset_mock()

        _run(bridge.sync({"spa": _checker("critical")}))

        client.post_alerts.assert_awaited_once()
        batch = _batches(client)[0]
        assert len(batch) == 2
        assert batch[0]["labels"]["severity"] == "warning"
        assert batch[0].get("endsAt")
        assert batch[1]["labels"]["severity"] == "critical"
        assert bridge.active_alerts["spa"]["labels"]["severity"] == "critical"

    def test_pending_alert_is_not_affected_by_the_hold(self):
        """The hold protects firing alerts only: a blip that never promoted
        still vanishes silently, with no hold state left behind."""
        bridge, client, _log, advance = _make_gated_bridge(
            {"critical": 300}, improve_hold_s=900
        )
        _run(bridge.sync({"spa": _checker("critical")}))       # pending only
        advance(60)
        _run(bridge.sync({"spa": _checker("ok")}))

        client.post_alerts.assert_not_awaited()
        assert bridge.pending_alerts == {}
        assert bridge.active_alerts == {}
        assert bridge._improving == {}


# ---------------------------------------------------------------------------
# Tests — OP1566: a checker that declares neither ``labels`` nor
# ``check_alertnames`` sends exactly what it sent before either existed.
# ---------------------------------------------------------------------------

_GOLDEN_DEFAULT_ALERTS = (
    Path(__file__).resolve().parent
    / "fixtures"
    / "alertmanager_bridge"
    / "default_contract_alerts.json"
)


def _default_contract_scenario() -> List[str]:
    """Drive every pre-OP1566 alerting shape and return each POST body.

    Each entry is ``json.dumps(batch)``, which is what ``aiohttp``'s
    ``json=`` argument sends, so equal strings mean byte-identical request
    bodies.  The scenario covers a default-named checker, an ``alertname``
    override, the physical/technical condition contract, a for=0 override,
    the registration watchdog's ``ignore_for_overrides`` view, the gates,
    the improvement hold, the re-post loop, a mute and ``forget``.  The
    golden file was generated from the bridge on main before OP1566.
    """
    import itertools
    import json

    counter = itertools.count()

    def fake_now_iso() -> str:
        return f"2026-01-01T00:00:00.{next(counter):06d}+00:00"

    bridge, client, _log, advance = _make_gated_bridge(
        {"critical": 300, "warning": 600},
        for_overrides={"ups": {"critical": 0, "warning": 0}},
        improve_hold_s=900,
    )

    def spa(status):
        return _checker(status)

    def protect(status):
        return _checker(
            status,
            name="UniFi Protect",
            alerting={"alertname": "ProtectEventStreamFrozen"},
        )

    def cigars(physical, technical):
        return _split_checker([
            {"name": "Humidity", "status": physical, "detail": "75%", "alert_category": "physical"},
            {"name": "Sensor", "status": technical, "detail": "unavailable", "alert_category": "technical"},
        ])

    def ups(status):
        return _checker(
            status,
            name="UPS",
            checks=[
                {"name": "APC Battery", "status": status, "detail": "40%", "alert_category": "physical"},
            ],
            alerting={
                "conditions": {
                    "physical": {"alertname": "UPSUnhealthy", "labels": {"scope": "host"}},
                    "technical": {"alertname": "UPSTelemetryFailure"},
                }
            },
        )

    def not_registered():
        return _checker(
            "critical",
            name="Image Gen",
            checks=[{"name": "Registration", "status": "critical", "detail": "not registered"}],
            alerting={
                "alertname": "HealthCheckerNotRegistered",
                "enabled": True,
                "ignore_for_overrides": True,
            },
        )

    with patch(f"{_MOD}._utcnow_iso", side_effect=fake_now_iso):
        # t=0: everything goes pending except the for=0 UPS condition.
        snapshot = {
            "spa": spa("warning"),
            "protect": protect("critical"),
            "cigar_humidity": cigars("critical", "warning"),
            "ups": ups("critical"),
            "missing": not_registered(),
        }
        _run(bridge.sync(snapshot))
        advance(300)
        _run(bridge.sync(snapshot))           # criticals promote
        advance(300)
        _run(bridge.sync(snapshot))           # warnings promote
        snapshot["spa"] = spa("critical")
        _run(bridge.sync(snapshot))           # escalation pending
        advance(300)
        _run(bridge.sync(snapshot))           # escalation promotes
        _run(bridge.repost_active())
        snapshot["protect"] = protect("warning")
        _run(bridge.sync(snapshot))           # de-escalation held
        advance(900)
        _run(bridge.sync(snapshot))           # de-escalation applied
        snapshot["cigar_humidity"] = cigars("ok", "warning")
        snapshot["spa"] = spa("ok")
        _run(bridge.sync(snapshot))           # recoveries held
        advance(900)
        _run(bridge.sync(snapshot))           # recoveries applied
        muted = ups("critical")
        muted["alerting"] = {**muted["alerting"], "enabled": False}
        snapshot["ups"] = muted
        _run(bridge.sync(snapshot))           # mute resolves at once
        _run(bridge.forget("missing", "checker removed"))
        _run(bridge.repost_active())

    return [json.dumps(batch) for batch in _batches(client)]


class TestUnchangedDefaultContract:
    def test_posts_are_byte_identical_to_the_pre_op1566_bridge(self):
        import json

        expected = json.loads(_GOLDEN_DEFAULT_ALERTS.read_text(encoding="utf-8"))

        assert _default_contract_scenario() == expected


# ---------------------------------------------------------------------------
# Tests — OP1566: checker-level ``alerting.labels``
# ---------------------------------------------------------------------------

def _warnings(log: MagicMock) -> List[str]:
    return [
        str(call.args[0])
        for call in log.call_args_list
        if call.kwargs.get("level") == "WARNING"
    ]


class TestCheckerLabels:
    def test_labels_follow_the_four_bridge_labels(self):
        bridge, client, _log = _make_bridge()

        _run(bridge.sync({"spa": _checker(alerting={"labels": {"namespace": "ai", "team": "home"}})}))

        alert = _batches(client)[0][0]
        assert list(alert["labels"].items()) == [
            ("alertname", "WestfordSpaUnhealthy"),
            ("severity", "critical"),
            ("source", SOURCE_LABEL),
            ("checker", "spa"),
            ("namespace", "ai"),
            ("team", "home"),
        ]

    @pytest.mark.parametrize("reserved", ["alertname", "severity", "source", "checker"])
    def test_reserved_label_is_refused_and_never_overrides(self, reserved):
        bridge, client, log = _make_bridge()

        _run(bridge.sync({
            "spa": _checker(alerting={"labels": {reserved: "hijack", "namespace": "ai"}})
        }))

        labels = _batches(client)[0][0]["labels"]
        assert labels == {
            "alertname": "WestfordSpaUnhealthy",
            "severity": "critical",
            "source": SOURCE_LABEL,
            "checker": "spa",
            "namespace": "ai",
        }
        assert any(
            f"'{reserved}' is reserved for the bridge" in w for w in _warnings(log)
        )

    def test_scope_is_refused_so_no_checker_can_skip_the_responder(self):
        bridge, client, log = _make_bridge()

        _run(bridge.sync({"spa": _checker(alerting={"labels": {"scope": "host"}})}))

        assert "scope" not in _batches(client)[0][0]["labels"]
        assert any("only by the physical condition" in w for w in _warnings(log))

    @pytest.mark.parametrize(
        "bad",
        [
            {"bad-name": "x"},
            {"9lives": "x"},
            {"empty": ""},
            {"blank": "   "},
            {"nested": {"a": "b"}},
            {"listy": ["a"]},
            {"none": None},
        ],
    )
    def test_invalid_entries_are_dropped_and_the_rest_apply(self, bad):
        bridge, client, log = _make_bridge()

        _run(bridge.sync({"spa": _checker(alerting={"labels": {**bad, "namespace": "ai"}})}))

        labels = _batches(client)[0][0]["labels"]
        assert labels["namespace"] == "ai"
        assert set(labels) == {"alertname", "severity", "source", "checker", "namespace"}
        assert len(_warnings(log)) == 1

    def test_scalar_values_are_stringified_like_condition_labels(self):
        bridge, client, _log = _make_bridge()

        _run(bridge.sync({"spa": _checker(alerting={"labels": {"rack": 4, "gpu": True}})}))

        labels = _batches(client)[0][0]["labels"]
        assert labels["rack"] == "4"
        assert labels["gpu"] == "True"

    def test_non_mapping_labels_are_ignored_and_the_alert_still_fires(self):
        bridge, client, log = _make_bridge()

        _run(bridge.sync({"spa": _checker(alerting={"labels": ["namespace=ai"]})}))

        alert = _batches(client)[0][0]
        assert set(alert["labels"]) == {"alertname", "severity", "source", "checker"}
        assert any("labels must be a mapping" in w for w in _warnings(log))

    def test_each_bad_entry_warns_once_across_syncs(self):
        bridge, _client, log = _make_bridge()
        checker = _checker(alerting={"labels": {"severity": "x", "scope": "host"}})

        for _ in range(3):
            _run(bridge.sync({"spa": checker}))

        assert len(_warnings(log)) == 2

    def test_labels_are_part_of_identity_but_stay_steady_across_reposts(self):
        bridge, client, _log = _make_bridge()
        checker = _checker(alerting={"labels": {"namespace": "ai"}})
        _run(bridge.sync({"spa": checker}))
        _run(bridge.sync({"spa": checker}))   # same identity: no new post
        _run(bridge.repost_active())

        first, repost = _batches(client)
        assert repost[0]["labels"] == first[0]["labels"]
        assert repost[0]["startsAt"] == first[0]["startsAt"]

    def test_labels_reach_both_condition_streams_and_condition_labels_win(self):
        bridge, client, _log = _make_bridge()
        checker = _split_checker([
            {"name": "Humidity", "status": "critical", "detail": "75%", "alert_category": "physical"},
            {"name": "Sensor", "status": "critical", "detail": "unavailable", "alert_category": "technical"},
        ])
        checker["alerting"] = {
            **checker["alerting"],
            "labels": {"namespace": "home", "room": "office"},
        }
        checker["alerting"]["conditions"] = {
            "physical": {
                "alertname": "CigarsUnhealthy",
                "labels": {"scope": "host", "room": "humidor"},
            },
            "technical": {"alertname": "CigarsTelemetryFailure"},
        }

        _run(bridge.sync({"cigar_humidity": checker}))

        by_name = {a["labels"]["alertname"]: a["labels"] for a in _batches(client)[0]}
        assert by_name["CigarsUnhealthy"]["namespace"] == "home"
        assert by_name["CigarsUnhealthy"]["room"] == "humidor"
        assert by_name["CigarsUnhealthy"]["scope"] == "host"
        assert by_name["CigarsTelemetryFailure"]["namespace"] == "home"
        assert by_name["CigarsTelemetryFailure"]["room"] == "office"
        assert "scope" not in by_name["CigarsTelemetryFailure"]

    def test_invalid_conditions_fallback_keeps_labels_without_scope(self):
        bridge, client, _log = _make_bridge()
        checker = _split_checker([
            {"name": "Humidity", "status": "critical", "detail": "75%", "alert_category": "physical"},
        ])
        checker["alerting"] = {
            "conditions": {"physical": {"alertname": "bad"}},
            "labels": {"namespace": "home", "scope": "host"},
        }

        _run(bridge.sync({"cigar_humidity": checker}))

        (alert,) = _batches(client)[0]
        assert alert["labels"]["namespace"] == "home"
        assert "scope" not in alert["labels"]
        assert "cigar_humidity" in bridge.active_alerts


# ---------------------------------------------------------------------------
# Tests — OP1566: ``alerting.check_alertnames`` (one alert name per failure)
# ---------------------------------------------------------------------------

_SPLIT_ALERTING = {
    "alertname": "ImageGenQueueStuck",
    "check_alertnames": {"API Reachable": "ImageGenUnreachable"},
}


def _gen(api: str, queue: str, alerting: Dict[str, Any] | None = None) -> Dict[str, Any]:
    """An Image Gen-shaped checker entry with the two named checks."""
    checks = [
        {"name": "API Reachable", "status": api, "detail": f"api {api}"},
        {"name": "Queue Progress", "status": queue, "detail": f"queue {queue}"},
    ]
    statuses = {api, queue}
    aggregate = next(
        (s for s in ("critical", "degraded", "warning", "unknown") if s in statuses),
        "ok",
    )
    return _checker(
        aggregate,
        name="Image Gen",
        checks=checks,
        alerting=dict(_SPLIT_ALERTING if alerting is None else alerting),
    )


def _firing_names(bridge: AlertmanagerBridge) -> Dict[Any, tuple]:
    return {
        key: (alert["labels"]["alertname"], alert["labels"]["severity"])
        for key, alert in bridge.active_alerts.items()
    }



class TestCheckAlertnames:
    def test_each_check_raises_under_its_own_name(self):
        bridge, client, _log = _make_bridge()

        _run(bridge.sync({"imagegen": _gen("ok", "critical")}))
        (stuck,) = _batches(client)[0]
        assert stuck["labels"]["alertname"] == "ImageGenQueueStuck"
        assert stuck["annotations"]["description"] == "Queue Progress: queue critical"
        assert ("imagegen", "alertname", "ImageGenQueueStuck") in bridge.active_alerts

        bridge2, client2, _log2 = _make_bridge()
        _run(bridge2.sync({"imagegen": _gen("critical", "unknown")}))
        (unreachable,) = _batches(client2)[0]
        assert unreachable["labels"]["alertname"] == "ImageGenUnreachable"
        assert unreachable["labels"]["checker"] == "imagegen"
        assert unreachable["annotations"]["description"] == "API Reachable: api critical"
        assert ("imagegen", "alertname", "ImageGenUnreachable") in bridge2.active_alerts

    def test_both_failing_at_once_raise_two_independent_alerts(self):
        bridge, client, _log = _make_bridge()

        _run(bridge.sync({"imagegen": _gen("critical", "critical")}))

        batch = _batches(client)[0]
        assert sorted(a["labels"]["alertname"] for a in batch) == [
            "ImageGenQueueStuck", "ImageGenUnreachable"
        ]
        assert _firing_names(bridge) == {
            ("imagegen", "alertname", "ImageGenQueueStuck"): ("ImageGenQueueStuck", "critical"),
            ("imagegen", "alertname", "ImageGenUnreachable"): ("ImageGenUnreachable", "critical"),
        }

        # One recovering leaves the other firing, untouched.
        client.post_alerts.reset_mock()
        _run(bridge.sync({"imagegen": _gen("critical", "ok")}))
        (resolved,) = _batches(client)[0]
        assert resolved["labels"]["alertname"] == "ImageGenQueueStuck"
        assert "endsAt" in resolved
        assert _firing_names(bridge) == {
            ("imagegen", "alertname", "ImageGenUnreachable"): ("ImageGenUnreachable", "critical"),
        }

    @pytest.mark.parametrize(
        "before, after, old_name, new_name",
        [
            (("ok", "critical"), ("critical", "unknown"), "ImageGenQueueStuck", "ImageGenUnreachable"),
            (("critical", "unknown"), ("ok", "critical"), "ImageGenUnreachable", "ImageGenQueueStuck"),
        ],
        ids=["stuck-to-unreachable", "unreachable-to-stuck"],
    )
    def test_moving_between_failures_resolves_old_and_raises_new(
        self, before, after, old_name, new_name
    ):
        bridge, client, _log, advance = _make_gated_bridge(
            {"critical": 300, "warning": 600}, improve_hold_s=900
        )
        _run(bridge.sync({"imagegen": _gen(*before)}))
        advance(300)
        _run(bridge.sync({"imagegen": _gen(*before)}))
        assert [a["labels"]["alertname"] for a in _batches(client)[0]] == [old_name]
        client.post_alerts.reset_mock()

        # The old name is held as a recovery; the new name waits on its gate.
        _run(bridge.sync({"imagegen": _gen(*after)}))
        client.post_alerts.assert_not_awaited()
        advance(300)
        _run(bridge.sync({"imagegen": _gen(*after)}))
        (raised,) = _batches(client)[0]
        assert raised["labels"]["alertname"] == new_name
        assert "endsAt" not in raised

        advance(600)
        _run(bridge.sync({"imagegen": _gen(*after)}))
        (resolved,) = _batches(client)[1]
        assert resolved["labels"]["alertname"] == old_name
        assert "endsAt" in resolved

        # Nothing left behind: only the new name is firing, nothing pending
        # or held, and the re-post loop sends only the new alert.
        assert [name for name, _sev in _firing_names(bridge).values()] == [new_name]
        assert bridge.pending_alerts == {}
        assert bridge._improving == {}
        client.post_alerts.reset_mock()
        _run(bridge.repost_active())
        assert [a["labels"]["alertname"] for a in _batches(client)[0]] == [new_name]

    def test_named_stream_keeps_the_warning_to_critical_escalation_gate(self):
        bridge, client, _log, advance = _make_gated_bridge(
            {"critical": 300, "warning": 600}, improve_hold_s=900
        )
        _run(bridge.sync({"imagegen": _gen("warning", "unknown")}))
        advance(600)
        _run(bridge.sync({"imagegen": _gen("warning", "unknown")}))
        (warning,) = _batches(client)[0]
        assert (warning["labels"]["alertname"], warning["labels"]["severity"]) == (
            "ImageGenUnreachable", "warning"
        )

        _run(bridge.sync({"imagegen": _gen("critical", "unknown")}))
        assert ("imagegen", "alertname", "ImageGenUnreachable") in bridge.pending_alerts
        assert len(_batches(client)) == 1
        advance(300)
        _run(bridge.sync({"imagegen": _gen("critical", "unknown")}))

        old, new = _batches(client)[1]
        assert old["labels"]["severity"] == "warning" and "endsAt" in old
        assert new["labels"]["severity"] == "critical" and "endsAt" not in new
        assert old["labels"]["alertname"] == new["labels"]["alertname"] == "ImageGenUnreachable"

    def test_removing_the_map_resolves_the_named_stream(self):
        bridge, client, log = _make_bridge()
        _run(bridge.sync({"imagegen": _gen("critical", "unknown")}))
        client.post_alerts.reset_mock()

        _run(bridge.sync({
            "imagegen": _gen("critical", "unknown", alerting={"alertname": "ImageGenQueueStuck"})
        }))

        resolved, raised = _batches(client)[0]
        assert resolved["labels"]["alertname"] == "ImageGenUnreachable"
        assert "endsAt" in resolved
        assert raised["labels"]["alertname"] == "ImageGenQueueStuck"
        assert list(bridge.active_alerts) == ["imagegen"]
        assert any("alert condition removed" in str(c) for c in log.call_args_list)

    def test_unknown_check_name_falls_back_to_default_with_a_warning(self):
        bridge, client, log = _make_bridge()
        alerting = {
            "alertname": "ImageGenQueueStuck",
            "check_alertnames": {"API Reachability": "ImageGenUnreachable"},
        }

        for _ in range(2):
            _run(bridge.sync({"imagegen": _gen("critical", "unknown", alerting=alerting)}))

        (alert,) = _batches(client)[0]
        assert alert["labels"]["alertname"] == "ImageGenQueueStuck"
        warnings = _warnings(log)
        assert len(warnings) == 1
        assert "'API Reachability', which this checker does not report" in warnings[0]

    @pytest.mark.parametrize(
        "mapping",
        [["API Reachable"], {"API Reachable": ""}, {"API Reachable": None}, {"": "X"}],
    )
    def test_invalid_map_falls_back_to_default_name(self, mapping):
        bridge, client, log = _make_bridge()
        alerting = {"alertname": "ImageGenQueueStuck", "check_alertnames": mapping}

        _run(bridge.sync({"imagegen": _gen("critical", "unknown", alerting=alerting)}))

        (alert,) = _batches(client)[0]
        assert alert["labels"]["alertname"] == "ImageGenQueueStuck"
        assert list(bridge.active_alerts) == ["imagegen"]
        assert len(_warnings(log)) == 1

    def test_padded_default_and_mapped_names_are_one_stream(self):
        bridge, client, _log = _make_bridge()
        alerting = {
            "alertname": "ImageGenQueueStuck ",
            "check_alertnames": {"API Reachable": " ImageGenQueueStuck"},
        }

        _run(bridge.sync({"imagegen": _gen("critical", "critical", alerting=alerting)}))

        (alert,) = _batches(client)[0]
        assert alert["labels"]["alertname"] == "ImageGenQueueStuck"
        assert list(bridge.active_alerts) == [("imagegen", "alertname", "ImageGenQueueStuck")]

    def test_default_name_is_derived_when_alertname_is_unset(self):
        bridge, client, _log = _make_bridge()
        alerting = {"check_alertnames": {"API Reachable": "ImageGenUnreachable"}}

        _run(bridge.sync({"imagegen": _gen("ok", "critical", alerting=alerting)}))

        assert _batches(client)[0][0]["labels"]["alertname"] == "ImageGenUnhealthy"

    def test_ignored_alongside_conditions(self):
        bridge, client, log = _make_bridge()
        checker = _split_checker([
            {"name": "Humidity", "status": "critical", "detail": "75%", "alert_category": "physical"},
        ])
        checker["alerting"] = {
            **checker["alerting"],
            "check_alertnames": {"Humidity": "SomethingElse"},
        }

        _run(bridge.sync({"cigar_humidity": checker}))

        assert [a["labels"]["alertname"] for a in _batches(client)[0]] == ["CigarsUnhealthy"]
        assert any("conditions define this checker's alerts" in w for w in _warnings(log))

    def test_unhealthy_aggregate_without_a_failing_check_still_alerts(self):
        bridge, client, _log = _make_bridge()
        checker = _checker(
            "critical",
            name="Image Gen",
            checks=[],
            alerting=dict(_SPLIT_ALERTING),
        )

        _run(bridge.sync({"imagegen": checker}))

        (alert,) = _batches(client)[0]
        assert alert["labels"]["alertname"] == "ImageGenQueueStuck"
        assert alert["annotations"]["description"] == "Image Gen reported critical"

    def test_mute_resolves_every_name_at_once_and_forget_clears_them(self):
        bridge, client, _log, _advance = _make_gated_bridge({}, improve_hold_s=900)
        _run(bridge.sync({"imagegen": _gen("critical", "critical")}))
        client.post_alerts.reset_mock()

        muted = _gen("critical", "critical", alerting={**_SPLIT_ALERTING, "enabled": False})
        _run(bridge.sync({"imagegen": muted}))
        (batch,) = _batches(client)
        assert len(batch) == 2 and all("endsAt" in a for a in batch)
        assert bridge.active_alerts == {}

        _run(bridge.sync({"imagegen": _gen("critical", "critical")}))
        _run(bridge.forget("imagegen"))
        assert bridge.active_alerts == {} and bridge.pending_alerts == {}
        assert len(_batches(client)[-1]) == 2

    def test_labels_apply_to_every_named_stream(self):
        bridge, client, _log = _make_bridge()
        alerting = {**_SPLIT_ALERTING, "labels": {"namespace": "ai"}}

        _run(bridge.sync({"imagegen": _gen("critical", "critical", alerting=alerting)}))

        assert {a["labels"]["namespace"] for a in _batches(client)[0]} == {"ai"}


# ---------------------------------------------------------------------------
# Tests — OP1566 review: a re-registration that reshapes the config keeps the
# same Alertmanager alert's state (firing, gate clock, recovery hold).
# ---------------------------------------------------------------------------

_MAPPED = {
    "alertname": "ImageGenQueueStuck",
    "check_alertnames": {"API Reachable": "ImageGenUnreachable"},
    "labels": {"namespace": "ai"},
}
# ImageGenUnreachable made the default and its mapping removed.
_UNREACHABLE_DEFAULT = {"alertname": "ImageGenUnreachable", "labels": {"namespace": "ai"}}
# Both names kept, but swapped between ``alertname`` and the map.
_SWAPPED = {
    "alertname": "ImageGenUnreachable",
    "check_alertnames": {"Queue Progress": "ImageGenQueueStuck"},
    "labels": {"namespace": "ai"},
}


def _prod_gated_bridge():
    return _make_gated_bridge({"critical": 300, "warning": 600}, improve_hold_s=900)


def _fire_unreachable(bridge, advance, alerting):
    _run(bridge.sync({"imagegen": _gen("critical", "unknown", alerting=alerting)}))
    advance(300)
    _run(bridge.sync({"imagegen": _gen("critical", "unknown", alerting=alerting)}))
    (alert,) = bridge.active_alerts.values()
    assert alert["labels"]["alertname"] == "ImageGenUnreachable"
    return dict(alert)


class TestReRegistrationReshape:
    @pytest.mark.parametrize(
        "before, after, new_key",
        [
            (_MAPPED, _UNREACHABLE_DEFAULT, "imagegen"),
            (_UNREACHABLE_DEFAULT, _MAPPED, ("imagegen", "alertname", "ImageGenUnreachable")),
            (_MAPPED, _SWAPPED, ("imagegen", "alertname", "ImageGenUnreachable")),
            (_SWAPPED, _MAPPED, ("imagegen", "alertname", "ImageGenUnreachable")),
        ],
        ids=["mapped-to-default", "default-to-mapped", "swap-in-map", "swap-back"],
    )
    def test_firing_alert_survives_the_reshape_and_keeps_its_hold(
        self, before, after, new_key
    ):
        bridge, client, _log, advance = _prod_gated_bridge()
        firing = _fire_unreachable(bridge, advance, before)
        client.post_alerts.reset_mock()

        # Re-registration with the reshaped config, failure still ongoing:
        # nothing is resolved, nothing waits on a fresh gate.
        _run(bridge.sync({"imagegen": _gen("critical", "unknown", alerting=after)}))
        client.post_alerts.assert_not_awaited()
        assert list(bridge.active_alerts) == [new_key]
        assert bridge.active_alerts[new_key]["labels"] == firing["labels"]
        assert bridge.active_alerts[new_key]["startsAt"] == firing["startsAt"]
        assert bridge.pending_alerts == {}

        _run(bridge.repost_active())
        (repost,) = _batches(client)[0]
        assert repost["labels"] == firing["labels"]
        assert repost["startsAt"] == firing["startsAt"]
        client.post_alerts.reset_mock()

        # Recovery still goes through the full 900 s improvement hold.
        _run(bridge.sync({"imagegen": _gen("ok", "ok", alerting=after)}))
        advance(899)
        _run(bridge.sync({"imagegen": _gen("ok", "ok", alerting=after)}))
        client.post_alerts.assert_not_awaited()
        advance(1)
        _run(bridge.sync({"imagegen": _gen("ok", "ok", alerting=after)}))
        (resolved,) = _batches(client)[0]
        assert resolved["labels"] == firing["labels"]
        assert "endsAt" in resolved
        assert bridge.active_alerts == {} and bridge._improving == {}

    @pytest.mark.parametrize(
        "before, after", [(_MAPPED, _UNREACHABLE_DEFAULT), (_UNREACHABLE_DEFAULT, _MAPPED)]
    )
    def test_pending_alert_is_not_carried_and_starts_a_fresh_gate(self, before, after):
        bridge, client, _log, advance = _prod_gated_bridge()
        _run(bridge.sync({"imagegen": _gen("critical", "unknown", alerting=before)}))
        advance(200)
        _run(bridge.sync({"imagegen": _gen("critical", "unknown", alerting=after)}))
        assert len(bridge.pending_alerts) == 1
        advance(100)   # 300 s after onset: the old gate clock is gone
        _run(bridge.sync({"imagegen": _gen("critical", "unknown", alerting=after)}))
        client.post_alerts.assert_not_awaited()

        advance(200)   # 300 s after the reshape
        _run(bridge.sync({"imagegen": _gen("critical", "unknown", alerting=after)}))
        (raised,) = _batches(client)[0]
        assert raised["labels"]["alertname"] == "ImageGenUnreachable"

    @pytest.mark.parametrize(
        "before, after", [(_MAPPED, _UNREACHABLE_DEFAULT), (_UNREACHABLE_DEFAULT, _MAPPED)]
    )
    def test_recovery_hold_clock_is_carried(self, before, after):
        bridge, client, _log, advance = _prod_gated_bridge()
        _fire_unreachable(bridge, advance, before)
        client.post_alerts.reset_mock()
        _run(bridge.sync({"imagegen": _gen("ok", "ok", alerting=before)}))  # hold starts
        advance(600)
        _run(bridge.sync({"imagegen": _gen("ok", "ok", alerting=after)}))   # reshape mid-hold
        client.post_alerts.assert_not_awaited()

        advance(300)   # 900 s after the recovery began
        _run(bridge.sync({"imagegen": _gen("ok", "ok", alerting=after)}))
        (resolved,) = _batches(client)[0]
        assert "endsAt" in resolved
        assert bridge.active_alerts == {} and bridge._improving == {}

    def test_a_different_label_set_is_a_different_alert_and_resolves(self):
        bridge, client, _log, advance = _prod_gated_bridge()
        _fire_unreachable(bridge, advance, _MAPPED)
        client.post_alerts.reset_mock()

        # Same name, but namespace dropped: Alertmanager sees another alert.
        _run(bridge.sync({
            "imagegen": _gen("critical", "unknown", alerting={"alertname": "ImageGenUnreachable"})
        }))
        (resolved,) = _batches(client)[0]
        assert resolved["labels"]["namespace"] == "ai"
        assert "endsAt" in resolved
        assert list(bridge.pending_alerts) == ["imagegen"]

    def test_state_is_never_carried_into_a_stream_that_has_its_own(self):
        bridge, client, _log, advance = _prod_gated_bridge()
        # Both names firing under the mapped shape.
        _run(bridge.sync({"imagegen": _gen("critical", "critical", alerting=_MAPPED)}))
        advance(300)
        _run(bridge.sync({"imagegen": _gen("critical", "critical", alerting=_MAPPED)}))
        assert len(bridge.active_alerts) == 2
        client.post_alerts.reset_mock()

        # Reshape to the swapped map: both keys survive with their own state.
        _run(bridge.sync({"imagegen": _gen("critical", "critical", alerting=_SWAPPED)}))
        client.post_alerts.assert_not_awaited()
        assert {k[2] for k in bridge.active_alerts} == {
            "ImageGenQueueStuck", "ImageGenUnreachable"
        }


# ---------------------------------------------------------------------------
# Tests — OP1566 review 2: named-alert keys never collide with condition
# keys, and reshapes without check_alertnames behave exactly as on main.
# ---------------------------------------------------------------------------

_CIGAR_CONDITIONS = {
    "conditions": {
        "physical": {"alertname": "CigarsUnhealthy", "labels": {"scope": "host"}},
        "technical": {"alertname": "CigarsTelemetryFailure"},
    }
}
# An unrelated mapped alert that happens to be called ``technical``.
_CIGAR_NAMED_TECHNICAL = {
    "alertname": "CigarsUnhealthy",
    "check_alertnames": {"Sensor": "technical"},
}


def _cigars(humidity: str, sensor: str, alerting: Dict[str, Any]) -> Dict[str, Any]:
    checks = [
        {"name": "Humidity", "status": humidity, "detail": "75%", "alert_category": "physical"},
        {"name": "Sensor", "status": sensor, "detail": "unavailable", "alert_category": "technical"},
    ]
    statuses = {humidity, sensor}
    aggregate = next(
        (s for s in ("critical", "degraded", "warning", "unknown") if s in statuses), "ok"
    )
    return _checker(aggregate, name="Cigars", checks=checks, alerting=dict(alerting))


class TestNamedKeysNeverCollideWithConditions:
    @pytest.mark.parametrize(
        "before, after",
        [
            (_CIGAR_CONDITIONS, _CIGAR_NAMED_TECHNICAL),
            (_CIGAR_NAMED_TECHNICAL, _CIGAR_CONDITIONS),
        ],
        ids=["condition-to-named", "named-to-condition"],
    )
    def test_new_alert_starts_its_own_gate(self, before, after):
        bridge, client, _log, advance = _prod_gated_bridge()
        _run(bridge.sync({"cigars": _cigars("ok", "critical", before)}))
        advance(299)
        _run(bridge.sync({"cigars": _cigars("ok", "critical", after)}))
        advance(1)    # 300 s after the first alert began pending
        _run(bridge.sync({"cigars": _cigars("ok", "critical", after)}))
        client.post_alerts.assert_not_awaited()

        advance(298)
        _run(bridge.sync({"cigars": _cigars("ok", "critical", after)}))
        client.post_alerts.assert_not_awaited()
        advance(1)    # 300 s after the reshape
        _run(bridge.sync({"cigars": _cigars("ok", "critical", after)}))
        (raised,) = _batches(client)[0]
        expected = "technical" if after is _CIGAR_NAMED_TECHNICAL else "CigarsTelemetryFailure"
        assert raised["labels"]["alertname"] == expected

    def test_named_and_condition_keys_have_different_shapes(self):
        bridge, _client, _log = _make_bridge()
        _run(bridge.sync({"cigars": _cigars("ok", "critical", _CIGAR_CONDITIONS)}))
        _run(bridge.sync({"other": _cigars("ok", "critical", _CIGAR_NAMED_TECHNICAL)}))

        assert ("cigars", "technical") in bridge.active_alerts
        assert ("other", "alertname", "technical") in bridge.active_alerts


_MAIN_EQUIVALENCE = (
    Path(__file__).resolve().parent
    / "fixtures"
    / "alertmanager_bridge"
    / "reshape_main_equivalence.json"
)


def _main_equivalence_scenarios() -> Dict[str, List[Dict[str, Any]]]:
    """Condition <-> legacy reshapes of a checker with neither new setting.

    Each scenario returns its posts as ``{"t": seconds, "alerts": [...]}``,
    the alerts as sorted ``json.dumps`` strings: Alertmanager treats a batch
    as a set, and main resolved stale keys in hash order.  Timestamps are a
    constant so only the bridge clock (``t``) shows when each post happened.
    The golden file was generated from origin/main's bridge.
    """
    import json

    legacy_technical = {"alertname": "CigarsTelemetryFailure"}
    legacy_default = {}     # CigarsUnhealthy, derived from the checker name

    def run(steps):
        bridge, client, _log, advance = _prod_gated_bridge()
        t = 0
        posts: List[Dict[str, Any]] = []
        with patch(f"{_MOD}._utcnow_iso", return_value="2026-01-01T00:00:00+00:00"):
            for at, checker in steps:
                advance(at - t)
                t = at
                before = len(client.post_alerts.await_args_list)
                _run(bridge.sync({"cigars": checker}))
                for call in client.post_alerts.await_args_list[before:]:
                    posts.append({
                        "t": t,
                        "alerts": sorted(json.dumps(a) for a in call.args[0]),
                    })
        return posts

    def firing_then_reshape(first, second, humidity, sensor):
        return run([
            (0, _cigars(humidity, sensor, first)),
            (300, _cigars(humidity, sensor, first)),
            (600, _cigars(humidity, sensor, first)),
            (700, _cigars(humidity, sensor, second)),     # reshape while firing
            (1000, _cigars(humidity, sensor, second)),
            (1300, _cigars(humidity, sensor, second)),
            (1400, _cigars("ok", "ok", second)),
            (2299, _cigars("ok", "ok", second)),
            (2300, _cigars("ok", "ok", second)),
        ])

    def pending_then_reshape(first, second):
        return run([
            (0, _cigars("ok", "critical", first)),
            (299, _cigars("ok", "critical", second)),     # reshape while pending
            (300, _cigars("ok", "critical", second)),
            (598, _cigars("ok", "critical", second)),
            (599, _cigars("ok", "critical", second)),
        ])

    return {
        "technical_condition_to_legacy_firing": firing_then_reshape(
            _CIGAR_CONDITIONS, legacy_technical, "ok", "critical"),
        "legacy_to_technical_condition_firing": firing_then_reshape(
            legacy_technical, _CIGAR_CONDITIONS, "ok", "critical"),
        "technical_condition_to_legacy_pending_299": pending_then_reshape(
            _CIGAR_CONDITIONS, legacy_technical),
        "legacy_to_technical_condition_pending_299": pending_then_reshape(
            legacy_technical, _CIGAR_CONDITIONS),
        "both_conditions_to_legacy_firing": firing_then_reshape(
            _CIGAR_CONDITIONS, legacy_default, "critical", "critical"),
        "legacy_to_both_conditions_firing": firing_then_reshape(
            legacy_default, _CIGAR_CONDITIONS, "critical", "critical"),
    }


class TestReshapeWithoutNewSettingsMatchesMain:
    def test_condition_legacy_reshapes_match_origin_main(self):
        import json

        expected = json.loads(_MAIN_EQUIVALENCE.read_text(encoding="utf-8"))

        actual = _main_equivalence_scenarios()

        assert sorted(actual) == sorted(expected)
        for name in expected:
            assert actual[name] == expected[name], name

    def test_the_scenarios_really_resolve_and_regate_on_reshape(self):
        # Guard against a fixture that proves nothing: on main the firing
        # alert is resolved at the reshape (t=700) and the new stream fires
        # only after a fresh 300 s gate (t=1000).
        posts = _main_equivalence_scenarios()["technical_condition_to_legacy_firing"]
        assert [p["t"] for p in posts] == [300, 700, 1000, 2300]
        assert all('"endsAt"' in a for a in posts[1]["alerts"])


# ---------------------------------------------------------------------------
# Tests — OP1566 review 3: a pending escalation never follows a carried
# firing alert into another stream (Codex reproduction, both directions).
# ---------------------------------------------------------------------------

def _two_checks(alpha: str, beta: str, alerting: Dict[str, Any]) -> Dict[str, Any]:
    checks = [
        {"name": "Alpha", "status": alpha, "detail": f"alpha {alpha}"},
        {"name": "Beta", "status": beta, "detail": f"beta {beta}"},
    ]
    statuses = {alpha, beta}
    aggregate = next(
        (s for s in ("critical", "degraded", "warning", "unknown") if s in statuses), "ok"
    )
    return _checker(aggregate, name="Gen", checks=checks, alerting=dict(alerting))


def _posted(client: MagicMock) -> List[tuple]:
    return [
        (a["labels"]["alertname"], a["labels"]["severity"], "endsAt" in a)
        for batch in _batches(client)
        for a in batch
    ]


class TestPendingEscalationIsNotCarried:
    def test_legacy_to_map_codex_reproduction(self):
        bridge, client, _log, advance = _prod_gated_bridge()
        # Legacy A warning is firing.
        _run(bridge.sync({"gen": _two_checks("warning", "ok", {"alertname": "A"})}))
        advance(600)
        _run(bridge.sync({"gen": _two_checks("warning", "ok", {"alertname": "A"})}))
        assert _posted(client) == [("A", "warning", False)]
        client.post_alerts.reset_mock()

        # The configured name changes to B while critical: B critical is an
        # escalation pending on the firing A warning, for 299 s.
        _run(bridge.sync({"gen": _two_checks("critical", "ok", {"alertname": "B"})}))
        assert bridge.pending_alerts["gen"]["desired"]["labels"]["alertname"] == "B"
        advance(299)

        # A map now gives A and B separate critical checks.
        mapped = {"alertname": "A", "check_alertnames": {"Beta": "B"}}
        _run(bridge.sync({"gen": _two_checks("critical", "critical", mapped)}))
        assert list(bridge.active_alerts) == [("gen", "alertname", "A")]
        advance(1)
        _run(bridge.sync({"gen": _two_checks("critical", "critical", mapped)}))
        # Neither A critical nor B critical inherits B's old gate clock.
        client.post_alerts.assert_not_awaited()

        advance(299)   # 300 s after the reshape: both gates complete
        _run(bridge.sync({"gen": _two_checks("critical", "critical", mapped)}))
        assert sorted(_posted(client)) == [
            ("A", "critical", False),
            ("A", "warning", True),
            ("B", "critical", False),
        ]

    def test_map_to_legacy_reverse(self):
        bridge, client, _log, advance = _prod_gated_bridge()
        team_one = {"alertname": "D", "check_alertnames": {"Alpha": "A"}, "labels": {"team": "one"}}
        team_two = {**team_one, "labels": {"team": "two"}}
        # Named A warning (team=one) is firing.
        _run(bridge.sync({"gen": _two_checks("warning", "ok", team_one)}))
        advance(600)
        _run(bridge.sync({"gen": _two_checks("warning", "ok", team_one)}))
        assert _posted(client) == [("A", "warning", False)]
        client.post_alerts.reset_mock()

        # A label change while critical: an escalation with another identity
        # (team=two) is pending on the firing team=one warning, for 299 s.
        _run(bridge.sync({"gen": _two_checks("critical", "ok", team_two)}))
        key = ("gen", "alertname", "A")
        assert bridge.pending_alerts[key]["desired"]["labels"]["team"] == "two"
        advance(299)

        # Back to one legacy stream named A, team=one: the firing warning is
        # carried, the team=two escalation is not.
        legacy = {"alertname": "A", "labels": {"team": "one"}}
        _run(bridge.sync({"gen": _two_checks("critical", "ok", legacy)}))
        assert list(bridge.active_alerts) == ["gen"]
        advance(1)
        _run(bridge.sync({"gen": _two_checks("critical", "ok", legacy)}))
        client.post_alerts.assert_not_awaited()

        advance(299)
        _run(bridge.sync({"gen": _two_checks("critical", "ok", legacy)}))
        assert sorted(_posted(client)) == [("A", "critical", False), ("A", "warning", True)]
        assert bridge.active_alerts["gen"]["labels"]["team"] == "one"

    def test_same_identity_escalation_also_starts_a_fresh_gate(self):
        bridge, client, _log, advance = _prod_gated_bridge()
        legacy = {"alertname": "A"}
        _run(bridge.sync({"gen": _two_checks("warning", "ok", legacy)}))
        advance(600)
        _run(bridge.sync({"gen": _two_checks("warning", "ok", legacy)}))
        _run(bridge.sync({"gen": _two_checks("critical", "ok", legacy)}))   # escalation pending
        advance(299)
        client.post_alerts.reset_mock()

        mapped = {"alertname": "A", "check_alertnames": {"Beta": "B"}}
        _run(bridge.sync({"gen": _two_checks("critical", "ok", mapped)}))
        advance(1)
        _run(bridge.sync({"gen": _two_checks("critical", "ok", mapped)}))
        client.post_alerts.assert_not_awaited()
        assert bridge.active_alerts[("gen", "alertname", "A")]["labels"]["severity"] == "warning"
