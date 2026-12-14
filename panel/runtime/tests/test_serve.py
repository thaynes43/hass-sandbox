from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from panel_gateway.config import ConfigError, token_digest
from starlette.websockets import WebSocketDisconnect
from websockets.asyncio.server import ServerConnection, serve

from panel.runtime.serve import create_app

ORIGIN = "https://panel.test"
SOCKET = "wss://panel.test/ws"
DISPLAY_TOKEN = "d" * 43
HA_TOKEN = "synthetic-runtime-ha-credential"
ENTITY = "sensor.synthetic_temperature"
VIEWS = (
    "home",
    "rooms/shed",
    "rooms/front-yard",
    "rooms/back-yard",
    "rooms/driveway-garage",
    "rooms/entrance",
    "rooms/kitchen-dining",
    "rooms/living-room",
    "rooms/study-foyer",
    "rooms/primary",
    "rooms/cloffice",
    "rooms/kids-bedrooms",
    "rooms/bed-bath-beyond",
)


@pytest.fixture
def config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    dist = tmp_path / "dist"
    assets = dist / "assets"
    assets.mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><title>Panel test</title>")
    (dist / "version.json").write_text('{"version":"test"}')
    (assets / "index-AbCd_9-x.js").write_text("export {};\n")
    bindings = tmp_path / "bindings.json"
    bindings.write_text(
        json.dumps(
            {
                "version": 1,
                "views": {
                    view: [
                        {
                            "id": f"item_{i:03}",
                            "entity": ENTITY,
                            "label": "Temperature",
                            "group": "weather" if view == "home" else "sensors",
                            "attributes": ["unit_of_measurement"],
                        }
                    ]
                    for i, view in enumerate(VIEWS)
                },
            }
        )
    )
    displays = tmp_path / "displays.json"
    displays.write_text(json.dumps({token_digest(DISPLAY_TOKEN): "test-display"}))
    monkeypatch.setenv("PANEL_ORIGIN", ORIGIN)
    monkeypatch.setenv("PANEL_HA_URL", "ws://127.0.0.1:1/api/websocket")
    monkeypatch.setenv("PANEL_HA_TOKEN", HA_TOKEN)
    monkeypatch.setenv("PANEL_DIST_DIR", str(dist))
    monkeypatch.setenv("PANEL_BINDINGS_FILE", str(bindings))
    monkeypatch.setenv("PANEL_DISPLAYS_FILE", str(displays))
    return dist


def test_static_routes_and_cache_headers(config: Path) -> None:
    (config / "assets" / "source.js").write_text("unhashed")
    (config / "assets" / "escape-AbCd_9-x.js").symlink_to(config.parent / "displays.json")
    client = TestClient(create_app(), base_url=ORIGIN)
    assert client.head("/session").status_code == 401
    anonymous = client.get("/", follow_redirects=False)
    assert anonymous.status_code == 303 and anonymous.headers["location"] == "/activate"
    assert client.get("/activate").headers["referrer-policy"] == "same-origin"
    client.cookies.set("panel_session", DISPLAY_TOKEN)
    assert client.head("/session").status_code == 204
    assert client.head("/session").headers["cache-control"] == "no-store"
    index = client.get("/")
    assert "Panel test" in index.text
    assert index.headers["cache-control"] == "no-store"
    version = client.get("/version.json")
    assert version.json() == {"version": "test"}
    assert version.headers["cache-control"] == "no-store"
    asset = client.get("/assets/index-AbCd_9-x.js")
    assert asset.text == "export {};\n"
    assert asset.headers["cache-control"] == "public, max-age=31536000, immutable"
    assert client.head("/assets/index-AbCd_9-x.js").content == b""
    for path in (
        "/rooms/shed",
        "/index.html",
        "/version.json/",
        "/metrics",
        "/docs",
        "/assets/source.js",
        "/assets/escape-AbCd_9-x.js",
        "/assets/%2e%2e%2fversion.json",
        "/assets/unknown-AbCd_9-x.js",
        "/bindings.json",
        "/displays.json",
    ):
        assert client.get(path).status_code == 404, path


@pytest.mark.parametrize("origin", ["", "http://panel.test", f"{ORIGIN}/", f"{ORIGIN}:443", f"{ORIGIN}:99999"])
def test_requires_explicit_canonical_https_origin(
    config: Path,
    monkeypatch: pytest.MonkeyPatch,
    origin: str,
) -> None:
    monkeypatch.setenv("PANEL_ORIGIN", origin)
    with pytest.raises(ConfigError):
        create_app()


def test_private_files_stay_outside_the_client_mount(config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PANEL_DISPLAYS_FILE", str(config / "version.json"))
    with pytest.raises(ConfigError, match="private file outside"):
        create_app()


def test_ha_token_is_resolved_at_connection_time(config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PANEL_HA_TOKEN")
    client = TestClient(create_app(), base_url=ORIGIN)
    response = client.get("/healthz")
    assert response.status_code == 503
    assert response.json() == {"status": "degraded", "upstream": "unavailable"}


def test_activation_requires_exact_origin_and_provisioned_token(config: Path) -> None:
    client = TestClient(create_app(), base_url=ORIGIN, follow_redirects=False)
    form = client.get("/activate")
    assert form.status_code == 200
    assert form.headers["cache-control"] == "no-store"
    assert 'type="password"' in form.text
    for headers in ([], [("Origin", "https://other.test")], [("Origin", ORIGIN)] * 2):
        response = client.post("/activate", data={"token": DISPLAY_TOKEN}, headers=headers)
        assert response.status_code == 403
        assert "set-cookie" not in response.headers
    for payload in ({"token": "x" * 43}, {"token": DISPLAY_TOKEN, "extra": "x"}, {"token": "x" * 4096}):
        response = client.post("/activate", data=payload, headers={"Origin": ORIGIN})
        assert response.status_code == 403
        assert "set-cookie" not in response.headers
        assert payload["token"] not in response.text
    response = client.get(f"/activate?token={DISPLAY_TOKEN}")
    assert response.status_code == 200
    assert DISPLAY_TOKEN not in response.text
    assert not client.cookies


def test_activated_browser_uses_read_only_gateway_over_loopback(
    config: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    subscriptions: list[list[str]] = []
    sent_types: list[str] = []

    async def synthetic_ha(websocket: ServerConnection) -> None:
        assert websocket.request is not None and websocket.request.path == "/api/websocket"
        await websocket.send('{"type":"auth_required"}')
        assert json.loads(await websocket.recv()) == {"type": "auth", "access_token": HA_TOKEN}
        await websocket.send('{"type":"auth_ok"}')
        async for frame in websocket:
            request = json.loads(frame)
            kind = request["type"]
            sent_types.append(kind)
            if kind == "ping":
                await websocket.send(json.dumps({"type": "pong", "id": request["id"]}))
                continue
            await websocket.send(json.dumps({"type": "result", "id": request["id"], "success": True}))
            if kind == "subscribe_entities":
                subscriptions.append(request["entity_ids"])
                await websocket.send(
                    json.dumps(
                        {
                            "type": "event",
                            "id": request["id"],
                            "event": {"a": {ENTITY: {"s": "21", "a": {"unit_of_measurement": "°C"}}}},
                        }
                    )
                )

    def display() -> None:
        with TestClient(create_app(), base_url=ORIGIN, follow_redirects=False) as client:
            with (
                pytest.raises(WebSocketDisconnect) as unauthenticated,
                client.websocket_connect(SOCKET, headers={"Origin": ORIGIN}),
            ):
                pass
            assert unauthenticated.value.code == 4401

            activated = client.post("/activate", data={"token": DISPLAY_TOKEN}, headers={"Origin": ORIGIN})
            assert activated.status_code == 303
            assert activated.headers["location"] == "/"
            assert activated.headers["cache-control"] == "no-store"
            cookie = activated.headers["set-cookie"]
            assert cookie.startswith("panel_session=")
            assert all(flag in cookie for flag in ("Secure", "HttpOnly", "SameSite=strict", "Path=/"))
            assert "Domain=" not in cookie
            assert not activated.content

            with (
                pytest.raises(WebSocketDisconnect) as forbidden,
                client.websocket_connect(SOCKET, headers={"Origin": "https://other.test"}),
            ):
                pass
            assert forbidden.value.code == 4403

            with client.websocket_connect(SOCKET, headers={"Origin": ORIGIN}) as websocket:
                websocket.send_json({"type": "hello", "version": 1, "viewId": "home", "requestId": "hello"})
                for _ in range(6):
                    message = websocket.receive_json()
                    if message["type"] == "snapshot" and message["available"]:
                        break
                else:
                    pytest.fail("did not receive an available connected snapshot")
                assert message["model"] == {
                    "item_000": {
                        "attributes": {"unit_of_measurement": "°C"},
                        "group": "weather",
                        "kind": "sensor",
                        "label": "Temperature",
                        "state": "21",
                    }
                }
                assert client.get("/healthz").status_code == 200
                websocket.send_json(
                    {
                        "type": "command",
                        "requestId": "write",
                        "epoch": message["epoch"],
                        "actionId": "lamp.set",
                        "args": {"on": True},
                    }
                )
                assert websocket.receive_json() == {"type": "result", "requestId": "write", "status": "rejected"}

    async def exercise() -> None:
        async with serve(synthetic_ha, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            monkeypatch.setenv("PANEL_HA_URL", f"ws://127.0.0.1:{port}/api/websocket")
            await asyncio.to_thread(display)

    asyncio.run(exercise())
    assert subscriptions == [[ENTITY]]
    assert "call_service" not in sent_types


def enable_pairing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PANEL_PAIRING_KEY", "09" * 32)
    monkeypatch.setenv("PANEL_PAIRING_MANAGER", "test-display")


def test_pairing_requires_exact_authority_and_key(config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PANEL_PAIRING_MANAGER", "test-display")
    with pytest.raises(ConfigError, match="PANEL_PAIRING_KEY"):
        create_app()
    monkeypatch.setenv("PANEL_PAIRING_KEY", "short")
    with pytest.raises(ConfigError, match="signing key"):
        create_app()
    enable_pairing(monkeypatch)
    monkeypatch.setenv("PANEL_PAIRING_MANAGER", "other-display")
    with pytest.raises(ConfigError, match="manager"):
        create_app()


def test_pairing_replacement_expiry_budget_and_session_lifetime(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from panel_gateway.config import DisplayIdentity

    from panel.runtime import pairing

    now = 1800000000
    monkeypatch.setattr(pairing, "time", SimpleNamespace(monotonic=lambda: now, time=lambda: now))
    draws = iter([7, 83, 101, 670967])
    monkeypatch.setattr(pairing.secrets, "randbelow", lambda n: next(draws))
    displays = {token_digest(DISPLAY_TOKEN): DisplayIdentity("manager", "everyday")}
    manager = pairing.Pairing(displays, "manager", "01" * 32)
    old = manager.invite()
    assert old == "000007"
    fresh = manager.invite()
    assert fresh == "000083" and manager.redeem(old) is None
    for _ in range(4):
        assert manager.redeem("111111") is None
    assert manager.redeem(fresh) is None
    expired = manager.invite()
    now += 300
    assert manager.redeem(expired) is None
    code = manager.invite()
    now += 299
    ticket = manager.redeem(code)
    assert ticket and not manager.manages(ticket)
    assert manager.resolve(ticket) is not None
    assert manager.redeem(code) is None
    now += pairing.SESSION_SECONDS
    assert manager.resolve(ticket) is None


def test_pairing_admission_and_revocation(config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    enable_pairing(monkeypatch)
    monkeypatch.setattr("panel.runtime.pairing.secrets.randbelow", lambda n: 159)
    app = create_app()
    owner = TestClient(app, base_url=ORIGIN, follow_redirects=False)
    wall = TestClient(app, base_url=ORIGIN, follow_redirects=False)
    guest = TestClient(app, base_url=ORIGIN, follow_redirects=False)
    origin = {"Origin": ORIGIN}
    assert wall.post("/activate", headers=origin, data={"create": "1"}).status_code == 403
    assert owner.post("/activate", headers=origin, data={"token": DISPLAY_TOKEN}).status_code == 303
    assert owner.post("/activate", data={"create": "1"}).status_code == 403
    invite = owner.post("/activate", headers=origin, data={"create": "1"})
    assert invite.status_code == 200 and invite.headers["cache-control"] == "no-store"
    assert "000159" in invite.text and DISPLAY_TOKEN not in invite.text
    assert "000159" not in guest.get("/activate").text
    assert "000159" not in owner.get("/activate").text
    assert wall.post("/activate", data={"code": "000159"}).status_code == 403
    assert wall.post("/activate", headers=origin, data={"code": "000159", "other": "1"}).status_code == 403
    assert not wall.cookies
    paired = wall.post("/activate", headers=origin, data={"code": "000159"})
    assert paired.status_code == 303 and paired.headers["location"] == "/"
    assert all(flag in paired.headers["set-cookie"] for flag in ("Secure", "HttpOnly", "SameSite=strict"))
    ticket = wall.cookies["panel_session"]
    assert ticket.startswith("p1.") and DISPLAY_TOKEN not in ticket
    assert guest.post("/activate", headers=origin, data={"code": "000159"}).status_code == 403
    assert wall.post("/activate", headers=origin, data={"create": "1"}).status_code == 403
    assert wall.get("/").status_code == 200
    assert owner.post("/activate", headers=origin, data={"create": "1"}).status_code == 200
    restarted = TestClient(create_app(), base_url=ORIGIN, follow_redirects=False)
    assert restarted.post("/activate", headers=origin, data={"code": "000159"}).status_code == 403
    restarted.cookies.set("panel_session", ticket)
    assert restarted.head("/session").status_code == 204
    with restarted.websocket_connect(SOCKET, headers=origin):
        pass
    restarted.cookies.set("panel_session", ticket[:-1] + ("b" if ticket[-1] == "a" else "a"))
    assert restarted.head("/session").status_code == 401
    with pytest.raises(WebSocketDisconnect), restarted.websocket_connect(SOCKET, headers=origin):
        pass
    monkeypatch.setenv("PANEL_PAIRING_KEY", "10" * 32)
    rotated = TestClient(create_app(), base_url=ORIGIN)
    rotated.cookies.set("panel_session", ticket)
    assert rotated.head("/session").status_code == 401


def test_expiry_closes_an_open_session(config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from panel_gateway import gateway

    from panel.runtime.pairing import Pairing

    enable_pairing(monkeypatch)
    original = Pairing.resolve

    def resolve(self: Pairing, token: str):
        identity = original(self, token)
        assert identity is not None and identity.expires_at
        monkeypatch.setattr(gateway, "time", SimpleNamespace(time=lambda: identity.expires_at))
        return identity

    monkeypatch.setattr(Pairing, "resolve", resolve)
    monkeypatch.setattr("panel.runtime.pairing.secrets.randbelow", lambda n: 76)
    app = create_app()
    owner = TestClient(app, base_url=ORIGIN)
    owner.cookies.set("panel_session", DISPLAY_TOKEN)
    wall = TestClient(app, base_url=ORIGIN, follow_redirects=False)
    origin = {"Origin": ORIGIN}
    assert owner.post("/activate", headers=origin, data={"create": "1"}).status_code == 200
    assert wall.post("/activate", headers=origin, data={"code": "000076"}).status_code == 303
    with wall.websocket_connect(SOCKET, headers=origin) as ws, pytest.raises(WebSocketDisconnect) as closed:
        ws.receive_json()
    assert closed.value.code == 4401
