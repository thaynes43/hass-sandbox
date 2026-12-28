"""Proxmox Host Checker: notices a Proxmox server that hangs, and cuts its power once.

A server can be half dead: it still answers a ping and draws power, but it has left the Proxmox
cluster and holds up everybody who waits for its disks. On 25 Dec 2026 that went on for ten hours.
Only Proxmox itself says it reliably, and Prometheus collects what Proxmox says (``pve_up``).

The repair takes the power from a real server that holds copies of our data. So:

* Wrong, old or missing data never cuts the power (``rules.py`` decides, ``_why_not`` applies it).
  Everything is read again right before the cut, from Prometheus and from Home Assistant themselves
  and not from AppDaemon's copy.
* The outlet must never stay off. Before the power goes, three things are in place: a note in Home
  Assistant that a cycle is running (``repair_record.py``), so that a restarted AppDaemon switches the
  outlet on first of all, a script in Home Assistant that switches it on after five minutes even
  if AppDaemon never comes back, and an automation that starts that script again when a restart of
  Home Assistant has ended it. After the cut this app tries until the outlet reports on. An "on"
  from before the cut proves nothing: then it goes on, and the script stays.
* One attempt per outage. The note says "armed" until the moment before the "off" goes out, so a
  run that is stopped before that is known to have switched nothing, and its attempt does not count.

It uses no file at all, so it works while the shared storage hangs. Everything runs on the event loop
and only ever awaits. The README describes the rules for people.
"""

from __future__ import annotations

import asyncio
import datetime
import json
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_health_checks_root = str(Path(__file__).resolve().parents[2])
if _health_checks_root not in sys.path:
    sys.path.insert(0, _health_checks_root)

_appdaemon_root = str(Path(__file__).resolve().parents[4])
if _appdaemon_root not in sys.path:
    sys.path.insert(0, _appdaemon_root)

import hassapi as hass

from health_checks.checker_apps.proxmox_host_checker.repair_record import (
    ARMED,
    CUT,
    FAILED,
    MAX_LENGTH,
    UNSEEN,
    WAIT,
    RepairRecord,
)
from health_checks.checker_apps.proxmox_host_checker.rules import (
    OFFLINE,
    ONLINE,
    UNKNOWN,
    NodeStatus,
    ceph_hold,
    limit_hold,
    node_status,
    other_nodes_hold,
    span,
)
from providers.ha_provisioner import HaAdminClient, HaDirectClient, HaDirectError, HAProvisioner
from providers.prometheus import PrometheusQueryClient, PrometheusQueryError, Series
from providers.secrets import error_text, optional_health_url
from shared.auto_repair_config import REPAIR_IDLE, REPAIR_PENDING, REPAIR_SUCCESS, AutoRepairConfigMixin
from shared.switch_power_cycle import (
    MISSING_ENTITY_NOTE,
    UNAVAILABLE_ENTITY_NOTE,
    switch_not_on_detail,
    turn_on_and_confirm,
    with_note,
)

REPAIR_IN_PROGRESS = "in_progress"
REPAIR_FAILED = "failed"

CHECK_NAME = "Proxmox status"

#: How long after the "on" an "off" is still our own one that Home Assistant did too late. An outlet
#: that goes off later than that was switched off by a person.
LATE_OFF_S = 180

#: Between two tries to get the outlet on. Each of them already takes two minutes.
TRY_AGAIN_S = 20

#: When Home Assistant has lost the outlet, only a reload of the integration brings it back.
RELOADS = 3
RELOAD_EVERY_S = 600

#: When Home Assistant switches the outlet on by itself, and how often at least. More than once,
#: because its "on" may be an old one and a call can get lost.
SAFETY_DELAY_MIN = 5
SAFETY_TIMES = 5

#: For the helpers that have no time limit of their own.
HA_LIMIT_S = 30

#: For a call over AppDaemon's connection. Stopping AppDaemon waits for it.
SECOND_WAY_LIMIT_S = 8

UNSEEN_NOTE = "Home Assistant never saw the outlet change, so it may be off: check it"

#: An outlet that is off may be a person's, and then it stays off. It may also be ours: after a crash
#: Home Assistant comes back with the helpers as it saved them, every 15 minutes, so the record of a
#: power cycle can be lost. Nothing else that is safe to use knows (README, "What is left").
OUTLET_OFF = "the outlet is off, switched off by hand or left off by an interrupted power cycle: check it"

#: Home Assistant that starts again within this time after the record began to say that the outlet
#: may be off because of us switches it on by itself. Later than that a person may be at work.
RESTART_NET_S = 30 * 60


@dataclass
class _View:
    """What is true right now, for one decision."""

    host: NodeStatus
    #: Reasons against a power cycle that bind everybody.
    holds: List[str] = field(default_factory=list)
    #: Reasons that bind the automatic repair only.
    auto_holds: List[str] = field(default_factory=list)
    #: The waiting time does not begin before this (unix time).
    not_before: float = 0


class _Outlet:
    """The outlet, in the shape ``shared/switch_power_cycle.py`` expects of an app.

    States come from Home Assistant itself. A call that does not get through goes a second way, over
    AppDaemon's own connection.
    """

    def __init__(self, app: "ProxmoxHostChecker", ha: HaDirectClient, entity_id: str) -> None:
        self._app = app
        self._ha = ha
        self._entity_id = entity_id
        self._running: set = set()

    def log(self, message: str, level: str = "INFO") -> None:
        self._app.log(message, level=level)

    async def get_state(self, entity_id: str, attribute: Optional[str] = None) -> Optional[dict]:
        return await self._ha.get_state(entity_id)

    def call_service(self, service: str, entity_id: str) -> None:
        assert service == "switch/turn_on", "switching off has its own, single place"
        call = asyncio.get_running_loop().create_task(self.turn_on())
        self._running.add(call)
        call.add_done_callback(self._running.discard)

    async def turn_on(self) -> None:
        try:
            await self._ha.call_service("switch/turn_on", entity_id=self._entity_id)
            return
        except HaDirectError as exc:
            self.log(f"Home Assistant did not take turn_on for {self._entity_id}: {exc}", level="WARNING")
        try:
            await asyncio.wait_for(
                self._app.call_service("switch/turn_on", entity_id=self._entity_id), SECOND_WAY_LIMIT_S
            )
        except Exception as exc:
            self.log(f"Nor over AppDaemon's connection: {error_text(exc)}", level="WARNING")

    async def turn_off(self) -> None:
        await self._ha.call_service("switch/turn_off", entity_id=self._entity_id)


class ProxmoxHostChecker(AutoRepairConfigMixin, hass.Hass):
    """Watches one Proxmox host and power cycles its outlet, by strict rules."""

    # A normal restart of the server has to fit into the waiting time.
    DELAY_MIN_MIN = 10
    DELAY_MIN_MAX = 120
    DELAY_STEP = 5
    DELAY_MIN_DEFAULT = 15
    AUTO_REPAIR_ENABLED_DEFAULT = True

    # ------------------------------------------------------------------
    # Start and stop
    # ------------------------------------------------------------------

    def initialize(self) -> None:
        args = self.args or {}
        self._checker_id: str = str(args.get("checker_id") or "proxmox_host")
        self._checker_name: str = str(args.get("checker_name") or self._checker_id)
        self._node: str = str(args.get("node") or "")
        self._other_nodes: Tuple[str, ...] = tuple(args.get("other_nodes") or ())
        self._ceph_cluster: str = str(args.get("ceph_cluster") or "")
        self._own_osds: Tuple[str, ...] = tuple(args.get("ceph_osds_on_node") or ())
        self._switch: str = str(args.get("repair_switch") or "")
        self._off_s: int = int(args.get("repair_off_duration_s", 30))
        self._recovery_s: int = int(args.get("repair_recovery_wait_s", 900))
        self._min_interval_s: int = int(args.get("repair_min_interval_s", 6 * 3600))
        self._max_per_24h: int = int(args.get("repair_max_per_24h", 2))
        self._check_interval_s: int = int(args.get("check_interval_s", 60))
        self._alerting: Dict[str, Any] = dict(args.get("alerting") or {})
        self._init_auto_repair_config(args)

        # A rule that cannot be checked is not a rule that is met: without all of these, no repair.
        needed = ("node", "other_nodes", "ceph_cluster", "ceph_osds_on_node", "repair_switch")
        self._missing: str = ", ".join(key for key in needed if not args.get(key))
        if self._missing:
            self.log(f"Not configured: {self._missing}. There will be no repair.", level="ERROR")

        self._prometheus: Optional[PrometheusQueryClient] = None
        self._ha: Optional[HaDirectClient] = None
        self._outlet: Optional[_Outlet] = None

        #: The truth while this app runs. Home Assistant holds the copy that survives a restart.
        self._record: Optional[RepairRecord] = None
        self._record_is_new = False  # the helper has just been made, so there is nothing to lose
        self._record_is_broken = False  # Home Assistant answered, and it is not a record
        self._provisioned = False
        self._safety_may_run = True  # the script, perhaps from before a restart

        #: One decision at a time: a round of checks, or a press.
        self._turn = asyncio.Lock()
        self._cutting = False  # the task that cuts the power and brings it back is running
        self._power_may_be_off = False  # by us, and nothing has shown yet that it is on again
        self._stopping = False

        self._repair_status: str = REPAIR_IDLE
        self._repair_detail: str = ""
        self._auto_repair_deadline: Optional[datetime.datetime] = None
        self._pending_repair_events: List[Dict[str, Any]] = []
        self._host_state = ""
        self._offline_since: Optional[float] = None

        self.log(
            f"ProxmoxHostChecker initialising: id={self._checker_id}, node={self._node}, "
            f"outlet={self._switch}, interval={self._check_interval_s}s",
            level="INFO",
        )
        self.run_in(self._on_startup, 0)

    def _on_startup(self, kwargs: Any) -> None:
        self.create_task(self._async_startup())

    async def _async_startup(self) -> None:
        self._connect()
        # Before anything else: did the last run leave the outlet off?
        await self._keep_record()
        await self._settle_an_armed_cycle()
        self._finish_an_open_cycle()

        await self._provision_auto_repair()
        await self._refresh_auto_repair_config()
        self._register()
        self.listen_event(self._on_controller_ready, "health_check_controller_ready")
        self.listen_event(self._on_recheck, "health_check_recheck")
        self.listen_event(self._on_repair_command, f"health_check_repair_{self._checker_id}")
        self.run_in(self._first_check, 5)
        self.log(f"ProxmoxHostChecker '{self._checker_name}' started", level="INFO")

    def _connect(self) -> None:
        url = optional_health_url(self.args or {}, "prometheus_url", self.log)
        if url:
            self._prometheus = PrometheusQueryClient(url)
        ha_url = optional_health_url(self.args or {}, "ha_url", self.log)
        token_env = (self.args or {}).get("ha_token_env")
        try:
            if ha_url and token_env:
                self._ha = HaDirectClient(ha_url, token_env)
                self._provisioner = HAProvisioner(ha_url=ha_url, ha_token_env=token_env)
                self._admin = HaAdminClient(ha_url, token_env)
        except ValueError as exc:
            self._ha = None
            self.log(f"{exc}", level="ERROR")
        if self._ha is None:
            self._missing = self._missing or "ha_url, ha_token_env"
            self.log("No access to Home Assistant. There will be no repair.", level="ERROR")
        else:
            self._outlet = _Outlet(self, self._ha, self._switch)

    async def terminate(self) -> None:
        """AppDaemon stops this app. If that is in the middle of a cycle, the power comes back now."""
        self._stopping = True
        if self._power_may_be_off and self._outlet:
            self.log(f"Stopping during a power cycle: turning on {self._switch}", level="WARNING")
            await self._outlet.turn_on()

    # ------------------------------------------------------------------
    # What this app needs in Home Assistant
    # ------------------------------------------------------------------

    @property
    def _record_entity(self) -> str:
        return f"input_text.{self._checker_id}_health_repair_record"

    @property
    def _safety_entity(self) -> str:
        return f"script.{self._checker_id}_health_power_back_on"

    @property
    def _restart_net_entity(self) -> str:
        """Home Assistant names an automation after its alias: ``_restart_net`` keeps the two alike."""
        return f"automation.{self._checker_id}_health_power_back_on_after_restart"

    async def _provision_auto_repair(self) -> None:
        """Once per start, like the other checkers: a deleted switch must not come back by itself."""
        if self._ha is None:
            return
        try:
            await asyncio.wait_for(self._provision_auto_repair_helpers(self._provisioner), HA_LIMIT_S)
        except Exception as exc:
            self.log(f"Could not look for the auto-repair helpers: {error_text(exc)}", level="WARNING")

    async def _provision(self) -> None:
        """The record and the safety script. Tried again in every round until both are there."""
        try:
            created = await asyncio.wait_for(
                self._provisioner.ensure_helper(
                    "input_text", f"{self._checker_id} Health Repair Record", min=0, max=MAX_LENGTH
                ),
                HA_LIMIT_S,
            )
            if created:
                self._record_is_new = True
                self.log(f"Provisioned {self._record_entity}", level="INFO")
            if self._switch:
                await asyncio.wait_for(
                    self._provisioner.ensure_script(self._safety_entity.removeprefix("script."), self._safety_script()),
                    HA_LIMIT_S,
                )
                await asyncio.wait_for(
                    self._provisioner.ensure_automation(
                        self._restart_net_entity.removeprefix("automation."), self._restart_net()
                    ),
                    HA_LIMIT_S,
                )
            self._provisioned = True
        except Exception as exc:
            self.log(f"Could not prepare the repair in Home Assistant: {error_text(exc)}", level="WARNING")

    def _safety_script(self) -> Dict[str, Any]:
        """It has to go on whatever happens. In a script of Home Assistant an error of a call is the
        end, unless ``continue_on_error`` is set, and so is a state condition about a missing entity.
        """
        return {
            "alias": f"{self._checker_name} power back on",
            "description": (
                f"Safety net of the health check for {self._node}. It starts right before the health check cuts "
                f"the power and is stopped when the power is back. If AppDaemon dies in between, it turns "
                f"{self._switch} on. Do not start it by hand."
            ),
            "mode": "restart",
            "sequence": [
                {"delay": {"minutes": SAFETY_DELAY_MIN}},
                {
                    "repeat": {
                        "until": [
                            {
                                "condition": "template",
                                "value_template": (
                                    f"{{{{ repeat.index >= {SAFETY_TIMES} and is_state('{self._switch}', 'on') }}}}"
                                ),
                            }
                        ],
                        "sequence": [
                            {
                                "action": "switch.turn_on",
                                "target": {"entity_id": self._switch},
                                "continue_on_error": True,
                            },
                            {"delay": {"seconds": 30}},
                        ],
                    }
                },
            ],
        }

    def _restart_net(self) -> Dict[str, Any]:
        """A restart of Home Assistant ends a running script. This starts the script again.

        Only while the record says that the power may be off because of us (``armed``, ``cut``,
        ``unseen``), and only if it has said so for less than ``RESTART_NET_S``: an outlet that is off
        after that may be a person's. Home Assistant may start it before its helpers are
        back, so it waits for the record. A record that is not one switches nothing.
        """
        record = self._record_entity
        phases = [ARMED, CUT, UNSEEN]
        return {
            "alias": f"{self._checker_id} health power back on after restart",
            "description": (
                f"Safety net of the health check for {self._node}. When Home Assistant starts while a power "
                f"cycle may have left {self._switch} off, it starts {self._safety_entity} again. "
                "Do not change or disable it."
            ),
            "mode": "single",
            "triggers": [{"trigger": "homeassistant", "event": "start"}],
            "actions": [
                {
                    "wait_template": f"{{{{ states('{record}') not in ['unknown', 'unavailable'] }}}}",
                    "timeout": {"minutes": 10},
                    "continue_on_timeout": False,
                },
                {
                    "condition": "template",
                    "value_template": (
                        f"{{% set text = states('{record}') %}}"
                        "{% set kept = text | from_json if text.startswith('{') else {} %}"
                        f"{{{{ kept.get('p') in {phases} and as_timestamp(now()) - kept.get('t', 0) < {RESTART_NET_S} }}}}"
                    ),
                },
                {"action": "script.turn_on", "target": {"entity_id": self._safety_entity}},
            ],
        }

    async def _start_safety(self) -> bool:
        self._safety_may_run = True
        try:
            await self._ha.call_service("script/turn_on", entity_id=self._safety_entity)
            state = await self._ha.get_state(self._safety_entity)
        except HaDirectError as exc:
            self.log(f"Could not start {self._safety_entity}: {exc}", level="WARNING")
            return False
        if state is None:
            self._provisioned = False
        return state is not None and state["state"] == "on"

    async def _keep_safety_running(self) -> None:
        """A restart of Home Assistant ends the script. Starting it again would only put it off."""
        state, _ = await self._read(self._safety_entity)
        if state != "on":
            await self._start_safety()

    async def _stop_safety(self) -> None:
        """Best effort: every round tries again, and an extra "on" for an outlet that is on is harmless."""
        try:
            state = await self._ha.get_state(self._safety_entity)
            if state is not None and state["state"] == "on":
                await self._ha.call_service("script/turn_off", entity_id=self._safety_entity)
            self._safety_may_run = False
        except HaDirectError as exc:
            self.log(f"Could not stop {self._safety_entity}: {exc}", level="WARNING")

    # ------------------------------------------------------------------
    # The kept record
    # ------------------------------------------------------------------

    async def _keep_record(self) -> None:
        """Read the record after a start; later put it back when Home Assistant has lost it."""
        if self._ha is None:
            return
        if not self._provisioned:
            await self._provision()
        try:
            state = await self._ha.get_state(self._record_entity)
        except HaDirectError as exc:
            self.log(f"Could not read {self._record_entity}: {exc}", level="WARNING")
            return
        if state is None:
            self._provisioned = False
            return
        text = state["state"]
        if self._record is not None:
            if text != self._record.encode():
                self.log(f"{self._record_entity} is not what was written: writing it again", level="WARNING")
                # An old record after a crash may have started the script again (``_restart_net``).
                self._safety_may_run = True
                await self._write_record()
            return
        self._record = RepairRecord.decode(text)
        # While Home Assistant starts, "unavailable" says nothing about what is in it.
        self._record_is_broken = self._record is None and text != "unavailable"
        if self._record_is_broken and not self._record_is_new:
            self.log(f"{self._record_entity} holds no record", level="WARNING")

    async def _begin_a_record(self) -> None:
        """Only while the host is online. A lost one may have said anything, so it counts as used up."""
        if self._record is not None or not self._record_is_broken:
            return
        now = int(self._now())
        self._record = RepairRecord() if self._record_is_new else RepairRecord(attempts=(now, now))
        await self._write_record()

    async def _write_record(self) -> bool:
        """Write it and read it back. Home Assistant also says yes to a write that reached nothing."""
        text = self._record.encode()
        try:
            await self._ha.call_service("input_text/set_value", entity_id=self._record_entity, value=text)
            state = await self._ha.get_state(self._record_entity)
        except HaDirectError as exc:
            self.log(f"Could not write {self._record_entity}: {exc}", level="WARNING")
            return False
        return state is not None and state["state"] == text

    # ------------------------------------------------------------------
    # Events and timers (coroutines, so that all of this runs on the event loop)
    # ------------------------------------------------------------------

    async def _on_controller_ready(self, event_name: str, data: dict, kwargs: Any) -> None:
        self._register()

    async def _on_recheck(self, event_name: str, data: dict, kwargs: Any) -> None:
        await self._run_checks()

    async def _first_check(self, kwargs: Any) -> None:
        self.run_every(self._check_tick, f"now+{self._check_interval_s}", self._check_interval_s)
        await self._run_checks()

    async def _check_tick(self, kwargs: Any) -> None:
        await self._run_checks()

    async def _on_repair_command(self, event_name: str, data: dict, kwargs: Any) -> None:
        action = data.get("action", "")
        async with self._turn:
            if action == "start_repair":
                await self._repair_pressed()
            elif action == "cancel_repair":
                await self._cancel_repair()
            elif action == "update_repair_config":
                await self._update_repair_config(data)
            else:
                self.log(f"Unknown repair action {action!r}", level="WARNING")

    async def _repair_pressed(self) -> None:
        if self._cutting or (self._record and self._record.phase in (ARMED, CUT, UNSEEN, WAIT)):
            self.log("Repair requested, but one is running already", level="WARNING")
            return
        self.log("Repair requested by a person", level="INFO")
        reason = self._why_not(await self._look_around(), by_hand=True)
        if reason:
            self._set(REPAIR_FAILED, f"No power cycle: {reason}")
        else:
            self._start_power_cycle(by_hand=True)
        self._report_repair_status_only()

    async def _cancel_repair(self) -> None:
        if self._repair_status != REPAIR_PENDING or self._record is None:
            self.log(f"Nothing to cancel, the repair is {self._repair_status}", level="WARNING")
            return
        self._record = self._record.cancel(self._now())
        _, delay_min = self._read_auto_repair_config()
        self._set(REPAIR_IDLE, f"Cancelled by a person: another {delay_min} min of waiting begin now")
        await self._write_record()
        self._report_repair_status_only()

    # ------------------------------------------------------------------
    # One round of checks
    # ------------------------------------------------------------------

    async def _run_checks(self) -> None:
        if self._turn.locked():
            return  # The round before still waits for an answer.
        async with self._turn:
            await self._refresh_auto_repair_config()
            host = NodeStatus(UNKNOWN, detail="error in the health check, see the AppDaemon log")
            try:
                if not self._cutting:
                    await self._keep_record()
                    await self._settle_an_armed_cycle()
                if self._cutting or self._finish_an_open_cycle():
                    host, _ = await self._look_at_the_host()
                else:
                    view = await self._look_around()
                    host = view.host
                    await self._decide(view)
                    # Without the record nobody knows whether the script is still needed.
                    if self._safety_may_run and self._record and not self._cutting and not self._power_may_be_off:
                        await self._stop_safety()
            except Exception as exc:
                self.log(f"Error in a round of checks: {exc!r}", level="ERROR")
            self._remember(host)
            self._report([self._result(host)])

    async def _look_at_the_host(self) -> Tuple[NodeStatus, List[Series]]:
        if self._prometheus is None:
            return NodeStatus(UNKNOWN, detail="Prometheus is not configured"), []
        _, delay_min = self._read_auto_repair_config()
        try:
            series = await self._prometheus.recent_samples('pve_up{id=~"node/.+"}', (delay_min + 10) * 60)
        except PrometheusQueryError as exc:
            return NodeStatus(UNKNOWN, detail=f"no data from Prometheus: {exc}"), []
        return node_status(series, self._node, self._now()), series

    async def _look_around(self) -> _View:
        """Read everything a decision depends on. Nothing in it is older than this call."""
        host, nodes = await self._look_at_the_host()
        view = _View(host)
        if host.state != OFFLINE:
            return view
        if self._missing:
            view.holds.append(f"not configured: {self._missing}")
            return view

        outlet, changed = await self._read(self._switch)
        if outlet == "off":
            view.holds.append(OUTLET_OFF)
        elif outlet != "on":
            view.holds.append("the outlet cannot be read in Home Assistant")
        view.not_before = max(view.not_before, changed)

        net, _ = await self._read(self._restart_net_entity)
        if net != "on":
            view.holds.append("the safety automation in Home Assistant is missing or off")
            if not net:
                self._provisioned = False  # a deleted one is made again

        view.holds += other_nodes_hold(nodes, self._node, self._other_nodes, self._now())
        try:
            ceph = await self._prometheus.recent_samples(
                '{__name__=~"ceph_health_status|ceph_osd_up|ceph_osd_in",'
                f'storage_cluster="{self._ceph_cluster}"}}',
                300,
            )
            view.holds += ceph_hold(ceph, self._own_osds, self._now())
        except PrometheusQueryError as exc:
            view.holds.append(f"no data about Ceph from Prometheus: {exc}")

        toggle, changed = await self._read(self._auto_repair_toggle_entity())
        if toggle == "off":
            view.auto_holds.append("auto-repair is off")
        elif toggle != "on":
            view.auto_holds.append("the auto-repair switch cannot be read in Home Assistant")
        view.not_before = max(view.not_before, changed)
        return view

    async def _read(self, entity_id: str) -> Tuple[str, float]:
        """``(state, unix time of its last change)``; an empty state when there is none to be had."""
        try:
            state = await self._ha.get_state(entity_id)
            if state is None:
                return "", 0
            changed = datetime.datetime.fromisoformat(str(state["last_changed"]))
            if changed.tzinfo is None:
                changed = changed.replace(tzinfo=datetime.timezone.utc)
            return str(state["state"]), changed.timestamp()
        except (HaDirectError, KeyError, ValueError) as exc:
            self.log(f"Could not read {entity_id}: {exc!r}", level="WARNING")
            return "", 0

    def _why_not(self, view: _View, by_hand: bool, before: Optional[RepairRecord] = None) -> str:
        """The reasons against a power cycle at this moment, or an empty text.

        *before* is the record without the attempt that is just being prepared.
        """
        host, record = view.host, before or self._record
        if host.state == ONLINE:
            return f"{self._node} is online"
        if host.state != OFFLINE:
            return host.detail
        if by_hand:
            if host.samples < 2:
                return f"{self._node} has been offline for less than two readings"
            return "; ".join(view.holds)
        reasons = view.auto_holds + view.holds
        if record is None:
            reasons.append("the record of earlier power cycles cannot be read")
        elif limit := limit_hold(record.attempts, self._now(), self._min_interval_s, self._max_per_24h):
            reasons.append(limit)
        return "; ".join(reasons)

    def _due(self, view: _View, record: RepairRecord) -> float:
        """When the waiting time is over (unix time).

        It counts from the last thing that happened: the outage itself, somebody switching the outlet
        or auto-repair on (then the server may be starting right now), or a cancel. The other checkers
        count from the outage alone, but there a needless power cycle does no harm.
        """
        _, delay_min = self._read_auto_repair_config()
        return max(view.host.since, view.not_before, record.cancelled) + delay_min * 60

    # ------------------------------------------------------------------
    # The decision
    # ------------------------------------------------------------------

    async def _decide(self, view: _View) -> None:
        host = view.host
        if self._record and self._record.phase in (UNSEEN, WAIT):
            await self._watch_the_recovery(host)
        elif host.state == ONLINE:
            await self._begin_a_record()
            if self._record and self._record.phase:
                self._record = self._record.over()
                await self._write_record()
            self._set(REPAIR_IDLE, "")
        elif self._record and self._record.phase == FAILED:
            if self._repair_status != REPAIR_FAILED:
                at = self._clock(self._record.attempts[-1]) if self._record.attempts else "?"
                self._set(REPAIR_FAILED, f"The power cycle at {at} did not help, there is no second one")
        elif host.state != OFFLINE:
            self._set(REPAIR_IDLE, "No power cycle without data")
        elif reason := self._why_not(view, by_hand=False):
            # Not "pending": the page must not wait for a repair that does not come.
            self._set(REPAIR_IDLE, f"No power cycle: {reason}")
        elif (due := self._due(view, self._record)) > self._now():
            self._set(REPAIR_PENDING, f"Power cycle at {self._clock(due)} if {self._node} stays offline", due)
        else:
            self._start_power_cycle(by_hand=False)

    async def _watch_the_recovery(self, host: NodeStatus) -> None:
        """The power is back. Has the server come up?"""
        outlet, changed = await self._read(self._switch)
        if self._record.phase == UNSEEN and outlet == "on" and changed >= max(self._record.attempts, default=0):
            self._record = self._record.seen_on()
            await self._write_record()
        record, now = self._record, self._now()
        waited = now - record.at
        self._power_may_be_off = record.phase == UNSEEN
        if outlet == "off" and (record.phase == UNSEEN or changed < record.at + LATE_OFF_S):
            self.log(f"{self._switch} went off again right after the power cycle", level="WARNING")
            self._record = RepairRecord(record.attempts, CUT, int(now), record.cancelled)
            await self._write_record()
            self._finish_an_open_cycle()
            return
        if host.state == ONLINE and host.newest > record.at:
            self._record = record.over()
            self._pending_repair_events.append({"result": "success", "duration_s": int(waited)})
            self._set(REPAIR_SUCCESS, f"{self._node} is back {span(waited)} after the power cycle")
        elif outlet == "off":
            self._record = record.failed(now)
            self._pending_repair_events.append({"result": "failed", "duration_s": int(waited)})
            self._set(REPAIR_FAILED, "The outlet was switched off by hand after the power cycle")
        elif waited >= self._recovery_s:
            self._record = record.failed(now)
            self._pending_repair_events.append({"result": "failed", "duration_s": int(waited)})
            note = UNSEEN_NOTE if record.phase == UNSEEN else ""
            self._set(
                REPAIR_FAILED,
                with_note(f"{self._node} is not online {span(self._recovery_s)} after the power cycle", note),
            )
        else:
            if record.phase == UNSEEN:
                self.log(f"Nothing shows that {self._switch} is on again: turning it on once more", level="WARNING")
                self._outlet.call_service("switch/turn_on", entity_id=self._switch)
            self._waiting_for_the_host(waited)
            return
        # It is decided. From here on the outlet belongs to people again.
        self._power_may_be_off = False
        await self._write_record()

    def _waiting_for_the_host(self, waited: float) -> None:
        done = "The power is back"
        if self._record.phase == UNSEEN:
            done = "Switched on, but Home Assistant has not seen the outlet change. Trying again"
        self._set(
            REPAIR_IN_PROGRESS,
            f"{done}, waiting for {self._node} ({int(waited // 60)} of {span(self._recovery_s)})",
        )

    # ------------------------------------------------------------------
    # The power cycle
    # ------------------------------------------------------------------

    def _start_power_cycle(self, by_hand: bool) -> None:
        self._cutting = True
        self._set(REPAIR_IN_PROGRESS, "Last look before the power cycle")
        self.create_task(self._power_cycle(by_hand))

    async def _power_cycle(self, by_hand: bool) -> None:
        """The only place where the outlet is switched off."""
        try:
            now = int(self._now())
            # Without a readable record only a person gets here. What it said is lost: used up.
            before = self._record or RepairRecord(attempts=(now, now))
            try:
                reason = await self._prepare(before, by_hand)
            except Exception as exc:
                self.log(f"Error before the power cycle: {exc!r}", level="ERROR")
                reason = "error in the health check, see the AppDaemon log"
            if self._stopping:
                reason = "AppDaemon is stopping"
            # No await between this and the cut, or terminate() could come in between.
            if reason:
                self._record = before
                self._set(REPAIR_FAILED if by_hand else REPAIR_IDLE, f"No power cycle: {reason}")
                await self._write_record()
                await self._stop_safety()
                self._report_repair_status_only()
                return

            self._power_may_be_off = True
            try:
                self.log(f"Turning off {self._switch}: {self._node} is offline", level="WARNING")
                self._set(REPAIR_IN_PROGRESS, f"Power is off for {self._off_s} s")
                await self._outlet.turn_off()
                self._report_repair_status_only()
            except Exception as exc:
                # Perhaps only the answer was lost. From here on the outlet counts as off.
                self.log(f"Turning off {self._switch}: {exc!r}", level="WARNING")
            await asyncio.sleep(self._off_s)
            await self._power_back_on()
        finally:
            self._cutting = False

    async def _prepare(self, before: RepairRecord, by_hand: bool) -> str:
        """Write it down, start the safety script, look at everything once more, and write down that the
        "off" goes out now. A reason ends it."""
        self._record = before.begin(self._now())
        if not await self._write_record():
            return "the record of it cannot be written to Home Assistant"
        if not await self._start_safety():
            return "the safety script in Home Assistant does not start"
        view = await self._look_around()
        if reason := self._why_not(view, by_hand, before):
            return reason
        if not by_hand and self._due(view, before) > self._now():
            return "something has changed, the waiting time begins again"
        if self._stopping:
            return "AppDaemon is stopping"
        # Until this is written a run that is stopped has switched nothing, and the next one knows it.
        self._record = self._record.cut(self._now())
        if not await self._write_record():
            return "the record of it cannot be written to Home Assistant"
        return ""

    async def _settle_an_armed_cycle(self) -> None:
        """The last run wrote its attempt down and was stopped before its "off".

        The "off" goes out only after the record says "cut", so it never went out. An outlet that reads
        on has had its power all along: the attempt was none, and the outage starts over by the normal
        rules. Anything else is not sure, perhaps a record that Home Assistant brought back old: then
        the outlet is switched on, and the attempt counts.
        """
        if self._cutting or self._outlet is None or not self._record or self._record.phase != ARMED:
            return
        outlet, _ = await self._read(self._switch)
        if outlet == "on":
            self.log("The last run was stopped before it switched anything: its attempt does not count", level="WARNING")
            self._record = self._record.release()
        else:
            self.log(
                f"The last run was stopped before its off, and {self._switch} reads {outlet or 'nothing'}. "
                "Not sure: turning it on",
                level="WARNING",
            )
            self._record = self._record.cut(self._now())
        await self._write_record()

    def _finish_an_open_cycle(self) -> bool:
        """The record says that the outlet may be off, and nobody is at it: AppDaemon was restarted."""
        if self._cutting or self._outlet is None or not self._record or self._record.phase != CUT:
            return False
        self.log(f"A power cycle of {self._switch} was not finished: turning it on", level="WARNING")
        self._cutting = self._power_may_be_off = True
        self._set(REPAIR_IN_PROGRESS, "Turning the power back on")
        self.create_task(self._finish())
        return True

    async def _finish(self) -> None:
        try:
            self._outlet.call_service("switch/turn_on", entity_id=self._switch)  # first of all
            await self._keep_safety_running()
            await self._power_back_on()
        finally:
            self._cutting = False

    async def _power_back_on(self) -> None:
        """Turn the outlet on and make sure. It ends when the outlet is on, and not before."""
        cut_at = datetime.datetime.fromtimestamp(self._record.at, datetime.timezone.utc)
        tries = reloads = 0
        reloaded_at = 0.0
        while True:
            note = ""
            try:
                result = await turn_on_and_confirm(self._outlet, self._switch, cut_at, if_not_on="trying again")
                if result.switch_on:
                    break
                note = result.note
            except Exception as exc:
                self.log(f"Error while turning on {self._switch}: {exc!r}", level="ERROR")
                note = "error in the health check, see the AppDaemon log"
            tries += 1
            # "failed" lets the page out at once. The tries go on.
            self._set(REPAIR_FAILED, f"{switch_not_on_detail(self._switch, note)}. Still trying")
            self._report_repair_status_only()
            await self._keep_safety_running()
            lost = note in (MISSING_ENTITY_NOTE, UNAVAILABLE_ENTITY_NOTE)
            if lost and tries > 1 and reloads < RELOADS and self._now() - reloaded_at > RELOAD_EVERY_S:
                reloads, reloaded_at = reloads + 1, self._now()
                await self._reload_the_integration()
            await asyncio.sleep(TRY_AGAIN_S)

        # With a note Home Assistant shows an "on" from before the cut. The rounds go on with it.
        self._power_may_be_off = bool(result.note)
        self._record = self._record.powered(self._now(), seen=not result.note)
        self._waiting_for_the_host(0)
        await self._write_record()
        if not self._power_may_be_off:
            await self._stop_safety()
        self._report_repair_status_only()

    async def _reload_the_integration(self) -> None:
        """Home Assistant has lost the outlet, which happens to the UniFi one now and then."""
        try:
            entry = await asyncio.wait_for(
                self._admin.render_template(f"{{{{ config_entry_id('{self._switch}') }}}}"), HA_LIMIT_S
            )
            entry = entry.strip()
            if not entry or entry == "None":
                self.log(f"No integration known for {self._switch}, nothing to reload", level="ERROR")
                return
            self.log(f"Reloading the integration of {self._switch}", level="WARNING")
            await asyncio.wait_for(self._admin.reload_config_entry(entry), 2 * HA_LIMIT_S)
        except Exception as exc:
            self.log(f"Could not reload the integration of {self._switch}: {error_text(exc)}", level="ERROR")

    # ------------------------------------------------------------------
    # What the controller gets
    # ------------------------------------------------------------------

    def _register(self) -> None:
        payload: Dict[str, Any] = {
            "checker_id": self._checker_id,
            "checker_name": self._checker_name,
            "check_names": [CHECK_NAME],
            "supports_repair": True,
            "repair_state": self._build_repair_state(),
        }
        if self._alerting:
            payload["alerting"] = self._alerting
        self.fire_event("health_check_command", command="register_checker", payload=json.dumps(payload))
        self.log(f"Registered '{self._checker_name}'", level="INFO")

    def _report(self, results: List[Dict[str, str]]) -> None:
        payload: Dict[str, Any] = {
            "checker_id": self._checker_id,
            "results": results,
            "repair_state": self._build_repair_state(),
        }
        if self._pending_repair_events:
            payload["repair_events"], self._pending_repair_events = self._pending_repair_events, []
        self.fire_event("health_check_command", command="report_status", payload=json.dumps(payload))

    def _report_repair_status_only(self) -> None:
        self._report([])

    def _result(self, host: NodeStatus) -> Dict[str, str]:
        if self._repair_status == REPAIR_FAILED and host.state != OFFLINE:
            # We have switched a server off, and it is not back. Missing data does not make that better.
            if self._power_may_be_off or (self._record and self._record.phase == FAILED):
                return {"name": CHECK_NAME, "status": "critical", "detail": self._repair_detail}
        if host.state == ONLINE:
            return {"name": CHECK_NAME, "status": "ok", "detail": "online"}
        if host.state != OFFLINE:
            return {"name": CHECK_NAME, "status": "unknown", "detail": host.detail}
        detail = f"offline for {span(self._now() - (self._offline_since or host.since))}"
        if self._repair_detail:
            detail = f"{detail}. {self._repair_detail}"
        return {"name": CHECK_NAME, "status": "critical", "detail": detail}

    def _build_repair_state(self) -> Dict[str, Any]:
        attempts = self._record.attempts if self._record else ()
        return {
            "status": self._repair_status,
            "detail": self._repair_detail,
            **self._auto_repair_state_fields(),
            "auto_repair_note": f"Maintenance on {self._node}? Switch auto-repair off first.",
            "auto_repair_deadline": (
                self._auto_repair_deadline.isoformat(timespec="seconds") if self._auto_repair_deadline else None
            ),
            "last_repair_attempt": (
                datetime.datetime.fromtimestamp(attempts[-1]).isoformat(timespec="seconds") if attempts else None
            ),
        }

    # ------------------------------------------------------------------
    # Small things
    # ------------------------------------------------------------------

    def _set(self, status: str, detail: str, due: Optional[float] = None) -> None:
        if (status, detail) != (self._repair_status, self._repair_detail) and (status, detail) != (REPAIR_IDLE, ""):
            self.log(f"{self._checker_name}: repair {status}. {detail}", level="WARNING" if status == REPAIR_FAILED else "INFO")
        self._repair_status = status
        self._repair_detail = detail
        self._auto_repair_deadline = datetime.datetime.fromtimestamp(due) if due else None

    def _remember(self, host: NodeStatus) -> None:
        """How long it has been offline, for the text only: Prometheus is asked about the last minutes."""
        if host.state == ONLINE:
            self._offline_since = None
        elif host.state == OFFLINE:
            self._offline_since = min(self._offline_since or host.since, host.since)
        if host.state != self._host_state:
            self.log(
                f"{self._node} is {host.state}{': ' + host.detail if host.detail else ''}",
                level="INFO" if host.state == ONLINE else "WARNING",
            )
            self._host_state = host.state

    @staticmethod
    def _now() -> float:
        return time.time()

    @staticmethod
    def _clock(at: float) -> str:
        return datetime.datetime.fromtimestamp(at).strftime("%H:%M")
