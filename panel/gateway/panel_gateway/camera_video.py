"""Read one Home Assistant camera as H.264 fragmented MP4, server side only (OP1335).

Home Assistant already remuxes each camera entity to HLS with fMP4 segments. This reader
asks it for that stream over one short-lived authenticated WebSocket of its own, then
follows the stream with plain bounded ``GET`` requests to the same origin: the media
playlist, ``init.mp4`` and the media. Nothing is transcoded and no
part of the gateway's long-lived upstream connection is touched.

A segment ends on a keyframe, so it can be ten seconds long, and its first picture is that
old when it is published. Home Assistant also publishes each second of it at once, as a
part, and this reader takes those. Without parts it reads complete segments. The playlist
request names what is awaited, and Home Assistant answers when it is there. That also
holds for the very first part of a camera nobody watched, so its picture is there within
seconds. The master playlist would wait for two segments, so nothing asks for it.

Every address is built here from the configured origin, the stream path Home Assistant
returned in its exact published shape, and the numbers of a segment and its part. No value a browser sends is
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
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable, Iterator
from contextlib import asynccontextmanager
from typing import Any, NamedTuple
from urllib.parse import urlsplit

from websockets.asyncio.client import ClientConnection, connect

__all__ = ["MAX_SEGMENT_BYTES", "CameraStream", "CameraVideoReader", "VideoError"]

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
# How far behind the newest part a display starts. The next one is there before it is needed.
_LEAD_SECONDS = 1.5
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
    r"(?:init\.mp4|segment/(?:0|[1-9][0-9]{0,9})(?:\.(?:0|[1-9][0-9]{0,2}))?\.m4s"
    r"|playlist\.m3u8(?:\?_HLS_msn=(?:0|[1-9][0-9]{0,9})&_HLS_part=(?:0|[1-9][0-9]{0,2}))?)"
)
_TARGET = re.compile(r"#EXT-X-TARGETDURATION:([0-9]{1,2})")
_DISCONTINUITY_SEQUENCE = re.compile(r"#EXT-X-DISCONTINUITY-SEQUENCE:(0|[1-9][0-9]{0,9})")
_EXTINF = re.compile(r"#EXTINF:([0-9]{1,3}(?:\.[0-9]{1,6})?),[\x20-\x7e]*")
_SEGMENT_URI = re.compile(r"\./segment/(0|[1-9][0-9]{0,9})\.m4s")
_PART = re.compile(
    r'#EXT-X-PART:DURATION=([0-9]{1,3}(?:\.[0-9]{1,6})?),'
    r'URI="\./segment/(0|[1-9][0-9]{0,9})\.(0|[1-9][0-9]{0,2})\.m4s"(?:,INDEPENDENT=YES)?'
)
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
    parts: dict[int, tuple[float, ...]]  # the length of each part so far, the segment still being filmed included

    @property
    def newest(self) -> int:
        """The newest complete segment. Before the first one has ended, the number before it."""
        return self.segments[-1].sequence if self.segments else min(self.parts) - 1

    @property
    def oldest(self) -> int:
        return self.segments[0].sequence if self.segments else min(self.parts)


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


def _media_playlist(body: bytes) -> _Playlist:
    """The complete segments of a media playlist and the parts of the newest ones. Hints are skipped."""
    lines = body.decode("ascii").split("\n")
    if len(lines) > _MAX_PLAYLIST_LINES or lines[0].rstrip("\r") != "#EXTM3U":
        raise _Failure
    target: float | None = None
    mapped = False
    discontinuity_sequence: int | None = None
    duration: float | None = None
    segments: list[_Segment] = []
    parts: dict[int, tuple[float, ...]] = {}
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
        elif line.startswith("#EXT-X-PART:"):
            match = _PART.fullmatch(line)
            if match is None:
                raise _Failure
            sequence = int(match[2])
            earlier = parts.get(sequence, ())
            due = segments[-1].sequence + 1 if segments else next(iter(parts), sequence)
            if int(match[3]) != len(earlier) or sequence != due:
                raise _Failure
            parts[sequence] = (*earlier, float(match[1]))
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
    if target is None or discontinuity_sequence is None or not mapped or duration is not None:
        raise _Failure
    if not segments and not parts:
        raise _Failure
    return _Playlist(target, discontinuity_sequence, tuple(segments), parts)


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


def _avc(entry: bytes) -> str:
    """The codec of an H.264 track, from its decoder configuration."""
    start, end = _only(entry, b"avcC", 78, len(entry))
    if end - start < 7 or entry[start] != 1:
        raise _Failure
    # Home Assistant names no level above 4.1 either: not every decoder accepts more by name.
    return f"avc1.{entry[start + 1]:02x}{entry[start + 2]:02x}{min(entry[start + 3], 41):02x}"


def _aac(entry: bytes) -> str:
    """The codec of an AAC track, from its elementary stream descriptor."""
    start, end = _only(entry, b"esds", 28, len(entry))
    body, position = entry[start:end], 4
    # ES descriptor (its fixed fields), decoder configuration (its fixed fields), AudioSpecificConfig.
    for tag, fixed in ((3, 3), (4, 13), (5, 0)):
        if body[position : position + 1] != bytes([tag]):
            raise _Failure
        position += 1
        while body[position : position + 1] == b"\x80":
            position += 1
        if tag == 4 and body[position + 1 : position + 2] != b"\x40":  # MPEG-4 audio
            raise _Failure
        position += 1 + fixed
    kind = body[position] >> 3 if position < len(body) else 0
    if kind not in (2, 5, 29):
        raise _Failure
    return f"mp4a.40.{kind}"


def _init_codecs(data: bytes) -> str:
    """The codec list of ``ftyp`` + ``moov`` with one H.264 track and at most one AAC track. Nothing else is accepted."""
    top = list(_boxes(data, 0, len(data)))
    if not top or top[0][0] != b"ftyp" or any(kind not in _INIT_BOXES for kind, _, _ in top):
        raise _Failure
    moov = _only(data, b"moov", 0, len(data))
    codecs: dict[bytes, str] = {}
    for kind, start, end in _boxes(data, *moov):
        if kind != b"trak":
            continue
        for step in _SAMPLE_TABLE:
            start, end = _only(data, step, start, end)
        if end - start < 8:
            raise _Failure
        described = list(_boxes(data, start + 8, end))
        if len(described) != 1 or int.from_bytes(data[start + 4 : start + 8], "big") != 1:
            raise _Failure
        name, start, end = described[0]
        # H.265 and every other codec end here: nothing downstream can play them.
        if name in codecs or name not in (b"avc1", b"mp4a"):
            raise _Failure
        codecs[name] = (_avc if name == b"avc1" else _aac)(data[start:end])
    if b"avc1" not in codecs:
        raise _Failure
    return ",".join(codecs[name] for name in sorted(codecs))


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


class CameraStream:
    """One running stream. ``skip`` holds once the init segment is out: how much old video opens it, in seconds."""

    items: AsyncGenerator[bytes, None]
    skip = 0.0

    def __aiter__(self) -> CameraStream:
        return self

    async def __anext__(self) -> bytes:
        return await anext(self.items)

    async def aclose(self) -> None:
        await self.items.aclose()


class CameraVideoReader:
    """Yield one camera's codec line, init segment and live media, in order.

    ``ha_url`` is the gateway's Home Assistant WebSocket URL (``ws://`` or ``wss://`` with
    the path ``/api/websocket``); ``token`` is its credential. Both stay in this process.
    Construction and :meth:`stream` raise only :class:`VideoError`.

    Bounds: each request has ``timeout`` seconds, the start (WebSocket and first playlist,
    which waits for the camera) ``start_timeout``. A stream with no new segment
    for ``stall_timeout`` seconds ends, and so does one with a segment over
    ``max_segment_bytes``. At most one whole segment is held in memory at a time, however long
    the stream runs. It has no age limit: its caller stops reading when nobody watches.

    The first piece opens on a keyframe, which can be ten seconds old. The ``skip`` of the
    stream says how many of them a display should not show.
    """

    def __init__(
        self,
        ha_url: str,
        token: str,
        *,
        timeout: float = 10.0,
        start_timeout: float = 30.0,
        stall_timeout: float = 20.0,
        max_segment_bytes: int = MAX_SEGMENT_BYTES,
    ) -> None:
        origin = self._origin(ha_url, token)
        periods = (timeout, start_timeout, stall_timeout)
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

    def stream(self, entity: str) -> CameraStream:
        stream = CameraStream()
        stream.items = self._items(entity, stream)
        return stream

    async def _items(self, entity: str, stream: CameraStream) -> AsyncGenerator[bytes, None]:
        """Yield the LF-terminated codec list, then ``init.mp4``, then each piece of media.

        It never ends normally: it runs until the caller closes or cancels it, or raises
        :class:`VideoError`. Closing or cancelling releases every connection at once.
        """
        inner = self._segments(entity, stream)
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

    async def _segments(self, entity: str, stream: CameraStream) -> AsyncGenerator[bytes, None]:
        if not isinstance(entity, str) or not _CAMERA_ID.fullmatch(entity):
            raise _Failure
        loop = asyncio.get_running_loop()
        base = f"/api/hls/{await self._start(entity)}"
        async with asyncio.timeout(self._start_timeout):
            # Without parts the second request waits for the first two segments.
            playlist = await self._awaited(base, 0, 0, self._start_timeout) or await self._playlist(base, "", self._start_timeout)
        discontinuity_sequence = playlist.discontinuity_sequence
        if discontinuity_sequence:
            async with asyncio.timeout(self._start_timeout):
                playlist = await self._playlist_with_current_init(base, playlist)
        if playlist.parts and playlist.segments:
            playlist = await self._filming(base, playlist)
        init = await self._get(f"{base}/init.mp4", _INIT_TYPE, _MAX_INIT_BYTES, self._timeout)
        yield f"{_init_codecs(init)}\n".encode("ascii")
        # Start with the newest segment that has something to show: it opens on a keyframe.
        # Without parts its beginning is what the display shows until the next one has ended.
        following, part = playlist.newest, 0
        if playlist.parts:
            following += bool(playlist.parts.get(following + 1))
            stream.skip = max(sum(playlist.parts.get(following, ())) - _LEAD_SECONDS, 0.0)
        yield init

        # If init advanced again while we fetched it, this segment was evicted and its GET fails.
        progressed = loaded = loop.time()
        while True:
            newest = playlist.newest
            if playlist.discontinuity_sequence != discontinuity_sequence or not playlist.oldest <= following <= newest + 1:
                raise _Failure
            # A keyframe can arrive slightly after the advertised duration.
            # If nothing has landed yet, keep the extra delay below tile expiry.
            pause = min(playlist.target / 2, 1.0)
            while following <= newest or len(playlist.parts.get(following, ())) > part:
                complete = following <= newest
                if complete and not part:
                    names, pause = [str(following)], playlist.segments[-1].duration
                elif (count := len(playlist.parts.get(following, ()))) >= part:
                    names, part = [f"{following}.{number}" for number in range(part, count)], count
                else:
                    raise _Failure
                for name in names:
                    data = await self._get(f"{base}/segment/{name}.m4s", _SEGMENT_TYPE, self._max_segment_bytes, self._timeout)
                    if data or "." not in name:  # only the last part of a segment can be empty
                        _check_media(data)
                        yield data
                if complete:
                    following, part = following + 1, 0
                progressed = loop.time()
            if loop.time() - progressed > self._stall_timeout:
                raise _Failure
            later = await self._awaited(base, following, part) if playlist.parts else None
            if later is None:
                pause = min(max(pause, _MIN_POLL_SECONDS), _MAX_POLL_SECONDS)
                await self._sleep(max(loaded + pause - loop.time(), 0.0))
                later = await self._playlist(base)
            playlist, loaded = later, loop.time()

    async def _awaited(self, base: str, sequence: int, part: int, timeout: float | None = None) -> _Playlist | None:
        """The playlist as soon as it lists this part of this segment. None when the camera is late."""
        try:
            playlist = await self._playlist(base, f"?_HLS_msn={sequence}&_HLS_part={part}", timeout)
        except (_Failure, TimeoutError):
            return None
        there = playlist.newest >= sequence or len(playlist.parts.get(sequence, ())) > part
        return playlist if there else None

    async def _filming(self, base: str, playlist: _Playlist) -> _Playlist:
        """The playlist once it lists a new part. A camera that has gone leaves its last pictures there, and they are not live."""
        following = playlist.newest + 1
        async with asyncio.timeout(self._start_timeout):
            while (later := await self._awaited(base, following, len(playlist.parts.get(following, ())))) is None:
                await self._sleep(_MIN_POLL_SECONDS)
        if later.discontinuity_sequence != playlist.discontinuity_sequence:
            raise _Failure
        return later

    async def _playlist_with_current_init(self, base: str, playlist: _Playlist) -> _Playlist:
        # The playlist can drop its restart marker while the oldest entry in the larger
        # deque still contains the previous init. Observe enough complete segments in
        # this generation to prove that every older entry has been evicted.
        last_needed = playlist.oldest + _HA_RETAINED_SEGMENTS - 1
        while (last := playlist.newest) < last_needed:
            duration = playlist.segments[-1].duration if playlist.segments else playlist.target
            await self._sleep(min(max(duration, _MIN_POLL_SECONDS), _MAX_POLL_SECONDS))
            updated = await self._playlist(base)
            if updated.discontinuity_sequence != playlist.discontinuity_sequence or updated.newest < last:
                raise _Failure
            playlist = updated
        return playlist

    async def _playlist(self, base: str, awaited: str = "", timeout: float | None = None) -> _Playlist:
        return _media_playlist(
            await self._get(f"{base}/playlist.m3u8{awaited}", _PLAYLIST_TYPE, _MAX_PLAYLIST_BYTES, timeout or self._timeout)
        )

    @asynccontextmanager
    async def signed_in(self) -> AsyncIterator[ClientConnection]:
        """A WebSocket of its own to Home Assistant, ready for commands. The caller sets the deadline."""
        options: dict[str, Any] = {} if self._ssl is None else {"ssl": self._ssl}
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
            yield ws
        finally:
            # Never reused: drop the socket whether or not the close handshake ran.
            ws.transport.abort()

    async def _start(self, entity: str) -> str:
        """Ask Home Assistant for the camera's HLS stream; return only its path token."""
        async with asyncio.timeout(self._start_timeout), self.signed_in() as ws:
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

    async def _get(self, path: str, content_type: bytes, limit: int, timeout: float) -> bytes:
        """One unauthenticated same-origin ``GET`` of a path this module built itself."""
        if not _HLS_PATH.fullmatch(path):
            raise _Failure
        # The stream path is the capability. No token or cookie is ever sent.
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
