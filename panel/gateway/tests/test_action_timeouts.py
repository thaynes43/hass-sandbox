"""Action-specific confirmation windows retain correlation and never retry."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from panel_gateway.fixture import LAMP_SET, fixture_policy
from panel_gateway.lan_controls import compile_lan_controls
from panel_gateway.policy import Policy, PolicyError
from tests.harness import async_test, of_type
from tests.test_entry_commands import DOOR, LOCK, entries
from tests.test_lan_controls import LanHarness, approval, identities, statuses
from tests.test_room_device_policy import grant


@pytest.mark.parametrize("timeout", [0, -1, True, float("inf"), float("nan"), 121, "10"])
def test_confirmation_timeout_declarations_must_be_finite_positive_bounded_numbers(timeout: Any) -> None:
    base = fixture_policy()
    feature = replace(base.features["lamp"], actions=(replace(LAMP_SET, confirm_timeout=timeout),))
    with pytest.raises(PolicyError, match="^action_confirmation_timeout$"):
        Policy({"lamp": feature}, base.views, base.profiles)
    assert LAMP_SET.confirm_timeout is None


def harness() -> LanHarness:
    private = approval() | {
        "power_grants": [], "level_grants": [], "entry_grants": [grant(LOCK, "home"), grant(DOOR, "home")],
    }
    h = LanHarness(compile_lan_controls(entries(), identities(), private))
    h.ha.states.update({LOCK: "unlocked", DOOR: "closed"})
    h.ha.attributes[DOOR] = {"device_class": "garage"}
    return h


@pytest.mark.parametrize(("entity", "suffix", "moving", "final", "timeout"), [
    (LOCK, "lock", "locking", "locked", 10), (DOOR, "open_door", "opening", "open", 30),
])
@async_test
async def test_entry_confirmation_can_arrive_after_default_window_but_requires_its_own_final_state(
    entity: str, suffix: str, moving: str, final: str, timeout: int,
) -> None:
    async with harness() as h:
        client = await h.display(view="home")
        snap = of_type(client.drain(), "snapshot")[-1]
        key = grant(entity, "home")["key"]
        action = h.config.policy.actions[key + "." + suffix]
        assert action.confirm_timeout == timeout
        h.ha.ack_context = "ctx-entry-window"
        await client.send({
            "type": "command", "requestId": "entry", "epoch": snap["epoch"], "actionId": action.action_id, "args": {},
        })
        assert statuses(client) == ["accepted"]
        h.ha.push_raw_event({"c": {entity: {"+": {"s": final, "c": "ctx-unrelated"}}}})
        await h.clock.advance(0)
        assert statuses(client) == []
        h.ha.push_raw_event({"c": {entity: {"+": {"c": "ctx-entry-window"}}}})
        await h.clock.advance(0)
        assert statuses(client) == []  # the cached final state is no proof
        h.ha.push_raw_event({"c": {entity: {"+": {"s": moving, "c": "ctx-entry-window"}}}})
        await h.clock.advance(0)
        assert statuses(client) == []
        assert not of_type(await h.tick(client, timeout - 1), "result")
        # HA has dropped the call's context by now: this report has one of its own.
        h.ha.push_raw_event({"c": {entity: {"+": {"s": final, "c": "ctx-entry-window"}}}})
        await h.clock.advance(0)
        assert statuses(client) == ["confirmed"]
        assert len(h.ha.service_calls) == 1


@pytest.mark.parametrize(("entity", "suffix", "moving", "timeout"), [
    (LOCK, "lock", "locking", 10), (DOOR, "open_door", "opening", 30),
])
@async_test
async def test_entry_confirmation_expires_at_its_own_window_without_retrying(
    entity: str, suffix: str, moving: str, timeout: int,
) -> None:
    async with harness() as h:
        client = await h.display(view="home")
        snap = of_type(client.drain(), "snapshot")[-1]
        h.ha.ack_context = "ctx-no-arrival"
        await client.send({
            "type": "command", "requestId": "entry", "epoch": snap["epoch"],
            "actionId": grant(entity, "home")["key"] + "." + suffix, "args": {},
        })
        assert statuses(client) == ["accepted"]
        h.ha.push_raw_event({"c": {entity: {"+": {"s": moving, "c": "ctx-no-arrival"}}}})
        await h.clock.advance(0)
        assert statuses(client) == []
        assert not of_type(await h.tick(client, timeout - 0.25), "result")
        results = of_type(await h.tick(client, 0.5, step=0.25), "result")
        assert [m["status"] for m in results] == ["error"]
        assert len(h.ha.service_calls) == 1
