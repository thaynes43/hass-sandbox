"""What moves in the New Year countdown: reels on the real controller, the fireworks, and the last minute that is swept away.

The house of ``test_vestaboard_new_year_countdown`` with ``show`` and ``roll`` on, as in production.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any, Optional

import pytest
from test_vestaboard_new_year_countdown import (
    ARGS, COUNTDOWN, END, LEAD, MIDNIGHT, Night, _nothing, at, hms, words,
)

from providers.vestaboard.character_encoding import CHAR_TO_CODE, COLOR_CODES
from vestaboard_apps._shared.reel import MAX_SHOTS, Shot, clean_look, pack, unpack
from vestaboard_apps.automations.new_year_countdown import show
from vestaboard_apps.automations.new_year_countdown.evening import MIDNIGHT_GAP_S, MIN_GAP_S, Evening
from vestaboard_apps.automations.new_year_countdown.new_year_countdown_app import NewYearCountdownApp

COLORS = {code for name, code in COLOR_CODES.items() if name != "black"}
MOVES = {"show": True, "roll": True}
ROLL_LEAD = 2.5


class Show(Night):
    """The house, with a board that knows looks, and the naps of a reel on the clock of the test."""

    def __init__(self, *args: Any) -> None:
        self.looks: list[tuple[float, Optional[dict]]] = []
        self.hangs = False
        super().__init__(*args)

    def _wire(self, app: Any) -> None:
        super()._wire(app)

        async def nap(seconds: float) -> None:
            done = asyncio.get_running_loop().create_future()
            self._timer(self.now + seconds, lambda _: done.done() or done.set_result(None), {})
            await done
        app._nap = nap

    async def write_frame(self, characters: list[list[int]], look: Optional[dict] = None) -> bool:
        if self.hangs:
            raise asyncio.TimeoutError()
        self.looks.append((self.now, look))
        return await super().write_frame([list(row) for row in characters])

    def countdown(self, **args: Any) -> NewYearCountdownApp:
        return super().countdown(**{**MOVES, **args})

    def grids(self, start: float, end: float) -> list[tuple[float, list[list[int]]]]:
        return [(moment, grid) for moment, grid in self.writes if start <= moment < end]


@pytest.fixture
def night(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> Any:
    def make(start: str) -> Show:
        house = Show(monkeypatch, str(tmp_path / "automation-config.yaml"), at(start))
        house.app._read_board_state = _nothing
        return house
    return make


def evening(**more: Any) -> Evening:
    return Evening(at("06:45"), MIDNIGHT, END, 2027, LEAD, **{**MOVES, **more})


def full(grid: list[list[int]]) -> bool:
    return all(code in COLORS for row in grid for code in row)


# ---------------------------------------------------------------------------
# Reels
# ---------------------------------------------------------------------------


def test_a_reel_travels_as_what_changes_and_a_bad_one_is_refused() -> None:
    film = evening()._film(next(s for s in evening().steps if s.kind == "count" and s.number == 7200))
    packed = json.loads(json.dumps(pack(film.grid, list(film.reel))))
    back = unpack(film.grid, packed)
    assert [shot.grid for shot in back] == [shot.grid for shot in film.reel]
    assert [shot.at for shot in back] == pytest.approx([shot.at for shot in film.reel], abs=0.001)
    assert len(json.dumps(packed)) < 12_000
    grid = [[0] * 22 for _ in range(6)]
    for bad in ([[1, [[132, 1]], None]], [[1, [[0, 99]], None]], [[2, [], None], [1, [], None]], [[1, []]], 7,
                [[n, [], None] for n in range(MAX_SHOTS + 1)]):
        with pytest.raises((ValueError, TypeError)):
            unpack(grid, bad)
    assert clean_look({"strategy": "row", "step_size": 2, "x": 1}) == {"strategy": "row", "step_size": 2}
    assert clean_look({"strategy": "row", "step_size": "x"}) == {"strategy": "row"}
    assert clean_look({"strategy": "spin"}) is None and clean_look("row") is None and clean_look(None) is None


def test_a_bad_reel_does_not_cost_the_frame(night: Any) -> None:
    async def story() -> None:
        house = night("15:00")
        house.item("A TREE", "art_from_library", reel=[[1, "x", None]])
        await house.settle()
        assert house.board == "A TREE" and any("reel" in text for level, text in house.lines if level == "WARNING")

    asyncio.run(story())


# ---------------------------------------------------------------------------
# The pictures
# ---------------------------------------------------------------------------


def test_every_picture_of_the_evening_is_on_the_wheel_and_the_words_are_whole() -> None:
    allowed = {0, *CHAR_TO_CODE.values(), *COLORS}
    pictures = 0
    for step in evening().steps:
        film = evening()._film(step)
        assert step.write_at < min([shot.at for shot in film.reel], default=step.until)
        assert max([shot.at for shot in film.reel], default=0) < step.until
        # The board shows one picture in 15 seconds: no two are nearer, in a film or between two steps.
        times = [step.write_at, *(shot.at for shot in film.reel), step.until]
        assert min(b - a for a, b in zip(times, times[1:])) >= MIN_GAP_S, step
        for grid in (film.grid, *(shot.grid for shot in film.reel)):
            pictures += 1
            assert len(grid) == 6 and all(len(row) == 22 for row in grid) and {c for row in grid for c in row} <= allowed
            if step.kind == "count" and not full(grid):
                assert words(grid).startswith("COUNTDOWN TO NEW YEAR"), words(grid)
            if step.kind in ("cheers", "afterglow"):
                assert "HAPPY" in words(grid) and "NEW YEAR" in words(grid)
    assert pictures > 1000


def test_the_firework_changes_every_minute_and_the_board_turns_to_color_every_five() -> None:
    plan = evening()
    for step in plan.steps:
        if step.kind != "count" or step.number <= 300:
            continue
        film = plan._film(step)
        if step.number % 300 == 0:
            assert full(film.grid) and film.reel[0].at == step.write_at + show.WIPE_S
            scenes = [shot.grid for shot in film.reel]
            assert len({str(grid) for grid in scenes}) == len(scenes)
            assert len({words(grid) for grid in scenes}) == 1  # the time stands still while the firework changes
        assert film.look is not None
    hour = [show.countdown(60 * m) for m in range(300, 240, -1)]
    assert all(a != b for a, b in zip(hour, hour[1:]))
    assert len({str([[c for c in row if c in COLORS] for row in show.countdown(3600, art)]) for art in range(88)}) >= 60


# ---------------------------------------------------------------------------
# The last minute
# ---------------------------------------------------------------------------


def board_at(left: float, lead: float = ROLL_LEAD) -> list[list[int]]:
    """The board as it turns: the last picture takes a column every half second, *lead* after the write."""
    plan = evening(roll_lead_s=lead)
    grid: list[list[int]] = []
    for step in plan.steps:
        since = MIDNIGHT - left - lead - step.write_at
        if step.kind != "roll" or since < 0:
            continue
        film = plan._film(step)
        over = int(2 * since) + 1 if film.look else 22
        grid = [new[:over] + old[over:] for new, old in zip(film.grid, grid or film.grid)]
    return grid


@pytest.mark.parametrize("lead", [0, 2.5, 4, 5])
def test_the_first_number_of_the_line_is_the_time_that_is_left(lead: float) -> None:
    assert words(board_at(20, lead)) == "GET READY 10 9 8 7 6 5 4 3 2 1"
    for left in range(9, 0, -1):
        line = [str(n) for n in range(left, 0, -1)]
        assert words([board_at(left - 0.01, lead)[5]]).split() == line, left
        # Each number has its second; its own column turns in the last half of it.
        assert words([board_at(left - 0.99, lead)[5]]).split()[-len(line) + 1 or 99:] == line[1:], left
    assert board_at(-1.1, lead) == show._tall(2027, "YYYY")


def test_each_picture_of_the_last_minute_can_be_read_by_itself() -> None:
    pictures = [show.last_minute(part, 2027) for part in range(4)]
    assert [words(p) for p in pictures] == ["SECONDS", "SECONDS", "GET READY 10 9 8 7 6 5 4 3 2 1", ""]
    for grid, digits in zip(pictures, ("60", "45")):
        gold = ["".join("X" if c == COLOR_CODES["yellow"] else "." for c in row[7:16]) for row in grid[:5]]
        assert gold == [".".join(show.scenes._DIGITS[d][row] for d in digits) for row in range(5)]
    assert all(any(a[col] != b[col] for a, b in zip(pictures[3], pictures[2])) for col in range(22))
    assert all(p[5][21] == 0 for p in pictures)  # that place of the board has no flaps


def test_the_last_minute_keeps_the_pace_of_the_board() -> None:
    plan = evening()
    assert [(s.kind, s.number, s.write_at - MIDNIGHT) for s in plan.steps if -100 < s.write_at - MIDNIGHT < 30] == [
        ("count", 90, -95), ("roll", 0, -65), ("roll", 1, -50), ("roll", 2, -32), ("roll", 3, -12), ("midnight", 0, 3), ("cheers", 0, 20)]
    for lead in (0, 1, 2.5, 4, 5):
        writes = [s.write_at for s in evening(roll_lead_s=lead).steps]
        assert min(b - a for a, b in zip(writes, writes[1:])) >= MIN_GAP_S, lead
    assert words(show.midnight(2027)) == "HAPPY NEW YEAR" and show.midnight(2027)[:5] == show._tall(2027, "YYYY")[:5]


# ---------------------------------------------------------------------------
# On the real controller
# ---------------------------------------------------------------------------


def test_the_evening_with_everything_that_moves(night: Any) -> None:
    async def story() -> None:
        house = night("21:03")
        house.clock()
        await house.until(at("21:03:10"))
        app = house.countdown()
        await house.until(at("21:10:30"))
        shown = [(hms(m), "WIPE" if full(g) else words(g)[22:]) for m, g in house.grids(at("21:04:30"), at("21:10:30"))]
        assert shown == [
            ("21:04:55", "WIPE"), ("21:05:13", "2 HOURS 55 MINUTES"), *[(f"21:0{m}:55", "2 HOURS 55 MINUTES") for m in range(5, 9)],
            ("21:09:55", "WIPE"), ("21:10:13", "2 HOURS 50 MINUTES")]
        assert len({str(g) for _, g in house.grids(at("21:05"), at("21:09:30"))}) == 5
        assert all(look for moment, look in house.looks if moment > at("21:04:30"))
        house._timer(at("23:59:30"), lambda _: house.item("WEATHER NOW", "weather_schedule"), {})
        await house.until(at("01:05"))
        roll = house.grids(MIDNIGHT - 90, MIDNIGHT + 10)
        assert [round(m - MIDNIGHT, 3) for m, _ in roll] == [-65, -50, -32, -12, 3]
        assert [g for _, g in roll] == [*(show.last_minute(part, 2027) for part in range(4)), show.midnight(2027)]
        times = [m for m, _ in house.writes if m > at("21:04")]
        assert min(b - a for a, b in zip(times, times[1:])) >= MIN_GAP_S
        party = house.grids(MIDNIGHT + 10, MIDNIGHT + 290)
        assert party[0][0] == MIDNIGHT + 3 + MIDNIGHT_GAP_S and len(party) == 14
        assert all(a[1] != b[1] for a, b in zip(party, party[1:]))
        assert all("HAPPY" in words(g) for _, g in house.grids(MIDNIGHT + 1, END))
        assert not [text for _, text in house.written(at("21:03:10")) if "WEATHER" in text]
        after = house.written(END)
        assert after[0][0] <= END + 15 and "12:30 AM" in after[0][1] and "HAPPY" not in str(after)
        assert house.app._playing is None and not house.timers_of(COUNTDOWN)
        assert app._evening.steps

    asyncio.run(story())


def test_a_restart_in_the_last_minute_shows_the_picture_of_now(night: Any) -> None:
    async def story() -> None:
        house = night("23:58")
        house.countdown()
        await house.until(at("23:59:18"))
        house.restart()
        await house.until(at("23:59:20"))
        house.countdown()
        await house.until(at("00:00:05"))
        found = [(round(m - MIDNIGHT, 3), g) for m, g in house.grids(at("23:59:19"), MIDNIGHT + 5)]
        # 45 is over, and the line of the last ten must hang before it is wiped away.
        assert found == [(-40, show.last_minute(2, 2027)), (-12, show.last_minute(3, 2027)), (3, show.midnight(2027))]

    asyncio.run(story())


@pytest.mark.parametrize("late", [0.4, 1.9, 2.5, 4.5])
def test_a_late_timer_makes_the_last_picture_late_but_it_still_turns_slowly(late: float) -> None:
    plan = evening()
    last = plan.plan(MIDNIGHT - 95, None).push
    for step in [s for s in plan.steps if s.kind == "roll"]:
        push = plan.plan(step.write_at + late, last).push
        last = push or last
    assert push is not None and push.look["step_interval_ms"] == 500 and push.grid == show.last_minute(3, 2027)
    assert plan.plan(push.slot, push).wake == MIDNIGHT + 3


def test_a_start_just_before_the_last_picture_leaves_the_board_to_it() -> None:
    plan = evening()
    for left in (26, 20, 13):
        found = plan.plan(MIDNIGHT - left, None)
        assert found.push is None and found.wake == MIDNIGHT - 12, left


def test_a_bad_number_in_the_configuration_does_not_stop_the_others(night: Any) -> None:
    async def story() -> None:
        house = night("21:00")
        app = house.countdown(roll=False)
        for config in ({"roll_lead_s": "x"}, {"roll": True}):
            house.command("set_automation_config", automation_id=COUNTDOWN, config=config)
            await house.settle()
        assert app._evening.roll and app._evening.roll_lead_s == ROLL_LEAD

    asyncio.run(story())


def test_a_picture_that_is_lost_does_not_cost_the_next(night: Any) -> None:
    async def story() -> None:
        house = night("23:58")
        house.countdown()
        await house.until(at("23:59:05"))
        house.away = "Cannot connect to host"
        await house.until(at("23:59:20"))
        house.away = ""
        await house.until(at("00:00:05"))
        assert [round(m - MIDNIGHT, 3) for m, _ in house.grids(at("23:58:40"), MIDNIGHT + 5)] == [-65, -32, -12, 3]

    asyncio.run(story())


def test_a_person_interrupts_a_reel_and_it_goes_on_with_what_is_due(night: Any) -> None:
    async def story() -> None:
        house = night("21:03")
        house.countdown()
        await house.until(at("21:04:57"))
        assert full(house.writes[-1][1])
        await house.person("HELLO", ttl_minutes=1)
        await house.until(at("21:05:50"))
        assert house.board == "HELLO"  # the reel does not write over it
        await house.until(at("21:06:30"))
        assert house.board.endswith("2 HOURS 55 MINUTES") and house.app._playing
        count = len(house.writes)
        await house.until(at("21:07:30"))
        assert len(house.writes) == count + 1  # played once, not twice

    asyncio.run(story())


def test_switched_off_the_reel_stops_and_the_last_minute_can_go_back_to_the_quiet_one(night: Any) -> None:
    async def story() -> None:
        house = night("23:00")
        house.clock()
        app = house.countdown()
        await house.until(at("23:00:30"))
        house.command("set_automation_config", automation_id=COUNTDOWN, config={"roll": False})
        await house.settle()
        assert [s.number for s in app._evening.steps if s.kind == "count"][-4:] == [60, 45, 30, 10]
        house.command("set_automation_config", automation_id=COUNTDOWN, config={"roll": True, "roll_lead_s": 3})
        await house.until(at("23:59:30"))
        assert app._evening.roll_lead_s == 3 and app.args["enabled"]
        house.command("deactivate_automation", automation_id=COUNTDOWN)
        await house.until(at("00:01"))
        assert "HAPPY" not in str(house.written(at("23:59:31"))) and house.app._playing is None

    asyncio.run(story())


def test_a_rehearsal_rolls_with_the_wishes_of_the_request(night: Any) -> None:
    async def story() -> None:
        house = night("20:00")
        app = house.countdown()
        await house.until(at("20:00:30"))
        house.dispatch("vb_auto_generate", {"automation_id": COUNTDOWN, "generate_kwargs": {
            "rehearsal_s": 85, "roll_lead_s": 3, "show": "false"}})
        await house.until(house.now)
        assert app._rehearsal.roll and not app._rehearsal.show
        midnight = at("20:00:30") + 85
        await house.until(midnight + 75)
        assert [round(m - midnight, 3) for m, _ in house.grids(midnight - 70, midnight + 5)] == [-65, -50, -32, -12.5, 2.5]
        assert app._evening.roll_lead_s == ROLL_LEAD and app._rehearsal is None and "HOURS" in house.board

    asyncio.run(story())


@pytest.mark.parametrize("roll", [False, True])
def test_the_steps_keep_their_distance_with_everything_that_moves(roll: bool) -> None:
    plan = evening(roll=roll)
    writes = [step.write_at for step in plan.steps]
    assert min(b - a for a, b in zip(writes, writes[1:])) >= MIN_GAP_S
    index = next(i for i, step in enumerate(plan.steps) if step.must)
    assert writes[index] == MIDNIGHT + (3 if roll else 0) and writes[index] - writes[index - 1] >= (MIN_GAP_S if roll else MIDNIGHT_GAP_S)


def test_after_a_start_the_firework_changes_too_until_the_next_step() -> None:
    plan = evening()
    first = plan.plan(at("17:31"), None)
    again = plan.plan(at("17:31:17"), first.push)
    for push, start in ((first.push, at("17:31")), (again.push, at("17:31:17"))):
        assert [shot.at - start for shot in push.reel] == [60, 120, 180]
        assert {words(shot.grid) for shot in push.reel} == {words(push.grid)} and all(shot.grid != push.grid for shot in push.reel)
    assert not plan.plan(at("23:56:10"), None).push.reel


def test_at_any_second_a_start_shows_the_countdown() -> None:
    plan = evening()
    for second in range(int(at("22:50")), int(END), 7):
        push = plan.plan(second, None).push
        sweeps = [s.write_at for s in plan.steps if s.must or s.kind == "roll" and s.number == show.SWEEP]
        if any(0 < write - second < MIN_GAP_S for write in sweeps):
            assert push is None or push.look == show._SWEEP and second <= MIDNIGHT - 7, hms(second)
            continue
        assert push is not None and all(shot.at > second for shot in push.reel), hms(second)
        assert full(push.grid) or any(word in words(push.grid) for word in ("COUNTDOWN", "LAST MINUTE", "HAPPY")) or \
            MIDNIGHT - 90 < second < MIDNIGHT, hms(second)
