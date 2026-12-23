"""Per-display camera demand over one shared broker and a real Gateway (OP1276).

Synthetic only: the gateway runs against MockHA, displays are in-process ASGI
clients, the broker renders tiny PNGs made in the test, and the loader is a fake.
"""

from __future__ import annotations

import asyncio
import random
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import pytest

from panel_gateway.camera_stills import CameraStills
from panel_gateway.camera_views import REASONS, CameraViewError, CameraViews
from panel_gateway.config import DisplayIdentity, GatewayConfig, token_digest
from panel_gateway.connected import load_policy
from panel_gateway.gateway import Gateway, Session
from panel_gateway.server import create_app
from panel_gateway.stills import StillCache
from tests.fakes import SYNTHETIC_HA_TOKEN, FakeClock, MockHA, PanelClient
from tests.harness import ORIGIN, async_test
from tests.test_camera_stills import BACK, FRONT, LEAK, Clock, Loader, binding

TOKEN_A = "synthetic-camera-display-a"
TOKEN_B = "synthetic-camera-display-b"
STATES = {FRONT: "idle", BACK: "idle", "sensor.synthetic_temp": "20", "binary_sensor.synthetic_motion": "off"}


class Rig:
    def __init__(self) -> None:
        self.clock = FakeClock()
        self.ha = MockHA(dict(STATES))
        policy = load_policy(binding())
        config = GatewayConfig(
            policy=policy,
            displays={
                token_digest(TOKEN_A): DisplayIdentity("display-a", "everyday"),
                token_digest(TOKEN_B): DisplayIdentity("display-b", "everyday"),
            },
            allowed_origins=frozenset({ORIGIN}),
            ha_url="ws://ha.invalid/api/websocket",
            ha_token=lambda: SYNTHETIC_HA_TOKEN,
        )
        self.gateway = Gateway(config, transport=self.ha, clock=self.clock, rng=random.Random(7))
        self.app = create_app(self.gateway)
        self.loader = Loader()
        self.still_clock = Clock()
        self.demand_clock = Clock()
        self.stills = CameraStills(policy, self.loader, StillCache(clock=self.still_clock), clock=self.still_clock)
        self.views = CameraViews(self.gateway, self.stills, clock=self.demand_clock)
        self.clients: list[PanelClient] = []

    async def display(self, token: str, view: str = "home") -> tuple[PanelClient, Session]:
        client = PanelClient(self.app, {"origin": ORIGIN, "cookie": f"panel_session={token}"})
        self.clients.append(client)
        before = set(self.gateway._sessions)
        assert await client.connect()
        await client.send({"type": "hello", "version": 1, "viewId": view, "requestId": "r-hello"})
        await self.clock.advance(0)
        (session,) = [s for s in self.gateway._sessions if s not in before]
        assert session.ready and session.view_id == view
        return client, session

    async def switch(self, client: PanelClient, view: str) -> None:
        await client.send({"type": "view", "viewId": view, "requestId": f"r-{view.replace('/', '-')}"})
        assert not [m for m in client.drain() if m["type"] not in {"snapshot", "heartbeat"}]
        assert client.close_code is None
        await self.clock.advance(0)
        self.views.refresh()  # sweep after the test transition

    async def unplug(self, client: PanelClient) -> None:
        await client.disconnect()
        await self.clock.advance(0)
        self.views.refresh()  # sweep after the test disconnect


@asynccontextmanager
async def rig() -> AsyncIterator[Rig]:
    r = Rig()
    await r.gateway.start()
    await r.clock.advance(0)
    assert r.gateway.upstream.available
    r.views.attach()
    try:
        yield r
    finally:
        r.views.close()
        await r.stills.close()
        for c in r.clients:
            if c.task is not None and not c.task.done():
                await c.disconnect()
        await r.gateway.stop()
        await r.clock.advance(0)


async def refused(coro: Any) -> str:
    with pytest.raises(CameraViewError) as info:
        await coro
    err = info.value
    assert err.reason in REASONS and str(err) == err.reason and err.__cause__ is None
    for secret in (FRONT, BACK, LEAK, "http"):
        assert secret not in repr(err)
    return err.reason


def sync_refused(fn: Any, *args: Any) -> str:
    with pytest.raises(CameraViewError) as info:
        fn(*args)
    assert info.value.reason in REASONS
    return info.value.reason


async def spin(n: int = 10) -> None:
    for _ in range(n):
        await asyncio.sleep(0)


@async_test
async def test_two_displays_share_one_read_of_the_same_camera() -> None:
    async with rig() as r:
        _, a = await r.display(TOKEN_A)
        _, b = await r.display(TOKEN_B)
        assert r.views.demand(a, a.epoch, ["cam_front"]) == {"cam_front"}
        r.views.demand(b, b.epoch, ["cam_front", "cam_back"])
        assert r.stills.scope == {"cam_front", "cam_back"}
        one, two = await asyncio.gather(r.views.get(a, a.epoch, "cam_front"), r.views.get(b, b.epoch, "cam_front"))
        assert one == two and one[:3] == b"\xff\xd8\xff"
        assert r.loader.calls == [FRONT]
        assert await refused(r.views.get(a, a.epoch, "cam_back")) == "not_in_scope"  # b's demand is not a's
        assert r.loader.calls == [FRONT]


@async_test
async def test_refresh_and_grant_checks_do_not_extend_demand() -> None:
    async with rig() as r:
        _, session = await r.display(TOKEN_A)
        epoch = session.epoch
        r.views.demand(session, epoch, ["cam_front"])
        grant = r.views.grant(session, epoch, "cam_front")
        r.demand_clock.now += 120
        r.views.demand(session, epoch, ["cam_front"])
        assert r.views.refresh() == {"cam_front"}
        assert grant.valid()
        assert await refused(r.views.get(session, epoch, "cam_back")) == "not_in_scope"
        r.demand_clock.now += 30
        assert not grant.valid()
        assert r.views.displays == 0 and r.stills.scope == frozenset()
        assert await refused(r.views.get(session, epoch, "cam_front")) == "not_authorized"
        assert sync_refused(r.views.grant, session, epoch, "cam_front") == "not_authorized"
        assert session.ready and session.epoch == epoch and r.loader.calls == []


@async_test
async def test_admitted_stills_renew_only_the_requesting_session() -> None:
    async with rig() as r:
        _, a = await r.display(TOKEN_A)
        _, b = await r.display(TOKEN_B)
        r.views.demand(a, a.epoch, ["cam_front"])
        r.views.demand(b, b.epoch, ["cam_back"])
        r.demand_clock.now += 120
        assert (await r.views.get(b, b.epoch, "cam_back")).startswith(b"\xff\xd8")
        r.demand_clock.now += 30
        assert r.views.refresh() == {"cam_back"} and r.views.displays == 1
        assert await refused(r.views.get(a, a.epoch, "cam_front")) == "not_authorized"
        r.demand_clock.now += 120
        assert sync_refused(r.views.grant, b, b.epoch, "cam_back") == "not_authorized"
        assert r.stills.scope == frozenset() and r.loader.calls == [BACK]


@async_test
async def test_a_stream_the_display_still_takes_keeps_only_its_own_demand() -> None:
    async with rig() as r:
        _, a = await r.display(TOKEN_A)
        _, b = await r.display(TOKEN_B)
        for session in (a, b):
            r.views.demand(session, session.epoch, ["cam_front", "cam_back"])
        grant = r.views.grant(a, a.epoch, "cam_front")
        sibling = r.views.grant(a, a.epoch, "cam_back")
        for _ in range(3):
            r.demand_clock.now += 149
            grant.keep()
        assert grant.valid() and sibling.valid()  # one demand carries every key of the display
        r.views.refresh()
        assert r.views.displays == 1
        assert sync_refused(r.views.grant, b, b.epoch, "cam_front") == "not_authorized"
        r.demand_clock.now += 150
        grant.keep()  # too late: a delivery that took this long revives nothing
        assert not grant.valid() and not sibling.valid() and r.views.displays == 0


@async_test
async def test_a_withdrawn_grant_cannot_keep_a_newer_demand() -> None:
    async with rig() as r:
        _, session = await r.display(TOKEN_A)
        r.views.demand(session, session.epoch, ["cam_front"])
        old = r.views.grant(session, session.epoch, "cam_front")
        r.views.demand(session, session.epoch, [])
        old.keep()
        assert r.views.displays == 0
        r.views.demand(session, session.epoch, ["cam_front"])
        current = r.views.grant(session, session.epoch, "cam_front")
        r.demand_clock.now += 149
        old.keep()
        r.demand_clock.now += 1
        assert not current.valid()


@async_test
async def test_expired_still_is_refused_while_a_renewed_display_receives_it() -> None:
    async with rig() as r:
        _, a = await r.display(TOKEN_A)
        _, b = await r.display(TOKEN_B)
        r.views.demand(a, a.epoch, ["cam_front"])
        r.views.demand(b, b.epoch, ["cam_front"])
        r.loader.gate = asyncio.Event()
        expired = asyncio.create_task(r.views.get(a, a.epoch, "cam_front"))
        renewed = asyncio.create_task(r.views.get(b, b.epoch, "cam_front"))
        await spin()
        r.demand_clock.now += 120
        grant = r.views.grant(b, b.epoch, "cam_front")
        r.demand_clock.now += 30
        r.loader.gate.set()
        assert await refused(expired) == "not_authorized"
        assert (await renewed).startswith(b"\xff\xd8")
        assert grant.valid() and r.views.displays == 1 and r.stills.scope == {"cam_front"}
        assert r.loader.calls == [FRONT] and r.loader.cancelled == 0


@async_test
async def test_redeclaring_expired_demand_in_the_same_epoch_revokes_old_reads() -> None:
    async with rig() as r:
        _, session = await r.display(TOKEN_A)
        epoch = session.epoch
        r.views.demand(session, epoch, ["cam_front"])
        old_grant = r.views.grant(session, epoch, "cam_front")
        r.loader.gate = asyncio.Event()
        pending = asyncio.create_task(r.views.get(session, epoch, "cam_front"))
        await spin()
        r.demand_clock.now += 150
        r.views.demand(session, epoch, ["cam_front"])
        assert not old_grant.valid()
        assert await refused(pending) == "not_authorized"
        assert r.loader.cancelled == 1
        assert r.views.grant(session, epoch, "cam_front").valid()
        assert session.epoch == epoch and r.stills.scope == {"cam_front"}


@async_test
async def test_refuses_bad_epochs_keys_and_requests_without_demand() -> None:
    async with rig() as r:
        _, a = await r.display(TOKEN_A)
        epoch = a.epoch
        assert await refused(r.views.get(a, epoch, "cam_front")) == "not_authorized"  # no demand yet
        for bad in (None, True, (epoch or 0) + 1, str(epoch)):
            assert sync_refused(r.views.demand, a, bad, ["cam_front"]) == "not_authorized"
        for keys in (["camera_front"], [FRONT], ["room_cam"], ["cam_sensor"], ["weather_now"], [1]):
            assert sync_refused(r.views.demand, a, epoch, keys) == "unknown_camera"
        malformed: tuple[Any, ...] = ("cam_front", b"cam_front", 5, ["cam_front"] * 10)
        for batch in malformed:
            assert sync_refused(r.views.demand, a, epoch, batch) == "invalid_request"
        assert r.views.displays == 0 and r.stills.scope == frozenset()
        r.views.demand(a, epoch, ["cam_front"])
        assert await refused(r.views.get(a, True, "cam_front")) == "not_authorized"
        assert await refused(r.views.get(a, epoch, FRONT)) == "unknown_camera"
        assert await refused(r.views.get(a, epoch, ["cam_front"])) == "unknown_camera"
        assert await refused(r.views.get(a, epoch, "cam_back")) == "not_in_scope"
        assert r.views.demand(a, epoch, []) == frozenset()
        assert r.views.displays == 0 and r.stills.scope == frozenset()
        assert not r.loader.calls


@async_test
async def test_non_home_and_foreign_sessions_cannot_express_demand() -> None:
    async with rig() as r:
        _, room = await r.display(TOKEN_A, view="rooms/shed")
        assert sync_refused(r.views.demand, room, room.epoch, ["cam_front"]) == "not_authorized"
        other = Rig()  # a session admitted by a different gateway is never this gateway's display
        try:
            await other.gateway.start()
            await other.clock.advance(0)
            _, foreign = await other.display(TOKEN_B)
            assert sync_refused(r.views.demand, foreign, foreign.epoch, ["cam_front"]) == "not_authorized"
        finally:
            for c in other.clients:
                await c.disconnect()
            await other.gateway.stop()
            await other.stills.close()
        assert r.views.displays == 0 and not r.loader.calls


@async_test
async def test_view_switch_refuses_a_late_frame_another_display_still_receives() -> None:
    async with rig() as r:
        ca, a = await r.display(TOKEN_A)
        _, b = await r.display(TOKEN_B)
        old = a.epoch
        r.views.demand(a, old, ["cam_front"])
        r.views.demand(b, b.epoch, ["cam_front"])
        r.loader.gate = asyncio.Event()
        late = asyncio.create_task(r.views.get(a, old, "cam_front"))
        kept = asyncio.create_task(r.views.get(b, b.epoch, "cam_front"))
        await spin()
        await r.switch(ca, "rooms/shed")
        assert r.views.displays == 1 and r.stills.scope == {"cam_front"}
        r.loader.gate.set()
        assert await refused(late) == "not_authorized"
        assert (await kept)[:3] == b"\xff\xd8\xff"
        assert r.loader.calls == [FRONT] and r.loader.cancelled == 0
        await r.switch(ca, "home")  # back on Home: a new epoch, and the old one stays dead
        assert a.epoch != old
        assert await refused(r.views.get(a, old, "cam_front")) == "not_authorized"
        r.views.demand(a, a.epoch, ["cam_front"])
        assert await r.views.get(a, a.epoch, "cam_front") == await kept  # reused frame, no new read
        assert r.loader.calls == [FRONT]


@async_test
async def test_leave_during_fetch_cancels_only_when_nobody_else_wants_it() -> None:
    async with rig() as r:
        _, a = await r.display(TOKEN_A)
        _, b = await r.display(TOKEN_B)
        r.views.demand(a, a.epoch, ["cam_front"])
        r.views.demand(b, b.epoch, ["cam_front"])
        r.loader.gate = asyncio.Event()
        first = asyncio.create_task(r.views.get(a, a.epoch, "cam_front"))
        second = asyncio.create_task(r.views.get(b, b.epoch, "cam_front"))
        await spin()
        r.views.leave(a)
        assert r.loader.cancelled == 0 and r.stills.scope == {"cam_front"}
        r.views.leave(b)
        await spin()
        assert r.loader.cancelled == 1 and r.stills.scope == frozenset()
        assert await refused(first) == "not_authorized"
        assert await refused(second) == "not_authorized"
        r.loader.gate.set()
        assert r.views.displays == 0


@async_test
async def test_disconnect_and_rejoin() -> None:
    async with rig() as r:
        ca, a = await r.display(TOKEN_A)
        r.views.demand(a, a.epoch, ["cam_back"])
        r.loader.gate = asyncio.Event()
        pending = asyncio.create_task(r.views.get(a, a.epoch, "cam_back"))
        await spin()
        await r.unplug(ca)
        assert a not in r.gateway._sessions and r.views.displays == 0
        assert r.stills.scope == frozenset() and r.loader.cancelled == 1
        assert await refused(pending) == "not_authorized"
        assert sync_refused(r.views.demand, a, a.epoch, ["cam_back"]) == "not_authorized"
        r.loader.gate = None
        _, again = await r.display(TOKEN_A)  # the same display rejoins as a new session
        r.views.demand(again, again.epoch, ["cam_back"])
        assert await refused(r.views.get(again, again.epoch, "cam_back")) == "throttled"  # 5 s per camera holds
        r.still_clock.now += 5
        assert (await r.views.get(again, again.epoch, "cam_back"))[:3] == b"\xff\xd8\xff"
        assert await refused(r.views.get(a, a.epoch, "cam_back")) == "not_authorized"


@async_test
async def test_disconnect_without_refresh_hook_still_refuses_the_frame() -> None:
    async with rig() as r:
        ca, a = await r.display(TOKEN_A)
        r.views.demand(a, a.epoch, ["cam_front"])
        r.loader.gate = asyncio.Event()
        pending = asyncio.create_task(r.views.get(a, a.epoch, "cam_front"))
        await spin()
        await ca.disconnect()  # no refresh() call: the per-request check alone must hold
        await r.clock.advance(0)
        r.loader.gate.set()
        assert await refused(pending) == "not_authorized"


@async_test
async def test_camera_unavailable_and_back() -> None:
    async with rig() as r:
        _, a = await r.display(TOKEN_A)
        r.views.demand(a, a.epoch, ["cam_front", "cam_back"])
        r.loader.gate = asyncio.Event()
        pending = asyncio.create_task(r.views.get(a, a.epoch, "cam_front"))
        await spin()
        r.ha.set_state(FRONT, "unavailable")  # the upstream listener re-scopes; no hook needed
        await r.clock.advance(0)
        assert r.stills.scope == {"cam_back"} and r.loader.cancelled == 1
        epoch = a.epoch
        assert await refused(pending) == "unavailable"
        assert r.views.displays == 1  # the display keeps its demand; only the camera is unusable
        assert await refused(r.views.get(a, epoch, "cam_front")) == "unavailable"
        r.loader.gate = None
        for invalid in ("", "   ", "unknown"):
            r.ha.set_state(FRONT, invalid)
            await r.clock.advance(0)
            assert r.stills.scope == {"cam_back"}
            assert await refused(r.views.get(a, epoch, "cam_front")) == "unavailable"
        r.ha.set_state(FRONT, "idle")
        await r.clock.advance(0)
        assert a.epoch == epoch and r.stills.scope == {"cam_front", "cam_back"}
        assert await refused(r.views.get(a, epoch, "cam_front")) == "throttled"
        r.still_clock.now += 5
        assert (await r.views.get(a, a.epoch, "cam_front"))[:3] == b"\xff\xd8\xff"


@async_test
async def test_upstream_loss_and_new_generation_clear_demand() -> None:
    async with rig() as r:
        ca, a = await r.display(TOKEN_A)
        old_epoch, old_generation = a.epoch, r.gateway.upstream.generation
        r.views.demand(a, old_epoch, ["cam_front"])
        r.loader.gate = asyncio.Event()
        pending = asyncio.create_task(r.views.get(a, old_epoch, "cam_front"))
        await spin()
        r.ha.go_down()
        await r.clock.advance(0)
        assert not r.gateway.upstream.available
        assert r.views.displays == 0 and r.stills.scope == frozenset() and r.loader.cancelled == 1
        assert await refused(pending) == "not_authorized"
        assert sync_refused(r.views.demand, a, old_epoch, ["cam_front"]) == "not_authorized"
        r.ha.up = True
        for _ in range(5):
            await r.clock.advance(1)
            for m in ca.drain():
                if m["type"] == "heartbeat":
                    await ca.send(m)
        assert r.gateway.upstream.available and r.gateway.upstream.generation > old_generation
        assert a.ready and a.epoch != old_epoch and a.generation == r.gateway.upstream.generation
        assert sync_refused(r.views.demand, a, old_epoch, ["cam_front"]) == "not_authorized"
        r.loader.gate = None
        r.still_clock.now += 5
        r.views.demand(a, a.epoch, ["cam_front"])
        assert (await r.views.get(a, a.epoch, "cam_front"))[:3] == b"\xff\xd8\xff"


@async_test
async def test_close_detaches_and_empties_the_broker_scope() -> None:
    async with rig() as r:
        _, a = await r.display(TOKEN_A)
        r.views.demand(a, a.epoch, ["cam_front"])
        r.loader.gate = asyncio.Event()
        pending = asyncio.create_task(r.views.get(a, a.epoch, "cam_front"))
        await spin()
        r.views.close()
        r.views.close()
        await spin()
        assert r.views not in r.gateway.upstream._listeners
        assert r.stills.scope == frozenset() and r.loader.cancelled == 1 and not r.stills.closed
        assert await refused(pending) == "closed"
        assert sync_refused(r.views.demand, a, a.epoch, ["cam_front"]) == "closed"
        assert await refused(r.views.get(a, a.epoch, "cam_front")) == "closed"
        with pytest.raises(CameraViewError):
            r.views.attach()


@async_test
async def test_closed_broker_fails_closed_and_listener_never_raises() -> None:
    async with rig() as r:
        _, a = await r.display(TOKEN_A)
        r.views.demand(a, a.epoch, ["cam_front"])
        await r.stills.close()
        r.views.upstream_changed()
        r.views.upstream_availability(True)
        assert r.views.displays == 0
        assert sync_refused(r.views.demand, a, a.epoch, ["cam_front"]) == "closed"
        assert await refused(r.views.get(a, a.epoch, "cam_front")) == "closed"


def test_broker_must_match_the_gateway_policy() -> None:
    r = Rig()
    other = load_policy(binding(extra_home=[{
        "id": "cam_side", "entity": "camera.synthetic_side", "label": "Side", "group": "cameras", "attributes": [],
    }]))
    mismatched = CameraStills(other, Loader(), StillCache())
    with pytest.raises(ValueError):
        CameraViews(r.gateway, mismatched)


def test_same_camera_keys_cannot_alias_a_different_entity() -> None:
    r = Rig()
    other = binding()
    other["views"]["home"][0]["entity"] = "camera.synthetic_alternate"
    mismatched = CameraStills(load_policy(other), Loader(), StillCache())
    with pytest.raises(ValueError):
        CameraViews(r.gateway, mismatched)


@async_test
async def test_delayed_demand_cannot_cancel_the_new_home_epoch() -> None:
    async with rig() as r:
        client, session = await r.display(TOKEN_A)
        old = session.epoch
        await r.switch(client, "rooms/shed")
        await r.switch(client, "home")
        r.views.demand(session, session.epoch, ["cam_front"])
        assert sync_refused(r.views.demand, session, old, []) == "not_authorized"
        assert r.stills.scope == {"cam_front"}
        assert (await r.views.get(session, session.epoch, "cam_front")).startswith(b"\xff\xd8")


@async_test
async def test_revoke_queued_read_before_awaiting_the_new_view() -> None:
    from unittest.mock import patch

    async with rig() as r:
        _, a = await r.display(TOKEN_A)
        _, b = await r.display(TOKEN_B)
        r.views.demand(a, a.epoch, ["cam_front"])
        r.views.demand(b, b.epoch, ["cam_back"])
        r.loader.gate = asyncio.Event()
        front = asyncio.create_task(r.views.get(a, a.epoch, "cam_front"))
        back = asyncio.create_task(r.views.get(b, b.epoch, "cam_back"))
        await spin()
        assert r.loader.calls == [FRONT]
        entered, resume = asyncio.Event(), asyncio.Event()
        refresh = r.gateway.refresh_scope

        async def transition() -> None:
            # Model the mount hook after the epoch is invalidated, before I/O.
            assert b.epoch is None
            r.views.refresh()
            entered.set()
            await resume.wait()
            await refresh()

        with patch.object(r.gateway, "refresh_scope", transition):
            moving = asyncio.create_task(b._activate("rooms/shed", "r-moving"))
            try:
                await asyncio.wait_for(entered.wait(), 2)
                r.loader.gate.set()
                assert (await front).startswith(b"\xff\xd8")
                assert await refused(back) == "not_authorized"
                assert r.loader.calls == [FRONT]
            finally:
                resume.set()
                await moving


@async_test
async def test_continuous_demand_survives_updates_but_remove_readd_invalidates_a_fetch() -> None:
    async with rig() as r:
        _, a = await r.display(TOKEN_A)
        _, b = await r.display(TOKEN_B)
        r.views.demand(a, a.epoch, ["cam_front"])
        r.views.demand(b, b.epoch, ["cam_front"])
        r.loader.gate = asyncio.Event()
        kept = asyncio.create_task(r.views.get(a, a.epoch, "cam_front"))
        revoked = asyncio.create_task(r.views.get(b, b.epoch, "cam_front"))
        await spin()
        assert r.loader.calls == [FRONT]
        for keys in (["cam_front"], ["cam_front", "cam_back"], ["cam_front"]):
            r.views.demand(a, a.epoch, keys)
        r.views.demand(b, b.epoch, ["cam_back"])
        r.views.demand(b, b.epoch, ["cam_back", "cam_front"])
        r.loader.gate.set()
        assert await refused(revoked) == "not_authorized"
        assert (await kept).startswith(b"\xff\xd8")
        assert r.loader.calls == [FRONT]
