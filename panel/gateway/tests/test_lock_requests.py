"""A lock command made on one panel reads the same on every admitted display (OP1449)."""

from __future__ import annotations

import random
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from typing import Any

import pytest

from panel_gateway import connected
from panel_gateway.entry_locks import FAILURE_LIMIT, HOUSE_WAIT, REQUEST_LIMIT
from panel_gateway.gateway import Gateway
from panel_gateway.lan_controls import compile_lan_controls
from panel_gateway.server import create_app
from tests.fakes import PanelClient
from tests.harness import async_test
from tests.test_entry_commands import DOOR, LOCK, entries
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
_BACK = "lock.fixture_back"
_SIDE = "rooms/driveway-garage"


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

    async def press(self, op: str, request: str = "first", entity: str | None = None) -> None:
        key = self.key if entity is None else grant(entity, "home")["key"]
        await self.client.send({
            "type": "command", "requestId": request, "epoch": self.epoch, "actionId": f"{key}.{op}", "args": {},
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
async def panels(state: str = "locked", *, helper: bool = True, queue: int = 8) -> AsyncIterator[Panels]:
    data = entries()
    if helper:
        data["views"]["home"].append({
            "id": grant(_HELPER, "home")["key"], "entity": _HELPER, "group": "locks", "label": "Request", "attributes": [],
        })
    data["views"][_SIDE].append({
        "id": grant(LOCK, _SIDE)["key"], "entity": LOCK, "group": "doors", "label": "Fixture entry", "attributes": [],
    })
    data["views"]["home"].append({
        "id": grant(_BACK, "home")["key"], "entity": _BACK, "group": "locks", "label": "Fixture back", "attributes": [],
    })
    private = approval() | {"power_grants": [], "level_grants": [], "entry_grants": [
        grant(LOCK, "home"), grant(LOCK, _SIDE), grant(_BACK, "home"), grant(DOOR, "home"),
    ]}
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(connected, "_ENTRY_LOCK_EXPECTATIONS", {LOCK: "locked"})
        patch.setattr(connected, "_ENTRY_LOCK_PENDING", {LOCK: _HELPER})
        h = LanHarness(compile_lan_controls(data, identities(), private))
    h.gateway.config = replace(h.config, limits=replace(h.config.limits, command_queue=queue))
    h.ha.states.update({LOCK: state, _BACK: "locked", DOOR: "closed", **({_HELPER: "idle"} if helper else {})})
    h.ha.attributes[DOOR] = {"device_class": "garage"}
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
async def test_silence_reads_as_waiting_for_as_long_as_the_house_waits() -> None:
    async with panels() as shown:
        await shown.shown[0].press("unlock")
        passed = 0
        for at, word in ((9, "unlocking"), (11, "unlocking"), (59, "unlocking"), (61, "error")):
            await shown.wait(at - passed)
            passed = at
            assert shown.everywhere("locked", word), f"after {at} s"
        # The command itself keeps its own limit and its own answer.
        assert shown.shown[0].results == ["accepted", "error"]
        assert len(shown.h.ha.service_calls) == 1


@async_test
async def test_a_late_success_never_shows_a_failure() -> None:
    async with panels() as shown:
        await shown.shown[0].press("unlock")
        seen = set()
        for second in range(120):
            if second == 30:
                shown.h.ha.set_state(LOCK, "unlocked")
            await shown.wait(1)
            seen |= {display.reads for display in shown.shown}
        assert seen == {("locked", "unlocking"), ("unlocked", None)}


@async_test
async def test_an_answer_that_says_no_is_an_error_at_once() -> None:
    async with panels() as shown:
        shown.h.ha.hold_acks = True
        await shown.shown[0].press("unlock")
        await shown.wait(1)
        assert shown.everywhere("locked", "unlocking")
        (conn, message), = shown.h.ha._held
        conn.push({"id": message["id"], "type": "result", "success": False, "error": {"code": "home_assistant_error"}})
        await shown.wait(0)
        assert shown.shown[0].results == ["error"]
        assert shown.everywhere("locked", "error")


@async_test
async def test_a_service_answer_that_never_comes_is_silence() -> None:
    async with panels() as shown:
        shown.h.ha.hold_acks = True
        await shown.shown[0].press("unlock")
        await shown.wait(HOUSE_WAIT - 1)
        assert shown.shown[0].results == ["error"]
        assert shown.everywhere("locked", "unlocking")
        await shown.wait(1)
        assert shown.everywhere("locked", "error")


@async_test
async def test_a_request_that_fails_reads_error_everywhere_until_the_lock_changes() -> None:
    async with panels() as shown:
        await shown.shown[0].press("unlock")
        await shown.wait(HOUSE_WAIT)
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
        await shown.wait(HOUSE_WAIT)
        assert shown.everywhere("locked", "error")
        await shown.shown[1].press("unlock", "second")
        await shown.wait(0)
        assert shown.everywhere("locked", "unlocking")
        await shown.wait(HOUSE_WAIT)
        assert shown.everywhere("locked", "error")
        await shown.wait(FAILURE_LIMIT - 1)
        assert shown.everywhere("locked", "error")
        await shown.wait(1)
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


@pytest.mark.parametrize("state", ["jammed", "unknown"])
@pytest.mark.parametrize(("op", "arrives"), [("lock", "locked"), ("unlock", "unlocked")])
@async_test
async def test_a_lock_that_may_stand_either_way_goes_either_way(state: str, op: str, arrives: str) -> None:
    async with panels() as shown:
        shown.h.ha.set_state(LOCK, state)
        await shown.wait(1)
        await shown.shown[0].press(op)
        await shown.wait(1)
        assert [(call["service"], call["target"]) for call in shown.h.ha.service_calls] == [(op, {"entity_id": LOCK})]
        assert shown.shown[0].results == ["accepted"], "sent is not done"
        # Its own reading stays: a jam is more than a request.
        assert shown.everywhere("jammed" if state == "jammed" else None, None)
        shown.h.ha.set_state(LOCK, arrives, "ctx-the-command")
        await shown.wait(1)
        assert shown.everywhere(arrives, None)
        assert shown.shown[3].results == []


@async_test
async def test_a_lock_that_stays_jammed_takes_another_try_from_any_control_display() -> None:
    async with panels() as shown:
        shown.h.ha.set_state(LOCK, "jammed")
        await shown.wait(1)
        await shown.shown[0].press("lock")
        await shown.wait(1)
        await shown.shown[1].press("unlock", "soon")
        await shown.wait(0)
        assert shown.shown[1].results == ["rejected"], "one command at a time"
        await shown.wait(11)
        assert shown.shown[0].results == ["accepted", "error"], "never claimed"
        await shown.shown[1].press("unlock", "again")
        await shown.shown[3].press("lock", "viewer")
        await shown.wait(1)
        assert [call["service"] for call in shown.h.ha.service_calls] == ["lock", "unlock"]
        assert shown.shown[3].results == ["rejected"]
        assert shown.everywhere("jammed", None)


@pytest.mark.parametrize("op", ["lock", "unlock"])
@async_test
async def test_a_lock_that_cannot_be_reached_is_sent_nothing(op: str) -> None:
    async with panels() as shown:
        shown.h.ha.set_state(LOCK, "unavailable")
        await shown.wait(1)
        await shown.shown[0].press(op)
        await shown.wait(1)
        assert shown.shown[0].results == ["rejected"]
        assert not shown.h.ha.service_calls


@async_test
async def test_after_a_failure_a_lock_can_be_asked_for_the_state_it_reports() -> None:
    async with panels() as shown:
        await shown.shown[0].press("unlock")
        await shown.wait(HOUSE_WAIT)
        assert shown.everywhere("locked", "error")
        # Back to locked, which HA reports already. The failure ends everywhere, and nobody claims more.
        await shown.shown[1].press("lock", "back")
        await shown.wait(1)
        assert [call["service"] for call in shown.h.ha.service_calls] == ["unlock", "lock"]
        assert shown.shown[1].results == ["accepted"]
        assert shown.everywhere("locked", None)
        await shown.wait(11)
        assert shown.shown[1].results == ["accepted", "error"]
        assert shown.everywhere("locked", None)
        # With no failure left, the same press is refused again.
        await shown.shown[1].press("lock", "twice")
        await shown.wait(1)
        assert shown.shown[1].results == ["accepted", "error", "rejected"]
        assert len(shown.h.ha.service_calls) == 2
        # Somebody opens the door by hand soon after. That is no failed request.
        shown.h.ha.set_state(LOCK, "unlocked")
        await shown.wait(1)
        assert shown.everywhere("unlocked", None)
        await shown.wait(HOUSE_WAIT)
        assert shown.everywhere("unlocked", None)


@async_test
async def test_a_failed_way_back_is_no_success() -> None:
    async with panels() as shown:
        await shown.shown[0].press("unlock")
        await shown.wait(HOUSE_WAIT)
        shown.h.ha.hold_acks = True
        await shown.shown[0].press("lock", "back")
        await shown.wait(1)
        (conn, message), = shown.h.ha._held
        conn.push({"id": message["id"], "type": "result", "success": False, "error": {"code": "home_assistant_error"}})
        await shown.wait(1)
        assert shown.shown[0].results == ["accepted", "error", "error"]
        assert shown.everywhere("locked", "error")


@async_test
async def test_a_stuck_request_helper_never_blocks_another_try() -> None:
    async with panels("unlocked") as shown:
        # The house automation ended early. Its helper reads "locking" from now on, whatever happens.
        await shown.helper("locking", 1_800_000_000)
        assert shown.everywhere("unlocked", "locking")
        for attempt, wait in enumerate((12, HOUSE_WAIT, FAILURE_LIMIT + 1)):
            before = len(shown.h.ha.service_calls)
            await shown.shown[0].press("lock", f"try-{attempt}")
            await shown.wait(wait)
            assert len(shown.h.ha.service_calls) == before + 1
            assert shown.shown[0].results[-2:] == ["accepted", "error"]
        await shown.shown[0].press("lock", "last")
        await shown.wait(1)
        shown.h.ha.set_state(LOCK, "locked", "ctx-the-command")
        await shown.wait(1)
        assert shown.everywhere("locked", None)


async def _queued(shown: Panels) -> None:
    """The first display asks for another lock, HA does not answer, and its next command waits."""
    shown.h.ha.hold_acks = True
    await shown.shown[0].press("unlock", "busy", _BACK)
    await shown.wait(0)
    await shown.shown[0].press("unlock", "waits")
    await shown.wait(0)
    assert shown.everywhere("locked", None), "nothing was asked of this lock yet"
    assert [call["target"] for call in shown.h.ha.service_calls] == [{"entity_id": _BACK}]


async def _never_shown(shown: Panels) -> None:
    """No display ever reads a request for the lock, and HA never gets one."""
    for _ in range(int(REQUEST_LIMIT) + 5):
        await shown.wait(1)
        assert shown.everywhere("locked", None)
    assert [call["target"] for call in shown.h.ha.service_calls if call["target"] == {"entity_id": LOCK}] == []


@async_test
async def test_a_queued_command_shows_only_once_it_is_sent() -> None:
    async with panels() as shown:
        await _queued(shown)
        shown.h.ha.release_acks()
        await shown.wait(0)
        assert shown.h.ha.service_calls[-1]["target"] == {"entity_id": LOCK}
        assert shown.everywhere("locked", "unlocking")


@async_test
async def test_a_display_that_leaves_before_its_command_is_sent_leaves_no_request() -> None:
    async with panels() as shown:
        await _queued(shown)
        gone = shown.shown.pop(0)
        await gone.client.disconnect()
        shown.h.ha.release_acks()
        await _never_shown(shown)


@async_test
async def test_a_full_queue_leaves_no_request() -> None:
    async with panels(queue=1) as shown:
        shown.h.ha.hold_acks = True
        await shown.shown[0].press("unlock", "busy", _BACK)
        await shown.wait(0)
        await shown.shown[0].press("open_door", "waits", DOOR)
        await shown.shown[0].press("unlock", "full")
        await shown.wait(0)
        assert shown.shown[0].results == ["rejected"]
        assert shown.h.gateway.denials["command_queue_full"] == 1
        await _never_shown(shown)


@pytest.mark.parametrize("why", ["moved", "gone", "unsent"])
@async_test
async def test_a_command_refused_before_it_is_sent_leaves_no_request(why: str) -> None:
    async with panels() as shown:
        await _queued(shown)
        if why == "unsent":
            # The last check, inside the call itself.
            shown.h.gateway.upstream.entity_ids -= {LOCK}
        else:
            shown.h.ha.set_state(LOCK, "jammed" if why == "moved" else "unavailable")
            await shown.wait(0)
        shown.h.ha.release_acks()
        await shown.wait(0)
        assert shown.shown[0].results == ["accepted", "rejected"]
        if why != "unsent":
            shown.h.ha.set_state(LOCK, "locked")
        await _never_shown(shown)


@pytest.mark.parametrize(("given", "now"), [("jammed", "unlocked"), ("jammed", "unknown"), ("unknown", "locked")])
@async_test
async def test_a_command_is_only_for_the_state_it_was_given_on(given: str, now: str) -> None:
    async with panels() as shown:
        shown.h.ha.set_state(LOCK, given)
        await shown.wait(1)
        shown.h.ha.hold_acks = True
        await shown.shown[0].press("unlock", "busy", _BACK)
        await shown.wait(0)
        await shown.shown[0].press("lock" if now == "unlocked" else "unlock", "waits")
        await shown.wait(0)
        shown.h.ha.set_state(LOCK, now)
        await shown.wait(0)
        shown.h.ha.release_acks()
        await shown.wait(1)
        assert shown.shown[0].results == ["accepted", "rejected"]
        assert [call["target"] for call in shown.h.ha.service_calls] == [{"entity_id": _BACK}]


@async_test
async def test_a_gateway_that_stops_with_a_queued_command_leaves_no_request() -> None:
    async with panels() as shown:
        await _queued(shown)
        await shown.h.gateway.stop()
        await _never_shown(shown)


@async_test
async def test_a_request_outlives_the_display_that_made_it() -> None:
    async with panels() as shown:
        await shown.shown[0].press("unlock")
        await shown.wait(1)
        gone = shown.shown.pop(0)
        await gone.client.disconnect()
        await shown.wait(HOUSE_WAIT - 2)
        assert shown.everywhere("locked", "unlocking")
        await shown.wait(1)
        assert shown.everywhere("locked", "error")


@async_test
async def test_a_connection_lost_during_a_request_is_silence_not_success() -> None:
    async with panels() as shown:
        await shown.shown[0].press("unlock")
        await shown.wait(1)
        shown.h.ha.go_down()
        await shown.wait(5)
        shown.h.ha.up = True
        await shown.wait(40)
        assert shown.shown[0].results == ["accepted", "error"]
        assert shown.everywhere("locked", "unlocking")
        await shown.wait(HOUSE_WAIT - 46)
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
        await shown.wait(HOUSE_WAIT)
        assert shown.everywhere("locked", "error"), "the panel gave up while the wall still waits"
        await shown.helper("error", now + 65)
        assert shown.everywhere("locked", "error")
        shown.h.ha.set_state(LOCK, "unlocked")
        await shown.wait(1)
        assert shown.everywhere("unlocked", None)
