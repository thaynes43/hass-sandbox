"""Camera reader tests using synthetic bytes and loopback HTTP only."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress

import pytest

from panel_gateway.camera_reader import MAX_CAMERA_BYTES, CameraReader, CameraReadError
from tests.fakes import SYNTHETIC_HA_TOKEN
from tests.harness import async_test

CAMERA = "camera.synthetic_still"
SYNTHETIC_JPEG = b"\xff\xd8\xffsynthetic-jpeg"
SYNTHETIC_PNG = b"\x89PNG\r\n\x1a\nsynthetic-png"


@asynccontextmanager
async def _upstream(
    response: bytes, *, hold_open: bool = False,
) -> AsyncIterator[tuple[str, list[bytes]]]:
    requests: list[bytes] = []
    tasks: list[asyncio.Task[None]] = []

    async def serve_one(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            requests.append(await reader.readuntil(b"\r\n\r\n"))
            writer.write(response)
            await writer.drain()
            if hold_open:
                await reader.read(1)
        finally:
            writer.close()
            with suppress(ConnectionError):
                await writer.wait_closed()

    def on_connect(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        tasks.append(asyncio.create_task(serve_one(reader, writer)))

    server = await asyncio.start_server(on_connect, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        yield f"ws://127.0.0.1:{port}/api/websocket", requests
    finally:
        server.close()
        if tasks:
            await asyncio.wait_for(asyncio.gather(*tasks), 2)
        await server.wait_closed()


def _response(headers: bytes, body: bytes = b"") -> bytes:
    return b"HTTP/1.1 200 OK\r\n" + headers + b"\r\n\r\n" + body


def _camera_reader(ws_url: str, *, timeout: float = 5.0, max_bytes: int = MAX_CAMERA_BYTES) -> CameraReader:
    return CameraReader(ws_url, lambda: SYNTHETIC_HA_TOKEN, frozenset({CAMERA}), timeout=timeout, max_bytes=max_bytes)


@async_test
async def test_exact_get_ignores_environment_proxies_and_reads_a_fresh_credential(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with _upstream(b"") as (proxy_ws, proxy_requests):
        proxy = proxy_ws.removesuffix("/api/websocket").replace("ws://", "http://", 1)
        for key in ("HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy"):
            monkeypatch.setenv(key, proxy)
        for key in ("NO_PROXY", "no_proxy"):
            monkeypatch.setenv(key, "")

        headers = f"Content-Type: image/jpeg\r\nContent-Length: {len(SYNTHETIC_JPEG)}".encode()
        async with _upstream(_response(headers, SYNTHETIC_JPEG), hold_open=True) as (origin, requests):
            credentials = iter((SYNTHETIC_HA_TOKEN, "synthetic-rotated-token"))
            reader = CameraReader(origin, credentials.__next__, frozenset({CAMERA}))
            assert await reader(CAMERA) == SYNTHETIC_JPEG
            assert await reader(CAMERA) == SYNTHETIC_JPEG

        assert len(requests) == 2
        authority = origin.removeprefix("ws://").removesuffix("/api/websocket").encode()
        for request, token in zip(requests, (SYNTHETIC_HA_TOKEN, "synthetic-rotated-token"), strict=True):
            lines = request.split(b"\r\n")
            assert lines[0] == b"GET /api/camera_proxy/camera.synthetic_still HTTP/1.1"
            assert b"Host: " + authority in lines
            assert b"Authorization: Bearer " + token.encode() in lines
            assert b"Cache-Control: no-cache, no-store" in lines
        assert proxy_requests == []


@async_test
async def test_close_delimited_png_may_fill_the_byte_limit() -> None:
    response = _response(b"content-type: Image/PNG", SYNTHETIC_PNG)
    async with _upstream(response) as (origin, _):
        assert await _camera_reader(origin, max_bytes=len(SYNTHETIC_PNG))(CAMERA) == SYNTHETIC_PNG


@async_test
async def test_unapproved_entities_and_bad_credentials_never_connect() -> None:
    async with _upstream(b"") as (origin, requests):
        def token_failure() -> str:
            raise ValueError("synthetic-private-error-detail")

        reader = CameraReader(origin, token_failure, frozenset({CAMERA}))
        for candidate in ("camera.other", CAMERA + "/../other", CAMERA + "?anything=x", CAMERA.upper()):
            with pytest.raises(CameraReadError, match="^entity$"):
                await reader(candidate)
        with pytest.raises(CameraReadError, match="^credential$") as failure:
            await reader(CAMERA)
        assert failure.value.__context__ is None

        reader = CameraReader(origin, lambda: "synthetic\r\nInjected: x", frozenset({CAMERA}))
        with pytest.raises(CameraReadError, match="^credential$"):
            await reader(CAMERA)
        assert requests == []


@async_test
async def test_redirect_does_not_reach_the_target() -> None:
    async with _upstream(b"") as (target_ws, target_requests):
        redirect = target_ws.removesuffix("/api/websocket").replace("ws://", "http://", 1)
        response = f"HTTP/1.1 302 Found\r\nLocation: {redirect}/redirected\r\nContent-Length: 0\r\n\r\n".encode()
        async with _upstream(response) as (origin, requests):
            with pytest.raises(CameraReadError, match="^status$"):
                await _camera_reader(origin)(CAMERA)
            assert len(requests) == 1
        assert target_requests == []


@pytest.mark.parametrize(
    ("headers", "body", "reason"),
    [
        (b"Content-Type: text/html", b"<html>", "content_type"),
        (b"Content-Type: image/jpeg-extra", SYNTHETIC_JPEG, "content_type"),
        (b"Content-Type: image/png", SYNTHETIC_JPEG, "image"),
        (b"Content-Type: image/jpeg\r\nContent-Length: 0", b"", "image"),
        (b"Content-Type: image/jpeg\r\nContent-Length: 999", SYNTHETIC_JPEG, "transport"),
        (b"Content-Type: image/jpeg\r\nContent-Length: +17", SYNTHETIC_JPEG, "response"),
        (b"Content-Type: image/jpeg\r\nContent-Length: 17\r\ncontent-length: 17", SYNTHETIC_JPEG, "response"),
        (b"Content-Type: image/jpeg\r\n Content-Length: 17", SYNTHETIC_JPEG, "response"),
        (b"Content-Type: image/jpeg\r\nContent-Encoding: gzip", SYNTHETIC_JPEG, "encoding"),
        (b"Content-Type: image/jpeg\r\nTransfer-Encoding: chunked", SYNTHETIC_JPEG, "encoding"),
        (b"Content-Type: image/jpeg\r\nX-Filler: " + b"x" * (16 * 1024), SYNTHETIC_JPEG, "transport"),
    ],
)
@async_test
async def test_rejects_invalid_responses(headers: bytes, body: bytes, reason: str) -> None:
    async with _upstream(_response(headers, body)) as (origin, _):
        with pytest.raises(CameraReadError, match=f"^{reason}$"):
            await _camera_reader(origin)(CAMERA)


@async_test
async def test_enforces_byte_limits_for_both_response_framings() -> None:
    headers = f"Content-Type: image/jpeg\r\nContent-Length: {MAX_CAMERA_BYTES + 1}".encode()
    async with _upstream(_response(headers), hold_open=True) as (origin, _):
        with pytest.raises(CameraReadError, match="^size$"):
            await _camera_reader(origin)(CAMERA)

    async with _upstream(_response(b"Content-Type: image/png", SYNTHETIC_PNG)) as (origin, _):
        with pytest.raises(CameraReadError, match="^size$"):
            await _camera_reader(origin, max_bytes=len(SYNTHETIC_PNG) - 1)(CAMERA)


@async_test
async def test_times_out_if_the_peer_stalls_after_headers() -> None:
    headers = b"Content-Type: image/jpeg\r\nContent-Length: 100"
    async with _upstream(_response(headers, SYNTHETIC_JPEG), hold_open=True) as (origin, _):
        with pytest.raises(CameraReadError, match="^timeout$"):
            await _camera_reader(origin, timeout=0.1)(CAMERA)


@pytest.mark.parametrize(
    "url",
    [
        "https://127.0.0.1/api/websocket",
        "ws://name@127.0.0.1/api/websocket",
        "ws://127.0.0.1/api/websocket?",
        "ws://127.0.0.1/api/websocket#private",
        "ws://127.0.0.1\r\nHost:elsewhere/api/websocket",
        "ws://127.0.0.1:0/api/websocket",
        "ws://127.0.0.1:65536/api/websocket",
        "ws://127.0.0.1/elsewhere",
    ],
)
def test_invalid_origins_fail_at_construction(url: str) -> None:
    with pytest.raises(ValueError, match="^camera reader requires the Home Assistant WebSocket URL$"):
        _camera_reader(url)


def test_invalid_allowlist_and_limits_fail_at_construction() -> None:
    origin = "ws://127.0.0.1/api/websocket"
    with pytest.raises(ValueError, match="^camera reader requires exact camera entity IDs$"):
        CameraReader(origin, lambda: SYNTHETIC_HA_TOKEN, frozenset({CAMERA + "/../other"}))
    with pytest.raises(ValueError, match="^camera reader byte limit"):
        _camera_reader(origin, max_bytes=MAX_CAMERA_BYTES + 1)
    with pytest.raises(ValueError, match="^camera reader timeout"):
        _camera_reader(origin, timeout=float("inf"))


@pytest.mark.parametrize("host", ["home..invalid", "a" * 64 + ".invalid", ".invalid"])
def test_malformed_host_rejected_before_transport(host: str) -> None:
    with pytest.raises(ValueError):
        _camera_reader(f"ws://{host}/api/websocket")
