"""Only an admitted wall gets live alarm slot numbers in a room (OP1431)."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from httpx2 import ASGITransport, AsyncClient

from panel_gateway import timer_actions
from panel_gateway.card_http import PATH, mount_card_actions
from panel_gateway.connected import kitchen_alarm_pairs, load_policy
from panel_gateway.gateway import Gateway
from panel_gateway.lan_controls import compile_lan_controls
from panel_gateway.policy import LAST_CHANGED_MARKER
from panel_gateway.server import create_app
from tests.harness import ORIGIN, async_test, of_type
from tests.test_lan_controls import (
    FIRST,
    READER,
    SECOND,
    LanHarness,
    approval,
    identities,
)
from tests.test_room_device_policy import OTHER, ROOM, binding

TIMERS = {n: f"timer.kitchen_timer_{n}" for n in (1, 2, 3)}
RINGS = {n: f"input_boolean.kitchen_timer_{n}_ringing" for n in TIMERS}
NAMES = {n: f"input_text.kitchen_timer_{n}_name" for n in TIMERS}
SOURCES = set(TIMERS.values()) | set(RINGS.values())
START = 1_890_000_000.375


def timer_binding() -> dict[str, Any]:
    data = binding()
    for i, entity in enumerate([*TIMERS.values(), *RINGS.values(), *NAMES.values()]):
        data["views"]["home"].append({
            "id": f"clock_{i}", "entity": entity, "label": "Kitchen", "group": "timers", "attributes": [],
        })
    return data


class Alarms(LanHarness):
    def __init__(self, *, enabled: bool = True, data: dict[str, Any] | None = None, **settings: Any) -> None:
        super().__init__(compile_lan_controls(data or timer_binding(), identities(), approval()))
        self.config = replace(self.config, card_actions=enabled, **settings)
        self.gateway = Gateway(self.config, transport=self.ha, clock=self.clock)
        self.app = create_app(self.gateway)
        if enabled:
            mount_card_actions(self.app, self.gateway, {"timer": timer_actions})
        for n, timer in TIMERS.items():
            self.ha.states.update({timer: "idle", RINGS[n]: "on" if n == 2 else "off", NAMES[n]: "Private label"})
        self.ha.last_changed[RINGS[2]] = START


def test_pairs_require_both_marked_features_from_an_unambiguous_home_binding() -> None:
    data = timer_binding()
    home = data["views"]["home"]
    home.remove(next(item for item in home if item["entity"] == NAMES[1]))
    home.append(next(item for item in home if item["entity"] == RINGS[3]) | {"id": "duplicate"})
    assert kitchen_alarm_pairs(load_policy(data)) == ((2, TIMERS[2], RINGS[2]),)
    next(item for item in home if item["entity"] == TIMERS[2])["group"] = "health"
    assert kitchen_alarm_pairs(load_policy(data)) == ()


@async_test
async def test_room_alarm_scope_and_projection_are_per_display_on_one_socket() -> None:
    async with Alarms() as h:
        room = h.config.policy.view_entities(ROOM)
        viewer = await h.display(READER, ROOM)
        basic = of_type(viewer.drain(), "snapshot")[-1]["model"]
        assert "ringingSlots" not in basic
        assert h.ha.active_scopes() == [sorted(room)]
        wall = await h.display(FIRST, ROOM)
        snap = of_type(wall.drain(), "snapshot")[-1]
        assert snap["available"] and snap["model"] == basic | {"ringingSlots": [2]}
        assert h.gateway.project(ROOM) == basic
        assert h.ha.active_scopes() == [sorted(room | SOURCES)]
        assert h.gateway.upstream.attributes[RINGS[2]][LAST_CHANGED_MARKER] == START
        assert "Private label" not in str(snap) and "kitchen_timer_" not in str(snap)

        h.ha.set_state(RINGS[1], "on")
        await h.clock.advance(0)
        (change,) = of_type(wall.drain(), "diff")
        assert change["changes"] == {"ringingSlots": [1, 2]} and change["epoch"] == snap["epoch"]
        assert not of_type(viewer.drain(), "diff")
        h.ha.set_state(TIMERS[2], "active")
        await h.clock.advance(0)
        assert of_type(wall.drain(), "diff")[-1]["changes"] == {"ringingSlots": [1]}
        h.ha.set_state(RINGS[1], "off")
        await h.clock.advance(0)
        (removed,) = of_type(wall.drain(), "diff")
        assert removed["changes"] == {} and removed["removed"] == ["ringingSlots"]
        for state in ("paused", "unknown", "unavailable"):
            h.ha.set_state(TIMERS[2], state)
            await h.clock.advance(0)
            assert not of_type(wall.drain(), "diff")
        assert not of_type(viewer.drain(), "diff")
        await wall.disconnect()
        await h.clock.advance(0)
        assert h.ha.active_scopes() == [sorted(room)]
        assert h.ha.connect_attempts == 1 and not h.ha.service_calls


@async_test
async def test_no_alarm_scope_without_card_actions_or_for_a_viewer_sharing_home_sources() -> None:
    async with Alarms(enabled=False) as h:
        wall = await h.display(FIRST, ROOM)
        assert "ringingSlots" not in of_type(wall.drain(), "snapshot")[-1]["model"]
        assert h.gateway.scope() == h.config.policy.view_entities(ROOM)
    async with Alarms() as h:
        home = await h.display(FIRST, "home")
        assert "ringingSlots" not in of_type(home.drain(), "snapshot")[-1]["model"]
        viewer = await h.display(READER, OTHER)
        assert "ringingSlots" not in of_type(viewer.drain(), "snapshot")[-1]["model"]
        h.ha.set_state(RINGS[3], "on")
        await h.clock.advance(0)
        assert not of_type(viewer.drain(), "diff")
        assert of_type(home.drain(), "diff")


@async_test
async def test_alarm_waits_for_fresh_scope_and_does_not_grant_room_actions() -> None:
    async with Alarms() as h:
        # A viewer has already initialized all ordinary room entries.
        await h.display(READER, OTHER)
        h.ha.hold_sub_events = True
        wall = await h.display(SECOND, OTHER)
        for pending in of_type(wall.drain(), "snapshot"):
            assert not pending["available"] and "ringingSlots" not in pending["model"]
        h.ha.hold_sub_events = False
        h.ha.release_sub_events()
        await h.clock.advance(0)
        snap = of_type(wall.drain(), "snapshot")[-1]
        assert snap["available"] and snap["model"]["ringingSlots"] == [2] and "grants" not in snap
        headers = {
            "origin": ORIGIN, "sec-fetch-site": "same-origin",
            "x-panel-epoch": str(snap["epoch"]), "x-forwarded-for": SECOND,
        }
        async with AsyncClient(transport=ASGITransport(app=h.app), base_url=ORIGIN) as client:
            for body in ({"op": "read"}, {"op": "stop", "slot": 2, "episode": "a" * 32}):
                response = await client.post(PATH, json={"name": "timer", "body": body}, headers=headers)
                assert response.status_code == 403
        assert not h.ha.service_calls


@async_test
async def test_only_a_control_home_is_told_which_cards_may_act() -> None:
    async with Alarms() as h:
        for address, view, cards in ((FIRST, "home", ["timer"]), (SECOND, "home", ["timer"]), (FIRST, ROOM, None), (READER, "home", None)):
            snap = of_type((await h.display(address, view)).drain(), "snapshot")[-1]
            assert snap["available"] and snap.get("cards") == cards, (address, view)
    async with Alarms(enabled=False) as h:
        assert "cards" not in of_type((await h.display(FIRST, "home")).drain(), "snapshot")[-1]


@async_test
async def test_a_home_without_all_three_timers_names_no_timer_card() -> None:
    data = timer_binding()
    home = data["views"]["home"]
    home.remove(next(item for item in home if item["entity"] == RINGS[3]))
    async with Alarms(data=data) as h:
        assert "cards" not in of_type((await h.display(FIRST, "home")).drain(), "snapshot")[-1]


@async_test
async def test_only_the_named_wall_is_told_to_chime_and_in_every_view() -> None:
    async with Alarms() as h:
        h.gateway.config = replace(h.gateway.config, chime_displays=frozenset({"fixture-0", "fixture-2"}))

        async def cards(address: str, view: str) -> list[str] | None:
            client = await h.display(address, view)
            (snap,) = of_type(client.drain(), "snapshot")
            await client.disconnect()
            await h.clock.advance(0)
            return snap.get("cards")

        assert await cards(FIRST, "home") == ["timer", "chime"]
        assert await cards(FIRST, ROOM) == ["chime"]
        assert await cards(SECOND, "home") == ["timer"]
        assert await cards(SECOND, ROOM) is None
        # A viewer hears nothing, even by mistake in the setting.
        assert await cards(READER, "home") is None
        # Nor does anyone where the timer card may not act.
        h.gateway.card_names = ()
        assert await cards(FIRST, "home") is None


TRACKER = "device_tracker.made_up_display"


def _moved(h: Alarms, ip: object) -> None:
    """The tracker as HA reports one changed attribute: no state, and only what changed."""
    h.ha.push_raw_event({"c": {TRACKER: {"+": {"a": {"ip": ip}}}}})


@async_test
async def test_the_chime_moves_with_the_tracked_display_to_another_address() -> None:
    async with Alarms(chime_tracker=TRACKER) as h:
        h.ha.states[TRACKER] = "home"
        h.ha.attributes[TRACKER] = {"ip": FIRST, "host_name": "Private name"}
        walls = {address: await h.display(address, view) for address, view in ((FIRST, "home"), (SECOND, ROOM), (READER, ROOM))}
        await h.clock.advance(0)
        assert [TRACKER] in h.ha.active_scopes()

        told = {address: of_type(wall.drain(), "snapshot") for address, wall in walls.items()}
        assert [told[a][-1].get("cards") for a in (FIRST, SECOND, READER)] == [["timer", "chime"], None, None]
        said = str(list(told.values()))
        assert not any(private in said for private in ("Private name", TRACKER, FIRST))
        assert TRACKER not in h.gateway.upstream.optional

        _moved(h, SECOND)
        await h.clock.advance(0)
        told = {address: of_type(wall.drain(), "snapshot") for address, wall in walls.items()}
        assert [[snap.get("cards") for snap in told[a]] for a in (FIRST, SECOND, READER)] == [[["timer"]], [["chime"]], []]
        # Nothing that HA leaves out or garbles moves it, and neither does an address where no wall is.
        for ip in (None, 7, "", "kitchen", "192.168.77.012"):
            _moved(h, ip)
        h.ha.push_raw_event({"c": {TRACKER: {"+": {"s": "not_home"}, "-": {"a": ["ip"]}}}})
        h.ha.push_raw_event({"r": [TRACKER]})
        await h.clock.advance(0)
        assert h.gateway.upstream.address == SECOND
        assert not any(of_type(wall.drain(), "snapshot") for wall in walls.values())
        for ip, expected in (("192.168.77.99", [[], [None], []]), (READER, [[], [], []]), (FIRST, [[["timer", "chime"]], [], []])):
            _moved(h, ip)
            await h.clock.advance(0)
            assert [[snap.get("cards") for snap in of_type(wall.drain(), "snapshot")] for wall in walls.values()] == expected
        assert h.ha.connect_attempts == 1 and not h.ha.service_calls


@async_test
async def test_a_lost_home_assistant_keeps_the_last_address_and_the_named_wall_needs_none() -> None:
    async with Alarms(chime_tracker=TRACKER, chime_displays=frozenset({"fixture-1"})) as h:
        # Not reported at all: the wall in the setting chimes, as the original's list has it.
        first, second = await h.display(FIRST, "home"), await h.display(SECOND, "home")
        await h.clock.advance(0)
        assert [of_type(w.drain(), "snapshot")[-1]["cards"] for w in (first, second)] == [["timer"], ["timer", "chime"]]
        _moved(h, FIRST)
        await h.clock.advance(0)
        assert of_type(first.drain(), "snapshot")[-1]["cards"] == ["timer", "chime"]
        assert not of_type(second.drain(), "snapshot"), "and it stays named"
        h.ha.go_down()
        await h.clock.advance(1)
        h.ha.up = True
        await h.clock.advance(30)
        assert h.gateway.upstream.available and h.gateway.upstream.address == FIRST
        assert of_type(first.drain(), "snapshot")[-1]["cards"] == ["timer", "chime"]


@async_test
async def test_nobody_reads_the_tracker_without_card_actions_or_a_display() -> None:
    async with Alarms(enabled=False, chime_tracker=TRACKER) as h:
        await h.display(FIRST, "home")
        await h.clock.advance(0)
        assert not any(TRACKER in scope for scope in h.ha.active_scopes())
    async with Alarms(chime_tracker=TRACKER) as h:
        assert not any(TRACKER in scope for scope in h.ha.active_scopes())
        wall = await h.display(FIRST, ROOM)
        await h.clock.advance(0)
        assert [TRACKER] in h.ha.active_scopes()
        await wall.disconnect()
        await h.clock.advance(0)
        assert not any(TRACKER in scope for scope in h.ha.active_scopes())
