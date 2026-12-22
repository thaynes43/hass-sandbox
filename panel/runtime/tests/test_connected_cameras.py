"""Home camera stills in the real LAN runtime, behind PANEL_CAMERA_STILLS=1 (OP1335).

Synthetic only. One loopback server plays Home Assistant: its WebSocket API and its
camera proxy on the same authority, exactly as the reader pins them. The credential,
entities, addresses and the JPEG are made here; nothing leaves loopback.
"""

from __future__ import annotations

import asyncio
import io
import json
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import ExitStack
from pathlib import Path
from typing import Any

import httpx2
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from panel_gateway import camera_http
from panel_gateway.camera_http import CameraRefused, authorize_camera
from panel_gateway.camera_views import CameraGrant, CameraViews
from panel_gateway.config import ConfigError
from panel_gateway.gateway import Gateway
from PIL import Image
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route
from starlette.testclient import WebSocketTestSession
from starlette.websockets import WebSocketDisconnect
from websockets.asyncio.server import ServerConnection, serve
from websockets.datastructures import Headers
from websockets.http11 import Request as ProxyRequest
from websockets.http11 import Response as ProxyResponse

from panel.runtime.serve import create_app

ORIGIN = "https://panel.test"
SOCKET = "wss://panel.test/ws"
HA_TOKEN = "synthetic-camera-ha-credential"
SENSOR = "sensor.synthetic_temperature"
CAMERAS = {f"cam_{name}": f"camera.synthetic_{name}" for name in "abc"}
WALL, LAPTOP, STRANGER = "192.168.7.10", "192.168.7.11", "192.168.7.99"
ROOM = "rooms/shed"
VIEWS = (
    "home", ROOM, "rooms/front-yard", "rooms/back-yard", "rooms/driveway-garage", "rooms/entrance",
    "rooms/kitchen-dining", "rooms/living-room", "rooms/study-foyer", "rooms/primary", "rooms/cloffice",
    "rooms/kids-bedrooms", "rooms/bed-bath-beyond",
)
SAME = {"Sec-Fetch-Site": "same-origin"}


def _jpeg() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (64, 36), (30, 90, 140)).save(out, "JPEG")
    return out.getvalue()


JPEG = _jpeg()


class FakeHA:
    """Home Assistant on loopback: the entity WebSocket and the camera proxy."""

    def __init__(self) -> None:
        self.reads: list[str] = []
        self.port = 0
        self.down = False
        self._sockets: set[ServerConnection] = set()
        self._loop = asyncio.new_event_loop()
        self._stop = asyncio.Event()
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._loop.run_until_complete, args=(self._main(),), daemon=True)

    def proxy(self, connection: ServerConnection, request: ProxyRequest) -> ProxyResponse | None:
        if request.path == "/api/websocket":
            return connection.respond(503, "") if self.down else None
        self.reads.append(request.path)
        entity = request.path.removeprefix("/api/camera_proxy/")
        if request.headers.get("Authorization") != f"Bearer {HA_TOKEN}" or entity not in CAMERAS.values():
            return connection.respond(404, "")
        headers = Headers([("Content-Type", "image/jpeg"), ("Content-Length", str(len(JPEG)))])
        return ProxyResponse(200, "OK", headers, JPEG)

    async def socket(self, websocket: ServerConnection) -> None:
        self._sockets.add(websocket)
        try:
            await websocket.send('{"type":"auth_required"}')
            assert json.loads(await websocket.recv()) == {"type": "auth", "access_token": HA_TOKEN}
            await websocket.send('{"type":"auth_ok"}')
            async for frame in websocket:
                request = json.loads(frame)
                if request["type"] == "ping":
                    await websocket.send(json.dumps({"type": "pong", "id": request["id"]}))
                    continue
                assert request["type"] != "call_service"
                await websocket.send(json.dumps({"type": "result", "id": request["id"], "success": True}))
                if request["type"] == "subscribe_entities":
                    added = {
                        entity: {"s": "idle" if entity.startswith("camera.") else "21", "a": {}}
                        for entity in request["entity_ids"]
                    }
                    await websocket.send(json.dumps({"type": "event", "id": request["id"], "event": {"a": added}}))
        finally:
            self._sockets.discard(websocket)

    async def _main(self) -> None:
        async with serve(self.socket, "127.0.0.1", 0, process_request=self.proxy) as server:
            self.port = server.sockets[0].getsockname()[1]
            self._ready.set()
            await self._stop.wait()

    async def _drop(self) -> None:
        self.down = True
        for websocket in list(self._sockets):
            await websocket.close()

    def start(self) -> None:
        self._thread.start()
        assert self._ready.wait(5)

    def drop(self) -> None:
        """HA goes away: every connection closes and no new one is accepted."""
        asyncio.run_coroutine_threadsafe(self._drop(), self._loop).result(5)

    def stop(self) -> None:
        self._loop.call_soon_threadsafe(self._stop.set)
        self._thread.join(5)


def _bindings(cameras: dict[str, str]) -> dict[str, Any]:
    home: list[dict[str, Any]] = [
        {"id": key, "entity": entity, "label": "Camera", "group": "cameras", "attributes": []}
        for key, entity in cameras.items()
    ]
    views: dict[str, list[dict[str, Any]]] = {}
    for i, view in enumerate(VIEWS):
        sensor = {
            "id": f"item_{i:03}", "entity": SENSOR, "label": "Temperature",
            "group": "weather" if view == "home" else "sensors", "attributes": ["unit_of_measurement"],
        }
        views[view] = [*home, sensor] if view == "home" else [sensor]
    return {"version": 1, "views": views}


@pytest.fixture
def ha() -> Iterator[FakeHA]:
    fake = FakeHA()
    fake.start()
    try:
        yield fake
    finally:
        fake.stop()


@pytest.fixture
def lan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ha: FakeHA) -> Path:
    """A LAN runtime configuration with three Home cameras. The camera opt-in is not set."""
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><title>Panel test</title>")
    (dist / "version.json").write_text('{"version":"test"}')
    (dist / "assets" / "index-AbCd_9-x.js").write_text("export {};\n")
    bindings = tmp_path / "bindings.json"
    bindings.write_text(json.dumps(_bindings(CAMERAS)))
    displays = tmp_path / "displays.json"
    displays.write_text(json.dumps({WALL: "wall", LAPTOP: "laptop"}))
    monkeypatch.delenv("PANEL_CAMERA_STILLS", raising=False)
    monkeypatch.delenv("PANEL_CAMERA_VIDEO", raising=False)
    monkeypatch.setenv("PANEL_ADMISSION", "lan")
    monkeypatch.setenv("PANEL_ORIGIN", ORIGIN)
    monkeypatch.setenv("PANEL_HA_URL", f"ws://127.0.0.1:{ha.port}/api/websocket")
    monkeypatch.setenv("PANEL_HA_TOKEN", HA_TOKEN)
    monkeypatch.setenv("PANEL_DIST_DIR", str(dist))
    monkeypatch.setenv("PANEL_BINDINGS_FILE", str(bindings))
    monkeypatch.setenv("PANEL_DISPLAYS_FILE", str(displays))
    return bindings


@pytest.fixture
def cameras(lan: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("PANEL_CAMERA_STILLS", "1")
    with TestClient(create_app(), base_url=ORIGIN, follow_redirects=False) as client:
        yield client


def _snapshot(ws: WebSocketTestSession, request_id: str) -> int:
    for _ in range(12):
        message = ws.receive_json()
        if message["type"] == "snapshot" and message["requestId"] == request_id and message["available"]:
            assert isinstance(message["epoch"], int)
            return message["epoch"]
    pytest.fail("no available snapshot")


def _open(client: TestClient, stack: ExitStack, address: str, view: str = "home") -> tuple[WebSocketTestSession, int]:
    ws = stack.enter_context(
        client.websocket_connect(SOCKET, headers={"Origin": ORIGIN, "X-Forwarded-For": address})
    )
    ws.send_json({"type": "hello", "version": 1, "viewId": view, "requestId": "hello"})
    return ws, _snapshot(ws, "hello")


def _switch(ws: WebSocketTestSession, view: str) -> int:
    ws.send_json({"type": "view", "viewId": view, "requestId": f"to-{view[:4]}"})
    return _snapshot(ws, f"to-{view[:4]}")


def _demand(client: TestClient, address: str, epoch: int, keys: list[str], **headers: str) -> int:
    sent = {
        "X-Forwarded-For": address, "Origin": ORIGIN, "Content-Type": "application/json", **SAME, **headers,
    }
    reply = client.post("/media/cameras", headers=sent, content=json.dumps({"epoch": epoch, "keys": keys}))
    _private(reply)
    assert not reply.content
    return reply.status_code


def _still(client: TestClient, address: str, epoch: int, key: str, **headers: str) -> httpx2.Response:
    sent = {"X-Forwarded-For": address, "X-Panel-Epoch": str(epoch), **SAME, **headers}
    reply = client.get(f"/media/cameras/{key}", headers=sent)
    _private(reply)
    if reply.status_code == 200:
        assert reply.headers["content-type"] == "image/jpeg"
        assert reply.content.startswith(b"\xff\xd8\xff") and len(reply.content) <= 300_000
    else:
        assert not reply.content
    return reply


def _private(reply: httpx2.Response) -> None:
    """Every answer is uncacheable and names no entity, credential, address or upstream."""
    assert reply.headers["cache-control"] == "no-store"
    assert reply.headers["x-content-type-options"] == "nosniff"
    assert "location" not in reply.headers and "access-control-allow-origin" not in reply.headers
    text = (repr(sorted(reply.headers.items())) + reply.text) if reply.status_code != 200 else repr(reply.headers)
    for secret in (HA_TOKEN, "127.0.0.1", "camera.", "camera_proxy", WALL, LAPTOP):
        assert secret not in text


def _eventually_refused(client: TestClient, address: str, epoch: int, key: str) -> int:
    status = 200
    for _ in range(60):
        status = _still(client, address, epoch, key).status_code
        if status != 200:
            break
        time.sleep(0.05)
    return status


# --- opt-in ---------------------------------------------------------------------------


@pytest.mark.parametrize("value", [None, "", "0"])
def test_camera_routes_do_not_exist_unless_opted_in(
    lan: Path, monkeypatch: pytest.MonkeyPatch, ha: FakeHA, value: str | None
) -> None:
    if value is not None:
        monkeypatch.setenv("PANEL_CAMERA_STILLS", value)
    app = create_app()
    assert not any(str(getattr(route, "path", "")).startswith("/media") for route in app.routes)
    with TestClient(app, base_url=ORIGIN, follow_redirects=False) as client, ExitStack() as stack:
        _, epoch = _open(client, stack, WALL)  # the bindings do name cameras; the dashboard still works
        posted = client.post(
            "/media/cameras",
            headers={"X-Forwarded-For": WALL, "Origin": ORIGIN, "Content-Type": "application/json", **SAME},
            content=json.dumps({"epoch": epoch, "keys": ["cam_a"]}),
        )
        fetched = client.get(
            "/media/cameras/cam_a", headers={"X-Forwarded-For": WALL, "X-Panel-Epoch": str(epoch), **SAME}
        )
        assert posted.status_code == fetched.status_code == 404
        assert not fetched.content.startswith(b"\xff\xd8")
    assert ha.reads == []


@pytest.mark.parametrize("value", ["true", "yes", "on", "2", " 1", "1 ", "01", "1\n", "enabled"])
def test_any_other_opt_in_value_refuses_to_start(lan: Path, monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("PANEL_CAMERA_STILLS", value)
    with pytest.raises(ConfigError, match="PANEL_CAMERA_STILLS must be 1 or 0"):
        create_app()


def test_opt_in_is_refused_for_token_admission(lan: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PANEL_CAMERA_STILLS", "1")
    for mode in ("token", None):
        if mode is None:
            monkeypatch.delenv("PANEL_ADMISSION")
        else:
            monkeypatch.setenv("PANEL_ADMISSION", mode)
        with pytest.raises(ConfigError, match="requires PANEL_ADMISSION=lan"):
            create_app()


@pytest.mark.parametrize(
    "bound",
    [
        {},  # no Home cameras
        {f"cam_{i}": f"camera.synthetic_{i}" for i in range(10)},  # more than nine
        {"cam_a": "camera.synthetic_a", "cam_twin": "camera.synthetic_a"},  # one entity under two keys
        {"cam_a": "binary_sensor.synthetic_motion"},  # nothing in the group is a camera
    ],
)
def test_opt_in_without_valid_home_cameras_refuses_to_start(
    lan: Path, monkeypatch: pytest.MonkeyPatch, bound: dict[str, str]
) -> None:
    lan.write_text(json.dumps(_bindings(bound)))
    create_app()  # without the opt-in these bindings load as before
    monkeypatch.setenv("PANEL_CAMERA_STILLS", "1")
    with pytest.raises(ConfigError, match="requires valid Home camera bindings"):
        create_app()


def test_opt_in_refuses_to_start_when_the_build_lacks_the_camera_modules(
    lan: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "panel_gateway.camera_stills", None)
    create_app()  # the default build does not need them
    monkeypatch.setenv("PANEL_CAMERA_STILLS", "1")
    with pytest.raises(ConfigError, match="needs the camera modules"):
        create_app()


# --- stills ---------------------------------------------------------------------------


def test_one_reader_serves_demanded_stills_and_reads_only_on_request(cameras: TestClient, ha: FakeHA) -> None:
    client = cameras
    with ExitStack() as stack:
        _, wall = _open(client, stack, WALL)
        assert _still(client, WALL, wall, "cam_a").status_code == 403  # Home is open, nothing demanded
        assert _demand(client, WALL, wall, ["cam_a", "cam_b"]) == 204
        assert ha.reads == []  # demand alone reads nothing

        first = _still(client, WALL, wall, "cam_a")
        assert first.status_code == 200
        assert ha.reads == ["/api/camera_proxy/camera.synthetic_a"]
        assert _still(client, WALL, wall, "cam_a").content == first.content
        assert len(ha.reads) == 1  # a fresh frame is reused, not read again

        assert _still(client, WALL, wall, "cam_c").status_code == 403  # a Home camera it did not demand
        assert _still(client, WALL, wall, "cam_zzz").status_code == 404
        assert _still(client, WALL, wall, "camera.synthetic_a").status_code == 404  # an entity is not a key
        assert client.get("/media/other", headers={"X-Forwarded-For": WALL, **SAME}).status_code == 404

        # A second display has its own session, epoch and demand, and shares the one broker.
        _, laptop = _open(client, stack, LAPTOP)
        assert laptop != wall
        assert _still(client, LAPTOP, laptop, "cam_a").status_code == 403
        assert _still(client, LAPTOP, wall, "cam_a").status_code == 403  # another display's epoch
        assert _demand(client, LAPTOP, wall, ["cam_a"]) == 403
        assert _demand(client, LAPTOP, laptop, ["cam_a"]) == 204
        assert _still(client, LAPTOP, laptop, "cam_a").content == first.content
        assert len(ha.reads) == 1  # no second producer and no second read

        # Same-origin and identity checks of the existing routes, through the real runtime.
        assert _still(client, STRANGER, wall, "cam_a").status_code == 403
        assert _still(client, f"{WALL}, {LAPTOP}", wall, "cam_a").status_code == 403
        assert _still(client, WALL, wall, "cam_a", **{"Sec-Fetch-Site": "cross-site"}).status_code == 403
        assert _still(client, WALL, wall, "cam_a", Origin="https://other.test").status_code == 403
        assert _still(client, WALL, wall + 1000, "cam_a").status_code == 403
        bare = client.get("/media/cameras/cam_a", headers={"X-Forwarded-For": WALL, "X-Panel-Epoch": str(wall)})
        assert bare.status_code == 403 and not bare.content  # no Sec-Fetch-Site
        query = client.get(
            "/media/cameras/cam_a?u=http://127.0.0.1/",
            headers={"X-Forwarded-For": WALL, "X-Panel-Epoch": str(wall), **SAME},
        )
        assert query.status_code == 400 and not query.content
        assert _demand(client, WALL, wall, ["cam_a"], Origin="https://other.test") == 403
        assert _demand(client, WALL, wall, ["cam_a"], **{"Sec-Fetch-Site": "same-site"}) == 403
        assert _demand(client, STRANGER, wall, ["cam_a"]) == 403
        assert _demand(client, WALL, wall, ["cam_zzz"]) == 404
        assert _demand(client, WALL, wall, [f"cam_{i}" for i in range(10)]) == 400  # more than nine keys
        assert _still(client, WALL, wall, "cam_a").status_code == 200  # refusals changed no demand

        # A non-default set: any subset of the Home cameras replaces the previous one.
        assert _demand(client, WALL, wall, ["cam_c"]) == 204
        assert _still(client, WALL, wall, "cam_b").status_code == 403
        assert _still(client, WALL, wall, "cam_c").status_code == 200
        assert ha.reads == ["/api/camera_proxy/camera.synthetic_a", "/api/camera_proxy/camera.synthetic_c"]
        assert _demand(client, WALL, wall, []) == 204  # release
        assert _still(client, WALL, wall, "cam_c").status_code == 403
    assert len(ha.reads) == 2


def test_browsers_behind_one_address_keep_separate_demand_and_every_exit_revokes(
    cameras: TestClient, ha: FakeHA
) -> None:
    client = cameras
    with ExitStack() as stack:
        sockets = [_open(client, stack, WALL) for _ in range(6)]  # the LAN per-address limit
        epochs = [epoch for _, epoch in sockets]
        assert len(set(epochs)) == 6
        one, two, three = epochs[:3]
        assert _demand(client, WALL, one, ["cam_a"]) == 204
        assert _demand(client, WALL, two, ["cam_b"]) == 204
        assert _demand(client, WALL, three, ["cam_a", "cam_b"]) == 204
        assert _still(client, WALL, one, "cam_a").status_code == 200
        assert _still(client, WALL, two, "cam_b").status_code == 200
        assert _still(client, WALL, one, "cam_b").status_code == 403  # the neighbour's key, its own epoch
        assert _still(client, WALL, epochs[3], "cam_a").status_code == 403  # a browser that demanded nothing
        assert _still(client, LAPTOP, one, "cam_a").status_code == 403  # the epoch from another address
        assert len(ha.reads) == 2

        # Leaving Home: the old epoch is stale, the room epoch qualifies for nothing.
        room = _switch(sockets[0][0], ROOM)
        assert _still(client, WALL, one, "cam_a").status_code == 403
        assert _demand(client, WALL, one, ["cam_a"]) == 403
        assert _still(client, WALL, room, "cam_a").status_code == 403
        assert _demand(client, WALL, room, ["cam_a"]) == 403
        assert _still(client, WALL, two, "cam_b").status_code == 200  # the others are untouched
        assert _still(client, WALL, three, "cam_a").status_code == 200

        # Coming back opens a new epoch with no demand; the first epoch stays dead.
        back = _switch(sockets[0][0], "home")
        assert back not in epochs
        assert _still(client, WALL, back, "cam_a").status_code == 403
        assert _still(client, WALL, one, "cam_a").status_code == 403

        # Disconnect: revoked at once for that browser only.
        sockets[1][0].close()
        assert _eventually_refused(client, WALL, two, "cam_b") == 403
        assert _demand(client, WALL, two, ["cam_b"]) == 403
        assert _still(client, WALL, three, "cam_b").status_code == 200
        assert len(ha.reads) == 2  # every later still was the shared fresh frame

        # Home Assistant goes away: every remaining browser is refused, cached frame or not.
        ha.drop()
        assert _eventually_refused(client, WALL, three, "cam_a") in (403, 503)
        for epoch in (three, back, epochs[4]):
            assert _still(client, WALL, epoch, "cam_b").status_code in (403, 503)
            assert _demand(client, WALL, epoch, ["cam_a"]) in (403, 503)
    assert len(ha.reads) == 2


def test_an_epoch_collision_behind_one_address_is_refused_for_both(
    cameras: TestClient, ha: FakeHA, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Epochs never repeat in the gateway. If two browsers ever shared one, neither may be guessed."""
    monkeypatch.setattr(Gateway, "next_epoch", lambda self: 7)
    client = cameras
    with ExitStack() as stack:
        first, a = _open(client, stack, WALL)
        _, b = _open(client, stack, WALL)
        _, other = _open(client, stack, LAPTOP)
        assert a == b == other == 7
        assert _demand(client, WALL, 7, ["cam_a"]) == 403
        assert _still(client, WALL, 7, "cam_a").status_code == 403
        assert ha.reads == []
        # The same number at another address is that display's own single session.
        assert _demand(client, LAPTOP, 7, ["cam_a"]) == 204
        assert _still(client, LAPTOP, 7, "cam_a").status_code == 200
        assert _still(client, WALL, 7, "cam_a").status_code == 403
        # Once one of the two is gone the survivor is unambiguous again, with no demand yet.
        first.close()
        for _ in range(60):
            if _demand(client, WALL, 7, ["cam_a"]) == 204:
                break
            time.sleep(0.05)
        assert _still(client, WALL, 7, "cam_a").status_code == 200
    assert len(ha.reads) == 1


def test_a_seventh_browser_is_not_admitted_and_gets_no_camera(cameras: TestClient, ha: FakeHA) -> None:
    client = cameras
    with ExitStack() as stack:
        epochs = [_open(client, stack, WALL)[1] for _ in range(6)]
        with (
            pytest.raises(WebSocketDisconnect) as refused,
            client.websocket_connect(SOCKET, headers={"Origin": ORIGIN, "X-Forwarded-For": WALL}),
        ):
            pass
        assert refused.value.code == 1013
        assert _demand(client, WALL, max(epochs) + 1, ["cam_a"]) == 403
    for epoch in epochs:  # every socket has closed
        assert _eventually_refused(client, WALL, epoch, "cam_a") == 403
    assert ha.reads == []


# --- the authorization a selected stream reuses ---------------------------------------


@pytest.mark.parametrize("video_enabled", [False, True])
def test_camera_demand_advertises_video_only_after_admission(
    lan: Path, monkeypatch: pytest.MonkeyPatch, video_enabled: bool,
) -> None:
    monkeypatch.setenv("PANEL_CAMERA_STILLS", "1")
    monkeypatch.setenv("PANEL_CAMERA_VIDEO", "1" if video_enabled else "0")
    headers = {"X-Forwarded-For": WALL, "Origin": ORIGIN, **SAME}
    capability = "x-panel-camera-video"
    with TestClient(create_app(), base_url=ORIGIN, follow_redirects=False) as client, ExitStack() as stack:
        denied = client.post("/media/cameras", headers=headers, json={"epoch": 1, "keys": ["cam_a"]})
        assert denied.status_code == 403 and capability not in denied.headers

        _, epoch = _open(client, stack, WALL)
        accepted = client.post("/media/cameras", headers=headers, json={"epoch": epoch, "keys": ["cam_a"]})
        assert accepted.status_code == 204
        assert accepted.headers.get(capability) == ("1" if video_enabled else None)

        released = client.post("/media/cameras", headers=headers, json={"epoch": epoch, "keys": []})
        assert released.status_code == 204 and capability not in released.headers


def test_authorize_camera_grants_one_demanded_home_camera_and_tracks_revocation(
    lan: Path, monkeypatch: pytest.MonkeyPatch, ha: FakeHA
) -> None:
    grants: list[CameraGrant] = []
    mount = camera_http.mount_camera_http

    def mount_with_peer(app: FastAPI, gateway: Gateway, views: CameraViews, *, video_enabled: bool, wall_enabled: bool) -> None:
        """A stand-in for the sibling's stream route: it authorizes and reads nothing."""

        async def peer(request: Request) -> Response:
            try:
                grants.append(authorize_camera(request, gateway, views, request.path_params["key"]))
            except CameraRefused as refused:
                return Response(status_code=refused.status)
            return Response(status_code=204)

        app.router.routes.append(Route("/peer/{key}", peer))
        mount(app, gateway, views, video_enabled=video_enabled, wall_enabled=wall_enabled)

    monkeypatch.setattr(camera_http, "mount_camera_http", mount_with_peer)
    monkeypatch.setenv("PANEL_CAMERA_STILLS", "1")

    def ask(address: str, epoch: int, key: str, path: str = "", **headers: str) -> int:
        sent = {"X-Forwarded-For": address, "X-Panel-Epoch": str(epoch), **SAME, **headers}
        reply = client.get(f"/peer/{key}{path}", headers=sent)
        assert not reply.content
        return reply.status_code

    with TestClient(create_app(), base_url=ORIGIN, follow_redirects=False) as client, ExitStack() as stack:
        ws, wall = _open(client, stack, WALL)
        _, laptop = _open(client, stack, LAPTOP)
        assert ask(WALL, wall, "cam_a") == 403  # not demanded
        assert _demand(client, WALL, wall, ["cam_a"]) == 204
        assert ask(WALL, wall, "cam_b") == 403
        assert ask(WALL, wall, "cam_zzz") == 404
        assert ask(WALL, wall, "camera.synthetic_a") == 404  # only an opaque key is accepted
        assert ask(WALL, wall, "cam_a", "?entity=camera.synthetic_b") == 400
        assert ask(WALL, wall, "cam_a", **{"Sec-Fetch-Site": "cross-site"}) == 403
        assert ask(WALL, wall, "cam_a", Origin="https://other.test") == 403
        assert ask(LAPTOP, wall, "cam_a") == 403
        assert ask(LAPTOP, laptop, "cam_a") == 403
        assert ask(STRANGER, wall, "cam_a") == 403
        assert ask(WALL, laptop, "cam_a") == 403
        assert not grants

        assert ask(WALL, wall, "cam_a") == 204
        (grant,) = grants
        assert (grant.key, grant.entity_id) == ("cam_a", CAMERAS["cam_a"]) and grant.valid()
        assert ha.reads == []  # authorizing reads nothing

        assert _demand(client, WALL, wall, ["cam_b"]) == 204  # the display stops showing it
        assert not grant.valid()
        assert _demand(client, WALL, wall, ["cam_a"]) == 204  # a re-add does not revive the old grant
        assert not grant.valid()

        assert ask(WALL, wall, "cam_a") == 204
        assert grants[-1].valid()
        _switch(ws, ROOM)  # view change
        assert not grants[-1].valid()

        home = _switch(ws, "home")
        assert _demand(client, WALL, home, ["cam_a"]) == 204
        assert ask(WALL, home, "cam_a") == 204
        assert grants[-1].valid()
        ws.close()  # disconnect
        for _ in range(60):
            if not grants[-1].valid():
                break
            time.sleep(0.05)
        assert not grants[-1].valid()

        assert _demand(client, LAPTOP, laptop, ["cam_c"]) == 204
        assert ask(LAPTOP, laptop, "cam_c") == 204
        assert grants[-1].valid()
        ha.drop()  # upstream loss
        for _ in range(60):
            if not grants[-1].valid():
                break
            time.sleep(0.05)
        assert not grants[-1].valid()
    assert not any(grant.valid() for grant in grants)  # and the runtime has stopped
    assert ha.reads == []


def test_a_closing_socket_drops_its_demand_before_the_session_cleans_up(
    lan: Path, monkeypatch: pytest.MonkeyPatch, ha: FakeHA
) -> None:
    """The runtime revokes at the disconnect itself, not when the session has finished closing."""
    left: list[tuple[bool, bool, int]] = []
    mount = camera_http.mount_camera_http

    def mount_and_watch(app: FastAPI, gateway: Gateway, views: CameraViews, *, video_enabled: bool, wall_enabled: bool) -> None:
        leave = views.leave

        def watched_leave(session: Any) -> None:
            before = views.displays
            leave(session)
            left.append((session in gateway._sessions, session._closed, before - views.displays))

        monkeypatch.setattr(views, "leave", watched_leave)
        mount(app, gateway, views, video_enabled=video_enabled, wall_enabled=wall_enabled)

    monkeypatch.setattr(camera_http, "mount_camera_http", mount_and_watch)
    monkeypatch.setenv("PANEL_CAMERA_STILLS", "1")
    with TestClient(create_app(), base_url=ORIGIN, follow_redirects=False) as client, ExitStack() as stack:
        ws, epoch = _open(client, stack, WALL)
        assert _demand(client, WALL, epoch, ["cam_a"]) == 204
        assert not left
        ws.close()
        assert _eventually_refused(client, WALL, epoch, "cam_a") == 403
        # Still admitted, already marked closed, and its one demand removed by this call.
        assert left[0] == (True, True, 1)
    assert ha.reads == []
