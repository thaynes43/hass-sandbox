"""When an outage starts and ends, as the auto-repair of all seven checkers counts it.

Auto-repair waits a full delay from the start of an outage. That is the only
moment a person has to see the countdown and to cancel it. The start is kept
while auto-repair is off, so a recovery has to forget it whatever the repair
status is. Otherwise one bad check, days later, looks like an old outage and the
repair starts at once.

Each checker runs through whole check cycles on a clock the test moves.
"""

from __future__ import annotations

import asyncio
import datetime
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any, Callable, Dict, Iterator, List
from unittest.mock import MagicMock, patch

import pytest

import test_auto_repair_config_contract as contract
import test_fan_health_checker as t_fan
import test_repairable_network_protocol_checker as t_network

DELAY_MIN = 15  # inside the bounds of every checker
CYCLE_MIN = 3
DAY_MIN = 24 * 60

SHADES = ("sensor.test_shade_a_battery", "sensor.test_shade_b_battery")


def _as_ok(results: List[Dict[str, str]]) -> List[Dict[str, str]]:
    return [{**result, "status": "ok"} for result in results]


def _evaluate(bad: List[Dict[str, str]]) -> Callable[[Any, bool], None]:
    return lambda app, down: app._evaluate_auto_repair(bad if down else _as_ok(bad))


def _group_cycle(app: Any, down: bool) -> None:
    results = contract._GROUP_BAD if down else _as_ok(contract._GROUP_BAD)
    app._reset_recovered_devices(results)
    app._register_device_relapses(results)
    app._evaluate_auto_repair(results)


def _fan_cycle(app: Any, down: bool) -> None:
    results = t_fan._pink_down_results()
    if not down:
        results = _as_ok(results)
    app._update_fan_unhealthy_timers(results)
    app._evaluate_auto_repair(results)


def _network_cycle(app: Any, down: bool) -> None:
    results = t_network._results()
    asyncio.run(app._evaluate_auto_repair(results if down else _as_ok(results)))


def _shade_cycle(app: Any, down: bool) -> None:
    for shade in SHADES:
        # The baseline of a shade that reported normally before the first drop.
        app._last_good_value.setdefault(shade, 100.0)
        if not down:
            app._process_reading(shade, "100")
        elif app._current_value.get(shade) != 0:
            app._process_reading(shade, "0")
    app._recompute_recovery()
    app._evaluate_auto_repair()


#: How one check cycle runs, and the method that starts a repair on its own.
CYCLES: Dict[str, tuple[Callable[[Any, bool], None], str]] = {
    "device": (_evaluate(contract._DEVICE_BAD), "_start_repair"),
    "device_group": (_group_cycle, "_start_device_repair"),
    "fan": (_fan_cycle, "_start_fan_repair"),
    "spa": (_evaluate(contract._SPA_BAD), "_start_repair"),
    "shade_gateway": (_shade_cycle, "_start_repair"),
    "protect": (_evaluate(contract._PROTECT_BAD), "_start_repair"),
    "network_protocol": (_network_cycle, "_start_repair"),
}


class House:
    """One checker and the clock on its wall."""

    def __init__(self, spec: contract.Spec, *, auto_repair: bool) -> None:
        self.at = datetime.datetime(2031, 1, 15, 12, 0)
        self.spec = spec
        self.app = spec.app(enabled_default=auto_repair, delay_default=DELAY_MIN)
        self._cycle, start = CYCLES[spec.name]
        self.started = MagicMock()
        setattr(self.app, start, self.started)

    def check(self, *, down: bool) -> datetime.datetime:
        """One check cycle. Returns when it ran."""
        self.at += datetime.timedelta(minutes=CYCLE_MIN)
        self._cycle(self.app, down)
        return self.at

    def checks(self, minutes: int, *, down: bool) -> None:
        for _ in range(minutes // CYCLE_MIN):
            self.check(down=down)

    def later(self, minutes: int) -> None:
        self.at += datetime.timedelta(minutes=minutes)

    def assert_waits_from(self, first_bad: datetime.datetime) -> None:
        """A countdown from *first_bad*, and the repair when it is over."""
        deadline = first_bad + datetime.timedelta(minutes=DELAY_MIN)
        self.started.assert_not_called()
        assert self.spec.reported_status(self.app) == contract.REPAIR_PENDING
        assert self.app._auto_repair_deadline == deadline
        while self.at + datetime.timedelta(minutes=CYCLE_MIN) < deadline:
            self.check(down=True)
            self.started.assert_not_called()
        assert self.check(down=True) == deadline
        self.started.assert_called_once()


@contextmanager
def _house(spec: contract.Spec, *, auto_repair: bool) -> Iterator[House]:
    house = House(spec, auto_repair=auto_repair)

    class _Now(datetime.datetime):
        @classmethod
        def now(cls, tz: datetime.tzinfo | None = None) -> datetime.datetime:
            return house.at if tz is None else house.at.replace(tzinfo=tz)

    clock = SimpleNamespace(
        datetime=_Now, timedelta=datetime.timedelta, timezone=datetime.timezone
    )
    with patch(f"{spec.module}.datetime", clock):
        yield house


@pytest.fixture(params=contract.SPECS, ids=lambda s: s.name)
def spec(request) -> contract.Spec:
    return request.param


class TestARecoveryForgetsTheOutage:
    def test_that_ran_while_auto_repair_was_off(self, spec):
        with _house(spec, auto_repair=False) as house:
            house.checks(60, down=True)
            house.checks(60, down=False)
            house.app._cached_auto_repair_enabled = True
            house.check(down=False)
            house.later(3 * DAY_MIN)

            house.assert_waits_from(house.check(down=True))

    def test_whose_repair_was_cancelled(self, spec):
        with _house(spec, auto_repair=True) as house:
            house.check(down=True)
            house.check(down=True)
            assert spec.reported_status(house.app) == contract.REPAIR_PENDING
            spec.cancel(house.app)
            house.checks(60, down=False)
            house.later(3 * DAY_MIN)

            house.assert_waits_from(house.check(down=True))

    def test_that_was_counting_down(self, spec):
        with _house(spec, auto_repair=True) as house:
            house.check(down=True)
            house.checks(60, down=False)
            house.later(3 * DAY_MIN)

            house.assert_waits_from(house.check(down=True))


class TestALongOutageIsStillRepairedInTime:
    def test_one_delay_after_it_started(self, spec):
        with _house(spec, auto_repair=True) as house:
            house.assert_waits_from(house.check(down=True))

    def test_at_the_next_check_once_auto_repair_is_turned_on(self, spec):
        """The outage counts from its start, not from when auto-repair came on."""
        with _house(spec, auto_repair=False) as house:
            house.checks(60, down=True)
            house.started.assert_not_called()
            house.app._cached_auto_repair_enabled = True
            house.check(down=True)
            house.started.assert_called_once()

    def test_a_cancel_puts_it_off_by_one_delay(self, spec):
        with _house(spec, auto_repair=True) as house:
            house.check(down=True)
            house.check(down=True)
            spec.cancel(house.app)
            cancelled = house.at
            while not house.started.called:
                house.check(down=True)
                assert house.at < cancelled + datetime.timedelta(minutes=2 * DELAY_MIN)
            assert house.at >= cancelled + datetime.timedelta(minutes=DELAY_MIN)
