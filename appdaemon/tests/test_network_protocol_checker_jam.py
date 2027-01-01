"""A jammed Z-Wave controller: the pings of RepairableNetworkProtocolChecker.

These tests play whole outages in a small simulated Home Assistant with its
own clock, using the production entry of ``apps-prod.yaml``. What they protect:

* the pings only add. For any sequence of controller states, every report,
  restart, page and resolve is the one of the checker without them;
* a ping that helps is in time: no restart and no page for that jam;
* 60 s after the jam began, one ping per node and jam, 30 s apart, 6 an hour;
* only ``ready`` counts as a recovery, never an accepted button press.
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime
import heapq
import itertools
import json
import random
import re
import sys
import types
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import yaml

mock_hass = MagicMock()
mock_hass.Hass = type("_MockHass", (), {"__init__": lambda self, *a, **kw: None})
sys.modules["hassapi"] = mock_hass

_repo_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_repo_root / "apps"))
sys.path.insert(0, str(_repo_root))

from health_checks.checker_apps.network_protocol_checker.repairable_network_protocol_checker import (  # noqa: E402
    REPAIR_FAILED,
    RepairableNetworkProtocolChecker,
)
from health_checks.shared.alertmanager_bridge import (  # noqa: E402
    _MAX_DESCRIPTION_LEN,
    AlertmanagerBridge,
)

_PACKAGE = "health_checks.checker_apps.network_protocol_checker"
MODULES = (
    f"{_PACKAGE}.repairable_network_protocol_checker",
    f"{_PACKAGE}.jam_ping",
)

_PROD = yaml.safe_load((_repo_root / "apps" / "apps-prod.yaml").read_text())
PROD_ARGS: Dict[str, Any] = _PROD["zwave_health_checker"]
del PROD_ARGS["ha_url_env"]  # no Home Assistant to provision helpers in
CONTROLLER = PROD_ARGS["entity_id"]
RESTART = PROD_ARGS["repair_button"]
ATTEMPTS = "input_text.zwave_health_repair_attempts"
SWITCH = "input_boolean.zwave_health_auto_repair"
RUMPUS, LAUNDRY, GARAGE = [n["button"] for n in PROD_ARGS["jam_ping_nodes"]]
NODE_STATUS = {n["button"]: n["status_entity"] for n in PROD_ARGS["jam_ping_nodes"]}

UTC = datetime.timezone.utc
START = datetime.datetime(2026, 12, 28, 12, 0, tzinfo=UTC)
MINUTE, HOUR = 60, 3600
CHECK_S = PROD_ARGS["check_interval_s"]
#: Every state of the controller that is neither "jammed" nor a recovery. None
#: is an entity that does not exist, as while Home Assistant starts.
NOT_READY = ["unresponsive", "unknown", "unavailable", "driver_failed", None]

_real_sleep = asyncio.sleep


class House:
    """Home Assistant, the clock and the radio, seen from the checker."""

    def __init__(self) -> None:
        self.now = START
        #: How far AppDaemon's own clock is off. Moves when someone sets it.
        self.clock_error = datetime.timedelta(0)
        self.timers: List[tuple] = []
        self._order = itertools.count()
        self.states: Dict[str, Dict[str, Any]] = {}
        #: (seconds since START, entity) of every button press.
        self.presses: List[tuple] = []
        #: Buttons whose press ends the jam, and after how many seconds.
        self.frees: set = set()
        self.frees_after_s = 0.06
        #: When a ping did so. A house without pings ends its jams at the
        #: times of another one instead (see play_twice).
        self.freed: List[float] = []
        self.without_pings = False
        #: What Home Assistant answers to a service call.
        self.answer: Any = {"success": True, "ad_status": "OK"}
        #: A button press that never comes back, as when Home Assistant hangs.
        self.presses_return = True
        self.on_free: Optional[Callable[[], None]] = None
        self.radio_ping = "ok"
        self.app: Any = None
        self.reports: List[tuple] = []
        self.tasks: List[asyncio.Task] = []

        self.set(CONTROLLER, "ready")
        self.set(PROD_ARGS["repair_serial_connected_entity"], "on")
        self.set(SWITCH, "on")
        self.set("input_number.zwave_health_auto_repair_delay", "5")
        for button, status in NODE_STATUS.items():
            self.set(button, "unknown")
            self.set(status, "alive")

    # -- clock ---------------------------------------------------------

    @property
    def t(self) -> float:
        return (self.now - START).total_seconds()

    async def sleep(self, seconds: float, *_: Any) -> None:
        done = asyncio.get_running_loop().create_future()
        self._at(self.t + seconds, lambda: done.done() or done.set_result(None))
        await done

    def _at(self, t: float, action: Callable[[], Any]) -> None:
        heapq.heappush(self.timers, (t, next(self._order), action))

    async def run_until(self, t: float) -> None:
        while True:
            for _ in range(20):
                await _real_sleep(0)
            if not self.timers or self.timers[0][0] > t:
                self.now = START + datetime.timedelta(seconds=t)
                return
            due, _, action = heapq.heappop(self.timers)
            self.now = START + datetime.timedelta(seconds=due)
            action()

    # -- Home Assistant --------------------------------------------------

    def set(self, entity: str, state: Optional[str]) -> None:
        if state is None:
            self.states.pop(entity, None)
            return
        old = self.states.get(entity, {}).get("state")
        if old == state:
            return
        self.states[entity] = {
            "state": state,
            "last_changed": self.now.isoformat(),
            "attributes": {},
        }
        app = self.app
        if app is not None:
            for call in app.listen_state.call_args_list:
                if call[0][1] == entity and call[1].get("new", state) == state:
                    call[0][0](entity, "state", old, state, {})

    async def get_state(self, entity: str, attribute: Optional[str] = None) -> Any:
        full = self.states.get(entity)
        if attribute == "all":
            return full
        return full and full["state"]

    def call_service(self, service: str, **data: Any) -> asyncio.Future:
        done = asyncio.get_running_loop().create_future()
        done.set_result(self.answer)
        entity = data["entity_id"]
        if service == "button/press":
            self.presses.append((self.t, entity))
            if not self.presses_return:
                return asyncio.get_running_loop().create_future()
            if self.answer is not None:
                self.set(entity, self.now.isoformat())
            if entity in self.frees:
                self._at(self.t + self.frees_after_s, self._free)
        elif service == "input_text/set_value":
            self.set(entity, data["value"])
        return done

    def _free(self) -> None:
        if not self.without_pings:
            self.freed.append(self.t)
        self.set(CONTROLLER, "ready")
        if self.on_free:
            self.on_free()

    # -- AppDaemon -------------------------------------------------------

    def _create_task(self, coro: Any) -> asyncio.Task:
        task = asyncio.ensure_future(coro)
        self.tasks.append(task)
        return task

    def _fire_event(self, _event: str, command: str, payload: str) -> None:
        if command == "report_status":
            self.reports.append((self.t, json.loads(payload)))

    async def start_app(self, first_check: float = 5, **args: Any) -> Any:
        """Start AppDaemon; the first check comes *first_check* s later."""
        for task in self.tasks:
            task.cancel()
        self.tasks = []
        self.timers = []
        app = RepairableNetworkProtocolChecker(MagicMock(), MagicMock())
        app.args = {**PROD_ARGS, **args}
        if self.without_pings:
            app.args["jam_ping_nodes"] = []
            for t in self.freed:
                if t > self.t:
                    self._at(t, self._free)
        app.get_state = self.get_state
        app.call_service = self.call_service
        app.fire_event = self._fire_event
        app.create_task = self._create_task
        app.listen_state = MagicMock()
        app.listen_event = MagicMock()
        app.run_in = MagicMock()
        app.run_every = MagicMock()
        app.log = MagicMock()
        app.initialize()
        app._web_ui_url = "http://web"
        app._check_web_ui = AsyncMock(
            return_value={"name": "Web UI", "status": "ok", "detail": "200 OK"}
        )

        async def _radio_ping() -> Dict[str, str]:
            return {
                "name": "Radio Ping", "status": self.radio_ping, "detail": "2ms",
            }

        app._check_radio_ping = _radio_ping
        await app._async_startup()
        self.app = app

        def _tick() -> None:
            self._create_task(app._run_checks())
            self._at(self.t + app._check_interval_s, _tick)

        self._at(self.t + first_check, _tick)
        return app

    # -- what the tests ask ------------------------------------------------

    @property
    def pings(self) -> List[tuple]:
        return [p for p in self.presses if p[1] != RESTART]

    @property
    def restarts(self) -> List[float]:
        return [t for t, entity in self.presses if entity == RESTART]

    def status(self) -> Dict[str, str]:
        """The Integration Status row of the newest full report."""
        results = [r["results"] for _, r in self.reports if r["results"]][-1]
        return next(r for r in results if r["name"] == "Integration Status")

    def log_text(self) -> str:
        return "\n".join(str(c[0][0]) for c in self.app.log.call_args_list)


def play(scenario: Callable[[House], Any]) -> House:
    """Run *scenario* with the checker's clock and sleep tied to the house."""
    house = House()

    class _Clock(datetime.datetime):
        @classmethod
        def now(cls, tz: Any = None) -> datetime.datetime:  # type: ignore[override]
            local = (house.now + house.clock_error).astimezone(tz)
            return local if tz else local.replace(tzinfo=None)

    shim = types.SimpleNamespace(
        datetime=_Clock,
        timedelta=datetime.timedelta,
        timezone=datetime.timezone,
    )

    clock = types.SimpleNamespace(monotonic=lambda: house.t)

    async def _main() -> None:
        try:
            await scenario(house)
        finally:
            for task in house.tasks:
                task.cancel()
            await asyncio.gather(*house.tasks, return_exceptions=True)
            errors = [
                t.exception() for t in house.tasks
                if t.done() and not t.cancelled() and t.exception()
            ]
            assert not errors, errors

    with contextlib.ExitStack() as patches:
        for module in MODULES:
            patches.enter_context(patch(f"{module}.datetime", shim))
            patches.enter_context(patch(f"{module}.time", clock))
        patches.enter_context(patch("asyncio.sleep", new=house.sleep))
        asyncio.run(_main())
    return house


def _spend_the_cap(house: House) -> None:
    """Three restarts in the last hours, as in the night before 2026-12-29."""
    house.set(ATTEMPTS, json.dumps([
        (house.now - datetime.timedelta(hours=h)).astimezone()
        .replace(tzinfo=None).isoformat(timespec="seconds")
        for h in (6, 5, 4)
    ]))


def _alternate(
    house: House, start: float, jammed_s: float, other_s: float, other: Any = "ready"
) -> None:
    """From *start* on: jammed for some seconds, then *other*, and again."""
    def _jam() -> None:
        house.set(CONTROLLER, "jammed")
        house._at(house.t + jammed_s, _leave)

    def _leave() -> None:
        house.set(CONTROLLER, other)
        house._at(house.t + other_s, _jam)

    house._at(start, _jam)


def _alerts(house: House) -> List[tuple]:
    """(seconds, "page" or "resolved"), from the real bridge as in production.

    There the report of any checker syncs the alerts of all, so about every 15 s.
    """
    controller = _PROD["health_check_controller"]
    alerts: List[tuple] = []
    now = [0.0]

    class _Client:
        async def post_alerts(self, posted: List[Dict[str, Any]]) -> None:
            for alert in posted:
                if alert["labels"]["severity"] == "critical":
                    what = "resolved" if alert.get("endsAt") else "page"
                    if not alerts or alerts[-1][1] != what:
                        alerts.append((now[0], what))

    bridge = AlertmanagerBridge(
        _Client(),
        default_for_seconds=controller["alert_for_seconds"],
        now_fn=lambda: START + datetime.timedelta(seconds=now[0]),
        repair_hold_cap_s=controller["alert_repair_hold_cap_s"],
        improve_hold_s=controller["alert_improve_hold_s"],
    )
    rank = ["ok", "unknown", "warning", "critical"]
    checker: Dict[str, Any] = {
        "name": "Z-Wave", "status": "unknown", "checks": [], "repair_state": {},
    }

    async def _replay() -> None:
        others = [(t, None) for t in range(0, int(house.t), 15)]
        for now[0], report in heapq.merge(
            house.reports, others, key=lambda item: item[0]
        ):
            if report:
                checker["repair_state"] = report["repair_state"]
            if report and report["results"]:
                checker["checks"] = report["results"]
                checker["status"] = max(
                    (c["status"] for c in report["results"]), key=rank.index
                )
            await bridge.sync({"zwave": dict(checker)})

    asyncio.run(_replay())
    return alerts


def _pages(house: House) -> List[float]:
    return [t for t, what in _alerts(house) if what == "page"]


def _outcome(house: House) -> Dict[str, Any]:
    """All that leaves the checker, without the words about the pings.

    Those are the text of a jam, and the event that counts a ping that helped.
    """
    reports = []
    for t, report in house.reports:
        report = json.loads(json.dumps(report))
        events = [
            e for e in report.pop("repair_events", []) if e.get("device") != "jam ping"
        ]
        for row in report["results"]:
            row["detail"] = re.sub(
                r"^Controller is jammed since .*?(?= \(partial failure\)| — |$)",
                "Expected 'ready', got 'jammed'",
                row["detail"],
            )
        reports.append((t, report, events))
    return {
        "reports": reports, "restarts": house.restarts, "alerts": _alerts(house),
    }


def play_twice(scenario: Callable[[House], Any]) -> tuple[House, House]:
    """*scenario* with the pings, and by a checker that has none.

    A ping that ends a jam changes what comes after it. So the jams of the
    second house end at the same moments, only not by a ping.
    """
    house = play(scenario)

    async def _again(other: House) -> None:
        other.without_pings, other.freed = True, house.freed
        await scenario(other)

    other = play(_again)
    assert other.pings == []
    return house, other


def _successes(house: House) -> List[Dict[str, Any]]:
    return [
        e for _, r in house.reports for e in r.get("repair_events", [])
        if e["result"] == "success"
    ]


# ---------------------------------------------------------------------------
# The pings only add
# ---------------------------------------------------------------------------


def _random_outages(seed: int) -> Callable[[House], Any]:
    """Four hours of jams, other faults and recoveries, long and short."""
    rng = random.Random(seed)
    jam_s = rng.choice([(1, 20), (5, 60), (30, 200), (10, 600), (300, 3000)])
    ready_s = rng.choice([(0.1, 3), (0.5, 30), (5, 120), (60, 400)])
    other_s = rng.choice([(1, 30), (30, 300)])
    share_other = rng.choice([0, 0, 0.1, 0.3, 0.6])
    first_check, cap_is_spent = rng.uniform(1, 179), rng.random() < 0.5
    frees = set(rng.sample([RUMPUS, LAUNDRY, GARAGE], rng.choice([0, 0, 1, 3])))

    events: List[tuple] = []
    t = rng.uniform(5, 400)
    while t < 4 * HOUR:
        if rng.random() < share_other:
            state, lasts = rng.choice(NOT_READY), other_s
        else:
            state, lasts = rng.choice([("jammed", jam_s), ("ready", ready_s)])
        events.append((t, CONTROLLER, state))
        t += rng.uniform(*lasts)
    if seed % 3 == 0:
        events += [
            (rng.uniform(9, 4 * HOUR), SWITCH, rng.choice(["on", "off"]))
            for _ in range(6)
        ]
    if seed % 4 == 0:
        events += [(rng.uniform(9, 4 * HOUR), "AppDaemon", None) for _ in range(3)]
    if seed % 5 == 0:
        events += [(rng.uniform(9, 4 * HOUR), "recheck", None) for _ in range(20)]
    events.sort(key=lambda event: event[0])

    async def scenario(house: House) -> None:
        if cap_is_spent:
            _spend_the_cap(house)
        house.frees, house.frees_after_s = frees, 0.0601
        await house.start_app(first_check=first_check)
        for at, what, state in events:
            await house.run_until(at)
            if what == "AppDaemon":
                await house.start_app()
            elif what == "recheck":
                house._create_task(house.app._run_checks())
            else:
                house.set(what, state)
        await house.run_until(4 * HOUR)

    return scenario


class TestThePingsOnlyAdd:
    """Same reports, restarts, pages and resolves as without the pings."""

    @pytest.mark.parametrize("seed", range(60))
    def test_any_sequence_of_states(self, seed):
        house, other = play_twice(_random_outages(seed))

        assert _outcome(house) == _outcome(other)

    @pytest.mark.parametrize("other_state", ["ready", "unresponsive"])
    @pytest.mark.parametrize("cap_is_spent", [False, True])
    @pytest.mark.parametrize(
        "jammed_s, other_s",
        [(10, 0.2), (10, 5), (10, 10), (40, 20), (55, 7), (70, 1), (100, 80),
         (170, 10), (400, 20)],
    )
    def test_a_series_of_jams(self, jammed_s, other_s, cap_is_spent, other_state):
        async def scenario(house):
            if cap_is_spent:
                _spend_the_cap(house)
            await house.start_app()
            _alternate(house, 180, jammed_s, other_s, other_state)
            await house.run_until(75 * MINUTE)

        house, other = play_twice(scenario)

        assert other.restarts or _pages(other)  # it is an outage
        assert _outcome(house) == _outcome(other)

    def test_a_jam_that_nothing_ends(self):
        async def scenario(house):
            await house.start_app()
            house.set(CONTROLLER, "jammed")
            await house.run_until(23 * HOUR)

        house, other = play_twice(scenario)

        assert house.pings == [(60, RUMPUS), (90, LAUNDRY), (120, GARAGE)]
        assert len(house.restarts) == 3
        assert len(_pages(house)) == 1
        assert _outcome(house) == _outcome(other)

    def test_a_radio_that_is_off_the_network(self):
        async def scenario(house):
            house.radio_ping = "critical"
            await house.start_app()
            house.set(CONTROLLER, "jammed")
            await house.run_until(HOUR)

        house, other = play_twice(scenario)

        assert len(house.pings) == 3
        assert "radio unreachable" in house.status()["detail"]
        assert _pages(house) == _pages(other) != []


# ---------------------------------------------------------------------------
# A ping ends the jam
# ---------------------------------------------------------------------------


class TestAPingFreesTheController:
    def test_first_ping(self):
        async def scenario(house):
            house.frees = {RUMPUS}
            await house.start_app()
            await house.run_until(1000)
            house.set(CONTROLLER, "jammed")
            await house.run_until(1300)

        house = play(scenario)

        assert house.pings == [(1060, RUMPUS)]
        assert house.restarts == []
        assert house.status() == {
            "name": "Integration Status", "status": "ok", "detail": "ready",
        }
        # A ping is not a restart: nothing was taken from the budget.
        assert house.app._repair_attempts == []
        assert ATTEMPTS not in house.states
        events = [e for _, r in house.reports for e in r.get("repair_events", [])]
        assert events == [
            {"result": "success", "duration_s": 62, "device": "jam ping"}
        ]
        assert "now 'ready' (after a ping" in house.log_text()

    @pytest.mark.parametrize("cap_is_spent", [False, True])
    @pytest.mark.parametrize("button, answer_s", [
        (RUMPUS, 0.06), (LAUNDRY, 0.06), (GARAGE, 0.06),
        (GARAGE, 29),  # the slowest: the last node, just before its time is up
    ])
    def test_a_ping_that_helps_is_before_any_restart_and_page(
        self, button, answer_s, cap_is_spent
    ):
        """Wherever the checks fall: the second one already finds "ready"."""
        seen = 0
        for first_check in range(1, CHECK_S + 1, 4):
            async def scenario(house, first_check=first_check):
                if cap_is_spent:
                    _spend_the_cap(house)
                house.frees, house.frees_after_s = {button}, answer_s
                await house.start_app(first_check=first_check)
                await house.run_until(2 * CHECK_S)
                house.set(CONTROLLER, "jammed")
                await house.run_until(HOUR)

            house = play(scenario)

            assert house.restarts == [], first_check
            assert _alerts(house) == [], first_check
            assert house.status()["status"] == "ok"
            bad = [
                t for t, r in house.reports for c in r["results"]
                if c["status"] != "ok"
            ]
            assert len(bad) <= 1, first_check
            seen += len(bad)
        assert seen

    def test_the_driver_recovers_alone(self):
        async def scenario(house):
            await house.start_app()
            house.set(CONTROLLER, "jammed")
            await house.run_until(8)
            house.set(CONTROLLER, "ready")
            await house.run_until(HOUR)

        house = play(scenario)

        assert house.presses == []
        assert _successes(house) == []
        assert "not by a ping" in house.log_text()

    def test_a_late_recovery_is_no_success_of_the_ping(self):
        async def scenario(house):
            await house.start_app()
            house.set(CONTROLLER, "jammed")
            await house.run_until(200)
            house.set(CONTROLLER, "ready")
            await house.run_until(HOUR)

        house = play(scenario)

        assert len(house.pings) == 3
        assert _successes(house) == []


class TestLimits:
    def test_every_new_jam_has_its_own_grace_period(self):
        async def scenario(house):
            house.frees = {RUMPUS}
            await house.start_app()
            house.set(CONTROLLER, "jammed")
            await house.run_until(50)
            house.set(CONTROLLER, "ready")
            await house.run_until(51)
            house.set(CONTROLLER, "jammed")
            await house.run_until(HOUR)

        (at, _), = play(scenario).pings
        assert 51 + 60 <= at <= 51 + 62

    @staticmethod
    def _jams_again_at_once(**args):
        """Every ping helps, and a second later the controller is jammed again."""
        async def scenario(house):
            house.frees = {RUMPUS, LAUNDRY, GARAGE}
            house.on_free = lambda: house._at(
                house.t + 1, lambda: house.set(CONTROLLER, "jammed")
            )
            await house.start_app(**args)
            house.set(CONTROLLER, "jammed")
            await house.run_until(3 * HOUR)

        return [t for t, _ in play(scenario).pings]

    @pytest.mark.parametrize("args", [{}, {"jam_grace_s": 0}])
    def test_30_seconds_apart_and_6_an_hour_over_all_jams(self, args):
        """Without a grace period only the pause keeps two jams apart."""
        times = self._jams_again_at_once(**args)

        gaps = [b - a for a, b in zip(times, times[1:], strict=False)]
        assert min(gaps) >= 30
        assert len(times) >= 18
        for t in times:
            assert len([x for x in times if t <= x < t + HOUR]) <= 6

    def test_one_ping_per_node_and_jam(self):
        """Also when Home Assistant is cut off and no button state moves."""
        for answer in ({"success": True, "ad_status": "OK"}, None):
            async def scenario(house, answer=answer):
                house.answer = answer
                await house.start_app()
                house.set(CONTROLLER, "jammed")
                await house.run_until(5 * HOUR)

            assert play(scenario).pings == [
                (60, RUMPUS), (90, LAUNDRY), (120, GARAGE),
            ]

    def test_a_press_that_never_returns_stops_no_later_ping(self):
        """So nothing may wait for it."""
        async def scenario(house):
            house.presses_return = False
            await house.start_app()
            house.set(CONTROLLER, "jammed")
            await house.run_until(4 * MINUTE)

        assert play(scenario).pings == [
            (60, RUMPUS), (90, LAUNDRY), (120, GARAGE),
        ]

    def test_a_press_by_hand_counts(self):
        async def scenario(house):
            await house.start_app()
            house.set(CONTROLLER, "jammed")
            await house.run_until(50)
            house.set(RUMPUS, house.now.isoformat())
            await house.run_until(4 * MINUTE)

        assert play(scenario).pings == [(80, LAUNDRY), (110, GARAGE)]

    @pytest.mark.parametrize("minutes", [-30, 30])
    @pytest.mark.parametrize("at", [20, 65])
    def test_someone_sets_the_clock(self, at, minutes):
        """In the grace period, or in the pause after a ping."""
        async def scenario(house):
            await house.start_app()
            house.set(CONTROLLER, "jammed")
            await house.run_until(at)
            house.clock_error = datetime.timedelta(minutes=minutes)
            await house.run_until(4 * MINUTE)

        assert play(scenario).pings == [
            (60, RUMPUS), (90, LAUNDRY), (120, GARAGE),
        ]


# ---------------------------------------------------------------------------
# Only "ready" is a recovery
# ---------------------------------------------------------------------------


class TestOnlyReadyIsARecovery:
    def test_an_accepted_press_is_no_recovery(self):
        """Home Assistant says "success" as soon as the ping is scheduled.

        No answer from the radio follows. So every node has its turn, and the
        restart and the page come when they would come without the pings.
        """
        for cap_is_spent in (False, True):
            async def scenario(house, cap_is_spent=cap_is_spent):
                assert house.answer["success"] is True
                if cap_is_spent:
                    _spend_the_cap(house)
                await house.start_app()
                house.set(CONTROLLER, "jammed")
                await house.run_until(HOUR)

            house, other = play_twice(scenario)

            assert house.pings == [(60, RUMPUS), (90, LAUNDRY), (120, GARAGE)]
            assert _successes(house) == []
            assert "Pinged without success" in house.status()["detail"]
            assert len(house.restarts) == (0 if cap_is_spent else 3)
            assert house.restarts == other.restarts
            assert _pages(house) == _pages(other)
        assert 305 <= _pages(house)[0] <= 320

    @pytest.mark.parametrize("cap_is_spent", [False, True])
    @pytest.mark.parametrize("state", NOT_READY)
    def test_a_ping_that_leads_to_another_fault(self, state, cap_is_spent):
        """No success, no further ping, and nothing of the old path moves."""
        async def scenario(house):
            if cap_is_spent:
                _spend_the_cap(house)
            await house.start_app()
            house.set(CONTROLLER, "jammed")
            await house.run_until(65)
            house.set(CONTROLLER, state)
            await house.run_until(HOUR)

        house, other = play_twice(scenario)

        assert house.pings == [(60, RUMPUS)]
        assert _successes(house) == []
        assert {
            c["status"] for _, r in house.reports for c in r["results"]
            if c["name"] == "Integration Status"
        } <= {"warning", "critical"}
        assert len(house.restarts) == (0 if cap_is_spent else 3)
        assert _outcome(house) == _outcome(other)

    @pytest.mark.parametrize("state", NOT_READY)
    def test_a_page_that_is_out_stays_out(self, state):
        """Between jams and another fault, for hours: one page, no resolve."""
        async def scenario(house):
            _spend_the_cap(house)
            await house.start_app()
            house.set(CONTROLLER, "jammed")
            await house.run_until(20 * MINUTE)
            _alternate(house, 20 * MINUTE, 95, 35, state)
            await house.run_until(4 * HOUR)

        house = play(scenario)

        assert len(house.pings) > 6
        assert [what for _, what in _alerts(house)] == ["page"]


# ---------------------------------------------------------------------------
# Nodes that cannot be pinged
# ---------------------------------------------------------------------------


class TestNodesThatCannotBePinged:
    @pytest.mark.parametrize("entity, state", [
        (RUMPUS, None), (RUMPUS, "unavailable"),
        (NODE_STATUS[RUMPUS], "dead"), (NODE_STATUS[RUMPUS], "unknown"),
        (NODE_STATUS[RUMPUS], None),
    ])
    def test_the_next_node_has_its_turn(self, entity, state):
        async def scenario(house):
            house.set(entity, state)
            house.frees = {LAUNDRY}
            await house.start_app()
            house.set(CONTROLLER, "jammed")
            await house.run_until(HOUR)

        assert play(scenario).presses == [(60, LAUNDRY)]

    @pytest.mark.parametrize("args", [
        {"jam_ping_nodes": [{"name": "the restart", "button": RESTART}]},
        {"jam_ping_nodes": [{"name": "another button", "button": "button.identify"}]},
        {"jam_ping_nodes": ["button.x_ping", {"name": "no button"}]},
        # Even when the restart button is called a ping.
        {
            "repair_button": "button.esp32_ping",
            "jam_ping_nodes": [{"name": "x", "button": "button.esp32_ping"}],
        },
    ])
    def test_only_ping_buttons_are_accepted(self, args):
        """A press by the pinger is outside every limit of the restart."""
        async def scenario(house):
            house.set("button.identify", "unknown")
            house.set("button.esp32_ping", "unknown")
            await house.start_app(**args)
            house.set(CONTROLLER, "jammed")
            await house.run_until(4 * MINUTE)

        house = play(scenario)

        assert house.presses == []
        assert "Ignoring jam_ping_nodes entry" in house.log_text()

    @pytest.mark.parametrize("status", ["asleep", "dead"])
    def test_a_node_that_sleeps_or_does_not_answer_is_no_jam(self, status):
        """Only the controller says "jammed". A node says nothing about it."""
        async def scenario(house):
            house.set(NODE_STATUS[RUMPUS], status)  # the others could be pinged
            await house.start_app()
            await house.run_until(100)
            house.set(CONTROLLER, "jammed")  # for a moment: now it is watched
            await house.run_until(105)
            house.set(CONTROLLER, "ready")
            await house.run_until(HOUR)
            for node_status in NODE_STATUS.values():
                house.set(node_status, status)
            await house.run_until(3 * HOUR)

        house = play(scenario)

        assert house.presses == []
        assert house.status()["status"] == "ok"
        assert _alerts(house) == []


# ---------------------------------------------------------------------------
# The switch, other failures, a restart of AppDaemon or of the ESP32
# ---------------------------------------------------------------------------


class TestSwitch:
    def test_off_means_nothing_is_pressed(self):
        async def scenario(house):
            house.set(SWITCH, "off")
            await house.start_app()
            house.set(CONTROLLER, "jammed")
            await house.run_until(3 * HOUR)

        house = play(scenario)

        assert house.presses == []
        detail = house.status()["detail"]
        assert "Auto-repair is off, so no ping goes out" in detail
        assert RUMPUS in detail

    def test_switched_off_between_two_pings(self):
        async def scenario(house):
            await house.start_app()
            house.set(CONTROLLER, "jammed")
            await house.run_until(70)
            house.set(SWITCH, "off")
            await house.run_until(3 * HOUR)

        assert play(scenario).presses == [(60, RUMPUS)]

    def test_switched_on_in_the_middle_of_a_jam(self):
        async def scenario(house):
            house.set(SWITCH, "off")
            house.frees = {RUMPUS}
            await house.start_app()
            house.set(CONTROLLER, "jammed")
            await house.run_until(1000)
            house.set(SWITCH, "on")
            await house.run_until(1000 + CHECK_S)

        house = play(scenario)

        # Before the check that would restart the ESP32, which is long due.
        assert house.presses == [(1002, RUMPUS)]

    def test_a_switch_that_vanished_counts_as_off(self):
        """After the checker has seen that it cannot read it any more."""
        async def scenario(house):
            await house.start_app()
            await house.run_until(100)
            house.set(SWITCH, None)
            await house.run_until(200)
            house.set(CONTROLLER, "jammed")
            await house.run_until(HOUR)

        assert play(scenario).presses == []


class TestOtherFailures:
    @pytest.mark.parametrize("state", NOT_READY)
    def test_only_a_jam_is_answered_with_a_ping(self, state):
        async def scenario(house):
            await house.start_app()
            house.set(CONTROLLER, state)
            await house.run_until(HOUR)

        house = play(scenario)

        assert house.pings == []
        assert len(house.restarts) == 3
        assert "is jammed" not in house.status()["detail"]

    def test_an_error_in_the_pinger_costs_only_the_pings(self):
        async def scenario(house):
            app = await house.start_app()
            if not house.without_pings:
                app._jam_pinger._look_at_nodes = AsyncMock(side_effect=ValueError)
            house.set(CONTROLLER, "jammed")
            await house.run_until(HOUR)

        house, other = play_twice(scenario)

        assert house.pings == []
        assert house.log_text().count("Jam pings failed") == 1
        assert _outcome(house) == _outcome(other)

    def test_one_bad_reading_does_not_end_the_pings(self):
        """Nor does it make the checker forget who had a ping in this jam."""
        async def scenario(house):
            house.answer = None  # no button state remembers the press
            app = await house.start_app()
            house.set(CONTROLLER, "jammed")
            await house.run_until(70)
            app.get_state = AsyncMock(side_effect=ConnectionError)
            await house.run_until(75)
            app.get_state = house.get_state
            await house.run_until(HOUR)

        house = play(scenario)

        assert house.pings == [(60, RUMPUS), (90, LAUNDRY), (120, GARAGE)]
        assert "Pinged without success" in house.status()["detail"]


class TestRestarts:
    def test_appdaemon_in_the_middle_of_the_pings(self):
        """The button states know which nodes had their ping, and when."""
        async def scenario(house):
            await house.start_app()
            house.set(CONTROLLER, "jammed")
            await house.run_until(75)
            await house.start_app()
            await house.run_until(4 * MINUTE)

        first, second, third = play(scenario).pings
        assert first == (60, RUMPUS)
        assert second[1] == LAUNDRY and 90 <= second[0] <= 92
        assert third[1] == GARAGE and 120 <= third[0] <= 124

    def test_appdaemon_with_its_clock_set_back(self):
        """The jam then seems to begin in two hours. The grace period does not."""
        async def scenario(house):
            await house.start_app()
            house.set(CONTROLLER, "jammed")
            await house.run_until(30)
            house.clock_error = datetime.timedelta(hours=-2)
            await house.start_app()
            await house.run_until(4 * MINUTE)

        assert play(scenario).pings == [
            (90, RUMPUS), (120, LAUNDRY), (150, GARAGE),
        ]

    def test_appdaemon_long_after_the_jam_began(self):
        """The jam is as old as Home Assistant says, so no second grace."""
        async def scenario(house):
            house.set(CONTROLLER, "jammed")
            house.frees = {RUMPUS}
            await house.run_until(HOUR)
            await house.start_app()
            await house.run_until(2 * HOUR)

        assert play(scenario).presses == [(HOUR, RUMPUS)]

    @pytest.mark.parametrize("minutes", [1.2, 6, 10, 30, 40, 41, 50, 120])
    def test_no_fourth_restart_in_24_hours(self, minutes):
        """AppDaemon restarts in the pings, in a restart, between two, after all."""
        async def scenario(house):
            await house.start_app()
            house.set(CONTROLLER, "jammed")
            await house.run_until(minutes * MINUTE)
            await house.start_app()
            await house.run_until(minutes * MINUTE + 10)
            house.set(CONTROLLER, "ready")  # so that there are new pings
            await house.run_until(minutes * MINUTE + 11)
            house.set(CONTROLLER, "jammed")
            await house.run_until(23 * HOUR)

        house, other = play_twice(scenario)

        assert len([t for t, _ in house.pings if t > minutes * MINUTE + 11]) == 3
        assert len(house.restarts) == 3
        assert "auto-repair cap reached (3 restarts/24h)" in house.status()["detail"]
        assert _outcome(house) == _outcome(other)

    def test_the_repair_button_restarts_at_once_and_no_ping_disturbs_it(self):
        async def scenario(house):
            await house.start_app()
            house.set(CONTROLLER, "jammed")
            await house.run_until(20)
            house.app._on_repair_command(
                "health_check_repair_zwave", {"action": "start_repair"}, {}
            )
            await house.run_until(HOUR)

        house, other = play_twice(scenario)

        assert house.restarts[0] == 20
        # The restart is given its 5 minutes. After it the jam is still there.
        assert len(house.pings) == 3
        assert min(t for t, _ in house.pings) >= 20 + 300
        assert _outcome(house) == _outcome(other)


# ---------------------------------------------------------------------------
# What the alert says
# ---------------------------------------------------------------------------


class TestText:
    def test_what_is_wrong_and_what_was_tried(self):
        async def scenario(house):
            house.set(NODE_STATUS[GARAGE], "dead")
            _spend_the_cap(house)
            await house.start_app()
            house.set(CONTROLLER, "jammed")
            await house.run_until(HOUR)

        house = play(scenario)

        row = house.status()
        assert row["status"] == "critical"
        assert "Controller is jammed since" in row["detail"]
        assert "no command goes out" in row["detail"]
        assert (
            "Pinged without success: basement rumpus range extender, upstairs "
            "laundry range extender. Not pinged: garage range extender (node is "
            "dead)" in row["detail"]
        )
        assert "auto-repair cap reached (3 restarts/24h)" in row["detail"]
        state = house.reports[-1][1]["repair_state"]
        assert state["status"] == REPAIR_FAILED
        alert = (
            f"Integration Status: {row['detail']}; "
            f"auto-repair FAILED: {state['detail']}"
        )
        assert len(alert) <= _MAX_DESCRIPTION_LEN

    def test_the_status_is_that_of_any_other_fault(self):
        rows = []
        for state in ("jammed", "unresponsive"):
            async def scenario(house, state=state):
                await house.start_app()
                house.set(CONTROLLER, state)
                await house.run_until(4 * MINUTE)

            rows.append(play(scenario).status())

        assert [row["status"] for row in rows] == ["warning", "warning"]
        assert all(row["detail"].endswith(" (partial failure)") for row in rows)

    def test_the_hourly_limit(self):
        async def scenario(house):
            house.frees = {RUMPUS, LAUNDRY, GARAGE}
            house.on_free = lambda: house._at(
                house.t + 20, lambda: house.set(CONTROLLER, "jammed")
            )
            await house.start_app()
            house.set(CONTROLLER, "jammed")
            await house.run_until(50 * MINUTE)

        house = play(scenario)

        assert len(house.pings) == 6
        assert "limit of 6 pings an hour" in house.status()["detail"]
