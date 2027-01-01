"""The New Year countdown when AppDaemon starts anew and ``/media`` answers late (OP1518 and OP1636).

The countdown needs no file. The controller needs its settings and the library its frames, so they wait: the countdown
starts at once, and what it says to a controller that waits is kept. The clock of ``Night`` is the only one here.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any, Callable
from unittest.mock import MagicMock

import pytest
from test_vestaboard_controller_app import _make_app
from test_vestaboard_new_year_countdown import (
    COUNTDOWN, END, MIDNIGHT, Night, _nothing, at, countdown_writes, hms, true_when_settled, words,
)

from test_vestaboard_new_year_show import MOVES, Show

from providers.vestaboard.character_encoding import text_to_grid
from vestaboard_apps._shared.config_store import AutomationConfigStore
from vestaboard_apps.automations.new_year_countdown import show
from vestaboard_apps.automations.new_year_countdown.evening import MIN_GAP_S, Evening
from vestaboard_apps.vestaboard_configuration.vestaboard_configuration_app import VestaboardConfigurationApp


class LateNight(Night):
    """``Night``, in which the files of the controller and of the library come when the test says so."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, store: str, start: float) -> None:
        super().__init__(monkeypatch, store, start)
        monkeypatch.setattr("providers.late_start.time", MagicMock(monotonic=lambda: self.now))

    @staticmethod
    async def settle() -> None:
        for _ in range(60):
            await asyncio.sleep(0)

    async def _by_way_of_home_assistant(self, event: str, data: dict) -> None:
        """An event of the controller takes longer to an app than a write of the controller needs to begin."""
        for _ in range(10):
            await asyncio.sleep(0)
        self.dispatch(event, data)

    @staticmethod
    def _gate(app: Any) -> asyncio.Event:
        """The files of *app* are read once this is set. The first try has not begun yet."""
        answers = asyncio.Event()

        async def run(read: Callable[[], Any]) -> Any:
            await answers.wait()
            return read()

        app._late._files = SimpleNamespace(run=run)
        return answers

    def controller_waits(self, alone: bool = False) -> asyncio.Event:
        """A new controller that waits for its settings. *alone*: every other app runs on."""
        if not alone:
            self.timers, self.listeners, self.apps = [], [], {}
        self.app = app = _make_app({"automation_config_path": self.store})
        app.log = lambda text, level="INFO": self.lines.append((level, text))
        app.create_task = asyncio.ensure_future
        app.run_in = lambda callback, _seconds, **kwargs: callback(kwargs)
        app.fire_event = lambda event, **data: asyncio.ensure_future(self._by_way_of_home_assistant(event, data))
        app.listen_event = lambda callback, _event: setattr(app, "_on_command", callback)  # whoever sends reaches it so
        app.set_state = lambda _entity, state, attributes: self.told.append(attributes)
        app._read_board_state = app._provision_entities = _nothing
        app.initialize()
        app._board_io.is_sleeping = self.asleep
        return self._gate(app)

    def library_waits(self, path: str) -> tuple[VestaboardConfigurationApp, asyncio.Event]:
        app = self.add(VestaboardConfigurationApp, "vestaboard_configuration", frame_library_path=path)
        app.get_state = app.listen_state = app.set_state = lambda *_, **__: None
        app.initialize()
        return app, self._gate(app)


@pytest.fixture
def night(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> Any:
    def make(start: str) -> LateNight:
        house = LateNight(monkeypatch, str(tmp_path / "automation-config.yaml"), at(start))
        house.app._read_board_state = _nothing
        return house
    return make


def all_true_and_apart(house: Night, start: float) -> list[tuple[float, str]]:
    """What the countdown wrote since *start*: each settles true, and no two are nearer than the board allows.

    The same cells twice in one moment count once: whichever of the two the board drops, it shows the same."""
    writes: list[tuple[float, str]] = []
    before: Any = None
    for moment, cells in house.writes:
        text = words(cells)
        if start <= moment < END and (moment, cells) != before and ("COUNTDOWN" in text or "HAPPY" in text):
            writes.append((moment, text))
        before = moment, cells
    for moment, text in writes:
        if "COUNTDOWN" in text:
            assert true_when_settled(text, moment, late=2), (hms(moment), text)
        else:
            assert moment >= MIDNIGHT - 5, (hms(moment), text)
    moments = [moment for moment, _ in writes]
    assert not moments or min([b - a for a, b in zip(moments, moments[1:])], default=MIN_GAP_S) >= MIN_GAP_S
    return writes


@pytest.mark.parametrize("starts, answers, first", [
    ("17:32", "17:40:20", "6 HOURS 20 MINUTES"),
    ("23:20", "23:55:40", "4:15 TO GO"),
    ("23:55", "23:59:20", "35 SECONDS"),
    ("23:55", "00:00:05", "HAPPY NEW YEAR"),
    ("23:00", "00:10", "HAPPY NEW YEAR"),
])
def test_the_countdown_takes_the_board_as_soon_as_the_controller_has_its_settings(
        night: Any, starts: str, answers: str, first: str) -> None:
    async def story() -> None:
        house = night("16:00")
        house.countdown()
        house.clock()
        await house.until(at(starts))
        files = house.controller_waits()
        house.clock()
        house.countdown()
        await house.until(at(answers))
        assert not house.written(at(starts) + 1), "nothing goes to the board without the settings"
        files.set()
        await house.settle()
        assert house.writes[-1][0] == at(answers) and first in house.board
        assert house.displayed_source() == COUNTDOWN and house.app._queue.holds(COUNTDOWN, house.now)
        assert len(house.timers_of(COUNTDOWN)) == 1, "its settings came twice"
        house._timer(at(answers) + 60, lambda _: house.command(
            "push_automation_frame", automation_id="art_from_library", characters=json.dumps(text_to_grid("A TREE")),
            ttl_s=60, override_ttl=True), {})
        await house.until(at("00:40"))
        assert all_true_and_apart(house, at(answers))
        assert all("COUNTDOWN" in text or "HAPPY" in text for _, text in house.written(at(answers) + 1, END))
        assert "12:30 AM" in house.written(END)[0][1] and not house.timers_of(COUNTDOWN)

    asyncio.run(story())


def test_a_controller_that_gets_its_settings_after_the_end_shows_nothing_of_the_countdown(night: Any) -> None:
    async def story() -> None:
        house = night("22:00")
        house.countdown()
        await house.until(at("22:59:30"))
        files = house.controller_waits(alone=True)
        await house.until(at("00:31"))
        house.clock()
        files.set()
        await house.until(at("00:40"))
        assert not countdown_writes(house, at("22:59:30")) and "12:" in house.board
        assert not house.timers_of(COUNTDOWN) and not house.app._queue.holds(COUNTDOWN, house.now)

    asyncio.run(story())


@pytest.mark.parametrize("answers", [
    "21:06:40", "23:56:35", "23:58:40", "23:59:14", "23:59:20", "23:59:50", "00:00:01", "00:00:08", "00:00:30", "00:05:40"])
def test_a_step_that_a_waiting_controller_kept_is_not_shown_when_it_is_no_longer_true(night: Any, answers: str) -> None:
    """The countdown ran on, and its last step is up to two minutes old."""
    async def story() -> None:
        house = night("21:00")
        house.countdown()
        begins = at(answers) - 200
        await house.until(begins)
        files = house.controller_waits(alone=True)
        await house.until(at(answers))
        assert not house.written(begins + 1)
        files.set()
        await house.until(at(answers) + 60)
        writes = all_true_and_apart(house, at(answers))
        assert writes and writes[0][0] <= at(answers) + 17, "the present comes by itself"
        if answers < "12" or answers >= "23:59:43":
            assert any(text.startswith("HAPPY NEW YEAR") for _, text in writes)
        assert house.displayed_source() == COUNTDOWN and len(house.timers_of(COUNTDOWN)) == 1

    asyncio.run(story())


def test_switched_off_while_the_controller_waits_it_stays_off(night: Any) -> None:
    async def story() -> None:
        house = night("20:00")
        house.countdown()
        await house.until(at("20:01:30"))
        files = house.controller_waits()
        house.clock()
        house.countdown()
        house.command("deactivate_automation", automation_id=COUNTDOWN)
        await house.until(at("20:10:30"))
        files.set()
        await house.until(at("20:30"))
        assert "PM" in house.board and not house.timers_of(COUNTDOWN)
        assert not countdown_writes(house, at("20:10:31")) and not house.app._queue.holds(COUNTDOWN, house.now)
        assert AutomationConfigStore(house.store).load()[COUNTDOWN]["enabled"] is False

    asyncio.run(story())


@pytest.mark.parametrize("asked, answers, shown", [
    ("22:01:10", "22:02:20", True),  # a person may still interrupt
    ("22:01:10", "22:03:20", False),  # older than two minutes: nobody waits for it any more
    ("23:49:30", "23:50:30", False),  # nobody takes the board from ten minutes to midnight on
    ("23:58:00", "23:59:05", False),
])
def test_a_library_that_starts_late_does_not_take_the_board_from_the_countdown(
        night: Any, tmp_path: Any, asked: str, answers: str, shown: bool) -> None:
    async def story() -> None:
        path = tmp_path / "frame-library.json"
        saved = json.dumps([{"frame_id": "f1", "characters": text_to_grid("SAVED"), "creator": "x", "created_at": 1.0,
                             "rating": 3, "name": "Saved", "category": "message"}])
        path.write_text(saved, encoding="utf-8")
        house = night("22:00")
        house.clock()
        house.countdown()
        library, files = house.library_waits(str(path))
        await house.until(at(asked))
        house.dispatch(library.COMMAND_EVENT, {
            "command": "push_library_frame", "payload": json.dumps({"frame_id": "f1", "ttl_minutes": 3, "own_time": True})})
        await house.until(at(answers))
        assert "SAVED" not in str(house.written()) and house.displayed_source() == COUNTDOWN
        files.set()
        await house.until(house.now)
        await house.settle()
        assert [frame.name for frame in library._frame_library.list_frames()] == ["Saved"]
        assert (house.board == "SAVED") is shown
        assert house.app._queue.holds(COUNTDOWN, house.now) and len(house.timers_of(COUNTDOWN)) == 1
        await house.until(at("00:40"))
        texts = [text for _, text in house.written() if text == "SAVED"]
        assert len(texts) == shown, "it is not shown after the countdown either"
        by_time = {hms(moment): text for moment, text in house.written()}
        assert by_time["23:59:43"].endswith("10 SECONDS") and by_time["00:00:00"] == by_time["00:00:17"] == "HAPPY NEW YEAR"
        assert path.read_text(encoding="utf-8") == saved

    asyncio.run(story())


class LateShow(LateNight, Show):
    """``LateNight`` with what moves, as in production."""

    def controller_waits(self, alone: bool = False) -> asyncio.Event:
        answers = super().controller_waits(alone)

        async def nap(seconds: float) -> None:
            done = asyncio.get_running_loop().create_future()
            self._timer(self.now + seconds, lambda _: done.done() or done.set_result(None), {})
            await done
        self.app._nap = nap
        return answers


async def _evening(house: LateShow, answers: str = "", alone: bool = False) -> LateShow:
    """The evening until a minute after midnight. With *answers* the controller waited 100 seconds until then."""
    house.app._read_board_state = _nothing
    house.countdown(**MOVES)
    if answers:
        await house.until(at(answers) - 100)
        files = house.controller_waits(alone)
        if not alone:
            house.countdown(**MOVES)
        await house.until(at(answers))
        assert not house.grids(at(answers) - 99, END)
        files.set()
    await house.until(MIDNIGHT + 60)
    assert house.displayed_source() == COUNTDOWN and len(house.timers_of(COUNTDOWN)) == 1
    return house


def _shown(house: LateShow, moment: float) -> Any:
    return [grid for written, grid in house.writes if written <= moment + 0.1][-1]


@pytest.mark.parametrize("alone", [False, True])
@pytest.mark.parametrize("answers, same_after_s", [
    ("23:39:00", 60), ("23:40:25", 60), ("23:57:20", 40), ("23:58:50", 40), ("23:59:03", 40), ("23:59:20", 40), ("23:59:31", 40),
    ("23:59:44", 40)])
def test_what_moves_goes_on_where_it_is_when_the_settings_come_late(
        monkeypatch: pytest.MonkeyPatch, tmp_path: Any, answers: str, same_after_s: int, alone: bool) -> None:
    """No picture of the evening comes before or after its time, and soon the board is as on an undisturbed evening.

    Known and left out: settings that come in the last 12 seconds, when the sweep is over or late. Then the year is
    whole only some seconds after midnight, as after any start at that moment."""
    async def story() -> None:
        right = await _evening(LateShow(monkeypatch, str(tmp_path / "right.yaml"), at("23:30")))
        pictures = right.grids(at("23:40"), at("23:50"))
        assert len(pictures) > 10 and len({str(grid) for _, grid in pictures}) > 10, "nothing moves, so nothing is tested"
        late = await _evening(LateShow(monkeypatch, str(tmp_path / "late.yaml"), at("23:30")), answers, alone)
        ready = show.roll_film(show.READY, 2027).grid
        for moment, grid in late.grids(at(answers), MIDNIGHT + 60):
            # The line of the last ten may come a little early: better than not at all.
            in_time = grid in (_shown(right, moment), _shown(right, moment + MIN_GAP_S) if grid == ready else None)
            assert in_time or grid not in [other for _, other in right.writes], hms(moment)
        assert not [hms(second) for second in range(int(at(answers)) + same_after_s, int(MIDNIGHT) + 60)
                    if _shown(late, second) != _shown(right, second)]
        assert _shown(late, MIDNIGHT) == show.roll_film(show.SWEEP, 2027).grid, "the year is there at midnight"
        assert _shown(late, MIDNIGHT + 5) == show.midnight(2027)

    asyncio.run(story())


def test_a_start_in_the_last_sweep_has_as_much_of_the_year_as_is_due_and_stands_still() -> None:
    plan = Evening(at("23:00"), MIDNIGHT, END, 2027, **MOVES)
    begins = next(step.write_at for step in plan.steps if step.kind == "roll" and step.number == show.SWEEP)
    push = plan.present(begins + 3.2, MIDNIGHT)
    year, before = show.roll_film(show.SWEEP, 2027).grid, show.roll_film(show.READY, 2027).grid
    assert push.look is None and push.grid == [new[:7] + old[7:] for new, old in zip(year, before)]  # two columns a second
    assert push.grid not in (year, before)


@pytest.mark.parametrize("alone", [False, True])
def test_the_firework_changes_every_minute_after_a_late_start_too(
        monkeypatch: pytest.MonkeyPatch, tmp_path: Any, alone: bool) -> None:
    """The reel of the kept step plays when the reel of the present comes, and must not keep it from starting."""
    async def story() -> None:
        house = await _evening(LateShow(monkeypatch, str(tmp_path / "late.yaml"), at("22:30")), "22:41:10", alone)
        pictures = house.grids(at("22:41:10"), at("22:44:54"))
        assert len({str(grid) for _, grid in pictures}) >= 4, [hms(moment) for moment, _ in pictures]
        assert max(b - a for (a, _), (b, _) in zip(pictures, pictures[1:])) <= 61

    asyncio.run(story())
