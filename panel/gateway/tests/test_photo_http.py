"""Privileged Photos HTTP admission and relays against synthetic in-process HA."""

from __future__ import annotations

import asyncio
import json
import random
from collections.abc import MutableMapping
from dataclasses import replace
from typing import Any

import pytest

from panel_gateway.gateway import Gateway
from panel_gateway.lan_controls import compile_lan_controls
from panel_gateway.photo_http import mount_photo_settings
from panel_gateway.photo_settings import FETCHER, VIEWER
from panel_gateway.server import create_app
from tests.fakes import PanelClient
from tests.harness import ORIGIN, async_test, of_type
from tests.test_connected import _item
from tests.test_lan_controls import (
    FIRST,
    READER,
    SECOND,
    LanHarness,
    approval,
    identities,
)
from tests.test_photo_config import _attrs, _config
from tests.test_room_device_policy import ROOM, binding

PATH = "/assets/photo-settings"
STRANGER = "192.168.77.99"
Headers = list[tuple[str, str]]
_PRIVATE = (
    b"people_available", b"albums_available", b"location_aliases", b"favorite_people",
    b'"filters"', b'"num_photos"', b'"config"',
    b"private-upstream-id", b"Person A", b"Memories", b"Summer", b"/media/", b"/local/",
)


class PhotoRig(LanHarness):
    def __init__(self, *, enabled: bool = True) -> None:
        data = binding()
        data["views"]["home"] += [
            _item("fixture_photo_fetcher", FETCHER, "photos", label="Photo fetcher"),
            _item("fixture_photo_viewer", VIEWER, "photos", label="Photo frame"),
        ]
        super().__init__(compile_lan_controls(data, identities(), approval()))
        self.config = replace(self.config, photo_settings=enabled)
        self.gateway = Gateway(self.config, transport=self.ha, clock=self.clock, rng=random.Random(7))
        self.app = create_app(self.gateway)
        mount_photo_settings(self.app, self.gateway)
        self.ha.states.update({FETCHER: "idle", VIEWER: "playing"})
        self.ha.attributes.update({
            FETCHER: _attrs() | {"config_save_error": "private-error-detail"},
            VIEWER: {
                "paused": "false", "interval_seconds": 30, "pause_auto_resume_s": 600,
                "image_url": "/local/photo-frame/live/1/photo_0001.jpg",
            },
        })

    async def home(self, address: str = FIRST) -> tuple[PanelClient, int, dict[str, Any]]:
        client = await self.display(address, view="home")
        await self.clock.advance(0)
        snapshot = of_type(client.drain(), "snapshot")[-1]
        assert snapshot["available"] is True and type(snapshot["epoch"]) is int
        return client, snapshot["epoch"], snapshot


class Reply:
    def __init__(self, messages: list[dict[str, Any]]) -> None:
        start = next(message for message in messages if message["type"] == "http.response.start")
        self.status: int = start["status"]
        self.headers: Headers = [(key.decode().lower(), value.decode()) for key, value in start["headers"]]
        self.body = b"".join(message.get("body", b"") for message in messages if message["type"] == "http.response.body")

    def header(self, name: str) -> list[str]:
        return [value for key, value in self.headers if key == name]


async def call(
    rig: PhotoRig, method: str, headers: Headers, body: bytes = b"", *, query: bytes = b"",
) -> Reply:
    messages: list[dict[str, Any]] = []
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method,
        "scheme": "http", "path": PATH, "raw_path": PATH.encode(), "root_path": "",
        "query_string": query, "headers": [(key.encode(), value.encode()) for key, value in headers],
        "client": ("10.244.0.5", 50000), "server": ("panel.test", 80), "state": {},
    }
    received = False

    async def receive() -> MutableMapping[str, Any]:
        nonlocal received
        if received:
            await asyncio.Event().wait()
        received = True
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message: MutableMapping[str, Any]) -> None:
        messages.append(dict(message))

    async with asyncio.timeout(5):
        await rig.app(scope, receive, send)
    reply = Reply(messages)
    assert reply.header("cache-control") == ["no-store"]
    assert not reply.header("location") and not reply.header("access-control-allow-origin")
    assert b"private-upstream-id" not in reply.body and b"private-error-detail" not in reply.body
    assert b"/local/" not in reply.body and b"/media/" not in reply.body
    return reply


def headers(epoch: object, address: str = FIRST, /, **overrides: str | None) -> Headers:
    values: dict[str, str | None] = {
        "sec-fetch-site": "same-origin", "x-panel-epoch": str(epoch), "x-forwarded-for": address,
    }
    values.update({key.replace("_", "-"): value for key, value in overrides.items()})
    return [(key, value) for key, value in values.items() if value is not None]


async def post(
    rig: PhotoRig, epoch: object, payload: object, address: str = FIRST,
    *, raw: bytes | None = None, **overrides: str | None,
) -> Reply:
    body = raw if raw is not None else json.dumps(payload).encode()
    options: dict[str, str | None] = {
        "origin": ORIGIN, "content_type": "application/json", "content_length": str(len(body)), **overrides,
    }
    request_headers = headers(epoch, address, **options)
    return await call(rig, "POST", request_headers, body)


def refused(reply: Reply, expected: int | None = None) -> None:
    if expected is None:
        assert reply.status in {400, 403}
    else:
        assert reply.status == expected
    assert reply.body == b""


@async_test
async def test_disabled_settings_never_read_or_dispatch() -> None:
    async with PhotoRig(enabled=False) as rig:
        _, epoch, _ = await rig.home()
        refused(await call(rig, "GET", headers(epoch)), 403)
        refused(await post(rig, epoch, {"op": "refresh"}), 403)
        assert rig.ha.service_calls == []
        assert "filters" not in rig.gateway.upstream.attributes.get(FETCHER, {})


@async_test
async def test_cold_guest_and_spectator_never_gain_settings_or_commands() -> None:
    async with PhotoRig() as rig:
        refused(await call(rig, "GET", headers(1)), 403)
        refused(await post(rig, 1, {"op": "refresh"}), 403)
        assert rig.ha.subscriptions == [] and rig.ha.service_calls == []
        _, epoch, _ = await rig.home()
        refused(await call(rig, "GET", headers(epoch, STRANGER)), 403)
        refused(await post(rig, epoch, {"op": "refresh"}, STRANGER), 403)
        _, spectator_epoch, _ = await rig.home(READER)
        refused(await call(rig, "GET", headers(spectator_epoch, READER)), 403)
        refused(await post(rig, spectator_epoch, {"op": "refresh"}, READER), 403)
        assert rig.ha.service_calls == []


@async_test
async def test_a_draft_is_checked_only_for_a_display_that_may_save_it() -> None:
    async with PhotoRig() as rig:
        _, epoch, _ = await rig.home()
        original = json.loads((await call(rig, "GET", headers(epoch))).body)
        ask = {"op": "check", "revision": original["revision"], "config": _config() | {"num_photos": 40}}
        assert json.loads((await post(rig, epoch, ask)).body) == original
        rig.ha.push_raw_event({"c": {FETCHER: {"+": {"a": {"num_photos": 40}}}}})
        await rig.clock.advance(0)
        reply = json.loads((await post(rig, epoch, ask)).body)
        assert reply["draft"] == "made"
        # The settings are in the answer, so nobody else gets one.
        _, spectator_epoch, _ = await rig.home(READER)
        refused(await post(rig, spectator_epoch, ask, READER), 403)
        refused(await post(rig, epoch, ask, STRANGER), 403)
        refused(await post(rig, epoch + 1, ask), 403)
        assert rig.ha.service_calls == []


@async_test
async def test_good_read_is_complete_without_paths_upstream_ids_or_public_home_leakage() -> None:
    async with PhotoRig() as rig:
        client, epoch, snapshot = await rig.home()
        reply = await call(rig, "GET", headers(epoch))
        assert reply.status == 200 and reply.header("content-type") == ["application/json"]
        model = json.loads(reply.body)
        assert model["config"] == _config()
        assert model["people"] == ["Person A", "Person B"] and model["albums"] == ["Summer"]
        assert model["viewer"] == {"paused": False, "interval": 30, "resume": 600}
        assert model["active"] == 0 and model["empty"] == [] and model["status"] == "idle"
        assert len(model["revision"]) == 64
        assert not rig.ha.service_calls
        # The server may cache the full settings, but only the privileged route sends them.
        assert rig.gateway.upstream.attributes[FETCHER]["filters"] == _attrs()["filters"]
        public = json.dumps(snapshot).encode()
        assert not any(marker in public for marker in _PRIVATE)
        rig.ha.push_raw_event({"c": {FETCHER: {"+": {"a": {"num_photos": 20}}}}})
        await rig.clock.advance(0.1)
        public = json.dumps(client.drain()).encode()
        assert not any(marker in public for marker in _PRIVATE)
        assert (await call(rig, "GET", headers(epoch))).status == 200


@pytest.mark.parametrize("address", [FIRST, SECOND])
@async_test
async def test_only_fixed_fetcher_relay_dispatched_for_privileged_post(address: str) -> None:
    async with PhotoRig() as rig:
        _, epoch, _ = await rig.home(address)
        reply = await post(rig, epoch, {"op": "refresh"}, address)
        assert reply.status == 200 and json.loads(reply.body)["status"] == "idle"
        assert len(rig.ha.service_calls) == 1
        sent = rig.ha.service_calls[0]
        assert sent["domain"] == "script" and sent["service"] == "immich_fetcher_relay"
        assert sent["service_data"] == {"command": "refresh_now", "payload": "{}"}
        assert "target" not in sent


@async_test
async def test_epoch_is_exact_current_home_and_bound_to_its_own_display() -> None:
    async with PhotoRig() as rig:
        client, epoch, _ = await rig.home()
        _, second_epoch, _ = await rig.home(SECOND)
        refused(await call(rig, "GET", headers(second_epoch)), 403)
        refused(await post(rig, epoch, {"op": "refresh"}, SECOND), 403)
        for malformed in (None, "0", f"0{epoch}", f"+{epoch}", f"{epoch}.0", epoch + 10000):
            request_headers = headers(malformed)
            if malformed is None:
                request_headers = [(key, value) for key, value in request_headers if key != "x-panel-epoch"]
            refused(await call(rig, "GET", request_headers), 403)
        await client.send({"type": "view", "viewId": ROOM, "requestId": "move-away"})
        await rig.clock.advance(0)
        refused(await call(rig, "GET", headers(epoch)), 403)
        refused(await post(rig, epoch, {"op": "refresh"}), 403)
        assert rig.ha.service_calls == []


@async_test
async def test_offline_session_refuses_retained_configuration_without_dispatch() -> None:
    async with PhotoRig() as rig:
        _, epoch, _ = await rig.home()
        rig.ha.up = False
        for connection in list(rig.ha.connections):
            connection.drop()
        await rig.clock.advance(0)
        assert not rig.gateway.upstream.available
        refused(await call(rig, "GET", headers(epoch)), 403)
        refused(await post(rig, epoch, {"op": "refresh"}), 403)
        assert rig.ha.service_calls == []


@pytest.mark.parametrize("override", [
    {"sec_fetch_site": None}, {"sec_fetch_site": "cross-site"}, {"sec_fetch_site": "same-site"},
    {"origin": "https://foreign.invalid"}, {"x_forwarded_for": None},
    {"x_forwarded_for": FIRST + ", " + SECOND},
])
@async_test
async def test_get_browser_and_ingress_headers_fail_closed(override: dict[str, str | None]) -> None:
    async with PhotoRig() as rig:
        _, epoch, _ = await rig.home()
        refused(await call(rig, "GET", headers(epoch, **override)))
        assert not rig.ha.service_calls


@async_test
async def test_post_requires_origin_and_rejects_invalid_configuration_or_arbitrary_target() -> None:
    async with PhotoRig() as rig:
        _, epoch, _ = await rig.home()
        body = b'{"op":"refresh"}'
        no_origin = headers(epoch, content_type="application/json", content_length=str(len(body)))
        refused(await call(rig, "POST", no_origin, body), 403)
        foreign = no_origin + [("origin", "https://foreign.invalid")]
        refused(await call(rig, "POST", foreign, body), 403)
        revision = json.loads((await call(rig, "GET", headers(epoch))).body)["revision"]
        invalid: object
        for invalid in (
            None, [], {"op": "unknown"}, {"op": "refresh", "service": "arbitrary"},
            {"op": "interval", "seconds": True},
            {"op": "save", "revision": "0" * 64, "config": {}},
            {"op": "save", "revision": revision, "config": {}},
        ):
            reply = await post(rig, epoch, invalid)
            assert reply.status in {400, 409}
            assert b"Memories" not in reply.body and b"Person A" not in reply.body
        assert rig.ha.service_calls == []


@pytest.mark.parametrize("raw", [
    b'{"op":"refresh","op":"refresh"}',
    b'{"op":"save","revision":"' + b"0" * 64 + b'","config":{"num_photos":1,"num_photos":2}}',
    b'{"op":"interval","seconds":NaN}',
    b'{"op":"refresh"} trailing',
    b'\xff',
])
@async_test
async def test_json_duplicate_keys_nonfinite_trailing_or_invalid_encoding_never_dispatch(raw: bytes) -> None:
    async with PhotoRig() as rig:
        _, epoch, _ = await rig.home()
        refused(await post(rig, epoch, None, raw=raw), 400)
        assert rig.ha.service_calls == []


@pytest.mark.parametrize("name", ["sec-fetch-site", "origin", "x-panel-epoch", "x-forwarded-for"])
@async_test
async def test_repeated_admission_headers_are_refused(name: str) -> None:
    async with PhotoRig() as rig:
        _, epoch, _ = await rig.home()
        request_headers = headers(epoch, origin=ORIGIN)
        request_headers += [(name, next(value for key, value in request_headers if key == name))]
        refused(await call(rig, "GET", request_headers))
        assert rig.ha.service_calls == []


@async_test
async def test_query_and_get_body_are_not_alternate_command_channels() -> None:
    async with PhotoRig() as rig:
        _, epoch, _ = await rig.home()
        refused(await call(rig, "GET", headers(epoch), query=b"op=refresh"), 400)
        refused(await call(rig, "GET", headers(epoch, content_length="2"), b"{}"), 400)
        assert rig.ha.service_calls == []


@async_test
async def test_incomplete_published_configuration_is_never_a_writable_subset() -> None:
    async with PhotoRig() as rig:
        _, epoch, _ = await rig.home()
        rig.ha.push_raw_event({"c": {FETCHER: {"-": {"a": ["favorite_people"]}}}})
        await rig.clock.advance(0)
        assert "favorite_people" not in rig.gateway.upstream.attributes[FETCHER]
        refused(await call(rig, "GET", headers(epoch)), 503)
        refused(await post(rig, epoch, {"op": "refresh"}), 503)
        assert rig.ha.service_calls == []


@async_test
async def test_pending_home_snapshot_conveys_no_configuration_access() -> None:
    async with PhotoRig() as rig:
        rig.ha.hold_sub_events = True
        client = await rig.display(view="home")
        assert client.accepted
        assert not of_type(client.drain(), "snapshot")
        refused(await call(rig, "GET", headers(1)), 403)
        refused(await post(rig, 1, {"op": "refresh"}), 403)
        assert rig.ha.service_calls == []
        rig.ha.hold_sub_events = False
        rig.ha.release_sub_events()
        await rig.clock.advance(0)


@pytest.mark.parametrize("save_status", ["saved", "error"])
@async_test
async def test_save_uses_exact_existing_relay_and_awaits_its_publisher_ack(save_status: str) -> None:
    async with PhotoRig() as rig:
        client, epoch, _ = await rig.home()
        original = json.loads((await call(rig, "GET", headers(epoch))).body)
        proposed = _config()
        proposed["num_photos"] = 40
        proposed["filters"] = [proposed["filters"][0] | {"rating": 4}]
        task = asyncio.create_task(post(rig, epoch, {
            "op": "save", "revision": original["revision"], "config": proposed,
        }))
        await rig.clock.advance(0)
        assert len(rig.ha.service_calls) == 1
        sent = rig.ha.service_calls[0]
        assert set(sent) == {"id", "type", "domain", "service", "service_data"}
        assert sent["type"] == "call_service"
        assert sent["domain"] == "script" and sent["service"] == "immich_fetcher_relay"
        service_data = sent["service_data"]
        assert set(service_data) == {"command", "payload"}
        assert service_data["command"] == "update_config" and type(service_data["payload"]) is str
        decoded = json.loads(service_data["payload"])
        request_id = decoded["request_id"]
        assert type(request_id) is str and len(request_id) == 32
        assert set(request_id) <= set("0123456789abcdef")
        # Matches immich-fetcher-card.js _callRelay and the command/payload fields
        # provisioned by ImmichFetcherApp._provision_relay; no caller-chosen target.
        assert decoded == {**proposed, "request_id": request_id}
        assert service_data["payload"] == json.dumps(
            decoded, ensure_ascii=False, allow_nan=False, separators=(",", ":"),
        )
        assert decoded["download_quality"] == "original" and decoded["filters"][0]["rating"] == 4
        assert not task.done()  # A successful HA service receipt is not persistence.

        rig.ha.push_raw_event({"c": {FETCHER: {"+": {"a": {
            "config_save_request_id": "another-request", "config_save_status": save_status,
        }}}}})
        await rig.clock.advance(0.2)
        assert not task.done()

        # AppDaemon republishes JSON strings for structured settings after saving;
        # its error path republishes the old config with the matching request ID.
        published = _attrs()
        if save_status == "saved":
            structured = {"filters", "location_aliases", "favorite_people"}
            published.update({
                key: json.dumps(value) if key in structured else value
                for key, value in proposed.items()
            })
        published.update({
            "config_save_request_id": request_id,
            "config_save_status": save_status,
            "config_save_error": "private-error-detail" if save_status == "error" else "",
        })
        rig.ha.attributes[FETCHER] = published
        rig.ha.push_raw_event({"c": {FETCHER: {"+": {"s": "idle", "a": published}}}})
        await rig.clock.advance(0.2)
        reply = await task
        current = json.loads((await call(rig, "GET", headers(epoch))).body)
        if save_status == "saved":
            assert reply.status == 200
            result = json.loads(reply.body)
            assert result["config"] == proposed == current["config"]
            assert result["revision"] == current["revision"] != original["revision"]
            assert request_id.encode() not in reply.body
        else:
            refused(reply, 422)
            assert current["config"] == _config() and current["revision"] == original["revision"]
        assert len(rig.ha.service_calls) == 1
        assert not any(marker in json.dumps(client.drain()).encode() for marker in _PRIVATE)


@async_test
async def test_save_revision_conflict_after_another_publish_sends_no_relay() -> None:
    async with PhotoRig() as rig:
        _, epoch, _ = await rig.home()
        original = json.loads((await call(rig, "GET", headers(epoch))).body)
        rig.ha.push_raw_event({"c": {FETCHER: {"+": {"a": {"num_photos": 25}}}}})
        await rig.clock.advance(0)
        current = json.loads((await call(rig, "GET", headers(epoch))).body)
        assert current["revision"] != original["revision"]
        proposed = _config() | {"num_photos": 40}
        refused(await post(rig, epoch, {
            "op": "save", "revision": original["revision"], "config": proposed,
        }), 409)
        assert rig.ha.service_calls == []
