"""What hangs on the board is true: also when it comes back after an interruption, at the end of its time and after a
night. The real controller with the real clock, weather and calendar. Board, time, weather and events are made up."""

from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from test_vestaboard_write_again import START, TICK, Wall

from providers.vestaboard.character_encoding import decode_grid, text_to_grid
from vestaboard_apps.automations.calendar_clock import calendar_clock_app
from vestaboard_apps.automations.calendar_summary import calendar_summary_app
from vestaboard_apps.automations.weather_schedule.weather_schedule_app import WeatherScheduleApp

MINUTE = 60


class Moment(datetime):
    """``datetime`` with the clock of the wall."""

    @classmethod
    def now(cls, tz=None):
        return datetime.fromtimestamp(time.time(), tz)


class House(Wall):
    """The wall, with automations whose timers run on its clock."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        super().__init__(monkeypatch)
        for module in (calendar_clock_app, calendar_summary_app):
            monkeypatch.setattr(module, "datetime", Moment)
        # The controller writes what an automation sent with ``run_in(..., 0)``.
        self.app.run_in = lambda callback, _seconds, **kwargs: callback(kwargs)
        self.timers: list[tuple[float, Any]] = []
        #: The minute of every write, and what it brought.
        self.writes: list[tuple[int, str]] = []

    def automation(self, cls: type, name: str, **args: Any) -> Any:
        app = cls.__new__(cls)
        app.name, app.args = name, {"enabled": True, **args}
        app.log = lambda *_, **__: None
        app.create_task = asyncio.ensure_future
        app.fire_event = lambda event, **data: self.app._on_command(event, data, {})
        app.run_in = lambda callback, seconds, **_: self.timers.append((self.now + seconds, callback)) or self.timers[-1]
        app.cancel_timer = lambda timer: timer in self.timers and self.timers.remove(timer)
        # In a coroutine on AppDaemon's main thread this is a task and never the value.
        app.get_state = lambda *_, attribute=None: asyncio.ensure_future(asyncio.sleep(0, {"sleeping": self.sleeps}.get(attribute)))
        return app

    async def write_frame(self, characters: list[list[int]]) -> bool:
        worked = await super().write_frame(characters)
        self.writes.append((self.minute, self.shown))
        return worked

    @property
    def minute(self) -> int:
        return round(self.now - START) // MINUTE

    async def minutes(self, count: int) -> None:
        for _ in range(count * MINUTE // TICK):
            await self.wait(TICK)
            for timer in [timer for timer in self.timers if timer[0] <= self.now]:
                if timer in self.timers:  # the one before may have cancelled it
                    self.timers.remove(timer)
                    timer[1]({})
                    await self.settle()

    def item(self, text: str, source: str, minutes: int = 30, **more: Any) -> None:
        """A picture or a message of an automation, each a new one."""
        self.app._handle_push_automation_frame_event({
            "automation_id": source, "characters": json.dumps(text_to_grid(text)), "ttl_s": minutes * MINUTE, "should_expire": True, **more})


@pytest.fixture
def house(monkeypatch: pytest.MonkeyPatch) -> House:
    return House(monkeypatch)


def clock_on(house: House) -> None:
    """The clock with its settings of today: it holds an hour and is drawn every five minutes."""
    clock = house.automation(calendar_clock_app.CalendarClockApp, "calendar_clock", ttl_minutes=60)

    def every_five(kwargs: dict) -> None:
        clock._on_tick(kwargs)
        clock.run_in(every_five, 5 * MINUTE)

    every_five({})


def weather_on(house: House, minutes: int = 120) -> Any:
    weather = house.automation(WeatherScheduleApp, "weather_schedule", ttl_minutes=minutes, force_push=True)

    async def report(**_: Any) -> list[list[int]]:
        return text_to_grid(f"WEATHER {house.minute}")

    weather.generate_frame = report
    weather._on_daily_fire({})
    return weather


def calendar_on(house: House, *events: tuple[str, int], all_day: tuple[str, ...] = (), **args: Any) -> Any:
    """A calendar with events in so many minutes from now."""
    calendar = house.automation(calendar_summary_app.CalendarSummaryApp, "calendar_summary_family", calendar_entity="calendar.x",
                                ttl_minutes=30, cooldown_min_minutes=600, cooldown_max_minutes=600, **args)
    calendar.register_with_controller = lambda: None
    calendar.initialize()
    starts = [(name, datetime.fromtimestamp(house.now, timezone.utc) + timedelta(minutes=minutes)) for name, minutes in events]

    async def upcoming(_entity: str, now: datetime, _hours: float) -> list[dict]:
        return [{"summary": name, "start_time_str": start.isoformat(), "seconds_until": int((start - now).total_seconds()),
                 "is_all_day": name in all_day} for name, start in starts]

    calendar._fetch_upcoming_events = upcoming
    return calendar


def test_the_clock_that_comes_back_shows_the_time_it_is(house: House) -> None:
    async def story() -> None:
        clock_on(house)
        await house.minutes(10)
        await house.push("DINNER AT SIX", ttl_minutes=30)
        await house.minutes(20)
        assert house.shown == "DINNER AT SIX"
        await house.minutes(15)
        assert "DINNER" not in house.shown
        at, shown = next(write for write in house.writes if write[0] >= 40)
        assert at == 40
        right = {Moment.fromtimestamp(START + minute * MINUTE).strftime("%I:%M %p") for minute in range(at - 5, at + 1)}
        assert any(text in shown for text in right), shown
        # Its hour goes on where it was: 10 minutes were over, 50 are left, and its updates do not make them more.
        house.item("A TREE", "art_from_library")
        await house.minutes(89 - house.minute)
        assert "A TREE" not in house.shown
        await house.minutes(2)
        assert house.shown == "A TREE"

    asyncio.run(story())


def test_a_countdown_that_comes_back_is_right(house: House) -> None:
    async def story() -> None:
        await calendar_on(house, ("Ballet", 4 * 60 + 15))._run_cycle()
        await house.settle()
        assert "BALLET" in house.shown and "4 HRS" in house.shown
        house.item("A TREE", "art_from_library")  # somebody else waits as well
        await house.minutes(5)
        await house.push("DINNER AT SIX", ttl_minutes=60)
        await house.minutes(61)
        assert "BALLET" in house.shown and "3 HRS" in house.shown
        assert not [shown for at, shown in house.writes if at > 5 and "4 HRS" in shown]

    asyncio.run(story())


def test_a_reminder_still_interrupts_and_what_it_covered_comes_back(house: House) -> None:
    async def story() -> None:
        calendar = calendar_on(house, ("Ballet", 60), reminder_threshold_minutes=30, force_push_at_reminder=True)
        await calendar._run_cycle()
        await house.minutes(5)
        await house.push("MOVIE NIGHT", ttl_minutes=60)
        await house.minutes(26)
        assert house.shown == "MOVIE NIGHT"
        await calendar._run_cycle()
        await house.minutes(1)
        assert "BALLET" in house.shown and "29 MIN" in house.shown
        await house.minutes(32)
        # The calendar's own card was interrupted before the message was and comes first. It does not say "1 HR" any more.
        assert "NOW" in house.shown
        await house.minutes(30)
        assert house.shown == "MOVIE NIGHT"

    asyncio.run(story())


def test_an_event_that_has_begun_is_true_and_ends(house: House) -> None:
    async def story() -> None:
        calendar = calendar_on(house, ("Ballet", 3 * 60))
        await calendar._run_cycle()
        await house.minutes(5)
        await house.push("DINNER AT SIX", ttl_minutes=170)  # until 175: the countdown is renewed many times meanwhile
        house.item("A TREE", "art_from_library", minutes=300)
        await house.minutes(171)
        assert "BALLET" in house.shown and "MIN" in house.shown
        await house.push("SHOES ON", ttl_minutes=20)  # until 196
        await house.minutes(5)
        await calendar._run_cycle()  # it has begun, and nothing else is ahead
        await house.minutes(16)
        assert "15 MIN AGO" in house.shown
        # The end is the start and the time of a card, 210. No update moves it.
        await house.minutes(14)
        assert house.shown == "A TREE"
        await house.minutes(200)
        assert not [shown for at, shown in house.writes if at > 210 and "BALLET" in shown]

    asyncio.run(story())


def test_a_birthday_says_today_in_the_morning(house: House) -> None:
    async def story() -> None:
        calendar = calendar_on(house, ("Birthday", 20), all_day=("Birthday",))
        await calendar._run_cycle()
        await house.minutes(10)
        house.sleeps = True
        for _ in range(7 * 12):
            await calendar._run_cycle()
            await house.minutes(5)
        house.sleeps = False
        await house.minutes(5)
        assert "BIRTHDAY" in house.shown and house.shown.endswith("TODAY")

    asyncio.run(story())


def test_an_event_that_has_begun_does_not_come_again(house: House) -> None:
    async def story() -> None:
        calendar = calendar_on(house, ("Ballet", 40), reminder_threshold_minutes=5)
        await calendar._run_cycle()
        await house.minutes(41)
        assert "NOW" in house.shown
        await calendar._run_cycle()
        # The card is up from 30 to 60. The updates from then on bring no new one.
        await house.minutes(100)
        ago = [(at, shown) for at, shown in house.writes if "AGO" in shown]
        assert ago[0][0] == 45 and "5 MIN AGO" in ago[0][1] and ago[-1][0] == 55
        assert calendar._countdown_handle is None  # and nothing goes on counting

    asyncio.run(story())


def test_more_events_are_not_announced_when_they_are_over(house: House) -> None:
    async def story() -> None:
        events = ("Ballet", 90), ("Piano", 100), ("Swimming", 110)
        await calendar_on(house, *events, rotation_floor_minutes=15)._run_cycle()
        await house.minutes(16)
        assert "+2 MORE" in house.shown
        await house.push("DINNER AT SIX", ttl_minutes=130)  # until 146, and the last event and 30 minutes are 140
        await house.minutes(200)
        assert not [shown for at, shown in house.writes if at > 16 and "MORE" in shown]

    asyncio.run(story())


def test_the_last_of_several_events_counts_on(house: House) -> None:
    async def story() -> None:
        # Three events in 30 minutes are ten minutes for each, shorter than the 15 minutes between two updates.
        events = ("Ballet", 200), ("Piano", 230), ("Swimming", 260)
        await calendar_on(house, *events, rotation_floor_minutes=5)._run_cycle()
        await house.minutes(21)
        assert "SWIMMING" in house.shown and "4 HRS" in house.shown
        await house.push("DINNER AT SIX", ttl_minutes=120)
        await house.minutes(121)
        assert "SWIMMING" in house.shown and "2 HRS" in house.shown

    asyncio.run(story())


def test_a_calendar_that_gives_no_answer_for_a_moment(house: House) -> None:
    async def story() -> None:
        calendar = calendar_on(house, ("Ballet", 400))
        calendar.args.update(cooldown_min_minutes=240, cooldown_max_minutes=240)
        upcoming = calendar._fetch_upcoming_events
        await calendar._run_cycle()
        await house.push("DINNER AT SIX", ttl_minutes=160)
        await house.minutes(60)

        async def nothing(*_: Any) -> list[dict]:
            return []

        calendar._fetch_upcoming_events = nothing
        await calendar._run_cycle()
        await house.minutes(101)
        assert "BALLET" in house.shown and "4 HRS" in house.shown
        await house.minutes(60)  # its time is over, and no update brings it up again
        assert not [shown for at, shown in house.writes if at > 191 and "BALLET" in shown]
        calendar._fetch_upcoming_events = upcoming
        await house.minutes(20)  # until 241, when its rest is over
        await calendar._run_cycle()
        await house.minutes(1)
        assert "BALLET" in house.shown and "3 HRS" in house.shown
        await house.minutes(90)  # and as before, the updates of a single event bring it up again: "1 HR" at 325
        assert [shown for at, shown in house.writes if at > 275 and "BALLET" in shown]

    asyncio.run(story())


#: How often each event went up in twelve hours and for how many minutes, in this same scene with the code of 1.33.1.
BEFORE = {False: {"BALLET": (6, 65), "PIANO": (6, 60), "SWIMMING": (6, 595)}, True: {"BALLET": (4, 44), "PIANO": (5, 44), "SWIMMING": (6, 92)}}


@pytest.mark.parametrize("clock", [False, True])
def test_each_of_three_events_hangs_as_often_as_before(house: House, clock: bool) -> None:
    async def story() -> None:
        if clock:
            clock_on(house)
        calendar = calendar_on(house, ("Ballet", 1001), ("Piano", 1106), ("Swimming", 1213),
                               rotation_floor_minutes=10, time_before_event_hours=24)
        calendar.args.update(cooldown_min_minutes=133, cooldown_max_minutes=133)
        # In the house no two of them act in the same second: here the clock at :00, the poll at :15, the rotation at :30.
        own = calendar.run_in
        calendar.run_in = lambda callback, seconds, **more: own(callback, seconds + TICK * (callback == calendar._on_rotation_timer), **more)

        def poll(_: dict) -> None:
            asyncio.ensure_future(calendar._run_cycle())
            own(poll, 5 * MINUTE)

        await house.wait(TICK)
        poll({})
        await house.settle()
        hangs: dict[str, tuple[int, int]] = {}
        last = ""
        for _ in range(12 * 60):
            await house.minutes(1)
            now = next((name for name in BEFORE[clock] if name in house.shown), "")
            if now:
                often, long = hangs.get(now, (0, 0))
                hangs[now] = often + (now != last), long + 1
            last = now
        assert hangs == BEFORE[clock]

    asyncio.run(story())


@pytest.mark.parametrize("seconds, text", [(0, "NOW"), (-299, "NOW"), (-300, "5 MIN AGO"), (-3600, "1 HR AGO"), (59, "1 MIN"), (3600, "1 HR")])
def test_the_words_of_a_countdown(seconds: int, text: str) -> None:
    assert calendar_summary_app._format_countdown(seconds) == text


@pytest.mark.parametrize("seconds, text", [(3600, "1 HR"), (0, "TODAY"), (-86399, "TODAY"), (-86400, "24 HRS AGO")])
def test_the_words_for_an_all_day_event(seconds: int, text: str) -> None:
    assert calendar_summary_app._format_countdown(seconds, all_day=True) == text


@pytest.mark.parametrize("seconds, wait", [(0, 60), (-60, 240), (-240, 60), (-299, 30), (-300, 300)])
def test_when_now_is_over(seconds: int, wait: int) -> None:
    assert calendar_summary_app._next_countdown_update_seconds(seconds) == wait


def test_the_weather_has_its_whole_time(house: House) -> None:
    async def story() -> None:
        weather_on(house, minutes=120)
        await house.minutes(1)
        house.item("A TREE", "art_from_library")
        await house.minutes(118)
        assert house.shown == "WEATHER 105"
        await house.minutes(2)
        assert house.shown == "A TREE"
        await house.minutes(60)
        assert not [shown for at, shown in house.writes if at > 121 and "WEATHER" in shown]

    asyncio.run(story())


def test_a_report_that_gets_no_update_does_not_come_back_after_its_window(house: House) -> None:
    async def story() -> None:
        weather = weather_on(house, minutes=60)
        await house.minutes(5)

        async def no_answer(**_: Any) -> None:
            raise OSError("no weather")

        weather.generate_frame = no_answer
        await house.push("DINNER AT SIX", ttl_minutes=90)
        await house.minutes(100)
        assert "WEATHER" not in house.shown

    asyncio.run(story())


@pytest.mark.parametrize("covered, back", [(30, True), (240, False)])
def test_a_weather_report_comes_back_fresh_or_not_at_all(house: House, covered: int, back: bool) -> None:
    async def story() -> None:
        weather_on(house, minutes=120)
        await house.minutes(20)
        await house.push("DINNER AT SIX", ttl_minutes=covered)
        await house.minutes(300)
        later = [(at, int(shown.split()[1])) for at, shown in house.writes if at > 20 and "WEATHER" in shown]
        assert bool(later) is back
        assert all(at - made <= 1 for at, made in later[1:]) and all(at - made <= 15 for at, made in later[:1])
        assert all(at <= 120 for at, _ in later)

    asyncio.run(story())


def test_show_now_does_not_take_the_end_from_an_interrupted_report(house: House) -> None:
    async def story() -> None:
        weather = weather_on(house, minutes=120)
        await house.minutes(20)
        await house.push("DINNER AT SIX", ttl_minutes=240)
        await house.minutes(90)
        await weather._handle_generate_request({"_preview_short_ttl": True}, preview_only=False)
        await house.minutes(1)
        assert [at for at, shown in house.writes if shown == "WEATHER 110"] == [110]
        await house.minutes(200)
        assert not [shown for at, shown in house.writes if at > 111 and "WEATHER" in shown]

    asyncio.run(story())


def test_show_now_of_a_calendar_leaves_the_interrupted_event_alone(house: House) -> None:
    async def story() -> None:
        calendar = calendar_on(house, ("Ballet", 25), ("Piano", 28), reminder_threshold_minutes=30)
        await calendar._run_cycle()
        await house.minutes(16)
        assert "PIANO" in house.shown
        await house.push("DINNER AT SIX", ttl_minutes=60)
        calendar._current_events = []  # so that the preview begins with the first event again
        await calendar._handle_generate_request({"_preview_short_ttl": True}, preview_only=False)
        await house.settle()
        assert "BALLET" in house.shown
        assert ["PIANO" in decode_grid(frame.characters) for frame in house.app._queue._fallback] == [True, False]

    asyncio.run(story())


def test_a_newer_picture_does_not_take_the_place_of_the_interrupted_one(house: House) -> None:
    async def story() -> None:
        house.item("A TREE", "art_generated_by_ai")
        await house.minutes(5)
        await house.push("DINNER AT SIX", ttl_minutes=30)
        house.item("A STAR", "art_generated_by_ai")
        await house.minutes(31)
        assert house.shown == "A TREE"
        await house.minutes(25)
        assert house.shown == "A STAR"

    asyncio.run(story())


def test_a_night_uses_nothing_up(house: House) -> None:
    async def story() -> None:
        house.item("FIRST", "art_from_library")
        await house.minutes(10)
        for source in ("art_generated_by_ai", "message_generated_by_ai", "messages_from_library"):
            house.item(source.upper().replace("_", " "), source)
        house.sleeps = True
        written = len(house.writes)
        await house.minutes(6 * 60)
        assert len(house.writes) == written
        house.sleeps = False
        await house.minutes(19)
        assert house.shown == "FIRST"  # with the 20 minutes that were left
        seen = []
        for _ in range(3):
            await house.minutes(30)
            seen.append(house.shown)
        assert seen == ["ART GENERATED BY AI", "MESSAGE GENERATED BY AI", "MESSAGES FROM LIBRARY"]

    asyncio.run(story())


def test_a_message_sent_at_night_has_its_whole_time_in_the_morning(house: House) -> None:
    async def story() -> None:
        house.item("FIRST", "art_from_library", minutes=60)
        house.sleeps = True
        await house.minutes(10)
        await house.push("GOOD MORNING", ttl_minutes=30)
        await house.minutes(5 * 60)
        assert "GOOD MORNING" not in house.shown
        house.sleeps = False
        await house.minutes(29)
        assert house.shown == "GOOD MORNING"
        await house.minutes(2)
        assert house.shown == "FIRST"

    asyncio.run(story())


def test_the_times_that_are_told_count_from_the_morning(house: House) -> None:
    async def story() -> None:
        house.item("FIRST", "art_from_library")
        house.item("SECOND", "messages_from_library")
        house.sleeps = True
        house.app._board_io.sleeps_for_s = lambda: 3600 if house.sleeps else 0
        await house.minutes(1)
        told = house.told[-1]
        assert told["displayed_ttl_remaining_s"] == pytest.approx(3600 + 1800, abs=TICK)
        assert told["queue_sequence"][0]["est_display_in_s"] == pytest.approx(3600 + 1800, abs=TICK)
        house.sleeps = False
        await house.minutes(1)
        assert house.told[-1]["displayed_ttl_remaining_s"] == pytest.approx(1800, abs=MINUTE)

    asyncio.run(story())


@pytest.mark.parametrize("now, seconds", [("03:00:00", 3 * 3600 + 45 * 60), ("23:30:00", 7 * 3600 + 15 * 60), ("12:00:00", 0)])
def test_how_long_the_board_still_sleeps(monkeypatch: pytest.MonkeyPatch, now: str, seconds: int) -> None:
    from vestaboard_apps.vestaboard_controller import board_io

    class Then(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.fromisoformat("2026-01-05T" + now)

    monkeypatch.setattr(board_io, "dt", Then)
    sleeps = board_io.BoardIO(sleep_enabled=True, sleep_start="23:00:00", sleep_end="06:45:00", log_fn=lambda *_, **__: None)
    assert sleeps.sleeps_for_s() == seconds


def test_no_title_is_paid_for_while_the_board_sleeps(house: House) -> None:
    long = "Replace the filter of the big fish tank (every 14 weeks)"
    asked = []

    class Provider:
        def generate_from_text(self, **request: Any) -> dict:
            asked.append(request)
            return {"summary": "Fish tank filter"}

    async def story() -> None:
        calendar = calendar_on(house, (long, 5 * 60 + 50))
        calendar._ai_provider = Provider()
        house.sleeps = True
        await calendar._run_cycle()
        await house.minutes(60)
        assert not asked
        house.sleeps = False
        await calendar._run_cycle()
        await house.minutes(60)
        assert len(asked) == 1 and "FISH TANK FILTER" in house.shown

    asyncio.run(story())
