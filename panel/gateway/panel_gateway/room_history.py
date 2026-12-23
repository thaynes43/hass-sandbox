"""Recent readings of one room sensor, for the display that has that room open.

``GET /assets/room-history/{key}/{hours}`` answers ``{start, step, values}``: the start time in
epoch seconds, seconds per point, and one number or null per point. ``hours`` is 3 (36 points)
or 24 (72 points). Any admitted display may ask, a viewer too, because it only reads.

A key names one sensor already bound to one room. The caller's own live session must show
that room at the epoch it sends, with current readings. No entity ID, time or range comes from
the browser. The answer is made of Home Assistant's own five minute means for that entity
(``recorder/statistics_during_period``), which any signed-in user may read: no new grant or
token scope. At most 289 short rows come back, never the raw history, so an answer cannot
outgrow the connection's message limit. One answer per sensor and range is kept for two minutes
and shared, callers that ask together share one read, and new reads are rate limited.
"""

from __future__ import annotations

import asyncio
import math
import time
from collections.abc import Callable
from typing import Any

from fastapi import FastAPI
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from panel_gateway.camera_http import (
    CameraRefused,
    _deny,
    _Endpoint,
    _named_epoch,
    _same_origin,
    _session_for,
)
from panel_gateway.connected import ConnectedFeature
from panel_gateway.gateway import Gateway, TokenBucket
from panel_gateway.upstream import UpstreamError

PATH = "/assets/room-history/{key}/{hours}"
ROW = 300  # seconds in one of HA's short-term statistics rows
RANGES = {"3": (36, 1), "24": (72, 4)}  # points, and rows in each point
KEEP = 120.0
_HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}

Answer = dict[str, Any]


def summarize(rows: object, start: int, points: int, size: int) -> Answer:
    """Mean of each point's rows. A point with no reading is null, never zero or the last value."""
    found: list[list[float]] = [[] for _ in range(points)]
    for row in rows if isinstance(rows, list) else []:
        at: Any = row.get("start") if isinstance(row, dict) else None
        mean: Any = row.get("mean") if isinstance(row, dict) else None
        if type(at) not in (int, float) or type(mean) not in (int, float) or not math.isfinite(at) or not math.isfinite(mean):
            continue
        place = int((at / 1000 - start) // (ROW * size))
        if 0 <= place < points:
            found[place].append(mean)
    return {
        "start": start, "step": ROW * size,
        "values": [round(sum(means) / len(means), 2) if means else None for means in found],
    }


def mount_room_history(app: FastAPI, gateway: Gateway, *, now: Callable[[], float] = time.time) -> None:
    """Add the route for the sensors each room binds. Call before starting the gateway."""
    policy = gateway.config.policy
    sensors: dict[str, tuple[str, str]] = {}
    for view_id, view in policy.views.items():
        for key in view.features if view_id != "home" else ():
            feature = policy.features[key]
            if isinstance(feature, ConnectedFeature) and feature.kind == "sensor":
                sensors[key] = (view_id, feature.entity)
    upstream = gateway.upstream
    reads = TokenBucket(gateway.clock, 24, 2)
    kept: dict[tuple[str, str], tuple[int, float, Answer]] = {}
    running: dict[tuple[str, str], asyncio.Task[Answer]] = {}

    async def read(entity: str, hours: str, generation: int) -> Answer:
        points, size = RANGES[hours]
        # End on the last whole row, so the points do not move between two reads.
        start = (int(now()) // ROW - points * size) * ROW
        rows = await upstream.five_minute_means(entity, start, generation)
        answer = summarize(rows, start, points, size)
        kept[entity, hours] = (generation, gateway.clock.now() + KEEP, answer)
        return answer

    async def history(request: Request) -> Response:
        if request.method != "GET":
            return _deny(405, "GET")
        key, hours = request.path_params["key"], request.path_params["hours"]
        try:
            _same_origin(request, gateway, origin_required=False)
            epoch = _named_epoch(request)
            session = _session_for(request, gateway, epoch)
        except CameraRefused as exc:
            return _deny(exc.status)
        view_id, entity = sensors.get(key, ("", ""))
        generation = upstream.generation

        def valid() -> bool:
            return (
                bool(entity) and session in gateway._sessions and not session._closed and session.ready
                and session.view_id == view_id and view_id in session.profile.views and session.epoch == epoch
                and session.generation == generation == upstream.generation and upstream.scope_ready(frozenset({entity}))
            )

        if not valid():
            return _deny(403)
        if hours not in RANGES:
            return _deny(404)
        if (saved := kept.get((entity, hours))) and saved[0] == generation and gateway.clock.now() < saved[1]:
            return JSONResponse(saved[2], headers=_HEADERS)
        task = running.get((entity, hours))
        if task is None:
            if not reads.take():
                return _deny(429)
            task = running[entity, hours] = asyncio.create_task(read(entity, hours, generation))
            task.add_done_callback(lambda _: running.pop((entity, hours), None))
        try:
            answer = await asyncio.shield(task)
        except UpstreamError:
            return _deny(503)
        return JSONResponse(answer, headers=_HEADERS) if valid() else _deny(403)

    app.router.routes.append(Route(PATH, _Endpoint(history), include_in_schema=False))
