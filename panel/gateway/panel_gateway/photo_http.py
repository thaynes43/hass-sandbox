"""Private Photos settings for an opted-in, currently admitted wall display.

Use the same origin, forwarded identity, and unique Home epoch checks as camera
demand. The LAN-wide media profile does not confer access to these settings.
"""
from __future__ import annotations

import asyncio
import json
from typing import Any

from fastapi import FastAPI
from starlette.requests import ClientDisconnect, Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from panel_gateway.camera_http import (
    CameraRefused,
    _deny,
    _Endpoint,
    _named_epoch,
    _no_dupes,
    _one,
    _reject_constant,
    _same_origin,
    _session_for,
)
from panel_gateway.gateway import Gateway, TokenBucket
from panel_gateway.lan_controls import CONTROL_PROFILE_ID
from panel_gateway.photo_settings import PhotoSettings

PATH = "/assets/photo-settings"
_MAX_BODY = 140_000
_HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
_STATUS = {"conflict": 409, "rejected": 422, "unavailable": 503, "unconfirmed": 504, "busy": 429}


async def _body(request: Request) -> Any:
    if _one(request, "content-type") != "application/json" or _one(request, "content-encoding") is not None:
        raise CameraRefused(400)
    size = _one(request, "content-length") or ""
    if not (size.isascii() and size.isdecimal() and len(size) <= 6 and 1 <= int(size) <= _MAX_BODY):
        raise CameraRefused(400)
    raw = bytearray()
    async with asyncio.timeout(4):
        async for part in request.stream():
            if len(raw) + len(part) > int(size):
                raise CameraRefused(400)
            raw.extend(part)
    if len(raw) != int(size):
        raise CameraRefused(400)
    return json.loads(raw.decode("utf-8"), object_pairs_hook=_no_dupes, parse_constant=_reject_constant)


def mount_photo_settings(app: FastAPI, gateway: Gateway) -> None:
    service = PhotoSettings(gateway)
    requests = TokenBucket(gateway.clock, 10, 3)

    async def settings(request: Request) -> Response:
        if request.method not in ("GET", "POST"):
            return _deny(405, "GET, POST")
        try:
            write = request.method == "POST"
            _same_origin(request, gateway, origin_required=write)
            epoch = _named_epoch(request)
            session = _session_for(request, gateway, epoch)
            config = gateway.config

            def valid() -> bool:
                return (
                    config.photo_settings and config.lan_controls is not None
                    and session.identity.profile_id == session.profile.profile_id == CONTROL_PROFILE_ID
                    and session in gateway._sessions and not session._closed and session.ready
                    and session.view_id == "home" and session.epoch == epoch
                    and gateway.upstream.available and session.generation == gateway.upstream.generation
                )

            if not valid():
                return _deny(403)
            if not requests.take():
                return _deny(429)
            if write:
                body = await _body(request)
                if not valid():
                    return _deny(403)
                result = await service.command(body, valid)
            else:
                if _one(request, "content-length") not in (None, "0"):
                    return _deny(400)
                result = service.read()
            if not valid():
                return _deny(403)
            return JSONResponse(result, headers=_HEADERS)
        except CameraRefused as exc:
            return _deny(exc.status)
        except ValueError as exc:
            return _deny(_STATUS.get(str(exc), 400))
        except (RecursionError, TimeoutError, ClientDisconnect):
            return _deny(400)

    app.router.routes.append(Route(PATH, _Endpoint(settings), include_in_schema=False))
