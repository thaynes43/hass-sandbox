"""ProxmoxHostChecker, played in a simulated house.

``House`` is Home Assistant, the outlet, the server on it, Ceph and Prometheus on one clock that
jumps from event to event, so an hour takes no time. Every answer of Home Assistant is a numbered
step: a test can let AppDaemon die, or Home Assistant fail, at each of them, and then looks at the
one thing that matters most. The outlet must be on in the end.
"""

from __future__ import annotations

import asyncio
import datetime
import itertools
import json
import selectors
import sys
from pathlib import Path
from typing import Any, Callable, Optional
from unittest.mock import AsyncMock, MagicMock, patch

import jinja2
import pytest

mock_hass = MagicMock()
mock_hass.Hass = type("_MockHass", (), {"__init__": lambda self, *a, **kw: None})
sys.modules["hassapi"] = mock_hass

_repo_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_repo_root / "apps"))
sys.path.insert(0, str(_repo_root))

from health_checks.checker_apps.proxmox_host_checker import proxmox_host_checker as mod
from health_checks.checker_apps.proxmox_host_checker.repair_record import RepairRecord
from providers.ha_provisioner import HaDirectError
from providers.prometheus import PrometheusQueryError, Series

import shared.switch_power_cycle as switch_power_cycle  # noqa: E402  (the checker's import put it on the path)
from test_repairable_device_checker import _prod_entry  # noqa: E402

START = 1_800_000_000
MINUTE, HOUR = 60, 3600

OUTLET = "switch.usp_pdu_pro_pve04"
TOGGLE = "input_boolean.pve04_health_auto_repair"
DELAY = "input_number.pve04_health_auto_repair_delay"
RECORD = "input_text.pve04_health_repair_record"
SCRIPT = "script.pve04_health_power_back_on"

ARGS = {
    "ha_url": "http://ha.test:8123",
    "ha_token_env": "TOKEN",
    "prometheus_url": "http://prometheus.test:9090",
    "checker_id": "pve04",
    "checker_name": "pve04 Server",
    "node": "pve04",
    "other_nodes": ["twin-top", "twin-bottom"],
    "ceph_cluster": "external-pve-ceph",
    "ceph_osds_on_node": ["osd.6", "osd.7"],
    "repair_switch": OUTLET,
    "check_interval_s": 60,
    "auto_repair_enabled_default": True,
}


class JumpingLoop(asyncio.SelectorEventLoop):
    """An event loop that never waits: its clock jumps to the next thing to do."""

    def __init__(self) -> None:
        loop = self
        self._jumped = 0.0

        class Jump(selectors.SelectSelector):
            def select(self, timeout: Optional[float] = None) -> list:
                assert timeout is not None, "nothing left to do: the scenario waits for ever"
                loop._jumped += timeout
                return super().select(0)

        super().__init__(Jump())

    def time(self) -> float:
        return self._jumped


class House:
    def __init__(self, *, first_install: bool = False) -> None:
        self.states: dict[str, dict] = {}
        self.scripts: dict[str, dict] = {}
        self.script_runs: dict[str, asyncio.Task] = {}
        self.cuts: list[float] = []  # when the outlet went off
        self.reloads = 0
        self.boot_s: Optional[float] = 180  # None: the server does not come back
        self.up = {name: [(START - 10 * HOUR, 1)] for name in ("pve04", "twin-top", "twin-bottom")}
        self.osds_down: set[str] = {"osd.12"}
        self.osds_out: set[str] = {"osd.12"}
        self.ceph_health = 0.0
        self.prometheus_fails = False
        self.prometheus_stopped_at: Optional[float] = None
        self.power = "on"  # the outlet itself; ``states`` is what Home Assistant shows
        self.frozen = False  # Home Assistant gets no news about the outlet and keeps its old state
        self.lost_turn_ons = 0  # accepted by Home Assistant, never done by the outlet
        self.refused_turn_ons = 0  # an error in Home Assistant, because UniFi does not answer
        self.outlet_gone_after_off = False
        self.after: list[tuple[Callable[[str, dict], bool], Callable[[], None]]] = []
        self.set(OUTLET, "on", at=START - 10 * HOUR)
        if not first_install:
            self.set(TOGGLE, "on", at=START - 10 * HOUR)
            self.set(DELAY, "15.0", at=START - 10 * HOUR)
            self.set(RECORD, RepairRecord().encode(), at=START - 10 * HOUR)

    # -- the clock and what happens on it

    @property
    def now(self) -> float:
        try:
            return START + asyncio.get_running_loop().time()
        except RuntimeError:
            return START

    def set(self, entity_id: str, state: str, at: Optional[float] = None) -> None:
        before = self.states.get(entity_id)
        changed = self.now if at is None else at
        if before and before["state"] == state:
            changed = before["changed"]
        self.states[entity_id] = {"state": state, "changed": changed}
        if entity_id == OUTLET and state in ("on", "off"):
            self.power = state

    def server(self, name: str, value: int, at: Optional[float] = None) -> None:
        when = self.now if at is None else at
        self.up[name] = [event for event in self.up[name] if event[0] < when] + [(when, value)]

    @property
    def outlet(self) -> str:
        return self.states.get(OUTLET, {}).get("state", "missing")

    def switch(self, state: str) -> None:
        """The outlet itself, whoever asked."""
        if state == self.power:
            return
        self.power = state
        if not self.frozen:
            self.set(OUTLET, state)
        if state == "off":
            self.cuts.append(self.now)
            self.server("pve04", 0)
            if self.outlet_gone_after_off:
                del self.states[OUTLET]
        elif self.boot_s is not None:
            self.server("pve04", 1, at=self.now + self.boot_s)

    # -- Home Assistant

    def do(self, service: str, data: dict) -> None:
        entity_id = data.get("entity_id")
        if entity_id not in self.states:
            return  # Home Assistant says success and does nothing
        if service in ("switch/turn_on", "switch/turn_off"):
            if self.outlet == "unavailable":
                return
            if service == "switch/turn_on" and self.refused_turn_ons:
                self.refused_turn_ons -= 1
                raise HaDirectError("HTTP 500")
            if service == "switch/turn_on" and self.lost_turn_ons:
                self.lost_turn_ons -= 1
                return
            self.switch(service.removeprefix("switch/turn_"))
        elif service in ("input_text/set_value", "input_number/set_value"):
            self.set(entity_id, str(data["value"]))
        elif service in ("input_boolean/turn_on", "input_boolean/turn_off"):
            self.set(entity_id, service.removeprefix("input_boolean/turn_"))
        elif service == "script/turn_on":
            self.stop_script(entity_id)
            self.set(entity_id, "on")
            self.script_runs[entity_id] = asyncio.get_running_loop().create_task(self.run_script(entity_id))
        elif service == "script/turn_off":
            self.stop_script(entity_id)
            self.set(entity_id, "off")
        else:
            raise AssertionError(f"unexpected service {service}")

    def stop_script(self, entity_id: str) -> None:
        if run := self.script_runs.pop(entity_id, None):
            run.cancel()

    async def run_script(self, entity_id: str) -> None:
        """Plays the script as it was given to Home Assistant, by the rules of its helpers/script.py."""
        wait, repeat = self.scripts[entity_id]["sequence"]
        await asyncio.sleep(datetime.timedelta(**wait["delay"]).total_seconds())
        try:
            for index in itertools.count(1):
                for step in repeat["repeat"]["sequence"]:
                    if "delay" in step:
                        await asyncio.sleep(datetime.timedelta(**step["delay"]).total_seconds())
                        continue
                    try:
                        self.do(step["action"].replace(".", "/"), step["target"])
                    except HaDirectError:
                        if not step.get("continue_on_error"):
                            return  # an error ends a script
                if self.is_over(repeat["repeat"]["until"], index):
                    return
        finally:
            if self.script_runs.get(entity_id) is asyncio.current_task():
                self.set(entity_id, "off")

    def is_over(self, conditions: list[dict], index: int) -> bool:
        for condition in conditions:
            if condition["condition"] == "state":
                found = self.states.get(condition["entity_id"])
                if found is None:
                    return True  # an error in the condition ends the loop
                if found["state"] != condition["state"]:
                    return False
            else:
                text = jinja2.Template(condition["value_template"]).render(
                    repeat={"index": index},
                    is_state=lambda entity_id, state: self.states.get(entity_id, {}).get("state") == state,
                )
                if text.lower() != "true":
                    return False
        return True

    def restart_home_assistant(self) -> None:
        for entity_id in list(self.script_runs):
            self.stop_script(entity_id)
            self.set(entity_id, "off")

    # -- Prometheus

    def samples(self, name: str, window_s: float) -> tuple:
        end = self.now if self.prometheus_stopped_at is None else min(self.now, self.prometheus_stopped_at)
        found = []
        at = (end - 7) // 60 * 60 + 7
        while at > self.now - window_s:
            found.append((float(at), float([value for since, value in self.up[name] if since <= at][-1])))
            at -= 60
        return tuple(reversed(found))

    async def recent_samples(self, selector: str, window_s: int) -> list[Series]:
        await asyncio.sleep(0.05)
        if self.prometheus_fails:
            raise PrometheusQueryError("HTTP 503")
        if "pve_up" in selector:
            return [Series({"__name__": "pve_up", "id": f"node/{name}"}, self.samples(name, window_s)) for name in self.up]
        assert 'storage_cluster="external-pve-ceph"' in selector
        at = self.now - 10
        found = [Series({"__name__": "ceph_health_status"}, ((at, self.ceph_health),))]
        for osd in ("osd.1", "osd.6", "osd.7", "osd.12"):
            down = osd in self.osds_down or (osd in ("osd.6", "osd.7") and self.up["pve04"][-1][1] == 0)
            found.append(Series({"__name__": "ceph_osd_up", "ceph_daemon": osd}, ((at, 0.0 if down else 1.0),)))
            found.append(Series({"__name__": "ceph_osd_in", "ceph_daemon": osd}, ((at, 0.0 if osd in self.osds_out else 1.0),)))
        return found


class Line:
    """How one AppDaemon talks to the house: what ``HaDirectClient`` is for the checker."""

    def __init__(self, house: House) -> None:
        self.house = house
        self.steps: list[tuple[str, dict]] = []
        self.dead = False
        #: Asked at every step with its number since the cut was written down (None before that).
        self.fault: Callable[[Optional[int], str, dict], Optional[str]] = lambda number, what, data: None
        self._written_at: Optional[int] = None

    async def _step(self, what: str, data: dict, act: Callable[[], Any]) -> Any:
        if self.dead:
            await asyncio.Event().wait()
        if what == "input_text/set_value" and '"cut"' in data["value"] and self._written_at is None:
            self._written_at = len(self.steps)
        number = None if self._written_at is None else len(self.steps) - self._written_at
        self.steps.append((what, data))
        await asyncio.sleep(0.1)
        fault = self.fault(number, what, data)
        if fault == "dies":
            self.dead = True
            await asyncio.Event().wait()
        if fault == "fails":
            raise HaDirectError("refused")
        result = act()
        for wanted, then in list(self.house.after):
            if wanted(what, data):
                self.house.after.remove((wanted, then))
                then()
        if fault == "dies after":
            self.dead = True
            await asyncio.Event().wait()
        if fault == "answer lost":
            raise HaDirectError("no answer")
        return result

    async def get_state(self, entity_id: str) -> Optional[dict]:
        def read() -> Optional[dict]:
            found = self.house.states.get(entity_id)
            return found and {
                "entity_id": entity_id,
                "state": found["state"],
                "last_changed": datetime.datetime.fromtimestamp(found["changed"], datetime.timezone.utc).isoformat(),
            }

        return await self._step("read", {"entity_id": entity_id}, read)

    async def call_service(self, service: str, **data: Any) -> None:
        await self._step(service, data, lambda: self.house.do(service, data))


def ok_result() -> dict:
    return {"success": True, "ad_status": "OK"}


class AppDaemon:
    """One run of AppDaemon with the checker in it."""

    def __init__(self, house: House, args: Optional[dict] = None, *, without: tuple = ()) -> None:
        self.house = house
        self.line = Line(house)
        self.reports: list[dict] = []
        self.logs: list[str] = []
        self.app = app = mod.ProxmoxHostChecker(MagicMock(), MagicMock())
        app.args = {key: value for key, value in {**ARGS, **(args or {})}.items() if key not in without}
        app.log = lambda message, level="INFO", **kw: self.logs.append(f"{level} {message}")
        app.fire_event = self._fired
        app.listen_event = MagicMock()
        app.run_in = MagicMock()
        app.run_every = MagicMock()
        app.add_entity = AsyncMock()
        app.create_task = lambda coro: asyncio.get_running_loop().create_task(coro)
        app.get_state = self._cached_state
        app.call_service = lambda service, **data: asyncio.get_running_loop().create_task(self._service(service, data))
        app._now = lambda: house.now

    async def _cached_state(self, entity_id: str, attribute: Optional[str] = None) -> Any:
        return self.house.states.get(entity_id, {}).get("state")

    async def _service(self, service: str, data: dict) -> dict:
        if self.line.dead:
            await asyncio.Event().wait()
        try:
            self.house.do(service, data)
        except HaDirectError:
            return {"success": False}
        return ok_result()

    def _fired(self, event: str, command: str, payload: str) -> None:
        assert event == "health_check_command"
        if not self.line.dead:
            self.reports.append({"command": command, "at": self.house.now, **json.loads(payload)})

    async def start(self) -> "AppDaemon":
        house = self.house
        provisioner = MagicMock()

        async def ensure_helper(kind: str, name: str, **kw: Any) -> bool:
            entity_id = f"{kind}.{name.lower().replace(' ', '_')}"
            if entity_id in house.states:
                return False
            house.set(entity_id, {"input_boolean": "off", "input_number": "10.0"}.get(kind, "unknown"))
            return True

        async def ensure_script(name: str, config: dict) -> bool:
            if f"script.{name}" in house.states:
                return False
            house.scripts[f"script.{name}"] = config
            house.set(f"script.{name}", "off")
            return True

        async def render_template(template: str) -> str:
            return "entry-1" if OUTLET in template else "None"

        async def reload_config_entry(entry_id: str) -> None:
            assert entry_id == "entry-1"
            house.reloads += 1
            if OUTLET not in house.states:
                house.set(OUTLET, "off")

        provisioner.ensure_helper, provisioner.ensure_script = ensure_helper, ensure_script
        admin = MagicMock()
        admin.render_template, admin.reload_config_entry = render_template, reload_config_entry
        self.app.initialize()
        with (
            patch.object(mod, "HAProvisioner", return_value=provisioner),
            patch.object(mod, "HaDirectClient", return_value=self.line),
            patch.object(mod, "HaAdminClient", return_value=admin),
            patch.object(mod, "PrometheusQueryClient", return_value=house),
        ):
            await self.app._async_startup()
        self.ticking = asyncio.get_running_loop().create_task(self._tick())
        return self

    async def _tick(self) -> None:
        await self.app._first_check({})
        while True:
            await asyncio.sleep(60)
            asyncio.get_running_loop().create_task(self.app._check_tick({}))

    async def press(self, action: str = "start_repair", **data: Any) -> None:
        await self.app._on_repair_command("health_check_repair_pve04", {"action": action, **data}, {})

    def die(self) -> None:
        self.line.dead = True
        self.ticking.cancel()

    # -- what the dashboard and the pager see

    @property
    def check(self) -> dict:
        return [report["results"][0] for report in self.reports if report.get("results")][-1]

    @property
    def repair(self) -> dict:
        return self.reports[-1]["repair_state"]

    @property
    def events(self) -> list[dict]:
        return [event for report in self.reports for event in report.get("repair_events", [])]


def play(scenario) -> None:
    """Run one scenario and then stop whatever is still running."""
    loop = JumpingLoop()
    asyncio.set_event_loop(loop)
    clock = lambda: datetime.datetime.fromtimestamp(START + loop.time(), datetime.timezone.utc)  # noqa: E731
    try:
        with patch.object(switch_power_cycle, "_utcnow", clock):
            loop.run_until_complete(scenario)
    finally:
        rest = asyncio.all_tasks(loop)
        for task in rest:
            task.cancel()
        loop.run_until_complete(asyncio.gather(*rest, return_exceptions=True))
        asyncio.set_event_loop(None)
        loop.close()


async def an_outage(house: House, ad: Optional[AppDaemon] = None, **kw: Any) -> AppDaemon:
    """pve04 hangs one minute after the start."""
    ad = await (ad or AppDaemon(house, **kw)).start()
    await asyncio.sleep(MINUTE)
    house.server("pve04", 0)
    return ad


async def until(happened: Callable[[], Any], within_s: float = HOUR) -> None:
    for _ in range(int(within_s)):
        if happened():
            return
        await asyncio.sleep(1)
    raise AssertionError("it did not happen")


def record(house: House) -> Optional[RepairRecord]:
    return RepairRecord.decode(house.states[RECORD]["state"])


# ---------------------------------------------------------------------------
# The repair as it should be
# ---------------------------------------------------------------------------


class TestARepairThatWorks:
    def test_from_the_outage_to_the_recovery(self):
        async def scenario():
            house = House()
            ad = await an_outage(house)
            hung_at = house.now
            await asyncio.sleep(10 * MINUTE)
            assert house.cuts == []
            assert ad.repair["status"] == "pending"
            assert ad.check["status"] == "critical"
            await asyncio.sleep(7 * MINUTE)
            assert len(house.cuts) == 1
            assert 15 * MINUTE <= house.cuts[0] - hung_at < 18 * MINUTE
            assert house.outlet == "on"
            assert ad.repair["status"] == "in_progress"
            await asyncio.sleep(5 * MINUTE)
            assert ad.check == {"name": "Proxmox status", "status": "ok", "detail": "online"}
            assert [event["result"] for event in ad.events] == ["success"]
            await asyncio.sleep(2 * MINUTE)
            assert ad.repair["status"] == "idle"
            assert record(house).phase == ""
            assert len(record(house).attempts) == 1
            assert house.states[SCRIPT]["state"] == "off"
            assert len(house.cuts) == 1

        play(scenario())

    def test_it_is_written_down_and_the_net_hangs_before_the_power_goes(self):
        async def scenario():
            house = House()
            seen = []
            house.after.append(
                (
                    lambda what, data: what == "switch/turn_off",
                    lambda: seen.append((record(house).phase, house.states[SCRIPT]["state"])),
                )
            )
            await an_outage(house)
            await asyncio.sleep(20 * MINUTE)
            assert seen == [("cut", "on")]

        play(scenario())

    def test_the_power_is_off_for_thirty_seconds(self):
        async def scenario():
            house = House()
            await an_outage(house)
            await asyncio.sleep(20 * MINUTE)
            assert 30 <= house.states[OUTLET]["changed"] - house.cuts[0] < 32

        play(scenario())

    def test_on_the_first_install_it_makes_what_it_needs(self):
        async def scenario():
            house = House(first_install=True)
            ad = await AppDaemon(house).start()
            await asyncio.sleep(2 * MINUTE)
            assert house.states[TOGGLE]["state"] == "on"
            assert float(house.states[DELAY]["state"]) == 15
            assert record(house) == RepairRecord()
            assert ad.repair["auto_repair_delay_bounds"] == {"min": 10, "max": 120, "step": 5}
            assert "pve04" in ad.repair["auto_repair_note"]
            house.server("pve04", 0)
            await asyncio.sleep(20 * MINUTE)
            assert len(house.cuts) == 1

        play(scenario())

    def test_it_registers_as_a_checker_with_a_repair(self):
        async def scenario():
            ad = await AppDaemon(House(), {"alerting": {"alertname": "Pve04Offline"}}).start()
            first = ad.reports[0]
            assert first["command"] == "register_checker"
            assert first["supports_repair"] is True
            assert first["check_names"] == ["Proxmox status"]
            assert first["alerting"] == {"alertname": "Pve04Offline"}

        play(scenario())


    def test_the_production_entry_is_complete_and_keeps_the_rules(self):
        entry = _prod_entry("pve04_health_checker")

        async def scenario():
            house = House()
            for name in entry["other_nodes"]:
                house.up.setdefault(name, [(START - 10 * HOUR, 1)])
            with patch.dict("os.environ", {"HA_URL": "http://ha.test:8123", "PROMETHEUS_HEALTH_URL": "http://prometheus.test:9090"}):
                ad = await an_outage(house, AppDaemon(house, entry, without=("ha_url", "prometheus_url")))
            assert ad.app._missing == ""
            assert (ad.app._off_s, ad.app._recovery_s, ad.app._min_interval_s, ad.app._max_per_24h) == (30, 900, 21600, 2)
            assert ad.repair["auto_repair_enabled"] is True and ad.repair["auto_repair_delay_min"] == 15
            await asyncio.sleep(25 * MINUTE)
            assert len(house.cuts) == 1
            assert ad.check["status"] == "ok"

        play(scenario())


# ---------------------------------------------------------------------------
# No power cut
# ---------------------------------------------------------------------------


def _record_says(record_: Any) -> Callable[[House], None]:
    text = record_ if isinstance(record_, str) else record_.encode()
    return lambda house: house.set(RECORD, text)


def _nothing_about(name: str) -> Callable[[House], None]:
    return lambda house: house.up.pop(name)


def _make(**values: Any) -> Callable[[House], None]:
    return lambda house: [setattr(house, name, value) for name, value in values.items()] and None


#: What is wrong while pve04 is offline, and a word the detail must have.
HOLDS = {
    "another node is offline": (lambda h: h.server("twin-top", 0, at=h.now - MINUTE), "twin-top"),
    "another node is missing": (_nothing_about("twin-bottom"), "twin-bottom"),
    "Ceph reports an error": (_make(ceph_health=2.0), "Ceph"),
    "Ceph health is unknown": (_make(ceph_health=float("nan")), "Ceph"),
    "a disk is down elsewhere": (_make(osds_down={"osd.1"}, osds_out=set()), "osd.1"),
    "the outlet is off": (lambda h: h.set(OUTLET, "off"), "switched off by hand"),
    "the outlet is unavailable": (lambda h: h.set(OUTLET, "unavailable"), "outlet"),
    "the outlet is missing": (lambda h: h.states.pop(OUTLET), "outlet"),
    "auto-repair is off": (lambda h: h.set(TOGGLE, "off"), "auto-repair is off"),
    "the auto-repair switch is unavailable": (lambda h: h.set(TOGGLE, "unavailable"), "auto-repair"),
    "the auto-repair switch is missing": (lambda h: h.states.pop(TOGGLE), "auto-repair"),
    "a power cycle five hours ago": (_record_says(RepairRecord(attempts=(START - 5 * HOUR,))), "6 h"),
    "two power cycles today": (_record_says(RepairRecord(attempts=(START - 20 * HOUR, START - 8 * HOUR))), "24 h"),
}


async def an_outage_with(house: House, name: str) -> AppDaemon:
    """The record is read once, at the start. Everything else goes wrong together with pve04."""
    spoil = HOLDS[name][0]
    if "power cycle" in name:
        spoil(house)
        return await an_outage(house)
    ad = await an_outage(house)
    spoil(house)
    return ad


class TestNoPowerCut:
    @pytest.mark.parametrize("name", HOLDS)
    def test_while_something_is_wrong(self, name):
        """It says why, and it does not keep the pager waiting for a repair that will not come."""
        word = HOLDS[name][1]

        async def scenario():
            house = House()
            ad = await an_outage_with(house, name)
            await asyncio.sleep(50 * MINUTE)
            assert house.cuts == []
            assert ad.check["status"] == "critical"
            assert word in ad.check["detail"]
            assert word in ad.repair["detail"]
            assert ad.repair["status"] == "idle"

        play(scenario())

    @pytest.mark.parametrize("name", [name for name in HOLDS if "power cycle" not in name])
    def test_when_it_goes_wrong_at_the_last_moment(self, name):
        """Everything was fine when the repair began: the second look, right before the cut, sees it."""
        spoil, _word = HOLDS[name]

        async def scenario():
            house = House()
            house.after.append((lambda what, data: what == "script/turn_on", lambda: spoil(house)))
            ad = await an_outage(house)
            await asyncio.sleep(50 * MINUTE)
            assert any(what == "script/turn_on" for what, _ in ad.line.steps), "the repair had begun"
            assert house.cuts == []
            assert record(house) == RepairRecord(), "a power cycle that never was does not count"
            assert house.states[SCRIPT]["state"] == "off"
            assert ad.repair["status"] == "idle"

        play(scenario())

    @pytest.mark.parametrize(
        "spoil",
        [
            pytest.param(_make(prometheus_fails=True), id="Prometheus does not answer"),
            pytest.param(_make(prometheus_stopped_at=START - 1), id="Prometheus stopped collecting"),
            pytest.param(_nothing_about("pve04"), id="pve04 is missing from the answer"),
        ],
    )
    def test_without_data_the_status_is_unknown(self, spoil):
        async def scenario():
            house = House()
            ad = await AppDaemon(house).start()
            house.server("pve04", 0)
            spoil(house)
            await asyncio.sleep(50 * MINUTE)
            assert house.cuts == []
            assert ad.check["status"] == "unknown"
            assert ad.repair["status"] == "idle"

        play(scenario())

    def test_when_the_data_ends_during_the_waiting_time(self):
        async def scenario():
            house = House()
            ad = await an_outage(house)
            await asyncio.sleep(12 * MINUTE)
            assert ad.repair["status"] == "pending"
            house.prometheus_stopped_at = house.now
            await asyncio.sleep(HOUR)
            assert house.cuts == []
            assert ad.repair["status"] == "idle"
            house.prometheus_stopped_at = None
            await asyncio.sleep(5 * MINUTE)
            assert len(house.cuts) == 1, "Prometheus has the whole time after all"

        play(scenario())

    def test_when_the_server_comes_back_in_time(self):
        """A normal reboot."""

        async def scenario():
            house = House()
            ad = await an_outage(house)
            await asyncio.sleep(13 * MINUTE)
            house.server("pve04", 1)
            await asyncio.sleep(HOUR)
            assert house.cuts == []
            assert ad.repair["status"] == "idle"

        play(scenario())

    @pytest.mark.parametrize("text", ["unknown", "", "unavailable", '{"v":1,"a":[18', "hello"])
    def test_when_the_kept_record_cannot_be_read(self, text):
        async def scenario():
            house = House()
            house.set(RECORD, text)
            house.server("pve04", 0, at=START - 2 * MINUTE)
            ad = await AppDaemon(house).start()
            await asyncio.sleep(HOUR)
            assert house.cuts == []
            assert "record" in ad.repair["detail"]

        play(scenario())

    def test_a_record_that_could_not_be_read_blocks_for_a_day(self):
        """Nobody knows what was in it. Once pve04 is online a new one is begun, as if two were used up."""

        async def scenario():
            house = House()
            house.set(RECORD, "hello")
            await AppDaemon(house).start()
            await asyncio.sleep(5 * MINUTE)
            assert len(record(house).attempts) == 2
            house.server("pve04", 0)
            await asyncio.sleep(23 * HOUR)
            assert house.cuts == []

        play(scenario())

    def test_when_the_record_cannot_be_written(self):
        async def scenario():
            house = House()
            ad = AppDaemon(house)
            ad.line.fault = lambda number, what, data: "fails" if what == "input_text/set_value" else None
            await an_outage(house, ad)
            await asyncio.sleep(HOUR)
            assert house.cuts == []
            assert "record" in ad.repair["detail"]
            assert ad.repair["status"] == "idle"

        play(scenario())

    def test_when_home_assistant_says_yes_and_writes_nothing(self):
        async def scenario():
            house = House()
            ad = await an_outage(house)
            original = house.do
            house.do = lambda service, data: None if service == "input_text/set_value" else original(service, data)
            await asyncio.sleep(HOUR)
            assert house.cuts == []
            assert "record" in ad.repair["detail"]
            house.do = original
            await asyncio.sleep(5 * MINUTE)
            assert len(house.cuts) == 1

        play(scenario())

    def test_a_deleted_record_is_made_again_with_what_was_in_it(self):
        async def scenario():
            house = House()
            house.set(RECORD, RepairRecord(attempts=(START - 5 * HOUR,)).encode())
            await an_outage(house)
            await asyncio.sleep(5 * MINUTE)
            del house.states[RECORD]
            await asyncio.sleep(5 * MINUTE)
            assert record(house).attempts == (START - 5 * HOUR,)

        play(scenario())

    @pytest.mark.parametrize("state", ["off", "gone"])
    def test_when_the_safety_net_does_not_hang(self, state):
        async def scenario():
            house = House()
            ad = await an_outage(house)
            original = house.do
            house.do = lambda service, data: None if service == "script/turn_on" else original(service, data)
            if state == "gone":
                del house.states[SCRIPT]
            await asyncio.sleep(HOUR)
            assert house.cuts == []
            assert "safety" in ad.repair["detail"]
            assert record(house) == RepairRecord()

        play(scenario())

    @pytest.mark.parametrize("missing", ["other_nodes", "ceph_cluster", "ceph_osds_on_node", "repair_switch", "node"])
    def test_with_half_a_configuration_not_even_by_hand(self, missing):
        async def scenario():
            house = House()
            ad = await an_outage(house, without=(missing,))
            await asyncio.sleep(HOUR)
            await ad.press()
            await asyncio.sleep(5 * MINUTE)
            assert house.cuts == []

        play(scenario())

    @pytest.mark.parametrize("missing", ["prometheus_url", "ha_url", "ha_token_env"])
    def test_without_prometheus_or_home_assistant(self, missing):
        async def scenario():
            house = House()
            ad = await an_outage(house, without=(missing,))
            await asyncio.sleep(HOUR)
            await ad.press()
            await asyncio.sleep(5 * MINUTE)
            assert house.cuts == []
            assert ad.check["status"] in ("unknown", "critical")

        play(scenario())


class TestTheWaitingTime:
    def test_it_begins_again_when_somebody_switches_the_outlet_at_the_last_moment(self):
        """The power was away and is back, a moment before we would have cut it."""

        async def scenario():
            house = House()
            house.after.append(
                (
                    lambda what, data: what == "script/turn_on",
                    lambda: (house.set(OUTLET, "off"), house.set(OUTLET, "on")),
                )
            )
            await an_outage(house)
            await asyncio.sleep(28 * MINUTE)
            assert house.cuts == []
            await asyncio.sleep(5 * MINUTE)
            assert len(house.cuts) == 1

        play(scenario())

    def test_it_begins_again_when_auto_repair_is_switched_on(self):
        """The end of maintenance: the server is still booting and must not lose its power."""

        async def scenario():
            house = House()
            house.set(TOGGLE, "off")
            await an_outage(house)
            await asyncio.sleep(HOUR)
            house.set(TOGGLE, "on")
            await asyncio.sleep(13 * MINUTE)
            assert house.cuts == []
            await asyncio.sleep(5 * MINUTE)
            assert len(house.cuts) == 1

        play(scenario())

    def test_it_begins_again_when_somebody_switched_the_outlet(self):
        async def scenario():
            house = House()
            await an_outage(house)
            await asyncio.sleep(12 * MINUTE)
            house.set(OUTLET, "off")
            await asyncio.sleep(MINUTE)
            house.set(OUTLET, "on")
            await asyncio.sleep(13 * MINUTE)
            assert house.cuts == []
            await asyncio.sleep(5 * MINUTE)
            assert len(house.cuts) == 1

        play(scenario())

    def test_cancel_begins_it_again_and_survives_a_restart(self):
        async def scenario():
            house = House()
            ad = await an_outage(house)
            await asyncio.sleep(13 * MINUTE)
            await ad.press("cancel_repair")
            assert ad.repair["status"] == "idle"
            ad.die()
            ad = await AppDaemon(house).start()
            await asyncio.sleep(13 * MINUTE)
            assert house.cuts == []
            await asyncio.sleep(5 * MINUTE)
            assert len(house.cuts) == 1

        play(scenario())

    def test_the_helper_sets_it(self):
        async def scenario():
            house = House()
            house.set(DELAY, "30.0")
            await an_outage(house)
            await asyncio.sleep(28 * MINUTE)
            assert house.cuts == []
            await asyncio.sleep(5 * MINUTE)
            assert len(house.cuts) == 1

        play(scenario())

    def test_the_card_can_set_it_and_switch_auto_repair_off(self):
        async def scenario():
            house = House()
            ad = await an_outage(house)
            await asyncio.sleep(5 * MINUTE)
            await ad.press("update_repair_config", auto_repair_enabled=False, auto_repair_delay_min=20)
            assert house.states[TOGGLE]["state"] == "off"
            assert float(house.states[DELAY]["state"]) == 20
            assert ad.repair["status"] == "idle"
            assert ad.repair["auto_repair_enabled"] is False

        play(scenario())

    def test_a_restart_does_not_begin_it_again(self):
        async def scenario():
            house = House()
            ad = await an_outage(house)
            await asyncio.sleep(13 * MINUTE)
            ad.die()
            await AppDaemon(house).start()
            await asyncio.sleep(5 * MINUTE)
            assert len(house.cuts) == 1

        play(scenario())


class TestRepairPressedByAPerson:
    def test_it_skips_the_waiting_time(self):
        async def scenario():
            house = House()
            ad = await an_outage(house)
            await asyncio.sleep(3 * MINUTE)
            await ad.press()
            await asyncio.sleep(2 * MINUTE)
            assert len(house.cuts) == 1
            assert house.outlet == "on"

        play(scenario())

    @pytest.mark.parametrize("offline_for", [None, 0])
    def test_not_while_pve04_is_online(self, offline_for):
        """Nor right after its first missed status: one bad reading is not an outage."""

        async def scenario():
            house = House()
            ad = await AppDaemon(house).start()
            await asyncio.sleep(MINUTE)
            if offline_for is not None:
                house.server("pve04", 0)
                await asyncio.sleep(offline_for + 15)
            await ad.press()
            assert ad.repair["status"] == "failed"
            await asyncio.sleep(5)
            assert house.cuts == []

        play(scenario())

    @pytest.mark.parametrize("name", [name for name in HOLDS if "auto-repair" not in name and "power cycle" not in name])
    def test_not_while_something_is_wrong(self, name):
        word = HOLDS[name][1]

        async def scenario():
            house = House()
            ad = await an_outage_with(house, name)
            await asyncio.sleep(5 * MINUTE)
            await ad.press()
            assert ad.repair["status"] == "failed"
            assert word in ad.repair["detail"]
            await asyncio.sleep(HOUR)
            assert house.cuts == []

        play(scenario())

    @pytest.mark.parametrize("name", [name for name in HOLDS if "auto-repair" in name or "power cycle" in name])
    def test_the_rules_of_the_automatic_repair_do_not_bind_a_person(self, name):
        async def scenario():
            house = House()
            ad = await an_outage_with(house, name)
            await asyncio.sleep(5 * MINUTE)
            await ad.press()
            await asyncio.sleep(2 * MINUTE)
            assert len(house.cuts) == 1
            assert house.outlet == "on"

        play(scenario())

    def test_with_an_unreadable_record_a_new_one_is_begun(self):
        async def scenario():
            house = House()
            house.set(RECORD, "hello")
            house.server("pve04", 0)
            ad = await AppDaemon(house).start()
            await asyncio.sleep(5 * MINUTE)
            await ad.press()
            await asyncio.sleep(2 * MINUTE)
            assert len(house.cuts) == 1
            assert len(record(house).attempts) == 3

        play(scenario())

    def test_a_second_press_does_nothing_while_the_first_runs(self):
        async def scenario():
            house = House()
            ad = await an_outage(house)
            await asyncio.sleep(3 * MINUTE)
            await asyncio.gather(ad.press(), ad.press(), ad.app._run_checks())
            for _ in range(20):
                await asyncio.sleep(20)
                await ad.press()
            assert len(house.cuts) == 1

        play(scenario())


# ---------------------------------------------------------------------------
# The outlet must be on in the end
# ---------------------------------------------------------------------------

#: A power cycle talks to Home Assistant about twenty times. Every one of them is tried below.
STEPS = range(24)


class TestThePowerComesBack:
    def test_the_steps_below_cover_a_whole_power_cycle(self):
        async def scenario():
            house = House()
            ad = await an_outage(house)
            await asyncio.sleep(20 * MINUTE)
            after = ad.line.steps[ad.line._written_at :]
            done = [number for number, (what, data) in enumerate(after) if what == "script/turn_off"]
            assert done and done[0] < len(STEPS)

        play(scenario())

    @pytest.mark.parametrize("fault", ["dies", "dies after"])
    @pytest.mark.parametrize("step", STEPS)
    def test_when_appdaemon_dies_and_starts_again(self, step, fault):
        async def scenario():
            house = House()
            ad = AppDaemon(house)
            ad.line.fault = lambda number, what, data: fault if number == step else None
            await an_outage(house, ad)
            await until(lambda: ad.line.dead)
            await asyncio.sleep(MINUTE)
            ad.die()
            await AppDaemon(house).start()
            await asyncio.sleep(3 * MINUTE)
            assert house.outlet == "on"
            await asyncio.sleep(5 * HOUR)
            assert house.outlet == "on"
            assert len(house.cuts) <= 1, "not a second attempt after the restart"
            assert record(house).phase == "" or not house.cuts

        play(scenario())

    @pytest.mark.parametrize("fault", ["dies", "dies after"])
    @pytest.mark.parametrize("step", STEPS)
    def test_when_appdaemon_dies_and_does_not_come_back(self, step, fault):
        """Its pod needs the shared storage to start, and that is what hangs. Home Assistant does it."""

        async def scenario():
            house = House()
            ad = AppDaemon(house)
            ad.line.fault = lambda number, what, data: fault if number == step else None
            await an_outage(house, ad)
            await asyncio.sleep(30 * MINUTE)
            assert ad.line.dead
            assert house.outlet == "on"

        play(scenario())

    @pytest.mark.parametrize("fault", ["fails", "answer lost"])
    @pytest.mark.parametrize("lasts", [1, 5, 10_000])
    @pytest.mark.parametrize("step", STEPS)
    def test_when_home_assistant_fails(self, step, lasts, fault):
        """For one call, for five, or for a quarter of an hour."""

        async def scenario():
            house = House()
            ad = AppDaemon(house)
            broken_at: list[float] = []

            def broken(number, what, data):
                if number is None or not step <= number < step + lasts:
                    return None
                broken_at.append(house.now)
                return fault if house.now - broken_at[0] < 15 * MINUTE else None

            ad.line.fault = broken
            await an_outage(house, ad)
            # The way through AppDaemon's own connection is broken for as long.
            service = ad._service

            async def ws(name, data):
                if broken_at and lasts > 5 and house.now - broken_at[0] < 15 * MINUTE:
                    return None
                return await service(name, data)

            ad._service = ws
            await asyncio.sleep(HOUR)
            assert house.outlet == "on"
            await asyncio.sleep(4 * HOUR)
            assert house.outlet == "on"
            assert len(house.cuts) <= 1

        play(scenario())

    def test_when_home_assistant_restarts_in_between(self):
        """Its script is gone then. AppDaemon is still there."""

        async def scenario():
            house = House()
            house.after.append((lambda what, data: what == "switch/turn_off", house.restart_home_assistant))
            await an_outage(house)
            await asyncio.sleep(20 * MINUTE)
            assert len(house.cuts) == 1
            assert house.outlet == "on"

        play(scenario())

    @pytest.mark.parametrize("lost", [1, 2, 5, 9])
    def test_when_the_outlet_does_not_listen(self, lost):
        async def scenario():
            house = House()
            house.lost_turn_ons = lost
            ad = await an_outage(house)
            await asyncio.sleep(40 * MINUTE)
            assert house.lost_turn_ons == 0
            assert house.outlet == "on"
            assert ad.check["status"] == "ok"

        play(scenario())

    def test_the_pager_does_not_wait_while_the_outlet_stays_off(self):
        async def scenario():
            house = House()
            house.lost_turn_ons = 10_000
            ad = await an_outage(house)
            await asyncio.sleep(22 * MINUTE)
            assert house.outlet == "off"
            assert ad.repair["status"] == "failed"
            assert "did not turn back on" in ad.check["detail"]
            assert record(house).phase == "cut", "a restart must go on with it"
            house.prometheus_fails = True
            await asyncio.sleep(3 * MINUTE)
            assert ad.check["status"] == "critical", "without data from Proxmox this is still known"

        play(scenario())

    def test_when_only_the_direct_way_to_home_assistant_is_broken(self):
        async def scenario():
            house = House()
            ad = AppDaemon(house)
            ad.line.fault = lambda number, what, data: "fails" if what == "switch/turn_on" else None
            await an_outage(house, ad)
            await until(lambda: house.cuts)
            await asyncio.sleep(40)
            assert house.outlet == "on"

        play(scenario())

    def test_a_lost_answer_does_not_make_it_longer(self):
        async def scenario():
            house = House()
            ad = AppDaemon(house)
            ad.line.fault = lambda number, what, data: "answer lost" if what == "switch/turn_off" else None
            await an_outage(house, ad)
            await until(lambda: house.cuts)
            await asyncio.sleep(35)
            assert house.outlet == "on"

        play(scenario())

    def test_when_the_outlet_is_gone_from_home_assistant(self):
        """The UniFi integration drops its outlets sometimes, and only a reload brings them back."""

        async def scenario():
            house = House()
            house.outlet_gone_after_off = True
            ad = await an_outage(house)
            await asyncio.sleep(40 * MINUTE)
            assert house.reloads >= 1
            assert house.outlet == "on"
            assert ad.check["status"] == "ok"

        play(scenario())

    def test_the_reload_is_not_repeated_for_ever(self):
        async def scenario():
            house = House()
            house.outlet_gone_after_off = True
            await an_outage(house)
            await until(lambda: house.cuts)
            house.do = lambda service, data: None
            keep_gone = asyncio.get_running_loop().create_task(self._keep_gone(house))
            await asyncio.sleep(5 * HOUR)
            keep_gone.cancel()
            assert 1 <= house.reloads <= 3

        play(scenario())

    @staticmethod
    async def _keep_gone(house: House) -> None:
        while True:
            house.states.pop(OUTLET, None)
            await asyncio.sleep(1)

    def test_when_the_off_arrives_late(self):
        """Home Assistant did the turn_off after the turn_on. Nobody would look again."""

        async def scenario():
            house = House()
            await an_outage(house)
            await until(lambda: house.cuts and house.outlet == "on")
            await asyncio.sleep(20)
            house.switch("off")
            await asyncio.sleep(3 * MINUTE)
            assert house.outlet == "on"

        play(scenario())

    def test_an_off_later_than_that_was_a_person(self):
        async def scenario():
            house = House()
            house.boot_s = None
            ad = await an_outage(house)
            await asyncio.sleep(22 * MINUTE)
            assert len(house.cuts) == 1
            house.set(OUTLET, "off")
            await asyncio.sleep(HOUR)
            assert house.outlet == "off"
            assert "switched off by hand" in ad.check["detail"]
            assert ad.repair["status"] == "failed"

        play(scenario())

    def test_when_appdaemon_is_stopped_properly(self):
        """AppDaemon calls terminate() first: the power comes back at once."""

        async def scenario():
            house = House()
            ad = await an_outage(house)
            await until(lambda: house.cuts)
            assert house.outlet == "off"
            await ad.app.terminate()
            assert house.outlet == "on"

        play(scenario())

    def test_stopping_it_at_any_other_time_touches_nothing(self):
        async def scenario():
            house = House()
            house.set(OUTLET, "off")
            ad = await an_outage(house)
            await asyncio.sleep(HOUR)
            await ad.app.terminate()
            assert house.outlet == "off"

        play(scenario())

    def test_an_error_in_the_checker_itself(self):
        async def scenario():
            house = House()
            ad = await an_outage(house)
            original, calls = mod.turn_on_and_confirm, []

            async def broken(*args, **kwargs):
                calls.append(1)
                if len(calls) < 4:
                    raise RuntimeError("a bug")
                return await original(*args, **kwargs)

            with patch.object(mod, "turn_on_and_confirm", broken):
                await asyncio.sleep(40 * MINUTE)
            assert len(house.cuts) == 1
            assert house.outlet == "on"
            assert ad.check["status"] == "ok"
            assert any("error in the health check" in report["repair_state"]["detail"] for report in ad.reports)

        play(scenario())


    def turn_ons(self, ad: AppDaemon) -> int:
        return sum(what == "switch/turn_on" for what, _ in ad.line.steps)

    # -- the record cannot be read after a restart

    @pytest.mark.parametrize("answer", ["fails", "unavailable", "unknown"])
    def test_the_net_stays_while_the_record_cannot_be_read(self, answer):
        """AppDaemon dies after the cut, and the next one dies too, before it could read the record."""

        async def scenario():
            house = House()
            first = AppDaemon(house)
            first.line.fault = lambda number, what, data: "dies after" if what == "switch/turn_off" else None
            await an_outage(house, first)
            await until(lambda: first.line.dead)
            first.die()
            assert house.power == "off"

            second = AppDaemon(house)
            if answer == "fails":
                second.line.fault = lambda number, what, data: "fails" if data.get("entity_id") == RECORD else None
            else:
                house.set(RECORD, answer)
            await second.start()
            await asyncio.sleep(70)
            assert second.reports, "it has made its rounds"
            second.die()
            await asyncio.sleep(10 * MINUTE)
            assert house.power == "on"

        play(scenario())

    # -- Home Assistant shows an old "on"

    @pytest.mark.parametrize("lost", [1, 2, 5])
    def test_an_old_on_is_no_proof(self, lost):
        """The off got through, Home Assistant never saw it, and the first turn_ons are lost."""

        async def scenario():
            house = House()
            house.frozen, house.lost_turn_ons = True, lost
            ad = await an_outage(house)
            await asyncio.sleep(40 * MINUTE)
            assert len(house.cuts) == 1
            assert house.power == "on"
            assert ad.check["status"] == "ok"

        play(scenario())

    @pytest.mark.parametrize("again", [True, False])
    def test_an_old_on_and_appdaemon_dies(self, again):
        """Right after it has taken the old "on" for a new one."""

        async def scenario():
            house = House()
            house.frozen, house.lost_turn_ons = True, 2
            ad = await an_outage(house)
            await until(lambda: record(house).phase == "unseen")
            await asyncio.sleep(3)
            ad.die()
            assert house.power == "off"
            if again:
                await AppDaemon(house).start()
            await asyncio.sleep(12 * MINUTE)
            assert house.power == "on"
            assert len(house.cuts) == 1

        play(scenario())

    def test_an_old_on_and_appdaemon_dies_later(self):
        """It has made a round of checks in between. The script must still be there."""

        async def scenario():
            house = House()
            house.frozen, house.lost_turn_ons = True, 10_000
            ad = await an_outage(house)
            await until(lambda: record(house).phase == "unseen")
            await asyncio.sleep(100)
            assert "has not seen the outlet change" in ad.repair["detail"], "it does not say that the power is back"
            ad.die()
            house.lost_turn_ons = 0
            assert house.power == "off"
            await asyncio.sleep(5 * MINUTE)
            assert house.power == "on"

        play(scenario())

    def test_an_old_on_that_turns_out_to_be_on(self):
        """Home Assistant gets its news back. From then on an off is a person's again."""

        async def scenario():
            house = House()
            house.boot_s = None
            house.frozen, house.lost_turn_ons = True, 1
            ad = await an_outage(house)
            await until(lambda: house.cuts and house.power == "on")
            house.frozen = False
            house.set(OUTLET, "unavailable")
            await asyncio.sleep(1)
            house.set(OUTLET, "on")
            await asyncio.sleep(70)
            assert record(house).phase == "wait"
            assert house.states[SCRIPT]["state"] == "off"
            await asyncio.sleep(4 * MINUTE)
            house.set(OUTLET, "off")
            await asyncio.sleep(HOUR)
            assert house.power == "off"
            assert "switched off by hand" in ad.repair["detail"]

        play(scenario())

    def test_the_script_comes_when_appdaemon_gets_nothing_through(self):
        """AppDaemon lives and tries. It must not put the script off with every try."""

        async def scenario():
            house = House()
            ad = AppDaemon(house)
            ad.line.fault = lambda number, what, data: "fails" if what == "switch/turn_on" else None
            ad.app.call_service = AsyncMock(return_value={"success": False})
            await an_outage(house, ad)
            await until(lambda: house.cuts)
            await asyncio.sleep(6 * MINUTE)
            assert house.power == "on"

        play(scenario())

    @pytest.mark.parametrize("again", [True, False])
    @pytest.mark.parametrize("after_min", [2, 6, 10])
    def test_an_old_on_that_turns_out_to_be_off(self, after_min, again):
        """Home Assistant gets its news back. That off is ours, however late it shows."""

        async def scenario():
            house = House()
            house.frozen, house.lost_turn_ons = True, 10_000
            ad = await an_outage(house)
            await until(lambda: record(house).phase == "unseen")
            await asyncio.sleep(after_min * MINUTE)
            if again:
                ad.die()
            house.frozen, house.lost_turn_ons = False, 0
            house.set(OUTLET, "off")
            if again:
                ad = await AppDaemon(house).start()
            await asyncio.sleep(2 * MINUTE)
            assert house.power == "on"
            await asyncio.sleep(10 * MINUTE)
            assert ad.check["status"] == "ok"
            assert len(house.cuts) == 1

        play(scenario())

    @pytest.mark.parametrize("again", [True, False])
    def test_a_person_who_switches_it_off_during_the_recovery(self, again):
        """The on was seen, so this off is not ours, also when AppDaemon was away meanwhile."""

        async def scenario():
            house = House()
            house.boot_s = None
            ad = await an_outage(house)
            await until(lambda: "power is back" in ad.repair["detail"])
            await asyncio.sleep(5 * MINUTE)
            if again:
                ad.die()
            house.set(OUTLET, "off")
            if again:
                ad = await AppDaemon(house).start()
            await asyncio.sleep(HOUR)
            await ad.app.terminate()
            assert house.power == "off"
            assert "switched off by hand" in ad.repair["detail"] or "did not help" in ad.repair["detail"]

        play(scenario())

    def test_after_the_failure_nobody_switches_it_any_more(self):
        """The page is out, and somebody may be working on the server. Home Assistant would not see it."""

        async def scenario():
            house = House()
            house.frozen, house.lost_turn_ons = True, 10_000
            ad = await an_outage(house)
            await until(lambda: ad.repair["status"] == "failed")
            await asyncio.sleep(2 * MINUTE)
            tried = self.turn_ons(ad)
            house.states.pop(OUTLET)
            await asyncio.sleep(10 * MINUTE)
            await ad.app.terminate()
            assert self.turn_ons(ad) == tried
            assert house.states[SCRIPT]["state"] == "off"

        play(scenario())

    def test_an_old_on_and_nothing_helps(self):
        """The page says where to look. After that the outlet belongs to the person who comes."""

        async def scenario():
            house = House()
            house.frozen, house.lost_turn_ons = True, 10_000
            ad = await an_outage(house)
            await asyncio.sleep(40 * MINUTE)
            assert ad.repair["status"] == "failed"
            assert ad.check["status"] == "critical"
            assert "never saw the outlet change" in ad.check["detail"]
            tried = self.turn_ons(ad)
            assert tried > 10
            await asyncio.sleep(2 * HOUR)
            assert self.turn_ons(ad) == tried
            assert len(house.cuts) == 1

        play(scenario())

    def test_with_a_new_on_it_is_said_once(self):
        async def scenario():
            house = House()
            house.boot_s = None
            ad = await an_outage(house)
            await asyncio.sleep(HOUR)
            assert self.turn_ons(ad) == 1

        play(scenario())

    # -- the script in Home Assistant is all that is left

    @staticmethod
    async def _only_the_script_is_left(house: House) -> None:
        ad = AppDaemon(house)
        ad.line.fault = lambda number, what, data: "dies after" if what == "switch/turn_off" else None
        await an_outage(house, ad)
        await until(lambda: ad.line.dead)
        ad.die()
        assert house.power == "off"

    def test_the_script_goes_on_when_unifi_does_not_answer(self):
        """An error of a call ends a script in Home Assistant, unless it is told to go on."""

        async def scenario():
            house = House()
            house.refused_turn_ons = 8
            await self._only_the_script_is_left(house)
            await asyncio.sleep(15 * MINUTE)
            assert house.refused_turn_ons == 0
            assert house.power == "on"

        play(scenario())

    def test_the_script_goes_on_when_the_outlet_is_gone(self):
        """A condition about an entity that does not exist ends a loop in Home Assistant."""

        async def scenario():
            house = House()
            house.outlet_gone_after_off = True
            await self._only_the_script_is_left(house)
            await asyncio.sleep(9 * MINUTE)
            house.set(OUTLET, "off")
            await asyncio.sleep(2 * MINUTE)
            assert house.power == "on"

        play(scenario())

    def test_the_script_does_not_trust_an_old_on(self):
        async def scenario():
            house = House()
            house.frozen, house.lost_turn_ons = True, 3
            await self._only_the_script_is_left(house)
            await asyncio.sleep(10 * MINUTE)
            assert house.power == "on"

        play(scenario())

    def test_the_net_hangs_again_after_a_restart_of_home_assistant(self):
        """The restart has ended the script. The outlet does not listen, and then AppDaemon dies too."""

        async def scenario():
            house = House()
            house.after.append((lambda what, data: what == "switch/turn_off", house.restart_home_assistant))
            house.lost_turn_ons = 10_000
            ad = await an_outage(house)
            await until(lambda: ad.repair["status"] == "failed")
            await asyncio.sleep(3 * MINUTE)
            ad.die()
            assert house.power == "off"
            house.lost_turn_ons = 0
            await asyncio.sleep(10 * MINUTE)
            assert house.power == "on"

        play(scenario())

    def test_the_net_hangs_again_for_an_off_that_arrives_late(self):
        async def scenario():
            house = House()
            ad = await an_outage(house)
            await until(lambda: house.cuts and house.power == "on")
            await asyncio.sleep(20)
            house.switch("off")
            house.lost_turn_ons = 2
            await until(lambda: record(house).phase == "cut")
            await asyncio.sleep(3)
            ad.die()
            assert house.power == "off"
            await asyncio.sleep(10 * MINUTE)
            assert house.power == "on"

        play(scenario())

    # -- the rest

    def test_a_late_off_that_is_seen_late(self):
        """AppDaemon was away when it happened. It counts when the outlet went off, not when we look."""

        async def scenario():
            house = House()
            ad = await an_outage(house)
            await until(lambda: "power is back" in ad.repair["detail"])
            ad.die()
            await asyncio.sleep(MINUTE)
            house.switch("off")
            await asyncio.sleep(5 * MINUTE)
            await AppDaemon(house).start()
            await asyncio.sleep(3 * MINUTE)
            assert house.power == "on"

        play(scenario())

    def test_a_failed_repair_stays_critical_without_data(self):
        """Prometheus stops during the repair. Nobody knows then whether the server is back."""

        async def scenario():
            house = House()
            house.boot_s = None
            ad = await an_outage(house)
            await until(lambda: house.cuts)
            house.prometheus_fails = True
            await asyncio.sleep(10 * MINUTE)
            assert ad.check["status"] == "unknown", "it still has time"
            await asyncio.sleep(10 * MINUTE)
            assert ad.repair["status"] == "failed"
            assert ad.check["status"] == "critical"
            again = await AppDaemon(house).start()
            await asyncio.sleep(2 * MINUTE)
            assert again.check["status"] == "critical"
            house.prometheus_fails = False
            house.server("pve04", 1)
            await asyncio.sleep(3 * MINUTE)
            assert again.check["status"] == "ok"

        play(scenario())

    def test_a_stopped_app_cuts_no_power(self):
        """It is stopped during the last look. Afterwards nobody would be there to switch it on."""

        async def scenario():
            house = House()
            ad = AppDaemon(house)
            started = []

            def stop(number, what, data):
                if number and not started:
                    started.append(asyncio.get_running_loop().create_task(ad.app.terminate()))

            ad.line.fault = stop
            await an_outage(house, ad)
            await asyncio.sleep(17 * MINUTE)
            assert started
            assert house.cuts == []

        play(scenario())

    def test_stopping_does_not_wait_for_ever(self):
        async def scenario():
            house = House()
            ad = await an_outage(house)
            await until(lambda: house.cuts)
            ad.line.fault = lambda number, what, data: "fails"
            ad.app.call_service = lambda service, **data: asyncio.get_running_loop().create_task(asyncio.Event().wait())
            await asyncio.wait_for(ad.app.terminate(), 20)

        play(scenario())

    def test_it_says_what_it_does_when_the_record_is_read_late(self):
        async def scenario():
            house = House()
            house.set(RECORD, RepairRecord((START - 60,), "cut", START - 60).encode())
            house.switch("off")
            ad = AppDaemon(house)
            asked = []

            def later(number, what, data):
                if data.get("entity_id") == RECORD and what == "read":
                    asked.append(1)
                    return "fails" if len(asked) == 1 else None

            ad.line.fault = later
            await ad.start()
            await until(lambda: ad.repair["status"] == "in_progress")
            await asyncio.sleep(3)
            assert house.power == "on"
            assert all("error" not in result["detail"] for report in ad.reports for result in report.get("results", []))

        play(scenario())


# ---------------------------------------------------------------------------
# One attempt
# ---------------------------------------------------------------------------


class TestOneAttempt:
    def test_a_server_that_does_not_come_back_gets_no_second_one(self):
        async def scenario():
            house = House()
            house.boot_s = None
            ad = await an_outage(house)
            await asyncio.sleep(35 * MINUTE)
            assert ad.repair["status"] == "failed"
            assert "15 min" in ad.repair["detail"]
            assert ad.check["status"] == "critical"
            assert [event["result"] for event in ad.events] == ["failed"]
            await asyncio.sleep(3 * 24 * HOUR)
            assert len(house.cuts) == 1
            assert house.outlet == "on"

        play(scenario())

    def test_a_status_from_before_the_power_cycle_is_no_success(self):
        """Proxmox needs some seconds to notice that a server has gone."""

        async def scenario():
            house = House()
            house.boot_s = None

            def seen_too_late():
                cut = house.cuts[0]
                house.up["pve04"] = [(START - 10 * HOUR, 1), (START + MINUTE, 0), (cut - 5, 1), (cut + 20, 0)]

            house.after.append((lambda what, data: what == "switch/turn_off", seen_too_late))
            ad = await an_outage(house)
            await asyncio.sleep(40 * MINUTE)
            assert [event["result"] for event in ad.events] == ["failed"]

        play(scenario())

    @pytest.mark.parametrize("after_min", [18, 25, 40])
    def test_not_after_a_restart_either(self, after_min):
        async def scenario():
            house = House()
            house.boot_s = None
            ad = await an_outage(house)
            await asyncio.sleep(after_min * MINUTE)
            ad.die()
            ad = await AppDaemon(house).start()
            await asyncio.sleep(24 * HOUR)
            assert len(house.cuts) == 1
            assert ad.repair["status"] == "failed"

        play(scenario())

    def test_a_restart_while_waiting_still_sees_the_success(self):
        async def scenario():
            house = House()
            house.boot_s = 10 * MINUTE
            ad = await an_outage(house)
            await asyncio.sleep(20 * MINUTE)
            ad.die()
            ad = await AppDaemon(house).start()
            await asyncio.sleep(10 * MINUTE)
            assert [event["result"] for event in ad.events] == ["success"]

        play(scenario())

    def test_the_next_outage_waits_for_six_hours_and_the_third_for_the_day(self):
        async def scenario():
            house = House()
            await an_outage(house)
            await asyncio.sleep(40 * MINUTE)
            for wanted_h in (6, 24):
                house.server("pve04", 0)
                while len(house.cuts) < (2 if wanted_h == 6 else 3):
                    await asyncio.sleep(MINUTE)
                assert house.cuts[-1] - house.cuts[0] >= wanted_h * HOUR
                assert house.cuts[-1] - house.cuts[0] < (wanted_h + 0.5) * HOUR
                await asyncio.sleep(30 * MINUTE)
                assert house.outlet == "on"

        play(scenario())

    def test_it_is_over_when_the_server_comes_back_by_itself(self):
        async def scenario():
            house = House()
            house.boot_s = None
            ad = await an_outage(house)
            await asyncio.sleep(HOUR)
            assert ad.repair["status"] == "failed"
            house.server("pve04", 1)
            await asyncio.sleep(3 * MINUTE)
            assert ad.repair["status"] == "idle"
            assert record(house).phase == ""

        play(scenario())

    def test_a_record_that_home_assistant_lost_is_written_again(self):
        """Home Assistant came back with an older state of its helpers."""

        async def scenario():
            house = House()
            house.boot_s = None
            await an_outage(house)
            await asyncio.sleep(HOUR)
            house.set(RECORD, RepairRecord().encode())
            await asyncio.sleep(3 * MINUTE)
            assert record(house).phase == "failed"
            assert len(record(house).attempts) == 1

        play(scenario())
