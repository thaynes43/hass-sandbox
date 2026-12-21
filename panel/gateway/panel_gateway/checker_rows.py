"""Health rows (OP1329): the health checkers the Home health group may list.

HealthCheckController publishes ``sensor.health_check_status`` with the overall status as
its state and ``checkers``, one entry per registered checker holding its name, status,
checks, links, error text, repair state and timestamps. Nothing in an entry is passed
on. The table below is the whole public vocabulary: each production checker ID in
``appdaemon/apps/apps-prod.yaml`` maps to a fixed label and to whether another checker
there names it under ``dependencies``. A published entry only selects a table row and one
of four statuses for it; an ID outside the table, a reported name or a reported
dependency flag is never read.

The upstream keeps a ``CheckerReport`` (table indexes and statuses) in place of the raw
attribute. Rows are built from it only for the exact publisher bound under Home health
while it reports one of its own overall states.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Any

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
_PUBLISHED = _STATUSES | {"unknown"}
_PREFIX = "hc"
_SUFFIX_LEN = 4  # kind digit, severity digit, two-digit label rank
_MAX_KEY_LEN = 40


@dataclass(frozen=True)
class CheckerReport:
    """All the upstream keeps of ``checkers``: (table index, status or None), in table order."""

    statuses: tuple[tuple[int, str | None], ...]


def compact_checkers(raw: object) -> CheckerReport | None:
    """The table rows a published ``checkers`` value reports, or ``None`` when it has none.

    Only the 26 table IDs are looked up, so the size of the published value never matters.
    A status outside ok, warning, degraded and critical reads as unreported (``None``). A
    failed repair shows as at least a warning.
    """
    if not isinstance(raw, Mapping):
        return None
    found: list[tuple[int, str | None]] = []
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
    return CheckerReport(tuple(found)) if found else None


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
    if prefix is None or type(state) is not str or state not in _PUBLISHED:
        return {}
    if not isinstance(report, CheckerReport):
        return {}
    rows: dict[str, dict[str, Any]] = {}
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
    return dict(sorted(rows.items()))
