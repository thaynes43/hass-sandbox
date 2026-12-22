"""Read one Home Assistant camera as H.264 fragmented MP4, server side only (OP1335).

Home Assistant already remuxes each camera entity to HLS with fMP4 segments. This reader
asks it for that stream over one short-lived authenticated WebSocket of its own, then
follows the stream with plain bounded ``GET`` requests to the same origin: the master
playlist, the media playlist, ``init.mp4`` and each complete segment. Nothing is
transcoded and no part of the gateway's long-lived upstream connection is touched.

Every address is built here from the configured origin, the stream path Home Assistant
returned in its exact published shape, and a sequence number. No value a browser sends is
ever an origin, a path, a URL or a credential, and the long-lived token goes to the
WebSocket alone. The caller owns authorization and passes one trusted camera entity.

Every failure, whatever its cause, is the same :class:`VideoError`, which carries no
detail. This module logs nothing, and it silences the WebSocket client it opens.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import re
import ssl
import zlib
from collections.abc import AsyncGenerator, Awaitable, Callable, Iterator
from typing import Any, NamedTuple
from urllib.parse import urlsplit

from websockets.asyncio.client import connect

__all__ = ["MAX_SEGMENT_BYTES", "CameraVideoReader", "VideoError"]

MAX_SEGMENT_BYTES = 16 * 1024 * 1024
_MAX_INIT_BYTES = 256 * 1024
_MAX_PLAYLIST_BYTES = 64 * 1024
_MAX_HEAD_BYTES = 16 * 1024
_MAX_WS_BYTES = 16 * 1024
_MAX_PLAYLIST_LINES = 512
_MAX_LISTED_SEGMENTS = 32
# Home Assistant's MAX_SEGMENTS is the size of the deque used to serve init.mp4.
_HA_RETAINED_SEGMENTS = 5
_MAX_LENGTH_DIGITS = 12
_READ_CHUNK_BYTES = 64 * 1024
_MAX_TARGET_SECONDS = 60
# A playlist is reloaded no sooner than the newest segment's own duration (half the
# target duration capped at one second when nothing was new), and never outside these bounds.
_MIN_POLL_SECONDS = 0.5
_MAX_POLL_SECONDS = 10.0

_WS_URL = re.compile(
    r"(?i:wss?://(?:[a-z0-9._-]+|\[[0-9a-f:.]+\]))(?::[0-9]{1,5})?/api/websocket",
    re.ASCII,
)
_CAMERA_ID = re.compile(r"camera\.[a-z0-9_]{1,248}")
_TOKEN = re.compile(r"[\x21-\x7e]{1,4096}")
# The exact shape Home Assistant publishes: ``secrets.token_hex()`` under ``/api/hls``.
_MASTER_URL = re.compile(r"/api/hls/([0-9a-f]{32,128})/master_playlist\.m3u8")
_HLS_PATH = re.compile(
    r"/api/hls/[0-9a-f]{32,128}/"
    r"(?:master_playlist\.m3u8|playlist\.m3u8|init\.mp4|segment/(?:0|[1-9][0-9]{0,9})\.m4s)"
)
_MASTER = re.compile(
    r'#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=[0-9]{1,12},CODECS="([0-9A-Za-z.,]{1,64})"\n'
    r"playlist\.m3u8\n?"
)
_AVC = re.compile(r"avc1\.[0-9A-Fa-f]{6}")
_AAC = re.compile(r"mp4a\.40\.(?:2|5|29)")
_TARGET = re.compile(r"#EXT-X-TARGETDURATION:([0-9]{1,2})")
_DISCONTINUITY_SEQUENCE = re.compile(r"#EXT-X-DISCONTINUITY-SEQUENCE:(0|[1-9][0-9]{0,9})")
_EXTINF = re.compile(r"#EXTINF:([0-9]{1,3}(?:\.[0-9]{1,6})?),[\x20-\x7e]*")
_SEGMENT_URI = re.compile(r"\./segment/(0|[1-9][0-9]{0,9})\.m4s")
_MAP = '#EXT-X-MAP:URI="init.mp4"'
# Tags this reader cannot honour. Any of them ends the stream instead of being ignored.
_REFUSED_TAGS = (
    "#EXT-X-MAP", "#EXT-X-KEY", "#EXT-X-BYTERANGE", "#EXT-X-GAP", "#EXT-X-ENDLIST", "#EXT-X-DISCONTINUITY",
)

_OK_STATUS = re.compile(rb"HTTP/1\.[01] 200 [\x09\x20-\x7e\x80-\xff]*")
_HEADER = re.compile(rb"([!#$%&'*+.^_`|~0-9A-Za-z-]+):([\x09\x20-\x7e\x80-\xff]*)")
_CHUNK_SIZE = re.compile(rb"[0-9A-Fa-f]{1,8}")
_RESPONSE_FIELDS = frozenset({b"content-type", b"content-length", b"content-encoding", b"transfer-encoding"})
_PLAYLIST_TYPE = b"application/vnd.apple.mpegurl"
_INIT_TYPE = b"video/mp4"
_SEGMENT_TYPE = b"video/iso.segment"

_INIT_BOXES = frozenset({b"ftyp", b"moov", b"free"})
_MEDIA_BOXES = frozenset({b"styp", b"sidx", b"moof", b"mdat", b"free"})
_SAMPLE_TABLE = (b"mdia", b"minf", b"stbl", b"stsd")


class VideoError(Exception):
    """The only failure a caller sees. It deliberately says nothing about the cause."""

    def __init__(self) -> None:
        super().__init__("video unavailable")


class _Failure(Exception):
    """Internal: any refusal. It never leaves this module."""


class _Segment(NamedTuple):
    sequence: int
    duration: float


class _Playlist(NamedTuple):
    target: float
    discontinuity_sequence: int
    segments: tuple[_Segment, ...]


class _Silent(logging.Logger):
    """A logger that can never be switched on: the socket's frames carry the credential."""

    def isEnabledFor(self, level: int) -> bool:
        return False


# Deliberately not registered with the logging manager, so no configuration reaches it.
_SILENT = _Silent("camera_video")


class _Connect(connect):
    """A WebSocket opening handshake that never follows a redirect."""

    def process_redirect(self, exc: Exception) -> Exception | str:
        return exc


def _message(frame: object) -> dict[str, Any]:
    if not isinstance(frame, str):
        raise _Failure
    message = json.loads(frame)
    if not isinstance(message, dict):
        raise _Failure
    return message


def _codecs(master: bytes) -> tuple[str, bool]:
    """The validated codec list of the master playlist, and whether it has audio."""
    match = _MASTER.fullmatch(master.decode("ascii"))
    if match is None:
        raise _Failure
    video: str | None = None
    audio: str | None = None
    for codec in match[1].split(","):
        if video is None and _AVC.fullmatch(codec):
            video = codec
        elif audio is None and _AAC.fullmatch(codec):
            audio = codec
        else:
            # H.265 and every other codec end here: nothing downstream can play them.
            raise _Failure
    if video is None:
        raise _Failure
    return (video if audio is None else f"{video},{audio}"), audio is not None


def _media_playlist(body: bytes) -> _Playlist:
    """The complete segments of a media playlist. Partial segments and hints are skipped."""
    lines = body.decode("ascii").split("\n")
    if len(lines) > _MAX_PLAYLIST_LINES or lines[0].rstrip("\r") != "#EXTM3U":
        raise _Failure
    target: float | None = None
    mapped = False
    discontinuity_sequence: int | None = None
    duration: float | None = None
    segments: list[_Segment] = []
    for raw in lines[1:]:
        line = raw.rstrip("\r")
        if not line:
            continue
        if not line.startswith("#"):
            match = _SEGMENT_URI.fullmatch(line)
            if match is None or duration is None or len(segments) >= _MAX_LISTED_SEGMENTS:
                raise _Failure
            sequence = int(match[1])
            if segments and sequence != segments[-1].sequence + 1:
                raise _Failure
            segments.append(_Segment(sequence, duration))
            duration = None
        elif line == _MAP:
            if mapped:
                raise _Failure
            mapped = True
        elif line.startswith("#EXT-X-DISCONTINUITY-SEQUENCE"):
            match = _DISCONTINUITY_SEQUENCE.fullmatch(line)
            if match is None or discontinuity_sequence is not None or segments or duration is not None:
                raise _Failure
            discontinuity_sequence = int(match[1])
        elif line.startswith("#EXT-X-TARGETDURATION:"):
            match = _TARGET.fullmatch(line)
            if match is None or target is not None or not 1 <= int(match[1]) <= _MAX_TARGET_SECONDS:
                raise _Failure
            target = float(match[1])
        elif line.startswith("#EXTINF:"):
            match = _EXTINF.fullmatch(line)
            if match is None or duration is not None:
                raise _Failure
            duration = float(match[1])
        elif line.startswith(_REFUSED_TAGS):
            raise _Failure
    if target is None or discontinuity_sequence is None or not mapped or duration is not None or not segments:
        raise _Failure
    return _Playlist(target, discontinuity_sequence, tuple(segments))


def _boxes(data: bytes, start: int, end: int) -> Iterator[tuple[bytes, int, int]]:
    """Each box in ``data[start:end]`` as (type, body start, box end). They must tile it."""
    position = start
    while position < end:
        if end - position < 8:
            raise _Failure
        size = int.from_bytes(data[position : position + 4], "big")
        kind = data[position + 4 : position + 8]
        header = 8
        if size == 1:
            if end - position < 16:
                raise _Failure
            size = int.from_bytes(data[position + 8 : position + 16], "big")
            header = 16
        if size < header or size > end - position:
            raise _Failure
        yield kind, position + header, position + size
        position += size


def _only(data: bytes, kind: bytes, start: int, end: int) -> tuple[int, int]:
    found = [(body, stop) for name, body, stop in _boxes(data, start, end) if name == kind]
    if len(found) != 1:
        raise _Failure
    return found[0]


def _check_init(data: bytes, audio: bool) -> None:
    """Accept only ``ftyp`` + ``moov`` describing one H.264 track and the expected audio."""
    top = list(_boxes(data, 0, len(data)))
    if not top or top[0][0] != b"ftyp" or any(kind not in _INIT_BOXES for kind, _, _ in top):
        raise _Failure
    moov = _only(data, b"moov", 0, len(data))
    entries: list[bytes] = []
    for kind, start, end in _boxes(data, *moov):
        if kind != b"trak":
            continue
        for step in _SAMPLE_TABLE:
            start, end = _only(data, step, start, end)
        if end - start < 8:
            raise _Failure
        described = [name for name, _, _ in _boxes(data, start + 8, end)]
        if len(described) != 1 or int.from_bytes(data[start + 4 : start + 8], "big") != 1:
            raise _Failure
        entries.extend(described)
    if sorted(entries) != ([b"avc1", b"mp4a"] if audio else [b"avc1"]):
        raise _Failure


def _check_media(data: bytes) -> None:
    """Accept only whole movie fragments: ``moof`` then ``mdat``, tiled to the last byte."""
    kinds = [kind for kind, _, _ in _boxes(data, 0, len(data))]
    if any(kind not in _MEDIA_BOXES for kind in kinds):
        raise _Failure
    fragments = [kind for kind in kinds if kind in (b"moof", b"mdat")]
    if not fragments or len(fragments) % 2 or fragments != [b"moof", b"mdat"] * (len(fragments) // 2):
        raise _Failure


async def _read_chunked(reader: asyncio.StreamReader, limit: int) -> bytes:
    body = bytearray()
    while True:
        line = await reader.readuntil(b"\r\n")
        if not _CHUNK_SIZE.fullmatch(line[:-2]):
            raise _Failure
        size = int(line[:-2], 16)
        if size > limit - len(body):
            raise _Failure
        if size:
            body += await reader.readexactly(size)
        if await reader.readexactly(2) != b"\r\n":
            raise _Failure
        if not size:
            return bytes(body)


async def _read_to_close(reader: asyncio.StreamReader, limit: int) -> bytes:
    body = bytearray()
    while chunk := await reader.read(min(_READ_CHUNK_BYTES, limit + 1 - len(body))):
        body += chunk
        if len(body) > limit:
            raise _Failure
    return bytes(body)


async def _read_body(reader: asyncio.StreamReader, content_type: bytes, limit: int) -> bytes:
    """One ``200`` response body of exactly ``content_type``, at most ``limit`` bytes."""
    head = await reader.readuntil(b"\r\n\r\n")
    status, *fields = head[:-4].split(b"\r\n")
    if not _OK_STATUS.fullmatch(status):
        # A redirect, like every other status, ends here. Its target is never read.
        raise _Failure
    headers: dict[bytes, bytes] = {}
    for field in fields:
        match = _HEADER.fullmatch(field)
        if match is None:
            raise _Failure
        name = match[1].lower()
        if name in _RESPONSE_FIELDS:
            if name in headers:
                raise _Failure
            headers[name] = match[2].strip().lower()
    if headers.get(b"content-type", b"").split(b";")[0].strip() != content_type:
        raise _Failure
    # Home Assistant gzips its playlists whatever the request asks for; media is never coded.
    encoding = headers.get(b"content-encoding", b"identity")
    if encoding != b"identity" and (encoding != b"gzip" or content_type != _PLAYLIST_TYPE):
        raise _Failure
    length = headers.get(b"content-length")
    if b"transfer-encoding" in headers:
        if headers[b"transfer-encoding"] != b"chunked" or length is not None:
            raise _Failure
        body = await _read_chunked(reader, limit)
    elif length is not None:
        if not length.isdigit() or len(length) > _MAX_LENGTH_DIGITS or int(length) > limit:
            raise _Failure
        body = await reader.readexactly(int(length))
    else:
        body = await _read_to_close(reader, limit)
    if encoding == b"gzip":
        inflater = zlib.decompressobj(16 + zlib.MAX_WBITS)
        body = inflater.decompress(body, limit + 1)
        if len(body) > limit or inflater.unconsumed_tail or not inflater.eof:
            raise _Failure
    return body


class CameraVideoReader:
    """Yield one camera's codec line, init segment and live media segments, in order.

    ``ha_url`` is the gateway's Home Assistant WebSocket URL (``ws://`` or ``wss://`` with
    the path ``/api/websocket``); ``token`` is its credential. Both stay in this process.
    Construction and :meth:`stream` raise only :class:`VideoError`.

    Bounds: each request has ``timeout`` seconds, the start (WebSocket and master playlist,
    which waits for the first two segments) ``start_timeout``. A stream with no new segment
    for ``stall_timeout`` seconds, or older than ``max_seconds``, ends. A segment over
    ``max_segment_bytes`` ends it. One whole segment is held in memory at a time.
    """

    def __init__(
        self,
        ha_url: str,
        token: str,
        *,
        timeout: float = 10.0,
        start_timeout: float = 30.0,
        stall_timeout: float = 20.0,
        max_seconds: float = 900.0,
        max_segment_bytes: int = MAX_SEGMENT_BYTES,
    ) -> None:
        origin = self._origin(ha_url, token)
        periods = (timeout, start_timeout, stall_timeout, max_seconds)
        if (
            origin is None
            or any(isinstance(period, bool) or not isinstance(period, (int, float)) for period in periods)
            or any(not math.isfinite(period) or period <= 0 for period in periods)
            or isinstance(max_segment_bytes, bool)
            or not isinstance(max_segment_bytes, int)
            or not 1 <= max_segment_bytes <= MAX_SEGMENT_BYTES
        ):
            raise VideoError
        self._host, self._port, self._authority, secure = origin
        self._ssl: ssl.SSLContext | None = None
        if secure:
            self._ssl = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            self._ssl.load_default_certs()
        self._ws_url = ha_url
        self._token = token
        self._timeout = float(timeout)
        self._start_timeout = float(start_timeout)
        self._stall_timeout = float(stall_timeout)
        self._max_seconds = float(max_seconds)
        self._max_segment_bytes = max_segment_bytes
        self._sleep: Callable[[float], Awaitable[object]] = asyncio.sleep

    @staticmethod
    def _origin(ha_url: object, token: object) -> tuple[str, int, str, bool] | None:
        if not isinstance(ha_url, str) or not isinstance(token, str):
            return None
        if not _WS_URL.fullmatch(ha_url) or not _TOKEN.fullmatch(token):
            return None
        try:
            url = urlsplit(ha_url)
            port = url.port
        except ValueError:
            return None
        host = url.hostname
        if host is None or port == 0:
            return None
        if ":" not in host:
            labels = host.removesuffix(".").split(".")
            if len(host) > 254 or any(not label or len(label) > 63 for label in labels):
                return None
        secure = url.scheme.lower() == "wss"
        return host, port or (443 if secure else 80), url.netloc, secure

    async def stream(self, entity: str) -> AsyncGenerator[bytes, None]:
        """Yield the LF-terminated codec list, then ``init.mp4``, then each whole segment.

        It never ends normally: it runs until the caller closes or cancels it, or raises
        :class:`VideoError`. Closing or cancelling releases every connection at once.
        """
        inner = self._segments(entity)
        try:
            while True:
                try:
                    item = await anext(inner)
                except Exception:  # noqa: BLE001 - every cause collapses to one fixed error
                    break
                yield item
        finally:
            await inner.aclose()
        # Raised outside the handler so no cause, context or upstream detail is attached.
        raise VideoError

    async def _segments(self, entity: str) -> AsyncGenerator[bytes, None]:
        if not isinstance(entity, str) or not _CAMERA_ID.fullmatch(entity):
            raise _Failure
        loop = asyncio.get_running_loop()
        ends = loop.time() + self._max_seconds
        base = f"/api/hls/{await self._start(entity)}"
        codecs, audio = await self._master_codecs(base)
        yield f"{codecs}\n".encode("ascii")

        playlist = await self._playlist(base)
        discontinuity_sequence = playlist.discontinuity_sequence
        if discontinuity_sequence:
            async with asyncio.timeout(min(self._start_timeout, ends - loop.time())):
                playlist = await self._playlist_with_current_init(base, playlist)
                if await self._master_codecs(base) != (codecs, audio):
                    raise _Failure
        init = await self._get(f"{base}/init.mp4", _INIT_TYPE, _MAX_INIT_BYTES, self._timeout)
        _check_init(init, audio)
        yield init

        # Start at the live edge: the newest complete segment, which opens on a keyframe.
        # If init advanced again while we fetched it, this segment was evicted and its GET fails.
        following = playlist.segments[-1].sequence
        progressed = loaded = loop.time()
        while True:
            if playlist.discontinuity_sequence != discontinuity_sequence or playlist.segments[-1].sequence < following - 1:
                raise _Failure
            # A keyframe can arrive slightly after the advertised duration.
            # If nothing has landed yet, keep the extra delay below tile expiry.
            pause = min(playlist.target / 2, 1.0)
            for segment in playlist.segments:
                if segment.sequence < following:
                    continue
                if segment.sequence != following:
                    raise _Failure
                data = await self._get(
                    f"{base}/segment/{segment.sequence}.m4s", _SEGMENT_TYPE, self._max_segment_bytes, self._timeout
                )
                _check_media(data)
                yield data
                following += 1
                pause = segment.duration
                progressed = loop.time()
            now = loop.time()
            if now - progressed > self._stall_timeout or now >= ends:
                raise _Failure
            pause = min(max(pause, _MIN_POLL_SECONDS), _MAX_POLL_SECONDS)
            await self._sleep(max(loaded + pause - now, 0.0))
            playlist = await self._playlist(base)
            loaded = loop.time()

    async def _playlist_with_current_init(self, base: str, playlist: _Playlist) -> _Playlist:
        # The playlist can drop its restart marker while the oldest entry in the larger
        # deque still contains the previous init. Observe enough complete segments in
        # this generation to prove that every older entry has been evicted.
        last_needed = playlist.segments[0].sequence + _HA_RETAINED_SEGMENTS - 1
        while (last := playlist.segments[-1]).sequence < last_needed:
            pause = min(max(last.duration, _MIN_POLL_SECONDS), _MAX_POLL_SECONDS)
            await self._sleep(pause)
            updated = await self._playlist(base)
            if (
                updated.discontinuity_sequence != playlist.discontinuity_sequence
                or updated.segments[-1].sequence < last.sequence
            ):
                raise _Failure
            playlist = updated
        return playlist

    async def _master_codecs(self, base: str) -> tuple[str, bool]:
        return _codecs(
            await self._get(f"{base}/master_playlist.m3u8", _PLAYLIST_TYPE, _MAX_PLAYLIST_BYTES, self._start_timeout)
        )

    async def _playlist(self, base: str) -> _Playlist:
        return _media_playlist(
            await self._get(f"{base}/playlist.m3u8", _PLAYLIST_TYPE, _MAX_PLAYLIST_BYTES, self._timeout)
        )

    async def _start(self, entity: str) -> str:
        """Ask Home Assistant for the camera's HLS stream; return only its path token."""
        options: dict[str, Any] = {} if self._ssl is None else {"ssl": self._ssl}
        async with asyncio.timeout(self._start_timeout):
            ws = await _Connect(
                self._ws_url,
                max_size=_MAX_WS_BYTES,
                max_queue=2,
                open_timeout=self._start_timeout,
                close_timeout=1,
                ping_interval=None,
                compression=None,
                proxy=None,
                user_agent_header=None,
                logger=_SILENT,
                **options,
            )
            try:
                if _message(await ws.recv()).get("type") != "auth_required":
                    raise _Failure
                await ws.send(json.dumps({"type": "auth", "access_token": self._token}))
                if _message(await ws.recv()).get("type") != "auth_ok":
                    raise _Failure
                await ws.send(json.dumps({"id": 1, "type": "camera/stream", "entity_id": entity, "format": "hls"}))
                reply = _message(await ws.recv())
                if reply.get("id") != 1 or reply.get("type") != "result" or reply.get("success") is not True:
                    raise _Failure
                result = reply.get("result")
                url = result.get("url") if isinstance(result, dict) else None
                match = _MASTER_URL.fullmatch(url) if isinstance(url, str) else None
                if match is None:
                    raise _Failure
                await ws.close()
                return match[1]
            finally:
                # Never reused: drop the socket whether or not the close handshake ran.
                ws.transport.abort()

    async def _get(self, path: str, content_type: bytes, limit: int, timeout: float) -> bytes:
        """One unauthenticated same-origin ``GET`` of a path this module built itself."""
        if not _HLS_PATH.fullmatch(path):
            raise _Failure
        # The stream path is the capability. No token, cookie or query is ever sent.
        request = (
            f"GET {path} HTTP/1.1\r\nHost: {self._authority}\r\n"
            f"Accept: {content_type.decode('ascii')}\r\nAccept-Encoding: identity\r\n"
            "Connection: close\r\n\r\n"
        ).encode("ascii")
        async with asyncio.timeout(timeout):
            reader, writer = await asyncio.open_connection(
                self._host,
                self._port,
                ssl=self._ssl,
                limit=_MAX_HEAD_BYTES,
            )
            try:
                writer.write(request)
                await writer.drain()
                return await _read_body(reader, content_type, limit)
            finally:
                # One request per connection. Tear it down without waiting on the peer.
                writer.transport.abort()
