"""The garage camera from Home Assistant straight to a control display, over WebRTC (OP1473).

Off by default: the runtime calls :func:`mount_camera_direct` only with ``PANEL_CAMERA_DIRECT=1``.
Without it, and for every other display and camera, the picture comes through the gateway.

``POST /media/cameras/{key}/direct`` takes the browser's offer as ``application/sdp``. Home
Assistant's own go2rtc answers it, over one short WebSocket that this module opens for the
session. The reply is the answer, an empty line, and then one line feed every few seconds for
as long as the session lasts. Closing the request ends the session in Home Assistant.

This is the one place where a display learns an address inside the house. The limits:

* only a session of the control profile, only the garage camera, only with a live Home session
  and its demand for that camera (``authorize_camera``), one session per display;
* the offer may ask for one video and nothing else, so nothing has to be converted for it;
* the answer is built anew from known attributes. It names one address, the one in the
  display's own network, and one TCP port. Without such an address there is no answer;
* the grant is checked four times a second, and its end ends the session.

Every refusal and failure has an empty body and a fixed status. The log has one fixed word for
the end of a session, and never an address, a name or a part of the exchange.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
from collections.abc import Callable
from ipaddress import AddressValueError, IPv4Address, IPv4Network
from typing import Any, Final

from fastapi import FastAPI
from starlette.requests import Request
from starlette.routing import Route
from starlette.types import Receive, Scope, Send

from panel_gateway.camera_http import CameraRefused, authorize_camera, read_body, session_for
from panel_gateway.camera_stills import home_cameras
from panel_gateway.camera_video import CameraVideoReader
from panel_gateway.camera_video_http import CLOSE_TIMEOUT, REVOKE_POLL, SEND_TIMEOUT, disconnected, respond
from panel_gateway.camera_views import CameraGrant, CameraViews
from panel_gateway.connected import GARAGE_CAMERA
from panel_gateway.gateway import Gateway, Session
from panel_gateway.lan_controls import CONTROL_PROFILE_ID

log = logging.getLogger(__name__)

DIRECT_PATH: Final = "/media/cameras/{key}/direct"
MAX_OFFER: Final = 12 * 1024
MAX_ANSWER: Final = 12 * 1024
PORT: Final = 18555  # Home Assistant fixes this one for its go2rtc.
# The display goes back to the gateway's stream after three seconds. An answer after that is of no use.
ANSWER_TIMEOUT = 3.0
ALIVE = 5.0  # between two signs of life; each also renews the display's demand

_LINE = re.compile(r"[a-z]=[\x20-\x7e]{0,1000}")
_KEPT = re.compile(
    r"m=video 9 UDP/TLS/RTP/SAVPF(?: [0-9]{1,3}){1,40}"
    r"|a=(?:rtcp-mux|rtcp-rsize|sendonly|setup:(?:active|passive)|mid:[0-9A-Za-z]{1,16}|group:BUNDLE [0-9A-Za-z]{1,16}"
    r"|ice-(?:ufrag|pwd):[0-9A-Za-z+/]{4,256}|fingerprint:sha-256 [0-9A-Fa-f:]{95}"
    r"|rtpmap:[0-9]{1,3} [0-9A-Za-z-]{1,16}/[0-9]{1,6}|fmtp:[0-9]{1,3} [0-9a-z=;-]{1,200}"
    r"|rtcp-fb:[0-9]{1,3} [a-z -]{1,32}|ssrc:[0-9]{1,10} cname:[0-9A-Za-z]{1,32})"
)
_WAY = re.compile(
    r"(?:a=)?candidate:[0-9A-Za-z+/]{1,32} 1 tcp [0-9]{1,10} ([0-9.]{7,15}) ([0-9]{1,5}) typ host tcptype passive(?: [\x20-\x7e]{0,100})?",
    re.IGNORECASE,
)
_ADDRESS = re.compile(r"[0-9]{1,3}(?:\.[0-9]{1,3}){3}")


class _Failure(Exception):
    """Internal: any refusal by Home Assistant or of what it said. It carries nothing."""


def checked_offer(raw: bytes) -> str:
    """The browser's offer without the addresses of the display. Raises unless it asks for one video alone."""
    try:
        lines = raw.decode("ascii").replace("\r\n", "\n").removesuffix("\n").split("\n")
    except UnicodeDecodeError:
        raise CameraRefused(400) from None
    if lines[0] != "v=0" or not all(_LINE.fullmatch(line) for line in lines):
        raise CameraRefused(400)
    media = [at for at, line in enumerate(lines) if line.startswith("m=")]
    if len(media) != 1 or not lines[media[0]].startswith("m=video ") or "a=recvonly" not in lines[media[0]:]:
        raise CameraRefused(400)
    return "\r\n".join(line for line in lines if not line.startswith(("a=candidate:", "a=end-of-candidates"))) + "\r\n"


def way_to(said: str, display: IPv4Address) -> str | None:
    """The one line that says where the picture comes from, if ``said`` names it for this display."""
    match = _WAY.fullmatch(said.strip())
    if match is None or int(match[2]) != PORT:
        return None
    try:
        address = IPv4Address(match[1])
    except AddressValueError:
        return None
    if address == display or address not in IPv4Network(f"{display}/24", strict=False):
        return None
    return f"a=candidate:1 1 tcp 1671430143 {address} {PORT} typ host tcptype passive"


def built_answer(said: str, way: str) -> str:
    """An answer of known lines alone, with ``way`` as its only address."""
    lines = said.replace("\r\n", "\n").split("\n")
    kept = [line for line in lines if _KEPT.fullmatch(line)]
    media = [at for at, line in enumerate(kept) if line.startswith("m=")]
    text = "\n".join(kept)
    if len(media) != 1 or sum(line.startswith("m=") for line in lines) != 1 or _ADDRESS.search(text) or not all(
        f"\na={name}:" in text for name in ("ice-ufrag", "ice-pwd", "fingerprint", "setup", "mid", "rtpmap")
    ):
        raise _Failure
    head = ["v=0", "o=- 0 0 IN IP4 0.0.0.0", "s=-", "t=0 0", *kept[: media[0]]]
    body = [kept[media[0]], "c=IN IP4 0.0.0.0", *kept[media[0] + 1 :], way, "a=end-of-candidates"]
    return "\r\n".join(head + body) + "\r\n"


class _Exchange:
    """One session in Home Assistant. It lasts for as long as its WebSocket."""

    def __init__(self, ws: Any) -> None:
        self._ws = ws

    async def ask(self, entity: str, offer: str, display: IPv4Address) -> str:
        await self._ws.send(json.dumps({"id": 1, "type": "camera/webrtc/offer", "entity_id": entity, "offer": offer}))
        answer = way = None
        while answer is None or way is None:
            said = await self._next()
            if isinstance(sdp := said.get("answer"), str) and answer is None and len(sdp) <= MAX_ANSWER:
                answer = sdp
                way = way or next((found for line in sdp.splitlines() if (found := way_to(line, display))), None)
            candidate = said.get("candidate")
            line = candidate.get("candidate") if isinstance(candidate, dict) else candidate
            if isinstance(line, str):
                way = way or way_to(line, display)
        return built_answer(answer, way)

    async def ended(self) -> None:
        """Returns when Home Assistant ends the session, or raises."""
        while True:
            await self._next()

    async def _next(self) -> dict[str, Any]:
        """What the next message of this session says. A refusal raises."""
        while True:
            frame = await self._ws.recv()
            message = json.loads(frame) if isinstance(frame, str) else None
            if not isinstance(message, dict) or message.get("id") != 1:
                raise _Failure
            if message.get("type") == "result":
                if message.get("success") is not True:
                    raise _Failure
                continue
            event = message.get("event")
            if message.get("type") != "event" or not isinstance(event, dict) or event.get("type") == "error":
                raise _Failure
            return event


class CameraDirect:
    """Raw ASGI endpoint for the garage camera, and who may be told that there is one."""

    def __init__(self, gateway: Gateway, views: CameraViews, reader: Callable[[], CameraVideoReader]) -> None:
        self._gateway, self._views, self._reader = gateway, views, reader
        self._keys = [key for key, entity in home_cameras(gateway.config.policy).items() if entity == GARAGE_CAMERA]
        self._open: set[IPv4Address] = set()

    def offered(self, session: Session, keys: list[str]) -> bool:
        """Whether this display hears of the direct way: it may control, and shows the garage camera alone."""
        return keys == self._keys and _controls(session)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            return
        try:
            grant, session, display, offer = await self._admit(Request(scope, receive))
        except CameraRefused as refused:
            return await respond(send, refused.status, b"POST" if refused.status == 405 else None)
        except Exception:  # noqa: BLE001 - an unexpected fault still answers without a word
            return await respond(send, 500)
        if display in self._open:  # no await between this check and the claim below
            return await respond(send, 409)
        self._open.add(display)
        try:
            await self._serve(grant, session, display, offer, receive, send)
        finally:
            self._open.discard(display)

    async def _admit(self, request: Request) -> tuple[CameraGrant, Session, IPv4Address, str]:
        if request.method != "POST":
            raise CameraRefused(405)
        # Who asks comes before what is asked. The grant checks everything a live picture needs.
        grant = authorize_camera(request, self._gateway, self._views, request.path_params.get("key"), origin_required=True)
        session = session_for(request, self._gateway)
        if grant.entity_id != GARAGE_CAMERA or not _controls(session):
            raise CameraRefused(403)
        if request.headers.getlist("content-type") != ["application/sdp"]:
            raise CameraRefused(415)
        offer = checked_offer(await read_body(request, MAX_OFFER))
        return grant, session, IPv4Address(request.headers["x-forwarded-for"]), offer

    async def _serve(
        self, grant: CameraGrant, session: Session, display: IPv4Address, offer: str, receive: Receive, send: Send,
    ) -> None:
        started = False

        async def write(data: bytes, more: bool = True) -> None:
            async with asyncio.timeout(SEND_TIMEOUT):
                await send({"type": "http.response.body", "body": data, "more_body": more})

        async def allowed() -> None:
            while grant.valid() and _controls(session):
                await asyncio.sleep(REVOKE_POLL)

        async def play() -> None:
            nonlocal started
            async with asyncio.timeout(ANSWER_TIMEOUT) as limit, self._reader().signed_in() as ws:
                exchange = _Exchange(ws)
                answer = await exchange.ask(grant.entity_id, offer, display)
                limit.reschedule(None)
                if not (grant.valid() and _controls(session)):
                    return
                started = True
                await send({"type": "http.response.start", "status": 200, "headers": [
                    (b"content-type", b"application/sdp"), (b"cache-control", b"no-store"), (b"x-content-type-options", b"nosniff"),
                ]})
                await write(answer.encode("ascii") + b"\n")
                over = asyncio.create_task(exchange.ended())
                try:
                    while not (await asyncio.wait({over}, timeout=ALIVE))[0]:
                        await write(b"\n")
                        grant.keep()  # the display still takes them, so it still shows the picture
                finally:
                    over.cancel()
                    await asyncio.wait({over})
                    if not over.cancelled():
                        over.exception()

        tasks = {word: asyncio.create_task(run) for word, run in (
            ("ended", play()), ("revoked", allowed()), ("disconnected", disconnected(receive)),
        )}
        try:
            await asyncio.wait(tasks.values(), return_when=asyncio.FIRST_COMPLETED)
            word = next(word for word, task in tasks.items() if task.done())
        finally:
            for task in tasks.values():
                task.cancel()
            await asyncio.wait(tasks.values(), timeout=CLOSE_TIMEOUT)
            for task in tasks.values():
                if task.done() and not task.cancelled():
                    task.exception()  # retrieved, so nothing reports it with its text
        log.info("direct camera picture stopped (%s)", word if started else "no answer" if word == "ended" else word)
        if word != "disconnected":
            with contextlib.suppress(Exception):
                await (write(b"", False) if started else respond(send, 403 if word == "revoked" else 502))


def _controls(session: Session) -> bool:
    return not session._closed and session.identity.profile_id == session.profile.profile_id == CONTROL_PROFILE_ID


def mount_camera_direct(app: FastAPI, direct: CameraDirect) -> None:
    """Add the route ahead of any ``/media`` catch-all."""
    app.router.routes.insert(0, Route(DIRECT_PATH, direct, include_in_schema=False))
