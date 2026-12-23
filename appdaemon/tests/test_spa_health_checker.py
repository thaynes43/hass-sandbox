"""Unit tests for SpaHealthChecker.

Mocks AppDaemon methods, HAProvisioner, and check_utils — no real HA access required.
"""

from __future__ import annotations

import asyncio
import datetime
import json
import sys
from pathlib import Path
from typing import Any, Dict
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from conftest import closing_create_task

# ---------------------------------------------------------------------------
# Mock hassapi before importing the app
# ---------------------------------------------------------------------------
mock_hass = MagicMock()
mock_hass.Hass = type("_MockHass", (), {"__init__": lambda self, *a, **kw: None})
sys.modules["hassapi"] = mock_hass

_repo_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_repo_root / "apps"))
sys.path.insert(0, str(_repo_root))

from health_checks.checker_apps.spa_health_checker.spa_health_checker import (
    SpaHealthChecker,
    REPAIR_FAILED,
    REPAIR_IDLE,
    REPAIR_IN_PROGRESS,
    REPAIR_PENDING,
    REPAIR_SUCCESS,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

DEFAULT_ARGS: Dict[str, Any] = {
    "ha_url": "http://ha:8123",
    "ha_token_env": "TOKEN",
    "checker_id": "spa",
    "checker_name": "Westford Spa",
    "gateway_host": "192.168.0.163",
    "connection_entities": [
        "binary_sensor.westford_spa_overall_connection",
        "binary_sensor.westford_spa_transport_connection",
    ],
    "staleness_entity": "climate.westford_spa_thermostat_1",
    "staleness_threshold_s": 300,
    "repair_switch": "switch.power_distribution_hi_density_hot_tub",
    "repair_recovery_wait_s": 300,
    "repair_power_off_s": 1,  # keep _execute_repair tests fast
    "check_interval_s": 120,
    "auto_repair_enabled_default": False,
    "auto_repair_delay_min_default": 15,
}


def _make_app(extra_args: dict | None = None) -> SpaHealthChecker:
    ad = MagicMock()
    config = MagicMock()
    app = SpaHealthChecker(ad, config)

    args = dict(DEFAULT_ARGS)
    if extra_args:
        args.update(extra_args)
    app.args = args

    app.get_state = MagicMock(return_value=None)
    app.set_state = MagicMock()
    app.call_service = MagicMock()
    app.listen_state = MagicMock()
    app.listen_event = MagicMock()
    app.fire_event = MagicMock()
    app.run_in = MagicMock()
    app.run_every = MagicMock()
    app.cancel_timer = MagicMock()
    app.log = MagicMock()
    app.create_task = closing_create_task()

    return app


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def _make_mock_provisioner() -> MagicMock:
    prov = MagicMock()
    prov.ensure_helper = AsyncMock(return_value=False)
    prov.ensure_script = AsyncMock(return_value=False)
    return prov


def _startup(app: SpaHealthChecker, mock_prov: MagicMock | None = None) -> None:
    if mock_prov is None:
        mock_prov = _make_mock_provisioner()
    app.initialize()
    with patch(
        "health_checks.checker_apps.spa_health_checker.spa_health_checker.HAProvisioner",
        return_value=mock_prov,
    ):
        _run(app._async_startup())


def _init_only(app: SpaHealthChecker) -> None:
    """Call initialize without running async startup."""
    app.initialize()


SWITCH = DEFAULT_ARGS["repair_switch"]


@pytest.fixture(autouse=True)
def _no_real_sleeps():
    """Every sleep in the repair path is a wait, not a condition — skip them.

    Elapsed times are counted from the constants, not the clock, so the
    duration assertions are unaffected.
    """
    with patch("asyncio.sleep", new=AsyncMock(return_value=None)) as sleep:
        yield sleep


def _turn_ons(app) -> int:
    return sum(
        1 for c in app.call_service.call_args_list
        if c.args and c.args[0] == "switch/turn_on"
    )


def _switch_reports(app, on_after_turn_ons: int | None = 1) -> None:
    """Install an awaited ``get_state`` for the repair switch.

    It reads a fresh ``off`` until *on_after_turn_ons* ``turn_on`` calls have
    been made, then a fresh ``on`` (``last_changed`` an hour ahead, so after
    any power-cycle start). ``None`` = it never comes back.
    """
    fresh = (
        datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=1)
    ).isoformat()

    def _state(entity_id=None, attribute=None, **kwargs):
        assert entity_id == SWITCH
        on = on_after_turn_ons is not None and _turn_ons(app) >= on_after_turn_ons
        return {"entity_id": SWITCH, "state": "on" if on else "off",
                "last_changed": fresh}

    app.get_state = AsyncMock(side_effect=_state)


# ---------------------------------------------------------------------------
# Tests — Lifecycle
# ---------------------------------------------------------------------------

class TestLifecycle:
    def test_initialize_calls_run_in(self):
        app = _make_app()
        app.initialize()
        app.run_in.assert_called_once()

    def test_startup_provisions_helpers(self):
        app = _make_app()
        mock_prov = _make_mock_provisioner()
        _startup(app, mock_prov)
        # Should provision input_boolean and input_number
        assert mock_prov.ensure_helper.call_count == 2

    def test_startup_registers_with_supports_repair(self):
        app = _make_app()
        _startup(app)
        # Find the register call
        register_calls = [
            c for c in app.fire_event.call_args_list
            if c[1].get("command") == "register_checker"
        ]
        assert len(register_calls) == 1
        payload = json.loads(register_calls[0][1]["payload"])
        assert payload["supports_repair"] is True
        assert payload["checker_id"] == "spa"
        assert "Gateway Ping" in payload["check_names"]
        assert "Staleness" in payload["check_names"]

    def test_startup_registers_event_listeners(self):
        app = _make_app()
        _startup(app)
        event_names = [c[0][1] for c in app.listen_event.call_args_list]
        assert "health_check_controller_ready" in event_names
        assert "health_check_recheck" in event_names
        assert "health_check_repair_spa" in event_names

    def test_check_names_derived_from_entities(self):
        app = _make_app()
        _startup(app)
        register_calls = [
            c for c in app.fire_event.call_args_list
            if c[1].get("command") == "register_checker"
        ]
        payload = json.loads(register_calls[0][1]["payload"])
        names = payload["check_names"]
        assert "Overall Connection" in names
        assert "Transport Connection" in names


# ---------------------------------------------------------------------------
# Tests — Check execution
# ---------------------------------------------------------------------------

class TestChecks:
    def test_gateway_ping_ok(self):
        app = _make_app()
        _init_only(app)
        with patch(
            "health_checks.checker_apps.spa_health_checker.spa_health_checker.ping_check",
            new_callable=AsyncMock,
            return_value={"status": "ok", "detail": "5ms"},
        ):
            result = _run(app._check_gateway_ping())
        assert result["status"] == "ok"
        assert result["name"] == "Gateway Ping"

    def test_gateway_ping_critical(self):
        app = _make_app()
        _init_only(app)
        with patch(
            "health_checks.checker_apps.spa_health_checker.spa_health_checker.ping_check",
            new_callable=AsyncMock,
            return_value={"status": "critical", "detail": "timeout"},
        ):
            result = _run(app._check_gateway_ping())
        assert result["status"] == "critical"

    def test_connection_entity_ok(self):
        app = _make_app()
        _init_only(app)
        app.get_state = AsyncMock(return_value="on")
        result = _run(
            app._check_connection_entity(
                "binary_sensor.westford_spa_overall_connection"
            )
        )
        assert result["status"] == "ok"
        assert result["name"] == "Overall Connection"

    def test_connection_entity_off(self):
        app = _make_app()
        _init_only(app)
        app.get_state = AsyncMock(return_value="off")
        result = _run(
            app._check_connection_entity(
                "binary_sensor.westford_spa_overall_connection"
            )
        )
        assert result["status"] == "critical"

    def test_connection_entity_not_found(self):
        app = _make_app()
        _init_only(app)
        app.get_state = AsyncMock(return_value=None)
        result = _run(
            app._check_connection_entity(
                "binary_sensor.westford_spa_overall_connection"
            )
        )
        assert result["status"] == "critical"
        assert "not found" in result["detail"]

    def test_staleness_ok(self):
        app = _make_app()
        _init_only(app)
        recent = datetime.datetime.utcnow().isoformat()
        app.get_state = AsyncMock(return_value={"last_updated": recent})
        result = _run(app._check_staleness())
        assert result["status"] == "ok"
        assert result["name"] == "Staleness"

    def test_staleness_critical(self):
        app = _make_app()
        _init_only(app)
        old = (
            datetime.datetime.utcnow() - datetime.timedelta(seconds=600)
        ).isoformat()
        app.get_state = AsyncMock(return_value={"last_updated": old})
        result = _run(app._check_staleness())
        assert result["status"] == "critical"
        assert "stale" in result["detail"].lower()

    def test_staleness_entity_not_found(self):
        app = _make_app()
        _init_only(app)
        app.get_state = AsyncMock(return_value=None)
        result = _run(app._check_staleness())
        assert result["status"] == "critical"

    def test_run_checks_reports_with_repair_state(self):
        """_run_checks should include repair_state in the status report."""
        app = _make_app()
        _init_only(app)
        # Mock all checks to return ok
        app.get_state = MagicMock(side_effect=[
            "off",  # auto_repair_enabled helper
            "15",   # auto_repair_delay helper
        ])

        async def mock_checks():
            # Patch individual check methods
            app._check_gateway_ping = AsyncMock(
                return_value={"name": "Gateway Ping", "status": "ok", "detail": "5ms"}
            )
            app._check_connection_entity = AsyncMock(
                return_value={"name": "Overall Connection", "status": "ok", "detail": "connected"}
            )
            app._check_staleness = AsyncMock(
                return_value={"name": "Staleness", "status": "ok", "detail": "Freshest: thermostat_1 updated 10s ago"}
            )
            await app._run_checks()

        _run(mock_checks())

        # Find the report_status call
        report_calls = [
            c for c in app.fire_event.call_args_list
            if c[1].get("command") == "report_status"
        ]
        assert len(report_calls) >= 1
        payload = json.loads(report_calls[-1][1]["payload"])
        assert "repair_state" in payload
        assert payload["repair_state"]["status"] == REPAIR_IDLE


# ---------------------------------------------------------------------------
# Tests — Repair state machine
# ---------------------------------------------------------------------------

class TestRepairStateMachine:
    def test_initial_state_is_idle(self):
        app = _make_app()
        _init_only(app)
        assert app._repair_status == REPAIR_IDLE

    def test_unhealthy_with_auto_repair_enabled_goes_pending(self):
        """When checks fail and auto-repair is enabled, state goes to pending."""
        app = _make_app()
        _init_only(app)
        # Mock auto-repair as enabled
        app._cached_auto_repair_enabled = True
        app._cached_auto_repair_delay_min = 5

        results = [
            {"name": "Gateway Ping", "status": "critical", "detail": "timeout"},
            {"name": "Overall Connection", "status": "ok", "detail": "connected"},
        ]
        app._evaluate_auto_repair(results)

        assert app._repair_status == REPAIR_PENDING
        assert app._auto_repair_deadline is not None
        assert app._unhealthy_since is not None

    def test_unhealthy_without_auto_repair_stays_idle(self):
        """When auto-repair is disabled, state stays idle even when unhealthy."""
        app = _make_app()
        _init_only(app)
        app._cached_auto_repair_enabled = False
        app._cached_auto_repair_delay_min = 15

        results = [
            {"name": "Gateway Ping", "status": "critical", "detail": "timeout"},
        ]
        app._evaluate_auto_repair(results)

        assert app._repair_status == REPAIR_IDLE
        # But should still track unhealthy_since
        assert app._unhealthy_since is not None

    def test_pending_cancelled_when_all_ok(self):
        """Pending repair should be cancelled when all checks pass."""
        app = _make_app()
        _init_only(app)
        app._repair_status = REPAIR_PENDING
        app._auto_repair_deadline = datetime.datetime.now() + datetime.timedelta(minutes=5)
        app._unhealthy_since = datetime.datetime.now()
        app._cached_auto_repair_enabled = True
        app._cached_auto_repair_delay_min = 5

        results = [
            {"name": "Gateway Ping", "status": "ok", "detail": "5ms"},
            {"name": "Overall Connection", "status": "ok", "detail": "connected"},
        ]
        app._evaluate_auto_repair(results)

        assert app._repair_status == REPAIR_IDLE
        assert app._auto_repair_deadline is None
        assert app._unhealthy_since is None

    def test_pending_triggers_repair_at_deadline(self):
        """When deadline is reached, pending should transition to in_progress."""
        app = _make_app()
        _init_only(app)
        app._repair_status = REPAIR_PENDING
        # Deadline in the past
        app._auto_repair_deadline = datetime.datetime.now() - datetime.timedelta(seconds=1)
        app._unhealthy_since = datetime.datetime.now() - datetime.timedelta(minutes=10)
        app._cached_auto_repair_enabled = True
        app._cached_auto_repair_delay_min = 5
        # Mock create_task to prevent actual repair execution
        app.create_task = closing_create_task()

        results = [
            {"name": "Gateway Ping", "status": "critical", "detail": "timeout"},
        ]
        app._evaluate_auto_repair(results)

        assert app._repair_status == REPAIR_IN_PROGRESS

    def test_failed_waits_for_backoff_before_retry(self):
        """A failed repair must not retry before its scheduled backoff."""
        app = _make_app()
        _init_only(app)
        app._repair_status = REPAIR_FAILED
        app._repair_detail = "Did not recover"
        app._repair_attempts = 1
        app._next_retry_at = datetime.datetime.now() + datetime.timedelta(minutes=5)
        app._cached_auto_repair_enabled = True
        app._cached_auto_repair_delay_min = 5
        app.create_task = closing_create_task()

        results = [
            {"name": "Gateway Ping", "status": "critical", "detail": "timeout"},
        ]
        app._evaluate_auto_repair(results)

        assert app._repair_status == REPAIR_FAILED
        app.create_task.assert_not_called()

    def test_failed_retries_after_backoff_expires(self):
        """CrashLoopBackOff: once the backoff expires and checks are still
        critical, the repair retries — a failed repair never ends the episode."""
        app = _make_app()
        _init_only(app)
        app._repair_status = REPAIR_FAILED
        app._repair_attempts = 1
        app._next_retry_at = datetime.datetime.now() - datetime.timedelta(seconds=1)
        app._cached_auto_repair_enabled = True
        app._cached_auto_repair_delay_min = 5
        app.create_task = closing_create_task()

        results = [
            {"name": "Gateway Ping", "status": "critical", "detail": "timeout"},
        ]
        app._evaluate_auto_repair(results)

        assert app._repair_status == REPAIR_IN_PROGRESS
        app.create_task.assert_called_once()

    def test_failed_without_schedule_never_retries(self):
        """FAILED with no next_retry_at (unrepairable, e.g. no switch
        configured) must stay failed."""
        app = _make_app()
        _init_only(app)
        app._repair_status = REPAIR_FAILED
        app._next_retry_at = None
        app._cached_auto_repair_enabled = True
        app._cached_auto_repair_delay_min = 5
        app.create_task = closing_create_task()

        results = [
            {"name": "Gateway Ping", "status": "critical", "detail": "timeout"},
        ]
        app._evaluate_auto_repair(results)

        assert app._repair_status == REPAIR_FAILED
        app.create_task.assert_not_called()

    def test_backoff_doubles_per_failure_and_caps(self):
        """Backoff schedule: delay × 2^(n-1) minutes, capped at
        repair_backoff_max_min."""
        app = _make_app({"repair_backoff_max_min": 60})
        _init_only(app)
        app._cached_auto_repair_delay_min = 15

        expected_minutes = [15, 30, 60, 60, 60]  # doubles then caps at 60
        for n, expected in enumerate(expected_minutes, start=1):
            before = datetime.datetime.now()
            app._register_repair_failure("Did not recover")
            assert app._repair_attempts == n
            assert app._repair_status == REPAIR_FAILED
            delta_min = (app._next_retry_at - before).total_seconds() / 60
            assert abs(delta_min - expected) < 0.1, (
                f"attempt {n}: expected ~{expected}m, got {delta_min:.2f}m"
            )
            assert f"attempt {n}" in app._repair_detail

    def test_recovery_resets_backoff_counter(self):
        """Full recovery ends the episode: attempts and retry schedule reset."""
        app = _make_app()
        _init_only(app)
        app._repair_status = REPAIR_FAILED
        app._repair_attempts = 3
        app._next_retry_at = datetime.datetime.now()

        results = [
            {"name": "Gateway Ping", "status": "ok", "detail": ""},
            {"name": "Overall Connection", "status": "ok", "detail": ""},
            {"name": "Staleness", "status": "ok", "detail": ""},
        ]
        app._evaluate_auto_repair(results)

        assert app._repair_status == REPAIR_IDLE
        assert app._repair_attempts == 0
        assert app._next_retry_at is None

    def test_warning_interlude_slides_failed_backoff(self):
        """A non-critical interlude suspends the FAILED backoff clock: a
        stale retry keeps sliding forward so it can never fire the instant
        critical resumes. The attempt ladder is preserved."""
        app = _make_app()
        _init_only(app)
        app._repair_status = REPAIR_FAILED
        app._repair_attempts = 2
        app._next_retry_at = datetime.datetime.now() - datetime.timedelta(hours=2)
        app._cached_auto_repair_enabled = True
        app._cached_auto_repair_delay_min = 15
        app.create_task = closing_create_task()

        results = [
            {"name": "Gateway Ping", "status": "ok", "detail": "5ms"},
            {"name": "Overall Connection", "status": "warning", "detail": ""},
        ]
        app._evaluate_auto_repair(results)

        assert app._repair_status == REPAIR_FAILED
        assert app._repair_attempts == 2  # ladder preserved
        delta_min = (
            app._next_retry_at - datetime.datetime.now()
        ).total_seconds() / 60
        assert delta_min > 14  # slid to at least delay_min out
        app.create_task.assert_not_called()

    @pytest.mark.parametrize("enabled", [True, False])
    def test_a_partial_recovery_ends_the_wait_for_a_first_repair(self, enabled):
        """Only a sustained critical may power-cycle. Critical, then hours in
        which something answered, then one critical cycle: that one waits a
        full delay of its own."""
        app = _make_app()
        _init_only(app)
        app._cached_auto_repair_enabled = enabled
        app._cached_auto_repair_delay_min = 15
        app.create_task = closing_create_task()
        down = [{"name": "Gateway Ping", "status": "critical", "detail": ""}]
        partial = [{"name": "Gateway Ping", "status": "warning", "detail": ""}]

        app._evaluate_auto_repair(down)
        assert app._repair_status == (REPAIR_PENDING if enabled else REPAIR_IDLE)
        # That first critical cycle was hours ago.
        app._unhealthy_since -= datetime.timedelta(hours=5)
        if enabled:
            app._auto_repair_deadline -= datetime.timedelta(hours=5)
        app._evaluate_auto_repair(partial)
        assert app._repair_status == REPAIR_IDLE
        assert app._auto_repair_deadline is None

        app._cached_auto_repair_enabled = True
        app._evaluate_auto_repair(down)

        app.create_task.assert_not_called()
        assert app._repair_status == REPAIR_PENDING
        assert app._auto_repair_deadline > datetime.datetime.now() + datetime.timedelta(minutes=14)

    def test_success_relapse_starts_fresh_episode(self):
        """SUCCESS followed by critical (before an all-ok cycle) must start
        a fresh episode, not trap in SUCCESS forever."""
        app = _make_app()
        _init_only(app)
        app._repair_status = REPAIR_SUCCESS
        app._cached_auto_repair_enabled = True
        app._cached_auto_repair_delay_min = 15
        app.create_task = closing_create_task()

        results = [
            {"name": "Gateway Ping", "status": "critical", "detail": "timeout"},
        ]
        app._evaluate_auto_repair(results)

        # Demoted into a fresh grace-gated episode
        assert app._repair_status == REPAIR_PENDING
        assert app._unhealthy_since is not None
        app.create_task.assert_not_called()

    def test_failed_due_retry_blocked_when_disabled(self):
        """Disabling auto-repair mid-backoff must block a due retry."""
        app = _make_app()
        _init_only(app)
        app._repair_status = REPAIR_FAILED
        app._repair_attempts = 1
        app._next_retry_at = datetime.datetime.now() - datetime.timedelta(seconds=1)
        app._cached_auto_repair_enabled = False
        app._cached_auto_repair_delay_min = 15
        app.create_task = closing_create_task()

        results = [
            {"name": "Gateway Ping", "status": "critical", "detail": "timeout"},
        ]
        app._evaluate_auto_repair(results)

        assert app._repair_status == REPAIR_FAILED
        app.create_task.assert_not_called()

    def test_manual_repair_ignored_mid_repair_keeps_ladder(self):
        """A manual repair tap during an in-flight repair is ignored and
        must NOT wipe the backoff counters."""
        app = _make_app()
        _init_only(app)
        app._repair_status = REPAIR_IN_PROGRESS
        app._repair_attempts = 3
        retry_at = datetime.datetime.now() + datetime.timedelta(hours=1)
        app._next_retry_at = retry_at
        app.create_task = closing_create_task()

        app._on_repair_command(
            "health_check_repair_spa", {"action": "start_repair"}, None
        )

        assert app._repair_attempts == 3
        assert app._next_retry_at == retry_at
        app.create_task.assert_not_called()

    def test_manual_repair_resets_backoff_counter(self):
        """Manual repair starts a fresh backoff episode."""
        app = _make_app()
        _init_only(app)
        app._repair_status = REPAIR_FAILED
        app._repair_attempts = 4
        app._next_retry_at = datetime.datetime.now() + datetime.timedelta(hours=2)
        app.create_task = closing_create_task()

        app._on_repair_command("health_check_repair_spa", {"action": "start_repair"}, None)

        assert app._repair_attempts == 0
        assert app._repair_status == REPAIR_IN_PROGRESS

    def test_failed_clears_when_checks_recover(self):
        """REPAIR_FAILED should reset to IDLE when all checks pass."""
        app = _make_app()
        _init_only(app)
        app._repair_status = REPAIR_FAILED
        app._repair_detail = "Did not recover after 300s"
        app._unhealthy_since = datetime.datetime.now()

        results = [
            {"name": "Gateway Ping", "status": "ok", "detail": ""},
            {"name": "Overall Connection", "status": "ok", "detail": ""},
            {"name": "Staleness", "status": "ok", "detail": ""},
        ]
        app._evaluate_auto_repair(results)

        assert app._repair_status == REPAIR_IDLE
        assert app._repair_detail == ""
        assert app._unhealthy_since is None

    def test_manual_repair_resets_from_failed(self):
        """Manual start_repair should reset from failed state."""
        app = _make_app()
        _init_only(app)
        app._repair_status = REPAIR_FAILED
        app.create_task = closing_create_task()

        app._start_repair()

        assert app._repair_status == REPAIR_IN_PROGRESS

    def test_unknown_status_does_not_trigger_auto_repair(self):
        """Unknown status (AppDaemon may be partially up) should not trigger repair."""
        app = _make_app()
        _init_only(app)
        app._cached_auto_repair_enabled = True
        app._cached_auto_repair_delay_min = 5

        results = [
            {"name": "Gateway Ping", "status": "unknown", "detail": ""},
        ]
        app._evaluate_auto_repair(results)

        assert app._repair_status == REPAIR_IDLE
        assert app._unhealthy_since is None

    def test_success_clears_on_all_ok(self):
        """Success state should return to idle when all checks pass."""
        app = _make_app()
        _init_only(app)
        app._repair_status = REPAIR_SUCCESS
        app._repair_detail = "Recovered"
        app._cached_auto_repair_enabled = True
        app._cached_auto_repair_delay_min = 5

        results = [
            {"name": "Gateway Ping", "status": "ok", "detail": "5ms"},
        ]
        app._evaluate_auto_repair(results)

        assert app._repair_status == REPAIR_IDLE

    def test_no_repair_switch_fails_immediately(self):
        """start_repair without a repair_switch should immediately fail."""
        app = _make_app({"repair_switch": ""})
        _init_only(app)

        app._start_repair()

        assert app._repair_status == REPAIR_FAILED
        assert "No repair switch" in app._repair_detail


# ---------------------------------------------------------------------------
# Tests — Repair execution
# ---------------------------------------------------------------------------

class TestRepairExecution:
    def test_execute_repair_success(self):
        """Successful repair should set status to success."""
        app = _make_app({"repair_recovery_wait_s": 10})
        _init_only(app)
        _switch_reports(app)
        app._repair_status = REPAIR_IN_PROGRESS

        # Mock health checks to return ok after power cycle
        app._run_health_checks_only = AsyncMock(
            return_value=[
                {"name": "Gateway Ping", "status": "ok", "detail": "5ms"},
                {"name": "Overall Connection", "status": "ok", "detail": "connected"},
            ]
        )

        _run(app._execute_repair())

        assert app._repair_status == REPAIR_SUCCESS
        assert "Recovered" in app._repair_detail

        # Verify switch was toggled
        service_calls = [c[0][0] for c in app.call_service.call_args_list]
        assert "switch/turn_off" in service_calls
        assert "switch/turn_on" in service_calls

    def test_execute_repair_timeout(self):
        """Failed repair should set status to failed after timeout."""
        app = _make_app({"repair_recovery_wait_s": 10})
        _init_only(app)
        _switch_reports(app)
        app._repair_status = REPAIR_IN_PROGRESS

        # Mock health checks to always return critical
        app._run_health_checks_only = AsyncMock(
            return_value=[
                {"name": "Gateway Ping", "status": "critical", "detail": "timeout"},
            ]
        )

        _run(app._execute_repair())

        assert app._repair_status == REPAIR_FAILED
        assert "Did not recover" in app._repair_detail
        # Failure must schedule a backoff retry (terminal-FAILED mutant fails)
        assert app._repair_attempts == 1
        delta_min = (
            app._next_retry_at - datetime.datetime.now()
        ).total_seconds() / 60
        assert abs(delta_min - app._cached_auto_repair_delay_min) < 0.5

    def test_execute_repair_error_handling(self):
        """Errors during repair should set status to failed."""
        app = _make_app()
        _init_only(app)
        app._repair_status = REPAIR_IN_PROGRESS
        app.call_service = MagicMock(side_effect=Exception("Service unavailable"))

        _run(app._execute_repair())

        assert app._repair_status == REPAIR_FAILED
        assert "error" in app._repair_detail.lower()
        assert app._repair_attempts == 1
        assert app._next_retry_at is not None

    def test_power_off_default_is_60(self):
        """Default power-off hold is 60s (10s proved too short for a wedged
        in.touch3)."""
        app = _make_app()
        del app.args["repair_power_off_s"]
        _init_only(app)
        assert app._repair_power_off_s == 60

    def test_power_off_hold_used_in_execute(self):
        """_execute_repair holds power off for repair_power_off_s."""
        app = _make_app({"repair_power_off_s": 37, "repair_recovery_wait_s": 10})
        _init_only(app)
        _switch_reports(app)
        app._repair_status = REPAIR_IN_PROGRESS
        app._run_health_checks_only = AsyncMock(
            return_value=[
                {"name": "Gateway Ping", "status": "ok", "detail": "5ms"},
            ]
        )
        with patch(
            "health_checks.checker_apps.spa_health_checker.spa_health_checker.asyncio.sleep",
            new_callable=AsyncMock,
        ) as mock_sleep:
            _run(app._execute_repair())
        assert 37 in [c[0][0] for c in mock_sleep.call_args_list]


class TestTurnOnConfirmation:
    """The spa's power cycle goes through ``shared/switch_power_cycle``: the
    switch must report ``on`` before the recovery wait, with one retry, and a
    switch that never comes back fails the attempt at once — climbing the
    backoff ladder like any other failed attempt. ``get_state`` is an
    ``AsyncMock`` (the ``_make_app`` default is a sync ``MagicMock``, which
    would make every "not on" assertion pass for the wrong reason)."""

    _OK = [{"name": "Gateway Ping", "status": "ok", "detail": "5ms"}]

    def _app(self):
        app = _make_app({"repair_recovery_wait_s": 10})
        _init_only(app)
        app._repair_status = REPAIR_IN_PROGRESS
        app._cached_auto_repair_delay_min = 15
        return app

    def test_confirmed_on_first_try(self):
        app = self._app()
        _switch_reports(app)
        app._run_health_checks_only = AsyncMock(return_value=self._OK)

        _run(app._execute_repair())

        assert _turn_ons(app) == 1
        assert app._repair_status == REPAIR_SUCCESS
        assert app._repair_attempts == 0

    def test_confirmed_only_after_the_retry(self):
        app = self._app()
        _switch_reports(app, on_after_turn_ons=2)
        turn_ons_when_recovery_polled: list[int] = []

        async def _checks():
            turn_ons_when_recovery_polled.append(_turn_ons(app))
            return self._OK

        app._run_health_checks_only = AsyncMock(side_effect=_checks)

        _run(app._execute_repair())

        assert _turn_ons(app) == 2
        assert app._repair_status == REPAIR_SUCCESS
        assert turn_ons_when_recovery_polled == [2]

    def test_never_on_is_a_failed_attempt_on_the_ladder(self):
        app = self._app()
        _switch_reports(app, on_after_turn_ons=None)
        app._run_health_checks_only = AsyncMock(return_value=self._OK)
        before = datetime.datetime.now()

        _run(app._execute_repair())

        assert _turn_ons(app) == 2
        app._run_health_checks_only.assert_not_awaited()
        assert app._repair_status == REPAIR_FAILED
        assert app._repair_detail.startswith(
            f"{SWITCH} did not turn back on — check the outlet (attempt 1; retry at "
        )
        # Counts as attempt 1: the next retry is one dwell out (15 min).
        assert app._repair_attempts == 1
        delta_min = (app._next_retry_at - before).total_seconds() / 60
        assert abs(delta_min - 15) < 0.5
        payloads = [
            json.loads(c[1]["payload"])
            for c in app.fire_event.call_args_list
            if c[1].get("command") == "report_status"
        ]
        assert payloads[-1]["repair_events"] == [{"result": "failed"}]
        assert payloads[-1]["repair_state"]["repair_attempts"] == 1

    def test_second_never_on_doubles_the_backoff(self):
        app = self._app()
        app._repair_attempts = 1  # one failed attempt already this episode
        _switch_reports(app, on_after_turn_ons=None)
        app._run_health_checks_only = AsyncMock(return_value=self._OK)
        before = datetime.datetime.now()

        _run(app._execute_repair())

        assert app._repair_attempts == 2
        delta_min = (app._next_retry_at - before).total_seconds() / 60
        assert abs(delta_min - 30) < 0.5

    def test_never_off_note_reaches_the_failure_detail_as_a_normal_attempt(self):
        """The switch reads on but never reported off: not a failure by itself
        (the outlet may still have cycled), but if the spa then does not
        recover the detail says so — and it is an ordinary attempt on the
        ladder."""
        app = self._app()
        stale = (
            datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=1)
        ).isoformat()
        app.get_state = AsyncMock(
            return_value={"entity_id": SWITCH, "state": "on", "last_changed": stale}
        )
        app._run_health_checks_only = AsyncMock(
            return_value=[{"name": "Gateway Ping", "status": "critical", "detail": "timeout"}]
        )

        _run(app._execute_repair())

        assert _turn_ons(app) == 1
        assert app._repair_status == REPAIR_FAILED
        assert app._repair_detail.startswith(
            "Did not recover after 10s (the outlet never reported off — it may "
            "not have been power cycled) (attempt 1; retry at "
        )
        assert app._repair_attempts == 1

    def test_never_off_note_is_only_logged_on_success(self):
        app = self._app()
        stale = (
            datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=1)
        ).isoformat()
        app.get_state = AsyncMock(
            return_value={"entity_id": SWITCH, "state": "on", "last_changed": stale}
        )
        app._run_health_checks_only = AsyncMock(return_value=self._OK)

        _run(app._execute_repair())

        assert app._repair_status == REPAIR_SUCCESS
        assert app._repair_detail == "Recovered after 5s"
        assert any(
            c[1].get("level") == "INFO" and "never reported off" in c[0][0]
            for c in app.log.call_args_list
        )

    def test_recovery_wait_ends_by_wall_clock(self):
        """Slow checks count: every check here takes 60 s, so a 300 s wait is
        6 checks, not 60 — and the failure is one attempt on the ladder."""
        app = _make_app({"repair_recovery_wait_s": 300})
        _init_only(app)
        app._repair_status = REPAIR_IN_PROGRESS
        app._cached_auto_repair_delay_min = 15
        _switch_reports(app)
        clock = {"now": 1000.0}

        async def _slow_checks():
            clock["now"] += 60
            return [{"name": "Gateway Ping", "status": "critical", "detail": "timeout"}]

        app._run_health_checks_only = AsyncMock(side_effect=_slow_checks)

        with patch("time.monotonic", new=lambda: clock["now"]):
            _run(app._execute_repair())

        assert app._run_health_checks_only.await_count == 6  # starts at 0, 60, …, 300 s
        assert app._repair_status == REPAIR_FAILED
        assert app._repair_attempts == 1

    def test_missing_entity_fails(self):
        app = self._app()
        app.get_state = AsyncMock(return_value=None)
        app._run_health_checks_only = AsyncMock(return_value=self._OK)

        _run(app._execute_repair())

        assert app._repair_status == REPAIR_FAILED
        assert app._repair_attempts == 1
        app._run_health_checks_only.assert_not_awaited()


# ---------------------------------------------------------------------------
# Tests — repair_events emission (metrics instrumentation)
# ---------------------------------------------------------------------------

class TestRepairEventsEmission:
    def _report_status_payloads(self, app: SpaHealthChecker) -> list[dict]:
        return [
            json.loads(c[1]["payload"])
            for c in app.fire_event.call_args_list
            if c[1].get("command") == "report_status"
        ]

    def test_success_emits_repair_event_on_immediate_report(self):
        """A successful repair should carry a success repair_event on the
        report_status call that fires immediately upon recovery."""
        app = _make_app({"repair_recovery_wait_s": 10})
        _init_only(app)
        _switch_reports(app)
        app._repair_status = REPAIR_IN_PROGRESS

        app._run_health_checks_only = AsyncMock(
            return_value=[
                {"name": "Gateway Ping", "status": "ok", "detail": "5ms"},
            ]
        )

        _run(app._execute_repair())

        payloads = self._report_status_payloads(app)
        assert len(payloads) >= 1
        last = payloads[-1]
        assert "repair_events" in last
        assert len(last["repair_events"]) == 1
        ev = last["repair_events"][0]
        assert ev["result"] == "success"
        assert ev["duration_s"] == 5  # first poll tick at REPAIR_POLL_INTERVAL_S
        assert "device" not in ev  # single repair_switch — whole-checker repair

        # Buffer must be drained (not repeated on the next report)
        assert app._pending_repair_events == []

    def test_timeout_emits_failed_repair_event_with_wait_budget(self):
        """A repair that times out should emit a failed event whose
        duration_s is the configured recovery-wait budget."""
        app = _make_app({"repair_recovery_wait_s": 10})
        _init_only(app)
        _switch_reports(app)
        app._repair_status = REPAIR_IN_PROGRESS

        app._run_health_checks_only = AsyncMock(
            return_value=[
                {"name": "Gateway Ping", "status": "critical", "detail": "timeout"},
            ]
        )

        _run(app._execute_repair())

        payloads = self._report_status_payloads(app)
        last = payloads[-1]
        assert "repair_events" in last
        ev = last["repair_events"][0]
        assert ev["result"] == "failed"
        assert ev["duration_s"] == 10
        assert app._pending_repair_events == []

    def test_exception_emits_failed_repair_event_without_duration(self):
        """A repair aborted by an exception should emit a failed event with
        no duration_s (genuinely unknown elapsed/timeout budget)."""
        app = _make_app()
        _init_only(app)
        app._repair_status = REPAIR_IN_PROGRESS
        app.call_service = MagicMock(side_effect=Exception("Service unavailable"))

        _run(app._execute_repair())

        payloads = self._report_status_payloads(app)
        last = payloads[-1]
        assert "repair_events" in last
        ev = last["repair_events"][0]
        assert ev["result"] == "failed"
        assert "duration_s" not in ev
        assert app._pending_repair_events == []

    def test_repair_event_not_repeated_on_subsequent_report(self):
        """Once drained, a repair_event must not reappear on the next
        report_status payload (edge-event semantics — no double counting)."""
        app = _make_app({"repair_recovery_wait_s": 10})
        _init_only(app)
        _switch_reports(app)
        app._repair_status = REPAIR_IN_PROGRESS
        app._run_health_checks_only = AsyncMock(
            return_value=[{"name": "Gateway Ping", "status": "ok", "detail": "5ms"}]
        )
        _run(app._execute_repair())

        # A subsequent status-only report should carry no repair_events.
        app.fire_event.reset_mock()
        app._report_repair_status_only()
        payloads = self._report_status_payloads(app)
        assert len(payloads) == 1
        assert "repair_events" not in payloads[0]

    def test_run_checks_drains_pending_repair_event(self):
        """If a repair_event is buffered when _run_checks fires its regular
        report, that report must carry it (drain happens everywhere)."""
        app = _make_app()
        _init_only(app)
        app._pending_repair_events = [{"result": "success", "duration_s": 42}]

        app.get_state = MagicMock(side_effect=["off", "15"])

        async def mock_checks():
            app._check_gateway_ping = AsyncMock(
                return_value={"name": "Gateway Ping", "status": "ok", "detail": "5ms"}
            )
            app._check_connection_entity = AsyncMock(
                return_value={"name": "Overall Connection", "status": "ok", "detail": "connected"}
            )
            app._check_staleness = AsyncMock(
                return_value={"name": "Staleness", "status": "ok", "detail": "fresh"}
            )
            await app._run_checks()

        _run(mock_checks())

        payloads = self._report_status_payloads(app)
        last = payloads[-1]
        assert last["repair_events"] == [{"result": "success", "duration_s": 42}]
        assert app._pending_repair_events == []

    def test_no_repair_events_key_when_buffer_empty(self):
        """report_status payloads should omit repair_events entirely when
        nothing is pending (no empty-list noise)."""
        app = _make_app()
        _init_only(app)

        app.get_state = MagicMock(side_effect=["off", "15"])

        async def mock_checks():
            app._check_gateway_ping = AsyncMock(
                return_value={"name": "Gateway Ping", "status": "ok", "detail": "5ms"}
            )
            app._check_connection_entity = AsyncMock(
                return_value={"name": "Overall Connection", "status": "ok", "detail": "connected"}
            )
            app._check_staleness = AsyncMock(
                return_value={"name": "Staleness", "status": "ok", "detail": "fresh"}
            )
            await app._run_checks()

        _run(mock_checks())

        payloads = self._report_status_payloads(app)
        assert "repair_events" not in payloads[-1]


# ---------------------------------------------------------------------------
# Tests — Repair config updates
# ---------------------------------------------------------------------------

class TestRepairConfig:
    def test_build_repair_state(self):
        """_build_repair_state should return a complete dict."""
        app = _make_app()
        _init_only(app)
        app._cached_auto_repair_enabled = False
        app._cached_auto_repair_delay_min = 15

        state = app._build_repair_state()

        assert state["status"] == REPAIR_IDLE
        assert state["auto_repair_enabled"] is False
        assert state["auto_repair_delay_min"] == 15
        assert state["auto_repair_deadline"] is None


# ---------------------------------------------------------------------------
# Tests — Repair command handler
# ---------------------------------------------------------------------------

class TestRepairCommandHandler:
    def test_start_repair_command(self):
        app = _make_app()
        _init_only(app)
        app.create_task = closing_create_task()

        app._on_repair_command(
            "health_check_repair_spa",
            {"action": "start_repair"},
            {},
        )

        assert app._repair_status == REPAIR_IN_PROGRESS

    def test_cancel_repair_command_while_pending(self):
        """cancel_repair command resets pending state to idle."""
        app = _make_app()
        _init_only(app)
        app._repair_status = REPAIR_PENDING
        app._repair_detail = "Auto-repair at 2025-01-01T00:00:00"
        app._auto_repair_deadline = datetime.datetime.now() + datetime.timedelta(minutes=5)
        app._unhealthy_since = datetime.datetime.now()

        app._on_repair_command(
            "health_check_repair_spa",
            {"action": "cancel_repair"},
            {},
        )

        assert app._repair_status == REPAIR_IDLE
        assert app._repair_detail == ""
        assert app._auto_repair_deadline is None
        assert app._unhealthy_since is None
        # Should fire a status report
        report_calls = [
            c for c in app.fire_event.call_args_list
            if c[1].get("command") == "report_status"
        ]
        assert len(report_calls) >= 1

    def test_cancel_repair_rejected_when_not_pending(self):
        """cancel_repair logs a warning and does nothing when status is not pending."""
        app = _make_app()
        _init_only(app)
        app._repair_status = REPAIR_IDLE

        app._on_repair_command(
            "health_check_repair_spa",
            {"action": "cancel_repair"},
            {},
        )

        assert app._repair_status == REPAIR_IDLE
        # Should have logged a warning
        warning_calls = [
            c for c in app.log.call_args_list
            if c[1].get("level") == "WARNING" or (len(c[0]) > 1 and c[0][1] == "WARNING")
        ]
        assert len(warning_calls) >= 1


# ---------------------------------------------------------------------------
# Tests — Auto-repair cross-check interaction
# ---------------------------------------------------------------------------

class TestAutoRepairCrossCheck:
    def test_partial_failure_does_not_trigger_auto_repair(self):
        """With 3 checks where only 1 is critical, cross-check downgrades it to
        warning before _evaluate_auto_repair runs — auto-repair must NOT trigger."""
        app = _make_app()
        _init_only(app)
        app._cached_auto_repair_enabled = True
        app._cached_auto_repair_delay_min = 5

        # Simulate post-cross-check results: 1-of-3 critical → downgraded to warning
        results = [
            {"name": "Gateway Ping", "status": "warning", "detail": "timeout (partial failure)"},
            {"name": "Overall Connection", "status": "ok", "detail": "connected"},
            {"name": "Transport Connection", "status": "ok", "detail": "connected"},
        ]
        app._evaluate_auto_repair(results)

        # No critical → auto-repair must not trigger
        assert app._repair_status == REPAIR_IDLE
        assert app._unhealthy_since is None

    def test_all_critical_triggers_auto_repair(self):
        """When all checks are critical (cross-check leaves them as critical),
        auto-repair should go to pending."""
        app = _make_app()
        _init_only(app)
        app._cached_auto_repair_enabled = True
        app._cached_auto_repair_delay_min = 5

        # All critical — cross-check leaves them unchanged
        results = [
            {"name": "Gateway Ping", "status": "critical", "detail": "timeout"},
            {"name": "Overall Connection", "status": "critical", "detail": "State: off"},
            {"name": "Transport Connection", "status": "critical", "detail": "State: off"},
        ]
        app._evaluate_auto_repair(results)

        assert app._repair_status == REPAIR_PENDING
        assert app._auto_repair_deadline is not None
        assert app._unhealthy_since is not None


# ---------------------------------------------------------------------------
# Tests — Multi-entity staleness
# ---------------------------------------------------------------------------

class TestMultiEntityStaleness:
    def test_staleness_ok_when_one_entity_is_fresh(self):
        """Returns ok when at least one entity is within the threshold."""
        app = _make_app(extra_args={
            "staleness_entities": [
                "climate.spa_thermostat",
                "sensor.spa_temperature",
            ],
            "staleness_threshold_s": 300,
        })
        _init_only(app)

        recent = datetime.datetime.utcnow().isoformat()
        old = (datetime.datetime.utcnow() - datetime.timedelta(seconds=600)).isoformat()

        # First entity is stale, second is fresh
        app.get_state = AsyncMock(side_effect=[
            {"last_updated": old},    # climate.spa_thermostat — stale
            {"last_updated": recent}, # sensor.spa_temperature — fresh
        ])

        result = _run(app._check_staleness())

        assert result["status"] == "ok"
        assert result["name"] == "Staleness"
        assert "spa_temperature" in result["detail"]

    def test_staleness_critical_when_all_entities_stale(self):
        """Returns critical when all entities exceed the threshold."""
        app = _make_app(extra_args={
            "staleness_entities": [
                "climate.spa_thermostat",
                "sensor.spa_temperature",
            ],
            "staleness_threshold_s": 300,
        })
        _init_only(app)

        old1 = (datetime.datetime.utcnow() - datetime.timedelta(seconds=700)).isoformat()
        old2 = (datetime.datetime.utcnow() - datetime.timedelta(seconds=600)).isoformat()

        # Both stale; old2 is the freshest (600s < 700s)
        app.get_state = AsyncMock(side_effect=[
            {"last_updated": old1},
            {"last_updated": old2},
        ])

        result = _run(app._check_staleness())

        assert result["status"] == "critical"
        assert result["name"] == "Staleness"
        assert "All 2 entities stale" in result["detail"]
        assert "600" in result["detail"] or "599" in result["detail"]  # freshest age


class TestStalenessIgnoresUnavailable:
    """An entity that just flipped to ``unavailable`` has a brand-new
    ``last_updated`` but no data — it must not read as fresh."""

    _ARGS = {
        "staleness_entities": ["climate.spa_thermostat", "light.spa_light"],
        "staleness_threshold_s": 300,
    }

    def test_all_unavailable_is_critical_even_when_just_updated(self):
        app = _make_app(extra_args=self._ARGS)
        _init_only(app)
        recent = datetime.datetime.utcnow().isoformat()
        app.get_state = AsyncMock(side_effect=[
            {"state": "unavailable", "last_updated": recent},
            {"state": "unavailable", "last_updated": recent},
        ])

        result = _run(app._check_staleness())

        assert result["status"] == "critical"
        assert "2 of 2 entities unavailable" in result["detail"]

    def test_unavailable_entity_does_not_mask_a_stale_one(self):
        app = _make_app(extra_args=self._ARGS)
        _init_only(app)
        recent = datetime.datetime.utcnow().isoformat()
        old = (datetime.datetime.utcnow() - datetime.timedelta(seconds=600)).isoformat()
        app.get_state = AsyncMock(side_effect=[
            {"state": "unavailable", "last_updated": recent},
            {"state": "off", "last_updated": old},
        ])

        result = _run(app._check_staleness())

        assert result["status"] == "critical"
        assert "All 1 reporting entities stale, 1 unavailable" in result["detail"]
        app.log.assert_any_call(
            "Staleness: 1 of 2 entities unavailable, not counted as fresh: "
            "spa_thermostat",
            level="WARNING",
        )

    def test_fresh_available_entity_still_passes(self):
        app = _make_app(extra_args=self._ARGS)
        _init_only(app)
        recent = datetime.datetime.utcnow().isoformat()
        app.get_state = AsyncMock(side_effect=[
            {"state": "unavailable", "last_updated": recent},
            {"state": "heat", "last_updated": recent},
        ])

        result = _run(app._check_staleness())

        assert result["status"] == "ok"
        assert "spa_light" in result["detail"]

    def test_dead_gateway_stays_critical_through_cross_check(self):
        """Ping dead + connection off + every entity unavailable is a total
        outage: nothing passes, so the cross-check must not downgrade it and
        auto-repair gets to see a critical."""
        app = _make_app(extra_args=self._ARGS)
        _init_only(app)
        recent = datetime.datetime.utcnow().isoformat()
        app._check_gateway_ping = AsyncMock(return_value={
            "name": "Gateway Ping", "status": "critical", "detail": "timeout",
        })
        app._check_connection_entity = AsyncMock(return_value={
            "name": "Overall Connection", "status": "critical", "detail": "off",
        })
        app._refresh_auto_repair_config = AsyncMock()
        app.get_state = AsyncMock(return_value={
            "state": "unavailable", "last_updated": recent,
        })
        seen = {}
        app._evaluate_auto_repair = lambda results: seen.update(
            statuses=[r["status"] for r in results]
        )

        _run(app._run_checks())

        assert seen["statuses"] and set(seen["statuses"]) == {"critical"}
