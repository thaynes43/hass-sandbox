"""Recent history of one device, for the display that has its sheet open.

``GET /assets/room-history/{key}/{hours}``. The admitted wall displays may ask about every device. What a
light, a speaker or a door did in a day also says when somebody was at home, so a viewer may only ask for
what was measured (``measures``) and gets 404 for the rest. The answer is finished (``history_view.py``): a display draws its
paths and shows its words, and asks again every minute, so each is as old as that at most.

The rows of a view say what to ask for, by the same rule, so a display decides nothing: ``past`` stands
in the row of each device whose history this display may open (on Home only behind the cards that have
no place of their own for it), and ``power`` in a room's reading in W or kW, whose tile draws its line.

* A sensor with a unit has a line of means. ``hours`` is 24 (72 points), or 3 (36 points) for the line alone.
* Any other device, for 24 hours only, has its states, in the words its tile shows.
* A thermostat and the weather have both: the temperature, with a thermostat's targets.
* Home's Board has the frames its flaps showed (``board_shown.py``).

A key names one item of the view the caller's own live session shows, at the epoch it sends, with
current readings. No entity ID, time or range comes from the browser. A sensor's numbers are Home
Assistant's own five minute means (``recorder/statistics_during_period``, at most 289 short rows).
A sensor without statistics and every other device is read from the state history (``state_history.py``).
Any signed-in user may read both: no new grant or token scope. What was read is kept for five minutes,
or until the device changes, and shared. Callers that ask together share one read, and new reads are
rate limited.
"""

from __future__ import annotations

import asyncio
import math
import re
import time
from collections.abc import Callable, Mapping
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
from panel_gateway.history_view import (
    ACROSS,
    ALONE,
    BESIDE,
    Day,
    messages,
    picture,
    said,
)
from panel_gateway.state_history import (
    DAY,
    TOO_LONG,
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
KEEP = 300.0
POINTS, STEP = RANGES["24"][0], RANGES["24"][1] * ROW
# HA keeps no history for the first two. A picture, a camera and a calendar have no state to follow.
_NO_HISTORY = frozenset({"scene", "zone", "button", "calendar", "camera", "image"})
# Home's cards of devices. The others are texts, plans and pictures.
_HOME = frozenset({"weather", "climate", "music", "garage", "locks"})
# The ones whose sheet has a button for it. The weather and the climate sheet show it at once.
_BUTTON = frozenset({"music", "garage", "locks"})
# The temperature to draw, and the targets beside it.
_LINES = {"climate": ("current_temperature", ("temperature", "target_temp_low", "target_temp_high")), "weather": ("temperature", ())}
_ACTIVITY = frozenset({"off", "idle", "heating", "preheating", "cooling", "drying", "fan", "defrosting"})
_POWER = re.compile(r"k?W", re.ASCII)  # drawn from zero up
# What a viewer may see: the weather, and a sensor that measures one of these. Nothing that people or their
# presence operate, and nothing unknown. Power is not here: it can belong to a single appliance, and no
# reading says whether it does. Neither is light, which shows when a lamp was on.
_OPEN_KINDS = frozenset({"weather", "climate"})
_OPEN_CLASSES = frozenset({
    "temperature", "humidity", "absolute_humidity", "atmospheric_pressure",
    "aqi", "carbon_dioxide", "carbon_monoxide", "nitrogen_dioxide", "nitrogen_monoxide", "nitrous_oxide", "ozone",
    "pm1", "pm10", "pm25", "pm4", "sulphur_dioxide", "volatile_organic_compounds", "volatile_organic_compounds_parts",
})
_HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


def summarize(rows: object, start: int, points: int, size: int) -> Day:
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
    return Day(start, ROW * size, [round(sum(means) / len(means), 2) if means else None for means in found])


def measures(feature: ConnectedFeature, attributes: Mapping[str, Any]) -> bool:
    """Whether this item's past is one of a measured value, which any display may see.

    Of a thermostat that is the temperature alone (``_temperature``). A target is a temperature too, but
    somebody set it: HA gives it no ``state_class``.
    """
    if feature.kind == "sensor":
        return attributes.get("device_class") in _OPEN_CLASSES and attributes.get("state_class") == "measurement"
    return feature.kind in _OPEN_KINDS


def _temperature(day: Day) -> Day:
    """A thermostat's day without what somebody set and what it did."""
    return Day(day.start, day.step, day.values)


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
    kept: dict[tuple[str, str], tuple[int, float, object, Day | None]] = {}  # none for a day too long to read
    running: dict[tuple[str, str], asyncio.Task[Day | None]] = {}

    def unit(feature: ConnectedFeature) -> str:
        if feature.kind in _LINES:
            return "°"
        return str(upstream.attributes.get(feature.entity, {}).get("unit_of_measurement") or "")

    def measured(feature: ConnectedFeature) -> bool:
        return feature.kind == "sensor" and bool(unit(feature))

    def allowed(feature: ConnectedFeature, wall: bool) -> bool:
        return wall or measures(feature, upstream.attributes.get(feature.entity, {}))

    def mark(view_id: str, model: dict[str, Any], wall: bool) -> None:
        for key, row in model.items():
            shown_in, feature = items.get(key, (None, None))
            if shown_in != view_id or feature is None or not allowed(feature, wall):
                continue
            if view_id == "home":
                # The helpers of a lock are no devices.
                if feature.group in _BUTTON and not feature.kind.startswith("input_"):
                    row["past"] = True
                continue
            row["past"] = True
            if measured(feature) and _POWER.fullmatch(unit(feature)):
                row["power"] = True

    gateway.mark_past = mark

    def activity(entity: str) -> str | None:
        """What a thermostat does now. HA gives no time for it, unlike for a state."""
        found = upstream.attributes.get(entity, {}).get("hvac_action")
        return str(found) if found in _ACTIVITY else None

    def newest(entity: str) -> tuple[str | None, int | None]:
        if entity == SHOWN:
            return upstream.optional.get(SHOWN, (None, None))
        return upstream.states.get(entity), upstream.changed.get(entity)

    async def numbers(entity: str, hours: str, generation: int) -> Day:
        points, size = RANGES[hours]
        # End on the last whole row, so the points do not move between two reads.
        start = (int(now()) // ROW - points * size) * ROW
        rows = await upstream.five_minute_means(entity, start, generation)
        if not rows:  # Only a sensor with a state class has statistics.
            readings = [(at, number(state)) for at, state, _ in changes(await reader.read(entity, start, False), start)]
            step = ROW * size
            return Day(start, step, averaged(readings, points, step, points * step))
        return summarize(rows, start, points, size)

    async def states(feature: ConnectedFeature, entity: str) -> Day:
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
                # HA writes an empty state when a device is taken away.
                words[state] = (shown["state"] or None) if shown else None
            return words[state]

        # The recorder writes every few seconds, so the newest change can still be missing.
        state, changed = newest(entity)
        if changed is not None and state is not None and (not found or found[-1][1] != state):
            last = found[-1] if found else (0.0, "", {})
            found.append((max(float(changed - start), last[0]), state, {**last[2], **upstream.attributes.get(entity, {})}))
        elif found and (act := activity(entity)) and found[-1][2].get("hvac_action") != act:
            found.append((now() - start, found[-1][1], {**found[-1][2], "hvac_action": act}))
        runs, counts, exact = timeline((at, say(state, attributes)) for at, state, attributes in found)
        if not lines:
            return Day(start, runs=runs, counts=counts, exact=exact)

        def line(name: str) -> list[tuple[float, float | None]]:
            return [(at, number(attributes.get(name))) for at, _, attributes in found]

        until = now() - start
        aims = [held(line(name), POINTS, STEP, until) for name in lines[1]]
        return Day(
            start, STEP, averaged(line(lines[0]), POINTS, STEP, until),
            [aim for aim in aims if any(value is not None for value in aim)], runs, counts, exact,
        )

    def told_by(key: str) -> str:
        """The controller's sensor stands for the board, but the board's own says what it showed."""
        return SHOWN if key == board else items[key][1].entity

    def standing(key: str) -> object:
        """What ends a kept reading early. Numbers change all the time and only age."""
        feature = items[key][1]
        return None if measured(feature) else (newest(told_by(key))[1], activity(feature.entity))

    async def read(key: str, hours: str, generation: int) -> Day | None:
        feature = items[key][1]
        changed = standing(key)
        day: Day | None = None
        try:
            day = await (numbers(feature.entity, hours, generation) if measured(feature) else states(feature, told_by(key)))
        except UpstreamError as exc:
            if exc.args != (TOO_LONG,):
                raise
        kept[key, hours] = (generation, gateway.clock.now() + KEEP, changed, day)
        return day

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

        def reply(day: Day | None) -> Response:
            if day is None:
                return JSONResponse({"note": "Too many changes to show"}, headers=_HEADERS)
            _, changed = newest(told_by(key))
            if feature.kind == "climate" and not session._may_act():
                day, changed = _temperature(day), None
            if key == board:
                return JSONResponse(messages(day, now(), changed=changed), headers=_HEADERS)
            row = feature.value(upstream.states, upstream.attributes)
            return JSONResponse(picture(
                day, lambda state: said(row or {"kind": feature.kind, "attributes": {}}, state), unit(feature), now(),
                changed=changed, from_zero=bool(_POWER.fullmatch(unit(feature))), plain=hours == "3",
                letters=ALONE if view_id != "home" else BESIDE if feature.group in _BUTTON else ACROSS,
            ), headers=_HEADERS)

        if not valid():
            return _deny(403)
        if not allowed(feature, session._may_act()):
            return _deny(404)
        if hours not in RANGES or (hours != "24" and not measured(feature)):
            return _deny(404)
        saved = kept.get((key, hours))
        # One more change makes a day that is too long no shorter.
        if saved and saved[0] == generation and gateway.clock.now() < saved[1] and (saved[3] is None or saved[2] == standing(key)):
            return reply(saved[3])
        task = running.get((key, hours))
        if task is None:
            if not reads.take():
                return _deny(429)
            task = running[key, hours] = asyncio.create_task(read(key, hours, generation))
            task.add_done_callback(lambda _: running.pop((key, hours), None))
        try:
            day = await asyncio.shield(task)
        except UpstreamError:
            return _deny(503)
        return reply(day) if valid() else _deny(403)

    app.router.routes.append(Route(PATH, _Endpoint(history), include_in_schema=False))
