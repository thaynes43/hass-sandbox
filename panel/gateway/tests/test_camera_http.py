"""Same-origin camera HTTP routes over a real Gateway and CameraViews (OP1279).

Synthetic only: MockHA upstream, a fake still loader that renders tiny PNGs made in
the test, in-process ASGI displays admitted by a synthetic LAN ingress identity.
"""

from __future__ import annotations

import asyncio
import json
import random
from collections.abc import AsyncIterator, MutableMapping
from contextlib import asynccontextmanager
from typing import Any

import pytest

from panel_gateway.camera_http import MAX_BODY, mount_camera_http
from panel_gateway.camera_stills import CameraStills
from panel_gateway.camera_views import CameraViews
from panel_gateway.config import DisplayIdentity, GatewayConfig
from panel_gateway.connected import load_policy
from panel_gateway.gateway import Gateway, Session
from panel_gateway.server import create_app
from panel_gateway.stills import StillCache
from tests.fakes import SYNTHETIC_HA_TOKEN, FakeClock, MockHA, PanelClient
from tests.harness import ORIGIN, async_test
from tests.test_camera_stills import BACK, FRONT, LEAK, Clock, Loader, binding

IP_A = "192.168.77.10"
IP_B = "192.168.77.11"
IP_STRANGER = "192.168.77.99"
STATES = {FRONT: "idle", BACK: "idle", "sensor.synthetic_temp": "20", "binary_sensor.synthetic_motion": "off"}
Headers = list[tuple[str, str]]


class Rig:
    def __init__(self) -> None:
        self.clock = FakeClock()
        self.ha = MockHA(dict(STATES))
        policy = load_policy(binding())
        config = GatewayConfig(
            policy=policy,
            displays={},
            lan_displays={IP_A: DisplayIdentity("display-a", "everyday"), IP_B: DisplayIdentity("display-b", "everyday")},
            allowed_origins=frozenset({ORIGIN}),
            ha_url="ws://ha.invalid/api/websocket",
            ha_token=lambda: SYNTHETIC_HA_TOKEN,
        )
        self.gateway = Gateway(config, transport=self.ha, clock=self.clock, rng=random.Random(7))
        self.app = create_app(self.gateway)
        self.loader = Loader()
        still_clock = Clock()
        self.stills = CameraStills(policy, self.loader, StillCache(clock=still_clock), clock=still_clock)
        self.views = CameraViews(self.gateway, self.stills)
        mount_camera_http(self.app, self.gateway, self.views)
        self.clients: list[PanelClient] = []

    async def display(self, ip: str, view: str = "home") -> tuple[PanelClient, Session]:
        client = PanelClient(self.app, {"origin": ORIGIN, "x-forwarded-for": ip})
        self.clients.append(client)
        before = set(self.gateway._sessions)
        assert await client.connect()
        await client.send({"type": "hello", "version": 1, "viewId": view, "requestId": "r-hello"})
        await self.clock.advance(0)
        (session,) = [s for s in self.gateway._sessions if s not in before]
        assert session.ready and session.view_id == view and isinstance(session.epoch, int)
        return client, session

    async def switch(self, client: PanelClient, view: str) -> None:
        await client.send({"type": "view", "viewId": view, "requestId": f"r-{view.replace('/', '-')}"})
        client.drain()
        await self.clock.advance(0)
        self.views.refresh()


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


class Reply:
    def __init__(self, sent: list[dict[str, Any]]) -> None:
        start = next(m for m in sent if m["type"] == "http.response.start")
        self.status: int = start["status"]
        self.headers: Headers = [(k.decode().lower(), v.decode()) for k, v in start["headers"]]
        self.body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")

    def header(self, name: str) -> list[str]:
        return [v for k, v in self.headers if k == name]


async def call(
    r: Rig, method: str, path: str, headers: Headers, chunks: list[bytes] | None = None, query: bytes = b"",
) -> Reply:
    sent: list[dict[str, Any]] = []
    queue = list(chunks if chunks is not None else [b""])
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method,
        "scheme": "http", "path": path, "raw_path": path.encode(), "root_path": "",
        "query_string": query, "headers": [(k.lower().encode(), v.encode()) for k, v in headers],
        "client": ("10.244.0.5", 50000), "server": ("panel.test", 80), "state": {},
    }

    async def receive() -> MutableMapping[str, Any]:
        if not queue:
            await asyncio.Event().wait()
        return {"type": "http.request", "body": queue.pop(0), "more_body": bool(queue)}

    async def send(msg: MutableMapping[str, Any]) -> None:
        sent.append(dict(msg))

    async with asyncio.timeout(5):
        await r.app(scope, receive, send)
    reply = Reply(sent)
    assert reply.header("cache-control") == ["no-store"]
    assert not reply.header("location") and not 300 <= reply.status < 400
    for secret in (FRONT.encode(), BACK.encode(), LEAK.encode(), b"camera."):
        assert secret not in reply.body
    return reply


def post_headers(ip: str = IP_A, body: bytes = b"", **override: str | None) -> Headers:
    base: dict[str, str | None] = {
        "content-type": "application/json", "content-length": str(len(body)),
        "origin": ORIGIN, "sec-fetch-site": "same-origin", "x-forwarded-for": ip,
    }
    base.update({k.replace("_", "-"): v for k, v in override.items()})
    return [(k, v) for k, v in base.items() if v is not None]


async def post(r: Rig, payload: Any, ip: str = IP_A, raw: bytes | None = None, **override: str | None) -> Reply:
    body = raw if raw is not None else json.dumps(payload).encode()
    return await call(r, "POST", "/media/cameras", post_headers(ip, body, **override), [body])


def get_headers(epoch: object, ip: str = IP_A, **override: str | None) -> Headers:
    base: dict[str, str | None] = {"sec-fetch-site": "same-origin", "x-panel-epoch": str(epoch), "x-forwarded-for": ip}
    base.update({k.replace("_", "-"): v for k, v in override.items()})
    return [(k, v) for k, v in base.items() if v is not None]


async def get(r: Rig, key: str, epoch: object, ip: str = IP_A, **override: str | None) -> Reply:
    return await call(r, "GET", f"/media/cameras/{key}", get_headers(epoch, ip, **override))


def ok_still(reply: Reply) -> None:
    assert reply.status == 200
    assert reply.header("content-type") == ["image/jpeg"]
    assert reply.header("content-length") == [str(len(reply.body))]
    assert reply.body.startswith(b"\xff\xd8\xff") and 0 < len(reply.body) <= 300_000


@async_test
async def test_demand_then_still_then_release() -> None:
    async with rig() as r:
        _, a = await r.display(IP_A)
        reply = await post(r, {"epoch": a.epoch, "keys": ["cam_front", "cam_back"]})
        assert reply.status == 204 and reply.body == b""
        assert r.stills.scope == {"cam_front", "cam_back"}
        ok_still(await get(r, "cam_front", a.epoch))
        ok_still(await get(r, "cam_back", a.epoch, origin=ORIGIN))  # a same-origin GET may carry Origin
        assert r.loader.calls == [FRONT, BACK]
        assert (await post(r, {"epoch": a.epoch, "keys": []})).status == 204
        assert r.stills.scope == frozenset() and r.views.displays == 0
        assert (await get(r, "cam_front", a.epoch)).status == 403


@async_test
async def test_post_header_and_body_refusals_leave_no_demand() -> None:
    async with rig() as r:
        _, a = await r.display(IP_A)
        assert a.epoch is not None
        good = {"epoch": a.epoch, "keys": ["cam_front"]}
        cases: list[tuple[int, Reply]] = [
            (403, await post(r, good, sec_fetch_site="same-site")),
            (403, await post(r, good, sec_fetch_site=None)),
            (403, await post(r, good, origin=None)),
            (403, await post(r, good, origin="http://evil.test")),
            (415, await post(r, good, content_type="text/plain")),
            (415, await post(r, good, content_type=None)),
            (411, await post(r, good, content_length=None)),
            (400, await post(r, good, content_length="+12")),
            (400, await post(r, good, content_length="5")),
            (400, await post(r, good, transfer_encoding="chunked")),
            (413, await post(r, None, raw=b" " * (MAX_BODY + 1))),
            (400, await post(r, None, raw=b"\xff\xfe")),
            (400, await post(r, None, raw=b'{"epoch": 1, "epoch": 2, "keys": []}')),
            (400, await post(r, None, raw=b'{"epoch": NaN, "keys": []}')),
            (400, await post(r, {"epoch": a.epoch, "keys": ["cam_front"], "extra": 1})),
            (400, await post(r, {"epoch": True, "keys": []})),
            (400, await post(r, {"epoch": 0, "keys": []})),
            (400, await post(r, {"epoch": str(a.epoch), "keys": []})),
            (400, await post(r, {"epoch": a.epoch, "keys": "cam_front"})),
            (400, await post(r, {"epoch": a.epoch, "keys": ["cam_front", "cam_front"]})),
            (400, await post(r, {"epoch": a.epoch, "keys": [f"k{i}" for i in range(10)]})),
            (400, await post(r, {"epoch": a.epoch, "keys": ["../x"]})),
            (404, await post(r, {"epoch": a.epoch, "keys": ["weather_now"]})),
            (403, await post(r, good, ip=IP_STRANGER)),
            (403, await post(r, good, ip=f"{IP_A}, {IP_B}")),
            (403, await post(r, {"epoch": a.epoch + 1000, "keys": ["cam_front"]})),
        ]
        dup = post_headers(body=json.dumps(good).encode()) + [("sec-fetch-site", "same-origin")]
        cases.append((400, await call(r, "POST", "/media/cameras", dup, [json.dumps(good).encode()])))
        dup_ip = post_headers(body=json.dumps(good).encode()) + [("x-forwarded-for", IP_A)]
        cases.append((403, await call(r, "POST", "/media/cameras", dup_ip, [json.dumps(good).encode()])))
        body = json.dumps(good).encode()
        cases.append((400, await call(r, "POST", "/media/cameras", post_headers(body=body), [body], query=b"x=1")))
        too_long = post_headers(body=body)  # declared length honest, stream overruns it
        cases.append((400, await call(r, "POST", "/media/cameras", too_long, [body, b"   "])))
        for want, reply in cases:
            assert (reply.status, reply.body) == (want, b"")
        assert r.views.displays == 0 and r.stills.scope == frozenset() and r.loader.calls == []
        assert (await post(r, good)).status == 204  # the same display is still fine afterwards


@async_test
async def test_get_refusals_return_no_bytes() -> None:
    async with rig() as r:
        _, a = await r.display(IP_A)
        _, b = await r.display(IP_B)
        assert (await post(r, {"epoch": a.epoch, "keys": ["cam_front"]})).status == 204
        e = a.epoch
        assert e is not None
        cases = [
            (403, await get(r, "cam_front", e, sec_fetch_site="cross-site")),
            (403, await get(r, "cam_front", e, sec_fetch_site=None)),
            (403, await get(r, "cam_front", e, origin="http://evil.test")),
            (403, await get(r, "cam_front", e, x_panel_epoch=None)),
            (403, await get(r, "cam_front", f"0{e}")),
            (403, await get(r, "cam_front", f"{e}.0")),
            (403, await get(r, "cam_front", e + 1000)),
            (403, await get(r, "cam_front", e, ip=IP_STRANGER)),
            (403, await get(r, "cam_front", e, ip=IP_B)),  # b's identity, a's epoch
            (403, await get(r, "cam_front", b.epoch, ip=IP_B)),  # b holds no demand
            (403, await get(r, "cam_back", e)),  # not in a's scope
            (404, await get(r, "nope", e)),
            (404, await get(r, "bad%2Fkey", e)),
            (400, await get(r, "cam_front", e, content_length="3")),
        ]
        cases.append((400, await call(r, "GET", "/media/cameras/cam_front", get_headers(e), query=b"v=1")))
        dup = get_headers(e) + [("x-panel-epoch", str(e))]
        cases.append((400, await call(r, "GET", "/media/cameras/cam_front", dup)))
        cases.append((405, await call(r, "DELETE", "/media/cameras/cam_front", get_headers(e))))
        cases.append((405, await call(r, "HEAD", "/media/cameras/cam_front", get_headers(e))))
        cases.append((405, await call(r, "GET", "/media/cameras", get_headers(e))))
        for path in ("/media", "/media/", "/media/cameras/", "/media/cameras/cam_front/x"):
            cases.append((404, await call(r, "GET", path, get_headers(e))))
        for want, reply in cases:
            assert (reply.status, reply.body) == (want, b"")
        assert r.loader.calls == []
        assert (await call(r, "DELETE", "/media/cameras/cam_front", get_headers(e))).header("allow") == ["GET"]
        ok_still(await get(r, "cam_front", e))


@async_test
async def test_view_change_and_disconnect_make_the_epoch_stale() -> None:
    async with rig() as r:
        client, a = await r.display(IP_A)
        old = a.epoch
        assert (await post(r, {"epoch": old, "keys": ["cam_front"]})).status == 204
        await r.switch(client, "rooms/shed")
        assert a.epoch != old and r.stills.scope == frozenset()
        assert (await get(r, "cam_front", old)).status == 403
        assert (await post(r, {"epoch": old, "keys": ["cam_front"]})).status == 403
        await r.switch(client, "home")
        assert a.epoch is not None
        assert (await post(r, {"epoch": a.epoch, "keys": ["cam_front"]})).status == 204
        current = a.epoch
        await client.disconnect()
        await r.clock.advance(0)
        r.views.refresh()
        assert (await get(r, "cam_front", current)).status == 403
        assert r.loader.calls == [] and r.views.displays == 0


@async_test
async def test_a_display_cannot_set_or_read_through_another_displays_epoch() -> None:
    async with rig() as r:
        _, a = await r.display(IP_A)
        _, b = await r.display(IP_B)
        assert (await post(r, {"epoch": b.epoch, "keys": ["cam_front"]}, ip=IP_A)).status == 403
        assert (await post(r, {"epoch": b.epoch, "keys": ["cam_back"]}, ip=IP_B)).status == 204
        assert (await get(r, "cam_back", b.epoch, ip=IP_A)).status == 403
        ok_still(await get(r, "cam_back", b.epoch, ip=IP_B))
        assert a.epoch != b.epoch


@async_test
async def test_upstream_loss_and_oversize_or_non_jpeg_stills_fail_closed() -> None:
    async with rig() as r:
        _, a = await r.display(IP_A)
        assert (await post(r, {"epoch": a.epoch, "keys": ["cam_front", "cam_back"]})).status == 204
        r.loader.fail = RuntimeError(LEAK)
        assert (await get(r, "cam_front", a.epoch)).status in (403, 503)
        r.loader.fail = None

        async def fake_get(session: Session, epoch: object, key: object) -> bytes:
            return payload

        original = r.views.get
        for payload in (b"\xff\xd8\xff" + b"\0" * 300_000, b"\x89PNG" + b"\0" * 10, b""):
            r.views.get = fake_get  # type: ignore[method-assign]
            reply = await get(r, "cam_back", a.epoch)
            r.views.get = original  # type: ignore[method-assign]
            assert (reply.status, reply.body) == (502, b"")


def test_mount_refuses_a_gateway_without_lan_ingress_or_foreign_views() -> None:
    from tests.harness import make_config

    gw = Gateway(make_config(load_policy(binding())), transport=MockHA({}), clock=FakeClock())
    still_clock = Clock()
    stills = CameraStills(gw.config.policy, Loader(), StillCache(clock=still_clock), clock=still_clock)
    with pytest.raises(ValueError):
        mount_camera_http(create_app(gw), gw, CameraViews(gw, stills))
    r = Rig()
    with pytest.raises(ValueError):
        mount_camera_http(r.app, r.gateway, CameraViews(gw, stills))


@async_test
async def test_only_an_admitted_address_can_start_a_bounded_body_read() -> None:
    from unittest.mock import patch

    async with rig() as r:
        await r.display(IP_A)
        with patch("panel_gateway.camera_http.BODY_TIMEOUT", 0):
            for address, expected in [(IP_STRANGER, 403), (IP_A, 408)]:
                reply = await call(r, "POST", "/media/cameras", post_headers(address, b"x"), [])
                assert (reply.status, reply.body) == (expected, b"")
        assert not r.stills.scope and not r.loader.calls
