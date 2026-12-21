"""Actual pilot snapshot metadata, using synthetic token admission and HA only."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from panel_gateway import protocol
from panel_gateway.config import token_digest
from panel_gateway.policy import Policy
from panel_gateway.room_pilot import PILOT_PROFILE_ID, ROOM, compile_room_pilot
from panel_gateway.room_power import item_key
from tests.harness import SESSION_A, SESSION_RO, Harness, async_test, of_type
from tests.test_room_device_policy import ATTRS, LAMP, OTHER, STATES, binding
from tests.test_room_pilot import FIRST, SECOND, UNLISTED, approval, identities

KEY = item_key(ROOM, LAMP)


def harness(private: dict[str, Any] | None = None) -> Harness:
    compiled = compile_room_pilot(binding(), identities(), private)
    h = Harness(states=STATES, policy=compiled.policy)
    h.ha.attributes = ATTRS
    h.config.displays[token_digest(SESSION_A)] = compiled.lan_displays[FIRST]  # type: ignore[index]
    h.config.displays[token_digest(SESSION_RO)] = compiled.lan_displays[UNLISTED]  # type: ignore[index]
    return h


@pytest.mark.parametrize("address", [FIRST, SECOND])
@pytest.mark.parametrize(("power", "level"), [(True, False), (False, True), (True, True)])
@async_test
async def test_real_snapshot_has_only_independently_authorized_light_actions(
    address: str, power: bool, level: bool,
) -> None:
    private = approval()
    if not power:
        private["power_grants"] = []
    if not level:
        private["level_grants"] = []
    h = harness(private)
    compiled = compile_room_pilot(binding(), identities(), private)
    h.config.displays[token_digest(SESSION_A)] = compiled.lan_displays[address]  # type: ignore[index]
    async with h:
        client = await h.client(view=ROOM)
        snap = of_type(client.drain(), "snapshot")[-1]
        assert snap["available"] is True
        assert snap["grants"] == sorted(
            KEY + suffix for enabled, suffix in ((power, ".set"), (level, ".level")) if enabled
        )
        plain = h.gateway.project(ROOM)
        assert snap["model"] == plain
        assert h.ha.service_calls == []


@async_test
async def test_readonly_identity_and_unapproved_policy_keep_old_snapshot_shape() -> None:
    for private in (None, approval()):
        async with harness(private) as h:
            client = await h.client(token=SESSION_RO, view=ROOM)
            snap = of_type(client.drain(), "snapshot")[-1]
            assert "grants" not in snap
            assert h.ha.service_calls == []


@async_test
async def test_pilot_grants_follow_view_epochs_and_do_not_follow_shared_entities() -> None:
    async with harness(approval()) as h:
        client = await h.client(view=ROOM)
        first = of_type(client.drain(), "snapshot")[-1]
        for i, view in enumerate(("home", OTHER, ROOM), start=1):
            await client.send({"type": "view", "viewId": view, "requestId": f"view-{i}"})
            snap = of_type(client.drain(), "snapshot")[-1]
            assert snap["epoch"] > first["epoch"]
            assert ("grants" in snap) == (view == ROOM)
            if view == ROOM:
                assert snap["grants"] == first["grants"]
        assert h.ha.service_calls == []


@async_test
async def test_scope_must_be_initialized_before_grants_are_advertised() -> None:
    async with harness(approval()) as h:
        h.ha.hold_sub_events = True
        client = await h.client(view=ROOM)
        await h.clock.advance(0)
        # A subscription in progress can still be waiting for its first frame.
        for initial in of_type(client.drain(), "snapshot"):
            assert initial["available"] is False and "grants" not in initial
        h.ha.hold_sub_events = False
        h.ha.release_sub_events()
        await h.clock.advance(0)
        ready = of_type(client.drain(), "snapshot")[-1]
        assert ready["available"] is True
        assert ready["grants"] == sorted([KEY + ".set", KEY + ".level"])
        assert h.ha.service_calls == []


@async_test
async def test_upstream_outage_omits_grants_from_the_unavailable_snapshot() -> None:
    async with harness(approval()) as h:
        h.ha.go_down()
        await h.clock.advance(0)
        client = await h.client(view=ROOM)
        (initial,) = of_type(client.drain(), "snapshot")
        assert initial["available"] is False and "grants" not in initial
        assert h.ha.service_calls == []


@async_test
async def test_action_bearing_other_profile_keeps_old_snapshot_shape() -> None:
    compiled = compile_room_pilot(binding(), identities(), approval())
    profiles = dict(compiled.policy.profiles)
    profiles["other-pilot"] = replace(profiles.pop(PILOT_PROFILE_ID), profile_id="other-pilot")
    policy = Policy(compiled.policy.features, compiled.policy.views, profiles)
    h = Harness(states=STATES, policy=policy)
    h.ha.attributes = ATTRS
    h.config.displays[token_digest(SESSION_A)] = replace(  # type: ignore[index]
        compiled.lan_displays[FIRST], profile_id="other-pilot",
    )
    async with h:
        client = await h.client(view=ROOM)
        snap = of_type(client.drain(), "snapshot")[-1]
        assert snap["available"] is True and "grants" not in snap


def test_protocol_builder_keeps_grants_optional_and_snapshots_the_list() -> None:
    assert "grants" not in protocol.snapshot("hello", ROOM, 1, True, {})
    grants = [KEY + ".set"]
    snap = protocol.snapshot("hello", ROOM, 1, True, {}, grants=grants)
    grants.clear()
    assert snap["grants"] == [KEY + ".set"]
