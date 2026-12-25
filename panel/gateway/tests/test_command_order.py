"""Which commands of one display wait for each other, and which go out side by side. Synthetic HA only."""

from __future__ import annotations

import random
from dataclasses import replace
from typing import Any

import pytest

from panel_gateway.connected import VIEW_IDS
from panel_gateway.device_controls import KNOWN_SHADES
from panel_gateway.lan_controls import compile_lan_controls
from panel_gateway.room_power import item_key
from tests.fakes import PanelClient
from tests.harness import async_test, of_type
from tests.test_device_controls import PLAYER, SCENE, device_grant, intent
from tests.test_lan_controls import SECOND, LanHarness, approval, identities
from tests.test_room_device_policy import FAN, LAMP, SPARE, binding, grant, results

# One view with every kind of device: the lock and the door stand only here and on Home.
GARAGE_ROOM = "rooms/driveway-garage"
LOCK, DOOR = "lock.fixture_side", "cover.fixture_garage"
GROUP = "light.fixture_room_group"  # LAMP and SPARE
SHADES = sorted(entity for view, entity in KNOWN_SHADES if view == "rooms/kitchen-dining")[:3]
SHADE, OTHER_SHADE, ALL_SHADES = SHADES  # the last one is a group of the two
ROOM = "rooms/kitchen-dining"
ON = {"on": True}
MEMBERS = {GROUP: {LAMP, SPARE}, ALL_SHADES: {SHADE, OTHER_SHADE}, SCENE: {LAMP, SPARE, SHADE, OTHER_SHADE, FAN, PLAYER}}


def house(view: str = ROOM, **limits: Any) -> LanHarness:
    data = binding()
    rows = [
        (GROUP, "lights", ["brightness"]), *((shade, "covers", ["device_class", "current_position"]) for shade in SHADES),
        (PLAYER, "media", ["volume_level"]), (SCENE, "scenes", []),
    ]
    if view == GARAGE_ROOM:
        rows = [(LAMP, "lights", ["brightness"]), (LOCK, "doors", []), (DOOR, "covers", ["device_class"])]
    for entity, group, attributes in rows:
        data["views"][view].append({
            "id": item_key(view, entity), "entity": entity, "label": "Fixture device", "group": group, "attributes": attributes,
        })
    lamps = [grant(LAMP, view)] if view == GARAGE_ROOM else [grant(entity) for entity in (LAMP, SPARE, FAN, GROUP)]
    private = approval() | {"power_grants": lamps, "level_grants": []}
    if view == GARAGE_ROOM:
        private["entry_grants"] = [grant(LOCK, view), grant(DOOR, view)]
    else:
        private["device_grants"] = [
            *(device_grant(shade, ["shade_open", "shade_close", "shade_stop"]) for shade in SHADES),
            device_grant(PLAYER, ["play", "pause"]), device_grant(SCENE, ["scene_activate"]),
        ]
    h = LanHarness(compile_lan_controls(data, identities(), private, garage_stop=True))
    h.gateway.config = replace(h.config, limits=replace(h.config.limits, **limits))
    h.ha.states.update({
        LAMP: "off", SPARE: "off", GROUP: "off", FAN: "off", PLAYER: "paused", SCENE: "2026-12-01T00:00:00+00:00",
        LOCK: "locked", DOOR: "closed", **dict.fromkeys(SHADES, "opening"),
    })
    h.ha.attributes = {
        **h.ha.attributes, DOOR: {"device_class": "garage"},
        **{shade: {"device_class": "shade", "current_position": 50} for shade in SHADES},
    }
    for group in (GROUP, ALL_SHADES):
        h.ha.attributes[group] = {**h.ha.attributes.get(group, {}), "entity_id": sorted(MEMBERS[group])}
    h.ha.hold_acks = True
    return h


class Wall:
    """One display. It gives commands without waiting for an answer."""

    def __init__(self, h: LanHarness, client: PanelClient, view: str) -> None:
        self.h, self.client, self.view = h, client, view
        self.given: list[tuple[str, str]] = []
        self.epoch = of_type(client.drain(), "snapshot")[-1]["epoch"]

    async def give(self, *commands: tuple[str, str] | tuple[str, str, Any]) -> None:
        for entity, action, *args in commands:
            self.given.append((entity, action))
            message = intent(self.epoch, entity, action, args[0] if args else {}, self.view, f"c{len(self.given) - 1}")
            await self.client.send(message | ({"heard": 0} if entity in (LOCK, DOOR) else {}))

    def said(self) -> list[tuple[tuple[str, str], str]]:
        return [(self.given[int(request[1:])], status) for request, status in results(self.client.drain())]


async def wall(h: LanHarness, address: str | None = None, view: str = ROOM) -> Wall:
    return Wall(h, await (h.display(view=view) if address is None else h.display(address, view=view)), view)


def sent(h: LanHarness) -> list[str]:
    return [message["target"]["entity_id"] for message in h.ha.service_calls]


async def answer(h: LanHarness, entity: str, success: bool = True) -> None:
    held = next(held for held in h.ha._held if held[1]["target"]["entity_id"] == entity)
    h.ha._held.remove(held)
    conn, message = held
    if success:
        h.ha._ack(conn, message)
    else:
        conn.push({"id": message["id"], "type": "result", "success": False, "error": {"code": "home_assistant_error"}})
    await h.clock.advance(0)


# --- side by side ----------------------------------------------------------------------------


@async_test
async def test_a_device_that_does_not_answer_holds_no_other_device() -> None:
    async with house() as h:
        display = await wall(h)
        await display.give((LAMP, "set", ON), (SPARE, "set", ON), (FAN, "set", ON), (PLAYER, "play"), (SHADE, "shade_close"))
        assert sent(h) == [LAMP, SPARE, FAN, PLAYER, SHADE]
        await answer(h, FAN)
        assert display.said() == [((FAN, "set"), "accepted")]


@pytest.mark.parametrize("many", [(SCENE, "activate"), (GROUP, "set", ON)])
@async_test
async def test_a_scene_and_a_group_wait_for_everything_before_them_and_everything_waits_for_them(many: Any) -> None:
    async with house() as h:
        display = await wall(h)
        await display.give((LAMP, "set", ON), (FAN, "set", ON), many, (SPARE, "set", ON), (PLAYER, "play"))
        assert sent(h) == [LAMP, FAN]
        await answer(h, LAMP)
        assert sent(h) == [LAMP, FAN], "the fan has not answered yet"
        await answer(h, FAN, success=False)
        assert sent(h) == [LAMP, FAN, many[0]], "an answer is enough, whatever it says"
        await h.clock.advance(4.9)
        assert sent(h) == [LAMP, FAN, many[0]]
        await h.clock.advance(0.2)  # HA has 5 s for each answer
        assert sent(h) == [LAMP, FAN, many[0], SPARE, PLAYER]


@pytest.mark.parametrize("key", ["entity_id", "group_entities", "group_members"])
@async_test
async def test_a_group_is_known_by_the_list_that_ha_reports(key: str) -> None:
    async with house() as h:
        h.ha.attributes[PLAYER] = {"volume_level": 0.3, key: [PLAYER]}
        display = await wall(h)
        await display.give((PLAYER, "play"), (LAMP, "set", ON))
        assert sent(h) == [PLAYER, LAMP], "it lists itself alone"
        for entity in (PLAYER, LAMP):
            await answer(h, entity, success=False)
        # It joins another one, and leaves it again.
        h.ha.push_raw_event({"c": {PLAYER: {"+": {"a": {key: [PLAYER, "media_player.fixture_other"]}}}}})
        await display.give((PLAYER, "play"), (LAMP, "set", ON))
        assert sent(h)[2:] == [PLAYER]
        await answer(h, PLAYER, success=False)
        await answer(h, LAMP, success=False)
        alones: list[dict[str, Any]] = [
            {"c": {PLAYER: {"-": {"a": [key]}}}}, {"c": {PLAYER: {"+": {"a": {key: [PLAYER]}}}}},
            {"a": {PLAYER: {"s": "paused", "a": {"volume_level": 0.3}, "c": "ctx-new"}}},
        ]
        for at, alone in enumerate(alones):
            h.ha.push_raw_event({"c": {PLAYER: {"+": {"a": {key: [PLAYER, "media_player.fixture_other"]}}}}})
            h.ha.push_raw_event(alone)
            await h.clock.advance(2)
            await display.give((PLAYER, "play"), (LAMP, "set", ON))
            assert sent(h)[4 + 2 * at:] == [PLAYER, LAMP]
            await answer(h, PLAYER, success=False)
            await answer(h, LAMP, success=False)


@async_test
async def test_the_other_display_waits_for_neither() -> None:
    async with house() as h:
        first, second = await wall(h), await wall(h, SECOND)
        await first.give((SCENE, "activate"), (LAMP, "set", ON))
        await second.give((SPARE, "set", ON))
        assert sent(h) == [SCENE, SPARE]


# --- doors and locks -------------------------------------------------------------------------


@pytest.mark.parametrize("entry", [(LOCK, "unlock"), (DOOR, "open_door")])
@async_test
async def test_a_door_and_a_lock_wait_for_everything_and_only_they(entry: tuple[str, str]) -> None:
    async with house(GARAGE_ROOM) as h:
        display = await wall(h, view=GARAGE_ROOM)
        other = (DOOR, "open_door") if entry[0] == LOCK else (LOCK, "unlock")
        await display.give((LAMP, "set", ON), entry, other)
        assert sent(h) == [LAMP]
        await h.clock.advance(1)
        await answer(h, LAMP)
        assert sent(h) == [LAMP, entry[0]]
        await display.give((LAMP, "set", ON))
        await answer(h, entry[0])
        assert sent(h)[:3] == [LAMP, entry[0], other[0]]


@async_test
async def test_a_lamp_does_not_wait_for_a_door_that_waits() -> None:
    async with house(GARAGE_ROOM) as h:
        display = await wall(h, view=GARAGE_ROOM)
        await display.give((LOCK, "unlock"), (DOOR, "open_door"), (LAMP, "set", ON))
        assert sent(h) == [LOCK, LAMP]
        await h.clock.advance(3)
        await answer(h, LOCK)
        assert sent(h) == [LOCK, LAMP], "and the door is too old to go out by then"
        assert display.said()[-1] == ((DOOR, "open_door"), "rejected")


@async_test
async def test_a_lock_does_not_wait_for_a_doors_stop() -> None:
    async with house(GARAGE_ROOM) as h:
        h.ha.states[DOOR] = "opening"
        display = await wall(h, view=GARAGE_ROOM)
        await display.give((DOOR, "stop_door"), (LOCK, "unlock"))
        assert sent(h) == [DOOR, LOCK]


# --- a shade's Stop --------------------------------------------------------------------------


@pytest.mark.parametrize("before", [(LAMP, "set", ON), (GROUP, "set", ON), (SCENE, "activate"), (SHADE, "shade_close"), (ALL_SHADES, "shade_close")])
@async_test
async def test_a_shades_stop_waits_for_no_answer(before: Any) -> None:
    async with house() as h:
        display = await wall(h)
        await display.give(before, (SHADE, "shade_stop"))
        assert sent(h) == [before[0], SHADE]
        assert h.ha.service_calls[-1]["service"] == "stop_cover"


@pytest.mark.parametrize("by_the_other", [False, True])
@async_test
async def test_a_movement_given_before_the_stop_never_follows_it(by_the_other: bool) -> None:
    async with house() as h:
        first, second = await wall(h), await wall(h, SECOND)
        await first.give((GROUP, "set", ON), (SHADE, "shade_close"))
        await (second if by_the_other else first).give((SHADE, "shade_stop"))
        assert sent(h) == [GROUP, SHADE]
        # It is answered at once and gives up its place, or its keys would stay off until the lamps have answered.
        assert ((SHADE, "shade_close"), "interrupted") in first.said()
        await answer(h, SHADE, success=False)  # whatever becomes of the Stop
        first.said()
        await first.give((SHADE, "shade_close"))
        assert not first.said(), "that is taken again"
        await answer(h, GROUP)
        assert [call["service"] for call in h.ha.service_calls] == ["turn_on", "stop_cover", "close_cover"]


@async_test
async def test_shades_start_in_turn_so_that_a_stop_can_pass_them() -> None:
    """They share one hub, and HA gives it one command at a time. Behind that line a Stop could pass nobody."""
    async with house() as h:
        first, second = await wall(h), await wall(h, SECOND)
        await first.give((SHADE, "shade_close"), (OTHER_SHADE, "shade_close"), (LAMP, "set", ON))
        assert sent(h) == [SHADE, LAMP], "nothing else waits for them"
        await first.give((OTHER_SHADE, "shade_stop"))
        assert [(call["target"]["entity_id"], call["service"]) for call in h.ha.service_calls[2:]] == [(OTHER_SHADE, "stop_cover")]
        await answer(h, SHADE)
        assert len(sent(h)) == 3, "the second one never starts"
    async with house() as h:
        first, second = await wall(h), await wall(h, SECOND)
        await first.give((SHADE, "shade_close"), (OTHER_SHADE, "shade_close"))
        await answer(h, SHADE)
        assert sent(h) == [SHADE, OTHER_SHADE], "without a Stop it is its turn now"
        await second.give((SHADES[2], "shade_stop"))
        assert sent(h)[2:] == [SHADES[2]]


@pytest.mark.parametrize(("waiting", "stopped"), [(SCENE, SHADE), (ALL_SHADES, SHADE), (SHADE, ALL_SHADES)])
@async_test
async def test_a_stop_goes_after_a_movement_of_others_that_has_not_left_yet(waiting: str, stopped: str) -> None:
    """The scene or the other shades are still wanted. If the Stop went first, this shade would start behind it."""
    async with house() as h:
        display = await wall(h)
        await display.give((GROUP, "set", ON), (waiting, "activate" if waiting == SCENE else "shade_close"), (stopped, "shade_stop"))
        assert sent(h) == [GROUP]
        await answer(h, GROUP)
        assert sent(h) == [GROUP, waiting]
        await answer(h, waiting)
        assert sent(h) == [GROUP, waiting, stopped]
        assert h.ha.service_calls[-1]["service"] == "stop_cover"


@pytest.mark.parametrize("waiting", [(OTHER_SHADE, "shade_close"), (GROUP, "set", ON)])
@async_test
async def test_a_stop_passes_what_waits_and_does_not_concern_it(waiting: Any) -> None:
    async with house() as h:
        display = await wall(h)
        first: Any = (GROUP, "set", ON) if waiting[0] == OTHER_SHADE else (FAN, "set", ON)
        await display.give(first, waiting, (SHADE, "shade_stop"))
        assert sent(h) == [first[0], SHADE]
        await answer(h, first[0])
        assert sent(h) == [first[0], SHADE, waiting[0]]


@async_test
async def test_the_stop_of_a_group_ends_its_own_waiting_movement_and_does_not_wait_for_it() -> None:
    async with house() as h:
        display = await wall(h)
        await display.give((FAN, "set", ON), (ALL_SHADES, "shade_close"), (ALL_SHADES, "shade_stop"))
        assert sent(h) == [FAN, ALL_SHADES]
        await answer(h, FAN)
        assert [call["service"] for call in h.ha.service_calls] == ["turn_on", "stop_cover"]


@async_test
async def test_a_scene_goes_after_a_stop_that_was_given_before_it() -> None:
    async with house() as h:
        display = await wall(h)
        await display.give((SHADE, "shade_stop"), (SCENE, "activate"))
        assert sent(h) == [SHADE]
        await answer(h, SHADE)
        assert sent(h) == [SHADE, SCENE]


@async_test
async def test_presses_and_a_full_line_do_not_cost_a_shade_its_stop() -> None:
    async with house(command_burst=3, command_per_second=0.01, command_queue=1) as h:
        display = await wall(h)
        await display.give((GROUP, "set", ON), (LAMP, "set", ON), (SPARE, "set", ON), (FAN, "set", ON), (SHADE, "shade_stop"))
        assert h.gateway.denials == {"command_queue_full": 1, "command_rate": 1}
        assert sent(h) == [GROUP, SHADE]


# --- no flood --------------------------------------------------------------------------------


def _bound(seconds: float, h: LanHarness) -> float:
    limits = h.gateway.config.limits
    return limits.command_burst + limits.command_per_second * seconds


@pytest.mark.parametrize("answers", ["at once", "never"])
@async_test
async def test_a_child_that_taps_every_key_floods_nobody(answers: str) -> None:
    async with house(command_burst=5) as h:
        display = await wall(h)
        h.ha.hold_acks = answers == "never"
        keys = [(LAMP, "set"), (SPARE, "set"), (FAN, "set"), (PLAYER, "play"), (SHADE, "shade_close"), (GROUP, "set"), (SCENE, "activate")]
        most, session = 0, next(iter(h.gateway._sessions))
        for tick in range(200):  # ten taps a second for 20 s
            entity, action = keys[tick % len(keys)]
            await display.give((entity, action, ON) if action == "set" else (entity, action))
            most = max(most, len(session._line))
            await h.clock.advance(0.1)
            for message in display.client.drain():
                if message["type"] == "heartbeat":
                    await display.client.send(message)
        assert len(sent(h)) <= _bound(20, h), "the rate limit holds for all of these"
        assert most <= h.gateway.config.limits.command_queue + 1


@pytest.mark.parametrize("answers", ["yes", "no", "never"])
@async_test
async def test_a_shades_stop_without_end_floods_nobody(answers: str) -> None:
    async with house(command_burst=5) as h:
        h.ha.states[SHADE] = "open"  # it says nothing about its motion, so every Stop that HA takes is done at once
        display, other = await wall(h), await wall(h, SECOND)
        h.ha.hold_acks = answers != "yes"
        for _ in range(200):
            for each in (display, other):
                await each.give((SHADE, "shade_stop"))
            if answers == "no" and h.ha._held:
                await answer(h, SHADE, success=False)
            await h.clock.advance(0.1)
            for each in (display, other):
                for message in each.client.drain():
                    if message["type"] == "heartbeat":
                        await each.client.send(message)
        # One at a time for each shade, and HA has 5 s for each. After that the rate of both displays, and one a second.
        assert 4 <= len(sent(h)) <= (4 if answers == "never" else 2 * _bound(20, h) + 20)


# --- the order, at random --------------------------------------------------------------------


@pytest.mark.parametrize("seed", range(60))
@async_test
async def test_the_order_for_one_device_never_turns_round(seed: int) -> None:
    """Keys in any order, and a HA that answers in any order, late or not at all."""
    chance = random.Random(seed)
    keys: list[tuple[str, str]] = [
        *((entity, "set") for entity in (LAMP, SPARE, FAN, GROUP)), (SCENE, "activate"),
        *((shade, action) for shade in SHADES for action in ("shade_open", "shade_close", "shade_stop")),
    ]
    async with house(command_burst=1000, heartbeat_timeout=1e6) as h:
        h.ha.states.update(dict.fromkeys(SHADES, "opening"))
        display = await wall(h)
        step = 0
        left: dict[int, int] = {}  # per command, in the order they went out: at which step
        answered: dict[int, int] = {}

        def look() -> None:
            for message in h.ha.service_calls[len(left):]:
                entity, stop = message["target"]["entity_id"], message["service"] == "stop_cover"
                # One device has one command at a time under way, or a movement and its Stop.
                left[next(
                    at for at, (target, action) in enumerate(display.given)
                    if (target, action == "shade_stop") == (entity, stop) and at not in left and at not in answered
                )] = step
            for request, _ in results(display.client.drain()):
                answered.setdefault(int(request[1:]), step)

        for step in range(1, 200):
            what = chance.random()
            if what < 0.55:
                entity, action = chance.choice(keys)
                await display.give((entity, action, {"on": chance.random() < 0.5} if action == "set" else {}))
            elif what < 0.85 and h.ha._held:
                await answer(h, chance.choice(h.ha._held)[1]["target"]["entity_id"], chance.random() < 0.8)
            else:
                await h.clock.advance(chance.choice([0.1, 0.7, 2.0]))
            look()
        for _ in range(60):
            step += 1
            await h.clock.advance(1)
            look()
        assert set(answered) == set(range(len(display.given))), "each one has its answer in the end"
        assert len(left) > 20
        order = list(left)
        for later in order:
            entity, action = display.given[later]
            for earlier in (at for at in order if at < later):
                other = display.given[earlier][0]
                if not MEMBERS.get(entity, {entity}) & MEMBERS.get(other, {other}):
                    continue
                if action == display.given[earlier][1] == "shade_stop":
                    continue  # neither moves anything
                assert order.index(earlier) < order.index(later), (display.given[earlier], display.given[later])
                if action != "shade_stop":
                    assert answered[earlier] <= left[later], (display.given[earlier], display.given[later])


# --- how slow the house is -------------------------------------------------------------------


@async_test
async def test_a_slow_answer_is_logged_without_a_name(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level("INFO", "uvicorn.error")
    async with house() as h:
        display = await wall(h)
        await display.give((LAMP, "set", ON), (FAN, "set", ON), (SHADE, "shade_stop"))
        await h.clock.advance(0.9)
        await answer(h, LAMP)
        await h.clock.advance(0.3)
        await answer(h, FAN, success=False)
        await display.give((GROUP, "set", ON))
        await h.clock.advance(5)
        lines = [record.getMessage() for record in caplog.records if record.getMessage().startswith("House slow")]
        assert lines == [
            "House slow: fan refused after 1.2 s", "House slow: shade gave no answer after 5.0 s",
        ]
        await h.clock.advance(5)
    lines = [record.getMessage() for record in caplog.records if record.getMessage().startswith("House slow")]
    assert lines[2:] == ["House slow: light group gave no answer after 5.0 s"]
    assert "fixture" not in " ".join(lines)


def test_every_view_of_this_file_exists() -> None:
    assert {ROOM, GARAGE_ROOM} <= set(VIEW_IDS)
