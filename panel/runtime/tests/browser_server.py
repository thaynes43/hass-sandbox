"""Exercise a built panel through its actual ASGI application, TLS and both sockets."""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import os
import re
import secrets
import socket
import subprocess
import tempfile
import time
from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import uvicorn
from panel_gateway.connected import HOME_GROUPS, VIEW_IDS
from panel_gateway.gateway import Gateway
from PIL import Image
from websockets.asyncio.client import connect
from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import ConnectionClosed

from panel.runtime.serve import create_app
from panel.runtime.tests.week_fixture import (
    PHOTO_FRAME,
    ZONE,
    calendar_events,
    countdown_titles,
    forecast_event,
    install_week,
    lunch_schools,
    notice_attributes,
    schedule_attributes,
    sun_record,
)

LAN_DISPLAY = b"10.254.123.10"
LAN_UNLISTED = b"10.254.123.11"
BOARD_STATUS = "sensor.vestaboard_configuration_status"
BOARD_SHOWN = "sensor.vestaboard_message"
BOARD_IMAGE = "image.test_board"


def mono_ms() -> float:
    """CLOCK_MONOTONIC in ms, the clock Node's process.hrtime reads on Linux (R10)."""
    return time.monotonic_ns() / 1e6


def past_states(path: str, records: dict) -> list:
    """HA's state history of one named entity: a day in which it said what it says now."""
    url = urlsplit(path)
    query = parse_qs(url.query)
    (entity,) = query.pop("filter_entity_id")
    assert query in ({"significant_changes_only": ["0"]}, {"minimal_response": ["1"], "no_attributes": ["1"]})
    since = url.path.removeprefix("/api/history/period/")
    assert 0 < time.time() - datetime.fromisoformat(since).timestamp() < 90_000
    if entity not in records:
        assert entity == BOARD_SHOWN  # read beside Home, never one of a view's own
        return []
    return [[{"state": records[entity]["s"], "last_changed": since, "last_updated": since, "attributes": records[entity]["a"]}]]


def past_means(msg: dict, records: dict) -> dict:
    """HA's five minute means of one sensor on view, level at what it reads now."""
    (entity,) = msg["statistic_ids"]
    assert (msg["period"], msg["types"]) == ("5minute", ["mean"])
    start = datetime.fromisoformat(msg["start_time"]).timestamp()
    return {entity: [
        {"start": (start + place * 300) * 1000, "mean": float(records[entity]["s"])} for place in range(int(time.time() - start) // 300)
    ]}


def board_frame(updated: bool = False) -> str:
    """Synthetic publisher data with glyphs at row boundaries and all eight colors."""
    rows = [[0] * 22 for _ in range(6)]
    rows[0][:11] = (
        [26, 35, 0, 70, 69, 68, 67, 66, 65, 64, 63] if updated
        else [1, 27, 0, 63, 64, 65, 66, 67, 68, 69, 70]
    )
    rows[0][-1], rows[1][0], rows[-1][-1] = (53, 44, 59) if updated else (60, 47, 36)
    return json.dumps(rows)


async def main() -> None:
    lan = os.environ.get("PANEL_ADMISSION") == "lan"
    controls_fixture = os.environ.get("PANEL_TEST_CONTROLS") == "1"
    # A caller's private opt-in must never bleed into the read-only fixtures.
    os.environ.pop("PANEL_CONTROLS_FILE", None)
    video_fixture = os.environ.get("PANEL_CAMERA_VIDEO") == "1"
    forwarded = LAN_DISPLAY
    session = secrets.token_urlsafe(32)
    upstream = ("synthetic-qa-ha-" if video_fixture else "") + secrets.token_urlsafe(32)
    commands = []
    reads = []  # Every device whose history the gateway read, over either way.
    subscriptions = []
    frames = []  # Every subscription request the gateway sent, as received, for R3.
    seen = set()
    clients = set()
    outage = False
    link_down = False  # R10: the display's app link to the gateway is severed.
    refused = 0  # Sockets of the display turned away during the drop.
    asked = 0  # Its /session requests turned away in the same time.
    admitted = []  # Monotonic times of display connections that reached the gateway.
    active = {}
    records = {}
    views = {}
    home_groups = sorted(HOME_GROUPS)
    room_groups = ["lights", "sensors"]
    if lan:
        room_groups.append("lights")  # Distinguish group detail from single-entry detail.
    for i, name in enumerate(VIEW_IDS):
        entries = []
        groups = home_groups if name == "home" else room_groups
        for j, group in enumerate(groups):
            key = f"sensor.zone_{i}_{j}"
            records[key] = {
                "s": str(20 + i),
                "a": {"unit_of_measurement": "°C", "unused": "do not forward"},
            }
            attributes = ["unit_of_measurement"]
            if group == "climate":
                # A display that only looks sees the past of a sensor that says what it measures.
                records[key]["a"] |= {"device_class": "temperature", "state_class": "measurement"}
                attributes.append("device_class")
            entries.append(
                {
                    "entity": key,
                    "id": f"row_{i}_{j}",
                    "label": f"Reading {i} group {j}",
                    "group": group,
                    "attributes": attributes,
                }
            )
        views[name] = entries
    week = os.environ.get("PANEL_TEST_WEEK") == "1"
    board_fixture = os.environ.get("PANEL_TEST_BOARDKEEPER") == "1"
    card_actions = board_fixture or os.environ.get("PANEL_CARD_ACTIONS") == "1"
    art = os.environ.get("PANEL_TEST_ART") == "1"
    camera_fixture = os.environ.get("PANEL_TEST_CAMERAS") == "1"
    camera_sources: dict[str, tuple[str, bytes]] = {}
    camera_attempts = []
    camera_gets: dict[str, int] = {}
    camera_ready = asyncio.Event()
    camera_ready.set()
    video_opened: list[str] = []
    video_closed: list[str] = []
    video_chunks: asyncio.Queue[bytes | None] = asyncio.Queue()
    video_codec = b"avc1.64001F\n"

    class SyntheticVideoReader:
        """Stand in at the HA reader boundary while leaving runtime admission and relay intact."""

        def __init__(self, ha_url, token, *, max_segment_bytes):
            assert ha_url == os.environ["PANEL_HA_URL"] and token == upstream
            assert max_segment_bytes >= 12

        async def stream(self, entity):
            key, _ = camera_sources[f"/api/camera_proxy/{entity}"]
            video_opened.append(key)
            try:
                yield video_codec
                yield b"\x00\x00\x00\x0cftypfake"
                yield b"\x00\x00\x00\x0cmooffake"
                while (chunk := await video_chunks.get()) is not None:
                    yield chunk
            finally:
                video_closed.append(key)

    if camera_fixture:
        assert lan
        home = views["home"]
        home[:] = [item for item in home if item["group"] not in {"cameras", "garage"}]
        for side in ("left", "right"):
            entity = f"cover.test_{side}"
            home.append({"entity": entity, "id": side, "label": f"{side.title()} Garage Door",
                         "group": "garage", "attributes": ["device_class", "current_position"]})
            records[entity] = {"s": "closed", "a": {"device_class": "garage", "current_position": 0}}
        for index in range(1, 10):
            key = f"qa_cam_{index}"
            # Exercise the exact garage projection with synthetic upstream bytes.
            entity = "camera.garage_g5_dome_medium_resolution_channel" if index == 9 else f"camera.browser_fixture_{index}"
            # The wall shows the first one by its short name only.
            label = f"Camera {index}" + (" G5 Dome Medium resolution channel" if index == 1 else "")
            home.append({"entity": entity, "id": key, "label": label, "group": "cameras", "attributes": []})
            records[entity] = {"s": "idle", "a": {"entity_picture": "/local/NeverShowCamera.png"}}
            buffer = io.BytesIO()
            Image.new("RGB", (64 + index, 48), color=(20 * index, 100, 150)).save(buffer, format="PNG")
            camera_sources[f"/api/camera_proxy/{entity}"] = (key, buffer.getvalue())
    images = {}
    if week:
        install_week(views, records)
        home = views["home"]
        home[:] = [item for item in home if item["group"] != "board"]
        home.extend([
            {"entity": BOARD_IMAGE, "id": "board_image", "label": "Board image", "group": "board", "attributes": []},
            {"entity": BOARD_STATUS, "id": "board_status", "label": "Board status", "group": "board", "attributes": []},
        ])
        records[BOARD_IMAGE] = {
            "s": "ok",
            "a": {"entity_picture": "/local/NeverShowBoardImage.png", "current_frame": board_frame(updated=True)},
        }
        records[BOARD_STATUS] = {
            "s": "ok",
            "lu": 1735732800,
            "a": {
                "current_frame": board_frame(), "queue": ["NeverShowBoardQueue"], "library": ["NeverShowBoardLibrary"],
                "current_source": "calendar_clock", "current_ttl_expires": "2025-01-01T12:05:00+00:00",
                "sleeping": True, "sleep_end": "07:30:00",
                "queue_sequence": [
                    {"seq": 1, "source": "art_from_library", "zone": "fallback", "est_display_in_s": 300,
                     "source_label": "NeverShowBoardSource"},
                    {"seq": 2, "source": "user", "zone": "pending", "est_display_in_s": 900},
                ],
                "automations": [
                    {"id": "weather_schedule", "name": "NeverShowBoardAuto", "enabled": True,
                     "config": {"template": "NeverShowBoardTemplate"}, "next_fire_time": 1735736400},
                    {"id": "message_generated_by_ai", "enabled": False, "next_fire_time": 1735733000},
                ],
            },
        }

    board = None
    board_folder = tempfile.TemporaryDirectory()
    if board_fixture:
        assert week and controls_fixture
        from panel.runtime.tests.board_fixture import BoardFixture

        board = BoardFixture(Path(board_folder.name))
        records[BOARD_STATUS]["a"] |= board.published
        os.environ.update(board.env)
    if art:
        assert week
        # Only this browser session has a curated room. Use the published
        # identifiers to exercise the real projection with local test values.
        views["rooms/kitchen-dining"] = []
        for entity, group, key, value in (
            ("cover.kitchen_shade", "covers", "a_shade", "closed"),
            ("light.downstairs_kitchen_lights", "lights", "z_light", "off"),
            ("sensor.ecobee_dining_room_sensor_temperature", "sensors", "meter", "20"),
        ):
            views["rooms/kitchen-dining"].append({
                "entity": entity, "id": key, "label": "Meter", "group": group, "attributes": [],
            })
            records[entity] = {"s": value, "a": {}}
        popup = (Path(__file__).resolve().parents[3] /
                 "home-assistant/cards/wall-display/dock-bar/front-yard-popup.yaml").read_text()
        uploads = re.findall(r"image_upload/([a-f0-9]{32})", popup)
        assert len(uploads) == 2
        for key, size in zip(uploads, [(960, 540), (900, 600)], strict=True):
            images[f"/api/image/serve/{key}/original"] = ("PNG", size)
        yard = views["rooms/front-yard"] = []
        lights = dict.fromkeys(re.findall(r"entity: (light[.][a-z_0-9]+)", popup))
        assert len(lights) == 19
        for i, light in enumerate(lights, 1):
            yard.append({"entity": light, "label": f"Path {i}", "id": f"yard_{i}", "group": "lights", "attributes": []})
            records[light] = {"s": "on" if i == 5 else "unavailable" if i == 1 else "off", "a": {}}
        paths = records["sensor.media_dashboard_status"]["a"]["categories"]
        for n, items in enumerate(paths.values(), 1):
            poster = f"/local/media-dashboard/posters/tmdb-{n}.jpg?t=10"
            items[0]["poster"] = poster
            images[poster] = ("PNG" if n == 2 else "JPEG", (240, 360))
        notice = "/local/dashboard-notify/test_notice.png?v=1"
        records["sensor.test_notices"]["a"]["notifications"][0]["image_url"] = notice
        trip = "/local/countdown/images/11111111-2222-4333-8444-555555555555.png"
        records["sensor.test_countdown"]["a"]["active_countdown"].update(image_url=trip, image_version=1)
        images[notice] = images[trip + "?v=1"] = ("PNG", (480, 300))
        # A speaker in a room, with the cover as HA names it. Only the gateway may see the token.
        cover = "/api/media_player_proxy/media_player.living_room"
        views["rooms/living-room"] = [{"entity": "media_player.living_room", "id": "jukebox", "label": "Jukebox",
                                       "group": "media", "attributes": ["media_title", "media_artist"]}]
        records["media_player.living_room"] = {"s": "playing", "a": {
            "media_title": "Paper Sails", "media_artist": "Test Artist",
            "entity_picture": cover + "?token=NeverShowCoverToken&cache=0123456789abcdef"}}
        images[cover + "?cache=0123456789abcdef"] = ("PNG", (300, 300))

    controls = None
    if controls_fixture:
        assert lan and not (art or video_fixture)
        from panel.runtime.tests.controls_fixture import (
            AGENTS,
            CHIME_TRACKER,
            SPECTATOR,
            WALL,
            ControlsFixture,
        )

        controls = ControlsFixture(views, records, card_actions)

    async def upstream_http(connection, request):
        if request.path == "/api/websocket":
            return None
        if request.path.startswith("/api/camera_proxy/"):
            assert camera_fixture and request.path in camera_sources
            assert request.headers.get("Authorization") == f"Bearer {upstream}"
            key, source = camera_sources[request.path]
            camera_attempts.append({"key": key, "at": mono_ms()})
            await camera_ready.wait()
            response = connection.respond(200, "")
            response.body = source
            del response.headers["Content-Type"]
            del response.headers["Content-Length"]
            response.headers["Content-Type"] = "image/png"
            response.headers["Content-Length"] = str(len(source))
            return response
        if week and (request.path in images or request.path in {
            f"/local/photo-frame/live/{album}/photo_000{number}.jpg" for album in (5, 6) for number in (1, 2)
        }):
            # Exercise the real reader and thumbnailer, with distinct shapes to prove rotation.
            assert ("Authorization" in request.headers) == request.path.startswith("/api/media_player_proxy/")
            buffer = io.BytesIO()
            size = (720, 960) if request.path.endswith("1.jpg") else (960, 720)
            fmt, size = images.get(request.path, ("JPEG", size))
            Image.new("RGB", size, color="#314f67").save(buffer, format=fmt)
            response = connection.respond(200, "")
            response.body = buffer.getvalue()
            del response.headers["Content-Type"]
            del response.headers["Content-Length"]
            # HA serves the filename's type even if the poster cache holds PNG bytes.
            response.headers["Content-Type"] = "image/jpeg" if ".jpg" in request.path else "image/png"
            response.headers["Content-Length"] = str(len(response.body))
            return response
        if request.path.startswith("/local/photo-frame/live/"):
            return connection.respond(404, "")  # a neighbor photo this house does not have
        assert request.headers.get("Authorization") == f"Bearer {upstream}"
        if request.path.startswith("/api/history/period/"):
            found = past_states(request.path, records)
            reads.append("states")
        else:
            assert week
            found = calendar_events(request.path)
        response = connection.respond(200, json.dumps(found))
        del response.headers["Content-Type"]
        response.headers["Content-Type"] = "application/json"
        return response

    weather = next(row["entity"] for row in views["home"] if row["group"] == "weather")
    records[views[VIEW_IDS[1]][1]["entity"]]["s"] = "unavailable"

    async def home_assistant(ws: ServerConnection) -> None:
        async def send(value):
            await ws.send(json.dumps(value))

        if outage:
            await ws.close(code=1012)
            return
        extras = {}  # Home's weather extras on this socket: subscription id to kind, each kind once at a time.
        clients.add(ws)
        try:
            await send({"type": "auth_required"})
            if json.loads(await ws.recv()) != {
                "type": "auth",
                "access_token": upstream,
            }:
                raise RuntimeError("wrong test identity")
            await send({"type": "auth_ok"})
            async for frame in ws:
                msg = json.loads(frame)
                kind = msg["type"]
                mid = msg["id"]
                if kind == "ping":
                    await send({"type": "pong", "id": mid})
                    continue
                if controls is not None and kind == "call_service":
                    commands.append(kind)
                    await controls.acknowledge(ws, msg)
                    continue
                if week and kind == "weather/subscribe_forecast":
                    wanted = msg["forecast_type"]
                    assert msg["entity_id"] == weather and wanted in ("daily", "hourly")
                    assert wanted not in extras.values()
                    extras[mid] = wanted
                    await send({"type": "result", "id": mid, "success": True})
                    await send({"type": "event", "id": mid, "event": forecast_event(wanted)})
                    continue
                if week and kind == "subscribe_entities" and msg.get("entity_ids") == ["sun.sun"]:
                    # Read beside Home, never inside a view's own subscription, which stays exact below.
                    assert "sun" not in extras.values()
                    extras[mid] = "sun"
                    await send({"type": "result", "id": mid, "success": True})
                    await send({"type": "event", "id": mid, "event": {"a": {"sun.sun": sun_record()}}})
                    continue
                if kind == "recorder/statistics_during_period":
                    await send({"type": "result", "id": mid, "success": True, "result": past_means(msg, records)})
                    reads.append("means")
                    continue
                if controls is not None and week and kind == "subscribe_entities" and CHIME_TRACKER in (msg.get("entity_ids") or ()):
                    # Beside every view, with the locks' own helpers. A new address goes out like any change.
                    ids = active[(ws, mid)] = msg["entity_ids"]
                    await send({"type": "result", "id": mid, "success": True})
                    await send({"type": "event", "id": mid, "event": {"a": {e: records[e] for e in ids if e in records}}})
                    continue
                if kind.startswith("subscribe_"):
                    ids = msg.get("entity_ids")
                    matching = []
                    if kind == "subscribe_entities" and isinstance(ids, list) and ids and all(isinstance(i, str) for i in ids):
                        matching = [
                            v for v, items in views.items()
                            if sorted(x["entity"] for x in items) == sorted(ids)
                        ]
                        if controls is not None:
                            matching = controls.match_scope(ids, views)
                    result = {"type": "result", "id": mid, "success": len(matching) == 1}
                    await send(result)
                    frames.append({"type": kind, "entity_ids": ids, "accepted": result["success"]})
                    if not result["success"]:
                        continue
                    subscriptions.append(matching[0])
                    seen.add(matching[0])
                    active[(ws, mid)] = ids
                elif kind == "unsubscribe_events":
                    if extras.pop(msg["subscription"], None) is None:
                        del active[(ws, msg["subscription"])]
                    await send({"type": "result", "id": mid, "success": True})
                else:
                    commands.append(kind)
                    raise AssertionError("unexpected upstream message")
                if kind == "subscribe_entities":
                    await send(
                        {
                            "type": "event",
                            "id": mid,
                            "event": {"a": {e: records[e] for e in ids}},
                        }
                    )
        except ConnectionClosed:
            pass
        finally:
            clients.discard(ws)
            for k in list(active):
                if k[0] == ws:
                    del active[k]

    with tempfile.TemporaryDirectory() as d, socket.socket() as sock:
        root = Path(d)
        keyfile = root / "key.pem"
        certfile = root / "cert.pem"
        await asyncio.to_thread(
            subprocess.run,
            [
                "openssl",
                "req",
                "-x509",
                "-newkey",
                "ec",
                "-pkeyopt",
                "ec_paramgen_curve:prime256v1",
                "-nodes",
                "-days",
                "1",
                "-subj",
                "/CN=localhost",
                "-keyout",
                str(keyfile),
                "-out",
                str(certfile),
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
        )
        sock.bind(("127.0.0.1", 0))
        origin = f"https://127.0.0.1:{sock.getsockname()[1]}"
        (root / "views.json").write_text(json.dumps({"version": 1, "views": views}))
        identity = LAN_DISPLAY.decode() if lan else hashlib.sha256(session.encode()).hexdigest()
        displays = {identity: "test-display"}
        if controls is not None:
            displays[SPECTATOR] = "spectator-display"
            (root / "controls.json").write_text(json.dumps(controls.config))
            os.environ["PANEL_CONTROLS_FILE"] = str(root / "controls.json")
            if week:
                os.environ["PANEL_CHIME_TRACKER"] = CHIME_TRACKER
                records[CHIME_TRACKER] = {"s": "home", "a": {"ip": "10.254.123.99"}}
        (root / "displays.json").write_text(json.dumps(displays))
        async with serve(home_assistant, "127.0.0.1", 0, process_request=upstream_http) as ha:
            os.environ.update(
                PANEL_BINDINGS_FILE=str(root / "views.json"),
                PANEL_DISPLAYS_FILE=str(root / "displays.json"),
                PANEL_HA_TOKEN=upstream,
                PANEL_HA_URL=f"ws://127.0.0.1:{ha.sockets[0].getsockname()[1]}/api/websocket",
                PANEL_ORIGIN=origin,
                PANEL_DIST_DIR=str(Path(os.environ.get(
                    "PANEL_TEST_DIST_DIR", "panel/client/dist-controls" if controls is not None else "panel/client/dist",
                )).resolve()),
            )
            # Run the negative controls before the gateway connects, using the
            # same authenticated loopback endpoint and subscription handler.
            probes = []
            async with asyncio.timeout(5), connect(os.environ["PANEL_HA_URL"]) as probe:
                assert json.loads(await probe.recv())["type"] == "auth_required"
                await probe.send(json.dumps({"type": "auth", "access_token": upstream}))
                assert json.loads(await probe.recv())["type"] == "auth_ok"
                for mid, fields in enumerate(({}, {"entity_ids": []}), start=1):
                    request = {"type": "subscribe_entities", "id": mid, **fields}
                    await probe.send(json.dumps(request))
                    probes.append({"request": request, "result": json.loads(await probe.recv())})
            assert len(frames) == len(probes)
            frames.clear()  # Only the two probes have run so far.
            if controls is not None:
                # The browser answers the card route itself, so only the names of what may act are set.
                build = Gateway.__init__

                def named(self, *args, **kwargs) -> None:
                    build(self, *args, **kwargs)
                    self.card_names = ("timer",)
                    if board is not None:
                        self.keeper.wall = board.wall

                patcher = patch.object(Gateway, "__init__", named)
                patcher.start()
            if video_fixture:
                assert camera_fixture
                with patch("panel_gateway.camera_video.CameraVideoReader", SyntheticVideoReader):
                    app = create_app()
            else:
                app = create_app()
            if controls is not None:
                patcher.stop()

            async def simulated_ingress(scope, receive, send):
                nonlocal asked, refused
                # During an R10 drop, refuse the display at the ingress so the link
                # stays down for the whole window, and count its own retries.
                if link_down and scope["type"] == "websocket":
                    if scope["path"] == "/ws":
                        refused += 1
                    await receive()
                    await send({"type": "websocket.close", "code": 1013})
                    return
                if link_down and scope["type"] == "http":
                    if scope["path"] == "/session":
                        asked += 1
                    await send({"type": "http.response.start", "status": 503, "headers": [(b"content-length", b"0")]})
                    await send({"type": "http.response.body", "body": b""})
                    return
                if scope["type"] == "websocket":
                    admitted.append(mono_ms())
                if (
                    camera_fixture and scope["type"] == "http" and scope["method"] == "GET"
                    and scope["path"].startswith("/media/cameras/")
                ):
                    key = scope["path"].removeprefix("/media/cameras/")
                    camera_gets[key] = camera_gets.get(key, 0) + 1
                # Model the trusted proxy at the loopback fixture's ASGI boundary.
                if scope["type"] in ("http", "websocket"):
                    address = forwarded
                    if controls is not None:
                        # Two synthetic browser contexts stand in for the ingress's
                        # two LAN peers. This selector never reaches the real app.
                        address = AGENTS.get(dict(scope["headers"]).get(b"user-agent"), forwarded)
                    headers = [
                        (name, value)
                        for name, value in scope["headers"]
                        if name != b"x-forwarded-for"
                    ]
                    scope = {**scope, "headers": [*headers, (b"x-forwarded-for", address)]}
                await app(scope, receive, send)

            config = uvicorn.Config(
                simulated_ingress if lan else app,
                log_level="error",
                access_log=False,
                proxy_headers=False,
                ws="websockets-sansio",
                ws_max_size=4096,
                ssl_certfile=str(certfile),
                ssl_keyfile=str(keyfile),
            )
            server = uvicorn.Server(config)
            task = asyncio.create_task(server.serve(sockets=[sock]))
            try:
                async with asyncio.timeout(8):
                    while not server.started:
                        if task.done():
                            await task
                        await asyncio.sleep(0.05)
                print(
                    json.dumps(
                        {
                            "origin": origin,
                            "activation": session if not lan else None,
                            "groups": home_groups,
                            "slugs": [s.split("/")[1] for s in VIEW_IDS[1:]],
                            **({"controls": controls.description} if controls is not None else {}),
                        }
                    ),
                    flush=True,
                )
                while (line := await asyncio.to_thread(input)) != "finish":
                    cmd, *args = line.split() or [""]
                    reply = {}
                    if cmd == "controls":
                        assert controls is not None
                        reply.update(await controls.command(args, active))
                    if cmd == "keeper":
                        assert board is not None
                        reply.update(board.command(args))
                    if cmd == "camera":
                        assert camera_fixture and args[0] in ("stats", "pause", "resume")
                        if args[0] == "pause":
                            camera_ready.clear()
                        elif args[0] == "resume":
                            camera_ready.set()
                        reply.update(cameraAttempts=camera_attempts, cameraGets=camera_gets)
                    if cmd == "video":
                        assert video_fixture and args[0] in ("stats", "supported", "sound", "unsupported", "sample", "end")
                        if args[0] == "supported":
                            video_codec = b"avc1.64001F\n"
                        elif args[0] == "sound":
                            video_codec = b"avc1.64001F,mp4a.40.2\n"
                        elif args[0] == "unsupported":
                            video_codec = b"avc1.ffffff\n"
                        elif args[0] == "sample":
                            video_chunks.put_nowait(b"\x00\x00\x00\x0cmoofmore")
                        elif args[0] == "end":
                            video_chunks.put_nowait(None)
                        reply.update(videoOpened=video_opened, videoClosed=video_closed)
                    if cmd == "restart":
                        # R10: Home Assistant restarts with code 1012, refuses for one
                        # second and serves a changed reading. servingAt is taken when
                        # it accepts again, before the gateway can reconnect.
                        fault_at = mono_ms()
                        before = records[weather]["s"]
                        outage = True
                        for ws in list(clients):
                            await ws.close(code=1012)
                        records[weather]["s"] = args[0]
                        await asyncio.sleep(1)
                        outage = False
                        serving = {"faultAt": fault_at, "servingAt": mono_ms(), "before": before, "after": args[0]}
                        print(json.dumps(serving), flush=True)
                        continue
                    if cmd == "drop":
                        # R10: sever the display's app link and keep refusing it.
                        assert lan and not link_down
                        down_at = mono_ms()
                        link_down = True
                        asked = refused = 0
                        for connection in tuple(server.server_state.connections):
                            connection.shutdown()
                        print(json.dumps({"downAt": down_at, "before": records[weather]["s"]}), flush=True)
                        continue
                    if cmd == "restore":
                        assert link_down
                        up_at = mono_ms()
                        link_down = False
                        during = sum(down_at <= t <= up_at for t in admitted)
                        print(json.dumps({"upAt": up_at, "refused": refused, "asked": asked, "admitted": during}), flush=True)
                        continue
                    if cmd == "burst":
                        # R9: send unique, increasing readings for the Home weather
                        # entity on an absolute schedule through the real upstream.
                        changes, rate, base = (int(a) for a in args)
                        assert not outage and changes > 0 and 0 < rate <= 100
                        start_at = mono_ms()
                        sent_at = []
                        deliveries = 0
                        for n in range(changes):
                            await asyncio.sleep(max(0.0, (start_at + n * 1000 / rate - mono_ms()) / 1000))
                            value = str(base + n)
                            records[weather]["s"] = value
                            event = {"c": {weather: {"+": {"s": value}}}}
                            reached = 0
                            for (ws, mid), ids in list(active.items()):
                                if weather in ids:
                                    await ws.send(json.dumps({"type": "event", "id": mid, "event": event}))
                                    reached += 1
                            deliveries += reached > 0  # Changes that reached the gateway's subscription.
                            sent_at.append(mono_ms())
                        burst = {
                            "startAt": start_at,
                            "sentAt": sent_at,
                            "firstSentAt": sent_at[0],
                            "lastSentAt": sent_at[-1],
                            "endAt": mono_ms(),
                            "sent": len(sent_at),
                            "deliveries": deliveries,
                        }
                        print(json.dumps(burst), flush=True)
                        continue
                    if cmd == "unlist":
                        assert lan
                        forwarded = LAN_UNLISTED
                    if cmd == "demote":
                        # The control display comes back at an address that may only look.
                        AGENTS.update(dict.fromkeys(AGENTS, SPECTATOR.encode()))
                    if cmd in ("disconnect", "unlist", "demote"):
                        # Drop the display connection like a gateway restart, keeping the listener up.
                        for connection in tuple(server.server_state.connections):
                            connection.shutdown()
                    if cmd in ("outage", "resume"):
                        outage = cmd == "outage"
                    if cmd == "outage":
                        for ws in list(clients):
                            await ws.close(code=1012)
                    if cmd in ("delta", "week", "board", "camera-state"):
                        change = None
                        removed = None
                        if cmd == "camera-state":
                            assert camera_fixture and args[1] in ("idle", "unavailable")
                            key = next(
                                item["entity"] for item in views["home"]
                                if item["group"] == "cameras" and item["id"] == args[0]
                            )
                            value = args[1]
                        elif cmd == "board":
                            assert week
                            key = BOARD_STATUS
                            record = records[key]
                            if args[0] == "lost":
                                value = "unavailable"
                            elif args[0] == "image":
                                # Home Assistant reports when an image last changed as its state.
                                key = BOARD_IMAGE
                                value = "2025-01-01T11:58:42.123456+00:00"
                            elif args[0] in ("flaps", "blind"):
                                # What Home Assistant reads back from the board, or that it cannot.
                                key = BOARD_SHOWN
                                records.setdefault(key, {"a": {}})
                                value = "\n".join(["FLAPS".ljust(22), *[" " * 22] * 5]) if args[0] == "flaps" else "unavailable"
                            elif args[0] in ("trying", "asleep", "written"):
                                # Whether the board has the frame. The controller says so after each try.
                                change = {"a": {"current_frame_write": args[0]}}
                                record["a"].update(change["a"])
                            else:
                                attr = {
                                    "update": board_frame(updated=True),
                                    "idle": None,
                                    "malformed": "[[",
                                }[args[0]]
                                fields = {"current_frame": attr}
                                if args[0] == "update":
                                    fields.update(current_source="user", sleeping=False, queue_sequence=[])
                                elif args[0] == "idle":
                                    fields.update(current_source=None, current_ttl_expires=None, queue_sequence=[])
                                record["a"].update(fields)
                                change = {"a": fields}
                        elif cmd == "week" and args[0].startswith("door_"):
                            assert week
                            key = "cover.test_left"
                            record = records[key]
                            if args[0] == "door_position":
                                record["a"]["current_position"] = 87
                                change = {"lu": 1735835700, "a": {"current_position": 87}}
                            elif args[0] == "door_open":
                                change = {"s": "open", "lc": 1735836600}
                                record.update(change)
                            else:
                                value = {"door_closed": "closed", "door_lost": "unavailable"}[args[0]]
                                record.pop("lc", None)
                        elif cmd == "week" and args[0] == "art_revision":
                            assert week and art
                            key = "sensor.test_countdown"
                            attrs = records[key]["a"]
                            countdown = attrs["active_countdown"]
                            countdown["image_version"] = 2
                            images[countdown["image_url"] + "?v=2"] = ("PNG", (480, 300))
                            change = {"a": {"active_countdown": countdown, "countdowns": attrs["countdowns"]}}
                        elif cmd == "week" and args[0] in ("chime_here", "chime_away"):
                            key = CHIME_TRACKER
                            update = {"ip": WALL if args[0] == "chime_here" else "10.254.123.99"}
                            records[key]["a"].update(update)
                            change = {"a": update}
                        elif cmd == "week" and args[0] == "birthday":
                            key = "sensor.test_countdown"
                            record = records[key]
                            record["s"] = "NOW"
                            record["a"]["active_countdown"] = record["a"]["countdowns"][2]
                            change = {"s": "NOW", "a": {"active_countdown": record["a"]["active_countdown"]}}
                        elif cmd == "week" and args[0] == "countdowns":
                            key = "sensor.test_countdown"
                            update = countdown_titles()
                            records[key]["a"] = update
                            change = {"a": update}
                        elif cmd == "week" and args[0] == "lunch_long":
                            key = "sensor.test_menu"
                            update = {"schools": lunch_schools(datetime.now(ZONE).date(), long=True)}
                            records[key]["a"].update(update)
                            change = {"a": update}
                        elif cmd == "week" and args[0] == "schedule_current":
                            assert week
                            key = "sensor.test_classes"
                            update = schedule_attributes(datetime.now(ZONE).date())
                            records[key]["a"] = update
                            change = {"a": update}
                            reply["scheduleDates"] = list(update["days"])
                        elif cmd == "week" and args[0] in ("repair_due", "repair_off"):
                            # The printer, or the checkers that are named. One that is not there yet is a second printer.
                            assert week
                            key = "sensor.health_check_status"
                            checkers = records[key]["a"]["checkers"]
                            due = datetime.now(ZONE) + timedelta(seconds=130)
                            update = {"status": "pending", "auto_repair_deadline": due.strftime("%Y-%m-%dT%H:%M:%S")}
                            if args[0] == "repair_off":
                                update = {"status": "idle", "auto_repair_deadline": None}
                            for name in args[1:] or ["printer"]:
                                checkers.setdefault(name, deepcopy(checkers["printer"]))["repair_state"].update(update)
                            change = {"a": {"checkers": checkers}}
                        elif cmd == "week" and args[0] in ("ring", "silence", "unnamed") and args[1:]:
                            # One of the three timers. Without a slot it is the third (below).
                            key = f"input_boolean.kitchen_timer_{args[1]}_ringing"
                            value = "on" if args[0] == "ring" else "off"
                            if args[0] == "unnamed":
                                key, value = f"input_text.kitchen_timer_{args[1]}_name", ""
                        elif cmd == "week" and args[0] in ("catalog_empty", "catalog_removed"):
                            key = "sensor.media_dashboard_status"
                            if args[0] == "catalog_empty":
                                records[key]["a"]["categories"] = {"coming_soon": []}
                                change = {"a": {"categories": {"coming_soon": []}}}
                            else:
                                removed = "categories"
                                records[key]["a"].pop(removed, None)
                                change = {}
                        elif cmd == "week" and args[0] == "new_album":
                            assert week
                            key = PHOTO_FRAME
                            attrs = {"displaying_filter_name": "Sea & Sky", "image_url": "/local/photo-frame/live/6/photo_0001.jpg"}
                            records[key]["a"].update(attrs)
                            change = {"a": attrs}
                        elif cmd == "week" and args[0] in ("portrait", "landscape", "no_photo"):
                            assert week
                            key = PHOTO_FRAME
                            name = {"portrait": "photo_0001.jpg", "landscape": "photo_0002.jpg", "no_photo": "invalid.png"}[args[0]]
                            path = "/local/photo-frame/live/5/" + name
                            records[key]["a"]["image_url"] = path
                            change = {"a": {"image_url": path}}
                        elif cmd == "week" and args[0] in ("photo_rename", "photo_invalid", "photo_clear"):
                            assert week
                            key = PHOTO_FRAME
                            attrs = records[key]["a"]
                            name = "displaying_filter_name"
                            if args[0] == "photo_clear":
                                removed = name
                                del attrs[name]
                                change = {}
                            else:
                                value = "Road (B&W)" if args[0] == "photo_rename" else {"name": "NeverShowMalformedFilter"}
                                attrs[name] = value
                                change = {"a": {name: value}}
                        elif cmd == "week" and args[0] in ("no_current", "no_high", "restore_targets"):
                            key = "climate.test_range"
                            if args[0] == "restore_targets":
                                update = {"current_temperature": 68.5, "target_temp_high": 78.5}
                                records[key]["a"].update(update)
                                change = {"a": update}
                            else:
                                removed = "current_temperature" if args[0] == "no_current" else "target_temp_high"
                                records[key]["a"].pop(removed)
                                change = {}
                        elif cmd == "week" and args[0] == "catalog_art_20":
                            assert week and art
                            key = "sensor.media_dashboard_status"
                            rows = dict(records[key]["a"]["categories"])
                            rows["in_theaters"] = []
                            for n in range(1, 21):
                                poster = f"/local/media-dashboard/posters/tmdb-{1000 + n}.jpg?t={n}"
                                images[poster] = ("JPEG", (240, 360))
                                rows["in_theaters"].append({
                                    "title": f"Art feature number {n}", "year": 2000 + n, "poster": poster,
                                })
                            records[key]["a"]["categories"] = rows
                            change = {"a": {"categories": rows}}
                        elif cmd == "week" and args[0] == "catalog_full":
                            key = "sensor.media_dashboard_status"
                            rows = {
                                category: [{"title": f"Test feature number {n}", "year": 2000 + n} for n in range(1, 23)]
                                for category in ("in_theaters", "plex_movies", "plex_shows", "coming_soon")
                            }
                            records[key]["a"]["categories"] = rows
                            change = {"a": {"categories": rows}}
                        elif cmd == "week" and args[0] == "next_track":
                            key = "media_player.test_speaker"
                            update = {"media_title": "Silver Clouds", "volume_level": 0}
                            records[key]["a"].update(update)
                            change = {"a": update}
                        elif cmd == "week" and args[0] == "catalog":
                            key = "sensor.media_dashboard_status"
                            rows = {"in_theaters": [{"title": "Evening Tide"}]}
                            records[key]["a"]["categories"] = rows
                            records[key]["s"] = "partial"
                            change = {"s": "partial", "a": {"categories": rows}}
                        elif cmd == "week" and args[0] in ("notice_rotate_paused", "notice_remove", "notice_restore", "notice_new", "notice_drop"):
                            key = "sensor.test_notices"
                            attrs = records[key]["a"]
                            if args[0] == "notice_rotate_paused":
                                update = {"active_index": 3, "paused": True}
                            elif args[0] == "notice_remove":
                                items = attrs["notifications"]
                                # Remove Pool reopening. Delivery expected stays active at its new raw index.
                                update = {"active_index": 2, "notifications": items[:2] + items[3:]}
                            elif args[0] == "notice_new":
                                new = {"text": "Side gate open", "image_url": "/local/dashboard-notify/test_notice.png?v=2"}
                                update = {"active_index": 0, "notifications": [new, *attrs["notifications"]]}
                            elif args[0] == "notice_drop":
                                update = {"active_index": 0, "notifications": attrs["notifications"][1:]}
                            else:
                                update = notice_attributes()
                            attrs.update(update)
                            change = {"a": update}
                        elif cmd == "week" and args[0] in ("rotate", "remove", "return"):
                            key = "sensor.test_notices"
                            if args[0] == "rotate":
                                update = {"active_index": 3}
                            else:
                                items = records[key]["a"]["notifications"]
                                items[2]["hidden"] = args[0] == "remove"
                                update = {"notifications": items}
                            records[key]["a"].update(update)
                            change = {"a": update}
                        elif cmd == "week":
                            assert week
                            key, value = {
                                "ok": ("sensor.test_menu", "ok"),
                                "hide": ("input_text.test_selection", "[]"),
                                "summer": ("binary_sensor.test_season", "off"),
                                "film_back": ("sensor.media_dashboard_status", "ok"),
                                "film_error": ("sensor.media_dashboard_status", "error"),
                                "player_pause": ("media_player.test_speaker", "paused"),
                                "player_idle": ("media_player.test_speaker", "idle"),
                                "player_unknown": ("media_player.test_speaker", "unknown"),
                                "player_lost": ("media_player.test_speaker", "unavailable"),
                                "countdown_idle": ("sensor.test_countdown", "idle"),
                                "photo_pause": (PHOTO_FRAME, "paused"),
                                "lock_lost": ("lock.test_lock_3", "unavailable"),
                                "lock_back": ("lock.test_lock_3", "locked"),
                                "zone_unknown": ("climate.test_zone_1", "unknown"),
                                "zone_back": ("climate.test_zone_1", "heat"),
                                "zone_lost": ("climate.test_zone_1", "unavailable"),
                                "range_lost": ("climate.test_range", "unavailable"),
                                "range_back": ("climate.test_range", "heat_cool"),
                                "pause": ("timer.kitchen_timer_1", "paused"),
                                "run": ("timer.kitchen_timer_2", "active"),
                                "ring": ("input_boolean.kitchen_timer_3_ringing", "on"),
                                "silence": ("input_boolean.kitchen_timer_3_ringing", "off"),
                                "clear": ("sensor.test_notices", "unavailable"),
                                "lost": ("input_datetime.test_beat", "unavailable"),
                                "beat": ("input_datetime.test_beat", f"{datetime.now(ZONE):%Y-%m-%d %H:%M:%S}"),
                            }[args[0]]
                        else:
                            key = weather
                            value = args[0] if args else "73"
                        if change is None:
                            records[key]["s"] = value
                            change = {"s": value}
                        delta = {"-": {"a": [removed]}} if removed else {"+": change}
                        for (ws, mid), ids in list(active.items()):
                            if not outage and key in ids:
                                await ws.send(
                                    json.dumps(
                                        {
                                            "type": "event",
                                            "id": mid,
                                            "event": {"c": {key: delta}},
                                        }
                                    )
                                )
                    if cmd == "scope":
                        evidence = {
                            "evidence": "gateway-upstream-frames",
                            "landing": "home",
                            "probes": probes,
                            "active": list(active.values()),
                            "views": {v: [x["entity"] for x in items] for v, items in views.items()},
                            "frames": frames,
                        }
                        print(json.dumps(evidence), flush=True)
                        continue
                    print(
                        json.dumps(
                            {
                                "views": len(seen),
                                "scopes": len(active),
                                "subscriptions": len(subscriptions),
                                "commands": len(commands),
                                "reads": len(reads),
                                **reply,
                            }
                        ),
                        flush=True,
                    )
            except EOFError:
                pass
            finally:
                camera_ready.set()
                try:
                    # Playwright closes its contexts before sending finish. SansIO can
                    # still have a peer-closed socket registered until connection_lost.
                    # Let it drain so Uvicorn shutdown doesn't send a second close.
                    ws_protocol = config.ws_protocol_class if server.started else None
                    async with asyncio.timeout(3):
                        while ws_protocol and any(
                            isinstance(conn, ws_protocol) for conn in server.server_state.connections
                        ):
                            await asyncio.sleep(0.01)
                finally:
                    server.should_exit = True
                    await task


if __name__ == "__main__":
    asyncio.run(main())
