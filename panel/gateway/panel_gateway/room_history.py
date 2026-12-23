"""Recent history of one device, for the display that has its sheet open.

``GET /assets/room-history/{key}/{hours}``. Any admitted display may ask, a viewer too, because it only
reads. Every answer has ``start`` in epoch seconds and ``changed``, when HA last changed the state.

* A sensor with a unit: ``{step, values}``, seconds per point and one number or null per point.
  ``hours`` is 3 (36 points) or 24 (72 points).
* Any other device, for 24 hours only: ``runs`` of ``[seconds since start, word]``. The words are
  the ones its tile shows, so they passed the same checks. ``null`` is a time without a usable state.
* Home's Board: the same ``runs``, whose words are the 132 cells its flaps showed (``board_shown.py``).
* A thermostat and the weather also have ``{step, values}``, the temperature, and a thermostat ``aims``,
  its targets.

A key names one item of the view the caller's own live session shows, at the epoch it sends, with
current readings. No entity ID, time or range comes from the browser. A sensor's numbers are Home
Assistant's own five minute means (``recorder/statistics_during_period``, at most 289 short rows).
A sensor without statistics and every other device is read from the state history (``state_history.py``).
Any signed-in user may read both: no new grant or token scope. One answer per item and range is kept
for two minutes, or until the device changes, and shared. Callers that ask together share one read, and
new reads are rate limited.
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

from panel_gateway.board_shown import SHOWN, board_item, shown_frame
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
from panel_gateway.state_history import (
    DAY,
    StateReader,
    averaged,
    changes,
    held,
    number,
    timeline,
)
from panel_gateway.upstream import UpstreamError

PATH = "/assets/room-history/{key}/{hours}"
ROW = 300  # seconds in one of HA's short-term statistics rows
RANGES = {"3": (36, 1), "24": (72, 4)}  # points, and rows in each point
KEEP = 120.0
POINTS, STEP = RANGES["24"][0], RANGES["24"][1] * ROW
# HA keeps no history for the first two. A picture, a camera and a calendar have no state to follow.
_NO_HISTORY = frozenset({"scene", "zone", "button", "calendar", "camera", "image"})
# Home's cards of devices. The others are texts, plans and pictures.
_HOME = frozenset({"weather", "climate", "music", "garage", "locks"})
# The temperature to draw, and the targets beside it.
_LINES = {"climate": ("current_temperature", ("temperature", "target_temp_low", "target_temp_high")), "weather": ("temperature", ())}
_ACTIVITY = frozenset({"off", "idle", "heating", "preheating", "cooling", "drying", "fan", "defrosting"})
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


def mount_room_history(app: FastAPI, gateway: Gateway, reader: StateReader, *, now: Callable[[], float] = time.time) -> None:
    """Add the route for the items each view binds. Call before starting the gateway."""
    policy = gateway.config.policy
    items: dict[str, tuple[str, ConnectedFeature]] = {}
    board = board_item(policy)
    for view_id, view in policy.views.items():
        for key in view.features:
            feature = policy.features[key]
            if isinstance(feature, ConnectedFeature) and feature.kind not in _NO_HISTORY and (
                view_id != "home" or feature.group in _HOME or key == board
            ):
                items[key] = (view_id, feature)
    upstream = gateway.upstream
    reads = TokenBucket(gateway.clock, 24, 2)
    kept: dict[tuple[str, str], tuple[int, float, int | None, Answer]] = {}
    running: dict[tuple[str, str], asyncio.Task[Answer]] = {}

    def measured(feature: ConnectedFeature) -> bool:
        return feature.kind == "sensor" and bool(upstream.attributes.get(feature.entity, {}).get("unit_of_measurement"))

    def newest(entity: str) -> tuple[str | None, int | None]:
        if entity == SHOWN:
            return upstream.optional.get(SHOWN, (None, None))
        return upstream.states.get(entity), upstream.changed.get(entity)

    async def numbers(entity: str, hours: str, generation: int) -> Answer:
        points, size = RANGES[hours]
        # End on the last whole row, so the points do not move between two reads.
        start = (int(now()) // ROW - points * size) * ROW
        rows = await upstream.five_minute_means(entity, start, generation)
        if not rows:  # Only a sensor with a state class has statistics.
            readings = [(at, number(state)) for at, state, _ in changes(await reader.read(entity, start, False), start)]
            step = ROW * size
            return {"start": start, "step": step, "values": averaged(readings, points, step, points * step)}
        return summarize(rows, start, points, size)

    async def states(feature: ConnectedFeature, entity: str) -> Answer:
        lines = _LINES.get(feature.kind)
        start = int(now()) - DAY
        found = changes(await reader.read(entity, start, lines is not None), start)
        words: dict[str, str | None] = {}

        def say(state: str, attributes: dict[str, Any]) -> str | None:
            if feature.kind == "climate" and state not in ("unavailable", "unknown") and attributes.get("hvac_action") in _ACTIVITY:
                return str(attributes["hvac_action"])
            if entity == SHOWN:
                return shown_frame(state)
            if state not in words:
                # The view's own projection decides what a state may say, now and then.
                shown = feature.value({entity: state}, {})
                words[state] = shown["state"] if shown else None
            return words[state]

        # The recorder writes every few seconds, so the newest change can still be missing.
        state, changed = newest(entity)
        if changed is not None and state is not None and (not found or found[-1][1] != state):
            last = found[-1] if found else (0.0, "", {})
            found.append((max(float(changed - start), last[0]), state, {**last[2], **upstream.attributes.get(entity, {})}))
        answer: Answer = {"start": start, "runs": timeline((at, say(state, attributes)) for at, state, attributes in found)}
        if lines:
            def line(name: str) -> list[tuple[float, float | None]]:
                return [(at, number(attributes.get(name))) for at, _, attributes in found]

            until = now() - start
            aims = [held(line(name), POINTS, STEP, until) for name in lines[1]]
            answer |= {
                "step": STEP, "values": averaged(line(lines[0]), POINTS, STEP, until),
                "aims": [aim for aim in aims if any(value is not None for value in aim)],
            }
        return answer

    def told_by(key: str) -> str:
        """The controller's sensor stands for the board, but the board's own says what it showed."""
        return SHOWN if key == board else items[key][1].entity

    def standing(key: str) -> int | None:
        """What ends a kept answer early. Numbers change all the time and only age."""
        return None if measured(items[key][1]) else newest(told_by(key))[1]

    async def read(key: str, hours: str, generation: int) -> Answer:
        feature = items[key][1]
        changed = standing(key)
        answer = await (numbers(feature.entity, hours, generation) if measured(feature) else states(feature, told_by(key)))
        kept[key, hours] = (generation, gateway.clock.now() + KEEP, changed, answer)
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
        if (item := items.get(key)) is None:
            return _deny(403)
        view_id, feature = item
        entity = feature.entity
        generation = upstream.generation

        def valid() -> bool:
            return (
                session in gateway._sessions and not session._closed and session.ready
                and session.view_id == view_id and view_id in session.profile.views and session.epoch == epoch
                and session.generation == generation == upstream.generation and upstream.scope_ready(frozenset({entity}))
            )

        def reply(answer: Answer) -> Response:
            return JSONResponse({**answer, "changed": newest(told_by(key))[1]}, headers=_HEADERS)

        if not valid():
            return _deny(403)
        if hours not in RANGES or (hours != "24" and not measured(feature)):
            return _deny(404)
        saved = kept.get((key, hours))
        if saved and saved[0] == generation and gateway.clock.now() < saved[1] and saved[2] == standing(key):
            return reply(saved[3])
        task = running.get((key, hours))
        if task is None:
            if not reads.take():
                return _deny(429)
            task = running[key, hours] = asyncio.create_task(read(key, hours, generation))
            task.add_done_callback(lambda _: running.pop((key, hours), None))
        try:
            answer = await asyncio.shield(task)
        except UpstreamError:
            return _deny(503)
        return reply(answer) if valid() else _deny(403)

    app.router.routes.append(Route(PATH, _Endpoint(history), include_in_schema=False))
