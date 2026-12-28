"""Serve the connected Panel, read-only unless explicitly provisioned for controls."""

from __future__ import annotations

import gzip
import json
import logging
import os
import re
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from ipaddress import IPv4Address
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request, WebSocket
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    Response,
)
from panel_gateway.art_frame import ArtFrame, ArtReader
from panel_gateway.calendar_feed import HttpCalendarFetcher
from panel_gateway.config import (
    ConfigError,
    DisplayIdentity,
    GatewayConfig,
    Limits,
    env_token,
    token_digest,
)
from panel_gateway.gateway import SESSION_COOKIE, Gateway
from panel_gateway.movie_actions import hidden_art
from panel_gateway.photo_frame import FrameError, FrameReader, PhotoFrame
from panel_gateway.policy import Policy, PolicyError
from panel_gateway.rating_logos import rating_logo
from panel_gateway.transport import Transport, WebSocketsTransport
from panel_gateway.yard_frame import YardFrame, YardReader
from starlette.requests import ClientDisconnect
from starlette.types import Message

if TYPE_CHECKING:
    from panel_gateway.calendar_feed import CalendarFetcher
    from panel_gateway.camera_stills import CameraStills
    from panel_gateway.camera_views import CameraViews

_DISPLAY_ID = re.compile(r"[A-Za-z0-9._:-]{1,64}")
_DIGEST = re.compile(r"[a-f0-9]{64}")
_HTTPS_ORIGIN = re.compile(r"https://[a-z0-9][a-z0-9.-]*(?::[1-9][0-9]{0,4})?")
_ASSET = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*-[A-Za-z0-9_-]{8}\.(?:js|css|woff2?|png|jpe?g|webp|avif|svg)")
_TOKEN_FORM = re.compile(rb"token=([A-Za-z0-9_-]{43})")
_TOKEN_FORM_BYTES = len(b"token=") + 43
# A read-only LAN address can be one laptop running several browsers (Chrome and
# Safari, each with tabs). Token displays keep the gateway default; the global cap stays.
_LAN_SESSIONS_PER_ADDRESS = 6
_NO_STORE = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
_IMMUTABLE = {**_NO_STORE, "Cache-Control": "public, max-age=31536000, immutable"}
_FRAME_STATUS = {"not_found": 404, "unavailable": 503, "throttled": 429}
_FRAME_HEADERS = {
    **_NO_STORE,
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'; sandbox",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Referrer-Policy": "no-referrer",
}
_ACTIVATION_HEADERS = {
    **_NO_STORE,
    "Content-Security-Policy": "default-src 'none'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
    # A no-referrer form submits Origin: null in Chromium. Keep same-origin validation.
    "Referrer-Policy": "same-origin",
}
_DENIED_PAGE = """<!doctype html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<title>Panel access denied</title>
<main>
  <h1>Panel access denied</h1>
  <p>This connection is outside the allowed network or device list.</p>
  <p>Connect to your home network and try again.</p>
</main>
</html>
"""
_ACTIVATION_FORM = """<!doctype html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Activate panel</title>
<main>
  <h1>Activate panel</h1>
  {feedback}
  <form method="post" action="/activate" autocomplete="off">
    <label for="token">Display token</label>
    <input required id="token" name="token" type="password" maxlength="43" autocapitalize="none" spellcheck="false">
    <button>Activate</button>
  </form>
</main>
</html>
"""


def _setting(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise ConfigError(f"{name} is required")
    return value


def _mount(name: str) -> Path:
    path = Path(_setting(name))
    if not path.is_absolute():
        raise ConfigError(f"{name} must be an absolute path")
    try:
        return path.resolve(strict=True)
    except (OSError, RuntimeError, ValueError):
        raise ConfigError(f"{name} could not be resolved") from None


def _json_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate JSON key")
    return result


def _private_json(name: str, dist: Path) -> object:
    path = _mount(name)
    if path.is_relative_to(dist) or not path.is_file():
        raise ConfigError(f"{name} must be a private file outside client dist")
    try:
        with path.open(encoding="utf-8") as file:
            return json.load(file, object_pairs_hook=_json_object)
    except (OSError, ValueError, RecursionError):
        raise ConfigError(f"{name} must be readable JSON") from None


def _display_identities(data: object, *, lan: bool = False) -> dict[str, DisplayIdentity]:
    if not isinstance(data, dict) or not data:
        raise ConfigError("PANEL_DISPLAYS_FILE must map display credentials to display IDs")
    displays: dict[str, DisplayIdentity] = {}
    ids: set[str] = set()
    for credential, display_id in data.items():
        if not lan and not _DIGEST.fullmatch(credential):
            raise ConfigError("invalid display digest or ID in PANEL_DISPLAYS_FILE")
        if not isinstance(display_id, str) or not _DISPLAY_ID.fullmatch(display_id):
            raise ConfigError("invalid display digest or ID in PANEL_DISPLAYS_FILE")
        if display_id in ids:
            raise ConfigError("duplicate display ID in PANEL_DISPLAYS_FILE")
        ids.add(display_id)
        displays[credential] = DisplayIdentity(display_id, "everyday")
    return displays


def _client_file(path: Path) -> Path | None:
    try:
        if path.resolve(strict=True) == path and path.is_file():
            return path
    except (OSError, RuntimeError):
        pass
    return None


def _file_response(path: Path, media_type: str | None = None, *, immutable: bool = False) -> FileResponse:
    if _client_file(path) is None:
        raise HTTPException(status_code=404, headers=_NO_STORE)
    return FileResponse(path, media_type=media_type, headers=_IMMUTABLE if immutable else _NO_STORE)


class _CameraGateway(Gateway):
    """The gateway plus the Home camera still lifecycle. Built only by the LAN opt-in.

    One reader, one broker and one demand table serve every display. The hooks below
    are the ones :mod:`panel_gateway.camera_views` asks its mount to invoke.
    """

    def __init__(
        self, config: GatewayConfig, transport: Transport, calendar_fetcher: CalendarFetcher, stills: CameraStills,
    ) -> None:
        from panel_gateway.camera_views import CameraViews

        super().__init__(config, transport=transport, calendar_fetcher=calendar_fetcher)
        self.stills = stills
        self.views: CameraViews = CameraViews(self, stills)

    async def start(self) -> None:
        await super().start()
        self.views.attach()

    async def stop(self) -> None:
        self.views.close()
        try:
            await self.stills.close()
        finally:
            await super().stop()

    async def refresh_scope(self) -> None:
        # A view change has cleared the old epoch; drop its demand before any scope await.
        self.views.upstream_changed()  # the listener form of refresh(): it never raises
        await super().refresh_scope()

    def project(self, view_id: str) -> dict[str, Any]:
        # Every snapshot takes a new epoch before it projects.
        self.views.upstream_changed()
        return super().project(view_id)

    def watched(self, ws: WebSocket) -> WebSocket:
        """``ws`` for :meth:`handle`, revoking its display's demand the moment it ends."""

        async def receive() -> Message:
            try:
                message = await ws.receive()
            except BaseException:
                self._ended(watched, gone=False)  # a cancelled or failed read: the session decides
                raise
            if message["type"] == "websocket.disconnect":
                self._ended(watched, gone=True)
            return message

        async def send(message: Message) -> None:
            if message["type"] == "websocket.close":
                self._ended(watched, gone=True)
            try:
                await ws.send(message)
            except BaseException:
                self._ended(watched, gone=True)
                raise

        watched = WebSocket(ws.scope, receive, send)
        return watched

    def _ended(self, ws: WebSocket, *, gone: bool) -> None:
        for session in self._sessions:
            if session.ws is ws:
                if gone:
                    # Before the session awaits its task cleanup, so no request in
                    # that gap can renew demand or start a queued read for it.
                    session._closed = True
                self.views.leave(session)
                return


def _music_origin(config: GatewayConfig) -> str | None:
    """A deployment pin for an optional, wall-only Music Assistant subview."""
    origin = os.environ.get("PANEL_MUSIC_ORIGIN", "")
    if not origin:
        return None
    if (
        not config.card_actions or origin in config.allowed_origins or len(origin) > 261
        or not re.fullmatch(r"https://(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", origin)
    ):
        raise ConfigError("PANEL_MUSIC_ORIGIN requires card actions and an independent HTTPS origin")
    return origin


def _opt_in(name: str) -> bool:
    value = os.environ.get(name, "")
    if value in ("", "0"):
        return False
    if value != "1":
        raise ConfigError(f"{name} must be 1 or 0")
    return True


def _camera_gateway(config: GatewayConfig, transport: Transport, calendar_fetcher: CalendarFetcher) -> Gateway:
    """The opted-in gateway: the existing HA camera proxy reader behind the existing broker."""
    try:
        import panel_gateway.camera_http  # noqa: F401 - the routes must be mountable too
        from panel_gateway.camera_reader import CameraReader
        from panel_gateway.camera_stills import CameraStills, home_cameras
        from panel_gateway.stills import StillCache
    except ImportError:
        raise ConfigError("PANEL_CAMERA_STILLS needs the camera modules, which this build lacks") from None
    try:
        cameras = home_cameras(config.policy)
        if not cameras:
            raise ValueError
        # The reader accepts only these policy entities and the configured HA authority.
        reader = CameraReader(config.ha_url, config.ha_token, frozenset(cameras.values()))
        return _CameraGateway(config, transport, calendar_fetcher, CameraStills(config.policy, reader, StillCache()))
    except (ImportError, PolicyError, ValueError):
        raise ConfigError("PANEL_CAMERA_STILLS requires valid Home camera bindings") from None


def _mount_camera_video(app: FastAPI, gateway: _CameraGateway) -> None:
    try:
        from panel_gateway.camera_video import CameraVideoReader
        from panel_gateway.camera_video_http import MAX_CHUNK, mount_camera_video
    except ImportError:
        raise ConfigError("PANEL_CAMERA_VIDEO needs the video modules, which this build lacks") from None

    config = gateway.config

    class VideoSource:
        def stream(self, entity: str) -> AsyncIterator[bytes]:
            # Resolve the server credential at each authorized stream open.
            reader = CameraVideoReader(config.ha_url, config.ha_token(), max_segment_bytes=MAX_CHUNK)
            return reader.stream(entity)

    source = VideoSource()
    if _opt_in("PANEL_CAMERA_WALL"):
        from panel_gateway.camera_stills import home_cameras
        from panel_gateway.camera_wall import CameraWall

        cameras = home_cameras(config.policy)
        if len(cameras) != 9:
            raise ConfigError("PANEL_CAMERA_WALL requires nine Home cameras")
        keys = {entity: key for key, entity in cameras.items()}
        wall = CameraWall(source.stream, gateway.upstream.controllable, lambda entity: gateway.stills.get(keys[entity]))
        mount_camera_video(app, gateway, gateway.views, source, wall=wall)
    else:
        mount_camera_video(app, gateway, gateway.views, source)


def _note_locks(policy: Policy) -> None:
    """One startup line of counts. A lock without its helper reads Locked while an unlock is pending."""
    from panel_gateway.connected import home_lock_counts

    bound, helped, wanted = home_lock_counts(policy)
    # Nothing configures the gateway's own loggers, so only the web server's reaches the pod log.
    logging.getLogger("uvicorn.error").log(
        logging.INFO if bound == helped == wanted else logging.WARNING,
        "Home locks: %d bound, %d with a pending helper", bound, helped,
    )


def _chime_displays(identities: Mapping[str, DisplayIdentity]) -> frozenset[str]:
    """The displays that sound a kitchen timer without anyone turning that on, by their address."""
    raw = os.environ.get("PANEL_CHIME_ADDRESSES", "")
    if not raw:
        return frozenset()
    addresses = raw.split(",")
    try:
        if len({IPv4Address(address) for address in addresses}) != len(addresses):
            raise ValueError
    except ValueError:
        raise ConfigError("PANEL_CHIME_ADDRESSES must be exact IPv4 addresses with commas between them") from None
    found = frozenset(
        identity.display_id for address in addresses
        if (identity := identities.get(address)) is not None and identity.profile_id == "lan-room-controls"
    )
    # Only a control display rings. A moved screen must not stop the panel from starting, but it must be seen.
    logging.getLogger("uvicorn.error").log(
        logging.INFO if len(found) == len(addresses) else logging.WARNING,
        "Timer chime: on from the start on %d of %d displays", len(found), len(addresses),
    )
    return found


def _chime_tracker() -> str | None:
    """The device tracker of the kitchen display. Its address decides, so a new lease moves the chime with it."""
    raw = os.environ.get("PANEL_CHIME_TRACKER", "")
    if raw and re.fullmatch(r"device_tracker\.[a-z0-9_]{1,200}", raw) is None:
        raise ConfigError("PANEL_CHIME_TRACKER must be one device_tracker entity")
    return raw or None


def _configured_gateway(dist: Path) -> tuple[Gateway, bool]:
    from panel_gateway.connected import load_policy

    origin = _setting("PANEL_ORIGIN")
    try:
        if not _HTTPS_ORIGIN.fullmatch(origin) or urlsplit(origin).port == 443:
            raise ValueError
    except ValueError:
        raise ConfigError("PANEL_ORIGIN must be one canonical HTTPS origin") from None

    ha_url = _setting("PANEL_HA_URL")
    try:
        url = urlsplit(ha_url)
        if not url.hostname or url.port == 0 or re.search(r"[^!-~]|[?#@\\]", ha_url):
            raise ValueError
    except ValueError:
        raise ConfigError("PANEL_HA_URL must be a Home Assistant WebSocket URI") from None

    bindings = _private_json("PANEL_BINDINGS_FILE", dist)
    try:
        policy = load_policy(bindings)
    except (PolicyError, ValueError):
        raise ConfigError("PANEL_BINDINGS_FILE contains invalid connected bindings") from None
    if "everyday" not in policy.profiles or policy.actions or policy.profiles["everyday"].actions:
        raise ConfigError("connected policy must have a read-only everyday profile")

    mode = os.environ.get("PANEL_ADMISSION", "token")
    if mode not in ("lan", "token"):
        raise ConfigError("unknown PANEL_ADMISSION")
    stills = _opt_in("PANEL_CAMERA_STILLS")
    video = _opt_in("PANEL_CAMERA_VIDEO")
    if _opt_in("PANEL_CAMERA_WALL") and not video:
        raise ConfigError("PANEL_CAMERA_WALL requires PANEL_CAMERA_VIDEO=1")
    if video and (mode != "lan" or not stills):
        raise ConfigError("PANEL_CAMERA_VIDEO requires PANEL_ADMISSION=lan and PANEL_CAMERA_STILLS=1")
    if stills and mode != "lan":
        raise ConfigError("PANEL_CAMERA_STILLS requires PANEL_ADMISSION=lan")
    displays = _display_identities(_private_json("PANEL_DISPLAYS_FILE", dist), lan=mode == "lan")
    controls = None
    if "PANEL_CONTROLS_FILE" in os.environ:
        from panel_gateway.lan_controls import compile_lan_controls

        if mode != "lan":
            raise ConfigError("PANEL_CONTROLS_FILE requires PANEL_ADMISSION=lan")
        marker = _client_file(dist / ".room-controls")
        try:
            if marker is None or marker.read_bytes() != b"1":
                raise ConfigError("PANEL_CONTROLS_FILE requires the controls client")
        except OSError:
            raise ConfigError("PANEL_CONTROLS_FILE requires the controls client") from None
        document = _private_json("PANEL_CONTROLS_FILE", dist)
        try:
            if not isinstance(document, dict):
                raise PolicyError("controls_shape")
            controls = compile_lan_controls(
                bindings, displays, document, garage_stop=_opt_in("PANEL_GARAGE_STOP"),
                room_details=_opt_in("PANEL_ROOM_DETAILS"),
            )
        except (PolicyError, ValueError):
            raise ConfigError("PANEL_CONTROLS_FILE contains invalid grants") from None
        policy = controls.policy
    _note_locks(policy)
    config = GatewayConfig(
        policy=policy,
        displays=displays if mode == "token" else {},
        lan_displays=controls.lan_displays if controls else displays if mode == "lan" else {},
        lan_controls=controls,
        photo_settings=_opt_in("PANEL_PHOTO_SETTINGS"),
        card_actions=_opt_in("PANEL_CARD_ACTIONS"),
        time_views=_opt_in("PANEL_TIME_VIEWS"),
        chime_displays=_chime_displays(controls.lan_displays if controls else {}),
        chime_tracker=_chime_tracker(),
        allowed_origins=frozenset({origin}),
        ha_url=ha_url,
        ha_token=env_token("PANEL_HA_TOKEN"),
        board_url=os.environ.get("PANEL_BOARD_URL", ""),
        board_token=env_token("PANEL_BOARD_TOKEN"),
        limits=Limits(max_sessions_per_display=_LAN_SESSIONS_PER_ADDRESS) if mode == "lan" else Limits(),
    )
    transport = WebSocketsTransport(
        max_size=config.limits.max_upstream_message_bytes,
        open_timeout=config.limits.attempt_timeout,
    )
    calendar_fetcher = HttpCalendarFetcher(config.ha_url, config.ha_token)
    if stills:
        return _camera_gateway(config, transport, calendar_fetcher), video
    return Gateway(config, transport=transport, calendar_fetcher=calendar_fetcher), False


async def _form_token(request: Request) -> str | None:
    media_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if media_type != "application/x-www-form-urlencoded":
        return None
    body = bytearray()
    try:
        async for chunk in request.stream():
            if len(body) + len(chunk) > _TOKEN_FORM_BYTES:
                return None
            body.extend(chunk)
    except ClientDisconnect:
        return None
    match = _TOKEN_FORM.fullmatch(body)
    return match[1].decode("ascii") if match else None


def _accepts_gzip(request: Request) -> bool:
    for header in request.headers.getlist("accept-encoding"):
        for token in header.lower().split(","):
            coding, separator, params = token.strip().partition(";")
            if coding.strip() != "gzip":
                continue
            if not separator:
                return True
            quality = re.fullmatch(r"\s*q\s*=\s*(0(?:\.[0-9]{0,3})?|1(?:\.0{0,3})?)", params)
            return bool(quality and float(quality[1]) > 0)
    return False


def create_app() -> FastAPI:
    """ASGI factory. The gateway starts its upstream connection during lifespan."""
    dist = _mount("PANEL_DIST_DIR")
    assets = dist / "assets"
    if (
        _client_file(dist / "index.html") is None
        or _client_file(dist / "version.json") is None
        or not assets.is_dir()
        or assets.is_symlink()
        or not any(_ASSET.fullmatch(path.name) and _client_file(path) for path in assets.iterdir())
    ):
        raise ConfigError("PANEL_DIST_DIR must contain the built Panel client")
    gateway, video = _configured_gateway(dist)
    # Compress the small immutable distribution once per process. Never mix
    # private responses, dynamic data or a user-supplied path into this cache.
    compressed = {
        path.name: gzip.compress(path.read_bytes(), compresslevel=6, mtime=0)
        for path in assets.iterdir()
        if path.suffix in (".js", ".css") and _ASSET.fullmatch(path.name) and _client_file(path)
    }
    config = gateway.config
    music_origin = _music_origin(config)
    frame = PhotoFrame(gateway, FrameReader(config.ha_url))
    # Published art has its own cache, budgets and worker; it does not need the photo publisher.
    art = ArtFrame(
        gateway, ArtReader(config.ha_url, token=config.ha_token), hidden=lambda: hidden_art(gateway.upstream.card_attributes),
    )
    # The Front Yard artwork: two pinned HA uploads, its own byte limit, cache and worker.
    yard = YardFrame(gateway, YardReader(config.ha_url))

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        await gateway.start()
        try:
            yield
        finally:
            frame.close()
            art.close()
            yard.close()
            await gateway.stop()

    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None, redirect_slashes=False, lifespan=lifespan)

    def recognized(request: Request) -> bool:
        if config.lan_displays:
            return config.via_ingress(request.headers.getlist("x-forwarded-for")) is not None
        token = request.cookies.get(SESSION_COOKIE, "")
        return len(token) == 43 and token_digest(token) in config.displays

    def display_profile(request: Request) -> str | None:
        if not recognized(request):
            return None
        if config.lan_displays:
            identity = config.via_ingress(request.headers.getlist("x-forwarded-for"))
        else:
            identity = config.displays.get(token_digest(request.cookies.get(SESSION_COOKIE, "")))
        if identity is None:
            return None
        # The opt-in profile has exactly the same read scope. The media readers
        # still check the original everyday profile and its unmodified views.
        if config.lan_controls is not None and identity in config.lan_controls.lan_displays.values():
            return "everyday"
        return identity.profile_id

    def frame_refusal(request: Request, source: PhotoFrame | ArtFrame | YardFrame) -> int | None:
        """A same-origin, admitted, source-permitted read of no caller-chosen path, or a status."""
        if request.method != "GET":
            return 405
        if request.scope.get("query_string") or request.headers.getlist("transfer-encoding"):
            return 400
        if request.headers.getlist("content-length") not in ([], ["0"]):
            return 400
        # A custom header forces a CORS preflight that is never answered, so no other
        # origin can send this request from a browser; Fetch Metadata and Origin, when
        # present, must agree. No CORS header is ever sent.
        if request.headers.getlist("x-panel-frame") != ["1"]:
            return 403
        site = request.headers.getlist("sec-fetch-site")
        origin = request.headers.getlist("origin")
        if site not in ([], ["same-origin"]) or (origin and (len(origin) != 1 or origin[0] not in config.allowed_origins)):
            return 403
        profile = display_profile(request)
        if profile is None or not source.permits(profile):
            return 403
        return None

    def still_route(source: PhotoFrame | ArtFrame | YardFrame) -> Callable[[Request], Awaitable[Response]]:
        async def still(request: Request) -> Response:
            refusal = frame_refusal(request, source)
            if refusal is not None:
                if refusal == 403 and source.deny() == "throttled":
                    refusal = 429
                headers = {**_FRAME_HEADERS, "Allow": "GET"} if refusal == 405 else _FRAME_HEADERS
                return Response(status_code=refusal, headers=headers)
            try:
                data = await source.get(request.path_params.get("revision", ""))
            except FrameError as err:
                return Response(status_code=_FRAME_STATUS.get(err.reason, 404), headers=_FRAME_HEADERS)
            return Response(data, media_type="image/jpeg", headers=_FRAME_HEADERS)

        return still

    # The LAN ingress already routes /assets/. These dynamic subroutes always
    # check admission and send no-store, unlike the immutable build. All run the
    # same checks; each source keeps its own budgets. Yard names are day and dusk.
    for prefix, source in (("frame", frame), ("art", art), ("yard", yard)):
        app.add_api_route(
            f"/assets/{prefix}/{{revision}}", still_route(source), include_in_schema=False,
            methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        )

    @app.get("/assets/rating/{source}/{score}", include_in_schema=False)
    async def rating(source: str, score: str, request: Request) -> Response:
        """A fixed picture of this build. It says nothing about the house, so it spends no picture budget."""
        logo = rating_logo(source, score) if recognized(request) else None
        if logo is None:
            raise HTTPException(status_code=404 if recognized(request) else 403, headers=_NO_STORE)
        return Response(logo, media_type="image/png", headers={
            "Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff",
        })

    if config.card_actions:
        from panel_gateway import (
            board_actions,
            board_orders,
            calendar_actions,
            climate_actions,
            countdown_actions,
            health_actions,
            lunch_actions,
            movie_actions,
            music_actions,
            notice_actions,
            timer_actions,
        )
        from panel_gateway.calendar_feed import calendar_sources
        from panel_gateway.card_http import mount_card_actions

        mount_card_actions(app, gateway, {
            "board": board_orders.for_home(gateway.config.policy, gateway.keeper) if gateway.keeper else board_actions.for_home(gateway.config.policy),
            "calendar": calendar_actions.for_home(
                calendar_sources(gateway.config.policy), gateway.calendar._fetcher if gateway.calendar else None,
            ),
            "climate": climate_actions, "countdown": countdown_actions,
            "health": health_actions.for_home(repair=_opt_in("PANEL_HEALTH_REPAIR")), "lunch": lunch_actions, "music": music_actions,
            "movie": movie_actions, "notice": notice_actions, "timer": timer_actions,
        }, music_origin=music_origin)
    if config.photo_settings:
        from panel_gateway.photo_http import mount_photo_settings

        mount_photo_settings(app, gateway)
    if config.lan_displays:
        from panel_gateway.room_history import mount_room_history
        from panel_gateway.state_history import HttpStateReader

        mount_room_history(app, gateway, HttpStateReader(config.ha_url, config.ha_token))

    @app.head("/session")
    async def session_status(request: Request) -> Response:
        return Response(status_code=204 if recognized(request) else 401, headers=_NO_STORE)

    @app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
    async def index(request: Request) -> Response:
        # Upgrade rejection hides close codes from browsers. Guide new displays
        # to activation before loading the client or starting a retry loop.
        if not recognized(request):
            if config.lan_displays:
                return HTMLResponse(
                    _DENIED_PAGE,
                    status_code=403,
                    headers={
                        **_NO_STORE,
                        "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'; base-uri 'none'",
                        "Referrer-Policy": "no-referrer",
                    },
                )
            return RedirectResponse("/activate", status_code=303, headers=_NO_STORE)
        response = _file_response(dist / "index.html", "text/html")
        frame_src = "'none'"
        if music_origin:
            from panel_gateway.lan_controls import CONTROL_PROFILE_ID

            identity = config.via_ingress(request.headers.getlist("x-forwarded-for"))
            if identity is not None and identity.profile_id == CONTROL_PROFILE_ID:
                frame_src = music_origin
        response.headers["Content-Security-Policy"] = (
            f"frame-ancestors 'none'; base-uri 'none'; frame-src {frame_src}"
        )
        return response

    @app.api_route("/version.json", methods=["GET", "HEAD"], include_in_schema=False)
    async def version() -> FileResponse:
        return _file_response(dist / "version.json", "application/json")

    @app.api_route("/assets/{name}", methods=["GET", "HEAD"], include_in_schema=False)
    async def asset(name: str, request: Request) -> Response:
        if config.lan_displays and not recognized(request):
            raise HTTPException(status_code=403, headers=_NO_STORE)
        if not _ASSET.fullmatch(name):
            raise HTTPException(status_code=404, headers=_NO_STORE)
        response = _file_response(assets / name, immutable=True)
        if config.lan_displays:
            response.headers["Cache-Control"] = "private, max-age=31536000, immutable"
        if name in compressed:
            response.headers["Vary"] = "Accept-Encoding"
            if "range" not in request.headers and _accepts_gzip(request):
                body = compressed[name]
                return Response(
                    b"" if request.method == "HEAD" else body,
                    headers={
                        **_IMMUTABLE,
                        "Content-Encoding": "gzip",
                        "Content-Length": str(len(body)),
                        "Content-Type": response.headers["content-type"],
                        "Cache-Control": response.headers["cache-control"],
                        "Vary": "Accept-Encoding",
                    },
                )
        return response

    @app.websocket("/ws")
    async def panel_socket(websocket: WebSocket) -> None:
        await gateway.handle(gateway.watched(websocket) if isinstance(gateway, _CameraGateway) else websocket)

    @app.get("/healthz")
    async def healthz() -> JSONResponse:
        status, body = gateway.health()
        return JSONResponse(body, status_code=status, headers=_NO_STORE)

    if isinstance(gateway, _CameraGateway):
        # PANEL_CAMERA_STILLS=1 on LAN admission only: POST /media/cameras sets a
        # display's demand, GET /media/cameras/{key} with X-Panel-Epoch reads one still.
        from panel_gateway.camera_http import mount_camera_http

        mount_camera_http(
            app, gateway, gateway.views, video_enabled=video, wall_enabled=_opt_in("PANEL_CAMERA_WALL")
        )
        if video:
            _mount_camera_video(app, gateway)

    if config.lan_displays:
        return app

    @app.get("/activate")
    async def activation_form() -> HTMLResponse:
        return HTMLResponse(_ACTIVATION_FORM.format(feedback=""), headers=_ACTIVATION_HEADERS)

    @app.post("/activate")
    async def activate(request: Request) -> Response:
        origins = request.headers.getlist("origin")
        if len(origins) != 1 or origins[0] not in config.allowed_origins:
            return Response(status_code=403, headers=_ACTIVATION_HEADERS)
        token = await _form_token(request)
        if token is None or token_digest(token) not in config.displays:
            return HTMLResponse(
                _ACTIVATION_FORM.format(feedback='<p role="alert">Invalid display token.</p>'),
                status_code=403,
                headers=_ACTIVATION_HEADERS,
            )
        response = RedirectResponse("/", status_code=303, headers=_ACTIVATION_HEADERS)
        response.set_cookie(SESSION_COOKIE, token, max_age=31536000, secure=True, httponly=True, samesite="strict")
        return response

    return app
