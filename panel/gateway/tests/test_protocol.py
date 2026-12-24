"""Panel protocol contract tests against the in-process mock HA (OP1024)."""

from __future__ import annotations

import json
import logging
from dataclasses import replace

import pytest
from websockets.exceptions import ConnectionClosed

from panel_gateway.connected import VIEW_IDS, load_policy
from panel_gateway.fixture import LAMP_SET
from panel_gateway.gateway import Session, _Queued
from panel_gateway.policy import ServiceCall
from panel_gateway.upstream import UpstreamError
from tests.fakes import PanelClient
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
    token: str | None,
    origin: str | None,
    code: int,
    reason: str,
    caplog: pytest.LogCaptureFixture,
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


@async_test
async def test_a_connection_names_its_build_once_in_the_log(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level("INFO", "uvicorn.error")
    async with Harness() as h:
        old, new = await h.client(), await h.client(view=None)
        await new.send({"type": "hello", "version": 1, "viewId": "home", "requestId": "r", "build": "0.1.2+0a1b2c3d4e5f"})
        await new.send({"type": "view", "viewId": "home", "requestId": "r2"})
        assert of_type(old.drain(), "snapshot") and of_type(new.drain(), "snapshot")
        refused = await h.client(view=None)
        await refused.send({"type": "hello", "version": 1, "viewId": "garage", "requestId": "r", "build": "0.1.2"})
    # The build and the role are the whole line: no display, address or view.
    assert [record.getMessage() for record in caplog.records if record.name == "uvicorn.error"] == [
        "Panel connected: build not named, viewer", "Panel connected: build 0.1.2+0a1b2c3d4e5f, viewer",
    ]


@async_test
async def test_a_view_is_timed_in_the_house_and_on_the_display_only_when_asked(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level("INFO", "uvicorn.error")

    def lines() -> list[str]:
        said = [r.getMessage() for r in caplog.records if r.name == "uvicorn.error"]
        return [line for line in said if not line.startswith("Panel connected")]

    async with Harness() as h:
        quiet = await h.client()
        assert not of_type(quiet.drain(), "heartbeat")
        assert lines() == []
        h.gateway.config = replace(h.config, time_views=True)
        client = await h.client()
        assert lines() == ["View home answered in 0 ms: waited 0, house 0, sent 0, viewer"]
        for wait, late in ((2.0, "none"), (0.5, "the second")):
            first = of_type(client.drain(), "heartbeat")[-1]
            await h.clock.advance(wait)
            await client.send({**first, "type": "heartbeat"})
            if late == "none":
                assert len(lines()) == 1  # what the display still had to do is known only from the second echo
        assert lines()[1:] == ["View read by the display after 2000 ms, free again after 2500 ms, viewer"]
        await client.send({**first, "type": "heartbeat"})
        assert len(lines()) == 2
        await client.send({"type": "telemetry", "metrics": {"tapMs": 2400, "longTaskMs": 1900.4}})
        assert lines()[2:] == ["Panel measured: longTaskMs 1900, tapMs 2400, viewer"]
        await client.disconnect()
        assert lines()[3:] == ["Panel gone: code 1001 after 2 s, viewer"]


@pytest.mark.parametrize(
    ("hello", "code"),
    [
        ({"type": "hello", "version": 2, "viewId": "home", "requestId": "r"}, 4406),
        ({"type": "hello", "version": True, "viewId": "home", "requestId": "r"}, 4400),
        ({"type": "hello", "version": 1, "viewId": "garage", "requestId": "r"}, 4403),
        ({"type": "hello", "version": 1, "viewId": "home"}, 4400),
        *(({"type": "hello", "version": 1, "viewId": "home", "requestId": "r", "build": build}, 4400)
          for build in (None, 7, ["1"], "has space", "0.1.2\n", "0.1.2\nPanel connected: build 0.1.2", "9", "1.2", "front-door", "192.0.2.7",
                        "0.1.2+front-door", "0.1.2+0A1B2C3D4E5F", "0.1.2+0a1b2c3d4e5", "0.1.2+0a1b2c3d4e5f0", "10000.1.2", "\u0663.1.2")),
        (
            {"type": "hello", "version": 1, "viewId": "home", "requestId": "r", "x": 1},
            4400,
        ),
        ({"type": "view", "viewId": "home", "requestId": "r"}, 4400),
        (
            {"type": "hello", "version": 1, "viewId": "home", "requestId": "has space"},
            4400,
        ),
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
        assert d == {
            "type": "diff",
            "epoch": s2["epoch"],
            "seq": 1,
            "changes": {"lamp": {"on": True}},
            "removed": [],
        }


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
        assert (d1["seq"], d1["changes"], d1["removed"]) == (
            1,
            {"lamp": {"on": True}},
            [],
        )
        assert (d2["seq"], d2["changes"], d2["removed"]) == (2, {}, ["lamp"])
        assert d1["epoch"] == d2["epoch"] == snap["epoch"]
        # Bursts coalesce: only the latest authoritative state is sent.
        h.ha.set_state("light.fixture_lamp", "off")
        h.ha.set_state("light.fixture_lamp", "on")
        await h.clock.advance(0)
        (d3,) = of_type(c.drain(), "diff")
        assert (d3["seq"], d3["changes"], d3["removed"]) == (
            3,
            {"lamp": {"on": True}},
            [],
        )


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
    return {
        "type": "command",
        "requestId": request_id,
        "epoch": epoch,
        "actionId": action,
        "args": {"on": on},
    }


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
            msg = command(
                snap["epoch"],
                on=bad.get("on", True),
                action=str(bad.get("action", "lamp.set")),
            )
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
async def test_unlisted_action_logged_with_reason(
    caplog: pytest.LogCaptureFixture,
) -> None:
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
async def test_reconnect_drill_fresh_snapshot_within_ten_seconds() -> None:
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
        fresh = None
        while h.clock.now() - answered_at <= 10 and fresh is None:
            for m in await h.tick(c, 0.25, step=0.25):
                assert m["type"] != "diff"  # never a diff onto the pre-restart snapshot
                if m["type"] == "snapshot":
                    fresh = (h.clock.now(), m)
        assert fresh is not None
        at, resync = fresh
        assert at - answered_at <= 10
        assert resync == {
            "type": "snapshot",
            "requestId": "r-hello",  # the server-initiated resync answers the current view request
            "viewId": "home",
            "epoch": resync["epoch"],
            "seq": 0,
            "available": True,
            "model": {"lamp": {"on": True}},
            "schemaVersion": 1,
        }
        assert resync["epoch"] > snap["epoch"]
        assert h.ha.subscriptions == [["light.fixture_lamp"], ["light.fixture_lamp"]]
        await c.send(command(snap["epoch"], "c-old", False))
        assert of_type(c.drain(), "result") == [{"type": "result", "requestId": "c-old", "status": "rejected"}]
        assert h.ha.service_calls == []
        await c.send(command(resync["epoch"], "c-after", False))
        assert {
            "type": "result",
            "requestId": "c-after",
            "status": "confirmed",
        } in of_type(c.drain(), "result")


async def _restart_ha(h: Harness, c: PanelClient) -> None:
    h.ha.go_down()
    await h.clock.advance(0)
    await h.tick(c, 3)
    h.ha.up = True
    await h.tick(c, 3)
    assert h.gateway.upstream.available and h.gateway.upstream.generation == 2


@async_test
async def test_pre_restart_epoch_rejected_before_fresh_snapshot(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, "panel_gateway")

    async def not_yet(self: Session) -> bool:
        return False  # hold the window between HA recovery and the fresh snapshot open

    async with Harness() as h:
        c = await h.client()
        (snap,) = c.drain()
        monkeypatch.setattr(Session, "_resync_if_new_generation", not_yet)
        await _restart_ha(h, c)
        assert of_type(c.drain(), "snapshot") == []
        await c.send(command(snap["epoch"]))
        assert of_type(c.drain(), "result") == [{"type": "result", "requestId": "c1", "status": "rejected"}]
        assert "reason=stale_generation" in caplog.text
        assert h.ha.service_calls == []


@async_test
async def test_queued_command_from_old_generation_rejected_at_dispatch(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO, "panel_gateway")
    async with Harness() as h:
        c = await h.client()
        (snap,) = c.drain()
        (session,) = h.gateway._sessions
        await _restart_ha(h, c)
        item = _Queued("c-q", snap["epoch"], 1, LAMP_SET, {"on": True})
        session.epoch = snap["epoch"]  # even a matching epoch cannot carry an old generation
        await session._dispatch(item)
        assert {"type": "result", "requestId": "c-q", "status": "rejected"} in of_type(c.drain(), "result")
        assert "reason=stale_generation_at_dispatch" in caplog.text
        assert h.ha.service_calls == []
        with pytest.raises(UpstreamError):
            await h.gateway.upstream.call_service(ServiceCall("light", "turn_on", "light.fixture_lamp"), 1)
        assert h.ha.service_calls == []


# --- confirmation needs a post-dispatch observation -----------------------------------


@async_test
async def test_ack_without_observation_is_not_confirmed() -> None:
    async with Harness(states={"light.fixture_lamp": "on"}) as h:
        c = await h.client()
        (snap,) = c.drain()
        assert snap["model"] == {"lamp": {"on": True}}
        await c.send(command(snap["epoch"], on=True))  # already on: HA acks, no state event
        assert of_type(c.drain(), "result") == [{"type": "result", "requestId": "c1", "status": "accepted"}]
        assert len(h.ha.service_calls) == 1
        await h.clock.advance(3.1)
        assert of_type(c.drain(), "result") == [{"type": "result", "requestId": "c1", "status": "error"}]


@async_test
async def test_change_by_another_context_does_not_confirm() -> None:
    async with Harness() as h:
        h.ha.apply_service_calls = False
        c = await h.client()
        (snap,) = c.drain()
        await c.send(command(snap["epoch"], on=True))
        h.ha.set_state("light.fixture_lamp", "on")  # someone else's change, its own context
        await h.clock.advance(0)
        msgs = c.drain()
        assert of_type(msgs, "diff")[0]["changes"] == {"lamp": {"on": True}}
        assert of_type(msgs, "result") == [{"type": "result", "requestId": "c1", "status": "accepted"}]
        await h.clock.advance(3.1)
        assert of_type(c.drain(), "result") == [{"type": "result", "requestId": "c1", "status": "error"}]


@async_test
async def test_observation_before_ack_still_confirms() -> None:
    async with Harness() as h:
        h.ha.event_before_ack = True
        c = await h.client()
        (snap,) = c.drain()
        await c.send(command(snap["epoch"], on=True))
        assert of_type(c.drain(), "result") == [
            {"type": "result", "requestId": "c1", "status": "accepted"},
            {"type": "result", "requestId": "c1", "status": "confirmed"},
        ]


# --- subscription scope follows authorised active views -------------------------------


@async_test
async def test_no_subscription_without_views_or_for_empty_views() -> None:
    async with Harness() as h:
        assert h.ha.subscriptions == []
        c = await h.client(view="rooms")
        (snap,) = c.drain()
        assert snap["model"] == {} and snap["available"] is True
        assert h.ha.subscriptions == [] and h.ha.active_scopes() == []
        assert "light.fixture_lamp" not in h.gateway.upstream.states


@async_test
async def test_scope_follows_navigation_and_disconnect() -> None:
    async with Harness() as h:
        c = await h.client(view="rooms")
        c.drain()
        await c.send({"type": "view", "viewId": "rooms/kitchen", "requestId": "r1"})
        (s1,) = of_type(c.drain(), "snapshot")
        assert s1["model"] == {"lamp": {"on": False}}
        assert h.ha.active_scopes() == [["light.fixture_lamp"]]
        await c.send({"type": "view", "viewId": "rooms", "requestId": "r2"})
        c.drain()
        assert h.ha.active_scopes() == [] and len(h.ha.unsubscribes) == 1
        assert h.gateway.upstream.states == {}
        h.ha.set_state("light.fixture_lamp", "on")
        await h.clock.advance(0)
        assert of_type(c.drain(), "diff") == []
        await c.send({"type": "view", "viewId": "home", "requestId": "r3"})
        (s3,) = of_type(c.drain(), "snapshot")
        assert s3["model"] == {"lamp": {"on": True}}
        await c.disconnect()
        await h.clock.advance(0)
        assert h.ha.active_scopes() == []
        assert all(ids for ids in h.ha.subscriptions)  # never an empty or unfiltered subscribe


@async_test
async def test_scope_is_shared_and_released_with_last_display() -> None:
    async with Harness() as h:
        a = await h.client(view="home")
        b = await h.client(token=SESSION_RO, view="home")
        a.drain(), b.drain()
        assert h.ha.active_scopes() == [["light.fixture_lamp"]]
        await a.disconnect()
        await h.clock.advance(0)
        assert h.ha.active_scopes() == [["light.fixture_lamp"]]
        await b.disconnect()
        await h.clock.advance(0)
        assert h.ha.active_scopes() == []


@async_test
async def test_a_room_left_before_it_is_answered_is_never_answered() -> None:
    rows = {view: ("light.fixture_lamp" if view == "home" else "light.fixture_other") for view in VIEW_IDS}
    async with Harness(policy=load_policy({"version": 1, "views": {
        view: [{"id": f"lamp_{n}", "entity": entity, "group": "health" if view == "home" else "lights", "label": "Lamp", "attributes": []}]
        for n, (view, entity) in enumerate(rows.items())
    }})) as h:
        h.ha.states["light.fixture_other"] = "on"
        c = await h.client(view="home")
        c.drain()
        h.ha.hold_sub_events = True  # Home Assistant is slow to answer about the room
        await c.send({"type": "view", "viewId": "rooms/shed", "requestId": "r-room"})
        await h.clock.advance(0)
        assert c.drain() == []
        (session,) = h.gateway._sessions
        assert session.epoch is None  # nothing can be commanded meanwhile
        await c.send({"type": "view", "viewId": "home", "requestId": "r-home"})
        await h.clock.advance(0)
        assert (session.view_id, session.request_id) == ("home", "r-home")  # read while the room still waits
        h.ha.hold_sub_events = False
        h.ha.release_sub_events()
        await h.clock.advance(0)
        (home,) = of_type(c.drain(), "snapshot")
        assert (home["viewId"], home["requestId"], home["available"]) == ("home", "r-home", True)
        assert h.ha.active_scopes() == [["light.fixture_lamp"]]


@async_test
async def test_a_view_that_fails_ends_the_session_so_the_display_can_reconnect() -> None:
    async with Harness() as h:
        c = await h.client(view="home")

        async def broken() -> None:
            raise RuntimeError("made up")

        h.gateway.refresh_scope = broken  # type: ignore[method-assign]
        await c.send({"type": "view", "viewId": "rooms", "requestId": "r-room"})
        del h.gateway.refresh_scope
        await h.clock.advance(0)
        assert c.task is not None and c.task.done()


@async_test
async def test_upstream_reconnect_subscribes_only_current_scope() -> None:
    async with Harness() as h:
        c = await h.client(view="home")
        c.drain()
        h.ha.go_down()
        await h.clock.advance(0)
        await c.send({"type": "view", "viewId": "rooms", "requestId": "r1"})  # scope shrinks while down
        await h.tick(c, 3)
        h.ha.up = True
        await h.tick(c, 3)
        assert h.gateway.upstream.available
        assert h.ha.subscriptions == [["light.fixture_lamp"]]  # nothing re-subscribed for the old scope
        assert h.ha.active_scopes() == []


# --- native socket closure during a service send --------------------------------------


@pytest.mark.parametrize(
    "exc",
    [ConnectionError("closed"), ConnectionClosed(None, None)],
    ids=["translated", "native-websockets"],
)
def test_socket_closed_during_send_is_error_and_session_survives(
    exc: BaseException,
) -> None:
    @async_test
    async def run() -> None:
        async with Harness() as h:
            c = await h.client()
            (snap,) = c.drain()
            h.ha.fail_send_on_call = exc
            await c.send(command(snap["epoch"], "c1", True))
            await h.clock.advance(0)
            assert {"type": "result", "requestId": "c1", "status": "error"} in of_type(c.drain(), "result")
            assert c.close_code is None
            msgs = await h.tick(c, 5, step=0.25)
            (fresh,) = of_type(msgs, "snapshot")
            await c.send(command(fresh["epoch"], "c2", True))  # the dispatcher is still running
            assert {
                "type": "result",
                "requestId": "c2",
                "status": "confirmed",
            } in of_type(c.drain(), "result")

    run()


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
async def test_telemetry_validated_capped_and_rate_limited(
    caplog: pytest.LogCaptureFixture,
) -> None:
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


@pytest.mark.parametrize("other", [SESSION_A, SESSION_RO])
@async_test
async def test_pending_upgrade_reserves_capacity_until_cancelled(other: str) -> None:
    import asyncio
    from unittest.mock import AsyncMock, Mock

    from fastapi import WebSocket

    from panel_gateway.protocol import CLOSE_BUSY

    # Test the per-display cap and the global cap independently.
    async with Harness(max_sessions=2 if other == SESSION_A else 1, max_sessions_per_display=1) as h:
        started = asyncio.Event()

        async def held_accept() -> None:
            started.set()
            await asyncio.Event().wait()

        pending = Mock(spec=WebSocket)
        pending.headers = {"origin": ORIGIN}
        pending.cookies = {"panel_session": SESSION_A}
        pending.accept = AsyncMock(side_effect=held_accept)
        task = asyncio.create_task(h.gateway.handle(pending))
        try:
            await asyncio.wait_for(started.wait(), timeout=2)
            second = await h.client(token=other, view=None)
            assert not second.accepted and second.close_code == CLOSE_BUSY
            assert not h.gateway.scope()
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert h.gateway.session_count == 0
        assert (await h.client(token=other)).accepted
