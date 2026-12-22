"""Network Protocol Health Checker — generic, config-driven checker app.

A single class that can be instantiated multiple times (Zigbee, Z-Wave,
Thread, etc.) with different configuration.  Each instance performs three
checks on a configurable interval:

1. **Entity state** — verify an HA entity matches an expected healthy state
2. **Radio ping** — ICMP ping a PoE radio/coordinator hostname
3. **Web UI** — HTTP GET a management web UI URL

Results are reported to the Health Check Controller via HA events.
This app never calls ``get_app()`` — communication is event-only so
the controller can run in production while new checkers are developed
on a laptop.
"""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path
from typing import Any, Dict, List

# Add health_checks package root so we can import shared utilities
_health_checks_root = str(Path(__file__).resolve().parents[2])
if _health_checks_root not in sys.path:
    sys.path.insert(0, _health_checks_root)

# Shared providers live beside apps/ in development.
_appdaemon_root = str(Path(__file__).resolve().parents[4])
if _appdaemon_root not in sys.path:
    sys.path.insert(0, _appdaemon_root)

import hassapi as hass

from providers.secrets import redact_url, resolve_arg_secret

from shared.check_utils import apply_cross_check, http_check, ping_check

logger = logging.getLogger(__name__)


class NetworkProtocolChecker(hass.Hass):
    """Config-driven health checker for network protocol stacks."""

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def initialize(self) -> None:
        self._configure()
        # Schedule startup only once the WHOLE _configure() chain has run.
        # AppDaemon can fire this run_in(0) callback, and so start
        # _async_startup, while initialize() is still executing. When the
        # schedule sat at the end of the base initialize(), a subclass that
        # set its own state after super().initialize() raced it: on
        # 2026-10-03 the Z-Wave checker's startup ran ~200 ms before
        # RepairableNetworkProtocolChecker had set _repair_attempts, died on
        # an AttributeError, never registered, and every checker depending
        # on "zwave" read unknown until the app was restarted. Subclasses
        # override _configure(), never initialize().
        self.run_in(self._on_startup, 0)

    def _configure(self) -> None:
        """Read args and build state. Must not schedule anything."""
        args = self.args or {}

        # Identity
        self._checker_id: str = args.get("checker_id", "unknown")
        self._checker_name: str = args.get("checker_name", self._checker_id)

        # Entity check
        self._entity_id: str = args.get("entity_id", "")
        # YAML may coerce "on"/"off" to bool True/False — reverse it
        raw_state = args.get("entity_healthy_state", "")
        if isinstance(raw_state, bool):
            self._entity_healthy_state = "on" if raw_state else "off"
        else:
            self._entity_healthy_state = str(raw_state)
        self._entity_check_name: str = args.get("entity_check_name", "Entity State")

        # Radio ping check
        self._radio_host: str = args.get("radio_host", "")
        self._radio_check_name: str = args.get("radio_check_name", "Radio Ping")

        # Web UI check
        self._web_ui_url: str = resolve_arg_secret(args, "web_ui_url", default="")
        self._web_ui_check_name: str = args.get("web_ui_check_name", "Web UI")

        # Dependencies (list of dicts with checker_id, optional affects_checks)
        # "health_dependencies" avoids collision with AppDaemon's built-in
        # "dependencies" key (which controls app start ordering)
        self._dependencies: List[Dict[str, Any]] = args.get("health_dependencies", [])

        # Timing
        self._check_interval_s: int = int(args.get("check_interval_s", 180))

        # One-shot repair edge events, drained onto the next report_status
        # payload by _build_report_payload. Only populated by repair-capable
        # subclasses (see RepairableNetworkProtocolChecker).
        self._pending_repair_events: List[Dict[str, Any]] = []

        self.log(
            f"NetworkProtocolChecker initialising: id={self._checker_id}, "
            f"name={self._checker_name}, entity={self._entity_id}, "
            f"radio={self._radio_host}, web_ui_configured={bool(self._web_ui_url)}, "
            f"interval={self._check_interval_s}s",
            level="INFO",
        )

    def _on_startup(self, kwargs: Any) -> None:
        """run_in callback — launches the async startup coroutine."""
        self.create_task(self._async_startup())

    async def _async_startup(self) -> None:
        """Register with controller, set up listeners and timer."""
        # Register with controller
        self._register()

        # Listen for controller ready (re-register if controller restarts)
        self.listen_event(self._on_controller_ready, "health_check_controller_ready")

        # Listen for force-recheck requests
        self.listen_event(self._on_recheck, "health_check_recheck")

        # Run first check after a short delay, then start periodic timer
        self.run_in(self._first_check, 5)

        self.log(
            f"NetworkProtocolChecker '{self._checker_name}' started",
            level="INFO",
        )

    def _first_check(self, kwargs: Any) -> None:
        """Run the first check cycle immediately, then start periodic timer."""
        self.create_task(self._run_checks())
        self.run_every(
            self._check_tick,
            f"now+{self._check_interval_s}",
            self._check_interval_s,
        )

    # ------------------------------------------------------------------
    # Registration
    # ------------------------------------------------------------------

    def _register(self) -> None:
        """Fire registration event to the controller."""
        check_names = self._build_check_names()
        payload: Dict[str, Any] = {
            "checker_id": self._checker_id,
            "checker_name": self._checker_name,
            "check_names": check_names,
        }
        if self._dependencies:
            payload["dependencies"] = self._dependencies
        self.fire_event(
            "health_check_command",
            command="register_checker",
            payload=json.dumps(payload),
        )
        dep_ids = [d.get("checker_id", "?") for d in self._dependencies]
        self.log(
            f"Registered '{self._checker_name}' with checks: {check_names}"
            f"{f', dependencies: {dep_ids}' if dep_ids else ''}",
            level="INFO",
        )

    def _build_check_names(self) -> List[str]:
        """Build list of check names based on configured checks."""
        names = []
        if self._entity_id:
            names.append(self._entity_check_name)
        if self._radio_host:
            names.append(self._radio_check_name)
        if self._web_ui_url:
            names.append(self._web_ui_check_name)
        return names

    # ------------------------------------------------------------------
    # Event handlers
    # ------------------------------------------------------------------

    def _on_controller_ready(
        self, event_name: str, data: dict, kwargs: Any
    ) -> None:
        """Re-register when controller (re)starts."""
        self.log(
            f"Controller ready — re-registering '{self._checker_name}'",
            level="INFO",
        )
        self._register()

    def _on_recheck(self, event_name: str, data: dict, kwargs: Any) -> None:
        """Run checks immediately on force-recheck request."""
        self.log(
            f"Force recheck requested for '{self._checker_name}'",
            level="INFO",
        )
        self.create_task(self._run_checks())

    def _check_tick(self, kwargs: Any) -> None:
        """Periodic timer callback — launches async check cycle."""
        self.create_task(self._run_checks())

    # ------------------------------------------------------------------
    # Check execution
    # ------------------------------------------------------------------

    async def _run_checks(self) -> None:
        """Execute all configured checks and report results."""
        results = await self._run_checks_only()

        # Cross-check: downgrade critical→warning for partial failures
        apply_cross_check(results)

        # Report to controller
        self.fire_event(
            "health_check_command",
            command="report_status",
            payload=json.dumps(self._build_report_payload(results)),
        )

        status_parts = [f"{r['name']}={r['status']}" for r in results]
        self.log(
            f"Check cycle complete for '{self._checker_name}': "
            f"{', '.join(status_parts)}",
            level="INFO",
        )

    async def _run_checks_only(self) -> List[Dict[str, str]]:
        """Run all configured checks and return raw results without reporting.

        Statuses are un-cross-checked here on purpose: repair-capable
        subclasses need the raw ``critical`` signal to decide whether to act
        (``apply_cross_check`` would mask it as ``warning``).
        """
        results: List[Dict[str, str]] = []

        # 1. Entity state check
        if self._entity_id:
            results.append(await self._check_entity_state())

        # 2. Radio ping check
        if self._radio_host:
            results.append(await self._check_radio_ping())

        # 3. Web UI check
        if self._web_ui_url:
            results.append(await self._check_web_ui())

        return results

    def _build_report_payload(
        self, results: List[Dict[str, str]]
    ) -> Dict[str, Any]:
        """Build the report_status payload.

        Subclasses extend this to add ``repair_state``.  Drains any pending
        repair edge events so they ride along on the very next
        report_status call — they are one-shot and must never be sent twice.
        """
        payload: Dict[str, Any] = {
            "checker_id": self._checker_id,
            "results": results,
        }
        if self._pending_repair_events:
            payload["repair_events"] = self._pending_repair_events
            self._pending_repair_events = []
        return payload

    async def _check_entity_state(self) -> Dict[str, str]:
        """Check whether the monitored HA entity is in its healthy state."""
        try:
            state = await self.get_state(self._entity_id)
            if state is None:
                return {
                    "name": self._entity_check_name,
                    "status": "critical",
                    "detail": "Entity not found",
                }
            if str(state) == self._entity_healthy_state:
                return {
                    "name": self._entity_check_name,
                    "status": "ok",
                    "detail": str(state),
                }
            return {
                "name": self._entity_check_name,
                "status": "critical",
                "detail": f"Expected '{self._entity_healthy_state}', got '{state}'",
            }
        except Exception as exc:
            self.log(
                f"Entity state check failed for {self._entity_id}: {exc!r}",
                level="ERROR",
            )
            return {
                "name": self._entity_check_name,
                "status": "critical",
                "detail": f"Error: {exc}",
            }

    async def _check_radio_ping(self) -> Dict[str, str]:
        """Ping the radio/coordinator host."""
        try:
            result = await ping_check(self._radio_host)
            return {
                "name": self._radio_check_name,
                "status": result["status"],
                "detail": result["detail"],
            }
        except Exception as exc:
            self.log(
                f"Radio ping check failed for {self._radio_host}: {exc!r}",
                level="ERROR",
            )
            return {
                "name": self._radio_check_name,
                "status": "critical",
                "detail": f"Error: {exc}",
            }

    async def _check_web_ui(self) -> Dict[str, str]:
        """HTTP GET the web UI URL."""
        try:
            result = await http_check(self._web_ui_url)
            return {
                "name": self._web_ui_check_name,
                "status": result["status"],
                "detail": result["detail"],
            }
        except Exception as exc:
            self.log(
                f"Web UI check failed: {redact_url(exc, self._web_ui_url)}",
                level="ERROR",
            )
            return {
                "name": self._web_ui_check_name,
                "status": "critical",
                "detail": f"Error: {redact_url(exc, self._web_ui_url)}",
            }
