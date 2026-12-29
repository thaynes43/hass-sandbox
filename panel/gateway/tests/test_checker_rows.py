"""Health rows (OP1329): the checkers listed beside the Home health reading.

HealthCheckController publishes sensor.health_check_status with ``checkers``, one entry
per checker with its name, status, checks, links, error text and repair state. Only
fixed labels, statuses, counts, wall times and a bounded reading vocabulary may
leave the gateway. All published values here are synthetic.
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from panel_gateway import checker_rows as table
from panel_gateway.checker_rows import (
    ATTRIBUTE,
    PUBLISHER,
    CheckerReport,
    checker_rows,
    compact_checkers,
    row_prefix,
)
from panel_gateway.connected import checker_prefix, load_policy, project_view
from panel_gateway.upstream import upstream_value
from tests.harness import Harness, async_test, of_type
from tests.test_connected import TEMP, _item, binding

OTHER = "sensor.synthetic_health_status"
IDS = [checker_id for checker_id, _, _ in table._CHECKERS]
LABELS = {checker_id: label for checker_id, label, _ in table._CHECKERS}
DEPENDENCIES = {"Zigbee", "Z-Wave", "Cloud", "UniFi Protect", "MQTT Broker"}
AGGREGATE = {"label": "Health", "group": "health", "kind": "appdaemon", "state": "ok", "attributes": {}}
ROW_KEY = re.compile(r"[a-z][a-z0-9]{0,39}")
PRIVATE = ("ynthetic", "invalid", "repair", "checks", "links", "detail", "error", "_", "2026-01-01", ATTRIBUTE)
# Measured on the row module: 28 rows add 2 687 to 2 855 bytes to a snapshot, and one
# status change is a patch of about 170 bytes (one added row, one removed key).
SNAPSHOT_ROWS_BYTES = 3072
PATCH_BYTES = 320


def _entry(status: object = "ok", **extra: object) -> dict[str, object]:
    return {
        "name": "Synthetic Reported Name",
        "status": status,
        "checks": [{"name": "Synthetic Check", "status": "critical", "detail": "synthetic detail",
                    "last_changed": "2026-01-01T00:00:00"}],
        "links": [{"name": "Synthetic Link", "url": "http://synthetic.invalid/path"}],
        "error": "synthetic error text",
        "repair_state": None,
        "is_dependency": False,
        "last_updated": "2026-01-01T00:00:00",
        **extra,
    }


def _published(**statuses: object) -> dict[str, object]:
    """Every production checker ok, with the named ones at the given status."""
    return {checker_id: _entry(statuses.get(checker_id, "ok")) for checker_id in IDS}


def _rows(raw: object, state: object = "ok") -> dict[str, dict[str, Any]]:
    return checker_rows(state, compact_checkers(raw), "hc")


def _by_label(rows: dict[str, dict[str, Any]]) -> dict[str, str]:
    return {row["label"]: key for key, row in rows.items()}


def _policy(*extra: dict[str, Any]) -> Any:
    data = binding()
    data["views"]["home"] += [
        _item("health", PUBLISHER, "health", label="Health"),
        _item("health_weather", PUBLISHER, "weather", label="Health elsewhere"),
        _item("other_health", OTHER, "health", label="Other health"),
        *extra,
    ]
    return load_policy(data)


def _attrs(raw: object) -> dict[str, object]:
    return {ATTRIBUTE: raw, "last_updated": "2026-01-01T00:00:00", "friendly_name": "Synthetic Health"}


def _model(state: str | None = "ok", raw: object = None) -> dict[str, Any]:
    attrs = _attrs(_published() if raw is None else raw)
    states = {OTHER: "ok", **({PUBLISHER: state} if state is not None else {})}
    return project_view(_policy(), "home", states, {PUBLISHER: attrs, OTHER: attrs})


def _health(model: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {k: v for k, v in model.items() if v["kind"] in ("dependency", "checker")}


# --- the fixed table -------------------------------------------------------------------


def test_the_table_is_the_27_production_checkers() -> None:
    assert len(table._CHECKERS) == len(set(IDS)) == len(set(LABELS.values())) == 28
    assert {label for _, label, dependency in table._CHECKERS if dependency} == DEPENDENCIES
    assert sorted(table._LABEL_RANK) == list(range(28))
    for label in LABELS.values():
        assert re.fullmatch(r"[A-Za-z][A-Za-z0-9 -]{1,23}", label)


def test_the_table_matches_the_production_app_configuration() -> None:
    source = Path(__file__).resolve().parents[3] / "appdaemon" / "apps" / "apps-prod.yaml"
    if not source.is_file():
        pytest.skip("the AppDaemon configuration is not part of this checkout")
    text = source.read_text(encoding="utf-8")
    ids = re.findall(r"^  checker_id: (\S+)$", text, re.MULTILINE)
    names = re.findall(r"^  checker_name: (.+)$", text, re.MULTILINE)
    named = set(re.findall(r"^    - checker_id: (\S+)$", text, re.MULTILINE))
    assert [(i, n, i in named) for i, n in zip(ids, names, strict=True)] == list(table._CHECKERS)


# --- what the upstream keeps -----------------------------------------------------------


def test_legacy_entries_without_public_results_keep_only_table_indexes_and_statuses() -> None:
    raw = {**_published(zwave="critical"), "synthetic_extra": _entry("critical"), "Zigbee": _entry("critical")}
    report = upstream_value(ATTRIBUTE, raw)
    assert isinstance(report, CheckerReport)
    assert report.statuses == tuple((n, "critical" if n == 1 else "ok") for n in range(28))
    for private in PRIVATE:
        assert private not in repr(report.statuses)


@pytest.mark.parametrize("status", ["ok", "warning", "degraded", "critical"])
def test_the_four_statuses_pass(status: str) -> None:
    assert compact_checkers({"spa": _entry(status)}) == CheckerReport(((IDS.index("spa"), status),))


@pytest.mark.parametrize("status", ["unknown", "OK", "Critical", " ok", "", "masked", "synthetic text", None, 1, True, ["ok"]])
def test_any_other_status_reads_as_unreported(status: object) -> None:
    assert compact_checkers({"spa": _entry(status)}) == CheckerReport(((IDS.index("spa"), None),))
    assert compact_checkers({"spa": {}}) == CheckerReport(((IDS.index("spa"), None),))


@pytest.mark.parametrize(("status", "shown"), [
    ("ok", "warning"), (None, "warning"), ("unknown", "warning"),
    ("warning", "warning"), ("degraded", "degraded"), ("critical", "critical"),
])
def test_a_failed_repair_is_at_least_a_warning(status: object, shown: str) -> None:
    repair = {"status": "failed", "detail": "synthetic repair detail", "attempts": 3}
    assert compact_checkers({"printer": _entry(status, repair_state=repair)}) == CheckerReport(
        ((IDS.index("printer"), shown),)
    )


@pytest.mark.parametrize("repair", [None, {}, {"status": "idle"}, {"status": "running"}, {"status": ["failed"]}, "failed"])
def test_no_other_repair_state_changes_the_status(repair: object) -> None:
    assert compact_checkers({"printer": _entry("ok", repair_state=repair)}) == CheckerReport(
        ((IDS.index("printer"), "ok"),)
    )


@pytest.mark.parametrize("raw", [
    None, "", "zigbee", 0, True, [], [_entry()], {}, {"synthetic_extra": _entry()},
    {"zigbee": "ok"}, {"zigbee": None}, {"zigbee": ["ok"]}, {"ZIGBEE": _entry()},
])
def test_no_valid_data_keeps_nothing(raw: object) -> None:
    assert compact_checkers(raw) is None
    assert upstream_value(ATTRIBUTE, raw) is None
    assert _rows(raw) == {}


def test_a_large_published_value_costs_nothing_extra() -> None:
    raw: dict[str, object] = {f"synthetic_{n}": _entry("critical") for n in range(5000)}
    raw["ups"] = _entry("degraded", error="x" * 100_000)
    assert compact_checkers(raw) == CheckerReport(((IDS.index("ups"), "degraded"),))


# --- individual results (OP1393) -------------------------------------------------------

CHECKED = "2026-12-22T17:13:55"
CHANGED = "2026-12-21T08:05:01"


def _reading(name: object = "Coordinator Ping", detail: object = "12ms", **extra: object) -> dict[str, object]:
    return {"name": name, "status": "ok", "detail": detail, "last_changed": CHANGED, **extra}


def _details(*checks: object, **extra: object) -> dict[str, Any]:
    extra.setdefault("last_check", CHECKED)
    (row,) = _rows({"zigbee": _entry(checks=list(checks), **extra)}).values()
    return row


def test_only_readable_results_survive_the_upstream_and_projection() -> None:
    secret = "SyntheticSecret"
    raw = {"zigbee": _entry(
        "degraded", last_check=CHECKED, checks_summary={"total": 3, "ok": 1, "non_ok": 2},
        checks=[
            _reading(),
            _reading("Web UI", f"See https://synthetic.invalid?token={secret}", status="critical", last_changed="2026-02-29T00:00:00"),
            _reading("https://synthetic.invalid", {"text": secret}, status=secret, last_changed=secret),
        ],
        alert_history=[{"detail": secret}], repair_state={"status": "running", "detail": secret},
    )}
    report = upstream_value(ATTRIBUTE, raw)
    model = _model("degraded", raw)
    (row,) = _health(model).values()
    assert row["healthReport"] == {
        "checked": CHECKED, "total": 3, "passing": 1, "clipped": False, "icon": table._SIGNS["Zigbee"],
        "results": [
            {"name": "Coordinator Ping", "state": "ok", "value": "12ms", "changed": CHANGED},
            {"name": "Web UI", "state": "critical", "value": "See …", "changed": None},
            {"name": "Check 3", "state": None, "value": None, "changed": None},
        ],
    }
    for private in ("ynthetic", "token", "https:", "invalid", "2026-02-29"):
        assert private not in repr(report) and private not in json.dumps(model)
    assert all("healthReport" not in entry for entry in model.values() if entry is not row)


@pytest.mark.parametrize(("detail", "shown"), [
    ("round-trip 7ms", "round-trip 7ms"), ("200 OK", "200 OK"), ("online", "online"),
    ("HTTP 503", "HTTP 503"), ("timeout", "timeout"), ("7% (critical ≤10%)", "7% (critical ≤10%)"),
    ("humidity: 69.1", "69.1% humidity"), ("temperature: 78.0 (above warning 75)", "Temperature 78.0 (above warning 75)"),
    ("active", "active"), ("ok", "ok"), ("queue_remaining=3", "Queue size 3"),
    ("25 event sensors discovered (15 camera, 10 entry)", "25 event sensors discovered (15 camera, 10 entry)"),
    ("ping timeout (5s)", "ping timeout (5s)"), ("timeout (partial failure)", "timeout (partial failure)"),
    ("synthetic-voice-0.6b-v2 · 18ms", "synthetic-voice-0.6b-v2 · 18ms"),
    ("Newest event 52s ago (binary_sensor.synthetic_door)", "Newest event 52s ago (synthetic door)"),
    ("Error: SyntheticPool(host='192.0.2.7', port=80): [Errno 111] Connection refused", "Error: connection refused"),
    ("12ms https://synthetic.invalid", "12ms …"), ("12ms\n", "12ms"), ("https://synthetic.invalid", None),
    pytest.param("1" * 100000 + "ms", None, id="oversized"), (False, None), ([], None),
])
def test_a_reading_is_what_the_check_wrote_without_addresses(detail: object, shown: str | None) -> None:
    assert _details(_reading(detail=detail))["healthReport"]["results"][0]["value"] == shown


def test_a_fault_carries_the_time_of_its_oldest_failing_result() -> None:
    def since(status: str, *results: dict[str, Any]) -> object:
        raw = {"spa": {"status": status, "last_check": CHECKED, "checks": list(results)}}
        (row,) = checker_rows("critical", compact_checkers(raw), "hc").values()
        return row["healthReport"].get("since")

    def result(status: str, changed: object) -> dict[str, Any]:
        return {"name": "Ping", "status": status, "last_changed": changed}

    # Local wall time at home, in winter and in summer.
    assert since("critical", result("critical", "2026-12-23T09:15:00"), result("warning", "2026-12-23T09:00:00"),
                 result("ok", "2026-12-01T09:00:00")) == 1_798_034_400
    assert since("warning", result("warning", "2026-07-01T09:00:00")) == 1_782_910_800
    # A healthy checker, or one with no usable time, gives none.
    assert since("ok", result("warning", "2026-12-23T09:00:00")) is None
    assert since("critical", result("critical", "yesterday"), result("ok", "2026-12-23T09:00:00")) is None


def test_summary_only_reports_and_invalid_or_contradictory_counts() -> None:
    summary = {"total": 45, "ok": 45, "non_ok": 0}
    assert _details(checks_summary=summary)["healthReport"] == {
        "checked": CHECKED, "total": 45, "passing": 45, "clipped": False, "icon": table._SIGNS["Zigbee"], "results": [],
    }
    bad_counts: tuple[object, ...] = (
        None, [], {"total": True, "ok": 1, "non_ok": 0}, {"total": 5, "ok": 5, "non_ok": 1},
        {"total": 10000, "ok": 9999, "non_ok": 1}, summary,
    )
    for invalid in bad_counts:
        data = _details(_reading(status="critical"), checks_summary=invalid)["healthReport"]
        assert data["total"] is data["passing"] is None
        assert data["results"][0]["state"] == "critical"
    assert "healthReport" not in _details(None, 1, True, "text", last_check=CHECKED + "Z")
    assert "healthReport" not in _details(last_check="2026-02-30T12:00:00")


def test_all_27_reports_are_bounded_before_serialization() -> None:
    result = _reading("Primary Bedroom State", "100 shade batteries reporting normally", status="critical")
    raw = {key: _entry("critical", checks=[result] * 5000, last_check=CHECKED) for key in IDS}
    rows = _health(_model("critical", raw))
    assert len(rows) == 28
    for row in rows.values():
        assert row["healthReport"]["clipped"] and len(row["healthReport"]["results"]) == 20
    # 20 failing results of ordinary length in every row. Nothing on the way to a display limits a snapshot,
    # so this is a measure for each row, and one more checker does not break it.
    assert len(json.dumps(rows, separators=(",", ":"))) < 3_000 * len(rows)


# --- recent transitions and paging status (OP1432) ------------------------------------

def _event(**extra: object) -> dict[str, object]:
    return {
        "timestamp": CHECKED, "check": "Ping", "from_status": "unknown", "to_status": "critical",
        "detail": "https://synthetic.invalid/private", "previous_state_duration_s": 325.7, **extra,
    }


def test_history_keeps_transitions_notes_and_the_current_mute() -> None:
    alerts = [
        _event(check="synthetic_side_door", previous_state_duration_s=True), _event(check="https://synthetic.invalid"),
        _event(timestamp=CHANGED, is_mute_event=True, from_status="unmuted", to_status="muted"),
        _event(is_repair_event=True, from_status="in_progress", to_status="failed"),
        _event(is_note_event=True, check="agent", detail="Restarted the synthetic plug, see http://synthetic.invalid/42"),
        _event(is_note_event=True, check=None, detail="Looks fine"), _event(is_note_event=True), _event(is_note_event=True, detail=7),
        _event(to_status="synthetic"), _event(from_status=[]),
        _event(timestamp="2026-02-29T00:00:00"), None, 10,
    ]
    raw = {"movie_room_sonos": _entry(alert_history=alerts, muted=True, muted_until=CHECKED)}
    model = _model("warning", raw)
    (row,) = _health(model).values()
    data = row["healthReport"]
    assert data["muted"] is True and data["until"] == CHECKED
    assert data["history"] == [
        {"time": CHECKED, "name": "Synthetic side door", "before": "unknown", "after": "critical", "seconds": None},
        {"time": CHECKED, "name": "Check", "before": "unknown", "after": "critical", "seconds": 325},
        {"time": CHECKED, "name": "Auto-repair", "before": "in_progress", "after": "failed", "seconds": 325},
        {"time": CHECKED, "name": "Agent", "note": "Restarted the synthetic plug, see …"},
        {"time": CHECKED, "name": "Note", "note": "Looks fine"},
        # Nothing of these two is for reading.
        *[{"time": CHECKED, "name": "Ping", "note": "Note hidden"}] * 2,
        {"time": CHANGED, "name": "Alerts", "before": "unmuted", "after": "muted", "seconds": 325},
    ]
    assert data["alerts"] == 8
    for private in ("invalid", "movie_room_sonos", "http", "2026-02-29", "private"):
        assert private not in repr(upstream_value(ATTRIBUTE, raw)) and private not in json.dumps(model)
    assert _rows(raw, "unavailable") == {}
    assert _details(muted=False, muted_until=CHECKED)["healthReport"]["until"] is None
    assert _details(muted=True, muted_until="invalid")["healthReport"]["until"] is None
    assert "muted" not in _details(muted="true")["healthReport"]


def test_history_is_limited_across_the_board_before_retention_and_transfer() -> None:
    alerts = [_event(timestamp=CHANGED)] * 5000
    raw = {key: _entry(alert_history=alerts, last_check=CHECKED, muted=False) for key in IDS}
    raw["spa"] = _entry(alert_history=[_event()], last_check=CHECKED, muted=False)
    report = compact_checkers(raw)
    assert report and len(report.history) == 20
    rows = checker_rows("ok", report, "hc")
    assert rows[_by_label(rows)["Spa"]]["healthReport"]["history"][0]["time"] == CHECKED
    assert sum(len(row["healthReport"].get("history", [])) for row in rows.values()) == 20
    baseline = _rows({key: _entry(last_check=CHECKED) for key in IDS})
    assert len(json.dumps(rows)) - len(json.dumps(baseline)) < 4096
    # The sheet can say how many there are in all.
    assert sum(row["healthReport"]["alerts"] for row in rows.values()) == 27 * 50 + 1


# --- rows ------------------------------------------------------------------------------


def test_a_row_is_exactly_the_public_shape() -> None:
    rows = _rows({"mqtt_broker": _entry("critical"), "movie_room_sonos": _entry("unknown")})
    assert list(rows.values()) == [
        {"label": "MQTT Broker", "group": "health", "kind": "dependency", "state": "critical", "attributes": {}},
        {"label": "Movie Room Sonos", "group": "health", "kind": "checker", "state": None, "attributes": {}},
    ]


def test_each_dependency_has_a_drawing_of_its_own() -> None:
    rows = _rows({key: _entry(last_check=CHECKED) for key in IDS})
    icons = {row["label"]: row["healthReport"].get("icon") for row in rows.values()}
    assert {label for label, icon in icons.items() if icon} == DEPENDENCIES
    assert len({icon for icon in icons.values() if icon}) == len(DEPENDENCIES)
    # Path data for a 24-unit grid, and nothing else.
    assert all(re.fullmatch(r"M[0-9a-zA-Z .-]{10,200}", icon) for icon in icons.values() if icon)


def test_reported_names_and_flags_are_never_used() -> None:
    raw = {
        "spa": _entry("ok", name="Synthetic Other Name", is_dependency=True),
        "cloud": _entry("ok", name="synthetic_cloud", is_dependency=False),
    }
    assert [(row["label"], row["kind"]) for row in _rows(raw).values()] == [("Cloud", "dependency"), ("Spa", "checker")]


def test_all_27_rows_carry_nothing_private() -> None:
    rows = _rows(_published(zigbee="critical", fans="warning", ups="degraded", voice="unknown"))
    assert len(rows) == 28
    assert {row["label"] for row in rows.values()} == set(LABELS.values())
    for key, row in rows.items():
        assert ROW_KEY.fullmatch(key) and len(key) <= 40
        assert set(row) == {"label", "group", "kind", "state", "attributes"}
        assert row["group"] == "health" and row["attributes"] == {}
        assert row["state"] in ("ok", "warning", "degraded", "critical", None)
    text = json.dumps(rows)
    for private in PRIVATE:
        assert private not in text
    for checker_id in IDS:
        assert checker_id not in rows


def test_keys_sort_dependencies_first_then_severity_then_label() -> None:
    rows = _rows(_published(
        cloud="warning", zwave="critical", protect="degraded", mqtt_broker="unknown",
        spa="critical", cielo="critical", ups="warning", fans="degraded", voice="unknown",
    ))
    assert list(rows) == sorted(rows)
    shown = [(row["label"], row["state"]) for row in rows.values()]
    assert shown[:5] == [
        ("Z-Wave", "critical"), ("Cloud", "warning"), ("UniFi Protect", "degraded"),
        ("MQTT Broker", None), ("Zigbee", "ok"),
    ]
    assert shown[5:10] == [
        ("Cielo", "critical"), ("Spa", "critical"), ("UPS", "warning"), ("Ceiling Fans", "degraded"), ("Voice", None),
    ]
    rest = [label for label, state in shown[10:]]
    assert rest == sorted(rest, key=str.casefold) and all(state == "ok" for _, state in shown[10:])


def test_a_key_is_stable_for_a_checker_at_a_status() -> None:
    calm = _by_label(_rows(_published()))
    assert calm == _by_label(_rows({checker_id: _entry("ok", error="synthetic other") for checker_id in reversed(IDS)}))
    busy = _by_label(_rows(_published(spa="critical")))
    assert busy["Spa"] != calm["Spa"]
    assert {label: key for label, key in busy.items() if label != "Spa"} == {
        label: key for label, key in calm.items() if label != "Spa"
    }
    # Alone or among 28, a checker at a status has one key.
    assert _by_label(_rows({"spa": _entry("critical")}))["Spa"] == busy["Spa"]


@pytest.mark.parametrize("state", ["ok", "warning", "degraded", "critical", "unknown"])
def test_rows_follow_a_reporting_publisher(state: str) -> None:
    assert len(_rows(_published(), state)) == 28


@pytest.mark.parametrize("state", ["unavailable", "", "OK", "error", "on", None, 1, True])
def test_no_rows_without_a_reporting_publisher(state: object) -> None:
    assert _rows(_published(), state) == {}


def test_rows_need_a_sanitized_report() -> None:
    assert checker_rows("ok", _published(), "hc") == {}  # raw published data is never projected
    assert checker_rows("ok", None, "hc") == {}
    assert checker_rows("ok", compact_checkers(_published()), None) == {}


def test_row_keys_never_equal_a_policy_key() -> None:
    assert row_prefix(["item_001", "health", "hc", "hc00000", "hcab12", "xhc0000"]) == "hc"
    assert row_prefix(["hc0000"]) == "hcx"
    assert row_prefix(["hc1425", "hcx0000"]) == "hcxx"
    taken = ["hc" + "x" * n + "0000" for n in range(35)]
    assert row_prefix(taken) is None  # no key of at most 40 characters is left: no rows
    policy = _policy(_item("hc0424", TEMP, "weather", label="Taken"), _item("hc1425", TEMP, "weather", label="Taken too"))
    assert checker_prefix(policy) == "hcx"
    model = project_view(policy, "home", {PUBLISHER: "ok", TEMP: "20"}, {PUBLISHER: _attrs(_published())})
    assert model["hc0424"]["label"] == "Taken" and model["hc1425"]["label"] == "Taken too"
    rows = _health(model)
    assert len(rows) == 28 and all(key.startswith("hcx") and key not in policy.features for key in rows)


# --- projection ------------------------------------------------------------------------


def test_home_gains_the_rows_and_keeps_the_aggregate() -> None:
    model = _model("ok", _published(zigbee="critical"))
    assert model["health"] == AGGREGATE
    assert model["health_weather"]["state"] == "ok" and model["other_health"]["state"] == "ok"
    rows = _health(model)
    assert len(rows) == 28 and next(iter(rows.values())) == {
        "label": "Zigbee", "group": "health", "kind": "dependency", "state": "critical", "attributes": {},
    }
    assert len(model) == len(_policy().views["home"].features) + 28
    text = json.dumps(rows)
    for private in PRIVATE:
        assert private not in text


def test_the_aggregate_reading_is_unchanged_by_the_rows() -> None:
    plain = project_view(_policy(), "home", {PUBLISHER: "degraded", OTHER: "ok"}, {})
    full = _model("degraded")
    assert {k: v for k, v in full.items() if k in plain} == plain
    assert _health(plain) == {}


@pytest.mark.parametrize("raw", [{}, [], "synthetic", {"synthetic_extra": _entry()}])
def test_invalid_data_leaves_only_the_aggregate(raw: object) -> None:
    model = _model("ok", raw)
    assert model["health"] == AGGREGATE and _health(model) == {}


@pytest.mark.parametrize("state", ["unavailable", None, "error", "OK", "https://synthetic.invalid/private"])
def test_an_unreporting_publisher_has_no_rows(state: str | None) -> None:
    model = _model(state)
    assert _health(model) == {}
    assert model["health"]["state"] is None and model["health_weather"]["state"] is None
    assert model["other_health"]["state"] == "ok"


def test_only_the_publisher_under_home_health_authorises_rows() -> None:
    policy = _policy()
    assert policy.entity_attributes[PUBLISHER] == {ATTRIBUTE}
    assert ATTRIBUTE not in policy.entity_attributes[OTHER]
    assert ATTRIBUTE not in policy.entity_attributes[TEMP]
    assert checker_prefix(policy) == "hc"
    # The same publisher bound only outside Home health keeps and shows nothing.
    data = binding()
    data["views"]["home"].append(_item("health_weather", PUBLISHER, "weather", label="Health elsewhere"))
    elsewhere = load_policy(data)
    assert elsewhere.entity_attributes[PUBLISHER] == frozenset() and checker_prefix(elsewhere) is None
    assert _health(project_view(elsewhere, "home", {PUBLISHER: "ok"}, {PUBLISHER: _attrs(_published())})) == {}
    # Another sensor under Home health, publishing the same shape, shows nothing.
    data = binding()
    data["views"]["home"].append(_item("other_health", OTHER, "health", label="Other health"))
    other = load_policy(data)
    assert checker_prefix(other) is None
    assert _health(project_view(other, "home", {OTHER: "ok"}, {OTHER: _attrs(_published())})) == {}
    # Read-only: no command surface.
    assert policy.actions == {} and policy.allowed_calls == frozenset()


def test_a_room_view_never_sees_the_rows() -> None:
    data = binding()
    data["views"]["home"].append(_item("health", PUBLISHER, "health", label="Health"))
    data["views"]["rooms/shed"].append(_item("room_health", PUBLISHER, "sensors", label="Health"))
    policy = load_policy(data)
    room = project_view(policy, "rooms/shed", {PUBLISHER: "ok"}, {PUBLISHER: _attrs(_published())})
    assert set(room) == {"item_010", "room_health"} and room["room_health"]["attributes"] == {}


# --- live updates and message size -----------------------------------------------------


@async_test
async def test_rows_reach_the_panel_within_the_snapshot_and_patch_sizes() -> None:
    policy = _policy()
    async with Harness(states={PUBLISHER: "ok", OTHER: "ok", TEMP: "20"}, policy=policy) as h:
        h.ha.attributes = {PUBLISHER: _attrs(_published()), OTHER: _attrs(_published())}
        client = await h.client(view="home")
        (snap,) = client.drain()
        model = snap["model"]
        assert model["health"] == AGGREGATE
        rows = _health(model)
        assert len(rows) == 28 and len(model) == len(policy.views["home"].features) + 28
        assert not set(rows) & set(policy.features)
        assert len(json.dumps(rows, separators=(",", ":"))) <= SNAPSHOT_ROWS_BYTES
        text = json.dumps(snap)
        for private in ("ynthetic", "invalid", "repair", "checks", "links", "2026-01-01", ATTRIBUTE):
            assert private not in text
        assert h.gateway.upstream.attributes[PUBLISHER] == {ATTRIBUTE: compact_checkers(_published())}
        assert OTHER not in h.gateway.upstream.attributes or ATTRIBUTE not in h.gateway.upstream.attributes[OTHER]

        async def push(event: dict[str, Any]) -> list[dict[str, Any]]:
            h.ha.push_raw_event(event)
            await h.clock.advance(0)
            return of_type(client.drain(), "diff")

        def change(raw: object) -> dict[str, Any]:
            return {"c": {PUBLISHER: {"+": {"a": {ATTRIBUTE: raw}}}}}

        # One checker changing status is one added and one removed row, nothing else.
        calm = _by_label(rows)
        (diff,) = await push(change(_published(spa="critical")))
        (key,) = diff["changes"]
        assert diff["changes"][key] == {
            "label": "Spa", "group": "health", "kind": "checker", "state": "critical", "attributes": {},
        }
        assert diff["removed"] == [calm["Spa"]] and key != calm["Spa"]
        assert len(json.dumps(diff, separators=(",", ":"))) <= PATCH_BYTES
        # Only private detail changed: the panel model does not change at all.
        churn = _published(spa="critical")
        churn["ups"] = _entry("ok", error="synthetic new error", checks=[])
        assert await push(change(churn)) == []
        # A result update alone refreshes one row. No vendor detail reaches the patch.
        churn["ups"] = _entry("ok", last_check=CHECKED, checks=[_reading("APC 900W Load", "42%")])
        (diff,) = await push(change(churn))
        assert list(diff["changes"]) == [calm["UPS"]] and not diff["removed"]
        assert diff["changes"][calm["UPS"]]["healthReport"]["results"][0]["value"] == "42%"
        churn["ups"] = _entry("ok", last_check=CHECKED, checks=[_reading("APC 900W Load", "http://synthetic.invalid")])
        (diff,) = await push(change(churn))
        assert diff["changes"][calm["UPS"]]["healthReport"]["results"][0]["value"] is None
        assert "synthetic" not in json.dumps(diff)
        # Invalid data removes every row and leaves the aggregate.
        (diff,) = await push(change("synthetic"))
        assert diff["changes"] == {} and len(diff["removed"]) == 28
        (diff,) = await push(change(_published()))
        assert set(diff["changes"]) == set(calm.values()) and diff["removed"] == []
        # A removed attribute removes the rows.
        (diff,) = await push({"c": {PUBLISHER: {"-": {"a": [ATTRIBUTE]}}}})
        assert diff["changes"] == {} and sorted(diff["removed"]) == sorted(calm.values())
        (diff,) = await push(change(_published()))
        assert len(diff["changes"]) == 28
        # An unavailable publisher has no rows; the aggregate reads as no state.
        (diff,) = await push({"c": {PUBLISHER: {"+": {"s": "unavailable"}}}})
        assert diff["changes"]["health"]["state"] is None and len(diff["removed"]) == 28
        # The warm-up state after a restart still lists what has reported.
        (diff,) = await push({"c": {PUBLISHER: {"+": {"s": "unknown", "a": _attrs({"zigbee": _entry("ok")})}}}})
        assert [row["label"] for key, row in diff["changes"].items() if key != "health"] == ["Zigbee"]


@async_test
async def test_a_room_display_gets_no_rows() -> None:
    data = binding()
    data["views"]["home"].append(_item("health", PUBLISHER, "health", label="Health"))
    data["views"]["rooms/shed"].append(_item("room_health", PUBLISHER, "sensors", label="Health"))
    async with Harness(states={PUBLISHER: "ok"}, policy=load_policy(data)) as h:
        h.ha.attributes = {PUBLISHER: _attrs(_published())}
        client = await h.client(view="rooms/shed")
        (snap,) = client.drain()
        assert set(snap["model"]) == {"item_010", "room_health"}


# --- the controller's heartbeat ----------------------------------------------------------

BEAT = "input_datetime.synthetic_beat"


@pytest.mark.parametrize(
    ("state", "changed", "moment"),
    [
        ("2031-01-01 00:00:00", None, "2031-01-01T05:00:00+00:00"),
        ("2031-07-01 00:00:00", None, "2031-07-01T04:00:00+00:00"),
        # Autumn runs one hour twice. Without the time of the change it is the first.
        ("2026-11-01 01:35:00", None, "2026-11-01T05:35:00+00:00"),
        ("2026-11-01 01:35:00", "2026-11-01T05:35:00+00:00", "2026-11-01T05:35:00+00:00"),
        ("2026-11-01 01:35:00", "2026-11-01T06:34:54+00:00", "2026-11-01T05:35:00+00:00"),
        ("2026-11-01 01:35:00", "2026-11-01T06:34:55+00:00", "2026-11-01T06:35:00+00:00"),
        ("2026-11-01 01:35:00", "2026-11-01T06:35:01+00:00", "2026-11-01T06:35:00+00:00"),
        ("2026-11-01 02:00:00", "2026-11-01T07:00:00+00:00", "2026-11-01T07:00:00+00:00"),
        # Home Assistant started later and took the old state over. The state itself counts.
        ("2031-01-01 00:00:00", "2031-01-01T06:00:00+00:00", "2031-01-01T05:00:00+00:00"),
        ("2031-03-09 02:30:00", None, None),  # The clock skips this one.
        *((state, None, None) for state in (
            None, 5, "", "garbled", "2031-02-29 12:00:00", "2031-04-31 12:00:00", "2031-12-30 24:00:00", "2031-12-30 21:60:00",
            "2031-12-30 21:00:60", "2031-12-31", "23:58:00", "2031-12-31T23:58:00", "2031-12-31 23:58:00Z", "2031-12-31 23:58:00\n",
            "1931-12-31 23:58:00",
        )),
    ],
)
def test_the_heartbeat_is_read_as_the_wall_time_of_the_home(state: object, changed: str | None, moment: str | None) -> None:
    def seconds(text: str | None) -> int | None:
        return None if text is None else int(datetime.fromisoformat(text).timestamp())

    assert table.beat_seconds(state, seconds(changed)) == seconds(moment)


@async_test
async def test_the_panel_gets_the_moment_of_the_heartbeat() -> None:
    data = binding()
    data["views"]["home"].append(_item("beat", BEAT, "health", label="Heartbeat"))
    data["views"]["home"].append(_item("backup", "input_datetime.synthetic_backup", "timers", label="Backup"))
    data["views"]["rooms/shed"].append(_item("room_beat", BEAT, "sensors", label="Heartbeat"))
    policy = load_policy(data)
    assert policy.last_changed_entities == {BEAT}
    first, second = 1_793_511_300, 1_793_514_900  # 01:35 and, an hour later, 01:35 again
    async with Harness(states={BEAT: "2026-11-01 01:34:00", "input_datetime.synthetic_backup": "2026-11-01 01:34:00"}, policy=policy) as h:
        h.ha.last_changed = {BEAT: first - 60}
        client = await h.client(view="home")
        (snap,) = client.drain()
        assert snap["model"]["beat"]["beat"] == first - 60 and "beat" not in snap["model"]["backup"]

        async def push(state: str, changed: float) -> dict[str, Any]:
            h.ha.push_raw_event({"c": {BEAT: {"+": {"s": state, "lc": changed}}}})
            await h.clock.advance(1)
            row: dict[str, Any] = h.gateway.project("home")["beat"]
            return row

        assert (await push("2026-11-01 01:35:00", first + 0.4))["beat"] == first
        # The same wall time an hour later is a new report.
        await push("2026-11-01 01:34:00", second - 59.6)
        assert (await push("2026-11-01 01:35:00", second + 0.4))["beat"] == second
        lost = await push("unavailable", second + 90)
        assert lost["state"] is None and "beat" not in lost
        assert "beat" not in await push("garbled", second + 91)
        assert "beat" not in h.gateway.project("rooms/shed")["room_beat"]
