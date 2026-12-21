"""OP1347: real snapshot grants for three isolated synthetic displays.

A separate read-only gateway proves LAN identity mapping with synthetic forwarding
headers. The action exercise remains token-only; no LAN write admission is enabled.
"""

from __future__ import annotations

import asyncio
import json
import sys
from dataclasses import replace
from typing import Any

from bindings.compile import VIEWS, compile_views
from panel_gateway.config import ConfigError, DisplayIdentity, token_digest
from panel_gateway.connected import PROFILE_ID, load_policy, project_view
from panel_gateway.gateway import Gateway
from panel_gateway.room_levels import display_percent
from panel_gateway.room_pilot import (
    PILOT_PROFILE_ID,
    ROOM,
    RoomPilot,
    compile_room_pilot,
)
from panel_gateway.room_power import item_key
from panel_gateway.server import create_app
from tests.fakes import PanelClient
from tests.harness import ORIGIN, Harness

# Published card identifiers select real curated projection code. Every reading,
# identity, address, credential and transport below is a local test fixture.
LIGHT = "light.downstairs_kitchen_lights"
OTHER = "light.downstairs_dining_room_table_light"
KEY, OTHER_KEY = item_key(ROOM, LIGHT), item_key(ROOM, OTHER)
ADDRESSES = {"a": "192.168.77.11", "b": "192.168.77.12", "c": "192.168.77.13"}
TOKENS = {name: f"synthetic-pilot-session-{name}" for name in ADDRESSES}


def fixture():
    source = {"home": {"weather.synthetic_pilot": "weather"}}
    states = {"weather.synthetic_pilot": "16"}
    for index, view in enumerate(VIEWS[1:]):
        entity = f"sensor.synthetic_pilot_room_{index}"
        source[view] = {entity: "sensors"}
        states[entity] = "20"
    source[ROOM] = {LIGHT: "lights", OTHER: "lights"}
    states.update({LIGHT: "on", OTHER: "off"})
    binding = compile_views({"source": source, "labels": {LIGHT: "Fixture label", OTHER: "Fixture label"}})
    identities = {
        address: DisplayIdentity(f"synthetic-pilot-display-{name}", PROFILE_ID)
        for name, address in ADDRESSES.items()
    }
    readonly = compile_room_pilot(binding, identities)
    grant = {"view": ROOM, "key": KEY, "entity": LIGHT}
    compiled = compile_room_pilot(binding, identities, {
        "enabled": True, "target": grant, "power_grants": [grant],
        "level_grants": [grant], "display_addresses": [ADDRESSES["a"], ADDRESSES["b"]],
    })
    policy = compiled.policy
    attrs = {LIGHT: {"brightness": 128}}
    plain = load_policy(binding)
    for view in VIEWS:
        assert project_view(policy, view, states, attrs) == project_view(plain, view, states, attrs)
    model = project_view(policy, ROOM, states, attrs)
    assert model[KEY]["label"] == "Kitchen Main Lights"
    assert model[KEY]["roomSection"] == "" and model[KEY]["roomOrder"] == 1
    assert display_percent("light", model[KEY]) == 50
    assert model[OTHER_KEY]["label"] == "Dining Main Light"
    assert not policy.features[OTHER_KEY].actions
    assert set(policy.actions) == {KEY + ".set", KEY + ".level"}
    assert not policy.profiles[PROFILE_ID].actions
    assert policy.profiles[PILOT_PROFILE_ID].actions == frozenset(policy.actions)
    assert compiled.lan_displays[ADDRESSES["c"]] == readonly.lan_displays[ADDRESSES["c"]]
    return readonly, compiled, states, attrs


async def verify_lan_mapping(readonly: RoomPilot, compiled: RoomPilot, states: dict[str, str]) -> None:
    """Use real read-only LAN validation and admission, without granting LAN actions."""
    h = Harness(states=states, policy=readonly.policy)
    h.config = replace(h.config, displays={}, lan_displays=readonly.lan_displays)
    assert not h.config.policy.actions and not h.config.displays
    try:
        replace(h.config, policy=compiled.policy, lan_displays=compiled.lan_displays)
    except ConfigError as exc:
        assert str(exc) == "LAN admission requires an exclusively read-only address map"
    else:
        raise AssertionError("LAN action admission must remain prohibited")
    h.gateway = Gateway(h.config, transport=h.ha, clock=h.clock)
    h.app = create_app(h.gateway)

    async def connect(headers: dict[str, str]) -> PanelClient:
        client = PanelClient(h.app, headers)
        h.clients.append(client)
        await client.connect()
        return client

    async with h:
        for name, address in ADDRESSES.items():
            client = await connect({"origin": ORIGIN, "x-forwarded-for": address})
            assert client.accepted
            expected = readonly.lan_displays[address]
            admitted = [session for session in h.gateway._sessions if session.identity == expected]
            assert len(admitted) == 1
            assert admitted[0].profile == readonly.policy.profiles[PROFILE_ID]
            selected = compiled.lan_displays[address]
            assert selected.display_id == admitted[0].identity.display_id
            assert selected.profile_id == (PILOT_PROFILE_ID if name in {"a", "b"} else PROFILE_ID)
            await client.send({"type": "hello", "version": 1, "viewId": ROOM, "requestId": "lan-proof"})
            await h.clock.advance(0)
            snapshots = [message for message in client.drain() if message["type"] == "snapshot"]
            assert snapshots and all("grants" not in message for message in snapshots)
        for headers, code in (
            ({"origin": ORIGIN, "cookie": f"panel_session={TOKENS['a']}"}, 4401),
            ({"origin": ORIGIN, "x-forwarded-for": "192.168.77.99"}, 4401),
            ({"origin": ORIGIN, "x-forwarded-for": f"{ADDRESSES['a']}, {ADDRESSES['b']}"}, 4401),
            ({"x-forwarded-for": ADDRESSES["a"]}, 4403),
        ):
            denied = await connect(headers)
            assert not denied.accepted and denied.close_code == code
        assert not h.ha.service_calls


def verify_call(frame: dict[str, Any], call: dict[str, Any]) -> tuple[str, dict[str, int]]:
    """Assert the entire synthetic HA payload, including absence of extra data."""
    action, args = frame["actionId"], frame["args"]
    expected: dict[str, Any] = {
        "type": "call_service", "domain": "light", "target": {"entity_id": LIGHT},
    }
    if action == KEY + ".set":
        assert set(args) == {"on"} and type(args["on"]) is bool
        state = "on" if args["on"] else "off"
        expected["service"] = "turn_on" if args["on"] else "turn_off"
        attributes = {}
    else:
        assert action == KEY + ".level"
        assert set(args) == {"percent"} and type(args["percent"]) is int
        percent = args["percent"]
        assert 0 <= percent <= 100
        state = "on" if percent else "off"
        expected["service"] = "turn_on" if percent else "turn_off"
        attributes = {"brightness": (255 * percent + 50) // 100} if percent else {}
        if attributes:
            expected["service_data"] = attributes
    assert type(call["id"]) is int
    assert {key: value for key, value in call.items() if key != "id"} == expected
    return state, attributes


async def main():
    readonly, compiled, states, attributes = fixture()
    await verify_lan_mapping(readonly, compiled, states)
    policy = compiled.policy
    h = Harness(states=states, policy=policy)
    h.ha.attributes = attributes
    h.ha.apply_service_calls = False  # ACK is never an observed physical change.
    h.config.displays.clear()
    for name, token in TOKENS.items():
        h.config.displays[token_digest(token)] = compiled.lan_displays[ADDRESSES[name]]
    assert not h.config.lan_displays
    identities = {name: compiled.lan_displays[address] for name, address in ADDRESSES.items()}
    hidden = set(policy.entity_ids) | set(TOKENS.values()) | set(ADDRESSES.values())
    hidden |= {identity.display_id for identity in identities.values()}
    hidden |= {identity.profile_id for identity in identities.values()}
    async with h:
        clients = {name: await h.client(token=TOKENS[name], view=None) for name in ADDRESSES}
        assert all(client.accepted for client in clients.values())
        assert len({identity.display_id for identity in identities.values()}) == 3
        pending = None
        verified_calls = 0
        print(json.dumps({"key": KEY, "other": OTHER_KEY}), flush=True)
        for line in sys.stdin:
            request = json.loads(line)
            assert set(request) == {"client", "frames"}
            name, incoming = request["client"], request["frames"]
            assert name in clients and type(incoming) is list
            confirmations = []
            conflicts = []
            for frame in incoming:
                before = len(h.ha.service_calls)
                if frame == "deliver":
                    assert pending is not None and h.gateway.upstream.available
                    issuer, request_id, state, attrs, context = pending
                    pending = None
                    h.ha.states[LIGHT] = state
                    h.ha.attributes.setdefault(LIGHT, {}).update(attrs)
                    h.ha.contexts[LIGHT] = context
                    # Include the observed attributes in this event itself. A
                    # cached brightness or an ACK cannot confirm a level change.
                    h.ha.push_raw_event({"c": {LIGHT: {"+": {
                        "s": state, "a": dict(h.ha.attributes[LIGHT]), "c": context,
                    }}}})
                    await h.clock.advance(0)
                    observed = h.gateway.project(ROOM)[KEY]
                    assert observed["state"] == state
                    assert all(observed["attributes"].get(key) == value for key, value in attrs.items())
                    confirmations.append((issuer, request_id))
                elif frame == "outage":
                    h.ha.go_down()
                    await h.clock.advance(0)
                    assert not h.gateway.upstream.available
                    pending = None  # an interrupted observation is never replayed
                elif frame == "resume":
                    h.ha.up = True
                    for _ in range(10):
                        await h.clock.advance(0.25)
                        if h.gateway.upstream.available:
                            break
                    assert h.gateway.upstream.available
                else:
                    assert type(frame) is dict
                    conflict = (
                        pending is not None and pending[0] != name and name in {"a", "b"}
                        and frame.get("type") == "command" and frame.get("actionId") in policy.actions
                    )
                    if frame.get("type") == "command":
                        context = h.ha.new_context()
                        h.ha.ack_context = context
                    await clients[name].send(frame)
                    await h.clock.advance(0)
                    if conflict:
                        assert len(h.ha.service_calls) == before
                        conflicts.append((name, frame["requestId"]))
                    if len(h.ha.service_calls) != before:
                        assert name in {"a", "b"} and frame["type"] == "command"
                        assert pending is None and len(h.ha.service_calls) == before + 1
                        state, attrs = verify_call(frame, h.ha.service_calls[-1])
                        pending = (name, frame["requestId"], state, attrs, context)
                        verified_calls += 1
                await h.clock.advance(0)
                assert len(h.ha.service_calls) == verified_calls
            await h.clock.advance(0.3)
            frames = {name: client.drain() for name, client in clients.items()}
            for name, messages in frames.items():
                profile = policy.profiles[identities[name].profile_id]
                for message in messages:
                    if message["type"] == "snapshot":
                        view = policy.views[message["viewId"]]
                        expected = sorted(
                            action_id for action_id in profile.actions
                            if message["available"] and policy.actions[action_id].feature in view.features
                        )
                        if expected:
                            assert name in {"a", "b"} and message["viewId"] == ROOM
                            assert message.get("grants") == expected
                        else:
                            assert "grants" not in message
                assert clients[name].close_code is None
            for issuer, request_id in conflicts:
                assert any(message.get("requestId") == request_id and message.get("status") == "rejected"
                           for message in frames[issuer])
            for issuer, request_id in confirmations:
                assert any(message.get("requestId") == request_id and message.get("status") == "confirmed"
                           for message in frames[issuer])
            wire = json.dumps({"frames": frames, "calls": verified_calls})
            assert not any(value in wire for value in hidden)
            print(wire, flush=True)
        assert pending is None


if __name__ == "__main__":
    asyncio.run(main())
