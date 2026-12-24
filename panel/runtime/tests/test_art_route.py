"""GET /assets/art/{revision} over loopback (OP1327): synthetic HA, synthetic pixels, no network.

Drive real publisher projections and check both admission and revocation against the served bytes.
"""

from __future__ import annotations

import asyncio
import io
import json
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from panel_gateway.photo_reference import photo_revision as _rev
from PIL import Image
from websockets.asyncio.server import ServerConnection, serve
from websockets.datastructures import Headers
from websockets.http11 import Request as WsRequest
from websockets.http11 import Response as WsResponse

from panel.runtime.serve import create_app
from panel.runtime.tests.test_serve import (  # noqa: F401
    DISPLAY_TOKEN,
    ENTITY,
    HA_TOKEN,
    ORIGIN,
    SOCKET,
    config,
)

POSTER = "/local/media-dashboard/posters/tmdb-123.jpg?t=42"
NOTICE = "/local/dashboard-notify/notice_one.png?v=2"
COUNTDOWN = "/local/countdown/images/11111111-2222-4333-8444-555555555555.png?v=17"
MOVIES = "sensor.media_dashboard_status"
NOTICES = "sensor.dashboard_notify_status"
EVENTS = "sensor.countdown_status"
GOOD = {"X-Panel-Frame": "1", "Sec-Fetch-Site": "same-origin"}


def _image(fmt: str, size: tuple[int, int], color: tuple[int, int, int]) -> bytes:
    buf = io.BytesIO()
    kwargs: dict[str, Any] = {}
    if fmt == "JPEG":
        exif = Image.Exif()
        exif[0x010F] = "SyntheticCam"
        kwargs = {"quality": 90, "exif": exif.tobytes()}
    Image.new("RGB", size, color).save(buf, fmt, **kwargs)
    return buf.getvalue()


def test_published_art_is_read_only_for_admitted_same_origin_home(
    config: Path, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    bindings = config.parent / "bindings.json"
    policy = json.loads(bindings.read_text())
    for group, entity in (("movies", MOVIES), ("notifications", NOTICES), ("countdown", EVENTS)):
        policy["views"]["home"].append({"id": group, "label": group, "group": group, "entity": entity, "attributes": []})
    bindings.write_text(json.dumps(policy))
    film = {"title": "Screening", "poster": POSTER}
    event = {
        "title": "Picnic", "countdown_text": "2D 1H 0M", "target_datetime": "2027-07-01T12:00:00",
        "id": "abc", "image_url": COUNTDOWN.split("?")[0], "image_version": 17,
    }
    records = {
        ENTITY: {"s": "21", "a": {"unit_of_measurement": "°C"}},
        MOVIES: {"s": "ok", "a": {"categories": {"in_theaters": [film]}}},
        NOTICES: {"s": "1", "a": {"active_index": 0, "notifications": [{"text": "Game", "image_url": NOTICE}]}},
        EVENTS: {"s": "active", "a": {"countdowns": [event], "active_countdown": event}},
    }
    subscription: list[tuple[ServerConnection, int]] = []
    images = {
        POSTER: ("image/jpeg", _image("JPEG", (1000, 1500), (200, 40, 40))),
        NOTICE: ("image/png", _image("PNG", (1600, 1000), (40, 200, 40))),
        COUNTDOWN: ("image/png", _image("PNG", (800, 500), (40, 40, 200))),
    }
    fetched: list[tuple[str, dict[str, str]]] = []

    def http(connection: ServerConnection, request: WsRequest) -> WsResponse | None:
        if not request.path.startswith("/local/"):
            return None
        fetched.append((request.path, {k.lower(): v for k, v in request.headers.raw_items()}))
        found = images.get(request.path)
        if found is None:
            return WsResponse(404, "Not Found", Headers([("Content-Length", "0")]), b"")
        return WsResponse(200, "OK", Headers([("Content-Type", found[0]), ("Content-Length", str(len(found[1])))]), found[1])

    async def synthetic_ha(websocket: ServerConnection) -> None:
        await websocket.send('{"type":"auth_required"}')
        assert json.loads(await websocket.recv()) == {"type": "auth", "access_token": HA_TOKEN}
        await websocket.send('{"type":"auth_ok"}')
        async for frame in websocket:
            request = json.loads(frame)
            if request["type"] == "ping":
                await websocket.send(json.dumps({"type": "pong", "id": request["id"]}))
                continue
            await websocket.send(json.dumps({"type": "result", "id": request["id"], "success": True}))
            if request["type"] == "subscribe_entities":
                ids = request["entity_ids"]
                subscription[:] = [(websocket, request["id"])]
                data = {key: value for key, value in records.items() if key in ids}
                await websocket.send(json.dumps({"type": "event", "id": request["id"], "event": {"a": data}}))

    async def set_listing(shown: bool) -> None:
        ws, sid = subscription[0]
        attrs = {"categories": {"in_theaters": [film] if shown else []}}
        await ws.send(json.dumps({"type": "event", "id": sid, "event": {"c": {MOVIES: {"+": {"a": attrs}}}}}))

    def publish(ws: Any, loop: asyncio.AbstractEventLoop, shown: bool) -> None:
        asyncio.run_coroutine_threadsafe(set_listing(shown), loop).result(timeout=5)
        for _ in range(12):
            msg = ws.receive_json()
            if msg.get("type") == "diff" and "movies" in msg.get("changes", {}):
                assert (_rev(POSTER) in json.dumps(msg["changes"]["movies"])) is shown
                return
        pytest.fail("missing publisher change")

    def snapshot(ws: Any, request_id: str) -> None:
        for _ in range(12):
            message = ws.receive_json()
            if message.get("type") == "snapshot" and message.get("requestId") == request_id and message.get("available"):
                text = json.dumps(message)
                assert "/local" not in text
                if request_id == "hello":
                    assert all(_rev(path) in text for path in images)
                return
        pytest.fail("no available snapshot")

    def display(loop: asyncio.AbstractEventLoop) -> None:
        poster, notice, countdown = (f"/assets/art/{_rev(path)}" for path in (POSTER, NOTICE, COUNTDOWN))
        with TestClient(create_app(), base_url=ORIGIN, follow_redirects=False) as client:
            # Unauthenticated: refused before any lookup, never a redirect, never bytes.
            denied = client.get(poster, headers=GOOD)
            assert denied.status_code == 403 and not denied.content and denied.headers["cache-control"] == "no-store"
            assert client.post("/activate", data={"token": DISPLAY_TOKEN}, headers={"Origin": ORIGIN}).status_code == 303
            # Admitted, but no display has Home open yet: nothing is published, which is not the end of the picture.
            assert client.get(poster, headers=GOOD).status_code == 503
            with client.websocket_connect(SOCKET, headers={"Origin": ORIGIN}) as ws:
                ws.send_json({"type": "hello", "version": 1, "viewId": "home", "requestId": "hello"})
                snapshot(ws, "hello")
                # Cross-origin and header-less fetches are refused without an upstream fetch.
                for headers in (
                    {}, {"X-Panel-Frame": "0"}, {"Sec-Fetch-Site": "same-origin"},
                    {**GOOD, "Sec-Fetch-Site": "cross-site"}, {**GOOD, "Sec-Fetch-Site": "same-site"},
                    {**GOOD, "Origin": "https://other.test"},
                ):
                    refused = client.get(poster, headers=headers)
                    assert refused.status_code == 403, headers
                    assert not refused.content and "access-control-allow-origin" not in refused.headers
                    assert refused.headers["cache-control"] == "no-store"
                assert client.get(poster + "?v=1", headers=GOOD).status_code == 400
                assert client.request("GET", poster, headers=GOOD, content=b"x").status_code == 400
                for method in ("POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"):
                    wrong = client.request(method, poster, headers=GOOD)
                    assert wrong.status_code == 405 and wrong.headers["allow"] == "GET" and not wrong.content
                for bad in (_rev(POSTER).upper(), _rev(POSTER)[:-1], "0" * 24, "%2e%2e%2flocal", "poster_one.jpg"):
                    assert client.get(f"/assets/art/{bad}", headers=GOOD).status_code == 404
                assert client.get("/assets/art/" + _rev(POSTER) + "/x", headers=GOOD).status_code == 404
                assert client.get("/assets/art/", headers=GOOD).status_code == 404
                # A photo-frame URL does not serve art: that source has no publisher bound here.
                assert client.get(f"/assets/frame/{_rev(POSTER)}", headers=GOOD).status_code == 403
                assert fetched == []

                refusals = [
                    client.get(poster, headers={**GOOD, "Sec-Fetch-Site": "cross-site"}).status_code for _ in range(30)
                ]
                assert refusals[-1] == 429 and fetched == []

                ok = client.get(poster, headers={**GOOD, "Origin": ORIGIN})
                assert ok.status_code == 200, ok.status_code
                assert ok.headers["content-type"] == "image/jpeg"
                assert ok.headers["cache-control"] == "no-store"
                assert ok.headers["x-content-type-options"] == "nosniff"
                assert ok.headers["cross-origin-resource-policy"] == "same-origin"
                assert ok.headers["referrer-policy"] == "no-referrer"
                assert "sandbox" in ok.headers["content-security-policy"]
                assert "access-control-allow-origin" not in ok.headers and "location" not in ok.headers
                assert "etag" not in ok.headers and "last-modified" not in ok.headers
                assert len(ok.content) <= 48_000 and b"SyntheticCam" not in ok.content
                assert Image.open(io.BytesIO(ok.content)).size == (320, 480)
                assert client.get(poster, headers=GOOD).content == ok.content

                for url, size, most in ((notice, (960, 600), 180_000), (countdown, (880, 320), 64_000)):
                    other = client.get(url, headers=GOOD)
                    assert other.status_code == 200 and other.headers["content-type"] == "image/jpeg"
                    im = Image.open(io.BytesIO(other.content))
                    assert im.format == "JPEG" and im.size == size and len(other.content) <= most
                # Each image is read once, from /local only, with no credentials.
                assert [path for path, _ in fetched] == [POSTER, NOTICE, COUNTDOWN]
                for _, sent in fetched:
                    assert "authorization" not in sent and "cookie" not in sent
                    assert HA_TOKEN not in json.dumps(sent) and DISPLAY_TOKEN not in json.dumps(sent)

                # Revoked: the cached image is no longer served, and nothing is fetched for it.
                publish(ws, loop, False)
                assert client.get(poster, headers=GOOD).status_code in (404, 429)
                assert client.get(notice, headers=GOOD).status_code == 200
                publish(ws, loop, True)
                assert client.get(poster, headers=GOOD).status_code == 200
                assert [path for path, _ in fetched] == [POSTER, NOTICE, COUNTDOWN, POSTER]

                # A room keeps the same entity subscribed, but art is for an open Home only.
                ws.send_json({"type": "view", "viewId": "rooms/shed", "requestId": "shed"})
                snapshot(ws, "shed")
                assert client.get(notice, headers=GOOD).status_code in (503, 429)
                ws.send_json({"type": "view", "viewId": "home", "requestId": "back"})
                snapshot(ws, "back")
                assert client.get(notice, headers=GOOD).status_code == 200
            # Closing the socket ends Home demand.
            assert client.get(notice, headers=GOOD).status_code in (503, 429)
            # Home closing costs no picture its cached copy.
            assert [path for path, _ in fetched] == [POSTER, NOTICE, COUNTDOWN, POSTER]

    async def exercise() -> None:
        async with serve(synthetic_ha, "127.0.0.1", 0, process_request=http) as server:
            port = server.sockets[0].getsockname()[1]
            monkeypatch.setenv("PANEL_HA_URL", f"ws://127.0.0.1:{port}/api/websocket")
            await asyncio.to_thread(display, asyncio.get_running_loop())

    asyncio.run(exercise())


def test_lan_art_requires_ingress_identity(config: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    monkeypatch.setenv("PANEL_ADMISSION", "lan")
    (config.parent / "displays.json").write_text(json.dumps({"192.168.1.2": "wall"}))
    client = TestClient(create_app(), base_url=ORIGIN, follow_redirects=False)
    url = f"/assets/art/{_rev(POSTER)}"
    assert client.get(url, headers=GOOD).status_code == 403
    assert client.get(url, headers={**GOOD, "X-Forwarded-For": "192.168.1.9"}).status_code == 403
    # Admitted but nothing published (upstream unavailable): try again later, no bytes.
    r = client.get(url, headers={**GOOD, "X-Forwarded-For": "192.168.1.2"})
    assert r.status_code == 503 and not r.content and r.headers["cache-control"] == "no-store"
    statuses = [client.get(url, headers=GOOD).status_code for _ in range(40)]
    assert statuses[-1] == 429  # repeated denials are clamped


def test_art_is_refused_while_the_reference_module_is_absent(config: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    monkeypatch.setitem(sys.modules, "panel_gateway.art_reference", None)  # import fails
    client = TestClient(create_app(), base_url=ORIGIN, follow_redirects=False)
    client.cookies.set("panel_session", DISPLAY_TOKEN)
    r = client.get(f"/assets/art/{_rev(POSTER)}", headers=GOOD)
    assert r.status_code == 503 and not r.content
