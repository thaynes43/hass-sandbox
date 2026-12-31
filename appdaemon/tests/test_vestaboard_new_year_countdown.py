"""The New Year countdown on the real controller, with a clock that only the test moves.

The board, the time and the other automations' frames are made up. Times are local, as in the pod: the evening of
31 December 2026 and the night after. Timers fire at their second, the controller ticks every 15 seconds at :07, :22,
:37 and :52, as it does at some phase in the house.
"""

from __future__ import annotations

import asyncio
import json
import math
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Optional

import pytest
from test_vestaboard_controller_app import _make_app
from test_vestaboard_stays_true import Moment
from test_vestaboard_write_again import Wall

from providers.vestaboard.character_encoding import CHAR_TO_CODE, CODE_TO_CHAR, COLOR_CODES, text_to_grid
from vestaboard_apps._shared.config_store import AutomationConfigStore
from vestaboard_apps._shared.frame_queue import HELD_WAIT_MAX_S
from vestaboard_apps.automations.calendar_clock import calendar_clock_app
from vestaboard_apps.automations.new_year_countdown import scenes
from vestaboard_apps.automations.new_year_countdown.evening import MIN_GAP_S, Evening
from vestaboard_apps.automations.new_year_countdown.new_year_countdown_app import NewYearCountdownApp
from vestaboard_apps.automations.weather_schedule.weather_schedule_app import WeatherScheduleApp

ARGS = {"starts_at": "2026-12-31 06:45:00", "midnight": "2027-01-01 00:00:00", "ends_at": "2027-01-01 00:30:00"}
MIDNIGHT = datetime(2027, 1, 1).timestamp()
END = datetime(2027, 1, 1, 0, 30).timestamp()
LEAD = 5
COUNTDOWN = "new_year_countdown"


def at(clock: str) -> float:
    """A time of the evening, or of the night after when it is before 06:00."""
    hour, minute, *second = (int(part) for part in clock.split(":"))
    day = datetime(2027, 1, 1) if hour < 6 else datetime(2026, 12, 31)
    return day.replace(hour=hour, minute=minute, second=second[0] if second else 0).timestamp()


def morning(clock: str) -> float:
    """A time of the morning of 1 January."""
    return at(clock) + (86400 if at(clock) < MIDNIGHT else 0)


def hms(moment: float) -> str:
    return datetime.fromtimestamp(moment).strftime("%H:%M:%S")


def words(grid: list[list[int]]) -> str:
    """The letters on the board, without the color tiles."""
    return " ".join(" ".join("".join(CODE_TO_CHAR.get(code, " ") if 0 < code < 63 else " " for code in row)
                             for row in grid).split())


def true_when_settled(text: str, written: float, lead_s: float = LEAD) -> bool:
    """Whether a countdown frame says what is true when it has settled, *lead_s* after its write. Minutes are counted
    up, seconds are exact."""
    left = MIDNIGHT - written - lead_s
    parts = text.split()
    if "SECONDS" in parts or "SECOND" in parts:
        return int(parts[parts.index("NEW") + 2]) == round(left)
    if "GO" in parts:
        minutes, seconds = parts[parts.index("NEW") + 2].split(":")
        return int(minutes) * 60 + int(seconds) == round(left)
    count = dict(zip(parts[1::1], parts[0::1]))
    hours = int(count.get("HOURS", count.get("HOUR", 0)))
    minutes = int(count.get("MINUTES", count.get("MINUTE", 0)))
    return hours * 60 + minutes == math.ceil(round(left) / 60)


@dataclass(eq=False)
class Timer:
    when: float
    seq: int
    callback: Any
    kwargs: dict
    every: Optional[float] = None


class Night(Wall):
    """The house: the real controller, its config file, the real countdown and clock, and timers on one clock."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, store: str, start: float) -> None:
        super().__init__(monkeypatch)
        monkeypatch.setattr(calendar_clock_app, "datetime", Moment)
        self.store, self.now = store, start
        self.timers: list[Timer] = []
        self.listeners: list[tuple[str, Any]] = []
        self.writes: list[tuple[float, list[list[int]]]] = []
        self.attempts: list[tuple[float, str, bool]] = []
        self.apps: dict[str, Any] = {}
        self.seq = 0
        self.tick_at = start - (start - 7) % 15 + 15
        self._wire(self.app)

    # ------------------------------------------------------------------
    # The controller and the event bus
    # ------------------------------------------------------------------

    def _wire(self, app: Any) -> None:
        app.run_in = lambda callback, _seconds, **kwargs: callback(kwargs)
        app.fire_event = lambda event, **data: self.dispatch(event, data)
        app._board_io.is_sleeping = self.asleep
        app._config_store = store = AutomationConfigStore(self.store)
        store.load()

    def asleep(self) -> bool:
        clock = datetime.fromtimestamp(self.now).time()
        return clock >= datetime(2000, 1, 1, 1).time() and clock < datetime(2000, 1, 1, 6, 45).time()

    def dispatch(self, event: str, data: dict) -> None:
        for name, callback in list(self.listeners):
            if name == event:
                callback(event, data, {})

    def restart(self) -> None:
        """AppDaemon starts anew: a new controller with an empty queue, and every app of before is gone."""
        self.timers, self.listeners, self.apps = [], [], {}
        self.app = app = _make_app()
        app.initialize()
        app.create_task = asyncio.ensure_future
        app.log = lambda text, level="INFO": self.lines.append((level, text))
        app._read_board_state = _nothing
        app.set_state = lambda _entity, state, attributes: self.told.append(attributes)
        self._wire(app)

    async def write_frame(self, characters: list[list[int]]) -> bool:
        worked = await super().write_frame(characters)
        self.attempts.append((self.now, words(characters), worked))
        if worked:
            self.writes.append((self.now, characters))
        return worked

    # ------------------------------------------------------------------
    # Apps
    # ------------------------------------------------------------------

    def add(self, cls: type, name: str, **args: Any) -> Any:
        app = cls.__new__(cls)
        app.name, app.args = name, dict(args)
        app.log = lambda *_, **__: None
        app.create_task = asyncio.ensure_future
        app.fire_event = lambda event, **data: (self.app._on_command(event, data, {})
                                                if event == "vestaboard_controller_command" else self.dispatch(event, data))

        def listen(callback: Any, event: str, **_: Any) -> tuple[str, Any]:
            self.listeners.append(handle := (event, callback))
            return handle

        app.listen_event = listen
        app.cancel_listen_event = lambda handle: handle in self.listeners and self.listeners.remove(handle)
        app.run_in = lambda callback, seconds, **kwargs: self._timer(self.now + seconds, callback, kwargs)
        app.run_every = lambda callback, start, interval, **kwargs: self._timer(start.timestamp(), callback, kwargs, interval)
        app.cancel_timer = lambda timer: timer in self.timers and self.timers.remove(timer)
        self.apps[name] = app
        return app

    def countdown(self, **args: Any) -> NewYearCountdownApp:
        app = self.add(NewYearCountdownApp, COUNTDOWN, **{**ARGS, **args})
        app.initialize()
        return app

    def clock(self) -> Any:
        """The clock with its settings of today: it holds an hour and is drawn every five minutes."""
        app = self.add(calendar_clock_app.CalendarClockApp, "calendar_clock", ttl_minutes=60, update_interval_minutes=5)
        app.set_enabled(True)
        return app

    def weather(self) -> Any:
        app = self.add(WeatherScheduleApp, "weather_schedule", ttl_minutes=120, force_push=True)

        async def report(**_: Any) -> list[list[int]]:
            return text_to_grid(f"WEATHER {hms(self.now)}")

        app.generate_frame = report
        app._on_daily_fire({})
        return app

    def item(self, text: str, source: str, minutes: int = 30, **more: Any) -> None:
        """A frame of another automation, pushed as a forced one: a calendar reminder, a preview, a generate."""
        self.app._handle_push_automation_frame_event({
            "automation_id": source, "characters": json.dumps(text_to_grid(text)), "ttl_s": minutes * 60,
            "should_expire": True, "override_ttl": True, **more})

    async def person(self, text: str, **more: Any) -> None:
        self.app._handle_push_frame({"frame": text_to_grid(text), "source": "user", "own_time": True, **more})
        await self.settle()

    def command(self, command: str, **payload: Any) -> None:
        self.app._on_command("vestaboard_controller_command", {"command": command, "payload": json.dumps(payload)}, {})

    def _timer(self, when: float, callback: Any, kwargs: dict, every: Optional[float] = None) -> Timer:
        self.seq += 1
        self.timers.append(timer := Timer(when, self.seq, callback, kwargs, every))
        return timer

    def timers_of(self, name: str) -> list[Timer]:
        app = self.apps.get(name)
        return [t for t in self.timers if getattr(t.callback, "__self__", None) is app]

    # ------------------------------------------------------------------
    # The clock
    # ------------------------------------------------------------------

    async def until(self, end: float) -> None:
        """Move the clock to *end*, firing every timer and controller tick on the way at its own second."""
        assert end >= self.now, "the clock only goes forward"
        while True:
            timer = min(self.timers, key=lambda t: (t.when, t.seq), default=None)
            if timer is not None and timer.when <= min(self.tick_at, end):
                self.now = max(self.now, timer.when)
                self.timers.remove(timer)
                if timer.every:
                    timer.when += timer.every
                    self.timers.append(timer)
                timer.callback(timer.kwargs)
            elif self.tick_at <= end:
                self.now = self.tick_at
                self.tick_at += 15
                await self.app._tick()
            else:
                break
            await self.settle()
        self.now = end

    # ------------------------------------------------------------------
    # What the board showed
    # ------------------------------------------------------------------

    @property
    def board(self) -> str:
        return words(self.writes[-1][1]) if self.writes else ""

    def written(self, start: float = 0, end: float = math.inf) -> list[tuple[float, str]]:
        return [(moment, words(grid)) for moment, grid in self.writes if start <= moment < end]

    def displayed_source(self) -> Optional[str]:
        shown = self.app._queue._displayed
        return shown.source if shown else None


async def _nothing() -> None:
    return None


@pytest.fixture
def night(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> Any:
    def make(start: str) -> Night:
        house = Night(monkeypatch, str(tmp_path / "automation-config.yaml"), at(start))
        house.app._read_board_state = _nothing
        return house
    return make


def countdown_writes(house: Night, start: float = 0, end: float = math.inf) -> list[tuple[float, str]]:
    return [(moment, text) for moment, text in house.written(start, end) if "COUNTDOWN" in text or "HAPPY" in text]


# ---------------------------------------------------------------------------
# The plan, without a controller
# ---------------------------------------------------------------------------


def evening(lead_s: float = LEAD) -> Evening:
    return Evening(at("06:45"), MIDNIGHT, END, 2027, lead_s)


def test_the_steps_of_the_evening_follow_the_clock() -> None:
    steps = {hms(step.write_at): (step.kind, step.number) for step in evening().steps}
    assert steps["06:45:00"] == ("count", 17 * 3600 + 15 * 60)  # the start is not written before it
    assert steps["17:29:55"] == ("count", 6 * 3600 + 30 * 60)
    assert steps["22:54:55"] == ("count", 65 * 60)
    assert "22:55:55" not in steps and steps["22:59:55"] == ("count", 3600)
    assert steps["23:00:55"] == ("count", 59 * 60) and steps["23:53:55"] == ("count", 360)
    assert [steps[f"23:5{m}"] for m in ("4:55", "5:25", "8:25")] == [("count", 300), ("count", 270), ("count", 90)]
    assert [steps[t] for t in ("23:58:55", "23:59:10", "23:59:25", "23:59:45")] == [("count", s) for s in (60, 45, 30, 10)]
    assert steps["00:00:00"] == ("midnight", 0) and steps["00:00:15"] == ("cheers", 0)
    assert [steps[f"00:{m}:55"] for m in ("04", "09", "14", "19", "24")] == [("afterglow", n) for n in range(1, 6)]
    assert max(step.write_at for step in evening().steps) < END
    assert len([s for s in steps.values() if s[0] == "count"]) == 195 + 55 + 8 + 4


@pytest.mark.parametrize("lead_s", [0, 2, 5, 8, 10, 30])
def test_every_two_writes_of_the_evening_are_15_seconds_apart_and_each_settles_true(lead_s: float) -> None:
    plan = evening(lead_s)
    writes = [step.write_at for step in plan.steps]
    assert min(b - a for a, b in zip(writes, writes[1:])) >= MIN_GAP_S
    midnight = next(step for step in plan.steps if step.kind == "midnight")
    assert midnight.write_at <= MIDNIGHT + MIN_GAP_S - min(plan.lead_s, 10) and midnight.write_at + plan.lead_s >= MIDNIGHT
    for step in plan.steps:
        if step.kind == "count":
            assert true_when_settled(words(plan._grid(step.kind, step.number)), step.write_at, plan.lead_s), hms(step.write_at)


def test_the_words_are_right() -> None:
    assert scenes.left_lines(17 * 3600 + 15 * 60) == ("17 HOURS", "15 MINUTES")
    assert scenes.left_lines(4 * 3600) == (" 4 HOURS",)
    assert scenes.left_lines(3600 + 60) == (" 1 HOUR", " 1 MINUTE")
    assert scenes.left_lines(3600) == (" 1 HOUR",)
    assert scenes.left_lines(59 * 60 + 1) == (" 1 HOUR",)  # counted up: 59 minutes and a second are an hour
    assert scenes.left_lines(59 * 60) == ("59 MINUTES",)  # never 0 hours, never 0 minutes
    assert scenes.left_lines(301) == (" 6 MINUTES",)
    assert scenes.left_lines(300) == ("5:00", "TO GO")
    assert scenes.left_lines(61) == ("1:01", "TO GO")
    assert scenes.left_lines(60) == ("60", "SECONDS")
    assert scenes.left_lines(1) == ("1", "SECOND")
    for left in (17 * 3600, 3 * 3600 + 60, 3600, 40 * 60, 600, 300, 150, 60, 45, 30, 10):
        assert "COUNTDOWN TO NEW YEAR" in words(scenes.countdown(left))
    assert words(scenes.midnight(2027)).startswith("HAPPY NEW YEAR")


def test_every_frame_of_the_evening_is_on_the_wheel_and_only_digits_flip_between_steps() -> None:
    plan = evening()
    allowed = {0, *CHAR_TO_CODE.values(), *(code for name, code in COLOR_CODES.items() if name != "black")}
    grids = [(step, plan._grid(step.kind, step.number)) for step in plan.steps]
    for step, grid in grids:
        assert len(grid) == 6 and all(len(row) == 22 for row in grid)
        assert {code for row in grid for code in row} <= allowed, hms(step.write_at)
    changed: dict[str, int] = {}
    for (before, old), (step, new) in zip(grids, grids[1:]):
        cells = [(r, c) for r in range(6) for c in range(22) if old[r][c] != new[r][c]]
        if step.kind == before.kind == "count" and scenes.stage(before.number) == scenes.stage(step.number) and \
                _wording(before.number) == _wording(step.number):
            # Only digits change, and the fuse in the last minute: the words stand still.
            assert all(new[r][c] in range(27, 37) or old[r][c] in range(27, 37) or r == 5 for r, c in cells), hms(step.write_at)
            changed[hms(step.write_at)] = len(cells)
    assert changed["17:34:55"] == 2 and changed["17:39:55"] == 1 and changed["21:09:55"] == 1 and changed["23:41:55"] == 1
    assert changed["23:55:25"] == 2 and changed["23:59:10"] == 2 + 4  # two digits and four tiles of the fuse


def _wording(left_s: int) -> tuple[str, ...]:
    return tuple(re.sub(r"[0-9]", "", line) for line in scenes.left_lines(left_s))


def test_a_restart_finds_its_place() -> None:
    plan = evening()
    late = plan.plan(at("17:32"), None)  # the countdown claims the board with the value of now
    assert words(late.push.grid).endswith("6 HOURS 28 MINUTES") and hms(late.wake) == "17:34:55"
    last_minute = plan.plan(at("23:59:20"), None)  # 35 seconds when it has settled; 30 is too near and left out
    assert words(last_minute.push.grid).endswith("35 SECONDS") and hms(last_minute.wake) == "23:59:45"
    before_midnight = plan.plan(at("23:59:50"), None)  # midnight is near: nothing now, and midnight on time
    assert before_midnight.push is None and hms(before_midnight.wake) == "00:00:00"
    after = plan.plan(at("00:10:30"), None)
    assert words(after.push.grid) == words(scenes.afterglow(2, 2027)) and hms(after.wake) == "00:14:55"
    assert plan.plan(at("00:30"), None) == plan.plan(at("00:31"), None) == plan.plan(at("02:00"), None)
    assert plan.plan(at("02:00"), None).push is None and plan.plan(at("02:00"), None).wake is None
    # A timer three seconds late shows the present, not the step it was for, and only when no step is near.
    sixty = plan.plan(at("23:58:55"), None).push
    assert sixty is not None and words(sixty.grid).endswith("60 SECONDS")
    late_timer = plan.plan(at("23:59:13"), sixty)
    assert late_timer.push is None and hms(late_timer.wake) == "23:59:25"
    five_minutes_late = plan.plan(at("17:40:20"), plan.plan(at("17:34:55"), None).push)
    assert words(five_minutes_late.push.grid).endswith("6 HOURS 20 MINUTES") and hms(five_minutes_late.wake) == "17:44:55"
    assert plan.plan(at("06:00"), None) .push is None and hms(plan.plan(at("06:00"), None).wake) == "06:45:00"


# ---------------------------------------------------------------------------
# The evening on the real controller
# ---------------------------------------------------------------------------


def test_the_whole_evening_belongs_to_the_countdown_and_ends_at_half_past_twelve(night: Any) -> None:
    async def story() -> None:
        house = night("14:30")
        house.clock()
        await house.until(at("14:35:10"))
        house.countdown()  # the deploy: nobody clicks anything
        await house.settle()
        assert house.board.startswith("COUNTDOWN TO NEW YEAR 9 HOURS 25 MINUTES")
        house._timer(at("17:45"), lambda _: house.weather(), {})
        house._timer(at("20:00:03"), lambda _: house.item("BALLET IN 30 MIN", "calendar_summary_family", renews=True), {})
        house._timer(at("21:00:01"), lambda _: house.item("A TREE", "art_from_library", minutes=1), {})
        house._timer(at("23:59:30"), lambda _: house.item("WEATHER NOW", "weather_schedule"), {})
        await house.until(at("01:05"))
        during = house.written(at("14:35:10"), END)
        assert during and all("COUNTDOWN" in text or "HAPPY" in text for _, text in during), {text for _, text in during}
        moments = [moment for moment, _ in during]
        assert min(b - a for a, b in zip(moments, moments[1:])) >= MIN_GAP_S
        for moment, text in during:
            if "COUNTDOWN" in text:
                assert true_when_settled(text, moment), (hms(moment), text)
        by_time = {hms(moment): text for moment, text in during}
        assert by_time["23:59:45"].endswith("10 SECONDS") and by_time["00:00:00"] == "HAPPY NEW YEAR"
        assert "00:00:15" in by_time and by_time["00:00:15"] == "HAPPY NEW YEAR"
        assert len(during) == len(evening().steps) - 3 - 92 + 1  # the steps from 14:35 on, the start included
        # Within one tick after 00:30 the clock comes back with the time of now, and nothing of the afternoon.
        after = house.written(END)
        assert after and after[0][0] <= END + 15 and "12:30 AM" in after[0][1]
        assert not [text for _, text in after if "COUNTDOWN" in text or "HAPPY" in text or "WEATHER" in text
                    or "BALLET" in text or "TREE" in text]
        assert not house.written(at("01:00"))  # the board sleeps as always

    asyncio.run(story())


@pytest.mark.parametrize("clock_first", [False, True])
@pytest.mark.parametrize("moment, first, then", [
    ("17:32", "6 HOURS 28 MINUTES", (at("17:34:55"), "6 HOURS 25 MINUTES")),
    ("23:59:20", "35 SECONDS", (at("23:59:45"), "10 SECONDS")),
    ("00:10", "HAPPY NEW YEAR", (at("00:14:55"), "HAPPY NEW YEAR")),
])
def test_a_restart_during_the_evening_takes_up_the_countdown_where_it_is(
        night: Any, moment: str, first: str, then: Any, clock_first: bool) -> None:
    async def story() -> None:
        house = night("16:00")
        house.countdown()
        house.clock()
        await house.until(at(moment))
        house.restart()
        if clock_first:  # AppDaemon starts the apps in an order of its own
            house.clock()
            await house.settle()
        house.countdown()
        house.clock()
        await house.settle()
        assert house.writes[-1][0] == at(moment) and first in house.board
        assert house.displayed_source() == COUNTDOWN
        await house.until(then[0] + 1)
        assert house.writes[-1][0] == then[0] and then[1] in house.board
        await house.until(at("00:40"))
        since = [moment for moment, _ in countdown_writes(house, at(moment))]
        assert min(b - a for a, b in zip(since, since[1:])) >= MIN_GAP_S
        assert [text for moment, text in house.written(at("00:00"), at("00:00:01"))] in ([], ["HAPPY NEW YEAR"])
        assert "12:30 AM" in house.written(END)[0][1]

    asyncio.run(story())


@pytest.mark.parametrize("moment", ["00:31", "02:00"])
def test_after_the_end_a_restart_does_nothing_of_the_countdown_for_ever(night: Any, moment: str) -> None:
    async def story() -> None:
        house = night("23:58")
        house.countdown()
        house.clock()
        await house.until(at(moment))
        house.restart()
        app = house.countdown()
        house.clock()
        await house.until(morning("09:00"))
        assert not countdown_writes(house, at(moment)) and not house.timers_of(COUNTDOWN)
        assert house.written(morning("06:45"), morning("06:46")) and "COUNTDOWN" not in house.board
        app.set_enabled(True)  # also when somebody switches it on, or asks for a rehearsal
        house.command("preview_automation", automation_id=COUNTDOWN)
        house.dispatch("vb_auto_generate", {"automation_id": COUNTDOWN, "generate_kwargs": {"rehearsal_s": 75}})
        await house.until(morning("09:10"))
        assert not countdown_writes(house, at(moment)) and not house.timers_of(COUNTDOWN)

    asyncio.run(story())


def test_a_restart_of_the_controller_alone_gets_the_countdown_back_at_once(night: Any) -> None:
    async def story() -> None:
        house = night("20:00")
        app = house.countdown()
        await house.until(at("20:12:30"))
        listeners = [entry for entry in house.listeners if getattr(entry[1], "__self__", None) is app]
        house.restart()
        house.apps[COUNTDOWN], house.listeners = app, listeners  # the countdown lives on and hears the new controller
        house.dispatch("vestaboard_controller_ready", {})
        await house.settle()
        assert house.writes[-1][0] == at("20:12:30") and house.board.endswith("3 HOURS 48 MINUTES")

    asyncio.run(story())


def test_a_person_may_interrupt_until_ten_to_midnight_and_then_waits(night: Any) -> None:
    async def story() -> None:
        house = night("21:00")
        house.clock()
        house.countdown()
        await house.until(at("21:00:30"))
        await house.person("DINNER IS READY", ttl_minutes=10)
        assert house.board == "DINNER IS READY"
        await house.until(at("21:10:15"))
        assert house.board == "DINNER IS READY", "a step does not cut it off"
        await house.until(at("21:10:45"))
        assert house.board.endswith("2 HOURS 50 MINUTES"), "it comes back first, with the value of now"
        # Without a TTL it stays until the next step of the countdown.
        await house.until(at("22:01"))
        await house.person("HELLO")
        await house.until(at("22:04:54"))
        assert house.board == "HELLO"
        await house.until(at("22:04:56"))
        assert house.board.endswith("1 HOUR 55 MINUTES")
        # One that would outlast the evening: the countdown takes the board back at 23:50, and it never returns.
        await house.until(at("23:40:30"))
        await house.person("GO TEAM", ttl_minutes=180)
        await house.until(at("23:49:59"))
        assert house.board == "GO TEAM"
        await house.until(at("23:50:08"))
        assert house.writes[-1][0] == at("23:50:07") and house.board.endswith("10 MINUTES")
        await house.until(at("23:52:30"))
        await house.person("LATE MESSAGE", ttl_minutes=60)
        assert house.board.endswith("8 MINUTES"), "from 23:50 a person's message waits as well"
        await house.until(at("00:45"))
        texts = [text for _, text in house.written(at("23:50"))]
        assert "GO TEAM" not in texts and "LATE MESSAGE" not in texts, "what waited longer than ten minutes is dropped"
        assert "12:30 AM" in house.written(END)[0][1]

    asyncio.run(story())


def test_a_message_after_the_end_is_shown_and_one_that_waited_briefly_comes_after_the_countdown(night: Any) -> None:
    async def story() -> None:
        house = night("00:20")
        house.countdown()
        await house.until(at("00:25:00"))
        await house.person("NEW MESSAGE", ttl_minutes=10)
        assert "HAPPY" in house.board
        await house.until(at("00:30:08"))
        assert house.board == "NEW MESSAGE" and END - at("00:25") < HELD_WAIT_MAX_S
        await house.person("AFTER", ttl_minutes=5)
        assert house.board == "AFTER"

    asyncio.run(story())


@pytest.mark.parametrize("off, on", [
    ({"command": "deactivate_automation"}, {"command": "activate_automation"}),
    ({"command": "set_automation_config", "config": {"enabled": False}},
     {"command": "set_automation_config", "config": {"enabled": True}}),
])
def test_switching_it_off_gives_the_board_back_at_once_and_on_again_goes_on_where_it_is(night: Any, off: dict, on: dict) -> None:
    async def story() -> None:
        house = night("19:58")
        house.clock()
        house.countdown()
        await house.until(at("20:02:30"))
        assert "COUNTDOWN" in house.board
        house.command(off["command"], automation_id=COUNTDOWN, **({"config": off["config"]} if "config" in off else {}))
        await house.settle()
        assert house.writes[-1][0] == at("20:02:30") and "PM" in house.board
        assert not house.timers_of(COUNTDOWN) and house.displayed_source() == "calendar_clock"
        await house.until(at("20:30"))
        assert not countdown_writes(house, at("20:02:30"))
        house.command(on["command"], automation_id=COUNTDOWN, **({"config": on["config"]} if "config" in on else {}))
        await house.settle()
        assert house.writes[-1][0] == at("20:30") and house.board.endswith("3 HOURS 30 MINUTES")
        assert len(house.timers_of(COUNTDOWN)) == 1
        await house.until(at("20:35:30"))
        assert house.board.endswith("3 HOURS 25 MINUTES")

    asyncio.run(story())


def test_the_hold_ends_by_itself_when_the_countdown_is_dead(night: Any) -> None:
    async def story() -> None:
        house = night("22:50")
        house.clock()
        house.countdown()
        await house.until(at("23:00:10"))
        house.timers = [t for t in house.timers if t not in house.timers_of(COUNTDOWN)]  # it dies without a word
        house.item("A TREE", "art_from_library", minutes=120)
        await house.until(at("00:29:59"))
        assert house.board.endswith("1 HOUR"), "nobody else takes the board meanwhile"
        await house.until(at("00:30:16"))
        assert "12:30 AM" in house.board and house.displayed_source() == "calendar_clock"
        assert house.writes[-1][0] <= END + 15
        await house.until(at("00:59"))
        assert not [text for _, text in house.written(END) if "COUNTDOWN" in text or "TREE" in text]
        assert all(frame.holds_until is None for frame in house.app._queue._all())

    asyncio.run(story())


def test_a_failed_write_is_not_tried_again_when_it_would_be_false_or_too_near_the_next(night: Any) -> None:
    async def story() -> None:
        house = night("23:29")
        house.countdown()
        await house.until(at("23:29:50"))
        house.away = "Cannot connect to host"
        await house.until(at("23:29:58"))
        house.away = ""
        await house.until(at("23:30:30"))
        # A minute is true for a minute: tried again with the next tick.
        assert [(hms(moment), ok) for moment, _, ok in house.attempts[-2:]] == [("23:29:55", False), ("23:30:07", True)]
        assert house.board.endswith("30 MINUTES")
        await house.until(at("23:59:44"))
        before = len(house.attempts)
        house.away = "Cannot connect to host"
        await house.until(at("00:00:02"))
        house.away = ""
        await house.until(at("00:01"))
        # Seconds are not true any more 5 s later, and a second try of midnight would come too near the next scene,
        # which brings the same words.
        assert [(hms(moment), text, ok) for moment, text, ok in house.attempts[before:]] == [
            ("23:59:45", "COUNTDOWN TO NEW YEAR 10 SECONDS", False),
            ("00:00:00", "HAPPY NEW YEAR", False),
            ("00:00:15", "HAPPY NEW YEAR", True),
        ]

    asyncio.run(story())


def test_a_rehearsal_plays_the_last_stretch_and_then_the_real_countdown_goes_on(night: Any) -> None:
    async def story() -> None:
        house = night("19:55")
        house.clock()
        house.countdown()
        await house.until(at("20:00:30"))
        house.dispatch("vb_auto_generate", {"automation_id": COUNTDOWN, "generate_kwargs": json.dumps({"rehearsal_s": 75})})
        await house.settle()
        house.dispatch("vb_auto_generate", {"automation_id": COUNTDOWN, "generate_kwargs": {"rehearsal_s": 75}})  # ignored
        house.item("A TREE", "art_from_library")  # waits
        await house.until(at("20:03:00"))
        shown = house.written(at("20:00:30"), at("20:03"))
        assert [(hms(moment), text.split()[-2:] if "COUNTDOWN" in text else text) for moment, text in shown] == [
            ("20:00:40", ["60", "SECONDS"]), ("20:00:55", ["45", "SECONDS"]), ("20:01:10", ["30", "SECONDS"]),
            ("20:01:30", ["10", "SECONDS"]), ("20:01:45", "HAPPY NEW YEAR"), ("20:02:00", "HAPPY NEW YEAR"),
            ("20:02:45", ["58", "MINUTES"]),
        ]
        assert house.board.endswith("3 HOURS 58 MINUTES") and len(house.timers_of(COUNTDOWN)) == 1
        await house.until(at("20:05:30"))
        assert house.board.endswith("3 HOURS 55 MINUTES") and "TREE" not in str(house.written(at("20:00")))

    asyncio.run(story())


def test_a_rehearsal_is_clamped_refused_late_and_ends_when_switched_off(night: Any) -> None:
    async def story() -> None:
        house = night("19:00")
        house.clock()
        app = house.countdown()
        await house.until(at("19:00:30"))
        house.dispatch("vb_auto_generate", {"automation_id": COUNTDOWN, "generate_kwargs": {"rehearsal_s": 5}})
        await house.settle()
        assert app._rehearsal.midnight == at("19:01:30")
        house.command("deactivate_automation", automation_id=COUNTDOWN)
        await house.settle()
        assert app._rehearsal is None and not house.timers_of(COUNTDOWN) and "PM" in house.board
        # Switched off, a rehearsal plays and then gives the board back by itself.
        house.dispatch("vb_auto_generate", {"automation_id": COUNTDOWN, "generate_kwargs": {"rehearsal_s": 1000}})
        await house.settle()
        assert app._rehearsal.midnight == at("19:05:30")
        await house.until(at("19:06:20"))
        assert house.board == "HAPPY NEW YEAR"
        await house.until(at("19:06:46"))
        assert "PM" in house.board and not house.timers_of(COUNTDOWN) and app._rehearsal is None
        assert not house.app._queue.holds(COUNTDOWN, house.now)
        house.command("activate_automation", automation_id=COUNTDOWN)
        await house.until(at("23:30:30"))
        house.dispatch("vb_auto_generate", {"automation_id": COUNTDOWN, "generate_kwargs": {"rehearsal_s": 60}})
        await house.settle()
        assert app._rehearsal is None, "from 23:30 the real one is near"

    asyncio.run(story())


def test_twice_initialized_and_many_config_events_give_one_timer_and_no_extra_push(night: Any) -> None:
    async def story() -> None:
        house = night("18:00")
        app = house.countdown()
        await house.settle()
        app.initialize()
        await house.settle()
        for _ in range(3):
            house.command("set_automation_config", automation_id=COUNTDOWN, config={"enabled": True})
            house.dispatch("vb_auto_config", {"automation_id": COUNTDOWN, "config": {"enabled": True}})
            await house.settle()
        assert len(house.timers_of(COUNTDOWN)) == 1 and len(countdown_writes(house)) == 1
        assert len([entry for entry in house.listeners if entry[0] == "vb_auto_config"]) == 1
        await house.until(at("18:30"))
        assert len(countdown_writes(house)) == 1 + 6

    asyncio.run(story())


def test_a_preview_shows_the_countdown_and_its_preview_frame_is_the_design(night: Any) -> None:
    async def story() -> None:
        house = night("20:00")
        app = house.countdown()
        await house.until(at("20:01:30"))
        house.command("preview_automation", automation_id=COUNTDOWN)
        await house.settle()
        assert house.writes[-1][0] == at("20:01:30") and house.board.endswith("3 HOURS 59 MINUTES")
        assert app.get_preview_frame() == scenes.countdown(4 * 3600)
        house.command("deactivate_automation", automation_id=COUNTDOWN)
        house.command("preview_automation", automation_id=COUNTDOWN)
        await house.settle()
        frame = house.app._queue._displayed
        assert frame.source == COUNTDOWN and frame.holds_until is None and frame.ttl_s == 30

    asyncio.run(story())
