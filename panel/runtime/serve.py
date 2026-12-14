"""Serve an explicitly provisioned, read-only connected Panel."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request, WebSocket
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    Response,
)
from panel.runtime.activation import STYLE, render_activation
from panel_gateway.config import (
    ConfigError,
    DisplayIdentity,
    GatewayConfig,
    env_token,
)
from panel_gateway.gateway import SESSION_COOKIE, Gateway
from panel_gateway.policy import PolicyError
from panel_gateway.transport import WebSocketsTransport
from starlette.requests import ClientDisconnect

from panel.runtime.pairing import SESSION_SECONDS, Pairing

_DISPLAY_ID = re.compile(r"[A-Za-z0-9._:-]{1,64}")
_DIGEST = re.compile(r"[a-f0-9]{64}")
_HTTPS_ORIGIN = re.compile(r"https://[a-z0-9][a-z0-9.-]*(?::[1-9][0-9]{0,4})?")
_ASSET = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*-[A-Za-z0-9_-]{8}\.(?:js|css|woff2?|png|jpe?g|webp|avif|svg)")
_TOKEN_FORM = re.compile(rb"token=([A-Za-z0-9_-]{43})")
_CODE_FORM = re.compile(rb"code=([0-9]{6})")
_STYLE_HASH = base64.b64encode(hashlib.sha256(STYLE.encode()).digest()).decode()
_TOKEN_FORM_BYTES = len(b"token=") + 43
_NO_STORE = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
_IMMUTABLE = {**_NO_STORE, "Cache-Control": "public, max-age=31536000, immutable"}
_ACTIVATION_HEADERS = {
    **_NO_STORE,
    "Content-Security-Policy": (
        "default-src 'none'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'; "
        f"style-src 'sha256-{_STYLE_HASH}'"
    ),
    # A no-referrer form submits Origin: null in Chromium. Keep same-origin validation.
    "Referrer-Policy": "same-origin",
}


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


def _display_identities(data: object) -> dict[str, DisplayIdentity]:
    if not isinstance(data, dict) or not data:
        raise ConfigError("PANEL_DISPLAYS_FILE must map token digests to display IDs")
    displays: dict[str, DisplayIdentity] = {}
    ids: set[str] = set()
    for digest, display_id in data.items():
        if not _DIGEST.fullmatch(digest) or not isinstance(display_id, str) or not _DISPLAY_ID.fullmatch(display_id):
            raise ConfigError("invalid display digest or ID in PANEL_DISPLAYS_FILE")
        if display_id in ids:
            raise ConfigError("duplicate display ID in PANEL_DISPLAYS_FILE")
        ids.add(display_id)
        displays[digest] = DisplayIdentity(display_id, "everyday")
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


def _configured_gateway(dist: Path) -> tuple[Gateway, Pairing | None]:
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

    displays = _display_identities(_private_json("PANEL_DISPLAYS_FILE", dist))
    pairing = None
    if "PANEL_PAIRING_KEY" in os.environ or "PANEL_PAIRING_MANAGER" in os.environ:
        pairing = Pairing(displays, _setting("PANEL_PAIRING_MANAGER"), _setting("PANEL_PAIRING_KEY"))
    config = GatewayConfig(
        policy=policy,
        displays=displays,
        paired_display=pairing.resolve if pairing else None,
        allowed_origins=frozenset({origin}),
        ha_url=ha_url,
        ha_token=env_token("PANEL_HA_TOKEN"),
    )
    transport = WebSocketsTransport(
        max_size=config.limits.max_upstream_message_bytes,
        open_timeout=config.limits.attempt_timeout,
    )
    return Gateway(config, transport=transport), pairing


async def _form(request: Request) -> bytes:
    media_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if media_type != "application/x-www-form-urlencoded":
        return b""
    body = bytearray()
    try:
        async for chunk in request.stream():
            if len(body) + len(chunk) > _TOKEN_FORM_BYTES:
                return b""
            body.extend(chunk)
    except ClientDisconnect:
        return b""
    return bytes(body)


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
    gateway, pairing = _configured_gateway(dist)
    config = gateway.config

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        await gateway.start()
        try:
            yield
        finally:
            await gateway.stop()

    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None, redirect_slashes=False, lifespan=lifespan)

    def recognized(request: Request) -> bool:
        token = request.cookies.get(SESSION_COOKIE, "")
        return 0 < len(token) <= 256 and config.resolve_display(token) is not None

    @app.head("/session")
    async def session_status(request: Request) -> Response:
        return Response(status_code=204 if recognized(request) else 401, headers=_NO_STORE)

    @app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
    async def index(request: Request) -> Response:
        # Upgrade rejection hides close codes from browsers. Guide new displays
        # to activation before loading the client or starting a retry loop.
        if not recognized(request):
            return RedirectResponse("/activate", status_code=303, headers=_NO_STORE)
        return _file_response(dist / "index.html", "text/html")

    @app.api_route("/version.json", methods=["GET", "HEAD"], include_in_schema=False)
    async def version() -> FileResponse:
        return _file_response(dist / "version.json", "application/json")

    @app.api_route("/assets/{name}", methods=["GET", "HEAD"], include_in_schema=False)
    async def asset(name: str) -> FileResponse:
        if not _ASSET.fullmatch(name):
            raise HTTPException(status_code=404, headers=_NO_STORE)
        return _file_response(assets / name, immutable=True)

    @app.websocket("/ws")
    async def panel_socket(websocket: WebSocket) -> None:
        await gateway.handle(websocket)

    @app.get("/healthz")
    async def healthz() -> JSONResponse:
        status, body = gateway.health()
        return JSONResponse(body, status_code=status, headers=_NO_STORE)

    def page(request: Request, *, error: bool = False, code: str | None = None) -> HTMLResponse:
        if pairing is None:
            mode = "legacy"
        elif pairing.manages(request.cookies.get(SESSION_COOKIE, "")):
            mode = "manager"
        else:
            mode = "paired" if recognized(request) else "display"
        return HTMLResponse(
            render_activation(mode=mode, error=error, code=code),
            status_code=403 if error else 200,
            headers=_ACTIVATION_HEADERS,
        )

    @app.get("/activate")
    async def activation_form(request: Request) -> HTMLResponse:
        return page(request)

    @app.post("/activate")
    async def activate(request: Request) -> Response:
        origins = request.headers.getlist("origin")
        if len(origins) != 1 or origins[0] not in config.allowed_origins:
            return Response(status_code=403, headers=_ACTIVATION_HEADERS)
        body = await _form(request)
        if body == b"create=1" and pairing and pairing.manages(request.cookies.get(SESSION_COOKIE, "")):
            return page(request, code=pairing.invite())

        token: str | None = None
        if match := _TOKEN_FORM.fullmatch(body):
            candidate = match[1].decode("ascii")
            if config.resolve_display(candidate) is not None:
                token = candidate
        elif pairing and not recognized(request) and (match := _CODE_FORM.fullmatch(body)):
            token = pairing.redeem(match[1].decode("ascii"))
        if token is None:
            return page(request, error=True)
        response = RedirectResponse("/", status_code=303, headers=_ACTIVATION_HEADERS)
        response.set_cookie(SESSION_COOKIE, token, max_age=SESSION_SECONDS, secure=True, httponly=True, samesite="strict")
        return response

    return app
