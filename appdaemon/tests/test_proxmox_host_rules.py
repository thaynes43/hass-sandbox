"""When a Proxmox host may be power cycled, and when never (proxmox_host_checker/rules.py)."""

from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

_repo_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_repo_root / "apps"))
sys.path.insert(0, str(_repo_root))

from health_checks.checker_apps.proxmox_host_checker import rules
from providers.prometheus import Series

NOW = 1_800_000_000.0
OTHERS = ("twin-top", "twin-bottom")
OWN_OSDS = ("osd.6", "osd.7")


def node(name: str, values, *, newest_age: float = 20, step: float = 60, **labels) -> Series:
    """One pve_up series. *values* are oldest first, one a minute, the last one *newest_age* seconds old."""
    last = NOW - newest_age
    count = len(values)
    return Series(
        labels={"id": f"node/{name}", **labels},
        samples=tuple((last - step * (count - 1 - i), float(v)) for i, v in enumerate(values)),
    )


def metric(name: str, value: float, *, age: float = 10, **labels) -> Series:
    return Series(labels={"__name__": name, **labels}, samples=((NOW - age, float(value)),))


def ceph(health: float = 0, down=(), out=(), osds=(1, 2, 6, 7, 12), age: float = 10) -> list[Series]:
    found = [metric("ceph_health_status", health, age=age)]
    for number in osds:
        name = f"osd.{number}"
        found.append(metric("ceph_osd_up", 0 if name in down else 1, age=age, ceph_daemon=name))
        found.append(metric("ceph_osd_in", 0 if name in out else 1, age=age, ceph_daemon=name))
    return found


class TestTheHostItself:
    def test_online(self):
        seen = rules.node_status([node("pve04", [1, 1, 1])], "pve04", NOW)
        assert seen.state == "online"
        assert seen.newest == NOW - 20

    def test_offline_since_the_first_zero_of_the_unbroken_run(self):
        seen = rules.node_status([node("pve04", [0, 0, 1, 0, 0, 0])], "pve04", NOW)
        assert seen.state == "offline"
        assert seen.since == NOW - 20 - 120
        assert seen.samples == 3

    @pytest.mark.parametrize(
        "series",
        [
            pytest.param([], id="no data at all"),
            pytest.param([node("twin-top", [0, 0, 0])], id="the host is missing from the answer"),
            pytest.param([node("pve04", [])], id="a series without values"),
            pytest.param([node("pve04", [0, 0, 0], newest_age=151)], id="old data"),
            pytest.param([node("pve04", [0, 0, 0], newest_age=-60)], id="a value from the future"),
            pytest.param([node("pve04", [0, 0, math.nan])], id="not a number"),
            pytest.param([node("pve04", [0, 0, 0.5])], id="neither 0 nor 1"),
        ],
    )
    def test_anything_doubtful_is_unknown_and_never_offline(self, series):
        seen = rules.node_status(series, "pve04", NOW)
        assert seen.state == "unknown"
        assert seen.detail

    def test_a_hole_in_the_data_starts_the_outage_again(self):
        """Nobody knows what the host did in the hole, so it does not count as offline time."""
        before = node("pve04", [0] * 20, newest_age=20 + 60 + 151)
        after = node("pve04", [0, 0])
        seen = rules.node_status([Series(after.labels, before.samples + after.samples)], "pve04", NOW)
        assert seen.state == "offline"
        assert seen.since == NOW - 20 - 60

    def test_one_missed_scrape_is_not_a_hole(self):
        whole = node("pve04", [0] * 10)
        seen = rules.node_status([Series(whole.labels, whole.samples[:4] + whole.samples[5:])], "pve04", NOW)
        assert seen.since == NOW - 20 - 9 * 60

    def test_a_doubtful_value_ends_the_run_too(self):
        seen = rules.node_status([node("pve04", [0, 0, math.nan, 0, 0])], "pve04", NOW)
        assert seen.state == "offline"
        assert seen.since == NOW - 20 - 60

    def test_two_exporters_that_disagree_mean_online(self):
        seen = rules.node_status(
            [node("pve04", [0, 0, 0], instance="a"), node("pve04", [1, 1, 1], instance="b")], "pve04", NOW
        )
        assert seen.state == "online"

    def test_an_ended_series_counts_for_the_past_and_not_for_now(self):
        """The exporter restarted under another instance label in the middle of the outage."""
        seen = rules.node_status(
            [node("pve04", [1, 0, 0, 0], newest_age=200, instance="a"), node("pve04", [0, 0], instance="b")],
            "pve04",
            NOW,
        )
        assert seen.state == "offline"
        assert seen.since == NOW - 200 - 120


class TestTheOtherNodes:
    def test_all_online(self):
        series = [node("pve04", [0]), node("twin-top", [1]), node("twin-bottom", [1])]
        assert rules.other_nodes_hold(series, "pve04", OTHERS, NOW) == []

    @pytest.mark.parametrize(
        "second",
        [
            pytest.param([node("twin-bottom", [0])], id="offline"),
            pytest.param([], id="missing"),
            pytest.param([node("twin-bottom", [1], newest_age=151)], id="old"),
            pytest.param([node("twin-bottom", [math.nan])], id="not a number"),
            pytest.param([node("twin-bottom", [1], instance="a"), node("twin-bottom", [0], instance="b")], id="disputed"),
        ],
    )
    def test_one_that_is_not_surely_online_holds_and_is_named(self, second):
        held = rules.other_nodes_hold([node("pve04", [0]), node("twin-top", [1]), *second], "pve04", OTHERS, NOW)
        assert len(held) == 1
        assert "twin-bottom" in held[0]

    def test_a_node_nobody_configured_counts_as_well(self):
        series = [node("twin-top", [1]), node("twin-bottom", [1]), node("new-node", [0])]
        assert "new-node" in rules.other_nodes_hold(series, "pve04", OTHERS, NOW)[0]


class TestCeph:
    def test_only_the_hosts_own_disks_down(self):
        assert rules.ceph_hold(ceph(1, down=("osd.6", "osd.7")), OWN_OSDS, NOW) == []

    def test_a_long_dead_disk_that_is_out_does_not_count(self):
        assert rules.ceph_hold(ceph(1, down=("osd.6", "osd.12"), out=("osd.12",)), OWN_OSDS, NOW) == []

    def test_a_disk_down_elsewhere_that_is_not_out_holds(self):
        held = rules.ceph_hold(ceph(1, down=("osd.6", "osd.1")), OWN_OSDS, NOW)
        assert len(held) == 1
        assert "osd.1" in held[0]

    def test_health_error_holds(self):
        assert "error" in rules.ceph_hold(ceph(2), OWN_OSDS, NOW)[0]

    @pytest.mark.parametrize(
        "series",
        [
            pytest.param([], id="no data"),
            pytest.param(ceph(age=151), id="old data"),
            pytest.param(ceph(3), id="a health value nobody knows"),
            pytest.param(ceph(math.nan), id="health is not a number"),
            pytest.param(ceph()[1:], id="no health"),
            pytest.param(ceph()[:1], id="no disks"),
            pytest.param(ceph(osds=(1, 2, 12)), id="the host's own disks are missing: the list is wrong"),
            pytest.param(ceph(osds=(6, 7)), id="no disk elsewhere: where are the copies?"),
            pytest.param([s for s in ceph() if s.labels.get("ceph_daemon") != "osd.1" or s.labels["__name__"] != "ceph_osd_in"], id="up without in"),
            pytest.param([s for s in ceph() if s.labels.get("ceph_daemon") != "osd.1" or s.labels["__name__"] != "ceph_osd_up"], id="in without up"),
        ],
    )
    def test_missing_or_doubtful_data_holds(self, series):
        assert rules.ceph_hold(series, OWN_OSDS, NOW)

    def test_every_disk_elsewhere_down_and_out_holds(self):
        """All out is allowed disk by disk, but then no copy is left anywhere else."""
        gone = ("osd.1", "osd.2", "osd.12")
        assert rules.ceph_hold(ceph(1, down=gone, out=gone), OWN_OSDS, NOW)

    def test_one_old_disk_value_holds(self):
        series = ceph() + [metric("ceph_osd_up", 1, age=200, ceph_daemon="osd.3"), metric("ceph_osd_in", 1, age=200, ceph_daemon="osd.3")]
        assert "osd.3" in rules.ceph_hold(series, OWN_OSDS, NOW)[0]

    def test_the_series_of_a_manager_that_has_gone_do_not_count(self):
        old = [Series({**s.labels, "instance": "before"}, ((NOW - 200, 0.0),)) for s in ceph()[1:]]
        assert rules.ceph_hold(ceph() + old, OWN_OSDS, NOW) == []

    @pytest.mark.parametrize("worse", [metric("ceph_health_status", 2, age=40), metric("ceph_osd_up", 0, age=40, ceph_daemon="osd.1")])
    def test_of_two_managers_the_worse_one_counts(self, worse):
        assert rules.ceph_hold(ceph() + [worse], OWN_OSDS, NOW)


class TestTheLimits:
    def hold(self, *ages_h: float) -> str:
        return rules.limit_hold([int(NOW - age * 3600) for age in ages_h], NOW, 6 * 3600, 2)

    def test_no_attempt_yet(self):
        assert self.hold() == ""

    def test_less_than_six_hours_after_the_last_one(self):
        assert "6 h" in self.hold(5.9)

    def test_six_hours_later_a_second_one_is_allowed(self):
        assert self.hold(6.1) == ""

    def test_not_a_third_one_in_a_day(self):
        assert "24 h" in self.hold(23.9, 7)

    def test_the_day_moves_on(self):
        assert self.hold(24.1, 7) == ""

    def test_an_attempt_in_the_future_holds(self):
        """The clock was set back: better no power cycle than a second one too early."""
        assert self.hold(-3)


def test_the_night_of_25_december_2026():
    """What Prometheus really had at 04:18 UTC, twenty minutes after pve04 hung: a clear case."""
    now = 1798172280.0
    times = [1798170793.647 + 60 * i for i in range(25)]
    nodes = [
        Series({"id": f"node/{name}"}, tuple((at, 0.0 if name == "pve04" and i >= 3 else 1.0) for i, at in enumerate(times)))
        for name in ("HaynesIntelligence", "pve-filet02", "pve04", "twin-bottom", "twin-top")
    ]
    storage = [Series({"__name__": "ceph_health_status"}, ((now - 12, 0.0),))]
    for osd in [1, 3, 6, 7, 8, 9, *range(12, 38)]:
        for name in ("ceph_osd_up", "ceph_osd_in"):
            storage.append(Series({"__name__": name, "ceph_daemon": f"osd.{osd}"}, ((now - 12, 0.0 if osd == 12 else 1.0),)))

    seen = rules.node_status(nodes, "pve04", now)
    assert (seen.state, seen.since) == ("offline", 1798170973.647)
    others = ("twin-top", "twin-bottom", "HaynesIntelligence", "pve-filet02")
    assert rules.other_nodes_hold(nodes, "pve04", others, now) == []
    assert rules.ceph_hold(storage, OWN_OSDS, now) == []
