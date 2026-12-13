"""Regression tests for OP1117 review: a cancelled display must not orphan an HA subscription.

Display X keeps view ``a`` (lamp) open. Display Y opens view ``b`` (fan), so the
gateway moves the scope to lamp+fan. Y's ASGI task is cancelled while that move is
in flight: once the subscribe is acknowledged but before its first event, or while
the old subscription's unsubscribe is outstanding. After cleanup HA must hold exactly
one subscription, scoped to lamp, X must stay ready, and a reconnect subscribes lamp.
"""

from __future__ import annotations

from typing import Any

from tests.fakes import PanelClient
from tests.harness import Harness, async_test, of_type
from tests.test_recovery_races import FAN, LAMP, two_view_policy


def _snapshots(msgs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return of_type(msgs, "snapshot")


async def _cancel(h: Harness, client: PanelClient) -> None:
    assert client.task is not None
    client.task.cancel()
    await h.clock.advance(0)



async def _assert_only_lamp_scope_and_reconnects_to_it(h: Harness, x: PanelClient, y: PanelClient) -> None:
    for _ in range(3):
        await h.tick(x, 1)
    assert y.task is not None and y.task.done() and h.gateway.session_count == 1
    assert h.ha.active_scopes() == [[LAMP]]  # no orphaned lamp+fan subscription on HA
    assert len(h.ha.connections) == 1
    assert not [s for s in _snapshots(x.drain()) if not s["available"]]  # X never lost readiness
    h.ha.set_state(LAMP, "on")
    await h.clock.advance(0)
    assert of_type(x.drain(), "diff")[-1]["changes"] == {"lamp": {"on": True}}
    # A reconnect subscribes the desired scope, lamp only, never the cancelled display's.
    h.ha.go_down()
    await h.tick(x, 1)
    h.ha.up = True
    out = await h.tick(x, 4)
    assert h.gateway.upstream.available
    assert h.ha.subscriptions[-1] == [LAMP]
    assert h.ha.active_scopes() == [[LAMP]]
    assert [s for s in _snapshots(out) if s["available"]]


@async_test
async def test_cancel_during_held_first_event_leaves_no_orphan_subscription() -> None:
    async with Harness(states={LAMP: "off", FAN: "on"}, policy=two_view_policy()) as h:
        x = await h.client(view="a", request_id="x-hello")
        assert [s["available"] for s in _snapshots(x.drain())] == [True]
        h.ha.hold_sub_events = True
        y = await h.client(view="b", request_id="y-hello")
        await h.clock.advance(0)
        assert h.ha.subscriptions[-1] == sorted([FAN, LAMP])  # acknowledged, first event held
        await _cancel(h, y)
        h.ha.hold_sub_events = False
        h.ha.release_sub_events()
        await _assert_only_lamp_scope_and_reconnects_to_it(h, x, y)


@async_test
async def test_cancel_during_unsubscribe_leaves_no_orphan_subscription() -> None:
    async with Harness(states={LAMP: "off", FAN: "on"}, policy=two_view_policy()) as h:
        x = await h.client(view="a", request_id="x-hello")
        y = await h.client(view="b", request_id="y-hello")
        await h.clock.advance(0)
        x.drain(), y.drain()
        assert h.ha.active_scopes() == [sorted([FAN, LAMP])]
        h.ha.hold_unsub_acks = True
        await y.send({"type": "view", "viewId": "a", "requestId": "y-a"})  # scope shrinks to lamp
        await h.clock.advance(0)
        assert h.ha.unsubscribes  # the old subscription's unsubscribe is outstanding
        await _cancel(h, y)
        h.ha.hold_unsub_acks = False
        h.ha.release_unsub_acks()
        await _assert_only_lamp_scope_and_reconnects_to_it(h, x, y)


@async_test
async def test_cancel_during_unsubscribe_after_growth_converges_to_remaining_scope() -> None:
    async with Harness(states={LAMP: "off", FAN: "on"}, policy=two_view_policy()) as h:
        x = await h.client(view="a", request_id="x-hello")
        x.drain()
        h.ha.hold_unsub_acks = True
        y = await h.client(view="b", request_id="y-hello")  # grows to lamp+fan, unsubscribe of lamp held
        await h.clock.advance(0)
        assert h.ha.unsubscribes
        await _cancel(h, y)
        h.ha.hold_unsub_acks = False
        h.ha.release_unsub_acks()
        await _assert_only_lamp_scope_and_reconnects_to_it(h, x, y)
