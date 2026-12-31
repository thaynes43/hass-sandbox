"""``/media`` that does not answer stops only the apps that need it, and only until it answers (OP1518).

``House`` starts apps as AppDaemon does, with their configuration from ``apps-prod.yaml``. ``share`` is the folder
that stops answering.
"""

from __future__ import annotations

import asyncio
import errno
import importlib
import itertools
import json
import shutil
import sys
import threading
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Optional
from unittest.mock import AsyncMock, MagicMock

import pytest
import yaml

_ROOT = Path(__file__).resolve().parent.parent
for _path in (str(_ROOT), str(_ROOT / "apps")):
    if _path not in sys.path:
        sys.path.insert(0, _path)
if "hassapi" not in sys.modules:
    sys.modules["hassapi"] = MagicMock(Hass=type("_MockHass", (), {"__init__": lambda self, *a, **kw: None}))

from calendar_from_schedule_app.sync_state import SyncState, load_sync_state, save_sync_state
from providers.late_start import LateStart, not_started, read_saved, write_saved
from vestaboard_apps.vestaboard_configuration.frame_library import FrameLibrary, LibraryFrame

GRID = [[0] * 22 for _ in range(6)]


# ------------------------------------------------------------- AppDaemon


class House:
    """The start of AppDaemon 4.5.16: it waits for each ``initialize()``, and has no time limit for it.

    Afterwards every app has one thread for its callbacks, and the coroutines of all share one event loop.
    """

    def __init__(self) -> None:
        self.loop = asyncio.new_event_loop()
        self.pool = ThreadPoolExecutor(10)  # threadpool_workers
        self.apps: dict[str, Any] = {}
        self.started: list[str] = []
        self.states: dict[str, dict] = {}
        self.admin: dict[str, str] = {}  # AppDaemon's own namespace: what it says about each app
        self._tasks: dict[str, list] = defaultdict(list)
        self.services: list[tuple[str, dict]] = []
        self.events: list[tuple[str, dict]] = []
        self.timers: list[tuple[Any, Callable, dict]] = []
        self.alive: dict[str, tuple[str, str]] = {}  # timers and state listeners: whose, and the callback
        self.logs: list[tuple[str, str, str]] = []
        self.watched: list[tuple[str, Any]] = []
        self._handles = itertools.count()
        self._listeners: dict[str, list] = defaultdict(list)
        self._own: dict[str, ThreadPoolExecutor] = {}
        threading.Thread(target=self.loop.run_forever, daemon=True).start()

    def close(self) -> None:
        async def cancel() -> None:
            others = [task for task in asyncio.all_tasks() if task is not asyncio.current_task()]
            for task in others:
                task.cancel()
            await asyncio.gather(*others, return_exceptions=True)

        for pool in (self.pool, *self._own.values()):
            pool.shutdown()
        asyncio.run_coroutine_threadsafe(cancel(), self.loop).result(5)
        self.loop.call_soon_threadsafe(self.loop.stop)

    def add(self, cls: type, name: str, args: dict, soon: float = 0) -> Any:
        """An app that has not been started yet. What it wants to run within *soon* seconds runs at once."""
        app = type(cls.__name__, (cls,), {"__init__": lambda self: None})()
        self._own[name] = own = ThreadPoolExecutor(1)
        self.apps[name] = app
        app.name, app.args = name, args

        def on_the_loop() -> bool:
            try:
                asyncio.get_running_loop()
                return True
            except RuntimeError:
                return False

        def answer(value: Any) -> Any:
            if not on_the_loop():
                return value
            future = self.loop.create_future()
            self.loop.call_soon(future.set_result, value)
            return future

        def lives(callback: Callable) -> str:
            handle = f"handle {next(self._handles)}"
            self.alive[handle] = (name, callback.__name__)
            return handle

        def in_turn(callback: Callable, *a: Any) -> None:
            def carry_out() -> None:
                try:
                    callback(*a)
                except Exception as exc:
                    self.logs.append((name, "ERROR", f"{callback} failed: {exc!r}"))

            own.submit(carry_out)

        def run_in(callback: Callable, delay: float, *a: Any, **kw: Any) -> Any:
            late = isinstance(getattr(callback, "__self__", None), LateStart)
            if late or delay <= soon:
                in_turn(callback, kw)
                return answer("over")
            return timer(callback)

        def timer(callback: Callable, *a: Any, **kw: Any) -> Any:
            self.timers.append((app, callback, kw))
            return answer(lives(callback))

        def listen_state(callback: Callable, entity: Any = None, **kw: Any) -> Any:
            self.watched.append((name, entity))
            return answer(lives(callback))

        def cancel(handle: Any, *a: Any) -> Any:
            return answer(self.alive.pop(handle, None) is not None)

        def create_task(coroutine: Any, *a: Any, **kw: Any) -> Any:
            if on_the_loop():
                task: Any = self.loop.create_task(coroutine)
            else:
                task = asyncio.run_coroutine_threadsafe(coroutine, self.loop)
            self._tasks[name].append(task)
            return task

        def listen_event(callback: Callable, event: str, **kw: Any) -> str:
            self._listeners[event].append(lambda data: in_turn(callback, event, dict(data), kw))
            return event

        def log(text: str, *a: Any, level: str = "INFO", **kw: Any) -> None:
            self.logs.append((name, level, text % a if a else text))

        def set_state(entity: str, state: Any = None, attributes: Optional[dict] = None, **kw: Any) -> Any:
            self.states[entity] = {"state": state, "attributes": attributes or {}}
            return answer(None)

        def get_state(entity: Any = None, attribute: Any = None, namespace: str = "", **kw: Any) -> Any:
            if namespace == "admin":
                return answer(self.admin.get(entity))
            found = self.states.get(entity)
            if found is None or attribute == "all":
                return answer(found)
            return answer(found["attributes"].get(attribute) if attribute else found["state"])

        def call_service(service: str, **kw: Any) -> Any:
            self.services.append((service, kw))
            return answer(None)

        app.run_in, app.create_task, app.listen_event, app.log = run_in, create_task, listen_event, log
        app.run_every = app.run_daily = app.run_at = app.run_once = app.run_minutely = app.run_hourly = timer
        app.set_state, app.get_state, app.call_service = set_state, get_state, call_service
        app.fire_event = lambda event, **data: answer(self.fire(event, **data))
        app.listen_state, app.cancel_timer, app.cancel_listen_state = listen_state, cancel, cancel
        app.timer_running = lambda handle: False
        app.datetime, app.date = datetime.now, date.today
        app.cancel_listen_event = MagicMock()
        app.register_service = app.get_app = app.error = MagicMock()
        return app

    def start(self, *names: str) -> None:
        """Begin to start the apps, one after the other. ``started`` tells how far it has come."""

        async def one_by_one() -> None:
            for name in names or self.apps:
                self.admin[f"app.{name}"] = "initializing"
                try:
                    await self.loop.run_in_executor(self.pool, self.apps[name].initialize)
                except Exception as exc:
                    self.logs.append((name, "ERROR", f"initialize() failed: {exc!r}"))
                self.admin[f"app.{name}"] = "idle"
                self.started.append(name)

        asyncio.run_coroutine_threadsafe(one_by_one(), self.loop)

    def stop(self, name: str) -> None:
        """What ``terminate_app`` does. The object stays, and AppDaemon can start it again."""
        for task in self._tasks.pop(name, []):
            self.loop.call_soon_threadsafe(task.cancel)
        self.admin[f"app.{name}"] = "terminated"

    def fire(self, event: str, **data: Any) -> None:
        self.events.append((event, data))
        for listener in self._listeners[event]:
            listener(data)

    def command(self, event: str, command: str, **payload: Any) -> None:
        self.fire(event, command=command, payload=json.dumps(payload))

    def told(self, name: str, *levels: str) -> list[str]:
        return [text for app, level, text in self.logs if app == name and level in levels]

    def turn_over(self, name: str) -> None:
        """Wait until the app has done what it was given so far."""
        self._own[name].submit(lambda: None).result(5)


def wait_for(true: Callable[[], Any], seconds: float = 8.0) -> None:
    end = time.monotonic() + seconds
    while not true():
        assert time.monotonic() < end, "it never came to that"
        threading.Event().wait(0.002)


class Neighbour:
    """An app that needs no file. It is started last."""

    def initialize(self) -> None:
        self.heard: list[str] = []
        self.listen_event(lambda event, data, kwargs: self.heard.append(event), "a_door_opened")


@pytest.fixture
def house(share, monkeypatch):
    share.HANGS_S = 30.0
    monkeypatch.setattr(LateStart, "ANSWER_S", 0.2)
    monkeypatch.setattr("providers.late_start._READERS", {})
    monkeypatch.setattr("providers.late_start._NOT_STARTED", {})
    monkeypatch.setattr(LateStart, "PAUSES_S", (0.01,))
    made = House()
    yield made
    share.answers()
    made.close()


# ----------------------------------------------- the apps, as they are installed


class _Loader(yaml.SafeLoader):
    pass


_Loader.add_multi_constructor("!", lambda loader, tag, node: "x")
PROD = yaml.load((_ROOT / "apps" / "apps-prod.yaml").read_text(encoding="utf-8"), _Loader)


def _here(entry: dict, folder: Path) -> dict:
    """The configuration with *folder* in place of ``/media``."""

    def moved(value: Any) -> Any:
        if isinstance(value, dict):
            return {key: moved(part) for key, part in value.items()}
        if isinstance(value, list):
            return [moved(part) for part in value]
        return str(folder) + value[len("/media"):] if isinstance(value, str) and value.startswith("/media") else value

    return {key: value for key, value in moved(entry).items() if key != "media_fs_root_env"} | {"media_fs_root": str(folder)}


def _class_of(entry: dict) -> type:
    return getattr(importlib.import_module(entry["module"]), entry["class"])


def _secrets(entry: Any, monkeypatch) -> None:
    for key, value in entry.items() if isinstance(entry, dict) else ():
        if key.endswith("_env") and isinstance(value, str):
            monkeypatch.setenv(value, "http://192.0.2.1" if "url" in key.lower() else "x")
        for part in value if isinstance(value, list) else [value]:
            _secrets(part, monkeypatch)


def _entry_of(cls: str) -> str:
    return next(name for name, entry in PROD.items() if entry["class"] == cls)


class Case:
    """One app that needs a file: what is saved, and how to see that the app works with it."""

    entry: str  # in apps-prod.yaml
    file = ""  # below the media folder
    asked = ""  # the event that brings the commands from the card
    saved: Any = None
    soon = 0

    def __init__(self, house: House, folder: Path, monkeypatch) -> None:
        self.house, self.path = house, folder / self.file
        entry = PROD[self.entry]
        _secrets(entry, monkeypatch)
        args = _here(entry, folder)
        # Without them nothing is asked of Home Assistant.
        args.pop("ha_url_env", None), args.pop("ha_token_env", None)
        self.prepare(args, monkeypatch)
        self.app = house.add(_class_of(entry), self.entry, args, self.soon)

    def prepare(self, args: dict, monkeypatch) -> None:
        pass

    def save(self) -> None:
        if self.file:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(self.text(), encoding="utf-8")

    def text(self) -> str:
        return json.dumps(self.saved)

    def works(self) -> bool:
        """With what is saved."""
        raise NotImplementedError

    def begins(self) -> bool:
        """Also without anything saved."""
        return self.app._late._state == "runs"

    def says_it_waits(self) -> list[str]:
        return [text for text in self.house.told(self.entry, "WARNING") if "It waits" in text]

    def attributes(self, entity: str) -> dict:
        return self.house.states.get(entity, {}).get("attributes", {})

    def fired(self, event: str) -> list[dict]:
        return [data for name, data in self.house.events if name == event]


class Photos(Case):
    entry = _entry_of("ImmichFetcherApp")
    asked = "immich_fetcher_command"
    file = "immich-fetcher/config.json"
    saved = {"filters": [{"name": "Saved", "selection": "all_photos"}], "num_photos": 7, "update_interval_minutes": 45}

    def prepare(self, args: dict, monkeypatch) -> None:
        monkeypatch.setattr(_class_of(args), "_refresh_caches_if_stale", AsyncMock())

    def works(self) -> bool:
        attributes = self.attributes("sensor.immich_fetcher_status")
        return attributes.get("num_photos") == 7 and [f["name"] for f in json.loads(attributes["filters"])] == ["Saved"]


class PhotoFrame(Case):
    entry = _entry_of("PhotoFrameViewerApp")
    asked = "frame_photo_frame_command"
    saved = {"interval_seconds": 42.0, "pause_auto_resume_s": 7.0, "displaying_filter_name": "Saved", "next_gen": 12}

    def __init__(self, *args: Any) -> None:
        super().__init__(*args)
        self.file = "photo-frame-viewer/state.json"
        self.path = Path(self.app.args["state_dir"]) / "state.json"

    def prepare(self, args: dict, monkeypatch) -> None:
        args["state_dir"] = str(self.path.parent / "photo-frame-viewer")
        args["entity_prefix"] = "frame"

    def works(self) -> bool:
        attributes = self.attributes("sensor.frame_photo_frame_status")
        return (attributes.get("interval_seconds"), attributes.get("displaying_filter_name")) == (42.0, "Saved")


class Countdown(Case):
    entry = _entry_of("CountdownApp")
    asked = "countdown_command"
    file = "countdown-app/countdowns.json"
    saved = {"countdowns": [{"id": "c1", "name": "Saved", "target_datetime": "2199-01-01T00:00:00"}],
             "active_index": 0, "rotation_interval_s": 33}

    def works(self) -> bool:
        attributes = self.attributes("sensor.countdown_status")
        return attributes.get("rotation_interval_s") == 33 and [c["id"] for c in attributes["countdowns"]] == ["c1"]


class Films(Case):
    entry = _entry_of("MediaDashboardApp")
    asked = "media_dashboard_command"
    file = "media-dashboard/preferences.json"
    saved = {"hidden": ["a"], "liked": ["b"], "hidden_at": {"a": "2199-01-01T00:00:00"}, "liked_at": {"b": "2199-01-01T00:00:00"}}

    def prepare(self, args: dict, monkeypatch) -> None:
        monkeypatch.setattr(_class_of(args), "_refresh_all", AsyncMock())

    def works(self) -> bool:
        return self.app._preferences["liked"] == ["b"] and any(app is self.app for app, _, _ in self.house.timers)


class Notices(Case):
    entry = _entry_of("DashboardNotify")
    asked = "dashboard_notify_command"

    def works(self) -> bool:
        return "sensor.dashboard_notify_status" in self.house.states


class Detection(Case):
    entry = _entry_of("DetectionSummary")

    def works(self) -> bool:
        return (self.entry, self.app.trigger_entity_id) in self.house.watched


class DetectionViewer(Case):
    entry = _entry_of("DetectionSummaryViewer")

    def works(self) -> bool:
        return (self.entry, self.app.run_picker_entity_id) in self.house.watched


class Board(Case):
    entry = _entry_of("VestaboardControllerApp")
    asked = "vestaboard_controller_command"
    saved = {"clock": {"enabled": False, "ttl_minutes": 9}}

    def __init__(self, *args: Any) -> None:
        super().__init__(*args)
        self.file = "config"
        self.path = Path(self.app.args["automation_config_path"])
        for name in ("_read_board_state", "_write_to_board"):
            setattr(self.app, name, AsyncMock(return_value=True))

    def text(self) -> str:
        return yaml.dump(self.saved)

    def works(self) -> bool:
        """The clock registers, and gets its saved settings back. The file does not get the clock's defaults."""
        if not self.fired("vestaboard_controller_ready"):
            return False
        if not self.fired("vb_auto_config"):
            self.house.command("vestaboard_controller_command", "register_automation", automation_id="clock",
                               automation_type="clock", DEFAULT_UI_CONFIG={"enabled": True, "ttl_minutes": 5})
            self.house.turn_over(self.entry)
        return self.fired("vb_auto_config")[-1]["config"] == self.saved["clock"]


class BoardLibrary(Case):
    entry = _entry_of("VestaboardConfigurationApp")
    asked = "vestaboard_configuration_command"
    file = "vestaboard/frame-library.json"
    saved = [{"frame_id": "f1", "characters": GRID, "creator": "x", "created_at": 1.0, "rating": 3, "name": "Saved",
              "category": "message", "template": None, "refresh_interval_minutes": None}]

    def works(self) -> bool:
        library = self.attributes("sensor.vestaboard_configuration_status").get("library")
        return library is not None and "Saved" in str(library) and "Hello World" not in str(library)


class Ai(Case):
    entry = _entry_of("AiMessageGeneratorApp")
    saved = {"ideas": [{"text": "Saved", "by_itself": True}]}

    def __init__(self, *args: Any) -> None:
        super().__init__(*args)
        self.file = "state"
        self.path = Path(self.app.args["ai_state_path"])

    def works(self) -> bool:
        desks = [json.loads(data["payload"]) for data in self.fired("vestaboard_controller_command")
                 if data["command"] == "ai_desk"]
        return bool(desks) and [idea["text"] for idea in desks[-1]["ideas"]] == ["Saved"]


class AiPictures(Ai):
    entry = _entry_of("AiArtGeneratorApp")


class Plan(Case):
    """Its file is written by hand, so what must survive is what it remembers of the calendar."""

    entry = _entry_of("CalendarScheduleApp")
    soon = 2

    def __init__(self, *args: Any) -> None:
        super().__init__(*args)
        self.file = "plan"
        self.path = Path(self.app.args["schedule_dir"]) / self.app.args["schedule_file"]
        self.house.states[self.app.args["calendar_entity_id"]] = {"state": "off", "attributes": {}}

    def prepare(self, args: dict, monkeypatch) -> None:
        args.update(ha_url="http://ha.test", ha_token_env="TOKEN")
        monkeypatch.setenv("TOKEN", "x")
        client = MagicMock(__aenter__=AsyncMock(), __aexit__=AsyncMock(return_value=False))
        client.__aenter__.return_value.get = AsyncMock(return_value=[])
        monkeypatch.setattr("providers.ha_provisioner.ha_rest_client.HaRestClient", lambda *a: client)
        monkeypatch.setattr("calendar_from_schedule_app.calendar_sync.asyncio", MagicMock(sleep=AsyncMock()))

    def text(self) -> str:
        return (f"schedule: {{name: Plan, plan_start: {date.today()}}}\n"
                f"tasks: [{{id: filter, title: Clean the filter, frequency_days: 30, first_due: {date.today()}}}]\n")

    def works(self) -> bool:
        return any(service == "calendar/create_event" for service, _ in self.house.services) and any(
            app is self.app for app, _, _ in self.house.timers)

    def begins(self) -> bool:
        return any("not found" in text for text in self.house.told(self.entry, "ERROR"))


CASES = [Photos, PhotoFrame, Countdown, Films, Notices, Detection, DetectionViewer, Board, BoardLibrary, Ai, AiPictures, Plan]


@pytest.fixture(params=CASES, ids=lambda case: case.__name__)
def case(request, house, share, tmp_path, monkeypatch):
    return request.param(house, tmp_path / "media", monkeypatch)


@pytest.fixture
def neighbour(house):
    return house.add(Neighbour, "neighbour", {})


def _workers() -> int:
    return sum(thread.name == "file-worker" for thread in threading.enumerate())


# ------------------------------------------------------------ every app that needs a file


def test_an_app_that_waits_for_its_files_stops_no_other_one(case, neighbour, house, share):
    case.save()
    share.stops()
    house.start()
    wait_for(lambda: len(house.started) == 2)
    house.fire("a_door_opened")
    wait_for(lambda: neighbour.heard)
    assert share.on_the_loop == []

    wait_for(case.says_it_waits)
    share.calls.clear()
    house.fire("a_door_opened")
    wait_for(lambda: len(neighbour.heard) == 2)
    assert len(case.says_it_waits()) == 1 and _workers() == 1, "it says so once, and one thread waits"
    assert share.calls == [], "the call that hangs is not joined by another one"
    assert not [entity for entity in house.states if entity.startswith("sensor.")], "nothing is shown without the settings"


@pytest.mark.parametrize("trouble", ["stops", "fails"])
def test_it_starts_by_itself_with_what_was_saved(case, neighbour, house, share, trouble):
    case.save()
    getattr(share, trouble)()
    house.start()
    wait_for(lambda: len(house.started) == 2)
    wait_for(lambda: share.waiting or share.refused)
    share.answers()
    wait_for(case.works, 5)
    if case.file:
        assert case.path.read_text(encoding="utf-8") == case.text(), "what was saved is still there"
    assert share.on_the_loop == [] and house.told(case.entry, "ERROR") == []


def test_a_share_that_answers_makes_no_difference(case, neighbour, house, share):
    case.save()
    house.start()
    wait_for(lambda: house.started == [case.entry, "neighbour"])
    wait_for(case.works, 5)
    assert case.says_it_waits() == house.told(case.entry, "ERROR") == []


def test_only_a_file_that_is_not_there_leads_to_defaults(case, neighbour, house, share):
    share.stops()
    house.start()
    wait_for(lambda: len(house.started) == 2)
    share.answers()
    wait_for(case.begins, 5)


# ------------------------------------------------- the whole house, as it is installed


def test_no_app_of_the_house_waits_for_the_share_and_the_z_wave_check_goes_on(house, share, tmp_path, monkeypatch):
    for name, entry in PROD.items():
        _secrets(entry, monkeypatch)
        house.add(_class_of(entry), name, _here(entry, tmp_path), soon=-1)
    share.stops()
    house.start()
    wait_for(lambda: len(house.started) == len(PROD))
    assert [text for name, level, text in house.logs if "initialize() failed" in text] == []

    waiting = [name for name, app in house.apps.items() if getattr(app, "_late", None)]
    assert len(waiting) == 24 and set(not_started()) == set(waiting), "the health check names these and no other"
    # The New Year countdown needs no file. It has registered, and shows itself once the controller has its settings.
    assert "new_year_countdown" in [json.loads(data["payload"])["automation_id"] for _, data in house.events
                                    if data.get("command") == "register_automation"]
    wait_for(lambda: _workers() == 24)
    # They are threads of their own. All ten of the pool, which every other app needs, are free.
    assert len(list(house.pool.map(lambda _: threading.current_thread(), range(10), timeout=8))) == 10

    ping = AsyncMock(return_value={"status": "ok", "detail": "1 ms"})
    checks = "health_checks.checker_apps.network_protocol_checker.network_protocol_checker"
    monkeypatch.setattr(f"{checks}.ping_check", ping)
    monkeypatch.setattr(f"{checks}.http_check", AsyncMock(return_value={"status": "ok", "detail": "200"}))
    asyncio.run_coroutine_threadsafe(house.apps["zwave_health_checker"]._run_checks(), house.loop).result(1)
    ping.assert_awaited_once()
    told = [data for event, data in house.events if event == "health_check_command"]
    assert [data["command"] for data in told if json.loads(data["payload"])["checker_id"] == "zwave"] == ["report_status"]
    assert _workers() == 24


# ---------------------------------------------------- what people ask for in the meantime


@pytest.fixture
def clock(monkeypatch):
    """What time it is for ``LateStart``, moved by hand."""
    now = MagicMock(return_value=1000.0)
    monkeypatch.setattr("providers.late_start.time", MagicMock(monotonic=now))
    return now


def _waits(case, house, share) -> None:
    case.save()
    share.stops()
    house.start(case.entry)
    wait_for(lambda: share.waiting and house.started)


def test_a_setting_from_the_card_is_added_to_the_saved_ones(house, share, tmp_path, monkeypatch, clock):
    case = Countdown(house, tmp_path / "media", monkeypatch)
    _waits(case, house, share)
    house.command("countdown_command", "set_rotation_interval", seconds=50)
    house.command("countdown_command", "set_rotation_interval", seconds=60)
    house.turn_over(case.entry)
    clock.return_value += 3 * 3600
    share.answers()
    wait_for(case.begins, 5)
    house.turn_over(case.entry)
    saved = json.loads(case.path.read_text(encoding="utf-8"))
    assert saved == case.saved | {"rotation_interval_s": 60}


def test_a_like_is_added_to_the_saved_ones_and_an_old_wish_for_details_is_dropped(house, share, tmp_path, monkeypatch, clock):
    case = Films(house, tmp_path / "media", monkeypatch)
    case.app._handle_get_detail = AsyncMock()
    _waits(case, house, share)
    for item in ("c", "d"):
        house.command("media_dashboard_command", "like", id=item)
    house.command("media_dashboard_command", "get_detail", id="c")
    house.turn_over(case.entry)
    clock.return_value += 121
    share.answers()
    wait_for(case.begins, 5)
    house.turn_over(case.entry)
    assert json.loads(case.path.read_text(encoding="utf-8"))["liked"] == ["b", "c", "d"]
    case.app._handle_get_detail.assert_not_called()
    assert [text for text in house.told(case.entry, "WARNING") if "Too old" in text and "get_detail" in text]


#: What only changes what is saved, and what means something only at that moment. As the READMEs say.
COMMANDS = {
    Photos: (["update_config"], ["sync_filter", "refresh_now"]),
    PhotoFrame: (["set_interval", "set_pause_auto_resume"], ["toggle_pause", "next", "previous", "select"]),
    Countdown: (["save_countdown", "delete_countdown", "update_style", "set_rotation_interval"],
                ["generate_image", "set_active"]),
    Films: (["like", "unlike", "dismiss", "undo_dismiss"], ["refresh", "get_detail"]),
    Board: (["register_automation", "deregister_automation", "activate_automation", "deactivate_automation",
             "set_automation_config", "ai_keep_idea", "ai_forget_idea"],
            ["push_frame", "clear_board", "ai_make", "generate_ai_art", "generate_ai_message", "preview_automation"]),
    BoardLibrary: (["save_frame", "update_frame", "delete_frame", "move_frame", "quick_save_art", "save_art_to_library",
                    "add_creator", "toggle_automation", "set_automation_config", "ai_keep_idea", "ai_forget_idea"],
                   ["push_frame", "push_library_frame", "clear_board", "ai_make"]),
}


@pytest.mark.parametrize("age", [119, 121])
@pytest.mark.parametrize("case", COMMANDS, ids=lambda case: case.__name__)
def test_every_command_from_a_card_has_its_own_rule(case, house, share, tmp_path, monkeypatch, clock, age):
    app = case(house, tmp_path / "media", monkeypatch)
    got: list[tuple[str, int]] = []
    app.app._on_command = lambda event, data, kwargs: got.append((data["command"], json.loads(data["payload"])["n"]))
    _waits(app, house, share)
    lasting, fleeting = COMMANDS[case]
    for n in (1, 2):
        for command in (*fleeting, *lasting):
            house.command(app.asked, command, n=n)
    house.turn_over(app.entry)
    assert got == []
    clock.return_value += age
    share.answers()
    wait_for(app.begins)
    house.turn_over(app.entry)
    # The settings all of them, the others the last of each, everything in the order in which it came.
    second = [(command, 2) for command in (*(fleeting if age < 120 else []), *lasting)]
    assert got == [(command, 1) for command in lasting] + second


def test_a_new_countdown_from_long_ago_is_saved_without_its_picture(house, share, tmp_path, monkeypatch, clock):
    case = Countdown(house, tmp_path / "media", monkeypatch)
    case.app._handle_generate_image = MagicMock()
    _waits(case, house, share)
    new = {"target_datetime": "2199-01-01T00:00:00", "image_prompt": "x", "auto_generate": True}
    house.command(case.asked, "save_countdown", title="Old", **new)
    house.turn_over(case.entry)
    clock.return_value += 121
    house.command(case.asked, "save_countdown", title="Young", **new)
    house.turn_over(case.entry)
    share.answers()
    wait_for(case.begins)
    house.turn_over(case.entry)
    saved = {row.get("title"): row["id"] for row in json.loads(case.path.read_text(encoding="utf-8"))["countdowns"]}
    assert {"Old", "Young"} < set(saved)
    case.app._handle_generate_image.assert_called_once_with({"id": saved["Young"]})


def test_a_tap_on_a_notice_is_never_carried_out_later(house, share, tmp_path, monkeypatch):
    case = Notices(house, tmp_path / "media", monkeypatch)
    case.app._handle_command = MagicMock()
    _waits(case, house, share)
    house.command(case.asked, "dismiss")
    share.answers()
    wait_for(case.begins)
    house.turn_over(case.entry)
    case.app._handle_command.assert_not_called()
    house.command(case.asked, "dismiss")
    house.turn_over(case.entry)
    case.app._handle_command.assert_called_once()


@pytest.mark.parametrize("case, callback, event, key", [
    (Notices, "_handle_detection_published", "detection_summary/run_published", "bundle_key"),
    (DetectionViewer, "_on_run_published", "detection_summary/run_published", "bundle_key"),
    (DetectionViewer, "_on_mobile_app_notification_action", "mobile_app_notification_action", "action"),
])
def test_of_each_detection_and_each_action_the_last_one_is_kept(
        house, share, tmp_path, monkeypatch, case, callback, event, key):
    app = case(house, tmp_path / "media", monkeypatch)
    got: list[tuple[str, int]] = []
    setattr(app.app, callback, lambda event, data, kwargs: got.append((data[key], data["n"])))
    _waits(app, house, share)
    for n, about in enumerate(("garage", "shed", "garage")):
        house.fire(event, **{key: about, "n": n})
    house.turn_over(app.entry)
    share.answers()
    wait_for(app.begins)
    house.turn_over(app.entry)
    assert got == [("shed", 1), ("garage", 2)]


@pytest.mark.parametrize("age, shown", [(119, True), (121, False)])
def test_the_board_shows_only_what_was_asked_for_a_moment_ago(house, share, tmp_path, monkeypatch, clock, age, shown):
    case = Board(house, tmp_path / "media", monkeypatch)
    _waits(case, house, share)
    house.command("vestaboard_controller_command", "register_automation", automation_id="clock", automation_type="clock",
                  DEFAULT_UI_CONFIG={"enabled": True, "ttl_minutes": 5})
    house.command("vestaboard_controller_command", "push_frame", characters=GRID, source="first")
    house.command("vestaboard_controller_command", "push_frame", characters=GRID, source="second")
    house.command("vestaboard_controller_command", "activate_automation", automation_id="clock")
    house.turn_over(case.entry)
    assert case.app._registered_automations == {} and house.states == {}

    clock.return_value += age
    share.answers()
    wait_for(case.begins, 5)
    house.turn_over(case.entry)
    displayed = case.app._queue.get_state(time.time()).displayed
    assert (displayed.source if displayed else None) == ("second" if shown else None)
    # The switch was meant for good, and only that changes in the file.
    assert yaml.safe_load(case.path.read_text(encoding="utf-8")) == {"clock": {"enabled": True, "ttl_minutes": 9}}


def test_each_automation_keeps_its_own_last_frame(house, share, tmp_path, monkeypatch):
    case = Board(house, tmp_path / "media", monkeypatch)
    _waits(case, house, share)
    for owner, source in (("clock", "older"), ("art", "art"), ("clock", "newer")):
        house.command("vestaboard_controller_command", "push_frame", characters=GRID, automation_id=owner, source=source)
    house.turn_over(case.entry)
    share.answers()
    wait_for(case.begins)
    house.turn_over(case.entry)
    carried_out = " ".join(text for text in house.told(case.entry, "INFO") if "push_frame" in text)
    assert "art" in carried_out and "newer" in carried_out and "older" not in carried_out


def test_an_error_is_no_empty_list_of_the_events_in_the_calendar(tmp_path, share):
    """With an empty one, the sync would create every event a second time."""
    path = tmp_path / "plan.state.json"
    save_sync_state(SyncState(file_hash="x", events={"key": "uid"}), path)
    share.fails()
    with pytest.raises(OSError):
        load_sync_state(path)
    share.answers()
    assert load_sync_state(path).events == {"key": "uid"}


# The controller sends an automation its settings again whenever that registers again: at each start of the
# controller, and after a wait both for the registration it kept and for its own call to register.

AUTOMATIONS = [name for name, entry in PROD.items() if "vestaboard_apps.automations" in entry["module"]]


@pytest.fixture
def automation_of(house, tmp_path, monkeypatch):
    def running(name: str) -> Any:
        entry = PROD[name]
        _secrets(entry, monkeypatch)
        args = _here(entry, tmp_path) | {"time_list": ["07:30:00", "15:00:00"]}
        if "midnight" in entry:  # the one evening of the New Year countdown is in the middle of the test, whatever the date
            args |= {key: str(datetime.now().replace(microsecond=0) + timedelta(hours=hours))
                     for key, hours in (("starts_at", -1), ("midnight", 1), ("ends_at", 2))}
        app = house.add(_class_of(entry), name, args)

        async def two_events(*_: Any) -> list[dict]:
            await asyncio.sleep(0)
            starts = [datetime.now(timezone.utc) + timedelta(hours=hours) for hours in (5, 9)]
            return [{"summary": f"Event {at:%H}", "start_time_str": at.isoformat(), "is_all_day": False,
                     "seconds_until": int((at - datetime.now(timezone.utc)).total_seconds())} for at in starts]

        if hasattr(app, "_fetch_upcoming_events"):
            app._fetch_upcoming_events = two_events
        house.start()
        wait_for(lambda: [data for event, data in house.events if data.get("command") == "register_automation"])
        house.turn_over(app.name)
        return app

    return running


@pytest.fixture(params=AUTOMATIONS)
def automation(request, automation_of):
    return automation_of(request.param)


def _settles(house: House) -> Counter:
    """What is still to come, by callback, when nothing moves any more."""
    async def others() -> None:
        while tasks := asyncio.all_tasks() - {asyncio.current_task()}:
            await asyncio.wait(tasks)

    for _ in range(3):
        for name in house.apps:
            house.turn_over(name)
        asyncio.run_coroutine_threadsafe(others(), house.loop).result(8)
    return Counter(callback for _, callback in house.alive.values())


@pytest.mark.parametrize("switched_on", ["vb_auto_config", "vb_auto_enabled"])
@pytest.mark.parametrize("switched_off", ["vb_auto_config", "vb_auto_enabled"])
def test_settings_that_come_twice_leave_nothing_behind(house, automation, switched_on, switched_off):
    def switch(event: str, on: bool) -> None:
        what = {"config": {"enabled": on}} if event == "vb_auto_config" else {"enabled": on}
        house.fire(event, automation_id=automation.name, **what)

    before = _settles(house)
    switch("vb_auto_config", True)
    once = _settles(house)
    assert once - before, "it plans something"
    switch(switched_on, True)
    assert _settles(house) == once
    switch(switched_off, False)
    assert _settles(house) == before
    switch("vb_auto_config", True)
    switch(switched_on, True)
    assert _settles(house) == once, "also when the second comes while the first is still at work"
    switch(switched_off, False)
    assert _settles(house) == before


@pytest.mark.parametrize("again", [False, True], ids=["", "on again"])
@pytest.mark.parametrize("name", [name for name in AUTOMATIONS if name.startswith("calendar_summary")][:1])
def test_a_summary_that_is_switched_off_while_it_reads_the_calendar_stays_off(house, automation_of, name, again):
    """After a wait, "on" from the saved settings and "off" from the card come one right after the other."""
    app = automation_of(name)
    before, events = _settles(house), app._fetch_upcoming_events
    reads, goes_on = threading.Event(), threading.Event()

    async def slow(*args: Any) -> list[dict]:
        reads.set()
        while not goes_on.is_set():
            await asyncio.sleep(0.002)
        return await events(*args)

    def switch(on: bool) -> None:
        house.fire("vb_auto_enabled", automation_id=name, enabled=on)
        house.turn_over(name)

    app._fetch_upcoming_events = slow
    switch(True)
    assert reads.wait(8)
    switch(True)  # a second cycle, which waits for the first
    switch(False)
    if again:
        switch(True)
    goes_on.set()
    left = _settles(house)
    pushed = [data for _, data in house.events if data.get("command") == "push_automation_frame"]
    if again:
        assert left == before + Counter(["_on_interval", "_on_calendar_state_change", "_on_rotation_timer",
                                         "_on_countdown_timer", "_on_cooldown_timer"]) and len(pushed) == 1
    else:
        assert left == before and pushed == []


def test_a_summary_that_is_switched_off_while_it_starts_its_timers_has_none(house, automation_of):
    app = automation_of("calendar_summary_family")
    before = _settles(house)
    app.push_frame = MagicMock(side_effect=lambda *_, **__: app.set_enabled(False))  # and the timers come after it
    app.set_enabled(True)
    left = _settles(house)
    app.push_frame.assert_called_once()
    assert left == before


def test_the_preview_shows_a_summary_that_is_off_and_does_not_switch_it_on(house, automation_of):
    app = automation_of("calendar_summary_family")
    app.set_enabled(False)

    def pushes() -> int:
        return len([data for _, data in house.events if data.get("command") == "push_automation_frame"])

    asyncio.run_coroutine_threadsafe(app.generate_frame(), house.loop).result(8)
    assert pushes() == 1
    app._cancel_rotation_timer()  # the round is over, and later the pause after it
    app._cancel_countdown_timer()
    app._on_cooldown_timer({})
    _settles(house)
    assert pushes() == 1


def test_a_motion_from_before_the_wait_makes_no_picture_of_what_is_there_now(house, share, tmp_path, monkeypatch):
    case = Detection(house, tmp_path / "media", monkeypatch)
    _waits(case, house, share)
    assert house.watched == [], "the camera is not asked before the pictures can be saved"


def test_one_command_that_fails_does_not_take_the_others_with_it():
    app = MagicMock()
    app.apply.side_effect = [ValueError("bad"), None, None]
    late = LateStart(app)
    held = late.holds(app.apply, settings={"set"})
    held("event", {"command": "set", "value": 1}, {})
    held("event", {"command": "set", "value": 2}, {})
    app.apply.assert_not_called()
    late._release()
    assert [call.args[1]["value"] for call in app.apply.call_args_list] == [1, 2]
    assert app.log.call_args.kwargs["level"] == "ERROR"
    held("event", {"command": "set", "value": 3}, {})
    assert app.apply.call_args.args[1]["value"] == 3


def test_what_is_no_longer_true_is_dropped_however_young_and_a_setting_never():
    def still_true(data: dict) -> bool:
        return data["until"] > 5

    app = MagicMock()
    late = LateStart(app)
    held = late.holds(app.apply, settings={"set"}, target=lambda data: data["value"], still_true=still_true)
    for value, command, until in ((1, "show", 5), (2, "show", 6), (3, "show", None), (4, "set", 0), (5, "show", 7)):
        held("event", {"command": command, "value": value, "until": until}, {})
    late._release()
    assert [call.args[1]["value"] for call in app.apply.call_args_list] == [2, 4, 5], "and one that cannot be asked takes no other with it"
    failed, dropped = app.log.call_args_list
    assert failed.kwargs["level"] == "ERROR" and dropped.args[0].endswith("after the wait: show")


# --------------------------------------------------------------------- the wait itself


class Plain:
    """The smallest app that uses ``LateStart``. Its start takes until ``goes_on`` is set."""

    def initialize(self) -> None:
        self.did: list[tuple[str, int]] = []
        self.goes_on = threading.Event()
        self._late = LateStart(self)
        self.listen_event(self._late.holds(lambda event, data, kwargs: self.does(data["command"])), "asked")
        self._late.when_read(lambda: None, lambda saved: self.does("then"), self._start)

    def does(self, what: str) -> None:
        self.did.append((what, threading.get_ident()))

    async def _start(self) -> None:
        self.does("start begins")
        while not self.goes_on.is_set():
            await asyncio.sleep(0.002)
        self.does("start ends")


def test_requests_come_after_the_whole_start_and_in_the_thread_of_the_app(house):
    app = house.add(Plain, "plain", {})
    house.start()
    wait_for(lambda: house.started and len(app.did) == 2)
    house.fire("asked", command="request")
    house.turn_over("plain")
    assert [what for what, _ in app.did] == ["then", "start begins"]
    app.goes_on.set()
    wait_for(lambda: len(app.did) == 4)
    threads = dict(app.did)
    assert list(threads) == ["then", "start begins", "start ends", "request"]
    assert threads["then"] == threads["request"] != threads["start ends"], "a request may read files, the loop may not"


def test_one_try_takes_ten_seconds_at_most(monkeypatch):
    """Then the log says that the app waits."""
    waited = []

    async def wait(tasks: Any, timeout: float) -> None:
        waited.append(timeout)

    monkeypatch.setattr("providers.file_worker.asyncio.wait", wait)
    monkeypatch.setattr("providers.late_start.asyncio", MagicMock(sleep=AsyncMock(side_effect=KeyboardInterrupt)))
    goes_on = threading.Event()
    with pytest.raises(KeyboardInterrupt):
        asyncio.run(LateStart(MagicMock())._wait(goes_on.wait))
    goes_on.set()
    assert waited == [10]


def test_an_app_that_is_started_again_and_again_while_it_waits_has_one_thread(house, share, tmp_path, monkeypatch):
    """AppDaemon starts all apps again after each lost connection to Home Assistant."""
    case = Countdown(house, tmp_path / "media", monkeypatch)
    _waits(case, house, share)
    for times in (2, 3, 4):
        house.start(case.entry)
        wait_for(lambda: len(house.started) == times and len(case.says_it_waits()) == times)
    assert _workers() == 1
    share.answers()
    wait_for(case.works)


def test_what_is_written_never_shows_half(tmp_path):
    """Whoever has the old file open, or is cut off, has the whole old one."""
    file = tmp_path / "saved.json"
    file.write_text("the old text", encoding="utf-8")
    with file.open(encoding="utf-8") as before:
        write_saved(str(file), "new")
        assert before.read() == "the old text"
    assert file.read_text(encoding="utf-8") == "new" and [path.name for path in tmp_path.iterdir()] == ["saved.json"]


def test_the_pauses_grow_to_a_minute_and_a_mistake_in_the_app_ends_the_wait(monkeypatch):
    app, pauses = MagicMock(), []

    async def pause(seconds: float) -> None:
        pauses.append(seconds)

    monkeypatch.setattr("providers.late_start.asyncio", MagicMock(sleep=pause))
    then = MagicMock()
    late = LateStart(app)
    late._then = then
    asyncio.run(late._wait(MagicMock(side_effect=[OSError(5, "Input/output error")] * 8 + [ValueError("a mistake")])))
    assert pauses == [5, 10, 20, 40, 60, 60, 60, 60]
    assert [call.kwargs["level"] for call in app.log.call_args_list] == ["WARNING", "ERROR"]
    assert "a mistake" in app.log.call_args.args[0]
    app.run_in.assert_not_called()
    late.holds(then)("event", {}, {})
    assert late._kept == {}


def test_a_damaged_file_is_kept_before_the_defaults_take_its_place(tmp_path):
    file, said = tmp_path / "saved.json", []
    assert read_saved(str(file), said.append) is None and said == []
    file.write_text('{"half": ', encoding="utf-8")
    assert read_saved(str(file), said.append) is None
    assert (tmp_path / "saved.json.damaged").read_text(encoding="utf-8") == '{"half": '
    assert len(said) == 1 and "damaged" in said[0]


@pytest.fixture
def no_copies(monkeypatch):
    """A share that can be read, and on which no copy can be made."""

    def refused(*_: Any, **__: Any) -> None:
        raise OSError(errno.EROFS, "Read-only file system")

    monkeypatch.setattr("shutil.copyfile", refused)
    return monkeypatch


def test_a_damaged_file_that_cannot_be_copied_is_never_saved_over(tmp_path, no_copies):
    file, said = tmp_path / "saved.json", []
    file.write_text('{"half": ', encoding="utf-8")
    assert read_saved(str(file), said.append) is None, "the app starts all the same"
    assert len(said) == 1 and "NOTHING IS SAVED" in said[0]
    with pytest.raises(PermissionError, match="no copy of it"):
        write_saved(str(file), "{}")
    assert file.read_text(encoding="utf-8") == '{"half": '
    write_saved(str(tmp_path / "other.json"), "{}")

    file.write_text("{}", encoding="utf-8")  # somebody repaired it, and the app starts again
    assert read_saved(str(file), said.append) == {}
    write_saved(str(file), "[]")
    assert file.read_text(encoding="utf-8") == "[]"


@pytest.mark.parametrize("case, command, payload", [
    (Photos, "update_config", Photos.saved),
    (PhotoFrame, "set_interval", {"seconds": 5}),
    (Countdown, "set_rotation_interval", {"seconds": 50}),
    (Films, "like", {"id": "c"}),
], ids=lambda value: getattr(value, "__name__", ""))
def test_an_app_whose_damaged_file_cannot_be_copied_works_and_saves_nothing(
        house, share, tmp_path, monkeypatch, no_copies, case, command, payload):
    app = case(house, tmp_path / "media", monkeypatch)
    app.save()
    app.path.write_text(app.text()[:-5], encoding="utf-8")
    house.start(app.entry)
    wait_for(lambda: house.started and app.begins())
    house.command(app.asked, command, **payload)
    house.turn_over(app.entry)
    assert app.path.read_text(encoding="utf-8") == app.text()[:-5]
    assert [text for text in house.told(app.entry, "ERROR") if "no copy of it could be kept" in text]


@pytest.mark.parametrize("case", [Photos, PhotoFrame, Countdown, Films], ids=lambda case: case.__name__)
def test_an_app_with_half_a_file_starts_and_keeps_it(case, house, share, tmp_path, monkeypatch):
    app = case(house, tmp_path / "media", monkeypatch)
    app.save()
    half = app.text()[:-5]
    app.path.write_text(half, encoding="utf-8")
    house.start(app.entry)
    wait_for(lambda: Path(f"{app.path}.damaged").exists() and house.told(app.entry, "ERROR"), 5)
    assert Path(f"{app.path}.damaged").read_text(encoding="utf-8") == half


NEVER, LATER = ("EROFS", "EACCES", "EPERM", "ENOSPC", "EDQUOT"), ("EIO", "ESTALE", "ETIMEDOUT", "ENOTCONN")


def _copy_fails(monkeypatch, *errors: str) -> list[str]:
    """The next copies end with these errors, and the ones after them work."""
    left, real = list(errors), shutil.copyfile

    def copy(*args: Any, **kwargs: Any) -> Any:
        if left:
            raise OSError(getattr(errno, left.pop(0)), "no copy")
        return real(*args, **kwargs)

    monkeypatch.setattr("shutil.copyfile", copy)
    return left


@pytest.mark.parametrize("error", NEVER + LATER)
def test_only_a_share_that_lets_nothing_be_written_ends_the_attempts_to_copy(tmp_path, monkeypatch, error):
    file, said = tmp_path / "saved.json", []
    file.write_text('{"half": ', encoding="utf-8")
    _copy_fails(monkeypatch, error)
    if error in NEVER:
        assert read_saved(str(file), said.append) is None and "NOTHING IS SAVED" in said[0]
        return
    with pytest.raises(OSError, match="no copy"):
        read_saved(str(file), said.append)
    assert said == [], "nothing is decided yet"
    assert read_saved(str(file), said.append) is None
    assert (tmp_path / "saved.json.damaged").read_text(encoding="utf-8") == '{"half": '
    write_saved(str(file), "{}")
    assert file.read_text(encoding="utf-8") == "{}"


def test_an_app_tries_again_when_the_copy_of_a_damaged_file_fails_once(house, share, tmp_path, monkeypatch):
    case = Countdown(house, tmp_path / "media", monkeypatch)
    case.save()
    half = case.path.read_text(encoding="utf-8")[:-9]
    case.path.write_text(half, encoding="utf-8")
    left = _copy_fails(monkeypatch, "EIO")
    house.start(case.entry)
    wait_for(lambda: Path(f"{case.path}.damaged").exists() and house.started)
    assert left == [] and Path(f"{case.path}.damaged").read_text(encoding="utf-8") == half
    wait_for(lambda: case.entry not in not_started())
    house.command(case.asked, "set_rotation_interval", seconds=50)
    wait_for(lambda: '"rotation_interval_s": 50' in case.path.read_text(encoding="utf-8"))


# -------------------------------------------------------------------- the frame library


def _library(folder: Path) -> tuple[FrameLibrary, Path, list[str]]:
    said: list[str] = []
    path = folder / "frame-library.json"
    return FrameLibrary(storage_path=str(path), log_fn=said.append), path, said


OLD, NEW = (json.dumps([BoardLibrary.saved[0] | {"name": name}]) for name in ("Old", "New"))


def _names(library: FrameLibrary) -> list[str]:
    return [frame.name for frame in library.list_frames()]


def test_a_damaged_library_that_cannot_be_copied_is_shown_from_its_backup_and_never_saved_over(tmp_path, no_copies):
    library, path, said = _library(tmp_path)
    path.write_text(NEW[:-5], encoding="utf-8")
    Path(f"{path}.bak").write_text(OLD, encoding="utf-8")
    library.load()
    assert _names(library) == ["Old"] and [text for text in said if "BLOCKED" in text]
    library.save()
    assert path.read_text(encoding="utf-8") == NEW[:-5]


@pytest.mark.parametrize("copies", [0, 1], ids=["of the damaged file", "of the backup"])
@pytest.mark.parametrize("error", LATER)
def test_a_library_whose_copy_fails_once_is_restored_by_the_next_try(tmp_path, monkeypatch, error, copies):
    library, path, said = _library(tmp_path)
    path.write_text(NEW[:-5], encoding="utf-8")
    Path(f"{path}.bak").write_text(OLD, encoding="utf-8")
    if copies:
        Path(path).unlink()
    _copy_fails(monkeypatch, error)
    with pytest.raises(OSError, match="no copy"):
        library.load()
    library.save()
    assert copies or path.read_text(encoding="utf-8") == NEW[:-5], "nothing is saved until a try has worked"
    library.load()
    assert _names(library) == ["Old"] and path.read_text(encoding="utf-8") == OLD
    assert copies or Path(f"{path}.damaged").read_text(encoding="utf-8") == NEW[:-5]
    library.add_frame(LibraryFrame(**BoardLibrary.saved[0] | {"name": "Next"}))
    assert "Next" in path.read_text(encoding="utf-8")


def test_a_backup_that_cannot_be_put_back_is_shown_and_can_be_saved(tmp_path, no_copies):
    """There is no other file that this could destroy."""
    library, path, _ = _library(tmp_path)
    Path(f"{path}.bak").write_text(OLD, encoding="utf-8")
    library.load()
    assert _names(library) == ["Old"]
    library.save()
    assert _names(library) == ["Old"] and path.read_text(encoding="utf-8")


def test_a_library_that_can_no_longer_be_read_is_not_saved_either(tmp_path):
    library, path, _ = _library(tmp_path)
    path.write_text(NEW, encoding="utf-8")
    library.load()
    path.write_text(NEW[:-5], encoding="utf-8")
    library.load()
    library.add_frame(LibraryFrame(**BoardLibrary.saved[0]))
    assert path.read_text(encoding="utf-8") == NEW[:-5]


def test_a_library_that_was_never_read_is_not_saved(tmp_path):
    library, path, _ = _library(tmp_path)
    path.write_text(NEW, encoding="utf-8")
    library.add_frame(LibraryFrame(**BoardLibrary.saved[0]))
    assert path.read_text(encoding="utf-8") == NEW


@pytest.mark.parametrize("errors", range(1, 8))
def test_a_share_that_recovers_in_the_middle_of_the_start_costs_no_frames(house, share, tmp_path, monkeypatch, errors):
    case = BoardLibrary(house, tmp_path / "media", monkeypatch)
    case.save()
    share.fails(errors)
    house.start(case.entry)
    wait_for(lambda: share.refused == errors and house.started)
    house.turn_over(case.entry)
    wait_for(case.works)
    assert case.path.read_text(encoding="utf-8") == case.text()


def test_an_error_says_nothing_about_the_library(tmp_path, share):
    library, path, _ = _library(tmp_path)
    path.write_text(NEW, encoding="utf-8")
    Path(f"{path}.bak").write_text(OLD, encoding="utf-8")
    share.fails()
    with pytest.raises(OSError):
        library.load()
    share.answers()
    library.save()
    assert path.read_text(encoding="utf-8") == NEW, "nothing is saved before the library was read"
    library.load()
    assert _names(library) == ["New"]


def test_an_error_does_not_bring_back_the_older_copy(tmp_path, monkeypatch):
    """``exists`` still works, and only the read of the newer file fails."""
    library, path, _ = _library(tmp_path)
    path.write_text(NEW, encoding="utf-8")
    Path(f"{path}.bak").write_text(OLD, encoding="utf-8")
    real = open

    def broken(name, *args, **kwargs):
        if str(name) == str(path):
            raise OSError(5, "Input/output error")
        return real(name, *args, **kwargs)

    with monkeypatch.context() as patched:
        patched.setattr("builtins.open", broken)
        with pytest.raises(OSError):
            library.load()
    assert path.read_text(encoding="utf-8") == NEW


def test_half_a_library_is_replaced_by_its_copy_and_kept(tmp_path):
    library, path, _ = _library(tmp_path)
    path.write_text(NEW[:-9], encoding="utf-8")
    Path(f"{path}.bak").write_text(OLD, encoding="utf-8")
    library.load()
    assert _names(library) == ["Old"] and path.read_text(encoding="utf-8") == OLD
    assert Path(f"{path}.damaged").read_text(encoding="utf-8") == NEW[:-9]


@pytest.mark.parametrize("damaged", ["frame-library.json", "frame-library.json.bak"])
def test_half_a_library_without_another_copy_is_never_written_over(tmp_path, damaged):
    library, path, said = _library(tmp_path)
    (tmp_path / damaged).write_text(NEW[:-9], encoding="utf-8")
    library.load()
    library.add_frame(LibraryFrame(**BoardLibrary.saved[0]))
    assert (tmp_path / damaged).read_text(encoding="utf-8") == NEW[:-9]
    assert any("CRITICAL" in text for text in said)


# --------------------------------------------------------------------- the health check


class Health:
    """The checker of ``apps-prod.yaml``, and what it tells the health check controller."""

    name = _entry_of("AppStartChecker")

    def __init__(self, house: House) -> None:
        self.house = house
        house.add(_class_of(PROD[self.name]), self.name, PROD[self.name])

    def told(self, command: str) -> list[dict]:
        return [json.loads(data["payload"]) for event, data in self.house.events
                if event == "health_check_command" and data["command"] == command]

    def now(self, event: str = "health_check_recheck") -> tuple[str, str]:
        self.house.fire(event)
        self.house.turn_over(self.name)
        report = self.told("report_status")[-1]
        assert report["checker_id"] == "app_start"
        (result,) = report["results"]
        return result["status"], result["detail"]


def test_a_person_learns_which_apps_wait_and_that_they_run_again(house, share, tmp_path, monkeypatch, clock):
    countdown, films = (case(house, tmp_path / "media", monkeypatch) for case in (Countdown, Films))
    health = Health(house)
    countdown.save()
    films.save()
    share.stops()
    house.start()
    wait_for(lambda: len(house.started) == 3 and countdown.says_it_waits() and films.says_it_waits())
    assert health.told("register_checker")[0] == {
        "checker_id": "app_start", "checker_name": "App Start", "check_names": ["Apps Started"]}
    clock.return_value += 599
    assert health.now() == ("ok", "Not finished starting, less than 10 min so far: 2 app(s)")
    clock.return_value += 1
    status, detail = health.now()
    assert status == "warning" and countdown.entry in detail and films.entry in detail
    assert detail.startswith("Not finished starting for 10 min; mostly the network folder /media does not answer")
    share.answers()
    wait_for(lambda: countdown.begins() and films.begins())
    assert health.now() == ("ok", "No app waits for its files")


def test_an_app_that_is_started_again_has_waited_since_the_first_time(house, share, tmp_path, monkeypatch, clock):
    case, health = Countdown(house, tmp_path / "media", monkeypatch), Health(house)
    _waits(case, house, share)
    house.start(health.name)
    clock.return_value += 590
    house.start(case.entry)
    wait_for(lambda: len(house.started) == 3)
    clock.return_value += 10
    assert health.now()[0] == "warning"


def test_the_check_runs_every_minute_and_registers_with_a_controller_that_starts_again(house, clock):
    health = Health(house)
    house.apps[health.name].run_every = run_every = MagicMock()
    house.start()
    wait_for(lambda: house.started)
    ((check, *when),) = [call.args for call in run_every.call_args_list]
    assert when == ["now+5", 60]
    assert health.told("report_status") == []
    check({})
    assert len(health.told("report_status")) == 1
    assert len(health.told("register_checker")) == 1
    assert health.now("health_check_controller_ready")[0] == "ok"
    first, second = health.told("register_checker")
    assert first == second and len(health.told("report_status")) == 2


def test_an_app_that_a_person_stops_while_it_waits_is_not_on_the_list(house, share, tmp_path, monkeypatch, clock):
    case, health = Countdown(house, tmp_path / "media", monkeypatch), Health(house)
    _waits(case, house, share)
    house.start(health.name)
    wait_for(lambda: len(house.started) == 2)
    clock.return_value += 600
    assert health.now()[0] == "warning"
    house.stop(case.entry)
    assert health.now() == ("ok", "No app waits for its files")
    house.start(case.entry)
    wait_for(lambda: len(house.started) == 3)
    assert health.now()[0] == "warning", "it waits again, since the first time"


def test_an_app_that_gave_up_is_critical_until_it_starts_again(house, share, tmp_path, monkeypatch, clock):
    case, health = Board(house, tmp_path / "media", monkeypatch), Health(house)
    case.path.parent.mkdir(parents=True)
    case.path.write_text("clock: [", encoding="utf-8")
    house.start()
    wait_for(lambda: len(house.started) == 2 and [text for text in house.told(case.entry, "ERROR") if "does not start" in text])
    status, detail = health.now()
    assert status == "critical" and case.entry in detail
    house.stop(case.entry)
    assert health.now()[0] == "ok", "somebody knows, and has stopped it"
    case.save()
    share.stops()
    house.start(case.entry)
    wait_for(lambda: case.says_it_waits())
    assert health.now()[0] == "ok", "it waits, and not for long yet"
    share.answers()
    wait_for(case.begins)
    assert health.now()[0] == "ok"
