"""A display that leaves while its dismissal runs, through the real gateway, with a publisher that takes its time."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
from collections.abc import Callable
from types import ModuleType
from typing import Any, Self

import pytest

from panel_gateway import card_http
from panel_gateway import notice_actions as na
from panel_gateway.card_context import CardContext
from tests.fakes import settle
from tests.harness import async_test
from tests.test_card_http import Cards, Payload, module
from tests.test_lan_controls import FIRST, SECOND
from tests.test_room_device_policy import LAMP, ROOM

SOON = 0.03
TURNS = ["toggle_pause", "next", "dismiss_if_current"]


@pytest.fixture(autouse=True)
def made_up_publisher(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(na, "SENSOR", LAMP)
    monkeypatch.setattr(na, "FIELDS", {LAMP: frozenset({"pause_resume_at", "pause_auto_resume_s", "notifications", "active_index", "paused"})})
    monkeypatch.setattr(na, "CHECK_SECONDS", 0.02)


class House(Cards):
    """It shows each command only some time after Home Assistant has taken it."""

    def __init__(self) -> None:
        super().__init__(notice=na)
        self.ha.apply_service_calls = False
        self.now = 1_900_000_000.0
        self.items = [{
            "id": f"id-{name}", "source_id": f"source-{name}", "text": f"Sample {name}", "class": "BasicTextImage",
            "priority": 50, "created_at": 1_800_000_000, "expires_at": self.now,
        } for name in "abc"]
        self.index, self.paused, self.until = 0, False, self.now
        self.publish(quiet=True)

    async def __aenter__(self) -> Self:
        await super().__aenter__()
        self.publisher = asyncio.create_task(self.follow())
        return self

    async def __aexit__(self, *exc: object) -> None:
        self.publisher.cancel()
        await super().__aexit__(*exc)

    @property
    def commands(self) -> list[str]:
        return [call["service_data"]["command"] for call in self.ha.service_calls]

    @property
    def names(self) -> str:
        return "".join(str(item["text"])[-1] for item in self.items)

    def publish(self, *, quiet: bool = False) -> None:
        rows = [{**item, "dismiss_key": hashlib.sha256(str(item["id"]).encode()).hexdigest()} for item in self.items]
        state = f"{len(rows)} notification{'' if len(rows) == 1 else 's'}"
        shown = {"notifications": rows, "active_index": self.index, "paused": self.paused, "pause_auto_resume_s": 600.0,
                 "pause_resume_at": self.until if self.paused else None}
        self.ha.states[LAMP] = state
        self.ha.attributes[LAMP] = {**self.ha.attributes[LAMP], **shown}
        if not quiet:
            self.ha.push_raw_event({"c": {LAMP: {"+": {"s": state, "a": shown}}}})

    def toggle(self) -> None:
        self.paused = not self.paused
        self.until += 1

    async def follow(self) -> None:
        done = 0
        while True:
            await asyncio.sleep(0.005)
            if len(self.commands) == done:
                continue
            command = self.commands[done]
            done += 1
            await asyncio.sleep(SOON)
            if command == "toggle_pause":
                self.toggle()
            elif command == "next":
                self.index = (self.index + 1) % len(self.items)
            elif command == "dismiss_if_current" and self.paused:
                del self.items[self.index]
                self.index %= len(self.items)
            self.publish()

    async def sent(self, count: int) -> None:
        async with asyncio.timeout(5):
            while len(self.commands) < count:
                await asyncio.sleep(0)

    def clear(self, epoch: int, address: str = FIRST) -> asyncio.Task[Any]:
        body = {"op": "clear", "text": "Sample b", "createdAt": 1_800_000_000}
        return asyncio.create_task(self.request(epoch, address=address, raw=json.dumps({"name": "notice", "body": body}).encode()))


async def link(house: House, client: Any, request: asyncio.Task[Any]) -> None:
    await client.disconnect()


async def page(house: House, client: Any, request: asyncio.Task[Any]) -> None:
    """The request goes with the page, and a server may end it for that, also while the pause is given back."""
    await client.disconnect()
    request.cancel()
    await settle()
    request.cancel()


@pytest.mark.parametrize("leave", [link, page])
@pytest.mark.parametrize("after", [1, 2, 3])
@async_test
async def test_the_displays_turn_again_however_the_one_that_asked_leaves(after: int, leave: Callable[..., Any]) -> None:
    async with House() as r:
        client, epoch = await r.display_epoch()
        _, other = await r.display_epoch(SECOND)
        request = r.clear(epoch)
        await r.sent(after)
        await leave(r, client, request)
        # Until the pause is given back, another display would take it for one that somebody set.
        await settle()
        assert (await r.clear(other, SECOND)).status_code == 429
        with contextlib.suppress(asyncio.CancelledError):
            assert (await request).status_code == 504
        async with asyncio.timeout(5):
            while r.paused or r.commands.count("toggle_pause") < 2:
                await asyncio.sleep(0.01)
        # Nothing else goes out once the display has left.
        assert r.commands == [*TURNS[:after], "toggle_pause"]
        assert r.names == ("ac" if after == 3 else "abc")
        async with asyncio.timeout(5):
            while (reply := await r.clear(other, SECOND)).status_code == 429:
                await asyncio.sleep(0.01)
        assert reply.status_code == (409 if after == 3 else 200) and r.paused is False


@pytest.mark.parametrize("after", [1, 2, 3])
@async_test
async def test_a_display_that_opens_a_room_leaves_its_dismissal_to_the_gateway(after: int) -> None:
    async with House() as r:
        client, epoch = await r.display_epoch()
        request = r.clear(epoch)
        await r.sent(after)
        await client.send({"type": "view", "viewId": ROOM, "requestId": "leave"})
        reply = await request
        assert reply.status_code == 200 and reply.json()["confirmed"] is True
        assert (r.commands, r.names, r.paused) == ([*TURNS, "toggle_pause"], "ac", False)


@pytest.mark.parametrize("already", [False, True])
@async_test
async def test_the_connection_to_home_assistant_may_be_a_new_one_by_then(
    already: bool, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(card_http, "_SETTLE_SECONDS", 3)
    async with House() as r:
        client, epoch = await r.display_epoch()
        request = r.clear(epoch)
        await r.sent(2)
        if already:  # the pause is about to be given back
            await link(r, client, request)
            await r.sent(3)
        peek, asked = r.gateway.upstream.peek, 0

        def count(entities: frozenset[str], generation: int) -> Any:
            nonlocal asked
            asked += 1
            return peek(entities, generation)

        monkeypatch.setattr(r.gateway.upstream, "peek", count)
        r.ha.up = False
        r.ha.connections[0].drop()
        async with asyncio.timeout(5):
            while asked < 3:
                await asyncio.sleep(0.01)
        # Nobody answers, so nothing is sent, and it goes on asking.
        assert not request.done() and r.gateway.upstream.available is False
        assert r.commands.count("toggle_pause") == (2 if already else 1)
        r.ha.up = True
        await r.clock.advance(5)
        assert (await request).status_code == 504
        assert r.commands == ["toggle_pause", "next", "toggle_pause"] and r.paused is False
        assert not caplog.records, "it has seen on the new one that the displays turn"


@async_test
async def test_a_dismissal_that_takes_too_long_still_gives_the_pause_back(monkeypatch: pytest.MonkeyPatch) -> None:
    async def for_ever(ctx: Any, token: str) -> Payload:
        await asyncio.Event().wait()
        return {}

    monkeypatch.setattr(na, "_dismiss", for_ever)
    monkeypatch.setattr(card_http, "_REQUEST_SECONDS", 0.3)
    async with House() as r:
        _, epoch = await r.display_epoch()
        assert (await r.clear(epoch)).status_code == 504
        assert r.commands == ["toggle_pause", "next", "toggle_pause"] and r.paused is False


@async_test
async def test_a_confirmed_dismissal_is_told_before_a_slow_publisher_shows_the_rotation(monkeypatch: pytest.MonkeyPatch) -> None:
    assert card_http._REQUEST_SECONDS + card_http._REPLY_SECONDS < 16, "the display gives up then (client, card-actions.ts)"
    monkeypatch.setattr(card_http, "_REPLY_SECONDS", 0.1)
    async with House() as r:
        _, epoch = await r.display_epoch()
        request = r.clear(epoch)
        await r.sent(3)
        toggle = r.toggle
        monkeypatch.setattr(r, "toggle", lambda: None)
        reply = await request
        assert reply.status_code == 200 and reply.json()["confirmed"] is True
        assert r.names == "ac" and r.paused is True
        assert (await r.clear(epoch)).status_code == 429, "the pause is still to be given back"
        toggle()
        r.publish()
        async with asyncio.timeout(5):
            while (await r.clear(epoch)).status_code == 429:
                await asyncio.sleep(0.01)
        assert r.commands == [*TURNS, "toggle_pause"] and r.paused is False


@async_test
async def test_a_pause_that_cannot_be_given_back_is_logged_without_names(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(card_http, "_SETTLE_SECONDS", 0.2)
    async with House() as r:
        client, epoch = await r.display_epoch()
        _, other = await r.display_epoch(SECOND)
        request = r.clear(epoch)
        await r.sent(1)
        r.publisher.cancel()
        monkeypatch.setattr(r.ha, "attributes", {})  # nobody knows what the publisher shows
        await link(r, client, request)
        with caplog.at_level(logging.WARNING, logger="panel_gateway.card_http"):
            assert (await request).status_code == 504
        assert r.commands == ["toggle_pause"]
        assert [record.getMessage() for record in caplog.records] == ["nothing given back card=notice kind=TimeoutError"]
        assert (await r.clear(other, SECOND)).status_code != 429, "the turn is free again"


@async_test
async def test_only_what_a_card_declares_outlives_its_display_and_it_sees_no_view() -> None:
    seen: list[str] = []

    async def give_back(ctx: CardContext) -> None:
        after = ctx.afterwards()
        assert not ctx.valid() and after.valid()
        assert not after.states and not after.attributes and not after.owes
        for held, code in ((ctx, "unavailable"), (after, "rejected")):
            with pytest.raises(ValueError, match=code):
                await held.call("light", "turn_on", LAMP, {"brightness": 40})
            with pytest.raises(ValueError, match=code):
                await held.call("script", "other_relay", None, {})
        with pytest.raises(ValueError, match="unavailable"):
            await ctx.peek(frozenset({LAMP}))
        assert (await after.peek(frozenset({LAMP})))[LAMP][0] == "on"
        await after.call("script", "fixture_relay", None, {"command": "back", "payload": "{}"})
        seen.append("back")

    async def take(ctx: CardContext, body: Payload) -> Payload:
        ctx.owe(give_back)
        return {}

    declared, silent = module(take), module(take)
    declared.RETURNS = frozenset({("script", "fixture_relay")})
    declared.SERVICES |= {("script", "other_relay")}
    async with Cards(board=declared) as r:
        _, epoch = await r.display_epoch()
        assert (await r.request(epoch)).status_code == 200
        assert seen == ["back"] and [call["service"] for call in r.ha.service_calls] == ["fixture_relay"]
    async with Cards(board=silent) as r:
        _, epoch = await r.display_epoch()
        assert (await r.request(epoch)).status_code == 422, "a card that declares nothing cannot promise to"
        assert not r.ha.service_calls


def test_a_card_can_only_give_back_through_its_own_services() -> None:
    other = module()
    other.RETURNS = frozenset({("script", "another_relay")})
    with pytest.raises(ValueError, match="invalid card declaration"):
        Cards(board=other)
    assert isinstance(other, ModuleType)
