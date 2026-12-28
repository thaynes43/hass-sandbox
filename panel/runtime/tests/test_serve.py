from __future__ import annotations

import asyncio
import json
import logging
import os
from collections.abc import Callable
from contextlib import ExitStack
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from panel_gateway.config import ConfigError, token_digest
from starlette.websockets import WebSocketDisconnect
from websockets.asyncio.server import ServerConnection, serve

from panel.runtime.serve import _configured_gateway, create_app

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
    monkeypatch.delenv("PANEL_CONTROLS_FILE", raising=False)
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


@pytest.mark.parametrize(("missing", "level", "line"), [
    (None, logging.INFO, "Home locks: 4 bound, 4 with a pending helper"),
    ("input_select.synthetic_gate_b_pending", logging.WARNING, "Home locks: 4 bound, 3 with a pending helper"),
    ("lock.synthetic_gate_b", logging.WARNING, "Home locks: 3 bound, 3 with a pending helper"),
    ("all", logging.WARNING, "Home locks: 0 bound, 0 with a pending helper"),
])
def test_startup_counts_the_entry_locks_and_their_helpers(
    config: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
    missing: str | None, level: int, line: str,
) -> None:
    from panel_gateway import connected

    locks = [f"lock.synthetic_gate_{slot}" for slot in "abcd"]
    helpers = {lock: f"input_select.synthetic_gate_{lock[-1]}_pending" for lock in locks}
    monkeypatch.setattr(connected, "_ENTRY_LOCK_EXPECTATIONS", dict.fromkeys(locks, "locked"))
    monkeypatch.setattr(connected, "_ENTRY_LOCK_PENDING", helpers)
    bindings = config.parent / "bindings.json"
    document = json.loads(bindings.read_text())
    document["views"]["home"] += [
        {"id": f"gate_{i:03}", "entity": entity, "label": f"Private name {i}", "group": "locks", "attributes": []}
        for i, entity in enumerate([*locks, *helpers.values()]) if missing not in (entity, "all")
    ]
    bindings.write_text(json.dumps(document))
    with caplog.at_level(logging.INFO):
        create_app()
    noted = [r for r in caplog.records if "lock" in r.getMessage().lower()]
    assert [(r.name, r.levelno, r.getMessage()) for r in noted] == [("uvicorn.error", level, line)]
    assert not any(secret in caplog.text for secret in ("synthetic", "Private name", HA_TOKEN))


@pytest.fixture
def controls_startup(config: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """One private opt-in and a tiny marked build; no HA connection is started."""
    from panel_gateway.room_power import item_key

    room, entity = "rooms/kitchen-dining", "light.synthetic_runtime_lamp"
    key = item_key(room, entity)
    bindings = config.parent / "bindings.json"
    document = json.loads(bindings.read_text())
    document["views"][room] = [
        {"id": key, "entity": entity, "label": "Reading lamp", "group": "lights", "attributes": ["brightness"]},
    ]
    bindings.write_text(json.dumps(document))
    (config.parent / "displays.json").write_text(json.dumps({"10.254.123.10": "test-display"}))
    (config / ".room-controls").write_text("1")
    grant = {"view": room, "key": key, "entity": entity}
    private = config.parent / "controls.json"
    private.write_text(json.dumps({"enabled": True, "display_addresses": ["10.254.123.10"],
                                   "power_grants": [grant], "level_grants": [grant]}))
    monkeypatch.setenv("PANEL_ADMISSION", "lan")
    monkeypatch.setenv("PANEL_CONTROLS_FILE", str(private))
    return private


def test_explicit_controls_load_from_a_private_file_and_marked_build(controls_startup: Path) -> None:
    # Constructing the runtime validates config but never enters its lifespan or connects to HA.
    client = TestClient(create_app(), base_url=ORIGIN)
    for path in ("/controls.json", "/.room-controls"):
        reply = client.get(path, headers={"X-Forwarded-For": "10.254.123.10"})
        assert reply.status_code == 404


@pytest.mark.parametrize("mode", [None, "token"])
def test_controls_refuse_token_admission(
    controls_startup: Path, monkeypatch: pytest.MonkeyPatch, mode: str | None,
) -> None:
    (controls_startup.parent / "displays.json").write_text(json.dumps({token_digest(DISPLAY_TOKEN): "test-display"}))
    if mode is None:
        monkeypatch.delenv("PANEL_ADMISSION")
    else:
        monkeypatch.setenv("PANEL_ADMISSION", mode)
    with pytest.raises(ConfigError, match="PANEL_CONTROLS_FILE"):
        create_app()


@pytest.mark.parametrize("document", ["null", "{}", "[]", "{", '{"enabled":true,"enabled":true}'])
def test_controls_refuse_null_malformed_or_incomplete_documents(controls_startup: Path, document: str) -> None:
    controls_startup.write_text(document)
    with pytest.raises(ConfigError, match="PANEL_CONTROLS_FILE"):
        create_app()


@pytest.mark.parametrize("symlink", [False, True])
def test_controls_file_must_resolve_outside_client_dist(
    controls_startup: Path, config: Path, monkeypatch: pytest.MonkeyPatch, symlink: bool,
) -> None:
    public = config / "public-controls.json"
    public.write_text(controls_startup.read_text())
    if symlink:
        linked = controls_startup.parent / "linked-controls.json"
        linked.symlink_to(public)
        monkeypatch.setenv("PANEL_CONTROLS_FILE", str(linked))
    else:
        monkeypatch.setenv("PANEL_CONTROLS_FILE", str(public))
    with pytest.raises(ConfigError, match="PANEL_CONTROLS_FILE"):
        create_app()


@pytest.mark.parametrize("marker", [None, "", "0", "1\n", "true"])
def test_controls_require_the_exact_client_build_marker(
    controls_startup: Path, config: Path, marker: str | None,
) -> None:
    path = config / ".room-controls"
    if marker is None:
        path.unlink()
    else:
        path.write_text(marker)
    with pytest.raises(ConfigError, match="PANEL_CONTROLS_FILE"):
        create_app()


def test_read_only_build_needs_no_controls_marker(config: Path) -> None:
    assert not (config / ".room-controls").exists()
    create_app()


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
                        "facts": [["Unit", "°C"]],
                        "group": "weather",
                        "kind": "sensor",
                        "label": "Temperature",
                        "said": {"detail": "", "tone": "idle", "value": "21°C"},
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


@pytest.mark.parametrize("address", ["", "*", "10.1.1.1/24", "127.0.0.1", "10.1.1.01", "8.8.8.8", "192.168.1.3,10.0.0.1"])
def test_lan_requires_single_exact_addresses(config: Path, monkeypatch: pytest.MonkeyPatch, address: str) -> None:
    monkeypatch.setenv("PANEL_ADMISSION", "lan")
    (config.parent / "displays.json").write_text(json.dumps({address: "wall"}))
    with pytest.raises(ConfigError, match="private IPv4"):
        create_app()


def test_lan_excludes_cookie_auth_and_rechecks_socket(config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PANEL_ADMISSION", "lan")
    with pytest.raises(ConfigError):
        create_app()  # no mixing in a token map
    displays = {"192.168.1.2": "wall-a", "192.168.1.3": "wall-b"}
    (config.parent / "displays.json").write_text(json.dumps(displays))
    client = TestClient(create_app(), base_url=ORIGIN, follow_redirects=False)
    for addr in displays:
        allowed = {"X-Forwarded-For": addr}
        assert client.head("/session", headers=allowed).status_code == 204
        page = client.get("/", headers=allowed)
        assert page.status_code == 200 and "set-cookie" not in page.headers
        assert page.headers["cache-control"] == "no-store"
        assert client.get("/assets/index-AbCd_9-x.js", headers=allowed).status_code == 200
        logo = client.get("/assets/rating/critics/58", headers=allowed)
        assert logo.status_code == 200 and logo.headers["content-type"] == "image/png" and logo.content.startswith(b"\x89PNG")
        assert logo.headers["cache-control"] == "private, max-age=86400"
        assert client.get("/assets/rating/critics/60", headers=allowed).content != logo.content
        assert client.get("/assets/rating/plex/60", headers=allowed).status_code == 404
        packed = client.get("/assets/index-AbCd_9-x.js", headers={**allowed, "Accept-Encoding": "gzip"})
        assert packed.headers["content-encoding"] == "gzip" and packed.headers["cache-control"].startswith("private,")
        with client.websocket_connect(SOCKET, headers={**allowed, "Origin": ORIGIN}):
            pass
        with pytest.raises(WebSocketDisconnect), client.websocket_connect(SOCKET, headers=allowed):
            pass
    assert not client.cookies
    assert client.get("/activate").status_code == 404
    assert client.post("/activate", headers={"Origin": ORIGIN}, data={"token": DISPLAY_TOKEN}).status_code == 404
    client.cookies.set("panel_session", DISPLAY_TOKEN)
    for forwarded in ([], ["192.168.1.4"], ["192.168.1.2, 192.168.1.4"], ["192.168.1.2", "192.168.1.3"]):
        headers = [("X-Forwarded-For", ip) for ip in forwarded]
        denied = client.get("/", headers=headers)
        assert denied.status_code == 403
        assert denied.headers["content-type"].startswith("text/html")
        assert denied.headers["cache-control"] == "no-store"
        assert "default-src 'none'" in denied.headers["content-security-policy"]
        assert "set-cookie" not in denied.headers
        assert "<title>Panel access denied</title>" in denied.text
        assert "<script" not in denied.text and "Panel test" not in denied.text
        assert all(address not in denied.text for address in (*displays, *forwarded))
        assert client.head("/", headers=headers).content == b""
        assert client.head("/session", headers=headers).status_code == 401
        assert client.get("/assets/index-AbCd_9-x.js", headers=headers).status_code == 403
        assert client.get("/assets/rating/imdb/7.4", headers=headers).status_code == 403
        with (
            pytest.raises(WebSocketDisconnect),
            client.websocket_connect(SOCKET, headers={"Origin": ORIGIN, "X-Forwarded-For": ", ".join(forwarded)}),
        ):
            pass
    assert client.get("/version.json").status_code == 200


def _denied(client: TestClient, headers: dict[str, str]) -> int:
    with pytest.raises(WebSocketDisconnect) as refused, client.websocket_connect(SOCKET, headers=headers):
        pass
    return refused.value.code


def test_lan_admits_bounded_browsers_per_address_and_releases_them(
    config: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Chrome and Safari on one laptop share an address: six sockets, the global cap still 16."""
    monkeypatch.setenv("PANEL_ADMISSION", "lan")
    laptops = {f"192.168.1.{n}": f"laptop-{n}" for n in range(10, 14)}
    (config.parent / "displays.json").write_text(json.dumps(laptops))
    with TestClient(create_app(), base_url=ORIGIN, follow_redirects=False) as client, ExitStack() as open_sockets:
        first, second, third, fourth = ({"Origin": ORIGIN, "X-Forwarded-For": addr} for addr in laptops)
        for _ in range(6):
            open_sockets.enter_context(client.websocket_connect(SOCKET, headers=first))
        assert _denied(client, first) == 1013  # per-address cap
        assert _denied(client, {"Origin": ORIGIN, "X-Forwarded-For": "192.168.1.99"}) == 4401
        assert _denied(client, {"X-Forwarded-For": "192.168.1.11"}) == 4403
        for headers in (second, second, second, second, second, second, third, third, third, third):
            open_sockets.enter_context(client.websocket_connect(SOCKET, headers=headers))
        assert _denied(client, fourth) == 1013  # the global cap of 16 is unchanged
        open_sockets.close()  # every browser disconnects
        with ExitStack() as reopened:
            for _ in range(6):
                reopened.enter_context(client.websocket_connect(SOCKET, headers=fourth))
            assert _denied(client, fourth) == 1013
            reopened.enter_context(client.websocket_connect(SOCKET, headers=first))


def test_token_displays_keep_two_sockets_each(config: Path) -> None:
    with TestClient(create_app(), base_url=ORIGIN, follow_redirects=False) as client, ExitStack() as open_sockets:
        client.cookies.set("panel_session", DISPLAY_TOKEN)
        for _ in range(2):
            open_sockets.enter_context(client.websocket_connect(SOCKET, headers={"Origin": ORIGIN}))
        assert _denied(client, {"Origin": ORIGIN}) == 1013


def test_only_immutable_scripts_and_styles_negotiate_gzip(config: Path) -> None:
    name = "main-AbCd_9-x.css"
    body = b".test { color: blue }\n" * 400
    (config / "assets" / name).write_bytes(body)
    client = TestClient(create_app(), base_url=ORIGIN)
    path = "/assets/" + name
    for encoding in ["gzip", "br, GZip; q=0.8", "deflate, gzip, br"]:
        headers = {"Accept-Encoding": encoding}
        page = client.get(path, headers=headers)
        assert page.content == body
        assert page.headers["content-encoding"] == "gzip"
        assert page.headers["x-content-type-options"] == "nosniff"
        assert page.headers["vary"] == "Accept-Encoding"
        assert int(page.headers["content-length"]) < len(body)
        head = client.head(path, headers=headers)
        assert not head.content and head.headers["content-length"] == page.headers["content-length"]
        assert "content-encoding" not in client.get("/version.json", headers=headers).headers
    for encoding in ["identity", "gzip;q=0", "x-gzip-fake", "br, gzip; q=0.000"]:
        raw = client.get(path, headers={"Accept-Encoding": encoding})
        assert raw.content == body and "content-encoding" not in raw.headers
        assert raw.headers["vary"] == "Accept-Encoding"
    partial = client.get(path, headers={"Range": "bytes=1-3", "Accept-Encoding": "gzip"})
    assert partial.status_code == 206 and partial.content == body[1:4]


def test_optional_card_routes_need_control_config(config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PANEL_CARD_ACTIONS", "1")
    with pytest.raises(ConfigError, match="Card actions require"):
        create_app()


@pytest.mark.parametrize("path", ["/assets/card-actions", "/assets/calendar-view"])
def test_card_adapters_start_only_on_opt_in(controls_startup: Path, monkeypatch: pytest.MonkeyPatch, path: str) -> None:
    assert not any(getattr(route, "path", None) == path for route in create_app().routes)
    monkeypatch.setenv("PANEL_CARD_ACTIONS", "1")
    app = create_app()
    assert sum(getattr(route, "path", None) == path for route in app.routes) == 1
    # Neither an IP alone nor a made-up epoch can open the handlers.
    client = TestClient(app, base_url=ORIGIN)
    reply = client.post(path, headers={
        "X-Forwarded-For": "10.254.123.10", "Origin": ORIGIN, "X-Panel-Epoch": "99",
    }, json={"name": "board", "body": {"op": "read"}})
    assert reply.status_code == 403 and not reply.content


def test_the_board_offers_the_readings_of_the_served_policy(controls_startup: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from panel_gateway import board_actions

    given = []
    made = board_actions.for_home
    monkeypatch.setattr(board_actions, "for_home", lambda policy: given.append(policy) or made(policy))
    monkeypatch.setenv("PANEL_CARD_ACTIONS", "1")
    create_app()
    assert len(given) == 1 and given[0].views["home"].features


def test_the_board_program_takes_over_only_with_its_address_and_token(controls_startup: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from panel_gateway import board_actions, board_orders

    made = {"old": 0, "new": 0}

    def counted(name: str, factory: Callable[..., object]) -> Callable[..., object]:
        def make(*given: object) -> object:
            made[name] += 1
            return factory(*given)
        return make

    monkeypatch.setattr(board_actions, "for_home", counted("old", board_actions.for_home))
    monkeypatch.setattr(board_orders, "for_home", counted("new", board_orders.for_home))
    monkeypatch.setenv("PANEL_CARD_ACTIONS", "1")
    # A token alone changes nothing.
    monkeypatch.setenv("PANEL_BOARD_TOKEN", "a-made-up-token-for-tests")
    assert _configured_gateway(Path(os.environ["PANEL_DIST_DIR"]))[0].keeper is None
    create_app()
    assert made == {"old": 1, "new": 0}
    monkeypatch.setenv("PANEL_BOARD_URL", "http://board.test:8000")
    assert _configured_gateway(Path(os.environ["PANEL_DIST_DIR"]))[0].keeper is not None
    create_app()
    assert made["new"] == 1, "two roads to the board"
    monkeypatch.delenv("PANEL_BOARD_TOKEN")
    with pytest.raises(ConfigError, match="PANEL_BOARD_TOKEN is empty"):
        create_app()
    monkeypatch.setenv("PANEL_BOARD_TOKEN", "short")
    with pytest.raises(ConfigError, match="requires its token"):
        create_app()


@pytest.mark.parametrize(("addresses", "level", "line"), [
    ("10.254.123.10", logging.INFO, "Timer chime: on from the start on 1 of 1 displays"),
    ("10.254.123.11", logging.WARNING, "Timer chime: on from the start on 0 of 1 displays"),
    ("10.254.123.10,10.254.123.99", logging.WARNING, "Timer chime: on from the start on 1 of 2 displays"),
    ("", None, None),
])
def test_startup_counts_the_displays_that_chime(
    controls_startup: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
    addresses: str, level: int | None, line: str | None,
) -> None:
    (controls_startup.parent / "displays.json").write_text(json.dumps({
        "10.254.123.10": "test-display", "10.254.123.11": "test-viewer",
    }))
    monkeypatch.setenv("PANEL_CARD_ACTIONS", "1")
    monkeypatch.setenv("PANEL_CHIME_ADDRESSES", addresses)
    with caplog.at_level(logging.INFO):
        create_app()
    noted = [(r.levelno, r.getMessage()) for r in caplog.records if "chime" in r.getMessage()]
    assert noted == ([(level, line)] if line else [])
    assert "10.254" not in caplog.text and "test-display" not in caplog.text


@pytest.mark.parametrize("addresses", ["kitchen", "10.254.123.10,", "10.254.123.10, 10.254.123.11",
                                       "10.254.123.010", "10.254.123.10,10.254.123.10", "10.254.123.0/24"])
def test_chime_addresses_are_exact(controls_startup: Path, monkeypatch: pytest.MonkeyPatch, addresses: str) -> None:
    monkeypatch.setenv("PANEL_CHIME_ADDRESSES", addresses)
    with pytest.raises(ConfigError, match="PANEL_CHIME_ADDRESSES"):
        create_app()


def test_the_chime_tracker_is_one_device_tracker(controls_startup: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PANEL_CARD_ACTIONS", "1")
    for entity in ("sensor.made_up", "device_tracker.", "device_tracker.a,device_tracker.b", "device_tracker.A", " device_tracker.a"):
        monkeypatch.setenv("PANEL_CHIME_TRACKER", entity)
        with pytest.raises(ConfigError, match="PANEL_CHIME_TRACKER"):
            create_app()
    for entity, kept in (("device_tracker.made_up_1", "device_tracker.made_up_1"), ("", None)):
        monkeypatch.setenv("PANEL_CHIME_TRACKER", entity)
        gateway, _ = _configured_gateway(Path(os.environ["PANEL_DIST_DIR"]))
        assert gateway.config.chime_tracker == kept


def test_music_frame_only_for_registered_walls(controls_startup: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    headers = {"X-Forwarded-For": "10.254.123.10"}
    spectator = {"X-Forwarded-For": "10.254.123.11"}
    (controls_startup.parent / "displays.json").write_text(json.dumps({
        "10.254.123.10": "test-display", "10.254.123.11": "test-viewer",
    }))
    monkeypatch.setenv("PANEL_CARD_ACTIONS", "1")
    client = TestClient(create_app(), base_url=ORIGIN)
    csp = "content-security-policy"
    assert "frame-src 'none'" in client.get("/", headers=headers).headers[csp]
    monkeypatch.setenv("PANEL_MUSIC_ORIGIN", "https://music.test")
    client = TestClient(create_app(), base_url=ORIGIN)
    assert client.get("/", headers=headers).headers[csp].endswith("frame-src https://music.test")
    viewer = client.get("/", headers=spectator)
    assert viewer.status_code == 200 and viewer.headers[csp].endswith("frame-src 'none'")
    assert "music.test" not in viewer.text


@pytest.mark.parametrize("value", [
    ORIGIN, "http://music.test", "https://music.test/", "https://music.test/start",
    "https://user@music.test", "https://music.test?x=1", "https://music.test; default-src *",
])
def test_music_frame_rejects_untrusted_origins(
    controls_startup: Path, monkeypatch: pytest.MonkeyPatch, value: str,
) -> None:
    monkeypatch.setenv("PANEL_CARD_ACTIONS", "1")
    monkeypatch.setenv("PANEL_MUSIC_ORIGIN", value)
    with pytest.raises(ConfigError, match="PANEL_MUSIC_ORIGIN"):
        create_app()
