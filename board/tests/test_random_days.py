"""Days with everything in them, and what must be true at every moment of each."""

from __future__ import annotations

import random
from datetime import timedelta

import pytest

from boardkeeper.card import Level, Setting
from boardkeeper.core import CALM, MOMENT, REMINDER_MINUTES, WORTH_IT, Why, remove, show, show_next
from tests.day import NIGHT, TICK, Day, Told, clock, flaps, message


@pytest.mark.parametrize("seed", range(24))
def test_a_random_day(seed: int) -> None:
    dice = random.Random(seed)
    sources = [clock()] if seed % 4 else []
    for number in range(dice.randint(1, 6)):
        level = dice.choice([Level.TURN, Level.TURN, Level.ITS_TIME, Level.REMINDER])
        start = dice.randint(0, 1000)
        sources.append(Told(f"s{number}", level, dice.choice([5, 20, 60]), (start, start + dice.randint(5, 600)), dice.choice([None, 30, 90])))
    settings = {source.key: Setting(rest=timedelta(minutes=dice.choice([0, 30, 120]))) for source in sources}
    day = Day(sources, settings, sleep=NIGHT)
    hung: dict[str, timedelta] = {}
    gone: set[str] = set()
    quiet = timedelta(0)
    while day.minute < 26 * 60:
        chance = dice.random()
        if chance < 0.002:
            day.send(message(f"m{day.minute}", dice.choice([5, 30, None]), dice.choice([1, 24]), day.now), wait=dice.random() < 0.4)
        elif chance < 0.0025 and day.state.shown and day.state.shown.card.level is not Level.CLOCK:
            gone.add(day.state.shown.card.key)
            day.state = remove(day.state, day.state.shown.card.key)
            day.look()  # what comes then does not wait
        elif chance < 0.003:
            day.state = show(day.state, message("look", at=day.now))
        elif chance < 0.0035 and (waits := (*day.state.interrupted, *day.state.line)):
            day.state = show_next(day.state, dice.choice(waits).card.key)
        day.took = dice.random() > 0.01
        before = day.state
        day.look(day.now + TICK)
        after, held = day.state, day.state.shown
        assert not after.faults
        waiting = [one.card.key for one in (*after.interrupted, *after.line)] + ([held.card.key] if held else [])
        assert len(waiting) == len(set(waiting)), "the same card twice"
        if before.shown and before.awake and after.awake and day.took:
            hung[before.shown.card.key] = hung.get(before.shown.card.key, timedelta(0)) + TICK
        if not after.awake:
            assert after.why is Why.ASLEEP and (held is None or held.card.level is Level.PERSON)
            assert held == before.shown or not before.awake or held is None
            continue
        if held is None:
            assert not sources or sources[0].key != "clock"
            continue
        card = held.card
        assert card.fresh_until > after.at, "it is not true any more"
        assert card.key not in gone, "it was removed"
        assert card.level is Level.CLOCK or held.hung == hung.get(card.key, timedelta(0)), "the time is not counted right"
        assert not held.over or after.why is Why.STAYS, "it had its time"
        assert after.why is not Why.STAYS or sources[0].key != "clock", "the clock was free"
        if card.level is Level.REMINDER:
            assert held.hung <= timedelta(minutes=REMINDER_MINUTES) or after.why is Why.STAYS
        if before.shown is None or before.shown.card.key != card.key:
            assert held.left is None or not held.hung or held.left >= WORTH_IT, "it is not worth it"
            new_turn = card.level is Level.TURN and not held.hung and sources[0].key == "clock"
            assert not new_turn or quiet >= CALM - MOMENT, "the clock had no time"  # it does not come for the last moment only
            above = before.shown and before.awake and before.shown.card.level >= card.level and before.shown.card.fresh_until > after.at
            if above and before.shown and before.shown.card.key not in gone:
                assert after.why in (Why.SENT, Why.CALLED) or before.shown.hung + TICK >= timedelta(minutes=before.shown.card.minutes or 10**6)
        quiet = timedelta(0) if card.level is Level.TURN else quiet
        quiet += TICK if card.level is Level.CLOCK else timedelta(0)


@pytest.mark.parametrize("seed", range(40))
def test_by_itself_no_random_day_has_two_turns_within_half_a_minute(seed: int) -> None:
    """Things begin and end at odd times, and their flaps go on each minute."""
    dice = random.Random(seed)
    sources = [clock()] if seed % 3 else []
    for number in range(dice.randint(2, 7)):
        level, start = dice.choice([Level.TURN, Level.ITS_TIME, Level.ITS_TIME, Level.REMINDER]), dice.randint(0, 400) / 4
        firm = dice.choice([0, 10]) if level is Level.ITS_TIME else 0
        source = Told(f"s{number}", level, dice.choice([2, 5, 20]), (start, start + dice.choice([3, 10, 30])), dice.choice([None, 7]), firm=firm)
        source.drawn = lambda _card, now, _hung, number=number: flaps(10 + number + 10 * (now.minute % 3))
        sources.append(source)
    day = Day(sources)
    day.look()
    turned = day.now - MOMENT
    while day.minute < 130:
        before = day.state.cells
        day.look(day.now + TICK)
        if day.state.cells != before:
            assert day.now - turned >= MOMENT
            turned = day.now
        if dice.random() < 0.01:
            before = day.state.cells
            if day.state.shown and day.state.shown.card.level is not Level.CLOCK and dice.random() < 0.5:
                day.state = remove(day.state, day.state.shown.card.key)
            else:
                day.state = show(day.state, message("look", at=day.now))
            day.look()
            turned = day.now if day.state.cells != before else turned
