"""A lock command made on one panel reads the same on every admitted display (OP1449)."""

from __future__ import annotations

import random
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import pytest

from panel_gateway import connected
from panel_gateway.entry_locks import FAILURE_LIMIT, REQUEST_LIMIT
from panel_gateway.gateway import Gateway
from panel_gateway.lan_controls import compile_lan_controls
from panel_gateway.server import create_app
from tests.fakes import PanelClient
from tests.harness import async_test
from tests.test_entry_commands import LOCK, entries
from tests.test_lan_controls import (
    FIRST,
    READER,
    SECOND,
    LanHarness,
    approval,
    identities,
)
from tests.test_room_device_policy import grant

_HELPER = "input_select.fixture_front_pending"
_SIDE = "rooms/driveway-garage"
_LOCK_TIMEOUT = 10


class Display:
    """What one display has been sent."""

    def __init__(self, client: PanelClient, key: str) -> None:
        self.client, self.key = client, key
        self.model: dict[str, Any] = {}
        self.epoch = 0
        self.results: list[str] = []

    async def read(self) -> None:
        for message in self.client.drain():
            if message["type"] == "heartbeat":
                await self.client.send(message)
            elif message["type"] == "snapshot":
                self.model, self.epoch = dict(message["model"]), message["epoch"]
            elif message["type"] == "diff":
                self.model = {k: v for k, v in (self.model | message["changes"]).items() if k not in message["removed"]}
            elif message["type"] == "result":
                self.results.append(message["status"])

    async def press(self, op: str, request: str = "first") -> None:
        await self.client.send({
            "type": "command", "requestId": request, "epoch": self.epoch, "actionId": f"{self.key}.{op}", "args": {},
        })

    @property
    def reads(self) -> tuple[object, object]:
        row = self.model[self.key]
        return row["state"], row.get("pending")


class Panels:
    """Two control displays on Home, a room page and a viewer, on one gateway."""

    def __init__(self, h: LanHarness) -> None:
        self.h = h
        self.shown: list[Display] = []

    async def open(self) -> None:
        for address, view in ((FIRST, "home"), (SECOND, "home"), (SECOND, _SIDE), (READER, "home")):
            self.shown.append(Display(await self.h.display(address, view), grant(LOCK, view)["key"]))
        await self.wait(0)

    async def wait(self, seconds: float) -> None:
        await self.h.clock.advance(0)
        for _ in range(int(seconds)):
            await self.h.clock.advance(1)
            for display in self.shown:
                await display.read()
        for display in self.shown:
            await display.read()

    async def helper(self, word: str, at: int) -> None:
        self.h.ha.states[_HELPER] = word
        self.h.ha.push_raw_event({"c": {_HELPER: {"+": {"s": word, "lc": at}}}})
        await self.wait(0)

    def everywhere(self, *reads: object) -> bool:
        return {display.reads for display in self.shown} == {reads}


@asynccontextmanager
async def panels(state: str = "locked", *, helper: bool = True) -> AsyncIterator[Panels]:
    data = entries()
    if helper:
        data["views"]["home"].append({
            "id": grant(_HELPER, "home")["key"], "entity": _HELPER, "group": "locks", "label": "Request", "attributes": [],
        })
    data["views"][_SIDE].append({
        "id": grant(LOCK, _SIDE)["key"], "entity": LOCK, "group": "doors", "label": "Fixture entry", "attributes": [],
    })
    private = approval() | {"power_grants": [], "level_grants": [], "entry_grants": [grant(LOCK, "home"), grant(LOCK, _SIDE)]}
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(connected, "_ENTRY_LOCK_EXPECTATIONS", {LOCK: "locked"})
        patch.setattr(connected, "_ENTRY_LOCK_PENDING", {LOCK: _HELPER})
        h = LanHarness(compile_lan_controls(data, identities(), private))
    h.ha.states.update({LOCK: state, **({_HELPER: "idle"} if helper else {})})
    async with h:
        shown = Panels(h)
        await shown.open()
        assert shown.everywhere(state, None)
        yield shown


@pytest.mark.parametrize("helper", [True, False])
@pytest.mark.parametrize(("op", "stands", "word", "arrives"), [
    ("unlock", "locked", "unlocking", "unlocked"), ("lock", "unlocked", "locking", "locked"),
])
@async_test
async def test_a_request_shows_on_every_display_until_the_lock_arrives(
    op: str, stands: str, word: str, arrives: str, helper: bool,
) -> None:
    async with panels(stands, helper=helper) as shown:
        shown.h.ha.hold_acks = True
        await shown.shown[0].press(op)
        await shown.wait(0)
        assert shown.everywhere(stands, word), "at once, before HA has answered"
        shown.h.ha.release_acks()
        await shown.wait(3)
        assert shown.everywhere(stands, word)
        context = "ctx-the-command"
        shown.h.ha.set_state(LOCK, arrives, context)
        await shown.wait(1)
        assert shown.everywhere(arrives, None)
        await shown.wait(REQUEST_LIMIT + 61)
        assert shown.everywhere(arrives, None)
        assert len(shown.h.ha.service_calls) == 1
        assert all(display.results == [] for display in shown.shown[1:])


@async_test
async def test_a_request_that_fails_reads_error_everywhere_until_the_lock_changes() -> None:
    async with panels() as shown:
        await shown.shown[0].press("unlock")
        await shown.wait(_LOCK_TIMEOUT - 1)
        assert shown.everywhere("locked", "unlocking")
        await shown.wait(2)
        assert shown.shown[0].results == ["accepted", "error"]
        assert shown.everywhere("locked", "error")
        for state in ("unavailable", "locked"):  # An outage moves nothing.
            shown.h.ha.set_state(LOCK, state)
            await shown.wait(5)
        assert shown.everywhere("locked", "error")
        shown.h.ha.set_state(LOCK, "unlocked")
        await shown.wait(1)
        assert shown.everywhere("unlocked", None)
        shown.h.ha.set_state(LOCK, "locked")
        await shown.wait(1)
        assert shown.everywhere("locked", None)
        assert len(shown.h.ha.service_calls) == 1, "nothing is ever tried again"


@async_test
async def test_a_failure_ends_with_a_new_request_or_by_its_limit() -> None:
    async with panels() as shown:
        await shown.shown[0].press("unlock")
        await shown.wait(_LOCK_TIMEOUT + 1)
        assert shown.everywhere("locked", "error")
        await shown.shown[1].press("unlock", "second")
        await shown.wait(0)
        assert shown.everywhere("locked", "unlocking")
        await shown.wait(_LOCK_TIMEOUT + 1)
        assert shown.everywhere("locked", "error")
        await shown.wait(FAILURE_LIMIT - 60)
        assert shown.everywhere("locked", "error")
        await shown.wait(121)  # Each display is sent the time-driven change at its next minute.
        assert shown.everywhere("locked", None)


@async_test
async def test_a_refused_press_or_a_viewer_shows_nothing() -> None:
    async with panels() as shown:
        await shown.shown[0].press("lock")  # It is already locked.
        await shown.shown[3].press("unlock")
        await shown.wait(1)
        assert shown.everywhere("locked", None)
        assert (shown.shown[0].results, shown.shown[3].results) == (["rejected"], ["rejected"])
        assert not shown.h.ha.service_calls


@async_test
async def test_a_request_outlives_the_display_that_made_it() -> None:
    async with panels() as shown:
        await shown.shown[0].press("unlock")
        await shown.wait(1)
        gone = shown.shown.pop(0)
        await gone.client.disconnect()
        await shown.wait(REQUEST_LIMIT - 5)
        assert shown.everywhere("locked", "unlocking")
        await shown.wait(65)
        assert shown.everywhere("locked", "error")


@async_test
async def test_a_connection_lost_during_a_request_is_a_failure_until_the_lock_changes() -> None:
    async with panels() as shown:
        await shown.shown[0].press("unlock")
        await shown.wait(1)
        shown.h.ha.go_down()
        await shown.wait(5)
        shown.h.ha.up = True
        await shown.wait(60)
        assert shown.shown[0].results == ["accepted", "error"]
        assert shown.everywhere("locked", "error")
        shown.h.ha.set_state(LOCK, "unlocked")
        await shown.wait(1)
        assert shown.everywhere("unlocked", None)


@async_test
async def test_a_gateway_restart_during_a_request_claims_no_success() -> None:
    async with panels() as shown:
        h = shown.h
        await shown.shown[0].press("unlock")
        await shown.wait(1)
        before = shown.shown[0].results
        for display in shown.shown:
            await display.client.disconnect()
        await h.gateway.stop()
        h.gateway = Gateway(h.config, transport=h.ha, clock=h.clock, rng=random.Random(7))
        h.app = create_app(h.gateway)
        await h.gateway.start()
        await h.clock.advance(0)
        shown.shown.clear()
        await shown.open()
        assert before == ["accepted"], "never confirmed"
        assert shown.everywhere("locked", None), "only what the lock itself reports"
        assert len(h.ha.service_calls) == 1
        h.ha.set_state(LOCK, "unlocked")
        await shown.wait(1)
        assert shown.everywhere("unlocked", None)


@async_test
async def test_the_worse_of_a_helper_and_a_panel_request_is_shown() -> None:
    async with panels() as shown:
        now = 1_800_000_000
        await shown.helper("error", now)
        assert shown.everywhere("locked", "error")
        # A new request on a panel answers the old failure. If it fails too, that is the news.
        await shown.shown[0].press("unlock")
        await shown.wait(1)
        assert shown.everywhere("locked", "unlocking")
        await shown.helper("unlocking", now + 5)
        await shown.wait(_LOCK_TIMEOUT)
        assert shown.everywhere("locked", "error"), "the panel gave up while the wall still waits"
        await shown.helper("error", now + 65)
        assert shown.everywhere("locked", "error")
        shown.h.ha.set_state(LOCK, "unlocked")
        await shown.wait(1)
        assert shown.everywhere("unlocked", None)
