"""Panel protocol contract tests against the in-process mock HA (OP1024)."""

from __future__ import annotations

import json
import logging

import pytest

from tests.harness import (
    ORIGIN,
    SESSION_A,
    SESSION_GHOST,
    SESSION_RO,
    Harness,
    async_test,
    of_type,
)


def lamp_calls(h: Harness) -> list[dict[str, object]]:
    return h.ha.service_calls


# --- handshake: origin, identity, profile -----------------------------------------


@pytest.mark.parametrize(
    ("token", "origin", "code", "reason"),
    [
        (SESSION_A, None, 4403, "origin"),
        (SESSION_A, "http://evil.test", 4403, "origin"),
        (None, ORIGIN, 4401, "identity"),
        ("synthetic-unknown-token", ORIGIN, 4401, "identity"),
        (SESSION_GHOST, ORIGIN, 4403, "profile"),
    ],
)
def test_handshake_fails_closed(
    token: str | None, origin: str | None, code: int, reason: str, caplog: pytest.LogCaptureFixture
) -> None:
    @async_test
    async def run() -> None:
        async with Harness() as h:
            caplog.set_level(logging.INFO, "panel_gateway")
            c = await h.client(token=token, origin=origin, view=None)
            assert not c.accepted
            assert c.close_code == code
            assert h.gateway.session_count == 0
            assert f"reason={reason}" in caplog.text
            if token:
                assert token not in caplog.text

    run()


@async_test
async def test_hello_snapshot_wire_shape() -> None:
    async with Harness() as h:
        c = await h.client()
        (snap,) = c.drain()
        assert snap == {
            "type": "snapshot",
            "requestId": "r-hello",
            "viewId": "home",
            "epoch": snap["epoch"],
            "seq": 0,
            "available": True,
            "model": {"lamp": {"on": False}},
            "schemaVersion": 1,
        }
        assert isinstance(snap["epoch"], int) and snap["epoch"] >= 1


@pytest.mark.parametrize(
    ("hello", "code"),
    [
        ({"type": "hello", "version": 2, "viewId": "home", "requestId": "r"}, 4406),
        ({"type": "hello", "version": True, "viewId": "home", "requestId": "r"}, 4400),
        ({"type": "hello", "version": 1, "viewId": "garage", "requestId": "r"}, 4403),
        ({"type": "hello", "version": 1, "viewId": "home"}, 4400),
        ({"type": "hello", "version": 1, "viewId": "home", "requestId": "r", "x": 1}, 4400),
        ({"type": "view", "viewId": "home", "requestId": "r"}, 4400),
        ({"type": "hello", "version": 1, "viewId": "home", "requestId": "has space"}, 4400),
    ],
)
def test_bad_hello_closes_before_state(hello: dict[str, object], code: int) -> None:
    @async_test
    async def run() -> None:
        async with Harness() as h:
            c = await h.client(view=None)
            await c.send(hello)
            msgs = c.drain()
            assert of_type(msgs, "snapshot") == []
            assert c.close_code == code

    run()


@async_test
async def test_profile_restricts_views() -> None:
    async with Harness() as h:
        c = await h.client(token=SESSION_RO, view="rooms/kitchen")
        assert of_type(c.drain(), "snapshot") == []
        assert c.close_code == 4403


@async_test
async def test_hello_timeout_closes() -> None:
    async with Harness() as h:
        c = await h.client(view=None)
        await h.clock.advance(4.9)
        c.drain()
        assert c.close_code is None
        await h.clock.advance(0.2)
        c.drain()
        assert c.close_code == 4408


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        ("not json", 4400),
        ('{"type":"view","viewId":"home","requestId":"a","requestId":"b"}', 4400),
        ('{"type":"view","viewId":"home","requestId":NaN}', 4400),
        ('{"type":"bogus"}', 4400),
        ('["view"]', 4400),
        ('{"type":"view","viewId":"' + "x" * 5000 + '","requestId":"a"}', 1009),
    ],
)
def test_malformed_messages_close(raw: str, code: int) -> None:
    @async_test
    async def run() -> None:
        async with Harness() as h:
            c = await h.client()
            c.drain()
            await c.send_text(raw)
            await h.clock.advance(0)
            c.drain()
            assert c.close_code == code

    run()


@async_test
async def test_binary_frame_closes() -> None:
    async with Harness() as h:
        c = await h.client()
        await c.to_app.put({"type": "websocket.receive", "bytes": b"{}"})
        await h.clock.advance(0)
        c.drain()
        assert c.close_code == 4400


# --- views, epochs, diffs -----------------------------------------------------------


@async_test
async def test_rapid_navigation_only_latest_epoch_streams() -> None:
    async with Harness() as h:
        c = await h.client()
        c.drain()
        await c.send({"type": "view", "viewId": "rooms", "requestId": "r1"})
        await c.send({"type": "view", "viewId": "rooms/kitchen", "requestId": "r2"})
        s1, s2 = of_type(c.drain(), "snapshot")
        assert (s1["requestId"], s1["viewId"], s1["model"]) == ("r1", "rooms", {})
        assert (s2["requestId"], s2["viewId"]) == ("r2", "rooms/kitchen")
        assert s2["epoch"] > s1["epoch"]
        h.ha.set_state("light.fixture_lamp", "on")
        await h.clock.advance(0)
        (d,) = of_type(c.drain(), "diff")
        assert d == {"type": "diff", "epoch": s2["epoch"], "seq": 1, "changes": {"lamp": {"on": True}}, "removed": []}


@async_test
async def test_same_view_resync_gets_new_epoch() -> None:
    async with Harness() as h:
        c = await h.client()
        (s0,) = c.drain()
        await c.send({"type": "view", "viewId": "home", "requestId": "r1"})
        (s1,) = c.drain()
        assert s1["epoch"] > s0["epoch"] and s1["seq"] == 0


@async_test
async def test_diff_sequence_and_removal() -> None:
    async with Harness() as h:
        c = await h.client()
        (snap,) = c.drain()
        h.ha.set_state("light.fixture_lamp", "on")
        await h.clock.advance(0)
        h.ha.set_state("light.fixture_lamp", "unavailable")
        await h.clock.advance(0)
        d1, d2 = of_type(c.drain(), "diff")
        assert (d1["seq"], d1["changes"], d1["removed"]) == (1, {"lamp": {"on": True}}, [])
        assert (d2["seq"], d2["changes"], d2["removed"]) == (2, {}, ["lamp"])
        assert d1["epoch"] == d2["epoch"] == snap["epoch"]
        # Bursts coalesce: only the latest authoritative state is sent.
        h.ha.set_state("light.fixture_lamp", "off")
        h.ha.set_state("light.fixture_lamp", "on")
        await h.clock.advance(0)
        (d3,) = of_type(c.drain(), "diff")
        assert (d3["seq"], d3["changes"], d3["removed"]) == (3, {"lamp": {"on": True}}, [])


@async_test
async def test_upstream_ignores_unlisted_entities() -> None:
    async with Harness() as h:
        c = await h.client()
        c.drain()
        assert h.ha.subscriptions == [["light.fixture_lamp"]]
        h.ha.push_raw_event({"a": {"light.ambient": {"s": "on"}}, "c": {"switch.x": {"+": {"s": "on"}}}})
        await h.clock.advance(0)
        assert c.drain() == []
        assert "light.ambient" not in h.gateway.upstream.states


# --- commands -------------------------------------------------------------------------


def command(epoch: int, request_id: str = "c1", on: object = True, action: str = "lamp.set") -> dict[str, object]:
    return {"type": "command", "requestId": request_id, "epoch": epoch, "actionId": action, "args": {"on": on}}


@async_test
async def test_command_accepted_then_confirmed() -> None:
    async with Harness() as h:
        c = await h.client()
        (snap,) = c.drain()
        await c.send(command(snap["epoch"]))
        await h.clock.advance(0)
        msgs = c.drain()
        assert of_type(msgs, "result") == [
            {"type": "result", "requestId": "c1", "status": "accepted"},
            {"type": "result", "requestId": "c1", "status": "confirmed"},
        ]
        assert of_type(msgs, "diff")[0]["changes"] == {"lamp": {"on": True}}
        (call,) = h.ha.service_calls
        assert (call["domain"], call["service"], call["target"]) == (
            "light",
            "turn_on",
            {"entity_id": "light.fixture_lamp"},
        )
        assert set(call) == {"id", "type", "domain", "service", "target"}


@async_test
async def test_confirmation_timeout_is_error() -> None:
    async with Harness() as h:
        h.ha.apply_service_calls = False
        c = await h.client()
        (snap,) = c.drain()
        await c.send(command(snap["epoch"]))
        assert of_type(c.drain(), "result") == [{"type": "result", "requestId": "c1", "status": "accepted"}]
        await h.clock.advance(2.9)
        assert c.drain() == []
        await h.clock.advance(0.2)
        assert of_type(c.drain(), "result") == [{"type": "result", "requestId": "c1", "status": "error"}]


@pytest.mark.parametrize(
    "bad",
    [
        {"action": "lamp.toggle"},
        {"action": "light.turn_on"},
        {"on": 1},
        {"on": "true"},
        {"on": None},
        {"args": {"on": True, "brightness": 255}},
        {"args": {}},
        {"args": {"entity_id": "light.ambient", "on": True}},
        {"epoch": "stale"},
        {"epoch": 0},
        {"epoch": True},
    ],
)
def test_invalid_commands_rejected_without_side_effects(
    bad: dict[str, object], caplog: pytest.LogCaptureFixture
) -> None:
    @async_test
    async def run() -> None:
        async with Harness() as h:
            caplog.set_level(logging.INFO, "panel_gateway")
            c = await h.client()
            (snap,) = c.drain()
            msg = command(snap["epoch"], on=bad.get("on", True), action=str(bad.get("action", "lamp.set")))
            if "args" in bad:
                msg["args"] = bad["args"]
            if "epoch" in bad:
                msg["epoch"] = bad["epoch"]
            await c.send(msg)
            assert c.drain() == [{"type": "result", "requestId": "c1", "status": "rejected"}]
            assert c.close_code is None
            assert h.ha.service_calls == []
            assert "deny" in caplog.text and "display=display-a" in caplog.text

    run()


@async_test
async def test_unlisted_action_logged_with_reason(caplog: pytest.LogCaptureFixture) -> None:
    async with Harness() as h:
        caplog.set_level(logging.INFO, "panel_gateway")
        c = await h.client()
        (snap,) = c.drain()
        await c.send(command(snap["epoch"], action="scene.party"))
        assert c.drain() == [{"type": "result", "requestId": "c1", "status": "rejected"}]
        assert "reason=action_not_allowed" in caplog.text
        assert "scene.party" not in caplog.text
        assert h.ha.service_calls == []


@async_test
async def test_readonly_profile_cannot_command() -> None:
    async with Harness() as h:
        c = await h.client(token=SESSION_RO)
        (snap,) = c.drain()
        await c.send(command(snap["epoch"]))
        assert c.drain() == [{"type": "result", "requestId": "c1", "status": "rejected"}]
        assert h.ha.service_calls == []


@async_test
async def test_action_outside_current_view_rejected() -> None:
    async with Harness() as h:
        c = await h.client(view="rooms")
        (snap,) = c.drain()
        await c.send(command(snap["epoch"]))
        assert c.drain() == [{"type": "result", "requestId": "c1", "status": "rejected"}]
        assert h.ha.service_calls == []


@async_test
async def test_stale_epoch_rejected() -> None:
    async with Harness() as h:
        c = await h.client()
        (s0,) = c.drain()
        await c.send({"type": "view", "viewId": "rooms/kitchen", "requestId": "r1"})
        c.drain()
        await c.send(command(s0["epoch"]))
        assert c.drain() == [{"type": "result", "requestId": "c1", "status": "rejected"}]
        assert h.ha.service_calls == []


@async_test
async def test_epoch_from_previous_connection_rejected() -> None:
    async with Harness() as h:
        old = await h.client()
        (s_old,) = old.drain()
        await old.disconnect()
        c = await h.client()
        c.drain()
        await c.send(command(s_old["epoch"]))
        assert c.drain() == [{"type": "result", "requestId": "c1", "status": "rejected"}]
        assert h.ha.service_calls == []


@async_test
async def test_delayed_command_queue_rechecks_epoch_at_dispatch() -> None:
    async with Harness() as h:
        h.ha.hold_acks = True
        c = await h.client(view="rooms/kitchen")
        (snap,) = c.drain()
        await c.send(command(snap["epoch"], "c1", True))
        await c.send(command(snap["epoch"], "c2", False))
        assert len(h.ha.service_calls) == 1  # c2 is queued behind the in-flight c1
        await c.send({"type": "view", "viewId": "rooms/kitchen", "requestId": "r-nav"})
        h.ha.release_acks()
        await h.clock.advance(0)
        results = of_type(c.drain(), "result")
        assert {"type": "result", "requestId": "c2", "status": "rejected"} in results
        assert {"type": "result", "requestId": "c1", "status": "accepted"} in results
        assert [call["service"] for call in h.ha.service_calls] == ["turn_on"]


@async_test
async def test_duplicate_request_id_never_replayed() -> None:
    async with Harness() as h:
        c = await h.client()
        (snap,) = c.drain()
        await c.send(command(snap["epoch"]))
        c.drain()
        await c.send(command(snap["epoch"]))
        assert c.drain() == [{"type": "result", "requestId": "c1", "status": "rejected"}]
        await c.disconnect()
        c2 = await h.client()
        (snap2,) = c2.drain()
        await c2.send(command(snap2["epoch"]))
        assert c2.drain() == [{"type": "result", "requestId": "c1", "status": "rejected"}]
        assert len(h.ha.service_calls) == 1


@async_test
async def test_disconnect_drops_queued_commands() -> None:
    async with Harness() as h:
        h.ha.hold_acks = True
        c = await h.client()
        (snap,) = c.drain()
        await c.send(command(snap["epoch"], "c1", True))
        await c.send(command(snap["epoch"], "c2", False))
        await c.disconnect()
        h.ha.release_acks()
        await h.clock.advance(10)
        assert [call["service"] for call in h.ha.service_calls] == ["turn_on"]


@async_test
async def test_command_while_upstream_down_is_error_without_call() -> None:
    async with Harness() as h:
        c = await h.client()
        (snap,) = c.drain()
        h.ha.go_down()
        await h.clock.advance(0)
        c.drain()
        await c.send(command(snap["epoch"]))
        assert of_type(c.drain(), "result") == [{"type": "result", "requestId": "c1", "status": "error"}]
        assert h.ha.service_calls == []


@async_test
async def test_upstream_drop_during_dispatch_is_error() -> None:
    async with Harness() as h:
        h.ha.hold_acks = True
        c = await h.client()
        (snap,) = c.drain()
        await c.send(command(snap["epoch"]))
        h.ha.go_down()
        await h.clock.advance(0)
        assert {"type": "result", "requestId": "c1", "status": "error"} in of_type(c.drain(), "result")


@async_test
async def test_command_rate_limit() -> None:
    async with Harness() as h:
        c = await h.client()
        (snap,) = c.drain()
        for i in range(8):
            await c.send(command(snap["epoch"], f"c{i}", i % 2 == 0))
        rejected = [m for m in of_type(c.drain(), "result") if m["status"] == "rejected"]
        assert len(rejected) == 3
        assert len(h.ha.service_calls) == 5


@async_test
async def test_inbound_flood_closes() -> None:
    async with Harness() as h:
        c = await h.client()
        c.drain()
        for i in range(60):
            await c.send_text(json.dumps({"type": "heartbeat", "id": f"x{i}", "available": True}))
        await h.clock.advance(0)
        c.drain()
        assert c.close_code == 4429


# --- heartbeat, availability, recovery ----------------------------------------------


@async_test
async def test_heartbeat_echo_keeps_session_and_loss_closes() -> None:
    async with Harness() as h:
        c = await h.client()
        c.drain()
        for _ in range(4):
            await h.clock.advance(5)
            (hb,) = of_type(c.drain(), "heartbeat")
            assert set(hb) == {"type", "id", "available"} and hb["available"] is True
            await c.send(hb)
        assert c.close_code is None
        await h.clock.advance(14.9)
        c.drain()
        assert c.close_code is None
        await h.clock.advance(0.2)
        c.drain()
        assert c.close_code == 4408


@async_test
async def test_reconnect_drill_recovers_within_ten_seconds() -> None:
    async with Harness() as h:
        c = await h.client()
        (snap,) = c.drain()
        h.ha.go_down()
        await h.clock.advance(0)
        (hb,) = of_type(c.drain(), "heartbeat")
        assert hb["available"] is False
        h.ha.states["light.fixture_lamp"] = "on"  # changes while HA is restarting
        for m in await h.tick(c, 20):
            assert m["type"] == "heartbeat" and m["available"] is False
        assert h.ha.connect_attempts > 2
        h.ha.up = True
        answered_at = h.clock.now()
        model = dict(snap["model"])
        recovered_at = None
        while h.clock.now() - answered_at <= 10 and recovered_at is None:
            for m in await h.tick(c, 0.25, step=0.25):
                if m["type"] == "diff":
                    assert m["epoch"] == snap["epoch"]
                    model.update(m["changes"])
                if m["type"] == "heartbeat" and m["available"]:
                    recovered_at = h.clock.now()
        assert recovered_at is not None and recovered_at - answered_at <= 10
        assert model == {"lamp": {"on": True}}
        assert h.ha.subscriptions == [["light.fixture_lamp"], ["light.fixture_lamp"]]
        await c.send({"type": "view", "viewId": "home", "requestId": "r-resync"})
        (resync,) = of_type(c.drain(), "snapshot")
        assert resync["available"] is True and resync["model"] == {"lamp": {"on": True}}
        await c.send(command(resync["epoch"], "c-after", False))
        assert {"type": "result", "requestId": "c-after", "status": "confirmed"} in of_type(c.drain(), "result")


@async_test
async def test_snapshot_while_unavailable_reports_unavailable() -> None:
    async with Harness() as h:
        h.ha.go_down()
        await h.clock.advance(0)
        c = await h.client()
        (snap,) = of_type(c.drain(), "snapshot")
        assert snap["available"] is False


# --- telemetry -----------------------------------------------------------------------


@async_test
async def test_telemetry_validated_capped_and_rate_limited(caplog: pytest.LogCaptureFixture) -> None:
    async with Harness() as h:
        caplog.set_level(logging.INFO, "panel_gateway")
        c = await h.client()
        c.drain()
        await c.send({"type": "telemetry", "metrics": {"tapMs": 120, "reconnectCount": 1}})
        await c.send({"type": "telemetry", "metrics": {"tapMs": 50}})  # too soon: dropped
        assert await h.tick(c, 10) == []
        await c.send({"type": "telemetry", "metrics": {"url": 1}})  # unknown field: dropped
        assert await h.tick(c, 10) == []
        await c.send({"type": "telemetry", "metrics": {"tapMs": 10**9}})  # out of range: dropped
        assert await h.tick(c, 10) == []
        await c.send({"type": "telemetry", "metrics": {"longTaskMs": "slow"}})
        assert c.drain() == []
        assert c.close_code is None
        tel = h.gateway.metrics()["telemetry"]
        assert tel["tapMs"] == {"count": 1, "sum": 120.0, "max": 120.0}
        assert "reason=telemetry_" in caplog.text
