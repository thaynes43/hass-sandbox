"""Exercise a built panel through its actual ASGI application, TLS and both sockets."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import secrets
import socket
import subprocess
import tempfile
from pathlib import Path

import uvicorn
from panel_gateway.connected import HOME_GROUPS, VIEW_IDS
from websockets.asyncio.client import connect
from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import ConnectionClosed

from panel.runtime.serve import create_app

LAN_DISPLAY = b"10.254.123.10"
LAN_UNLISTED = b"10.254.123.11"


async def main() -> None:
    lan = os.environ.get("PANEL_ADMISSION") == "lan"
    forwarded = LAN_DISPLAY
    session = secrets.token_urlsafe(32)
    upstream = secrets.token_urlsafe(32)
    commands = []
    subscriptions = []
    frames = []  # Every subscription request the gateway sent, as received, for R3.
    seen = set()
    clients = set()
    outage = False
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
            entries.append(
                {
                    "entity": key,
                    "id": f"row_{i}_{j}",
                    "label": f"Reading {i} group {j}",
                    "group": group,
                    "attributes": ["unit_of_measurement"],
                }
            )
        views[name] = entries
    weather = next(row["entity"] for row in views["home"] if row["group"] == "weather")
    records[views[VIEW_IDS[1]][1]["entity"]]["s"] = "unavailable"

    async def home_assistant(ws: ServerConnection) -> None:
        async def send(value):
            await ws.send(json.dumps(value))

        if outage:
            await ws.close(code=1012)
            return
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
                if kind.startswith("subscribe_"):
                    ids = msg.get("entity_ids")
                    matching = []
                    if kind == "subscribe_entities" and isinstance(ids, list) and ids and all(isinstance(i, str) for i in ids):
                        matching = [
                            v for v, items in views.items()
                            if sorted(x["entity"] for x in items) == sorted(ids)
                        ]
                    result = {"type": "result", "id": mid, "success": len(matching) == 1}
                    await send(result)
                    frames.append({"type": kind, "entity_ids": ids, "accepted": result["success"]})
                    if not result["success"]:
                        continue
                    subscriptions.append(matching[0])
                    seen.add(matching[0])
                    active[(ws, mid)] = ids
                elif kind == "unsubscribe_events":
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
        (root / "displays.json").write_text(json.dumps({identity: "test-display"}))
        async with serve(home_assistant, "127.0.0.1", 0) as ha:
            os.environ.update(
                PANEL_BINDINGS_FILE=str(root / "views.json"),
                PANEL_DISPLAYS_FILE=str(root / "displays.json"),
                PANEL_HA_TOKEN=upstream,
                PANEL_HA_URL=f"ws://127.0.0.1:{ha.sockets[0].getsockname()[1]}/api/websocket",
                PANEL_ORIGIN=origin,
                PANEL_DIST_DIR=str(Path("panel/client/dist").resolve()),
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
            app = create_app()

            async def simulated_ingress(scope, receive, send):
                # Model the trusted proxy at the loopback fixture's ASGI boundary.
                if scope["type"] in ("http", "websocket"):
                    headers = [
                        (name, value)
                        for name, value in scope["headers"]
                        if name != b"x-forwarded-for"
                    ]
                    scope = {**scope, "headers": [*headers, (b"x-forwarded-for", forwarded)]}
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
                        }
                    ),
                    flush=True,
                )
                while (cmd := await asyncio.to_thread(input)) != "finish":
                    if cmd == "unlist":
                        assert lan
                        forwarded = LAN_UNLISTED
                    if cmd in ("disconnect", "unlist"):
                        # Drop the display connection like a gateway restart, keeping the listener up.
                        for connection in tuple(server.server_state.connections):
                            connection.shutdown()
                    if cmd in ("outage", "resume"):
                        outage = cmd == "outage"
                    if cmd == "outage":
                        for ws in list(clients):
                            await ws.close(code=1012)
                    if cmd == "delta":
                        key = weather
                        records[key]["s"] = "73"
                        for (ws, mid), ids in list(active.items()):
                            if not outage and key in ids:
                                await ws.send(
                                    json.dumps(
                                        {
                                            "type": "event",
                                            "id": mid,
                                            "event": {"c": {key: {"+": {"s": "73"}}}},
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
                            }
                        ),
                        flush=True,
                    )
            except EOFError:
                pass
            finally:
                server.should_exit = True
                await task


if __name__ == "__main__":
    asyncio.run(main())
