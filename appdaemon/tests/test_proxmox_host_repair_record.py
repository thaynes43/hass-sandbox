"""The kept record of power cycles (proxmox_host_checker/repair_record.py)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_repo_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_repo_root / "apps"))
sys.path.insert(0, str(_repo_root))

from health_checks.checker_apps.proxmox_host_checker.repair_record import MAX_LENGTH, RepairRecord

NOW = 1_800_000_000


def test_it_reads_what_it_wrote():
    for record in (
        RepairRecord(),
        RepairRecord().begin(NOW),
        RepairRecord().begin(NOW).cut(NOW + 2),
        RepairRecord().begin(NOW).release(),
        RepairRecord().begin(NOW).powered(NOW + 60),
        RepairRecord().begin(NOW).powered(NOW + 60).failed(NOW + 960),
        RepairRecord().begin(NOW).powered(NOW + 60).over(),
        RepairRecord().begin(NOW).powered(NOW + 60, seen=False),
        RepairRecord().cancel(NOW),
    ):
        assert RepairRecord.decode(record.encode()) == record


def test_the_phases_of_one_power_cycle():
    armed = RepairRecord().begin(NOW)
    assert (armed.phase, armed.at, armed.attempts) == ("armed", NOW, (NOW,))
    started = armed.cut(NOW + 2)
    assert (started.phase, started.at, started.attempts) == ("cut", NOW + 2, (NOW,))
    on = started.powered(NOW + 60)
    assert (on.phase, on.at, on.attempts) == ("wait", NOW + 60, (NOW,))
    unseen = started.powered(NOW + 60, seen=False)
    assert unseen.phase == "unseen" and unseen.seen_on() == on, "its time to start does not begin again"
    failed = on.failed(NOW + 960)
    assert (failed.phase, failed.attempts) == ("failed", (NOW,))
    assert failed.over().phase == ""
    assert failed.over().attempts == (NOW,), "the end of the outage does not forget the attempt"


def test_an_attempt_that_switched_nothing_is_released():
    before = RepairRecord(attempts=(NOW - 30_000,), cancelled=NOW - 600)
    assert before.begin(NOW).release() == before
    assert RepairRecord().begin(NOW).release() == RepairRecord()


def test_attempts_older_than_a_day_go_when_a_new_one_comes():
    record = RepairRecord(attempts=(NOW - 90_000, NOW - 30_000)).begin(NOW)
    assert record.attempts == (NOW - 30_000, NOW)


def test_it_always_fits_into_the_helper():
    record = RepairRecord().cancel(NOW)
    for press in range(100):
        record = record.begin(NOW + press).failed(NOW + press)
    assert len(record.encode()) <= MAX_LENGTH
    assert record.attempts[-1] == NOW + 99
    assert len(record.attempts) >= 2


@pytest.mark.parametrize(
    "text",
    [
        None,
        "",
        "unknown",
        "unavailable",
        "[]",
        "{}",
        '{"v":2,"a":[],"p":"","t":0,"c":0}',
        '{"v":1,"a":[1800000000],"p":"cut","t":18000',  # cut off
        '{"v":1,"a":"none","p":"","t":0,"c":0}',
        '{"v":1,"a":["x"],"p":"","t":0,"c":0}',
        '{"v":1,"a":[true],"p":"","t":0,"c":0}',
        '{"v":1,"a":[-5],"p":"","t":0,"c":0}',
        '{"v":1,"a":[],"p":"asleep","t":0,"c":0}',
        '{"v":1,"a":[],"p":"cut","t":0,"c":0}',  # a cycle without a time
        '{"v":1,"a":[],"p":"armed","t":0,"c":0}',
        '{"v":1,"a":[],"p":"","t":null,"c":0}',
        '{"v":1,"a":[],"p":"","t":0}',
    ],
)
def test_anything_else_is_not_a_record(text):
    assert RepairRecord.decode(text) is None
