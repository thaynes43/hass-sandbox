"""Read one approved camera still from the configured Home Assistant origin."""

from __future__ import annotations

import asyncio
import math
import re
import ssl
from collections.abc import Callable, Mapping
from typing import ClassVar
from urllib.parse import urlsplit

MAX_CAMERA_BYTES = 4 * 1024 * 1024
_MAX_HEAD_BYTES = 16 * 1024
_MAX_LENGTH_DIGITS = len(str(MAX_CAMERA_BYTES))
_READ_CHUNK_BYTES = 64 * 1024
_WS_URL = re.compile(
    r"(?i:wss?://(?:[a-z0-9._-]+|\[[0-9a-f:.]+\]))(?::[0-9]{1,5})?/api/websocket",
    re.ASCII,
)
_CAMERA_ID = re.compile(r"camera\.[a-z0-9_]{1,248}")
_TOKEN = re.compile(r"[\x21-\x7e]{1,4096}")
_OK_STATUS = re.compile(rb"HTTP/1\.[01] 200 [\x09\x20-\x7e\x80-\xff]*")
_HEADER = re.compile(rb"([!#$%&'*+.^_`|~0-9A-Za-z-]+):([\x09\x20-\x7e\x80-\xff]*)")
_RESPONSE_FIELDS = frozenset({b"content-type", b"content-length", b"content-encoding", b"transfer-encoding"})
_Prefixes = Mapping[bytes, bytes | tuple[bytes, ...]]
_SIGNATURES = {b"image/jpeg": b"\xff\xd8\xff", b"image/png": b"\x89PNG\r\n\x1a\n"}


class CameraReadError(Exception):
    """An unavailable still. The message is a fixed reason safe to expose."""


class CameraReader:
    """Fetch fresh JPEG or PNG bytes via the HA camera proxy for one exact entity.

    HTTP and verified HTTPS use a one-shot direct connection pinned to the configured
    WebSocket authority. The timeout covers connect, TLS, write, and response read.
    Bodies must use identity encoding with Content-Length or end at connection close.
    The caller owns image decoding and display authorization.
    """

    # The most ``max_bytes`` may be. Only a subclass with its own approved source raises it.
    _max_bytes_ceiling: ClassVar[int] = MAX_CAMERA_BYTES

    def __init__(
        self,
        ws_url: str,
        token: Callable[[], str],
        entities: frozenset[str],
        *,
        timeout: float = 5.0,
        max_bytes: int = MAX_CAMERA_BYTES,
    ) -> None:
        if not _WS_URL.fullmatch(ws_url):
            raise ValueError("camera reader requires the Home Assistant WebSocket URL")
        try:
            url = urlsplit(ws_url)
            port = url.port
        except ValueError:
            raise ValueError("camera reader requires the Home Assistant WebSocket URL") from None
        host = url.hostname
        if host is None or port == 0:
            raise ValueError("camera reader requires the Home Assistant WebSocket URL")
        if ":" not in host:
            labels = host.removesuffix(".").split(".")
            if len(host) > 254 or any(not label or len(label) > 63 for label in labels):
                raise ValueError("invalid camera reader host")
        if any(not _CAMERA_ID.fullmatch(entity) for entity in entities):
            raise ValueError("camera reader requires exact camera entity IDs")
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("camera reader timeout must be positive and finite")
        if not 1 <= max_bytes <= self._max_bytes_ceiling:
            raise ValueError("camera reader byte limit is outside its allowed range")

        self._ssl: ssl.SSLContext | None = None
        if url.scheme == "wss":
            self._ssl = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            self._ssl.load_default_certs()
        self._host = host
        self._port = port or (443 if self._ssl is not None else 80)
        self._authority = url.netloc
        self._token = token
        self._entities = frozenset(entities)
        self._timeout = timeout
        self._max_bytes = max_bytes

    async def __call__(self, entity_id: str) -> bytes:
        if entity_id not in self._entities:
            raise CameraReadError("entity")
        try:
            async with asyncio.timeout(self._timeout):
                return await self._fetch(self._request(entity_id))
        except TimeoutError:
            reason = "timeout"
        except (OSError, EOFError, UnicodeError, asyncio.LimitOverrunError):
            reason = "transport"
        except CameraReadError as exc:
            reason = str(exc)
        # Keep transport frames and their request data out of the exposed traceback.
        raise CameraReadError(reason)

    def _credential(self) -> str:
        try:
            token = self._token()
        except Exception:  # noqa: BLE001 - a credential provider can fail with private details
            token = ""
        if not isinstance(token, str) or not _TOKEN.fullmatch(token):
            raise CameraReadError("credential")
        return token

    def _request(self, entity_id: str) -> bytes:
        return (
            f"GET /api/camera_proxy/{entity_id} HTTP/1.1\r\n"
            f"Host: {self._authority}\r\nAuthorization: Bearer {self._credential()}\r\n"
            "Accept: image/jpeg, image/png\r\nAccept-Encoding: identity\r\n"
            "Cache-Control: no-cache, no-store\r\nConnection: close\r\n\r\n"
        ).encode("ascii")

    async def _fetch(self, request: bytes, *, signatures: _Prefixes = _SIGNATURES) -> bytes:
        reader, writer = await asyncio.open_connection(
            self._host,
            self._port,
            ssl=self._ssl,
            limit=_MAX_HEAD_BYTES,
        )
        try:
            writer.write(request)
            await writer.drain()
            return await self._read_image(reader, signatures)
        finally:
            # This connection is never reused. Tear it down without waiting on the peer.
            writer.transport.abort()

    async def _read_image(self, reader: asyncio.StreamReader, signatures: _Prefixes) -> bytes:
        head = await reader.readuntil(b"\r\n\r\n")
        if len(head) > _MAX_HEAD_BYTES:
            raise CameraReadError("response")
        status, *fields = head[:-4].split(b"\r\n")
        if not _OK_STATUS.fullmatch(status):
            raise CameraReadError("missing" if status[8:13] == b" 404 " else "status")
        headers: dict[bytes, bytes] = {}
        for field in fields:
            match = _HEADER.fullmatch(field)
            if match is None:
                raise CameraReadError("response")
            name, value = match.groups()
            name = name.lower()
            if name in _RESPONSE_FIELDS:
                if name in headers:
                    raise CameraReadError("response")
                headers[name] = value.strip().lower()
        if b"transfer-encoding" in headers or headers.get(b"content-encoding", b"identity") != b"identity":
            raise CameraReadError("encoding")
        signature = signatures.get(headers.get(b"content-type", b""))
        if signature is None:
            raise CameraReadError("content_type")

        length = headers.get(b"content-length")
        if length is None:
            body = await self._read_to_close(reader)
        else:
            if not length.isdigit():
                raise CameraReadError("response")
            length = length.lstrip(b"0") or b"0"
            if len(length) > _MAX_LENGTH_DIGITS or (size := int(length)) > self._max_bytes:
                raise CameraReadError("size")
            body = await reader.readexactly(size)
        if not body.startswith(signature):
            raise CameraReadError("image")
        return body

    async def _read_to_close(self, reader: asyncio.StreamReader) -> bytes:
        body = bytearray()
        while chunk := await reader.read(min(_READ_CHUNK_BYTES, self._max_bytes + 1 - len(body))):
            body.extend(chunk)
            if len(body) > self._max_bytes:
                raise CameraReadError("size")
        return bytes(body)
