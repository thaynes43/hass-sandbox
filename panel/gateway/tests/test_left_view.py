"""What was given on a view goes on when its display leaves it, for a while, and nothing new does. Synthetic HA only."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from typing import Any

import pytest
from httpx2 import ASGITransport, AsyncClient, Response

from panel_gateway import protocol as p
from panel_gateway.card_context import CardContext
from tests.fakes import PanelClient, settle
from tests.harness import ORIGIN, async_test, of_type
from tests.test_card_http import (
    _KITCHEN,
    _STUDY,
    PATH,
    Cards,
    Payload,
    handle,
    music_cards,
    presses,
)
from tests.test_command_order import (
    DOOR,
    GARAGE_ROOM,
    GROUP,
    LOCK,
    ON,
    SHADE,
    Wall,
    answer,
    house,
    sent,
    wall,
)
from tests.test_device_controls import SCENE
from tests.test_lan_controls import SECOND
from tests.test_room_device_policy import FAN, LAMP, OTHER, ROOM, SPARE

CARD_SECONDS, DEVICE_SECONDS = 10, 5
NOTE = "Given before leaving, not done: "


@pytest.fixture(autouse=True)
def the_log_of_the_pod(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, "uvicorn.error")


def leave(*given: int, to: str = OTHER) -> dict[str, Any]:
    return {"type": "view", "viewId": to, "requestId": "leave"} | ({"given": list(given)} if given else {})


def notes(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [line.removeprefix(NOTE) for line in caplog.messages if line.startswith(NOTE)]


async def epoch_of(client: PanelClient) -> int:
    await settle()
    epoch: int = of_type(client.drain(), "snapshot")[-1]["epoch"]
    return epoch


# --- cards -----------------------------------------------------------------------------------


class Home(Cards):
    """Home with a card that first reads and then sends, each when the test lets it."""

    def __init__(self) -> None:
        super().__init__(self.held)
        self.gate = asyncio.Event()
        self.gate.set()
        self.begun = 0
        self.fault = ""

    async def held(self, ctx: CardContext, body: Payload) -> Payload:
        self.begun += 1
        await self.gate.wait()
        if self.fault:
            raise ValueError(self.fault)
        return await handle(ctx, body)

    async def send(self, epoch: int, given: int | None = None, op: str = "step", **more: Any) -> int:
        reply = await self.request(epoch, op, x_panel_command=None if given is None else str(given), **more)
        return reply.status_code

    async def begin(self, epoch: int, given: int | None = None, op: str = "step", **more: Any) -> asyncio.Task[int]:
        self.gate.clear()
        begun = self.begun
        task = asyncio.create_task(self.send(epoch, given, op, **more))
        async with asyncio.timeout(2):
            while self.begun == begun:
                await asyncio.sleep(0)
        return task

    @property
    def calls(self) -> int:
        return len(self.ha.service_calls)


@pytest.mark.parametrize("given", [None, 1])
@async_test
async def test_a_command_under_way_ends_by_itself(given: int | None) -> None:
    async with Home() as r:
        client, epoch = await r.display_epoch()
        pending = await r.begin(epoch, given)
        await client.send(leave())
        # The view is not held up by it.
        assert of_type(client.drain(), "snapshot")[-1]["viewId"] == OTHER
        r.gate.set()
        assert (await pending, r.calls) == (200, 1)


@async_test
async def test_one_that_was_named_may_still_come_once_and_no_other() -> None:
    async with Home() as r:
        client, epoch = await r.display_epoch()
        _, other = await r.display_epoch(SECOND)
        await client.send(leave(4, 5))
        assert [await r.send(epoch, given) for given in (None, 3, 6)] == [403] * 3
        assert await r.send(epoch, 4, address=SECOND) == 403, "another display's"
        assert await r.send(other, 4, address=SECOND) == 200, "its own view is open, so it needs no name"
        assert r.calls == 1
        # It reads first, as often as it has to, and then goes out once.
        assert [await r.send(epoch, 4, op) for op in ("read", "read", "step", "step", "read")] == [200, 200, 200, 403, 403]
        assert r.calls == 2
        assert [await r.send(epoch, given) for given in (5, 5)] == [200, 403]
        assert r.calls == 3


@async_test
async def test_the_same_command_cannot_come_twice_at_once() -> None:
    async with Home() as r:
        client, epoch = await r.display_epoch()
        await client.send(leave(4))
        reading = await r.begin(epoch, 4, "read")
        assert await r.send(epoch, 4) == 403
        r.gate.set()
        assert (await reading, await r.send(epoch, 4), r.calls) == (200, 200, 1)


@pytest.mark.parametrize("under_way", [False, True])
@async_test
async def test_one_that_has_gone_out_is_named_in_vain(under_way: bool) -> None:
    """Its answer and the change of view can cross."""
    async with Home() as r:
        client, epoch = await r.display_epoch()
        pending = await r.begin(epoch, 4)
        if not under_way:
            r.gate.set()
            assert await pending == 200
        await client.send(leave(4))
        r.gate.set()
        assert await pending == 200
        assert (await r.send(epoch, 4), r.calls) == (403, 1)


@pytest.mark.parametrize("gone", [False, True])
@async_test
async def test_a_reading_that_ends_makes_no_number_free(gone: bool) -> None:
    """Neither one that was not named, nor one that has gone out before."""
    async with Home() as r:
        client, epoch = await r.display_epoch()
        if gone:
            assert await r.send(epoch, 4) == 200
        reading = await r.begin(epoch, 4, "read")
        await client.send(leave(4, 5) if gone else leave(5))
        r.gate.set()
        assert await reading == 200, "it was under way, so it goes on"
        assert ([await r.send(epoch, given) for given in (4, 5)], r.calls) == ([403, 200], 1 + gone)


@pytest.mark.parametrize("before", [False, True])
@async_test
async def test_one_that_did_not_go_out_may_be_tried_again(before: bool, caplog: pytest.LogCaptureFixture) -> None:
    async with Home() as r:
        client, epoch = await r.display_epoch()
        r.fault = "conflict"
        if before:
            pending = await r.begin(epoch, 4)
            await client.send(leave(4))
            r.gate.set()
            assert await pending == 409
        else:
            await client.send(leave(4))
            assert await r.send(epoch, 4) == 409
        assert await r.send(epoch, 4) == 409
        r.fault = ""
        assert ([await r.send(epoch, 4) for _ in range(2)], r.calls) == ([200, 403], 1)
        assert notes(caplog) == ["board card, conflict"] * 2


@async_test
async def test_it_has_ten_seconds() -> None:
    async with Home() as r:
        client, epoch = await r.display_epoch()
        await client.send(leave(4, 5, 6))
        await r.clock.advance(CARD_SECONDS - 0.1)
        assert await r.send(epoch, 4) == 200
        pending = await r.begin(epoch, 5)
        await r.clock.advance(0.1)
        r.gate.set()
        assert (await pending, r.calls) == (403, 1), "nor does one that has begun send anything after that"
        assert await r.send(epoch, 6) == 403


@pytest.mark.parametrize("end", ["link", "house"])
@async_test
async def test_it_ends_with_the_link_and_with_the_connection_to_ha(end: str, caplog: pytest.LogCaptureFixture) -> None:
    async with Home() as r:
        client, epoch = await r.display_epoch()
        await client.send(leave(4))
        pending = await r.begin(epoch, 4)
        if end == "link":
            await client.disconnect()
        else:
            r.ha.connections[0].drop()
            await r.clock.advance(5)
            assert r.gateway.upstream.available
        r.gate.set()
        assert (await pending, await r.send(epoch, 4), r.calls) == (403, 403, 0)
        assert notes(caplog) == ["board card, no longer allowed"]


@async_test
async def test_a_request_that_has_not_said_what_it_wants_must_be_named() -> None:
    async with Home() as r:
        client, epoch = await r.display_epoch()
        body = b'{"name":"board","body":{"op":"step"}}'

        async def slowly(given: tuple[int, ...]) -> AsyncIterator[bytes]:
            yield body[:10]
            await client.send(leave(*given) if given else leave())
            yield body[10:]

        for named in ((), (8,), (4,)):
            await client.send(leave(to="home"))
            epoch = await epoch_of(client)
            async with AsyncClient(transport=ASGITransport(app=r.app), base_url=ORIGIN) as http:
                reply: Response = await http.post(PATH, content=slowly(named), headers={
                    "origin": ORIGIN, "sec-fetch-site": "same-origin", "content-type": "application/json", "x-panel-command": "4",
                    "x-panel-epoch": str(epoch), "x-forwarded-for": "192.168.77.11", "content-length": str(len(body)),
                })
            assert reply.status_code == (200 if named == (4,) else 403)
            if named != (4,):
                assert await r.send(epoch, 4) == 403
        assert r.calls == 1


@async_test
async def test_each_view_that_was_left_keeps_its_own() -> None:
    async with Home() as r:
        client, first = await r.display_epoch()
        await client.send(leave(1))
        await client.send(leave(to="home"))
        second = await epoch_of(client)
        await client.send(leave(2))
        await client.send(leave(3))  # asked again before the room has answered: it names nothing of a view
        assert [await r.send(at, given) for at, given in ((first, 2), (second, 1), (second, 3), (first, 3))] == [403] * 4
        assert [await r.send(at, given) for at, given in ((second, 2), (first, 1))] == [200, 200]


@async_test
async def test_a_card_of_home_does_not_act_from_a_room_that_was_left() -> None:
    async with Home() as r:
        client, epoch = await r.display_epoch(view=ROOM)
        await client.send(leave(4))
        assert (await r.send(epoch, 4), r.calls) == (403, 0)


@async_test
async def test_a_viewer_leaves_nothing_behind() -> None:
    async with Home() as r:
        client, epoch = await r.display_epoch("192.168.77.13")
        await client.send(leave(4))
        session, = r.gateway._sessions
        assert not session.left_views()
        assert await r.send(epoch, 4, address="192.168.77.13") == 403


@pytest.mark.parametrize("end", ["done", "time"])
@async_test
async def test_what_it_needs_stays_subscribed_until_it_has_ended(end: str) -> None:
    async with Home() as r:
        client, epoch = await r.display_epoch()
        room, home = (r.gateway.config.policy.view_entities(view) for view in (OTHER, "home"))
        assert not home <= room
        await client.send(leave(4))
        assert r.gateway.upstream.subscribed == home | room
        await (r.send(epoch, 4) if end == "done" else r.clock.advance(CARD_SECONDS))
        await settle()
        assert r.gateway.upstream.subscribed == room
        assert not of_type(client.drain(), "snapshot")[1:], "and the room gets no second reading for it"


@async_test
async def test_a_speaker_still_finds_the_one_that_it_plays_with() -> None:
    """That one stands in another room, and only the speaker's own room reads it as well."""
    async with music_cards({ROOM: {_KITCHEN: "volume"}, OTHER: {_STUDY: "volume"}}) as r:
        client, epoch = await r.display_epoch(view=ROOM)
        _, join = await presses(r, epoch)
        await client.send(leave(4, to="rooms/study-foyer"))
        assert (await r.request(epoch, raw=join, x_panel_command="4")).json() == {"sent": True}
        assert [(call["service"], call["service_data"]) for call in r.ha.service_calls] == [("join", {"group_members": [_STUDY]})]
        await settle()
        assert _STUDY not in r.gateway.upstream.subscribed


@pytest.mark.parametrize("given", [None, 4])
@async_test
async def test_only_a_command_that_fails_is_worth_a_line(given: int | None, caplog: pytest.LogCaptureFixture) -> None:
    """A reading without a number was for the view that is gone."""
    async with Home() as r:
        client, epoch = await r.display_epoch()
        pending = await r.begin(epoch, given, "read")
        await client.send(leave(*[given] if given else []))
        r.fault = "conflict"
        r.gate.set()
        assert await pending == 409
        assert notes(caplog) == (["board card, conflict"] if given else [])


@async_test
async def test_a_view_without_anything_unfinished_is_let_go_at_once() -> None:
    async with Home() as r:
        client, epoch = await r.display_epoch()
        assert await r.send(epoch, 4) == 200
        await client.send(leave())
        assert r.gateway.upstream.subscribed == r.gateway.config.policy.view_entities(OTHER)


@pytest.mark.parametrize("given", [[0], [-1], ["1"], [1.5], [True], [None], {}, "1", list(range(1, 34))])
def test_a_view_request_names_a_few_whole_numbers_or_is_refused(given: Any) -> None:
    text = json.dumps({"type": "view", "viewId": "home", "requestId": "r1", "given": given})
    with pytest.raises(p.ProtocolError, match="view_fields"):
        p.parse(text, 4096)


def test_a_view_request_needs_no_such_names() -> None:
    message = {"type": "view", "viewId": "home", "requestId": "r1"}
    assert p.parse(json.dumps(message), 4096) == p.View("home", "r1")
    assert p.parse(json.dumps(message | {"given": list(range(1, 33))}), 4096) == p.View("home", "r1", frozenset(range(1, 33)))


@pytest.mark.parametrize("name", ["0", "-1", "a", "1.5", ""])
@async_test
async def test_a_request_names_its_command_by_a_whole_number(name: str) -> None:
    async with Home() as r:
        _, epoch = await r.display_epoch()
        assert (await r.request(epoch, x_panel_command=name)).status_code == 400
        assert (await r.request(epoch, x_panel_command="4", extra=[("x-panel-command", "5")])).status_code == 400
        assert r.calls == 0


@async_test
async def test_only_a_display_that_may_act_is_told_that_it_can_name_them() -> None:
    """A display names them to no other gateway: after a rollback an older one would refuse the request for the view."""
    async with Home() as r:
        wall, viewer = [(await r.display_epoch(address))[0] for address in ("192.168.77.11", "192.168.77.13")]
        for client, told in ((wall, True), (viewer, None)):
            await client.send(leave(to=ROOM))
            assert of_type(client.drain(), "snapshot")[-1].get("given") is told


# --- devices ---------------------------------------------------------------------------------


async def away(display: Wall) -> None:
    await display.client.send(leave(to="home"))


@pytest.mark.parametrize("late", [False, True])
@async_test
async def test_what_waits_for_a_scene_goes_out_up_to_five_seconds_later(late: bool, caplog: pytest.LogCaptureFixture) -> None:
    async with house() as h:
        display = await wall(h)
        await display.give((LAMP, "set", ON), (GROUP, "set", ON))
        await h.clock.advance(3)
        await display.give((FAN, "set", ON))
        assert sent(h) == [LAMP]
        await away(display)
        await answer(h, LAMP)
        assert sent(h) == [LAMP, GROUP]
        await h.clock.advance(DEVICE_SECONDS - (0 if late else 0.1))
        if not late:
            await answer(h, GROUP)
        assert sent(h) == [LAMP, GROUP] + ([] if late else [FAN])
        assert notes(caplog) == (["light group, timeout", "fan, stale_epoch_at_dispatch"] if late else [])


@pytest.mark.parametrize("command", [(LOCK, "unlock"), (LOCK, "lock"), (DOOR, "open_door")])
@async_test
async def test_no_door_and_no_lock_moves_for_somebody_who_has_left(command: Any, caplog: pytest.LogCaptureFixture) -> None:
    async with house(GARAGE_ROOM) as h:
        if command[1] == "lock":
            h.ha.states[LOCK] = "unlocked"
        display = await wall(h, view=GARAGE_ROOM)
        await display.give((LAMP, "set", ON), command)
        await away(display)
        # It is known now, and nobody else has to wait for it with that door.
        assert notes(caplog) == [("door" if command[0] == DOOR else "lock") + ", stale_epoch_at_dispatch"]
        other = await wall(h, SECOND, view=GARAGE_ROOM)
        await other.give(command)
        assert sent(h) == [LAMP, command[0]]
        await answer(h, LAMP)
        await h.clock.advance(1)
        assert sent(h) == [LAMP, command[0]]


@async_test
async def test_a_shades_stop_goes_out_later_than_a_movement_would() -> None:
    async with house() as h:
        display = await wall(h)
        await display.give((LAMP, "set", ON), (SCENE, "activate"))
        await away(display)
        await h.clock.advance(4.9)
        await answer(h, LAMP)
        assert sent(h) == [LAMP, SCENE]
        await h.clock.advance(1)
        await answer(h, SCENE)
        assert sent(h) == [LAMP, SCENE]
    async with house() as h:
        display = await wall(h)
        await display.give((LAMP, "set", ON), (SCENE, "activate"), (SHADE, "shade_stop"))
        await away(display)
        await h.clock.advance(4.9)
        await answer(h, LAMP)
        await h.clock.advance(1)
        await answer(h, SCENE)
        assert sent(h) == [LAMP, SCENE, SHADE], "or the scene would leave it moving"


@pytest.mark.parametrize("end", ["link", "house"])
@async_test
async def test_a_device_command_ends_with_the_link_and_with_the_connection_to_ha(end: str) -> None:
    async with house() as h:
        display = await wall(h)
        await display.give((LAMP, "set", ON), (GROUP, "set", ON))
        await away(display)
        if end == "link":
            await display.client.disconnect()
            await answer(h, LAMP)
        else:
            h.ha.connections[0].drop()
            await h.clock.advance(4)
            assert h.gateway.upstream.available
        await h.clock.advance(0.5)
        assert sent(h) == [LAMP]


@async_test
async def test_its_view_stays_subscribed_until_the_line_is_empty() -> None:
    async with house() as h:
        display = await wall(h)
        await display.give((LAMP, "set", ON), (GROUP, "set", ON))
        await away(display)
        assert GROUP in h.gateway.upstream.subscribed and SPARE in h.gateway.upstream.subscribed
        await answer(h, LAMP)
        await answer(h, GROUP)
        await h.clock.advance(0)
        assert GROUP not in h.gateway.upstream.subscribed


@async_test
async def test_a_refusal_after_leaving_is_logged_without_a_name(caplog: pytest.LogCaptureFixture) -> None:
    async with house() as h:
        display = await wall(h)
        await display.give((LAMP, "set", ON))
        await answer(h, LAMP, success=False)
        assert not notes(caplog), "whoever is still there reads it"
        await display.give((SHADE, "shade_close"), (SPARE, "set", ON))
        await away(display)
        await answer(h, SHADE, success=False)
        await answer(h, SPARE)
        assert notes(caplog) == ["shade, service_failed"]
        assert not any(name in line for line in notes(caplog) for name in (LAMP, SHADE, "fixture"))


