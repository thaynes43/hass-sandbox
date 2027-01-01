"""What moves in the New Year countdown: reels on the real controller, the fireworks, and the rolling last minute.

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
ROLL_LEAD = 3.0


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
    film = evening()._film(next(s for s in evening().steps if s.kind == "roll"))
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
        # The roll is pushed twice, and each push has all that is left of it.
        assert max([shot.at for shot in film.reel], default=0) < (MIDNIGHT if step.kind == "roll" else step.until)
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


def number_cells(number: int) -> list[tuple[int, int, int]]:
    row, col = show._place(number)
    return [(row, col + i, CHAR_TO_CODE[char]) for i, char in enumerate(str(number))]


def bottom(grid: list[list[int]]) -> str:
    return words([grid[5]])


def orders(film: show.Film) -> dict[tuple[int, int], list[tuple[float, int]]]:
    """What each flap is told, and when."""
    shots = [Shot(MIDNIGHT - show.ROLL_S, film.grid), *film.reel]
    told: dict[tuple[int, int], list[tuple[float, int]]] = {}
    for before, after in zip(shots, shots[1:]):
        for r in range(6):
            for c in range(22):
                if before.grid[r][c] != after.grid[r][c]:
                    told.setdefault((r, c), []).append((after.at, after.grid[r][c]))
    return told


def test_every_number_down_to_eleven_has_its_own_place() -> None:
    cells = [(row, col) for number in range(60, 10, -1) for row, col, _ in number_cells(number)]
    assert len(cells) == len(set(cells)) == 100 and all(0 <= r < 5 and 0 <= c < 22 for r, c in cells)
    assert [show._place(n)[0] for n in (60, 51, 50, 41, 21, 20, 11)] == [0, 0, 1, 1, 3, 4, 4]


@pytest.mark.parametrize("lead", [0, 1.5, 3.0, 4.2, 6])
def test_each_second_one_number_lands_and_no_flap_is_told_twice_on_its_way(lead: float) -> None:
    told = orders(show.roll_film(MIDNIGHT, 2027, lead))
    for number in range(60, 10, -1):
        for r, c, code in number_cells(number):
            starts = [moment for moment, told_code in told[r, c] if told_code == code]
            assert starts == [pytest.approx(MIDNIGHT - number - lead)], number
            left = [moment for moment, _ in told[r, c] if moment > starts[0]]
            assert left[0] >= MIDNIGHT - number + 1 - 0.001, number  # it can be read for its second
            assert left[0] <= MIDNIGHT - number + 3, number
            before = [moment for moment, _ in told[r, c] if moment < starts[0]]
            assert not before or starts[0] - before[-1] >= 6, number  # the place was dark in time


@pytest.mark.parametrize("lead", [0, 1.5, 3.0, 4.2, 6])
def test_the_last_ten_stand_still_and_only_the_one_that_is_over_turns_a_few_flaps(lead: float) -> None:
    film = show.roll_film(MIDNIGHT, 2027, lead)
    told = orders(film)
    for left in range(12, 0, -1):
        shown = [shot.grid for shot in film.reel if shot.at <= MIDNIGHT - left][-1]
        numbers = bottom(shown).replace("!", "").split()
        assert numbers == [str(n) for n in range(min(left, 10), 0, -1)], left  # the first number is the count
    for (row, _), orders_of_cell in told.items():
        if row == 5:
            (stands, digit), (over, mark) = orders_of_cell
            assert stands <= MIDNIGHT - 14 and mark == CHAR_TO_CODE["!"] and 1 <= mark - digit <= 10
            assert round(MIDNIGHT - over - show.REVEAL_S, 3) in range(0, 10)
    last = film.reel[-2].grid
    assert all(full([row]) for row in last[:5]) and bottom(last) == "!! ! ! ! ! ! ! ! ! 1"
    gaps = [b.at - a.at for a, b in zip(film.reel, film.reel[1:])]
    assert min(gaps) >= 0.5 and len(film.reel) < 70


def test_midnight_is_a_few_flaps_away_from_the_last_picture_of_the_roll() -> None:
    film = show.roll_film(MIDNIGHT, 2027, ROLL_LEAD)
    before, after = film.reel[-2].grid, film.reel[-1].grid
    assert film.reel[-1].at == MIDNIGHT - show.REVEAL_S and after == show.midnight(2027, wish=False)
    turns = [(new - old) % 71 for r in range(6) for old, new in zip(before[r], after[r])]
    assert max(turns) <= 10
    gold = [(r, c) for r in range(5) for c in range(22) if after[r][c] == COLOR_CODES["yellow"]]
    assert gold and all(before[r][c] in (63, 64) for r, c in gold)
    assert bottom(after) == "!! ! ! ! ! ! ! ! ! !"
    wish = show.midnight_film(MIDNIGHT, 2027)
    assert wish.grid == after and words(wish.reel[0].grid) == "HAPPY NEW YEAR"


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
            ("21:04:55", "WIPE"), ("21:05:04", "2 HOURS 55 MINUTES"), *[(f"21:0{m}:55", "2 HOURS 55 MINUTES") for m in range(5, 9)],
            ("21:09:55", "WIPE"), ("21:10:04", "2 HOURS 50 MINUTES")]
        assert len({str(g) for _, g in house.grids(at("21:05"), at("21:09:30"))}) == 5
        assert all(look for moment, look in house.looks if moment > at("21:04:30"))
        house._timer(at("23:59:30"), lambda _: house.item("WEATHER NOW", "weather_schedule"), {})
        await house.until(at("01:05"))
        roll = house.grids(MIDNIGHT - show.ROLL_S, MIDNIGHT + 10)
        assert words(roll[0][1]) == "THE LAST MINUTE OF 2026"
        assert [round(m - MIDNIGHT, 3) for m, _ in roll] == sorted(
            [-78, -61.5, *(-s for s in range(63, 10, -1)), *(-s - 0.4 for s in range(9, -1, -1)), 0, 4])
        assert roll[-2][1] == roll[-3][1] == show.midnight(2027, wish=False) and roll[-1][1] == show.midnight(2027)
        party = house.grids(MIDNIGHT + 10, MIDNIGHT + 290)
        assert party[0][0] == MIDNIGHT + MIDNIGHT_GAP_S and len(party) == 14
        assert all(a[1] != b[1] for a, b in zip(party, party[1:]))
        assert all("HAPPY" in words(g) for _, g in house.grids(MIDNIGHT + 1, END))
        assert not [text for _, text in house.written(at("21:03:10")) if "WEATHER" in text]
        after = house.written(END)
        assert after[0][0] <= END + 15 and "12:30 AM" in after[0][1] and "HAPPY" not in str(after)
        assert house.app._playing is None and not house.timers_of(COUNTDOWN)
        assert app._evening.steps

    asyncio.run(story())


def test_a_restart_in_the_last_minute_rolls_on_where_it_is(night: Any) -> None:
    async def story() -> None:
        house = night("23:58")
        house.countdown()
        await house.until(at("23:59:25"))
        house.restart()
        await house.until(at("23:59:31"))
        house.countdown()
        await house.until(at("00:01"))
        roll = house.grids(at("23:59:31"), MIDNIGHT + 5)
        assert roll[0][0] == at("23:59:31") and roll[0][1] == show.rolling(29, 2027, ROLL_LEAD)
        assert roll[-1][1] == show.midnight(2027)
        assert {round(MIDNIGHT - m, 1) for m, _ in roll} >= {*range(11, 29), *(s + 0.4 for s in range(10))}
        assert not [text for _, text in house.written(at("23:59:31")) if "COUNTDOWN" in text]

    asyncio.run(story())


def test_a_lost_push_of_the_roll_costs_only_the_first_numbers(night: Any) -> None:
    async def story() -> None:
        house = night("23:55")
        app = house.countdown()
        await house.until(at("23:58:30"))
        fire, app.fire_event = app.fire_event, lambda *_, **__: (_ for _ in ()).throw(ConnectionError("gone"))
        await house.until(at("23:58:50"))
        app.fire_event = fire
        await house.until(at("00:00:05"))
        roll = house.grids(at("23:58:42"), MIDNIGHT)
        assert roll[0] == (MIDNIGHT - 61.5, show.rolling(62, 2027, ROLL_LEAD))
        assert roll[-1][1] == show.midnight(2027, wish=False) and len(roll) == 1 + 51 + 10

    asyncio.run(story())


def test_a_picture_that_is_lost_or_hangs_costs_only_itself(night: Any) -> None:
    async def story() -> None:
        house = night("23:58")
        house.countdown()
        await house.until(at("23:59:20"))
        house.hangs = True
        await house.until(at("23:59:24"))
        house.hangs = False
        await house.until(at("23:59:25"))
        assert house.writes[-1][1] == show.rolling(35, 2027, ROLL_LEAD)
        house.away = "Cannot connect to host"
        await house.until(at("23:59:58"))
        house.away = ""
        await house.until(at("00:00:01"))
        assert house.writes[-1][1] == show.midnight(2027, wish=False)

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
        house.command("set_automation_config", automation_id=COUNTDOWN, config={"roll": True, "roll_lead_s": 2.5})
        await house.until(at("23:59:30"))
        assert app._evening.roll_lead_s == 2.5 and app.args["enabled"]
        house.command("deactivate_automation", automation_id=COUNTDOWN)
        await house.until(at("00:01"))
        assert "HAPPY" not in str(house.written(at("23:59:31"))) and house.app._playing is None

    asyncio.run(story())


def test_a_rehearsal_rolls_with_the_wishes_of_the_request(night: Any) -> None:
    async def story() -> None:
        house = night("20:00")
        app = house.countdown()
        await house.until(at("20:00:30"))
        house.dispatch("vb_auto_generate", {"automation_id": COUNTDOWN, "generate_kwargs": {"rehearsal_s": 90, "roll_lead_s": 4, "show": "false"}})
        await house.until(house.now)
        assert app._rehearsal.roll and not app._rehearsal.show
        await house.until(at("20:04"))
        rolls = [round(at("20:02") - m, 3) for m, g in house.grids(at("20:00:30"), at("20:02")) if "COUNTDOWN" not in words(g)]
        assert rolls[1:] == sorted([61.5, *(float(s) for s in range(64, 10, -1)), *(s + 0.4 for s in range(10))], reverse=True)
        assert app._evening.roll_lead_s == ROLL_LEAD and app._rehearsal is None
        assert house.board.endswith("3 HOURS 57 MINUTES")

    asyncio.run(story())


@pytest.mark.parametrize("roll", [False, True])
def test_the_steps_keep_their_distance_with_everything_that_moves(roll: bool) -> None:
    plan = evening(roll=roll)
    writes = [step.write_at for step in plan.steps]
    assert min(b - a for a, b in zip(writes, writes[1:])) >= MIN_GAP_S
    index = next(i for i, step in enumerate(plan.steps) if step.must)
    assert writes[index] == MIDNIGHT and writes[index] - writes[index - 1] >= MIDNIGHT_GAP_S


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
        if MIDNIGHT - MIN_GAP_S < second < MIDNIGHT:
            continue
        assert push is not None and all(shot.at > second for shot in push.reel), hms(second)
        assert full(push.grid) or any(word in words(push.grid) for word in ("COUNTDOWN", "LAST MINUTE", "HAPPY")) or \
            MIDNIGHT - show.ROLL_S < second < MIDNIGHT + show.WISH_S, hms(second)
