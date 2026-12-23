"""Home Health checker rows, read-only results and history (OP1329, OP1393, OP1432).

Only the existing HealthCheckController publisher under Home health authorizes
these rows. Replace the checkers attribute upstream with a bounded CheckerReport.
No issued IDs, arbitrary names, links or exception text survive. Of the words about a
repair only the publisher's own known sentences do.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

PUBLISHER = "sensor.health_check_status"
ATTRIBUTE = "checkers"
GROUP = "health"

# (production checker_id, public label, named as a dependency by another checker), in
# apps-prod.yaml order. The ID stays on the server.
_CHECKERS: tuple[tuple[str, str, bool], ...] = (
    ("zigbee", "Zigbee", True),
    ("zwave", "Z-Wave", True),
    ("cielo", "Cielo", False),
    ("vestaboard", "Vestaboard", False),
    ("printer", "Printer", False),
    ("movie_room_sonos", "Movie Room Sonos", False),
    ("fans", "Ceiling Fans", False),
    ("cigar_humidity", "Cigars", False),
    ("cloud", "Cloud", True),
    ("voice", "Voice", False),
    ("mqtt_broker", "MQTT Broker", True),
    ("basement_lights", "Basement Lights", False),
    ("downstairs_lights", "Downstairs Lights", False),
    ("upstairs_lights", "Upstairs Lights", False),
    ("exterior_lights", "Exterior Lights", False),
    ("zwave_batteries", "Z-Wave Batteries", False),
    ("shade_batteries", "Shade Batteries", False),
    ("shade_gateway", "Shade Gateway", False),
    ("lock_batteries", "Schlage", False),
    ("airthings_batteries", "Airthings", False),
    ("protect_batteries", "UniFi Batteries", False),
    ("zigbee_batteries", "Zigbee Batteries", False),
    ("ups", "UPS", False),
    ("spa", "Spa", False),
    ("protect", "UniFi Protect", True),
    ("imagegen", "Image Gen", False),
)
# Each row's place in label order, fixed for the life of the table.
_LABEL_RANK: tuple[int, ...] = tuple(
    rank for _, rank in sorted(
        (index, rank) for rank, index in enumerate(
            sorted(range(len(_CHECKERS)), key=lambda i: _CHECKERS[i][1].casefold())
        )
    )
)
# The card's order (health-check-card.js _sortItems): worst first, unreported before ok.
_SEVERITY: dict[str | None, int] = {"critical": 0, "warning": 1, "degraded": 2, None: 3, "ok": 4}
_STATUSES = frozenset(status for status in _SEVERITY if status is not None)
# The controller's own overall states. "unknown" is one of them (it is published while
# the lights checkers warm up), "unavailable" is not.
PUBLISHED = _STATUSES | {"unknown"}
_PREFIX = "hc"
_SUFFIX_LEN = 4  # kind digit, severity digit, two-digit label rank
_MAX_KEY_LEN = 40


# The publisher includes all individual checks through 20, then only non-OK
# checks. Larger or dynamic groups can still report their counts. Never echo
# an arbitrary device name, even if it looks like plain text.
_RESULT_LIMIT = 20
_FANS = ("Pink Room", "Blue Room", "White Room", "Primary Bedroom", "Living Room", "Study")
_NAMES = frozenset({
    "Registration", "Integration Status", "Coordinator Ping", "Radio Ping", "Web UI",
    "Ping", "Controller Status", "Configuration Status", "Status", "Google", "Cloudflare",
    "Apple", "Speech to Text", "Text to Speech", "Assistant", "Broker Connectivity",
    "Gateway Link", "Gateway Ping", "Overall Connection", "Staleness", "Sensor Discovery", "Sensor Availability",
    "Camera Events", "Entry Sensors", "API Reachable", "Queue Progress", "Boveda", "MON1800",
    "MA50", "Jar 01", "Jar 02", "Tupperdor 01", "Tupperdor 02", "Tupperdor 03", "Tupperdor 04",
} | {
    f"{device} {probe}"
    for devices, probes in (
        (("Upstairs", "Downstairs"), ("Ping", "API")),
        (("Movie Room", "Rumpus Room"), ("Ping", "Status")),
        (("APC 2700W", "APC 900W"), ("Battery", "Load")),
        (_FANS, ("Ping", "State")),
    )
    for device in devices for probe in probes
})
_STAMP = re.compile(r"20[0-9]{2}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}")
# Match complete, known measurement formats. Nothing after an unexpected
# suffix, including the apparent measurement itself, is safe to display.
_VALUE = re.compile(
    r"(?:round-trip )?[0-9]{1,5}(?:\.[0-9])?ms|2[0-9]{2} OK|HTTP [1-5][0-9]{2}"
    r"|(?:100|[0-9]{1,2})(?:\.[0-9])?%|on|off|connected|disconnected|online|offline|idle|ready|active|ok"
    r"|timeout|Queue empty|Endpoint unreachable|agent loaded|Entity not found"
    r"|[0-9]{1,3} shade batteries reporting normally|[0-9]{1,3}/[0-9]{1,3} event sensors available"
)
_METRIC = re.compile(r"(humidity|temperature): (-?[0-9]{1,3}\.[0-9])(?: \((?:below|above) (?:warning|critical) -?[0-9.]{1,5}\))?")
_PERCENT = re.compile(r"([0-9]{1,3}%) \((?:warning|critical) [<≤≥][0-9]{1,3}%\)")


def _stamp(raw: object) -> str | None:
    """A controller wall time, to the second. Keep it in the home's local time."""
    if type(raw) is str and len(raw) == 19 and _STAMP.fullmatch(raw):
        try:
            return datetime.fromisoformat(raw).isoformat()
        except ValueError:
            pass
    return None


_HOME_ZONE = ZoneInfo("America/New_York")


def wall_seconds(stamp: str) -> int:
    return int(datetime.fromisoformat(stamp).replace(tzinfo=_HOME_ZONE).timestamp())


def _since(results: Collection[_Result]) -> int | None:
    """When the longest running fault began, in epoch seconds, as the deployed card counts it."""
    stamps = [r.changed for r in results if r.state not in (None, "ok") and r.changed is not None]
    return wall_seconds(min(stamps)) if stamps else None


def _value(raw: object) -> str | None:
    if type(raw) is not str or len(raw) > 64:
        return None
    if _VALUE.fullmatch(raw):
        return raw
    if match := re.fullmatch(r"queue_remaining=([0-9]{1,5})", raw):
        return f"Queue size {match[1]}"
    if match := re.fullmatch(r"([0-9]{1,3} event sensors discovered) \([0-9]{1,3} camera, [0-9]{1,3} entry\)", raw):
        return match[1]
    if match := re.fullmatch(r"(?:ping )?timeout \(([0-9]{1,3}(?:s| attempts))\)(?: \(partial failure\))?", raw):
        return f"Timeout after {match[1]}"
    if match := re.fullmatch(r"[Ss]tate: (on|off|unavailable|unknown)", raw):
        return match[1]
    if match := _METRIC.fullmatch(raw):
        return f"{match[2]}% humidity" if match[1] == "humidity" else f"Temperature {match[2]}"
    if match := _PERCENT.fullmatch(raw):
        return match[1]
    return None


@dataclass(frozen=True)
class _Result:
    name: str
    state: str | None
    value: str | None
    changed: str | None


# Everything a repairable checker of apps-prod.yaml says about its repair. An exception,
# an entity and any sentence that is not here stay out.
_REPAIR_SAYS = re.compile(
    r"(?:Starting repair|Calling repair script|Power cycling|Power-cycling gateway \(PoE port\)"
    r"|Restarting ESP32 \(ESPHome software restart\)|Reloading Protect config entry"
    r"|Reloaded; waiting for events to resume|Waiting [0-9]{1,5}s for gateway reboot)\.\.\."
    r"|Waiting for (?:recovery|the integration to recover|events|repair script to be free)\.\.\."
    r"(?: [0-9]{1,5}s/[0-9]{1,5}s)?"
    rf"|Repairing (?:{'|'.join(_FANS)})"
    r"|Recovered after [0-9]{1,5}s — restoring state|Gateway recovered after [0-9]{1,5}s"
    r"|Events resumed [0-9]{1,5}s after reload|No events within [0-9]{1,5}s of reload"
    r"|Gateway power-cycle did not restore shades after [0-9]{1,5}s — manual intervention needed"
    r"|Relapsed after a successful repair — recovery did not stick"
    r"|No repair (?:switch|button) configured|No HA admin access configured|No loaded Protect config entry found"
    r"|Restarts disabled \(repair_max_per_24h = 0\)|Cap reached: no restarts permitted"
    r"|Cap reached: [0-9]{1,3}/[0-9]{1,3} restarts in 24h \(next allowed @\)"
    r"|Rate limited: next restart allowed @|Auto-heal failed; retry at @"
    r"|(?:(?:Recovered|Did not recover) after [0-9]{1,5}s|Relapsed after repair — recovery did not stick"
    r"|Repair script busy — no power-cycle attempted|Repair error|Backoff ladder restored after restart"
    r"|The outlet did not turn back on — (?:check the outlet|the switch could not be read — see the AppDaemon log"
    r"|the entity is (?:missing from|unavailable in) Home Assistant — reload the integration that owns it))"
    r"(?: \(the outlet never reported off — it may not have been power cycled\))?"
    r"(?: \(attempt [0-9]{1,4}; (?:retry at @|awaiting sustained recovery)\))?"
)
_REPAIR_TIME = re.compile(r"\b(?:(20[0-9]{2}-[0-9]{2}-[0-9]{2})T)?([0-9]{2}:[0-9]{2})(?::[0-9]{2})?\b")


def _clock(date: str | None, clock: str) -> str:
    """As the rest of the panel writes a time. The day only where the publisher names one."""
    at = datetime.fromisoformat(f"{date or '2000-01-01'}T{clock}")
    return f"{f'{at:%b} {at.day}, ' if date else ''}{at.hour % 12 or 12}:{at:%M %p}"


def _repair_says(raw: object) -> str | None:
    """What the checker says about its repair, if every word of it is known."""
    if type(raw) is not str or len(raw) > 240:
        return None
    if raw.startswith("Repair error"):
        # What follows is the exception. A fan's place on its ladder comes after it.
        ladder = re.search(r" \(attempt [0-9]{1,4}; retry at [0-9:]{5}\)$", raw)
        raw = "Repair error" + (ladder[0] if ladder else "")
    raw = re.sub(r"^[a-z_]{1,20}\.[a-z0-9_]{1,80} did not", "The outlet did not", raw)
    raw = re.sub(r"(?<= after reload) \([a-z_]{1,20}\.[a-z0-9_]{1,80}\)$", "", raw)
    raw = re.sub(r"^No loaded '[a-z_]{1,40}' config", "No loaded Protect config", raw)
    times = _REPAIR_TIME.findall(raw)
    if not _REPAIR_SAYS.fullmatch(_REPAIR_TIME.sub("@", raw)) or "@" in raw:
        return None
    try:
        clocks = [_clock(date or None, clock) for date, clock in times]
    except ValueError:
        return None
    return _REPAIR_TIME.sub(lambda _: clocks.pop(0), raw).replace("...", "…")


@dataclass(frozen=True)
class Repair:
    """What the controller publishes about the repair of a checker it can repair."""

    status: str
    due: int | None  # When a pending repair starts, in epoch seconds.
    last: str | None  # The last attempt, as the controller wrote it.
    auto: bool
    delay: int
    bounds: tuple[int, int, int]
    says: str | None  # How it goes, or why it failed.
    # What it repairs one by one: the name, the status and the words. Only where something happened.
    devices: tuple[tuple[str, str, str | None], ...]


# The deployed card's own fallback for a publisher without bounds.
_DELAY_BOUNDS = (1, 60, 1)


def _whole(raw: object) -> int | None:
    """AppDaemon can turn a published whole number into a float."""
    return int(raw) if (type(raw) is int or type(raw) is float) and 1 <= raw <= 1440 and raw == int(raw) else None


def _repaired_devices(raw: object) -> tuple[tuple[str, str, str | None], ...]:
    if not isinstance(raw, Mapping):
        return ()
    found = []
    for name in _FANS:
        row = raw.get(name)
        if not isinstance(row, Mapping):
            continue
        status = row.get("status")
        if type(status) is str and status in _REPAIR_STATES and status != "idle":
            found.append((name, status, _repair_says(row.get("detail"))))
    return tuple(found)


def repair_state(entry: object) -> Repair | None:
    """``None`` unless the controller itself says that this checker can be repaired now."""
    if not isinstance(entry, Mapping) or entry.get("supports_repair") not in (True, "true"):
        return None
    raw = entry.get("repair_state")
    if not isinstance(raw, Mapping):
        return None
    status = raw.get("status")
    limits = raw.get("auto_repair_delay_bounds")
    bounds = _DELAY_BOUNDS
    if isinstance(limits, Mapping):
        low, high, step = (_whole(limits.get(name)) for name in ("min", "max", "step"))
        if low is None or high is None or step is None or low > high:
            return None
        bounds = low, high, step
    delay = _whole(raw.get("auto_repair_delay_min"))
    if type(status) is not str or status not in _REPAIR_STATES or delay is None:
        return None
    due = _stamp(raw.get("auto_repair_deadline")) if status == "pending" else None
    return Repair(
        status, None if due is None else wall_seconds(due), _stamp(raw.get("last_repair_attempt")),
        # Falsy published values can be dropped on the way.
        raw.get("auto_repair_enabled") in (True, "true"), delay, bounds,
        # As on the deployed card, which has no line for a repair that rests or waits.
        _repair_says(raw.get("detail")) if status not in ("idle", "pending") else None,
        _repaired_devices(raw.get("device_repairs")),
    )


@dataclass(frozen=True)
class _Details:
    checked: str | None
    passing: int | None
    total: int | None
    results: tuple[_Result, ...]
    clipped: bool
    muted: bool | None
    until: str | None
    repair: Repair | None = None


@dataclass(frozen=True)
class _Transition:
    time: str
    name: str
    before: str
    after: str
    seconds: int | None


_HISTORY_LIMIT = 20  # Across all checkers, as in the detail card.
_CHECK_STATES = PUBLISHED
_REPAIR_STATES = frozenset({"idle", "pending", "in_progress", "success", "failed"})
_MUTE_STATES = frozenset({"muted", "unmuted"})


def _transition(raw: object) -> _Transition | None:
    """Discard free-form notes, event sources, repair details and diagnostic text."""
    if not isinstance(raw, Mapping) or raw.get("is_note_event"):
        return None
    stamp = _stamp(raw.get("timestamp"))
    before, after = raw.get("from_status"), raw.get("to_status")
    if stamp is None or type(before) is not str or type(after) is not str:
        return None
    if len(before) > 12 or len(after) > 12 or before == after:
        return None
    if raw.get("is_mute_event") is True:
        name, states = "Alerts", _MUTE_STATES
    elif raw.get("is_repair_event") is True:
        name, states = "Auto-repair", _REPAIR_STATES
    else:
        check = raw.get("check")
        name = check if type(check) is str and len(check) <= 40 and check in _NAMES else "Check"
        states = _CHECK_STATES
    if before not in states or after not in states:
        return None
    elapsed = raw.get("previous_state_duration_s")
    seconds = int(elapsed) if (type(elapsed) is int or type(elapsed) is float) and 1 <= elapsed <= 31_536_000 else None
    return _Transition(stamp, name, before, after, seconds)


@dataclass(frozen=True)
class CheckerReport:
    """Indexes into the fixed checker table, statuses and optional safe results."""

    statuses: tuple[tuple[int, str | None], ...]
    details: tuple[tuple[int, _Details], ...] = ()
    history: tuple[tuple[int, _Transition], ...] = ()


def _details(entry: Mapping[str, Any]) -> _Details | None:
    checked = _stamp(entry.get("last_check"))
    summary = entry.get("checks_summary")
    passing: int | None = None
    total: int | None = None
    if isinstance(summary, Mapping):
        count, ok, other = summary.get("total"), summary.get("ok"), summary.get("non_ok")
        if (type(count) is int and type(ok) is int and type(other) is int
                and 0 <= ok <= count <= 9999 and count - ok == other):
            total, passing = count, ok

    rows = entry.get("checks")
    results = []
    clipped = False
    if isinstance(rows, list):
        clipped = len(rows) > _RESULT_LIMIT
        for number, row in enumerate(rows[:_RESULT_LIMIT], 1):
            if not isinstance(row, Mapping):
                continue
            name = row.get("name")
            if type(name) is not str or len(name) > 40 or name not in _NAMES:
                # Unknown dynamic names get only their position in a dated or
                # counted report. Older entries without either keep status only.
                if checked is None and total is None:
                    continue
                name = f"Check {number}"
            state = row.get("status")
            if type(state) is not str or state not in _STATUSES:
                state = None
            results.append(_Result(name, state, _value(row.get("detail")), _stamp(row.get("last_changed"))))
    muted = entry.get("muted")
    if type(muted) is not bool:
        muted = None
    until = _stamp(entry.get("muted_until")) if muted else None
    repair = repair_state(entry)
    if not results and checked is None and total is None and muted is None and repair is None:
        return None
    if total is not None and passing is not None:
        # Don't let inconsistent summary counts turn a reported fault into a pass.
        hits = sum(r.state == "ok" for r in results)
        if hits > passing or len(results) - hits > total - passing:
            total = passing = None
    return _Details(checked, passing, total, tuple(results), clipped, muted, until, repair)


def compact_checkers(raw: object) -> CheckerReport | None:
    """The table rows a published ``checkers`` value reports, or ``None`` when it has none.

    Only the 26 table IDs are looked up, so the size of the published value never matters.
    A status outside ok, warning, degraded and critical reads as unreported (``None``). A
    failed repair shows as at least a warning.
    """
    if not isinstance(raw, Mapping):
        return None
    found: list[tuple[int, str | None]] = []
    details: list[tuple[int, _Details]] = []
    history: list[tuple[int, _Transition]] = []
    for index, (checker_id, _, _) in enumerate(_CHECKERS):
        entry = raw.get(checker_id)
        if not isinstance(entry, Mapping):
            continue
        reported = entry.get("status")
        status: str | None = reported if type(reported) is str and reported in _STATUSES else None
        repair = entry.get("repair_state")
        if status in (None, "ok") and isinstance(repair, Mapping):
            outcome = repair.get("status")
            if type(outcome) is str and outcome == "failed":
                status = "warning"
        found.append((index, status))
        if data := _details(entry):
            details.append((index, data))
        alerts = entry.get("alert_history")
        if isinstance(alerts, list):
            # Controller retention is normally 50 per checker. Bound work even
            # when an upstream list is oversized, then cap the entire snapshot.
            for alert in alerts[:50]:
                if event := _transition(alert):
                    history.append((index, event))
    history.sort(key=lambda pair: pair[1].time, reverse=True)
    return CheckerReport(tuple(found), tuple(details), tuple(history[:_HISTORY_LIMIT])) if found else None


def row_prefix(reserved: Collection[str]) -> str | None:
    """A key prefix under which no row key can equal a reserved (policy) key.

    ``hc`` unless the binding happens to use a key of the row shape; then ``hcx``, and so
    on. ``None`` (no rows) if no prefix fits the 40-character key rule.
    """
    prefix = _PREFIX
    while any(
        len(key) == len(prefix) + _SUFFIX_LEN and key.startswith(prefix) and key[len(prefix):].isdigit()
        for key in reserved
    ):
        prefix += "x"
    return prefix if len(prefix) + _SUFFIX_LEN <= _MAX_KEY_LEN else None


def checker_rows(state: object, report: object, prefix: str | None) -> dict[str, dict[str, Any]]:
    """Flat model entries for the reported checkers, keyed so that key order is display order.

    A key is the prefix, 0 for a dependency or 1 for a checker, the severity digit and the
    two-digit label rank: dependencies first, then worst first, then by label. It is the
    same for the same checker at the same status and names nothing private. No rows
    unless the publisher reports one of its overall states and a sanitized report is held.
    """
    if prefix is None or type(state) is not str or state not in PUBLISHED:
        return {}
    if not isinstance(report, CheckerReport):
        return {}
    rows: dict[str, dict[str, Any]] = {}
    details = dict(report.details)
    history: dict[int, list[dict[str, Any]]] = {}
    for index, event in report.history:
        history.setdefault(index, []).append({
            "time": event.time, "name": event.name, "before": event.before,
            "after": event.after, "seconds": event.seconds,
        })
    for index, status in report.statuses:
        _, label, dependency = _CHECKERS[index]
        key = f"{prefix}{0 if dependency else 1}{_SEVERITY[status]}{_LABEL_RANK[index]:02d}"
        rows[key] = {
            "label": label,
            "group": GROUP,
            "kind": "dependency" if dependency else "checker",
            "state": status,
            "attributes": {},
        }
        data = details.get(index)
        if data or index in history:
            data = data or _Details(None, None, None, (), False, None, None)
            result: dict[str, Any] = {
                "checked": data.checked, "passing": data.passing, "total": data.total,
                "clipped": data.clipped,
                "results": [
                    {"name": r.name, "state": r.state, "value": r.value, "changed": r.changed}
                    for r in data.results
                ],
            }
            if data.muted is not None:
                result.update(muted=data.muted, until=data.until)
            if (repair := data.repair) is not None:
                low, high, step = repair.bounds
                result["repair"] = {
                    "status": repair.status, "due": repair.due, "last": repair.last, "auto": repair.auto,
                    "delay": repair.delay, "min": low, "max": high, "step": step,
                    **({"says": repair.says} if repair.says else {}),
                    **({"devices": [
                        {"name": name, "status": outcome, "says": says} for name, outcome, says in repair.devices
                    ]} if repair.devices else {}),
                }
            if status not in (None, "ok") and (since := _since(data.results)) is not None:
                result["since"] = since
            if index in history:
                result["history"] = history[index]
            rows[key]["healthReport"] = result
    return dict(sorted(rows.items()))
