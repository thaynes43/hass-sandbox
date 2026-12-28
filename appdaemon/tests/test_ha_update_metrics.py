"""Unit tests for HaUpdateMetrics: one answer of Home Assistant in, Prometheus series out.

Every test reads the registry that ``/metrics`` serves, so a value that should be gone is really gone.
"""

from __future__ import annotations

import asyncio
import importlib
import json
import re
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import jinja2
import pytest
import yaml

mock_hass = MagicMock()
mock_hass.Hass = type("_MockHass", (), {"__init__": lambda self, *a, **kw: None})
sys.modules["hassapi"] = mock_hass

_repo_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_repo_root))
sys.path.insert(0, str(_repo_root / "apps"))

import ha_update_metrics.ha_update_metrics as module  # noqa: E402
from ha_update_metrics.ha_update_metrics import READ_TEMPLATE, HaUpdateMetrics  # noqa: E402
from providers.metrics.health_metrics import HealthMetrics  # noqa: E402

NOW = 1_800_000_000.0
BACKUP = "2027-01-15T03:30:00+00:00"
BACKUP_AT = 1_799_983_800.0


def _row(entity_id, state="off", integration="alpha", installed=None, latest=None):
    return [f"update.{entity_id}", state, integration, installed, latest]


def _answer(**changes):
    """A house where all sources answer."""
    answer = {
        "updates": [
            _row("card_a", "on", "alpha", "v1.0", "v1.1"),
            _row("card_b"),
            _row("switch_a", "on", "beta", "2.0", "2.2"),
            _row("plug_a", "off", "gamma"),
            _row("plug_b", "unavailable", "gamma"),
        ],
        "backup": BACKUP,
        "zwave": ["alive", "alive", "asleep", "dead"],
        "zigbee": {"remaining": "3", "installing": {"device": "Lamp A"}, "retrying": "1", "no_image": "0",
                   "devices": "12", "paused": "false", "device_list": "home assistant"},
        "esphome": [["Proxy A", "2026.5.2 (2026-06-04 14:24:12 -0400)"], ["Door A", "2.5i (ESPHome 2025.7.1)"]],
    }
    return {**answer, **changes}


class House:
    """The app, what Home Assistant answers it, and what Prometheus then sees."""

    def __init__(self, monkeypatch, **args):
        self.now = NOW
        self.registry = HealthMetrics()
        monkeypatch.setattr(module, "get_metrics", lambda: self.registry)
        monkeypatch.setattr(module.time, "time", lambda: self.now)
        self.app = HaUpdateMetrics.__new__(HaUpdateMetrics)
        self.app.args = args
        self.app.log = MagicMock()
        self.app.run_every = MagicMock()
        self.app.initialize()

    def reads(self, answer):
        """One turn of the timer. *answer* is a document, the raw answer, or an error."""
        if isinstance(answer, dict):
            answer = json.dumps(answer)
        self.app.render_template = AsyncMock(
            side_effect=answer if isinstance(answer, Exception) else None, return_value=answer
        )
        asyncio.run(self.app._read({}))

    def series(self, name):
        """{label values without the id: value} of one metric; {} when it has no series."""
        found = {}
        for metric in self.registry.registry.collect():
            for sample in metric.samples:
                if sample.name == f"appdaemon_health_custom_{name}":
                    labels = dict(sample.labels)
                    assert labels.pop("checker_id") == "ha_updates"
                    found[tuple(labels.values())] = sample.value
        return found

    def value(self, name):
        return self.series(name).get(())

    def logged(self, level):
        return [call.args[0] for call in self.app.log.call_args_list if call.kwargs.get("level") == level]


@pytest.fixture
def house(monkeypatch):
    return House(monkeypatch)


VALUES = (
    "updates_pending", "update_entities", "update_entities_unavailable", "update_pending_info",
    "backup_last_success_timestamp_seconds", "zwave_nodes", "zigbee_firmware_queue", "zigbee_firmware_devices",
    "zigbee_firmware_paused", "esphome_devices", "esphome_devices_unreadable", "esphome_device_info",
)
SOURCES = ("updates", "backup", "zwave", "zigbee", "esphome")


def test_normal_values(house):
    house.reads(_answer())

    assert house.series("updates_pending") == {("alpha",): 1, ("beta",): 1, ("gamma",): 0}
    assert house.series("update_entities") == {("alpha",): 2, ("beta",): 1, ("gamma",): 2}
    assert house.series("update_entities_unavailable") == {("alpha",): 0, ("beta",): 0, ("gamma",): 1}
    assert house.series("backup_last_success_timestamp_seconds") == {(): BACKUP_AT}
    assert house.series("zwave_nodes") == {
        ("alive",): 2, ("asleep",): 1, ("awake",): 0, ("dead",): 1, ("unavailable",): 0,
    }
    assert house.series("zigbee_firmware_queue") == {
        ("remaining",): 3, ("installing",): 1, ("retrying",): 1, ("no_image",): 0,
    }
    assert house.value("zigbee_firmware_devices") == 12
    assert house.value("zigbee_firmware_paused") == 0
    assert house.series("source_readable") == {(source,): 1 for source in SOURCES}
    assert house.value("last_read_timestamp_seconds") == NOW
    assert house.logged("WARNING") == []


def test_versions_carry_their_labels(house):
    house.reads(_answer())
    text = house.registry.render()
    assert (
        'appdaemon_health_custom_update_pending_info{checker_id="ha_updates",entity_id="update.card_a",'
        'installed_version="v1.0",integration="alpha",latest_version="v1.1"} 1.0'
    ) in text
    assert (
        'appdaemon_health_custom_esphome_device_info{checker_id="ha_updates",device="Door A",'
        'project_version="2.5i",version="2025.7.1"} 1.0'
    ) in text
    assert (
        'appdaemon_health_custom_esphome_device_info{checker_id="ha_updates",device="Proxy A",'
        'project_version="",version="2026.5.2"} 1.0'
    ) in text


class TestUnavailableEntities:
    @pytest.mark.parametrize("state", ["unavailable", "unknown"])
    def test_a_silent_integration_has_no_pending_count(self, house, state):
        """Nobody can say whether an update waits there, so it must not say 0."""
        house.reads(_answer(updates=[_row("a", state), _row("b", state), _row("c", "off", "beta")]))
        assert house.series("updates_pending") == {("beta",): 0}
        assert house.series("update_entities") == {("alpha",): 2, ("beta",): 1}
        assert house.series("update_entities_unavailable") == {("alpha",): 2, ("beta",): 0}

    def test_an_integration_that_goes_silent_loses_its_count(self, house):
        house.reads(_answer())
        house.reads(_answer(updates=[_row("card_a", "unavailable"), _row("card_b", "unavailable")]))
        assert house.series("updates_pending") == {}
        assert house.series("update_pending_info") == {}

    def test_no_update_entities_at_all_is_not_zero(self, house):
        """What Home Assistant says while it starts."""
        house.reads(_answer(updates=[]))
        assert house.series("updates_pending") == {}
        assert house.series("source_readable")[("updates",)] == 0

    def test_an_entity_without_an_integration_still_counts(self, house):
        house.reads(_answer(updates=[_row("a", "on", None)]))
        assert house.series("updates_pending") == {("none",): 1}


class TestBackup:
    @pytest.mark.parametrize("state", ["unknown", "unavailable", "", None])
    def test_a_missing_sensor_has_no_age_and_is_named(self, house, state):
        house.reads(_answer(backup=state))
        assert house.series("backup_last_success_timestamp_seconds") == {}
        assert house.series("source_readable") == {(source,): source != "backup" for source in SOURCES}
        assert house.series("updates_pending"), "the other sources must not suffer"
        assert "backup" in house.logged("WARNING")[0]

    def test_a_sensor_that_disappears_takes_the_old_time_with_it(self, house):
        house.reads(_answer())
        house.reads(_answer(backup="unknown"))
        assert house.series("backup_last_success_timestamp_seconds") == {}


class TestZWave:
    def test_no_dead_node_is_a_real_zero(self, house):
        house.reads(_answer(zwave=["alive", "awake"]))
        assert house.series("zwave_nodes")[("dead",)] == 0

    def test_nodes_that_cannot_be_read_show_beside_the_dead_ones(self, house):
        house.reads(_answer(zwave=["dead", "unavailable", "unknown"]))
        assert house.series("zwave_nodes")[("dead",)] == 1
        assert house.series("zwave_nodes")[("unavailable",)] == 2

    @pytest.mark.parametrize("states", [[], ["unavailable", "unknown"]])
    def test_without_any_status_there_is_no_dead_count(self, house, states):
        house.reads(_answer(zwave=states))
        assert house.series("zwave_nodes") == {}
        assert house.series("source_readable")[("zwave",)] == 0


class TestZigbeeQueue:
    def _reads(self, house, **changes):
        house.reads(_answer(zigbee={**_answer()["zigbee"], **changes}))

    @pytest.mark.parametrize("changes", [
        {"device_list": "stale (Zigbee2MQTT device list unavailable from Home Assistant)"},
        {"device_list": "none"},
        {"device_list": None},
        {"remaining": "unknown"},
        {"retrying": None},
        {"installing": None},
        {"paused": None},
    ])
    def test_a_queue_that_cannot_be_trusted_has_no_numbers(self, house, changes):
        self._reads(house, **changes)
        for name in ("zigbee_firmware_queue", "zigbee_firmware_devices", "zigbee_firmware_paused"):
            assert house.series(name) == {}
        assert house.series("source_readable")[("zigbee",)] == 0

    def test_idle_and_paused(self, house):
        self._reads(house, remaining="0", installing={}, retrying="0", paused="true")
        assert set(house.series("zigbee_firmware_queue").values()) == {0}
        assert house.value("zigbee_firmware_paused") == 1


class TestEsphome:
    def test_no_devices_is_not_zero_devices(self, house):
        """An integration that is not loaded looks the same as one without devices."""
        house.reads(_answer(esphome=[]))
        for name in ("esphome_devices", "esphome_devices_unreadable", "esphome_device_info"):
            assert house.series(name) == {}
        assert house.series("source_readable")[("esphome",)] == 0

    @pytest.mark.parametrize("sw_version", [None, "", "garbage"])
    def test_a_device_without_a_version_is_counted_as_unreadable(self, house, sw_version):
        house.reads(_answer(esphome=[["Proxy A", sw_version], ["Proxy B", "2026.9.0-dev20260901"]]))
        assert house.value("esphome_devices") == 2
        assert house.value("esphome_devices_unreadable") == 1
        assert list(house.series("esphome_device_info")) == [("Proxy B", "", "2026.9.0-dev20260901")]

    def test_a_flashed_device_has_one_version(self, house):
        house.reads(_answer(esphome=[["Proxy A", "2026.5.2 (x)"]]))
        house.reads(_answer(esphome=[["Proxy A", "2026.12.2 (x)"]]))
        assert list(house.series("esphome_device_info")) == [("Proxy A", "", "2026.12.2")]


class TestSeriesBound:
    def test_at_most_max_listed_series_and_the_count_stays_true(self, monkeypatch):
        house = House(monkeypatch, max_listed=5)
        updates = [_row(f"card_{n:03}", "on", "alpha", "1", "2") for n in reversed(range(40))]
        house.reads(_answer(
            updates=updates, esphome=[[f"Proxy {n:03}", "2026.5.2 (x)"] for n in range(40)],
        ))
        assert [labels[0] for labels in house.series("update_pending_info")] == [
            f"update.card_{n:03}" for n in range(5)
        ]
        assert house.series("updates_pending") == {("alpha",): 40}
        assert len(house.series("esphome_device_info")) == 5
        assert house.value("esphome_devices") == 40

    def test_the_default_bound_is_50(self, house):
        house.reads(_answer(updates=[_row(f"card_{n:03}", "on") for n in range(120)]))
        assert len(house.series("update_pending_info")) == 50
        assert house.series("updates_pending") == {("alpha",): 120}

    def test_an_installed_update_leaves_and_a_newer_one_replaces(self, house):
        house.reads(_answer(updates=[_row("a", "on", "alpha", "1", "2"), _row("b", "on", "alpha", "1", "2")]))
        house.reads(_answer(updates=[_row("a", "on", "alpha", "1", "3"), _row("b")]))
        assert list(house.series("update_pending_info")) == [("update.a", "1", "alpha", "3")]

    def test_a_long_version_is_cut(self, house):
        house.reads(_answer(updates=[_row("a", "on", "alpha", "x" * 500, "2")]))
        ((_, installed, _, _),) = house.series("update_pending_info")
        assert len(installed) == 64


class TestFailedRead:
    @pytest.mark.parametrize("answer", [None, "", "Internal Server Error", "[1]", RuntimeError("gone")])
    def test_no_value_survives_and_the_time_of_the_last_reading_does(self, house, answer):
        house.reads(_answer())
        house.now += 600
        house.reads(answer)
        assert {name: house.series(name) for name in VALUES} == {name: {} for name in VALUES}
        assert house.series("source_readable") == {(source,): 0 for source in SOURCES}
        assert house.value("last_read_timestamp_seconds") == NOW

    def test_a_stopped_app_leaves_only_the_time_of_its_last_reading(self, house):
        """The exporter belongs to the process and keeps what nobody removes."""
        house.reads(_answer())
        house.now += 600
        house.app.terminate()
        assert {name: house.series(name) for name in VALUES} == {name: {} for name in VALUES}
        assert set(house.series("source_readable").values()) == {0}
        assert house.value("last_read_timestamp_seconds") == NOW

    def test_it_comes_back(self, house):
        house.reads(None)
        assert house.series("last_read_timestamp_seconds") == {}, "never read is not 1970"
        house.now += 600
        house.reads(_answer())
        assert house.value("last_read_timestamp_seconds") == NOW + 600
        assert house.series("updates_pending")

    def test_the_log_shows_the_kind_of_error_only(self, house):
        house.reads(RuntimeError("http://user:pass@ha:8123"))
        assert not any("ha:8123" in line for line in house.logged("WARNING"))

    def test_one_odd_source_does_not_take_the_others(self, house):
        house.reads(_answer(updates=[["short row"]]))
        assert house.series("updates_pending") == {}
        assert house.series("source_readable") == {(source,): source != "updates" for source in SOURCES}


def test_an_answer_that_appdaemon_parsed_already(house):
    house.app.render_template = AsyncMock(return_value=_answer())
    asyncio.run(house.app._read({}))
    assert house.series("updates_pending")


def test_an_unchanged_reading_is_logged_once(house):
    house.reads(_answer())
    lines = house.app.log.call_count
    house.now += 600
    house.reads(_answer())
    assert house.app.log.call_count == lines
    house.reads(_answer(zwave=["dead", "dead"]))
    assert house.app.log.call_count == lines + 1


def test_one_render_every_ten_minutes(monkeypatch):
    house = House(monkeypatch)
    house.app.run_every.assert_called_once_with(house.app._read, "now+120", 600)
    house.reads(_answer())
    assert house.app.render_template.await_count == 1


def test_the_template_renders_to_what_the_app_reads(monkeypatch):
    """The real template with stand-ins for Home Assistant's functions. Names need escaping, versions only when on."""
    house = House(monkeypatch, backup_entity="sensor.last_backup", zigbee_queue_entity="sensor.queue")
    attributes = {
        "update.a": {"installed_version": "1", "latest_version": "2"},
        "update.b": {"installed_version": "3", "latest_version": "3"},
        "sensor.queue": {"in_flight": {}, "cooldown_count": "0", "skipped_no_image_count": "0",
                         "z2m_devices_known": "4", "paused": "true", "identity_source": "home assistant"},
    }
    state = {"sensor.last_backup": BACKUP, "sensor.queue": "2", "sensor.door_node_status": "dead"}

    class States(dict):
        def __call__(self, entity_id):
            return state.get(entity_id, "unknown")

    states = States(update=[
        type("State", (), {"entity_id": "update.a", "state": "on"}),
        type("State", (), {"entity_id": "update.b", "state": "off"}),
    ])
    devices = {"d1": {"name": 'Proxy "A"', "name_by_user": None, "sw_version": "2026.5.2 (x)"}}
    environment = jinja2.Environment()
    environment.filters.update(
        to_json=json.dumps, states=states,
        device_id=lambda entity_id: None if entity_id.endswith("_orphan") else "d1",
    )
    environment.tests["match"] = lambda value, pattern: re.match(pattern, value) is not None
    text = environment.from_string(house.app._template).render(
        states=states,
        state_attr=lambda entity_id, name: attributes.get(entity_id, {}).get(name),
        config_entry_id=lambda entity_id: "entry" if entity_id == "update.a" else None,
        config_entry_attr=lambda entry, name: "alpha",
        integration_entities=lambda domain: {
            "zwave_js": ["sensor.door_node_status", "sensor.door_battery", "switch.door_node_status"],
            "esphome": ["sensor.x", "sensor.y", "sensor.z_orphan"],
        }[domain],
        device_attr=lambda device, name: devices[device][name],
    )

    assert json.loads(text) == {
        "updates": [["update.a", "on", "alpha", "1", "2"], ["update.b", "off", None, None, None]],
        "backup": BACKUP,
        "zwave": ["dead"],
        "zigbee": {"remaining": "2", "installing": {}, "retrying": "0", "no_image": "0", "devices": "4",
                   "paused": "true", "device_list": "home assistant"},
        "esphome": [['Proxy "A"', "2026.5.2 (x)"]],
    }
    house.reads(text)
    assert set(house.series("source_readable").values()) == {1}


def test_the_template_only_reads():
    assert "service" not in READ_TEMPLATE


def test_the_production_entry():
    config = yaml.safe_load((_repo_root / "apps" / "apps-prod.yaml").read_text())
    (entry,) = [app for app in config.values() if str(app.get("module", "")).startswith("ha_update_metrics.")]
    assert getattr(importlib.import_module(entry["module"]), entry["class"]) is HaUpdateMetrics
    assert entry["disable"] is True, "the image build strips it"
    # No health checker: no tile, no overall status, no watchdog and so no page.
    assert "checker_id" not in entry
    assert entry["metrics_id"] not in {app.get("checker_id") for app in config.values()}
