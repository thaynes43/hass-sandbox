"""Home Health checker rows, read-only results and history (OP1329, OP1393, OP1432).

Only the existing HealthCheckController publisher under Home health authorizes
these rows. Replace the checkers attribute upstream with a bounded CheckerReport.
No issued IDs survive. Names, readings, notes and what is said about a repair pass as the
deployed card shows them, without addresses, links, paths, secrets and exceptions
(health_words).
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from panel_gateway.health_words import tells_secret, words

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
    ("pve04", "pve04 Server", False),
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
    ("app_start", "App Start", False),
)
# The sign of each dependency, after its icon on the deployed card. Like the drawings of the
# rooms it travels with the row, so Home needs no shape of its own before it is up.
_SIGNS = {
    "Zigbee": "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18ZM8 8.5h8l-8 7h8",
    "Z-Wave": "M9 11h7l-7 9h7M10 7a6 6 0 0 1 9-1M10 3a10 10 0 0 1 12 1",
    "MQTT Broker": "M12 12h.1M8.5 8.5a5 5 0 0 0 0 7m7 0a5 5 0 0 0 0-7M5 5a10 10 0 0 0 0 14m14 0a10 10 0 0 0 0-14",
    "Cloud": "M7 19a5 5 0 0 1-1-10 7 7 0 0 1 13 2 4 4 0 0 1-1 8Z",
    "UniFi Protect": "M10 7H7a5 5 0 0 0 0 10h3m4-10h3a5 5 0 0 1 0 10h-3M8 12h8",
}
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


# The publisher includes all individual checks through 20, then only non-OK checks.
# Larger groups can still report their counts.
_RESULT_LIMIT = 20
_FANS = ("Pink Room", "Blue Room", "White Room", "Primary Bedroom", "Living Room", "Study")
_NAME_LENGTH = 48
_VALUE_LENGTH = 160
_NOTE_LENGTH = 280  # The controller's own limit.
_NOTE, _HIDDEN = "Note", "Note hidden"
_STAMP = re.compile(r"20[0-9]{2}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}")
_METRIC = re.compile(r"(humidity|temperature): (-?[0-9]{1,3}\.[0-9])((?: \((?:below|above) (?:warning|critical) -?[0-9.]{1,5}\))?)")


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


def beat_seconds(state: object, changed: int | None) -> int | None:
    """When the controller last reported, in epoch seconds. Home Assistant keeps it as the home's wall time.

    A time that the clock skips in spring is none. One that it shows twice in autumn is the
    second only when Home Assistant took the state over then.
    """
    stamp = _stamp(state.replace(" ", "T")) if type(state) is str and "T" not in state else None
    if stamp is None:
        return None
    wall = datetime.fromisoformat(stamp)
    first, second = (int(wall.replace(tzinfo=_HOME_ZONE, fold=fold).timestamp()) for fold in (0, 1))
    if datetime.fromtimestamp(first, _HOME_ZONE).replace(tzinfo=None) != wall:
        return None
    return second if changed is not None and changed >= second - 5 else first


def _since(results: Collection[_Result]) -> int | None:
    """When the longest running fault began, in epoch seconds, as the deployed card counts it."""
    stamps = [r.changed for r in results if r.state not in (None, "ok") and r.changed is not None]
    return wall_seconds(min(stamps)) if stamps else None


def _name(raw: object) -> str | None:
    name = words(raw, _NAME_LENGTH)
    # An ID is all small letters. As a name it begins with a large one.
    return name[0].upper() + name[1:] if name and name.islower() else name


def _value(raw: object) -> str | None:
    """The reading as the checker wrote it. Two of its own formats read better in another order."""
    if type(raw) is str:
        if match := re.fullmatch(r"queue_remaining=([0-9]{1,5})", raw):
            return f"Queue size {match[1]}"
        if match := _METRIC.fullmatch(raw):
            return (f"{match[2]}% humidity" if match[1] == "humidity" else f"Temperature {match[2]}") + match[3]
    return words(raw, _VALUE_LENGTH)


@dataclass(frozen=True)
class _Result:
    name: str
    state: str | None
    value: str | None
    changed: str | None


_REPAIR_TIME = re.compile(r"\b(?:(20[0-9]{2}-[0-9]{2}-[0-9]{2})T)?([0-9]{2}:[0-9]{2})(?::[0-9]{2})?\b")


def _clock(date: str | None, clock: str) -> str:
    """As the rest of the panel writes a time. The day only where the publisher names one."""
    at = datetime.fromisoformat(f"{date or '2000-01-01'}T{clock}")
    return f"{f'{at:%b} {at.day}, ' if date else ''}{at.hour % 12 or 12}:{at:%M %p}"


# The checker writes its next try even where nobody lets it try by itself.
_RETRY = re.compile(r"; (?:next )?retry at (?:20[0-9]{2}-[0-9]{2}-[0-9]{2}T)?[0-9]{2}:[0-9]{2}(?::[0-9]{2})?")
# Its own limits refuse a repair: for good, or until the time it gives.
_REFUSED = re.compile(
    r"No repair button configured|Restarts disabled .*|Cap reached: no restarts permitted"
    r"|(?:Rate limited|Cap reached): .*next (?:restart )?allowed (20[0-9]{2}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2})\)?"
)


def _refused_until(raw: object) -> float | None:
    found = _REFUSED.fullmatch(raw) if type(raw) is str and len(raw) <= 200 else None
    if found is None:
        return None
    if found[1] is None:
        return float("inf")
    stamp = _stamp(found[1])
    return None if stamp is None else wall_seconds(stamp)


def _repair_says(raw: object, auto: bool) -> str | None:
    """What the checker says about its repair, with its times as the rest of the panel writes them."""
    text = words(raw if auto or type(raw) is not str else _RETRY.sub("", raw[:2000]), 240)
    try:
        return text and _REPAIR_TIME.sub(lambda at: _clock(at[1], at[2]), text).replace("...", "…")
    except ValueError:
        return None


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
    refused: float | None = None  # Until when its own limits refuse a repair, in epoch seconds.


# The deployed card's own fallback for a publisher without bounds.
_DELAY_BOUNDS = (1, 60, 1)


def _whole(raw: object) -> int | None:
    """AppDaemon can turn a published whole number into a float."""
    return int(raw) if (type(raw) is int or type(raw) is float) and 1 <= raw <= 1440 and raw == int(raw) else None


def _repaired_devices(raw: object, auto: bool) -> tuple[tuple[str, str, str | None], ...]:
    if not isinstance(raw, Mapping):
        return ()
    found = []
    for name in _FANS:
        row = raw.get(name)
        if not isinstance(row, Mapping):
            continue
        status = row.get("status")
        if type(status) is str and status in _REPAIR_STATES and status != "idle":
            found.append((name, status, _repair_says(row.get("detail"), auto)))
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
    # Falsy published values can be dropped on the way.
    auto = raw.get("auto_repair_enabled") in (True, "true")
    return Repair(
        status, None if due is None else wall_seconds(due), _stamp(raw.get("last_repair_attempt")),
        auto, delay, bounds,
        # As on the deployed card, which has no words for a repair that rests or waits.
        _repair_says(raw.get("detail"), auto) if status not in ("idle", "pending") else None,
        _repaired_devices(raw.get("device_repairs"), auto),
        _refused_until(raw.get("detail")) if status == "failed" else None,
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
    name: Any
    before: str
    after: str
    seconds: int | None
    note: Any = None  # What somebody wrote about the check, in place of a change.


_HISTORY_LIMIT = 20  # Across all checkers, as in the detail card.
_CHECK_STATES = PUBLISHED
_REPAIR_STATES = frozenset({"idle", "pending", "in_progress", "success", "failed"})
_MUTE_STATES = frozenset({"muted", "unmuted"})


def _transition(raw: object) -> _Transition | None:
    """One line of the history. Its name and note are still the publisher's own: see ``_readable``."""
    if not isinstance(raw, Mapping):
        return None
    stamp = _stamp(raw.get("timestamp"))
    if raw.get("is_note_event"):
        detail = raw.get("detail")
        note = detail if type(detail) is str else ""
        return None if stamp is None else _Transition(stamp, raw.get("check"), "", "", None, note)
    before, after = raw.get("from_status"), raw.get("to_status")
    if stamp is None or type(before) is not str or type(after) is not str:
        return None
    if len(before) > 12 or len(after) > 12 or before == after:
        return None
    name: object
    if raw.get("is_mute_event") is True:
        name, states = "Alerts", _MUTE_STATES
    elif raw.get("is_repair_event") is True:
        name, states = "Auto-repair", _REPAIR_STATES
    else:
        name, states = raw.get("check"), _CHECK_STATES
    if before not in states or after not in states:
        return None
    elapsed = raw.get("previous_state_duration_s")
    seconds = int(elapsed) if (type(elapsed) is int or type(elapsed) is float) and 1 <= elapsed <= 31_536_000 else None
    return _Transition(stamp, name, before, after, seconds)


def _readable(event: _Transition) -> _Transition:
    """The same line in words a wall may show."""
    if event.note is None:
        return replace(event, name=_name(event.name) or "Check")
    if tells_secret(f"{event.name} {event.note}"):
        return replace(event, name=_NOTE, note=_HIDDEN)
    return replace(event, name=_name(event.name) or _NOTE, note=words(event.note, _NOTE_LENGTH) or _HIDDEN)


def hide_notes(model: dict[str, Any]) -> None:
    """Home for a display that may only look: that somebody wrote a note and when, but not who or what."""
    for key, row in model.items():
        report = row.get("healthReport") if isinstance(row, dict) else None
        if report and any("note" in event for event in report.get("history", ())):
            model[key] = {**row, "healthReport": {**report, "history": [
                {**event, "name": _NOTE, "note": _HIDDEN} if "note" in event else event for event in report["history"]
            ]}}


@dataclass(frozen=True)
class CheckerReport:
    """Indexes into the fixed checker table, statuses and optional safe results."""

    statuses: tuple[tuple[int, str | None], ...]
    details: tuple[tuple[int, _Details], ...] = ()
    history: tuple[tuple[int, _Transition], ...] = ()
    alerts: tuple[tuple[int, int], ...] = ()  # How many lines each checker holds in all.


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
    # An entry of an old controller, with neither a date nor counts, keeps its status only.
    if isinstance(rows, list) and (checked is not None or total is not None):
        clipped = len(rows) > _RESULT_LIMIT
        for number, row in enumerate(rows[:_RESULT_LIMIT], 1):
            if not isinstance(row, Mapping):
                continue
            name = _name(row.get("name")) or f"Check {number}"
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

    Only the 28 table IDs are looked up, so the size of the published value never matters.
    A status outside ok, warning, degraded and critical reads as unreported (``None``). A
    failed repair shows as at least a warning.
    """
    if not isinstance(raw, Mapping):
        return None
    found: list[tuple[int, str | None]] = []
    details: list[tuple[int, _Details]] = []
    history: list[tuple[int, _Transition]] = []
    counts: list[tuple[int, int]] = []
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
            events = [(index, event) for alert in alerts[:50] if (event := _transition(alert))]
            if events:
                history += events
                counts.append((index, len(events)))
    if not found:
        return None
    history.sort(key=lambda pair: pair[1].time, reverse=True)
    shown = tuple((index, _readable(event)) for index, event in history[:_HISTORY_LIMIT])
    return CheckerReport(tuple(found), tuple(details), shown, tuple(counts))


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
        history.setdefault(index, []).append({"time": event.time, "name": event.name} | (
            {"note": event.note} if event.note else
            {"before": event.before, "after": event.after, "seconds": event.seconds}
        ))
    alerts = dict(report.alerts)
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
        if data or index in alerts:
            data = data or _Details(None, None, None, (), False, None, None)
            result: dict[str, Any] = {
                "checked": data.checked, "passing": data.passing, "total": data.total,
                "clipped": data.clipped,
                "results": [
                    {"name": r.name, "state": r.state, "value": r.value, "changed": r.changed}
                    for r in data.results
                ],
            }
            if dependency:
                result["icon"] = _SIGNS[label]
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
            if index in alerts:
                result["alerts"] = alerts[index]
            rows[key]["healthReport"] = result
    return dict(sorted(rows.items()))
