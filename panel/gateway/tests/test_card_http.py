"""Exercise the LAN card endpoint in process with synthetic displays and HA."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Callable, Coroutine
from types import ModuleType
from typing import Any

import pytest
from httpx2 import ASGITransport, AsyncClient, Response

from panel_gateway.card_context import CardContext
from panel_gateway.card_http import mount_card_actions
from tests.fakes import PanelClient, settle
from tests.harness import ORIGIN, async_test, of_type
from tests.test_lan_controls import FIRST, READER, SECOND, LanHarness
from tests.test_room_device_policy import FAN, LAMP, ROOM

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


def module(handler: Handler = handle) -> FixtureModule:
    mod = FixtureModule("fixture_actions")
    mod.handle = handler
    mod.SERVICES = frozenset({("script", "fixture_relay"), ("light", "turn_on")})
    mod.TARGETS = frozenset({LAMP})
    mod.FIELDS = {LAMP: frozenset({"queue"})}
    return mod


class Cards(LanHarness):
    def __init__(self, handler: Handler = handle, **additional: ModuleType) -> None:
        super().__init__()
        self.ha.attributes[LAMP] = {**self.ha.attributes[LAMP], "queue": [{"index": 1}]}
        mount_card_actions(self.app, self.gateway, {"board": module(handler), **additional})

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

    climate = module(controls)
    climate.SERVICES = frozenset({("fan", "turn_on")})
    climate.TARGETS = frozenset({FAN})
    async with Cards(climate=climate) as r:
        _, epoch = await r.display_epoch()
        assert FAN in r.gateway.upstream.entity_ids and FAN not in r.gateway.upstream.subscribed
        assert (await r.request(epoch, raw=b'{"name":"climate","body":{"op":"start"}}')).status_code == 503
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
