"""Home's Board through the whole gateway, with the real program that keeps it. No display ever sees two lists of what comes."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from httpx2 import ASGITransport, AsyncClient, Response

from panel_gateway import board_orders
from panel_gateway.board_shown import SHOWN
from panel_gateway.card_http import mount_card_actions
from panel_gateway.config import ConfigError
from panel_gateway.connected import BOARD_PUBLISHER
from panel_gateway.lan_controls import compile_lan_controls
from tests.boardkeeper_lab import TOKEN, Boardkeeper
from tests.fakes import PanelClient
from tests.harness import ORIGIN, async_test, of_type
from tests.test_board_frame import _published
from tests.test_board_shown import FLAPS, TEXT
from tests.test_card_http import PATH
from tests.test_connected import _item
from tests.test_lan_controls import (
    FIRST,
    READER,
    SECOND,
    LanHarness,
    approval,
    config,
    identities,
)
from tests.test_room_device_policy import binding


def controls() -> Any:
    data = binding()
    data["views"]["home"].append(_item("board", BOARD_PUBLISHER, "board", label="Board"))
    return compile_lan_controls(data, identities(), approval())


class Wall(LanHarness):
    def __init__(self, lab: Boardkeeper) -> None:
        super().__init__(controls(), card_actions=True, board_url=lab.url, board_token=lambda: TOKEN)
        self.lab = lab
        self.early: dict[int, list[dict[str, Any]]] = {}  # what each display was told as it came
        self.ha.states[BOARD_PUBLISHER] = "ok"
        self.ha.attributes[BOARD_PUBLISHER] = _published(sleeping=False, queue_sequence=[{"seq": 1, "source": "weather_schedule", "zone": "pending"}])
        keeper = self.gateway.keeper
        assert keeper
        keeper.wall = lambda: lab.now
        mount_card_actions(self.app, self.gateway, {"board": board_orders.for_home(self.config.policy, keeper)})


    async def open(self, address: str) -> tuple[PanelClient, int]:
        client = await self.display(address, view="home")
        self.early[id(client)] = messages = client.drain()
        return client, of_type(messages, "snapshot")[-1]["epoch"]

    async def until(self, client: PanelClient, seen: Callable[[dict[str, Any]], bool]) -> dict[str, Any]:
        """The Board as the display has it, once it is as the test says. The line to the program is a real one, so it takes real time."""
        for _ in range(200):
            await self.clock.advance(0.05)  # changes so close to each other go out together, a little later
            for message in (*self.early.pop(id(client), ()), *client.drain()):
                changes = message.get("model") or message.get("changes") or {}
                if "board" in changes and seen(changes["board"]):
                    row: dict[str, Any] = changes["board"]
                    return row
            await asyncio.sleep(0.01)
        raise AssertionError("the display never saw that")

    async def tap(self, epoch: int, address: str = FIRST, **body: Any) -> Response:
        head = {
            "origin": ORIGIN, "sec-fetch-site": "same-origin", "content-type": "application/json", "x-panel-epoch": str(epoch), "x-forwarded-for": address,
        }
        async with AsyncClient(transport=ASGITransport(app=self.app), base_url=ORIGIN) as client:
            return await client.post(PATH, content=json.dumps({"name": "board", "body": body}), headers=head)


def source(row: dict[str, Any]) -> Any:
    return row["boardStatus"].get("source")


@async_test
async def test_every_display_sees_the_new_list_and_only_the_two_may_act(tmp_path: Path) -> None:
    lab = Boardkeeper(tmp_path)
    async with Wall(lab) as wall:
        client, epoch = await wall.open(FIRST)
        first = await wall.until(client, lambda row: source(row) == "School day")
        # Nothing of the other list, whatever the controller of AppDaemon says meanwhile.
        assert first["boardStatus"].keys() == {"sleeping", "plan", "expires", "source", "now"} and "sequence" not in str(first)
        viewer, glance = await wall.open(READER)
        take = next(does for text, _, does in first["boardStatus"]["plan"]["keys"] if text == "Skip this one")
        assert (await wall.tap(glance, READER, op="plan", do=take)).status_code == 403
        assert (await wall.tap(epoch, READER, op="plan", do=take)).status_code == 403 and lab.shown == "School day"

        said = await wall.tap(epoch, op="plan", do=take)
        assert said.json() == {"status": "sent", "said": "It is skipped."} and lab.shown == "Weather"
        # Everybody sees it, without another look at the program.
        for display in (client, viewer):
            assert (await wall.until(display, lambda row: source(row) == "Weather"))["boardFrame"]
        assert (await wall.tap(epoch, op="plan", do=take)).status_code == 409
        assert wall.ha.service_calls == []
    lab.close()


@async_test
async def test_a_viewer_reads_what_kinds_of_cards_come_and_not_a_word_of_them(tmp_path: Path) -> None:
    lab = Boardkeeper(tmp_path)
    async with Wall(lab) as wall:
        client, _ = await wall.open(FIRST)
        viewer, _ = await wall.open(READER)
        lab.api.message({"words": "A secret", "minutes": 30, "wait": True, "number": "1"})
        assert await _look(wall)
        row = await wall.until(client, lambda row: "A SECRET" in str(row).upper())
        assert any("birthday" in one["name"] for one in row["boardStatus"]["plan"]["rows"]) and row["boardStatus"]["plan"]["keys"]
        told = []
        glance = await wall.until(viewer, lambda row: told.append(row["boardStatus"]) or "A message" in str(row))  # type: ignore[func-returns-value]
        assert glance["boardStatus"].keys() == {"source", "sleeping", "expires", "plan"} and glance["boardStatus"]["source"] == "School day"
        assert glance["boardStatus"]["plan"]["keys"] == [] == glance["boardStatus"]["plan"]["all"]
        assert not any(word in str(told).lower() for word in ("secret", "robo", "remove", "tap a card", "'id'", "'does'", "right on time"))
        assert "Family: birthday" in str(told)
        # The flaps are there for everybody.
        assert glance["boardFrame"] == row["boardFrame"]
        lab.keeper.remove("message 1")
        lab.api.message({"words": "A secret", "minutes": 30, "number": "2"})
        assert await _look(wall)
        assert (await wall.until(viewer, lambda row: source(row) == "A message"))["boardStatus"]["plan"]["rows"][0]["name"] != "A SECRET"
        assert (await wall.until(client, lambda row: source(row).upper() == "A SECRET"))["boardStatus"]["now"]
    lab.close()


@async_test
async def test_the_picture_is_what_the_flaps_show_and_the_words_are_those_of_the_program(tmp_path: Path) -> None:
    lab = Boardkeeper(tmp_path)
    async with Wall(lab) as wall:
        wall.ha.states[SHOWN] = TEXT
        client, _ = await wall.open(FIRST)
        assert (await wall.until(client, lambda row: source(row) == "School day"))["boardFrame"] == FLAPS
        wall.ha.set_state(SHOWN, "unavailable")
        row = await wall.until(client, lambda row: row["boardFrame"] != FLAPS)
        assert source(row) == "School day" and len(row["boardFrame"]) == 132
        # Without AppDaemon's app nothing about the board is missing.
        wall.ha.set_state(BOARD_PUBLISHER, "unavailable")
        await wall.clock.advance(0)
        lab.keeper.clear()
        row = await wall.until(client, lambda row: source(row) == "An empty board") if await _look(wall) else {}
        assert row["state"] == "ok" and row["boardFrame"] == " " * 132
    lab.close()


async def _look(wall: Wall) -> bool:
    assert wall.gateway.keeper
    return bool(await wall.gateway.keeper.look())


@async_test
async def test_a_program_that_is_away_leaves_no_old_list_behind(tmp_path: Path) -> None:
    lab = Boardkeeper(tmp_path)
    lab.close()
    async with Wall(lab) as wall:
        client, epoch = await wall.open(SECOND)
        board = await wall.until(client, lambda row: True)
        assert board["boardStatus"] == {"plan": {"why": "", "keys": [], "rows": [{"name": "Unavailable", "note": ""}], "all": []}} and "boardFrame" not in board
        assert (await wall.tap(epoch, SECOND, op="read")).status_code == 503


def test_the_address_needs_its_token_and_the_controls() -> None:
    known = controls()
    good: dict[str, Any] = {"card_actions": True, "board_url": "http://board.test:8000", "board_token": lambda: TOKEN}
    assert config(known, **good).board_url
    for odd in (
        {"board_url": "https://board.test"}, {"board_url": "http://"}, {"board_url": "http://board.test/v1"}, {"board_url": "http://a:b@board.test"}, {"board_url": "http://board.test?x=1"},
        {"board_token": str}, {"board_token": lambda: "short"}, {"board_token": lambda: "with a space in it, and long"}, {"card_actions": False},
    ):
        with pytest.raises(ConfigError):
            config(known, **{**good, **odd})
    # Without an address nobody needs a token, and nothing asks.
    assert config(known).board_url == ""
