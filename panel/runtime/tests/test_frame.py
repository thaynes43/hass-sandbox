"""GET /assets/frame/{revision}-{size} over loopback (OP1310): synthetic HA, synthetic pixels, no network."""

from __future__ import annotations

import asyncio
import io
import json
import re
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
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
    VIEWS,
    config,
)

FRAME = "sensor.wall_display_photo_frame_status"
FIRST = "/local/photo-frame/live/7/photo_0002.jpg"
SECOND = "/local/photo-frame/live/8/photo_0000.jpg"
SIZE = "-432x554"
GOOD = {"X-Panel-Frame": "1", "Sec-Fetch-Site": "same-origin"}


def _jpeg(color: tuple[int, int, int]) -> bytes:
    buf = io.BytesIO()
    exif = Image.Exif()
    exif[0x010F] = "SyntheticCam"
    Image.new("RGB", (1200, 1600), color).save(buf, "JPEG", quality=90, exif=exif.tobytes())
    return buf.getvalue()


def _bind(config_dir: Path) -> None:
    views: dict[str, list[dict[str, Any]]] = {
        view: [{"id": f"item_{i:03}", "entity": ENTITY, "label": "Temperature",
                "group": "weather" if view == "home" else "sensors", "attributes": ["unit_of_measurement"]}]
        for i, view in enumerate(VIEWS)
    }
    views["home"].append({"id": "frame", "entity": FRAME, "label": "Photo frame", "group": "photos", "attributes": []})
    views["rooms/shed"].append({
        "id": "frame_status", "entity": FRAME, "label": "Photo frame status", "group": "sensors", "attributes": [],
    })
    (config_dir.parent / "bindings.json").write_text(json.dumps({"version": 1, "views": views}))


def test_current_frame_is_read_only_for_admitted_same_origin_home(config: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    _bind(config)
    images = {FIRST: _jpeg((200, 40, 40)), SECOND: _jpeg((40, 200, 40))}
    fetched: list[tuple[str, dict[str, str]]] = []
    publish: dict[str, Any] = {}

    def http(connection: ServerConnection, request: WsRequest) -> WsResponse | None:
        if not request.path.startswith("/local/"):
            return None
        fetched.append((request.path, {k.lower(): v for k, v in request.headers.raw_items()}))
        body = images.get(request.path)
        if body is None:
            return WsResponse(404, "Not Found", Headers([("Content-Length", "0")]), b"")
        return WsResponse(200, "OK", Headers([("Content-Type", "image/jpeg"), ("Content-Length", str(len(body)))]), body)

    def event(sub: int, path: str) -> str:
        attrs = {"image_url": path, "displaying_filter_name": "Beach Days", "current_gen": path.split("/")[4]}
        return json.dumps({"type": "event", "id": sub, "event": {"a": {FRAME: {"s": "playing", "a": attrs}}}})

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
                await websocket.send(json.dumps({"type": "event", "id": request["id"], "event": {"a": {
                    ENTITY: {"s": "21", "a": {"unit_of_measurement": "°C"}}}}}))
                if FRAME in request["entity_ids"]:
                    await websocket.send(event(request["id"], FIRST))
                    publish["send"] = lambda path, sub=request["id"], ws=websocket: ws.send(event(sub, path))

    def snapshot_rev(ws: Any, want_change_from: str | None = None) -> str:
        for _ in range(12):
            message = ws.receive_json()
            model = message.get("model") or {}
            patch = message.get("changes") or message.get("patch") or {}
            entry = model.get("frame") or (patch.get("frame") if isinstance(patch, dict) else None)
            if isinstance(entry, dict) and "photoRevision" in entry and entry["photoRevision"] != want_change_from:
                text = json.dumps(message)
                assert "/local" not in text and "photo_000" not in text and "image_url" not in text
                return str(entry["photoRevision"])
        pytest.fail("no photoRevision")

    def display(loop: asyncio.AbstractEventLoop) -> None:
        with TestClient(create_app(), base_url=ORIGIN, follow_redirects=False) as client:
            # Unauthenticated: refused before any lookup, never a redirect, never bytes.
            denied = client.get("/assets/frame/" + "a" * 24, headers=GOOD)
            assert denied.status_code == 403 and not denied.content and denied.headers["cache-control"] == "no-store"
            assert client.post("/activate", data={"token": DISPLAY_TOKEN}, headers={"Origin": ORIGIN}).status_code == 303
            with client.websocket_connect(SOCKET, headers={"Origin": ORIGIN}) as ws:
                ws.send_json({"type": "hello", "version": 1, "viewId": "home", "requestId": "hello"})
                rev = snapshot_rev(ws)
                assert re.fullmatch(r"[0-9a-f]{24}", rev)
                path = f"/assets/frame/{rev}{SIZE}"
                # Cross-origin and header-less fetches are refused without an upstream fetch.
                for headers in (
                    {}, {"X-Panel-Frame": "0"}, {"Sec-Fetch-Site": "same-origin"},
                    {**GOOD, "Sec-Fetch-Site": "cross-site"}, {**GOOD, "Sec-Fetch-Site": "same-site"},
                    {**GOOD, "Origin": "https://other.test"},
                ):
                    refused = client.get(path, headers=headers)
                    assert refused.status_code in (400, 403), headers
                    assert not refused.content and "access-control-allow-origin" not in refused.headers
                assert client.get(path + "?v=1", headers=GOOD).status_code == 400
                assert client.post(path, headers=GOOD).status_code == 405
                assert client.get("/assets/frame/" + rev.upper() + SIZE, headers=GOOD).status_code == 404
                assert client.get("/assets/frame/" + rev[:-1] + SIZE, headers=GOOD).status_code == 404
                assert client.get("/assets/frame/%2e%2e%2flocal", headers=GOOD).status_code == 404
                assert client.get("/assets/frame/" + rev, headers=GOOD).status_code == 404  # no size
                assert fetched == []

                refused = [
                    client.get(path, headers={**GOOD, "Sec-Fetch-Site": "cross-site"}).status_code
                    for _ in range(30)
                ]
                assert refused[-1] == 429
                assert fetched == []
                ok = client.get(path, headers={**GOOD, "Origin": ORIGIN})
                assert ok.status_code == 200, ok.status_code
                assert ok.headers["content-type"] == "image/jpeg"
                assert ok.headers["cache-control"] == "no-store"
                assert ok.headers["x-content-type-options"] == "nosniff"
                assert ok.headers["cross-origin-resource-policy"] == "same-origin"
                assert "access-control-allow-origin" not in ok.headers and "location" not in ok.headers
                assert len(ok.content) <= 44_100 and b"SyntheticCam" not in ok.content
                im = Image.open(io.BytesIO(ok.content))
                assert im.size == (432, 554)
                assert client.get(path, headers=GOOD).content == ok.content
                assert [p for p, _ in fetched] == [FIRST]
                sent = fetched[0][1]
                assert "authorization" not in sent and "cookie" not in sent
                assert HA_TOKEN not in json.dumps(sent) and DISPLAY_TOKEN not in json.dumps(sent)

                # A new generation: the old revision is gone, the new one is read once.
                asyncio.run_coroutine_threadsafe(publish["send"](SECOND), loop).result(5)
                new = snapshot_rev(ws, want_change_from=rev)
                assert client.get(path, headers=GOOD).status_code in (404, 429)
                fresh = client.get(f"/assets/frame/{new}{SIZE}", headers=GOOD)
                assert fresh.status_code == 200 and fresh.content != ok.content
                assert [p for p, _ in fetched] == [FIRST, SECOND]
                # The room still subscribes to the publisher, but has no photo demand.
                ws.send_json({"type": "view", "viewId": "rooms/shed", "requestId": "shed"})
                for _ in range(12):
                    room = ws.receive_json()
                    if room.get("requestId") == "shed" and room.get("type") == "snapshot":
                        assert room["available"]
                        assert room["model"]["frame_status"]["state"] == "playing"
                        assert "photoRevision" not in room["model"]["frame_status"]
                        break
                else:
                    pytest.fail("no shed snapshot")
                assert client.get(f"/assets/frame/{new}{SIZE}", headers=GOOD).status_code in (404, 429)
            # Closing the socket also releases the room subscription.
            assert client.get(f"/assets/frame/{new}{SIZE}", headers=GOOD).status_code in (404, 429)

    async def exercise() -> None:
        async with serve(synthetic_ha, "127.0.0.1", 0, process_request=http) as server:
            port = server.sockets[0].getsockname()[1]
            monkeypatch.setenv("PANEL_HA_URL", f"ws://127.0.0.1:{port}/api/websocket")
            await asyncio.to_thread(display, asyncio.get_running_loop())

    asyncio.run(exercise())


def test_lan_frame_requires_ingress_identity(config: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    _bind(config)
    monkeypatch.setenv("PANEL_ADMISSION", "lan")
    (config.parent / "displays.json").write_text(json.dumps({"192.168.1.2": "wall"}))
    client = TestClient(create_app(), base_url=ORIGIN, follow_redirects=False)
    rev = "a" * 24
    assert client.get(f"/assets/frame/{rev}{SIZE}", headers=GOOD).status_code == 403
    assert client.get(f"/assets/frame/{rev}{SIZE}", headers={**GOOD, "X-Forwarded-For": "192.168.1.9"}).status_code == 403
    # Admitted but no current frame (upstream unavailable): not found, no bytes.
    r = client.get(f"/assets/frame/{rev}{SIZE}", headers={**GOOD, "X-Forwarded-For": "192.168.1.2"})
    assert r.status_code == 404 and not r.content
    statuses = [client.get(f"/assets/frame/{rev}{SIZE}", headers=GOOD).status_code for _ in range(40)]
    assert statuses[-1] == 429  # repeated denials are clamped
