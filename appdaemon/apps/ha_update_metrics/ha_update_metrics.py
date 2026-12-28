"""What Home Assistant knows about waiting updates and its own backup, as Prometheus metrics.

One template render every ``read_interval_s`` answers five questions: which updates wait, when the
last automatic backup succeeded, which Z-Wave nodes are dead, what the Zigbee firmware queue holds
and which build each ESPHome device runs. The app only reads. It never installs or skips an update.

A value that cannot be read has no series, and ``source_readable`` says 0 for its source. So a zero
always means that Home Assistant said zero.

The numbers go straight to the exporter in ``providers/metrics``. This is no health checker: it has
no tile, no status and no alert.
"""

from __future__ import annotations

import json
import re
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

# AppDaemon only adds apps/ to sys.path. Add the appdaemon root for providers.
sys.path.append(str(Path(__file__).resolve().parents[2]))

import hassapi as hass

from providers.metrics import get_metrics

# Everything in one answer, so all numbers are of the same moment. Versions only where an update
# waits: Home Assistant refuses to render more than 256 KiB.
READ_TEMPLATE = """
{"updates": [
{%- for update in states['update'] -%}
{%- set id = update.entity_id -%}
{%- set entry = config_entry_id(id) -%}
{{ [id, update.state, config_entry_attr(entry, 'domain') if entry else none,
    state_attr(id, 'installed_version') if update.state == 'on' else none,
    state_attr(id, 'latest_version') if update.state == 'on' else none] | to_json }}
{{- '' if loop.last else ',' -}}
{%- endfor -%}
], "backup": {{ states(backup_entity) | to_json }},
"zwave": {{ integration_entities('zwave_js') | select('match', '^sensor[.].*_node_status')
            | map('states') | list | to_json }},
"zigbee": {{ {'remaining': states(zigbee_queue_entity),
              'installing': state_attr(zigbee_queue_entity, 'in_flight'),
              'retrying': state_attr(zigbee_queue_entity, 'cooldown_count'),
              'no_image': state_attr(zigbee_queue_entity, 'skipped_no_image_count'),
              'devices': state_attr(zigbee_queue_entity, 'z2m_devices_known'),
              'paused': state_attr(zigbee_queue_entity, 'paused'),
              'device_list': state_attr(zigbee_queue_entity, 'identity_source')} | to_json }},
"esphome": [
{%- for id in integration_entities('esphome') | map('device_id') | reject('none') | unique -%}
{{ [device_attr(id, 'name_by_user') or device_attr(id, 'name'), device_attr(id, 'sw_version')]
   | to_json }}
{{- '' if loop.last else ',' -}}
{%- endfor -%}
]}
"""

# Name without the appdaemon_health_custom_ prefix, value, labels.
Metric = tuple[str, float, dict[str, str]]

NODE_STATUSES = ("alive", "asleep", "awake", "dead")
LABEL_LENGTH = 64
# "2.5i (ESPHome 2025.7.1)" where the firmware has a version of its own, else "2026.8.2 (2026-09-13 01:03:49 -0400)".
_ESPHOME_PROJECT = re.compile(r"(?P<project>.+) \(ESPHome (?P<version>[^)]+)\)")
_ESPHOME_PLAIN = re.compile(r"(?P<version>\d{4}\.\d+\.\S+)(?: \(.*\))?")


class Unreadable(Exception):
    """The source gave no usable answer. An empty list is one too: "nothing there" and "not loaded" look alike."""


def _label(value: Any) -> str:
    return str(value or "")[:LABEL_LENGTH]


def update_metrics(rows: list[list], max_listed: int) -> list[Metric]:
    if not rows:
        raise Unreadable("Home Assistant has no update entities")
    seen: dict[str, Counter] = {}
    for _, state, integration, _, _ in rows:
        kind = state if state in ("on", "off") else "unavailable"
        seen.setdefault(_label(integration) or "none", Counter())[kind] += 1

    metrics: list[Metric] = []
    for integration, count in sorted(seen.items()):
        labels = {"integration": integration}
        metrics.append(("update_entities", count.total(), labels))
        metrics.append(("update_entities_unavailable", count["unavailable"], labels))
        if count.total() > count["unavailable"]:
            metrics.append(("updates_pending", count["on"], labels))

    waiting = sorted((row for row in rows if row[1] == "on"), key=lambda row: row[0])
    for entity_id, _, integration, installed, latest in waiting[:max_listed]:
        metrics.append(("update_pending_info", 1, {
            "entity_id": entity_id, "integration": _label(integration) or "none",
            "installed_version": _label(installed), "latest_version": _label(latest),
        }))
    return metrics


def backup_metrics(state: str) -> list[Metric]:
    try:
        succeeded = datetime.fromisoformat(state)
    except (TypeError, ValueError):
        raise Unreadable(f"the backup sensor says {state!r}") from None
    return [("backup_last_success_timestamp_seconds", succeeded.timestamp(), {})]


def zwave_metrics(states: list[str]) -> list[Metric]:
    count = Counter(state if state in NODE_STATUSES else "unavailable" for state in states)
    if count.total() == count["unavailable"]:
        raise Unreadable("no Z-Wave node has a status")
    return [("zwave_nodes", count[status], {"status": status}) for status in (*NODE_STATUSES, "unavailable")]


def zigbee_metrics(queue: dict[str, Any]) -> list[Metric]:
    """The queue as the zigbee_ota app publishes it, with its numbers as strings.

    ``remaining`` holds the devices that install or retry too, so the kinds do not add up.
    """
    device_list = str(queue["device_list"])
    if device_list in ("None", "none") or device_list.startswith("stale"):
        raise Unreadable(f"the queue has no current device list ({device_list})")
    try:
        count = {kind: int(queue[kind]) for kind in ("remaining", "retrying", "no_image", "devices")}
        count["installing"] = 1 if len(queue["installing"]) else 0
        paused = {"true": 1, "false": 0}[str(queue["paused"]).lower()]
    except (KeyError, TypeError, ValueError):
        raise Unreadable("the queue sensor is incomplete") from None
    return [
        *(("zigbee_firmware_queue", count[kind], {"kind": kind})
          for kind in ("remaining", "installing", "retrying", "no_image")),
        ("zigbee_firmware_devices", count["devices"], {}),
        ("zigbee_firmware_paused", paused, {}),
    ]


def esphome_metrics(devices: list[list], max_listed: int) -> list[Metric]:
    if not devices:
        raise Unreadable("Home Assistant has no ESPHome devices")
    known = []
    for name, sw_version in sorted(devices, key=lambda device: str(device[0])):
        text = str(sw_version or "")
        found = _ESPHOME_PROJECT.fullmatch(text) or _ESPHOME_PLAIN.fullmatch(text)
        if found:
            known.append({
                "device": _label(name), "version": _label(found["version"]),
                "project_version": _label(found.groupdict().get("project")),
            })
    return [
        ("esphome_devices", len(devices), {}),
        ("esphome_devices_unreadable", len(devices) - len(known), {}),
        *(("esphome_device_info", 1, labels) for labels in known[:max_listed]),
    ]


def read(document: dict[str, Any], max_listed: int) -> tuple[list[Metric], dict[str, str]]:
    """All series of one answer, and for each source that could not be read why."""
    sources: dict[str, Callable[[Any], list[Metric]]] = {
        "updates": lambda answer: update_metrics(answer, max_listed),
        "backup": backup_metrics,
        "zwave": zwave_metrics,
        "zigbee": zigbee_metrics,
        "esphome": lambda answer: esphome_metrics(answer, max_listed),
    }
    metrics: list[Metric] = []
    unreadable: dict[str, str] = {}
    for source, parse in sources.items():
        if source not in document:
            unreadable[source] = "no answer"
        else:
            try:
                metrics += parse(document[source])
            except Unreadable as exc:
                unreadable[source] = str(exc)
            except Exception as exc:  # noqa: BLE001 - one odd answer must not take the others with it
                unreadable[source] = f"unexpected answer ({type(exc).__name__})"
        metrics.append(("source_readable", 0 if source in unreadable else 1, {"source": source}))
    return metrics, unreadable


class HaUpdateMetrics(hass.Hass):
    def initialize(self) -> None:
        args = self.args or {}
        self._id: str = str(args.get("metrics_id", "ha_updates"))
        self._last_read: float | None = None
        interval_s = int(args.get("read_interval_s", 600))
        delay_s = int(args.get("first_read_delay_s", 120))
        self._max_listed: int = int(args.get("max_listed", 50))
        backup_entity = str(args.get("backup_entity", "sensor.backup_last_successful_automatic_backup"))
        queue_entity = str(args.get("zigbee_queue_entity", "sensor.zigbee_ota_orchestrator"))
        self._template = (
            f"{{%- set backup_entity = {json.dumps(backup_entity)} -%}}"
            f"{{%- set zigbee_queue_entity = {json.dumps(queue_entity)} -%}}{READ_TEMPLATE}"
        )
        self._said: Any = None
        self.log(
            f"HaUpdateMetrics initialized: metrics_id={self._id!r} read_interval_s={interval_s} "
            f"first_read_delay_s={delay_s} max_listed={self._max_listed} backup_entity={backup_entity!r} "
            f"zigbee_queue_entity={queue_entity!r}",
            level="INFO",
        )
        self.run_every(self._read, f"now+{delay_s}", interval_s)

    async def _read(self, kwargs: Any) -> None:
        document: Any = None
        try:
            # AppDaemon gives up after 10 seconds and then returns None. It parses an answer that
            # happens to be Python too, and returns the text of any other.
            document = await self.render_template(self._template)
            if isinstance(document, str):
                document = json.loads(document)
        except Exception as exc:  # noqa: BLE001 - whatever failed, the old numbers must go
            self.log(f"Reading Home Assistant failed: {type(exc).__name__}", level="WARNING")
        answered = isinstance(document, dict)
        if answered:
            self._last_read = time.time()
        metrics, unreadable = read(document if answered else {}, self._max_listed)
        self._publish(metrics)
        self._tell(metrics, unreadable)

    def terminate(self) -> None:
        """The exporter outlives the app. Leave no old numbers in it, only the time of the last answer.

        AppDaemon also stops the app while Home Assistant is away.
        """
        metrics, _ = read({}, 0)
        self._publish(metrics)

    def _publish(self, metrics: list[Metric]) -> None:
        if self._last_read is not None:
            metrics.append(("last_read_timestamp_seconds", self._last_read, {}))
        get_metrics().replace_custom(self._id, metrics)

    def _tell(self, metrics: list[Metric], unreadable: dict[str, str]) -> None:
        """Log a reading when it differs from the last one."""
        pending = [value for name, value, _ in metrics if name == "updates_pending"]
        listed = sum(1 for name, _, _ in metrics if name == "update_pending_info")
        dead = next((value for _, value, labels in metrics if labels.get("status") == "dead"), None)
        said = (pending, dead, unreadable)
        if said == self._said:
            return
        self._said = said
        self.log(
            f"Read Home Assistant: updates_pending={sum(pending) if pending else None} (listed {listed}), "
            f"zwave_dead={dead}, series={len(metrics)}, unreadable={unreadable or 'none'}",
            level="WARNING" if unreadable else "INFO",
        )
