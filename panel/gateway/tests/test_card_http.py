"""Exercise the LAN card endpoint in process with synthetic displays and HA."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Callable, Coroutine
from types import ModuleType
from typing import Any

import pytest
from httpx2 import ASGITransport, AsyncClient, Response

from panel_gateway import climate_actions, lunch_actions, music_actions
from panel_gateway.card_context import CardContext
from panel_gateway.card_http import mount_card_actions
from panel_gateway.lan_controls import LanControls, compile_lan_controls
from panel_gateway.room_power import item_key
from tests.fakes import PanelClient, settle
from tests.harness import ORIGIN, async_test, of_type
from tests.test_lan_controls import (
    FIRST,
    READER,
    SECOND,
    LanHarness,
    approval,
    identities,
)
from tests.test_room_device_policy import FAN, LAMP, OTHER, ROOM, binding, grant

PATH = "/assets/card-actions"
Payload = dict[str, Any]
Handler = Callable[[CardContext, Payload], Coroutine[Any, Any, Payload]]


async def handle(ctx: CardContext, body: Payload) -> Payload:
    if body == {"op": "read"}:
        return {"state": ctx.states[LAMP]}
    if body == {"op": "step"}:
        await ctx.call("script", "fixture_relay", None, {"command": "step", "payload": "{}"})
        return {"pending": True}
    if body == {"op": "dim"}:
        ack = await ctx.call("light", "turn_on", LAMP, {"brightness": 40})
        return {"ack": "context" in ack}
    raise ValueError("rejected")


class FixtureModule(ModuleType):
    handle: Handler
    SERVICES: frozenset[tuple[str, str]]
    TARGETS: frozenset[str]
    FIELDS: dict[str, frozenset[str]]
    SHARED: frozenset[str]
    RETURNS: frozenset[tuple[str, str]]


def module(handler: Handler = handle) -> FixtureModule:
    mod = FixtureModule("fixture_actions")
    mod.handle = handler
    mod.SERVICES = frozenset({("script", "fixture_relay"), ("light", "turn_on")})
    mod.TARGETS = frozenset({LAMP})
    mod.FIELDS = {LAMP: frozenset({"queue"})}
    return mod


class Cards(LanHarness):
    def __init__(self, handler: Handler = handle, *, result: LanControls | None = None, **additional: ModuleType) -> None:
        super().__init__(result, card_actions="music" in additional)
        self.ha.attributes[LAMP] = {**self.ha.attributes[LAMP], "queue": [{"index": 1}]}
        mount_card_actions(self.app, self.gateway, {"board": module(handler), **additional}, music_origin="https://music.test")

    async def display_epoch(self, address: str = FIRST, view: str = "home") -> tuple[PanelClient, int]:
        client = await self.display(address, view=view)
        snap = of_type(client.drain(), "snapshot")[-1]
        assert snap["available"] and "queue" not in json.dumps(snap)
        return client, snap["epoch"]

    async def request(
        self, epoch: object, op: str = "step", *, address: str = FIRST, method: str = "POST",
        raw: bytes | None = None, extra: list[tuple[str, str]] | None = None, path: str = PATH,
        **overrides: str | None,
    ) -> Response:
        headers: dict[str, str | None] = {
            "origin": ORIGIN, "sec-fetch-site": "same-origin", "content-type": "application/json",
            "x-panel-epoch": str(epoch), "x-forwarded-for": address,
        }
        headers.update({k.replace("_", "-"): v for k, v in overrides.items()})
        data = json.dumps({"name": "board", "body": {"op": op}}).encode() if raw is None else raw
        pairs = [(k, v) for k, v in headers.items() if v is not None] + (extra or [])
        async with AsyncClient(transport=ASGITransport(app=self.app), base_url=ORIGIN) as client:
            result = await client.request(method, path, content=data, headers=pairs)
        assert result.headers["cache-control"] == "no-store"
        assert "location" not in result.headers
        if result.status_code != 200:
            assert result.content == b""
        return result


@async_test
async def test_only_active_control_home_epoch_can_read_or_write() -> None:
    async with Cards() as r:
        assert (await r.request(1)).status_code == 403
        client, epoch = await r.display_epoch()
        _, viewer = await r.display_epoch(READER)
        _, room = await r.display_epoch(SECOND, ROOM)
        for request in (
            r.request(epoch, address=SECOND), r.request(viewer, "read", address=READER),
            r.request(room, address=SECOND), r.request(epoch, origin=None), r.request(epoch, origin=ORIGIN + ".other"),
            r.request(epoch, sec_fetch_site="same-site"), r.request(epoch, x_panel_epoch=None),
            r.request("0" + str(epoch)), r.request(epoch, extra=[("x-forwarded-for", FIRST)]),
            r.request(epoch, extra=[("x-panel-epoch", str(epoch))]), r.request(epoch, extra=[("origin", ORIGIN)]),
            r.request(epoch, path=PATH + "?query"), r.request(epoch, method="GET"),
        ):
            assert (await request).status_code in {400, 403, 405}
        await client.send({"type": "view", "viewId": "home", "requestId": "resync"})
        assert (await r.request(epoch)).status_code == 403
        assert not r.ha.service_calls


@async_test
async def test_exact_handler_envelope_and_strict_json() -> None:
    async with Cards() as r:
        _, epoch = await r.display_epoch()
        for raw in (
            b'{"name":"other","body":{"op":"step"}}',
            b'{"name":"board","body":{"op":"step"},"target":"all"}',
            b'{"name":"board","body":{"op":"step","op":"step"}}',
            b'{"name":"board","body":{"op":"step","command":"call"}}',
            b'{"name":"board","body":{"op":"step","x":1e999}}',
            b'{"name":"board","body":{"op":"step","x":NaN}}',
            b'{"name":[],"body":{}}', b'{"name":"board","body":[]}', b'\xff', b'[' * 5000,
        ):
            assert (await r.request(epoch, raw=raw)).status_code in {400, 422}
        assert not r.ha.service_calls


@async_test
async def test_framing_and_size_checked_before_dispatch() -> None:
    async with Cards() as r:
        _, epoch = await r.display_epoch()
        assert (await r.request(epoch, raw=b"x" * 1_000_000)).status_code == 413
        assert (await r.request(epoch, content_type="text/plain")).status_code == 400
        assert (await r.request(epoch, content_encoding="gzip")).status_code == 400
        assert (await r.request(epoch, content_length="1")).status_code == 400
        assert (await r.request(epoch, content_length="4096")).status_code == 400
        assert (await r.request(epoch, transfer_encoding="chunked")).status_code == 400
        assert not r.ha.service_calls


@async_test
async def test_only_typed_operations_reach_the_existing_socket() -> None:
    async with Cards() as r:
        _, epoch = await r.display_epoch()
        assert (await r.request(epoch, "read")).json() == {"state": "on"}
        assert (await r.request(epoch)).json() == {"pending": True}
        assert (await r.request(epoch, "dim")).json() == {"ack": True}
        relay, light = r.ha.service_calls
        assert relay == {
            "id": relay["id"], "type": "call_service", "domain": "script", "service": "fixture_relay",
            "service_data": {"command": "step", "payload": "{}"},
        }
        assert light == {
            "id": light["id"], "type": "call_service", "domain": "light", "service": "turn_on",
            "target": {"entity_id": LAMP}, "service_data": {"brightness": 40},
        }
        assert r.ha.connect_attempts == 1
        assert r.ha.subscriptions == [sorted(r.config.policy.view_entities("home"))]


@async_test
async def test_context_rejects_undeclared_calls_and_extra_targets() -> None:
    async def check(ctx: CardContext, body: Payload) -> Payload:
        for domain, service, target, data in (
            ("script", "unapproved", None, {}), ("script", "fixture_relay", LAMP, {}),
            ("light", "turn_on", None, {}), ("light", "turn_on", "light.other", {}),
            ("light", "turn_on", LAMP, {"entity_id": "all"}), ("light", "turn_on", LAMP, {"area_id": "all"}),
            ("light", "turn_on", LAMP, {"target": {"device_id": "other"}}),
        ):
            with pytest.raises(ValueError, match="rejected"):
                await ctx.call(domain, service, target, data)
        return {}

    async with Cards(check) as r:
        _, epoch = await r.display_epoch()
        assert (await r.request(epoch)).status_code == 200
        assert not r.ha.service_calls


@async_test
async def test_private_attributes_follow_deltas_and_do_not_widen_the_scope() -> None:
    async def read(ctx: CardContext, body: Payload) -> Payload:
        assert ctx.valid() and ctx.now > 0
        assert FAN in ctx.entities and FAN not in ctx.states
        assert "friendly_name" not in ctx.attributes.get(LAMP, {})
        return {"queue": ctx.attributes.get(LAMP, {}).get("queue")}

    async with Cards(read) as r:
        _, epoch = await r.display_epoch()
        assert (await r.request(epoch)).json() == {"queue": [{"index": 1}]}
        assert "queue" not in r.gateway.upstream.attributes.get(LAMP, {})
        for event, expected in (
            ({"c": {LAMP: {"+": {"a": {"queue": [2]}}}}}, [2]),
            ({"c": {LAMP: {"-": {"a": ["queue"]}}}}, None),
            ({"a": {LAMP: {"s": "on", "a": {"queue": [3]}}}}, [3]),
            ({"r": [LAMP]}, None),
        ):
            r.ha.push_raw_event(event)
            await settle()
            assert (await r.request(epoch)).json() == {"queue": expected}


@async_test
async def test_lock_spans_displays_and_cannot_outlive_home_admission() -> None:
    started, release = asyncio.Event(), asyncio.Event()

    async def hold(ctx: CardContext, body: Payload) -> Payload:
        started.set()
        await release.wait()
        return await handle(ctx, body)

    async with Cards(hold) as r:
        client, epoch = await r.display_epoch()
        _, other = await r.display_epoch(SECOND)
        pending = asyncio.create_task(r.request(epoch))
        async with asyncio.timeout(2):
            await started.wait()
        assert (await r.request(other, address=SECOND)).status_code == 429
        await client.send({"type": "view", "viewId": ROOM, "requestId": "leave"})
        release.set()
        assert (await pending).status_code == 403
        assert not r.ha.service_calls
        assert (await r.request(other, address=SECOND)).status_code == 200


@async_test
async def test_a_declared_read_needs_no_turn_and_takes_none() -> None:
    held, release = asyncio.Event(), asyncio.Event()

    async def hold(ctx: CardContext, body: Payload) -> Payload:
        if body == {"op": "step"} or held.is_set():
            return await handle(ctx, body)
        held.set()
        await release.wait()
        return await handle(ctx, body)

    shared = module(hold)
    shared.SHARED = frozenset({"read"})
    async with Cards(board=shared) as r:
        _, epoch = await r.display_epoch()
        _, other = await r.display_epoch(SECOND)
        waiting = asyncio.create_task(r.request(epoch, "read"))
        async with asyncio.timeout(2):
            await held.wait()
        # A display that waits for news holds back neither the other one's reads nor its commands.
        assert (await r.request(other, "read", address=SECOND)).status_code == 200
        assert (await r.request(other, address=SECOND)).status_code == 200
        release.set()
        assert (await waiting).status_code == 200
        assert len(r.ha.service_calls) == 1


@async_test
async def test_uncertain_write_timeout_is_never_retried() -> None:
    async with Cards() as r:
        _, epoch = await r.display_epoch()
        r.ha.hold_acks = True
        pending = asyncio.create_task(r.request(epoch))
        await r.clock.advance(r.config.limits.service_timeout)
        assert (await pending).status_code == 504
        r.ha.release_acks()
        assert (await r.request(epoch, "read")).status_code == 200
        assert len(r.ha.service_calls) == 1


@async_test
async def test_unauthorized_post_never_reads_body_and_body_cannot_outlive_epoch() -> None:
    async with Cards() as r:
        _, guest = await r.display_epoch(READER)
        client, home = await r.display_epoch()
        body = b'{"name":"board","body":{"op":"step"}}'
        reads = []

        async def chunks() -> AsyncIterator[bytes]:
            reads.append("body")
            yield body[:10]
            await client.send({"type": "view", "viewId": ROOM, "requestId": "leave"})
            yield body[10:]

        async with AsyncClient(transport=ASGITransport(app=r.app), base_url=ORIGIN) as http:
            for ip, epoch in ((READER, guest), (FIRST, home)):
                headers = {
                    "origin": ORIGIN, "sec-fetch-site": "same-origin", "content-type": "application/json",
                    "x-panel-epoch": str(epoch), "x-forwarded-for": ip, "content-length": str(len(body)),
                }
                response = await http.post(PATH, content=chunks(), headers=headers)
                assert response.status_code == 403 and not response.content
                assert reads == ([] if ip == READER else ["body"])
        assert not r.ha.service_calls


@async_test
async def test_each_module_sees_only_its_extra_fields_and_calls() -> None:
    async def other(ctx: CardContext, body: Payload) -> Payload:
        assert "queue" not in ctx.attributes.get(LAMP, {})
        assert ctx.attributes[LAMP]["friendly_name"] == "x"
        with pytest.raises(ValueError, match="rejected"):
            await ctx.call("script", "fixture_relay", None, {})
        return {}

    movie = module(other)
    movie.FIELDS = {LAMP: frozenset({"friendly_name"})}
    movie.SERVICES = frozenset()
    async with Cards(movie=movie) as r:
        _, epoch = await r.display_epoch()
        assert (await r.request(epoch, raw=b'{"name":"movie","body":{"op":"read"}}')).status_code == 200
        assert not r.ha.service_calls


@async_test
async def test_saved_context_expired_after_reply_and_epoch_loss_discards_results() -> None:
    contexts: list[CardContext] = []

    async def remember(ctx: CardContext, body: Payload) -> Payload:
        contexts.append(ctx)
        return await handle(ctx, body)

    async with Cards(remember) as r:
        client, epoch = await r.display_epoch()
        assert (await r.request(epoch, "read")).status_code == 200
        assert not contexts[0].valid() and not contexts[0].states and not contexts[0].attributes
        with pytest.raises(ValueError):
            await contexts[0].call("script", "fixture_relay", None, {})
        assert not r.ha.service_calls
        r.ha.hold_acks = True
        pending = asyncio.create_task(r.request(epoch))
        await settle()
        assert len(r.ha.service_calls) == 1
        await client.send({"type": "view", "viewId": ROOM, "requestId": "leave"})
        r.ha.release_acks()
        assert (await pending).status_code == 504


@async_test
async def test_outage_denies_even_reads_without_using_retained_cache() -> None:
    async with Cards() as r:
        _, epoch = await r.display_epoch()
        r.ha.go_down()
        await settle()
        assert (await r.request(epoch, "read")).status_code == 403
        assert (await r.request(epoch)).status_code == 403
        assert not r.ha.service_calls


@async_test
async def test_target_must_be_in_scope_and_available_even_if_declared() -> None:
    async def controls(ctx: CardContext, body: Payload) -> Payload:
        await ctx.call("fan", "turn_on", FAN, {})
        return {}

    movie = module(controls)
    movie.SERVICES = frozenset({("fan", "turn_on")})
    movie.TARGETS = frozenset({FAN})
    async with Cards(movie=movie) as r:
        _, epoch = await r.display_epoch()
        assert FAN in r.gateway.upstream.entity_ids and FAN not in r.gateway.upstream.subscribed
        assert (await r.request(epoch, raw=b'{"name":"movie","body":{"op":"start"}}')).status_code == 503
        r.ha.set_state(LAMP, "unavailable")
        await settle()
        assert (await r.request(epoch, "dim")).status_code == 503
        assert not r.ha.service_calls


@async_test
async def test_requested_response_is_checked_and_returned_only_to_handler() -> None:
    async def fetch(ctx: CardContext, body: Payload) -> Payload:
        ack = await ctx.call("script", "fixture_relay", None, {}, response=True)
        return {"count": len(ack["response"]["rows"])}

    async with Cards(fetch) as r:
        _, epoch = await r.display_epoch()
        assert (await r.request(epoch, "read")).status_code == 504  # ACK lacking the requested response
        r.ha.hold_acks = True
        pending = asyncio.create_task(r.request(epoch, "read"))
        await settle()
        call = r.ha.service_calls[-1]
        assert call["return_response"] is True
        r.ha.connections[0].push({
            "id": call["id"], "type": "result", "success": True,
            "result": {"response": {"rows": ["private"]}, "context": {"id": "fixture"}},
        })
        assert (await pending).json() == {"count": 1}


def test_registration_rejects_unknown_cards_and_wildcard_grants() -> None:
    r = LanHarness()
    with pytest.raises(ValueError):
        mount_card_actions(r.app, r.gateway, {"other": module()})
    bad = module()
    bad.TARGETS = frozenset({"light.*"})
    with pytest.raises(ValueError):
        mount_card_actions(r.app, r.gateway, {"board": bad})
    bad = module()
    bad.SERVICES = frozenset({("script", "*")})
    with pytest.raises(ValueError):
        mount_card_actions(r.app, r.gateway, {"board": bad})


@async_test
async def test_negative_ack_cannot_prove_absence_of_side_effects() -> None:
    async with Cards() as r:
        _, epoch = await r.display_epoch()
        r.ha.hold_acks = True
        pending = asyncio.create_task(r.request(epoch))
        await settle()
        call = r.ha.service_calls[-1]
        r.ha.connections[0].push({"id": call["id"], "type": "result", "success": False, "error": {}})
        assert (await pending).status_code == 504
        assert len(r.ha.service_calls) == 1


@async_test
async def test_another_display_cannot_lend_its_room_subscription_to_home_music() -> None:
    async def read(ctx: CardContext, body: Payload) -> Payload:
        assert not ctx.entities and not ctx.states and not ctx.attributes
        with pytest.raises(ValueError, match="rejected"):
            await ctx.call("light", "turn_on", LAMP, {})
        return {"players": []}

    async with Cards(music=module(read)) as r:
        _, epoch = await r.display_epoch()
        await r.display_epoch(SECOND, ROOM)
        assert LAMP in r.gateway.upstream.subscribed
        reply = await r.request(epoch, raw=b'{"name":"music","body":{"op":"read"}}')
        assert reply.json() == {"players": []}
        assert not r.ha.service_calls


_LOWER, _UPPER = sorted(climate_actions.TARGETS)
_LOWER_SENSOR = "sensor.first_floor_ecobee_temperature"
_UPPER_SENSOR = "binary_sensor.second_floor_ecobee_occupancy"
_MENU = "sensor.school_lunch_menu"
_SELECTED = "input_text.school_lunch_selected_schools"
_SEASON = "binary_sensor.school_lunch_in_season"


def climate_cards(home_grants: frozenset[str], *, lunch: bool = False) -> Cards:
    data = binding()
    grants: list[Payload] = []
    for view in (ROOM, "home"):
        for entity in (_LOWER, _UPPER):
            # Without Home grants one floor is still readable there while
            # the second exists only in another display's room subscription.
            if view == "home" and not home_grants and entity == _UPPER:
                continue
            data["views"][view].append({
                "id": item_key(view, entity), "entity": entity, "label": "Thermostat", "group": "climate",
                "attributes": ["temperature", "target_temp_low", "target_temp_high"],
            })
            if view == ROOM or entity in home_grants:
                grants.append({**grant(entity, view), "actions": ["temperature"]})
    for entity in (_LOWER_SENSOR, _UPPER_SENSOR):
        data["views"]["home"].append({
            "id": item_key("home", entity), "entity": entity, "label": "Reading", "group": "climate", "attributes": [],
        })
    for entity in (_MENU, _SELECTED, _SEASON) if lunch else ():
        data["views"]["home"].append({
            "id": item_key("home", entity), "entity": entity, "label": "Lunch", "group": "lunch", "attributes": [],
        })
    compiled = compile_lan_controls(data, identities(), approval() | {"device_grants": grants})
    cards = (
        Cards(result=compiled, climate=climate_actions, lunch=lunch_actions) if lunch
        else Cards(result=compiled, climate=climate_actions)
    )
    if lunch:
        cards.ha.states |= {_MENU: "ok", _SELECTED: '["North"]', _SEASON: "on"}
        cards.ha.attributes[_MENU] = {"schools": [
            {"name": "North", "year": 2031, "month": 12, "next_month_id": "b" * 24, "days": []},
            {"name": "South", "year": 2031, "month": 12, "days": []},
        ]}
    for entity in (_LOWER, _UPPER):
        cards.ha.states[entity] = "heat_cool"
        cards.ha.attributes[entity] = {
            "hvac_modes": ["off", "heat", "cool", "heat_cool"], "target_temp_low": 67, "target_temp_high": 73,
            "supported_features": 411, "min_temp": 45, "max_temp": 92,
            "preset_modes": ["home", "away"], "preset_mode": "home", "fan_modes": ["auto", "on"], "fan_mode": "auto",
        }
    return cards


def climate_request(op: str, **args: object) -> bytes:
    return json.dumps({"name": "climate", "body": {"op": op, **args}}).encode()


def ends(view: str, entity: str, **degrees: float) -> bytes:
    return climate_request("target", key=item_key(view, entity), mode="heat_cool", **degrees)


@pytest.mark.parametrize("authorized", [frozenset(), frozenset({_LOWER})])
@async_test
async def test_room_temperature_grants_never_supply_home_climate_controls(authorized: frozenset[str]) -> None:
    async with climate_cards(authorized) as r:
        _, epoch = await r.display_epoch()
        await r.display_epoch(SECOND, ROOM)
        assert {_LOWER, _UPPER} <= r.gateway.upstream.subscribed
        for entity in authorized:
            assert (await r.request(epoch, raw=ends("home", entity, low=66))).json() == {"status": "sent"}
        r.ha.service_calls.clear()
        for entity in climate_actions.TARGETS - authorized:
            for raw in (climate_request("mode", key=item_key("home", entity), value="heat"), ends("home", entity, low=66)):
                assert (await r.request(epoch, raw=raw)).status_code == 422
        assert not r.ha.service_calls


@async_test
async def test_home_temperature_grants_allow_both_floors_and_preserve_bound_readings() -> None:
    async with climate_cards(climate_actions.TARGETS) as r:
        _, epoch = await r.display_epoch()
        _, other = await r.display_epoch(SECOND)
        _, viewer = await r.display_epoch(READER)
        assert (await r.request(viewer, raw=ends("home", _LOWER, low=66), address=READER)).status_code == 403
        for entity, address, opened in ((_LOWER, FIRST, epoch), (_UPPER, SECOND, other)):
            key = item_key("home", entity)
            for command in (
                climate_request("mode", key=key, value="heat"), ends("home", entity, low=62, high=90),
                climate_request("preset", key=key, value="away"), climate_request("fan", key=key, value="on"),
            ):
                reply = await r.request(opened, raw=command, address=address)
                assert reply.json() == {"status": "sent"}
                assert r.ha.service_calls[-1]["target"] == {"entity_id": entity}
        assert [call["service"] for call in r.ha.service_calls] == [
            "set_hvac_mode", "set_temperature", "set_preset_mode", "set_fan_mode",
        ] * 2


@async_test
async def test_every_home_display_reads_which_sensors_stand_below_which_thermostat() -> None:
    async with climate_cards(climate_actions.TARGETS) as r:
        r.ha.states[_UPPER] = "unavailable"
        for address, view in ((FIRST, "home"), (READER, "home"), (SECOND, ROOM)):
            (snap,) = of_type((await r.display(address, view)).drain(), "snapshot")
            below = {key: row["members"] for key, row in snap["model"].items() if "members" in row}
            # Without a reading as well, so that no sensor moves when one is lost. This room has no sensors.
            assert below == ({
                item_key("home", _LOWER): [item_key("home", _LOWER_SENSOR)], item_key("home", _UPPER): [item_key("home", _UPPER_SENSOR)],
            } if view == "home" else {})


@async_test
async def test_a_thermostat_acts_from_its_own_room_and_only_from_there() -> None:
    climate_actions._sent.clear()
    async with climate_cards(frozenset({_LOWER}), lunch=True) as r:
        await r.display(SECOND, "home")
        wall = await r.display(FIRST, ROOM)
        (snap,) = of_type(wall.drain(), "snapshot")
        epoch = snap["epoch"]
        assert snap["cards"] == ["climate"]
        # What it offers comes with the reading, so its keys need no question first.
        details = snap["model"][item_key(ROOM, _UPPER)]["details"]
        assert details["target"] == {"min": 45, "max": 92, "step": 1, "one": True, "two": True}
        assert [(keys["op"], keys["now"], [value for value, _ in keys["all"]]) for keys in details["keys"][1:]] == [
            ("preset", "home", ["home", "away"]), ("fan", "auto", ["auto", "on"]),
        ]
        for entity in (_LOWER, _UPPER):
            assert (await r.request(epoch, raw=ends(ROOM, entity, low=66))).json() == {"status": "sent"}
            assert r.ha.service_calls[-1]["target"] == {"entity_id": entity}
        assert len(r.ha.service_calls) == 2
        # A key of Home, another card, another room, a viewer in this room, and an old epoch.
        for raw in (ends("home", _LOWER, low=66), lunch_request("read"), b'{"name":"timer","body":{"op":"read"}}'):
            assert (await r.request(epoch, raw=raw)).status_code == 422
        await wall.send({"type": "view", "viewId": OTHER, "requestId": "next"})
        await settle()
        assert (await r.request(epoch, raw=ends(ROOM, _LOWER, low=65))).status_code == 403
        (there,) = of_type(wall.drain(), "snapshot")
        assert "cards" not in there
        assert (await r.request(there["epoch"], raw=ends(ROOM, _LOWER, low=65))).status_code == 403
        reader = await r.display(READER, ROOM)
        (seen,) = of_type(reader.drain(), "snapshot")
        assert "cards" not in seen and seen["model"][item_key(ROOM, _UPPER)]["details"] == details
        assert (await r.request(seen["epoch"], raw=ends(ROOM, _LOWER, low=65), address=READER)).status_code == 403
        assert len(r.ha.service_calls) == 2


@async_test
async def test_a_slow_change_on_one_wall_never_ends_climate_on_the_other() -> None:
    climate_actions._sent.clear()
    async with climate_cards(climate_actions.TARGETS) as r:
        _, epoch = await r.display_epoch()
        _, other = await r.display_epoch(SECOND)

        async def first(low: float) -> asyncio.Task[Response]:
            task = asyncio.create_task(r.request(epoch, raw=ends("home", _LOWER, low=low)))
            await settle()
            return task

        r.ha.hold_acks = True
        slow = await first(68)
        assert len(r.ha.service_calls) == 1
        # The other wall changes the other thermostat, while the first waits for its answer.
        second = asyncio.create_task(r.request(other, raw=ends("home", _UPPER, high=72), address=SECOND))
        await settle()
        assert len(r.ha.service_calls) == 1, "one change at a time"
        r.ha.hold_acks = False
        r.ha.release_acks()
        assert (await slow).json() == (await second).json() == {"status": "sent"}
        assert [call["target"] for call in r.ha.service_calls] == [{"entity_id": _LOWER}, {"entity_id": _UPPER}]

        # For the same thermostat it is judged after the wait, by what is reported then: another mode is another target.
        r.ha.hold_acks = True
        slow = await first(69)
        second = asyncio.create_task(r.request(other, raw=ends("home", _LOWER, high=72), address=SECOND))
        await settle()
        r.ha.push_raw_event({"c": {_LOWER: {"+": {"s": "heat"}}}})
        await settle()
        r.ha.hold_acks = False
        r.ha.release_acks()
        assert (await slow).json() == {"status": "sent"}
        assert (await second).status_code == 409
        assert len(r.ha.service_calls) == 3


@pytest.mark.parametrize("early", [False, True])
@async_test
async def test_a_pair_is_forgotten_with_the_report_that_settles_it_not_with_the_next_command(early: bool) -> None:
    climate_actions._sent.clear()
    async with climate_cards(climate_actions.TARGETS) as r:
        _, epoch = await r.display_epoch()

        async def report(**changed: float) -> None:
            r.ha.push_raw_event({"c": {_LOWER: {"+": {"a": changed}}}})
            await settle()

        await report(target_temp_low=66, target_temp_high=74)
        r.ha.hold_acks = True
        sent = asyncio.create_task(r.request(epoch, raw=ends("home", _LOWER, high=70)))
        await settle()
        # The thermostat can report the change before Home Assistant has answered the call.
        if early:
            await report(target_temp_high=70)
        r.ha.hold_acks = False
        r.ha.release_acks()
        assert (await sent).json() == {"status": "sent"}
        if not early:
            await report(target_temp_high=70)
        # Somebody sets it back in Home Assistant's own app. No display has sent anything in between.
        await report(target_temp_high=74)
        assert (await r.request(epoch, raw=ends("home", _LOWER, low=67))).json() == {"status": "sent"}
        assert r.ha.service_calls[-1]["service_data"] == {"target_temp_low": 67, "target_temp_high": 74}


@async_test
async def test_two_quick_presses_keep_both_ends_until_the_thermostat_has_reported() -> None:
    climate_actions._sent.clear()
    async with climate_cards(climate_actions.TARGETS) as r:
        _, epoch = await r.display_epoch()
        r.ha.push_raw_event({"c": {_LOWER: {"+": {"a": {"target_temp_low": 66, "target_temp_high": 74}}}}})
        await settle()
        assert (await r.request(epoch, raw=ends("home", _LOWER, high=70))).json() == {"status": "sent"}
        # Reports that say nothing about the target: its fan, the other thermostat, and the same ends again.
        for entity, changed in ((_LOWER, {"fan_mode": "on"}), (_UPPER, {"target_temp_high": 75}), (_LOWER, {"target_temp_high": 74})):
            r.ha.push_raw_event({"c": {entity: {"+": {"a": changed}}}})
            await settle()
        assert (await r.request(epoch, raw=ends("home", _LOWER, low=67))).json() == {"status": "sent"}
        assert r.ha.service_calls[-1]["service_data"] == {"target_temp_low": 67, "target_temp_high": 70}


@pytest.mark.parametrize("raw", [
    ends("home", _LOWER, low=66), climate_request("mode", key=item_key("home", _LOWER), value="heat"),
    climate_request("fan", key=item_key("home", _LOWER), value="on"),
])
@async_test
async def test_a_climate_change_that_home_assistant_refuses_is_refused_and_one_it_never_answers_is_not(raw: bytes) -> None:
    climate_actions._sent.clear()
    async with climate_cards(climate_actions.TARGETS) as r:
        _, epoch = await r.display_epoch()
        r.ha.hold_acks = True
        for reply, status in (({"success": False, "error": {}}, 422), ({"success": True, "result": None}, 504)):
            pending = asyncio.create_task(r.request(epoch, raw=raw))
            await settle()
            r.ha.connections[0].push({"id": r.ha.service_calls[-1]["id"], "type": "result", **reply})
            assert (await pending).status_code == status
        assert len(r.ha.service_calls) == 2


# Lunch and Climate share one endpoint and each has its own rule for two walls. Both cards are the
# real ones here, because a merge can lose either rule and leave its lines in place.
def lunch_request(op: str, **args: object) -> bytes:
    return json.dumps({"name": "lunch", "body": {"op": op, **args}}).encode()


async def menu_on_its_way(r: Cards, epoch: int, monkeypatch: pytest.MonkeyPatch) -> asyncio.Task[Response]:
    """One wall sends for the next menu, has its first answer and waits on. Nothing arrives until ``arrive``."""
    monkeypatch.setattr(lunch_actions, "_fetch", None)
    revision = (await r.request(epoch, raw=lunch_request("read"))).json()["revision"]
    with monkeypatch.context() as soon:
        soon.setattr(lunch_actions, "_CONFIRM_SECONDS", 0)
        tap = await r.request(epoch, raw=lunch_request("month", revision=revision, school="North", direction="next"))
    assert tap.json()["waiting"] is True
    waiting = asyncio.create_task(r.request(epoch, raw=lunch_request("read", wait=True)))
    await settle()
    assert not waiting.done()
    return waiting


async def arrive(r: Cards, waiting: asyncio.Task[Response]) -> None:
    schools = [{**r.ha.attributes[_MENU]["schools"][0], "year": 2032, "month": 1, "next_month_id": "c" * 24}]
    r.ha.push_raw_event({"c": {_MENU: {"+": {"a": {"schools": schools + r.ha.attributes[_MENU]["schools"][1:]}}}}})
    async with asyncio.timeout(2):
        reply = await waiting
    assert reply.json()["months"][0]["month"] == "2032-01" and "waiting" not in reply.json()


@async_test
async def test_lunch_reads_and_settings_take_no_turn_beside_climate(monkeypatch: pytest.MonkeyPatch) -> None:
    async with climate_cards(climate_actions.TARGETS, lunch=True) as r:
        _, epoch = await r.display_epoch()
        _, other = await r.display_epoch(SECOND)
        waiting = await menu_on_its_way(r, epoch, monkeypatch)
        # The other wall looks and opens Settings while the first one waits, and its save is not held up.
        assert (await r.request(other, raw=lunch_request("read"), address=SECOND)).json()["waiting"] is True
        settings = (await r.request(other, raw=lunch_request("settings"), address=SECOND)).json()
        save = lunch_request("save", revision=settings["revision"], indices=[0, 1])
        saving = asyncio.create_task(r.request(other, raw=save, address=SECOND))
        await settle()
        assert len(r.ha.service_calls) == 2
        # A save does take the turn: a second one is refused, a look is not.
        assert (await r.request(epoch, raw=save)).status_code == 429
        assert "choices" in (await r.request(epoch, raw=lunch_request("settings"))).json()
        r.ha.push_raw_event({"c": {_SELECTED: {"+": {"s": '["North", "South"]'}}}})
        async with asyncio.timeout(2):
            assert [row["selected"] for row in (await saving).json()["choices"]] == [True, True]
        await arrive(r, waiting)
        assert len(r.ha.service_calls) == 2


@async_test
async def test_climate_reads_take_no_turn_and_changes_wait_for_theirs_beside_lunch(monkeypatch: pytest.MonkeyPatch) -> None:
    climate_actions._sent.clear()
    async with climate_cards(climate_actions.TARGETS, lunch=True) as r:
        _, epoch = await r.display_epoch()
        _, other = await r.display_epoch(SECOND)
        waiting = await menu_on_its_way(r, epoch, monkeypatch)
        first, second = (ends("home", entity, low=70) for entity in (_LOWER, _UPPER))
        r.ha.hold_acks = True
        slow = asyncio.create_task(r.request(epoch, raw=first))
        await settle()
        later = asyncio.create_task(r.request(other, raw=second, address=SECOND))
        await settle()
        # One change is out, the other wall's waits for it, and neither holds back a look at either card.
        assert [call["domain"] for call in r.ha.service_calls] == ["script", "climate"]
        for raw in (lunch_request("read"), lunch_request("settings")):
            assert (await r.request(other, raw=raw, address=SECOND)).status_code == 200
        r.ha.hold_acks = False
        r.ha.release_acks()
        assert (await slow).json() == (await later).json() == {"status": "sent"}
        assert [call["target"] for call in r.ha.service_calls[1:]] == [{"entity_id": _LOWER}, {"entity_id": _UPPER}]
        await arrive(r, waiting)


_KITCHEN, _STUDY = "media_player.kitchen", "media_player.study"


def music_cards(rooms: dict[str, dict[str, str]] | None = None, *, track: bool = False) -> Cards:
    """The speakers of each room with the one action that it is granted there. Without rooms, two with their volume in one."""
    data = binding()
    grants: list[Payload] = []
    rooms = rooms or {ROOM: {_KITCHEN: "volume", _STUDY: "volume"}}
    for view, speakers in rooms.items():
        for entity, action in speakers.items():
            data["views"][view].append({
                "id": item_key(view, entity), "entity": entity, "label": "Speaker", "group": "media", "attributes": ["volume_level"],
            })
            grants.append({**grant(entity, view), "actions": [action]})
    cards = Cards(result=compile_lan_controls(data, identities(), approval() | {"device_grants": grants}), music=music_actions)
    for entity in {entity for speakers in rooms.values() for entity in speakers}:
        cards.ha.states[entity] = "paused" if track else "idle"
        cards.ha.attributes[entity] = {
            "supported_features": 4 | 2048 | 524288, "volume_level": 0.3,
            "source": "TV", "source_list": ["TV", "Line-in"], "group_members": [],
        } | ({"supported_features": 2, "media_position": 61, "media_duration": 245.2} if track else {})
    return cards


def music_request(op: str, **args: object) -> bytes:
    return json.dumps({"name": "music", "body": {"op": op, **args}}).encode()


@async_test
async def test_a_speakers_sources_and_group_go_through_the_real_card_as_home_assistant_sends_them() -> None:
    async with music_cards() as r:
        _, epoch = await r.display_epoch()

        async def ask(**body: object) -> Response:
            return await r.request(epoch, raw=json.dumps({"name": "music", "body": body}).encode())

        reply = await ask(op="read")
        assert reply.status_code == 200
        kitchen = next(row for row in reply.json()["players"] if row["home"] == item_key("home", _KITCHEN))
        source, group = kitchen["keys"]
        assert [found[1] for found in source["all"]] == ["TV", "Line-in"]
        assert "media_player." not in reply.text
        for line, at in ((source, 1), (group, 0)):
            sent = await ask(op=line["op"], player=kitchen["id"], revision=kitchen["revision"], args=line["all"][at][2]["with"])
            assert (sent.status_code, sent.json()) == (200, {"sent": True})
        assert [(call["service"], call["target"], call["service_data"]) for call in r.ha.service_calls] == [
            ("select_source", {"entity_id": _KITCHEN}, {"source": "Line-in"}),
            ("join", {"entity_id": _KITCHEN}, {"group_members": [_STUDY]}),
        ]


async def presses(r: Cards, epoch: int, address: str = FIRST) -> list[bytes]:
    """What this display could send to the kitchen's speaker now: its volume, and the key that lets the study join."""
    reply = await r.request(epoch, raw=music_request("read"), address=address)
    kitchen = next(row for row in reply.json()["players"] if row["home"] == item_key("home", _KITCHEN))
    (study,) = next(line["all"] for line in kitchen["keys"] if line["op"] == "key_group")
    assert study[1] == "Study Sonos"
    at = {"player": kitchen["id"], "revision": kitchen["revision"]}
    return [music_request("volume", **at, percent=20), music_request("key_group", **at, args=study[2]["with"])]


@async_test
async def test_a_speaker_plays_together_from_its_own_room() -> None:
    async with music_cards({ROOM: {_KITCHEN: "volume"}, OTHER: {_STUDY: "volume"}}) as r:
        wall = await r.display(FIRST, ROOM)
        await settle()
        (snap,) = of_type(wall.drain(), "snapshot")
        # The other room's speaker is read for the row of this one, and is no reading of this room.
        assert snap["cards"] == ["music"] and item_key(OTHER, _STUDY) not in snap["model"]
        reply = await r.request(snap["epoch"], raw=music_request("read"))
        assert [row["home"] for row in reply.json()["players"]] == [item_key("home", _KITCHEN)]
        # Music Assistant itself opens on Home alone.
        _, home = await r.display_epoch(SECOND)
        there = await r.request(home, raw=music_request("read"), address=SECOND)
        assert there.json()["launcher"] == "https://music.test/" and "launcher" not in reply.json()
        for raw in await presses(r, snap["epoch"]):
            assert (await r.request(snap["epoch"], raw=raw)).json() == {"sent": True}
        assert [(call["service"], call["target"], call["service_data"]) for call in r.ha.service_calls] == [
            ("volume_set", {"entity_id": _KITCHEN}, {"volume_level": 0.2}),
            ("join", {"entity_id": _KITCHEN}, {"group_members": [_STUDY]}),
        ]


@async_test
async def test_a_track_is_moved_from_home_and_from_the_room_and_a_read_waits_for_nobody() -> None:
    async with music_cards(track=True) as r:
        _, home = await r.display_epoch(SECOND)
        _, room = await r.display_epoch(FIRST, ROOM)
        for epoch, address in ((home, SECOND), (room, FIRST)):
            reply = await r.request(epoch, raw=music_request("read"), address=address)
            kitchen = next(row for row in reply.json()["players"] if row["home"] == item_key("home", _KITCHEN))
            assert kitchen["track"] == {"at": 61, "of": 245, "set": True} and "media_position" not in reply.text
            seek = music_request("seek", player=kitchen["id"], revision=kitchen["revision"], seconds=200)
            r.ha.hold_acks = True
            moving = asyncio.create_task(r.request(epoch, raw=seek, address=address))
            await settle()
            assert (await r.request(home, raw=music_request("read"), address=SECOND)).status_code == 200
            assert (await r.request(room, raw=seek)).status_code == 429
            r.ha.release_acks()
            assert (await moving).json() == {"sent": True}
        assert [(call["service"], call["target"], call["service_data"]) for call in r.ha.service_calls] == [
            ("media_seek", {"entity_id": _KITCHEN}, {"seek_position": 200}),
        ] * 2


async def refused(r: Cards, raws: list[bytes], epoch: int, status: int, address: str = FIRST) -> None:
    r.ha.service_calls.clear()
    for raw in raws:
        assert (await r.request(epoch, raw=raw, address=address)).status_code == status
    assert not r.ha.service_calls


@async_test
async def test_a_viewer_in_the_room_cannot_ask_its_speaker() -> None:
    async with music_cards({ROOM: {_KITCHEN: "volume"}, OTHER: {_STUDY: "volume"}}) as r:
        viewer = await r.display(READER, ROOM)
        (snap,) = of_type(viewer.drain(), "snapshot")
        # Nor does it make the gateway read the speakers of other rooms.
        assert "cards" not in snap and _STUDY not in r.gateway.upstream.subscribed
        _, epoch = await r.display_epoch(FIRST, ROOM)
        await refused(r, [music_request("read"), *await presses(r, epoch)], snap["epoch"], 403, READER)


@async_test
async def test_a_control_display_that_looks_at_another_room_cannot_ask_a_speaker() -> None:
    async with music_cards() as r:
        wall, epoch = await r.display_epoch(FIRST, ROOM)
        raws = [music_request("read"), *await presses(r, epoch)]
        # A display that does look at the room keeps the speaker's readings alive, and lends it nothing.
        await r.display_epoch(SECOND, ROOM)
        await wall.send({"type": "view", "viewId": OTHER, "requestId": "next"})
        await settle()
        (there,) = of_type(wall.drain(), "snapshot")
        assert "cards" not in there and _KITCHEN in r.gateway.upstream.subscribed
        for each in (epoch, there["epoch"]):
            await refused(r, raws, each, 403)


@async_test
async def test_a_room_without_the_speaker_cannot_ask_it_with_the_card_of_its_own() -> None:
    async with music_cards({ROOM: {_KITCHEN: "volume"}, OTHER: {_STUDY: "volume"}}) as r:
        _, there = await r.display_epoch(SECOND, ROOM)
        wall = await r.display(FIRST, OTHER)
        (snap,) = of_type(wall.drain(), "snapshot")
        assert snap["cards"] == ["music"]
        await refused(r, await presses(r, there, SECOND), snap["epoch"], 422)


@async_test
async def test_a_speaker_without_the_volume_grant_is_not_asked_from_its_room() -> None:
    async with music_cards({ROOM: {_KITCHEN: "play", _STUDY: "volume"}}) as r:
        _, home = await r.display_epoch(SECOND)
        raws = await presses(r, home, SECOND)
        _, epoch = await r.display_epoch(FIRST, ROOM)
        reply = await r.request(epoch, raw=music_request("read"))
        assert [row["home"] for row in reply.json()["players"]] == [item_key("home", _STUDY)]
        await refused(r, raws, epoch, 422)
    async with music_cards({ROOM: {_KITCHEN: "play"}}) as r:
        wall = await r.display(FIRST, ROOM)
        (snap,) = of_type(wall.drain(), "snapshot")
        assert "cards" not in snap
        await refused(r, [music_request("read")], snap["epoch"], 403)
