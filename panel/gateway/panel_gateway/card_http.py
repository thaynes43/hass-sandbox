"""Card actions of Home, and of a room's own thermostat and speaker, for LAN controls, and a calendar read for Home displays."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Awaitable, Callable, Mapping
from contextlib import AbstractAsyncContextManager, nullcontext
from dataclasses import dataclass, replace
from functools import partial
from types import ModuleType
from typing import Any

from fastapi import FastAPI
from starlette.requests import ClientDisconnect, Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from panel_gateway.calendar_feed import calendar_sources
from panel_gateway.camera_http import (
    _DECIMAL,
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
from panel_gateway.card_context import CardContext
from panel_gateway.connected import PROFILE_ID, ConnectedFeature, kitchen_alarm_pairs
from panel_gateway.gateway import (
    NOT_DONE,
    CardWork,
    Gateway,
    Session,
    TokenBucket,
    pod_log,
)
from panel_gateway.lan_controls import CONTROL_PROFILE_ID
from panel_gateway.room_power import item_key
from panel_gateway.upstream import Upstream

log = logging.getLogger(__name__)
PATH = "/assets/card-actions"
CALENDAR_VIEW_PATH = "/assets/calendar-view"
_NAMES = frozenset({"board", "timer", "notice", "movie", "countdown", "calendar", "music", "climate", "lunch", "health"})
_STATUS = {"rejected": 422, "unavailable": 503, "busy": 429, "conflict": 409, "unconfirmed": 504}
_REASONS = {403: "no longer allowed"} | {status: reason for reason, status in _STATUS.items()}
_HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
_MAX_BODY = 65_536
_REQUEST_SECONDS = 12
# How long giving something back may take, with HA away in between.
_SETTLE_SECONDS = 30
# How long the reply waits for that. A display gives a request up after 16 seconds, and then takes even a confirmed
# one for lost.
_REPLY_SECONDS = 2
_MAX_RESPONSE = 524_288
_ID = re.compile(r"[a-z0-9_]+")
_ENTITY = re.compile(r"[a-z0-9_]+\.[a-z0-9_]+")


@dataclass(frozen=True)
class _Handler:
    handle: Callable[..., Awaitable[dict[str, Any]]]
    fields: dict[str, frozenset[str]]
    services: frozenset[tuple[str, str]]
    targets: frozenset[str]
    # Operations that only read, and so need no turn.
    shared: frozenset[str] = frozenset()
    # Services that give back what a request took, also when its display has gone.
    returns: frozenset[tuple[str, str]] = frozenset()

    @classmethod
    def compile(cls, module: ModuleType) -> _Handler:
        fields = dict(getattr(module, "FIELDS", {}))
        services = module.SERVICES
        targets = module.TARGETS
        shared: frozenset[str] = getattr(module, "SHARED", frozenset())
        returns: frozenset[tuple[str, str]] = getattr(module, "RETURNS", frozenset())
        if (
            not callable(module.handle) or type(services) is not frozenset or type(targets) is not frozenset
            or type(shared) is not frozenset or type(returns) is not frozenset or not returns <= services
            or any(not _ID.fullmatch(d) or not _ID.fullmatch(s) for d, s in services)
            or any(not _ENTITY.fullmatch(e) for e in fields.keys() | targets)
            or any(type(keys) is not frozenset or not all(type(k) is str and k for k in keys) for keys in fields.values())
        ):
            raise ValueError("invalid card declaration")
        return cls(module.handle, fields, services, targets, shared, returns)


class _Reports:
    """Hands a card module every report as it comes, because the next request can be too late for it."""

    def __init__(self, upstream: Upstream, take: Callable[..., None]) -> None:
        self._upstream, self._take = upstream, take

    def upstream_changed(self) -> None:
        self._take(self._upstream.states, self._upstream.attributes)

    def upstream_availability(self, available: bool) -> None:
        """An outage reports nothing."""


def _granted(gateway: Gateway, handler: _Handler, view_id: str, kind: tuple[str, str], action: str) -> frozenset[str]:
    """The devices of a card that control displays may act on from this view, by the exact grant of its own item."""
    policy = gateway.config.policy
    profile = policy.profiles.get(CONTROL_PROFILE_ID)
    view = policy.views.get(view_id)
    if profile is None or view is None or view_id not in profile.views:
        return frozenset()
    return frozenset(
        feature.entity for key in view.features
        if isinstance(feature := policy.features[key], ConnectedFeature) and (feature.kind, feature.group) == kind
        and feature.entity in handler.targets and key == item_key(view_id, feature.entity)
        and f"{key}.{action}" in profile.actions
    )


def _climate(gateway: Gateway, handler: _Handler, view_id: str) -> _Handler:
    # A room grant can name the same thermostat as a read-only Home tile, and the other way round.
    targets = _granted(gateway, handler, view_id, ("climate", "climate"), "temperature")
    fields = {e: keys for e, keys in handler.fields.items() if e in targets}
    return _Handler(partial(handler.handle, view=view_id), fields, handler.services, targets)


def _speaker(gateway: Gateway, music: _Handler, view_id: str) -> _Handler | None:
    """The room's own speaker, asked and told there as in Home's sheet. Whom it plays with is another one
    of that sheet, so those are read and moved as well, but only as its partners."""
    own = _granted(gateway, music, view_id, ("media_player", "media"), "volume")
    return replace(music, handle=partial(music.handle, own=own)) if own else None


def _given(request: Request) -> int | None:
    """The command that a request belongs to, by the display's own count. It is named again when the display leaves."""
    raw = _one(request, "x-panel-command")
    if raw is None:
        return None
    if not _DECIMAL.fullmatch(raw):
        raise CameraRefused(400)
    return int(raw)


async def _body(request: Request) -> tuple[str, dict[str, Any]]:
    if _one(request, "content-type") != "application/json" or _one(request, "content-encoding") is not None:
        raise CameraRefused(400)
    size = _one(request, "content-length") or ""
    if not re.fullmatch(r"[1-9][0-9]{0,8}", size):
        raise CameraRefused(400)
    declared = int(size)
    if declared > _MAX_BODY:
        raise CameraRefused(413)
    raw = bytearray()
    async with asyncio.timeout(3):
        async for chunk in request.stream():
            if len(raw) + len(chunk) > declared:
                raise CameraRefused(400)
            raw.extend(chunk)
    if len(raw) != declared:
        raise CameraRefused(400)
    item = json.loads(raw.decode("utf-8"), object_pairs_hook=_no_dupes, parse_constant=_reject_constant)
    # Overflowing exponents and unpaired JSON surrogate escapes also fail closed.
    json.dumps(item, ensure_ascii=False, allow_nan=False).encode("utf-8")
    if not isinstance(item, dict) or set(item) != {"name", "body"} or not isinstance(item["name"], str):
        raise CameraRefused(400)
    body = item["body"]
    if (
        not isinstance(body, dict) or not isinstance(body.get("op"), str)
        or {"domain", "service", "command", "service_data", "entity_id", "device_id"}.intersection(body)
    ):
        raise CameraRefused(400)
    return item["name"], body


def mount_card_actions(
    app: FastAPI, gateway: Gateway, handlers: Mapping[str, ModuleType], *, music_origin: str | None = None,
) -> None:
    """Install only the enabled server modules, before starting the gateway."""
    if not handlers.keys() <= _NAMES:
        raise ValueError("unknown card")
    modules = {name: _Handler.compile(module) for name, module in handlers.items()}
    # The cards of each view that acts. Home has all of them, and a room those of its own devices.
    acting: dict[str, dict[str, _Handler]] = {"home": modules}
    rooms = [view_id for view_id in gateway.config.policy.views if view_id != "home"]
    if "climate" in modules:
        for view_id in rooms:
            if (found := _climate(gateway, modules["climate"], view_id)).targets:
                acting.setdefault(view_id, {})["climate"] = found
        modules["climate"] = _climate(gateway, modules["climate"], "home")
    # Another wall browsing a room may have subscribed its speaker. Shared
    # subscriptions confer no rights on a Home music session.
    if "music" in modules:
        music = modules["music"]
        granted = music.targets & gateway._home_players
        modules["music"] = replace(music, fields={e: keys for e, keys in music.fields.items() if e in granted}, targets=granted)
        for view_id in rooms:
            if speaker := _speaker(gateway, modules["music"], view_id):
                acting.setdefault(view_id, {})["music"] = speaker
    fields: dict[str, frozenset[str]] = {}
    for module in modules.values():
        for entity, keys in module.fields.items():
            fields[entity] = fields.get(entity, frozenset()) | keys
    upstream = gateway.upstream
    upstream.configure_card_fields(fields)
    for source in handlers.values():
        if callable(take := getattr(source, "on_report", None)):
            upstream.add_listener(_Reports(upstream, take))
    home = gateway.config.policy.view_entities("home")
    # A card whose devices this Home does not have offers no buttons.
    absent: set[str] = {name for name in ("music", "climate") if name in modules and not modules[name].targets}
    if len(kitchen_alarm_pairs(gateway.config.policy)) < 3:
        absent.add("timer")
    gateway.card_names = tuple(sorted(modules.keys() - absent))
    gateway.room_cards = {view_id: tuple(sorted(cards)) for view_id, cards in acting.items() if view_id != "home"}
    busy: set[str] = set()
    climate_turn = asyncio.Lock()
    settling: set[asyncio.Task[None]] = set()
    requests = TokenBucket(gateway.clock, 16, 4)
    view_requests = TokenBucket(gateway.clock, 16, 4)
    viewer: _Handler | None = None
    view_sources: frozenset[str] = frozenset()
    if "calendar" in modules:
        reader = getattr(handlers["calendar"], "read_view", None)
        if callable(reader):
            viewer = _Handler(reader, {}, frozenset(), frozenset())
            view_sources = modules["calendar"].targets & frozenset(calendar_sources(gateway.config.policy))

    async def settle(ctx: CardContext, slot: str) -> None:
        """The next request waits for this one, or it would take what is about to be given back for its own."""
        try:
            async with asyncio.timeout(_SETTLE_SECONDS):
                await ctx.settle()
        except (ValueError, TimeoutError) as exc:
            log.warning("nothing given back card=%s kind=%s", slot, type(exc).__name__)
        finally:
            busy.remove(slot)

    async def dispatch(request: Request, *, calendar_view: bool) -> Response:
        if request.method != "POST":
            return _deny(405, "POST")
        try:
            _same_origin(request, gateway, origin_required=True)
            epoch = _named_epoch(request)
            given = None if calendar_view else _given(request)
            session = _session_for(request, gateway, epoch, given)
        except CameraRefused as exc:
            return _deny(exc.status)
        work = session.begin(epoch, given)
        sent = asyncio.Event()
        try:
            reply = await answer(request, session, work, sent, calendar_view=calendar_view)
            if work.left and given is not None and reply.status_code != 200:
                pod_log.info(NOT_DONE, (work.card or "a") + " card", _REASONS.get(reply.status_code, reply.status_code))
            return reply
        finally:
            session.end(work, sent=sent.is_set())

    async def answer(request: Request, session: Session, work: CardWork, sent: asyncio.Event, *, calendar_view: bool) -> Response:
        try:
            generation = upstream.generation
            active = True
            # Every card stands on Home. Only a thermostat and a speaker act from their room as well.
            place = "home" if calendar_view or work.view_id not in acting else work.view_id
            scope = gateway.config.policy.view_entities(place)

            def valid() -> bool:
                profile = session.profile.profile_id
                return (
                    active and gateway.config.lan_controls is not None
                    and session.identity.profile_id == profile
                    and (profile == CONTROL_PROFILE_ID or (calendar_view and profile == PROFILE_ID))
                    and session in gateway._sessions and not session._closed
                    and work.view_id == place and session.backs(work)
                    and generation == upstream.generation and upstream.scope_ready(scope)
                )

            if not valid():
                return _deny(403)
            if not (view_requests if calendar_view else requests).take():
                return _deny(429)
            name, body = await _body(request)
            work.card = name
        except CameraRefused as exc:
            return _deny(exc.status)
        except (ValueError, RecursionError, TimeoutError, ClientDisconnect):
            return _deny(400)
        if not valid():
            return _deny(403)
        if calendar_view and (name != "calendar" or body["op"] != "read"):
            return _deny(422)
        handler = viewer if calendar_view else acting[place].get(name)
        if handler is None:
            return _deny(422)
        # Browsing on another device must never displace a wall's pending edit.
        slot = CALENDAR_VIEW_PATH if calendar_view else name
        single = body["op"] not in handler.shared
        turn: AbstractAsyncContextManager[object] = nullcontext()
        if name == "climate":
            # Two walls may have it open. A read sends nothing and needs no turn. A change waits for the
            # other wall's to end, and is then judged by what the thermostat reports.
            slot = f"climate {id(request)}"
            if body["op"] != "read":
                turn = climate_turn
        elif slot == "calendar" and body["op"] == "read":
            # A change can wait 10 seconds to show. Meanwhile every wall can open its calendar.
            slot = f"calendar {id(request)}"
        if single and slot in busy:
            return _deny(429)
        sources = handler.targets if name in {"music", "climate"} else home | handler.targets | frozenset(handler.fields)
        if calendar_view:
            sources = view_sources
        ctx = CardContext(
            upstream, generation, valid, sources, handler.fields, handler.services, handler.targets,
            _restricted=calendar_view or name in {"music", "climate"}, _sent=sent,
            _returns=handler.returns if single else frozenset(), _enabled=lambda: gateway.config.lan_controls is not None,
        )
        if single:
            busy.add(slot)
        try:
            async with asyncio.timeout(_REQUEST_SECONDS), turn:
                result = await handler.handle(ctx, body)
            if not valid():
                return _deny(504 if ctx.dispatched else 403)
            if not isinstance(result, dict):
                return _deny(503)
            if music_origin and name == "music" and place == "home" and body == {"op": "read"} and handler.targets:
                result = {**result, "launcher": music_origin + "/"}
            response = JSONResponse(result, headers=_HEADERS)
            return response if len(response.body) <= _MAX_RESPONSE else _deny(503)
        except ValueError as exc:
            if not valid():
                return _deny(504 if ctx.dispatched else 403)
            return _deny(_STATUS.get(str(exc), 422))
        except TimeoutError:
            return _deny(504)
        finally:
            active = False
            if ctx.owes:
                # Neither the display that left nor the end of this very request stops it.
                task = asyncio.create_task(settle(ctx, slot))
                settling.add(task)
                task.add_done_callback(settling.discard)
                # Mostly it is done by then, so the display's own next request finds its turn free.
                await asyncio.wait({task}, timeout=_REPLY_SECONDS)
            elif single:
                busy.remove(slot)

    # The route chooses the admission policy before the body is consumed.
    async def action(request: Request) -> Response:
        return await dispatch(request, calendar_view=False)

    async def view(request: Request) -> Response:
        return await dispatch(request, calendar_view=True)

    app.router.routes.append(Route(PATH, _Endpoint(action), include_in_schema=False))
    if viewer is not None:
        app.router.routes.append(Route(CALENDAR_VIEW_PATH, _Endpoint(view), include_in_schema=False))
