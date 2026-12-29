"""App Start Checker — tells which apps have not finished starting, or gave up.

An app that needs a file from ``/media`` waits for it with ``providers.late_start.LateStart`` and then
starts by itself. Until then it does nothing, and only its own log says so. This checker reads the list
that ``LateStart`` keeps in memory, and asks AppDaemon which of these apps were stopped. It makes no file
call, so it runs while ``/media`` hangs, and it repairs nothing.

Communication with the controller is event-only (never ``get_app``).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict

# Add appdaemon root for providers
_appdaemon_root = str(Path(__file__).resolve().parents[4])
if _appdaemon_root not in sys.path:
    sys.path.insert(0, _appdaemon_root)

import hassapi as hass

from providers.late_start import not_started

START_CHECK = "Apps Started"


class AppStartChecker(hass.Hass):
    """Warns about apps that take too long to start; critical for one that gave up."""

    def initialize(self) -> None:
        args = self.args or {}
        self._checker_id: str = args.get("checker_id", "app_start")
        self._checker_name: str = args.get("checker_name", "App Start")
        self._check_interval_s: int = int(args.get("check_interval_s", 60))
        self._warn_after_s: int = int(args.get("warn_after_s", 600))

        self._register()
        self.listen_event(self._on_controller_ready, "health_check_controller_ready")
        self.listen_event(self._on_recheck, "health_check_recheck")
        self.run_every(self._check, "now+5", self._check_interval_s)

    def _register(self) -> None:
        self._tell("register_checker", checker_name=self._checker_name, check_names=[START_CHECK])

    def _on_controller_ready(self, event_name: str, data: dict, kwargs: Any) -> None:
        self._register()
        self._check()

    def _on_recheck(self, event_name: str, data: dict, kwargs: Any) -> None:
        self._check()

    def _check(self, kwargs: Any = None) -> None:
        self._tell("report_status", results=[self._result()])

    def _result(self) -> Dict[str, str]:
        apps = {name: told for name, told in not_started().items() if not self._is_stopped(name)}
        failed = sorted(name for name, (_, gave_up) in apps.items() if gave_up)
        long = {name: s for name, (s, gave_up) in apps.items() if not gave_up and s >= self._warn_after_s}
        details = [] if apps else ["No app waits for its files"]
        if failed:
            details.append(f"Did not start, the AppDaemon log says why: {', '.join(failed)}")
        if long:
            details.append(
                f"Not finished starting for {max(long.values()) / 60:.0f} min; mostly the network folder /media does "
                f"not answer, and they go on by themselves when it does: {', '.join(sorted(long))}"
            )
        if apps and not details:
            details.append(f"Not finished starting, less than {self._warn_after_s / 60:.0f} min so far: {len(apps)} app(s)")
        return {
            "name": START_CHECK,
            "status": "critical" if failed else "warning" if long else "ok",
            "detail": ". ".join(details),
        }

    def _is_stopped(self, name: str) -> bool:
        """Whether a person stopped the app. AppDaemon also stops every app before it starts them all again."""
        return self.get_state(f"app.{name}", namespace="admin") == "terminated"

    def _tell(self, command: str, **payload: Any) -> None:
        self.fire_event(
            "health_check_command", command=command, payload=json.dumps({"checker_id": self._checker_id, **payload})
        )
