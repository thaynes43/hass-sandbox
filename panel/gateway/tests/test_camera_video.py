"""Camera video reader tests: synthetic bytes and a loopback stand-in for Home Assistant."""

from __future__ import annotations

import asyncio
import gzip
import json
import logging
import re
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

import pytest
from websockets.asyncio.server import ServerConnection, serve
from websockets.datastructures import Headers
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Request, Response

from panel_gateway import camera_video
from panel_gateway.camera_video import MAX_SEGMENT_BYTES, CameraVideoReader, VideoError
from tests.fakes import SYNTHETIC_HA_TOKEN
from tests.harness import async_test

CAMERA = "camera.synthetic_yard"
STREAM = "ab" * 32
BASE = f"/api/hls/{STREAM}"
PLAYLIST_TYPE = "application/vnd.apple.mpegurl"
CODEC_LINE = b"avc1.640028,mp4a.40.2\n"
COLD = "_HLS_msn=0&_HLS_part=0"  # the very first request: the first part of a camera that was asleep
DRAIN_SECONDS = 10  # no test may wait on a stream longer than this


def _box(kind: bytes, body: bytes = b"") -> bytes:
    return (8 + len(body)).to_bytes(4, "big") + kind + body


def _avc(described: bytes = b"\x01\x64\x00\x28\xff\xe1\x00") -> bytes:
    return _box(b"avc1", bytes(78) + _box(b"avcC", described) + _box(b"pasp", bytes(8)))


def _aac(described: bytes = b"\x03\x80\x80\x80\x22\x00\x02\x00\x04\x80\x80\x80\x14\x40" + bytes(12) + b"\x05\x80\x80\x80\x02\x11\x90") -> bytes:
    return _box(b"mp4a", bytes(28) + _box(b"esds", bytes(4) + described))


def _init(*entries: bytes) -> bytes:
    """An init segment. A bare name stands for a track of that codec, as ffmpeg describes it."""
    tracks = b""
    for entry in entries:
        described = {b"avc1": _avc(), b"mp4a": _aac()}.get(entry) or (_box(entry, b"synthetic") if len(entry) == 4 else entry)
        table = _box(b"stsd", bytes(4) + (1).to_bytes(4, "big") + described)
        tracks += _box(b"trak", _box(b"tkhd") + _box(b"mdia", _box(b"minf", _box(b"stbl", table))))
    return _box(b"ftyp", b"isom") + _box(b"moov", _box(b"mvhd") + tracks)


def _media(sequence: int) -> bytes:
    return _box(b"moof", b"synthetic") + _box(b"mdat", b"synthetic-%d" % sequence)


def _piece(sequence: int, part: int) -> bytes:
    return _box(b"moof", b"synthetic") + _box(b"mdat", b"synthetic-%d.%d" % (sequence, part))


def _http(body: bytes, content_type: str, *headers: tuple[str, str], status: int = 200, length: bool = True) -> Response:
    fields = Headers([("Content-Type", content_type), *headers])
    if length:
        fields["Content-Length"] = str(len(body))
    return Response(status, "Synthetic", fields, body)


def _playlist(*sequences: int, extra: str = "", duration: str = "2.000", discontinuity_sequence: int = 0) -> str:
    head = (
        '#EXTM3U\n#EXT-X-VERSION:6\n#EXT-X-INDEPENDENT-SEGMENTS\n#EXT-X-MAP:URI="init.mp4"\n'
        f"#EXT-X-TARGETDURATION:2\n#EXT-X-MEDIA-SEQUENCE:{sequences[0] if sequences else 0}\n"
        f"#EXT-X-DISCONTINUITY-SEQUENCE:{discontinuity_sequence}\n"
    )
    rows = "".join(
        f"#EXT-X-PROGRAM-DATE-TIME:2026-01-01T00:00:00.000Z\n#EXTINF:{duration},\n./segment/{n}.m4s\n"
        for n in sequences
    )
    return head + rows + extra


def _filmed(made: int, *, each: int = 3) -> str:
    """A playlist with low-latency parts, as Home Assistant writes it after this many parts from segment 7 on."""
    full, rest = divmod(made, each)
    lines = _playlist(*range(7, 7 + full)).split("#EXT-X-PROGRAM")
    parts = [[f'#EXT-X-PART:DURATION=0.900,URI="./segment/{7 + n}.{k}.m4s"{",INDEPENDENT=YES" if not k else ""}\n'
              for k in range(each if n < full else rest)] for n in range(full + 1)]
    text = lines[0] + "".join("".join(parts[n]) + "#EXT-X-PROGRAM" + lines[n + 1] for n in range(full)) + "".join(parts[full])
    text = text.replace("#EXT-X-MEDIA", "#EXT-X-PART-INF:PART-TARGET=1.000\n#EXT-X-SERVER-CONTROL:CAN-BLOCK-RELOAD=YES,PART-HOLD-BACK=2.000\n#EXT-X-MEDIA")
    return text + f'#EXT-X-PRELOAD-HINT:TYPE=PART,URI="./segment/{7 + full}.{rest}.m4s"\n'


class FakeHA:
    """One loopback port speaking the camera/stream command and the HLS paths it returns."""

    def __init__(self) -> None:
        self.url = ""
        self.init = _init(b"avc1", b"mp4a")
        self.first = 7
        self.playlist: Callable[[int], str] = lambda n: _playlist(*range(self.first + n, self.first + n + 3))
        self.override: dict[str, Callable[[], Response]] = {}
        self.auth_reply = "auth_ok"
        self.result: Callable[[dict[str, Any]], dict[str, Any]] = lambda command: {
            "id": command.get("id"),
            "type": "result",
            "success": True,
            "result": {"url": f"{BASE}/master_playlist.m3u8"},
        }
        self.redirect_ws: str | None = None
        self.hang: set[str] = set()
        self.release = asyncio.Event()
        self.requests: list[tuple[str, dict[str, str]]] = []
        self.auths: list[dict[str, Any]] = []
        self.commands: list[dict[str, Any]] = []
        self.sockets = 0
        self.closed = 0
        self.playlists = 0
        self.awaited: list[str] = []
        self.made = 0  # parts, once a test films any
        self.late: set[str] = set()  # what Home Assistant gives up waiting for

    def film(self, made: int) -> None:
        self.made = made
        self.playlist = lambda n: _filmed(self.made)

    def paths(self, suffix: str = "") -> list[str]:
        return [path for path, _ in self.requests if path.endswith(suffix)]

    async def process(self, connection: ServerConnection, request: Request) -> Response | None:
        path = request.path
        if path == "/api/websocket":
            if self.redirect_ws is not None:
                return _http(b"", "text/plain", ("Location", self.redirect_ws), status=302)
            return None
        self.requests.append((path, {name.lower(): value for name, value in request.headers.raw_items()}))
        name, _, query = path.removeprefix(f"{BASE}/").partition("?")
        if query:
            self.awaited.append(query)
            sequence, _, part = query.removeprefix("_HLS_msn=").partition("&_HLS_part=")
            if query in self.late:
                self.late.remove(query)
                return _http(b"", "text/plain", status=404)
            # The answer waits for this part, or for the end of the segment when none is named.
            self.made = max(self.made, (int(sequence) - 7) * 3 + (int(part) + 1 if part else 3))
        if name in self.hang:
            await self.release.wait()
        if name in self.override:
            return self.override[name]()
        if name == "playlist.m3u8":
            text = self.playlist(self.playlists)
            self.playlists += 1
        elif name == "init.mp4":
            return _http(self.init, "video/mp4")
        elif name.startswith("segment/") and name.endswith(".m4s") and name[8:-4].isdigit():
            return _http(_media(int(name[8:-4])), "video/iso.segment")
        elif re.fullmatch(r"segment/\d+\.\d+\.m4s", name):
            sequence, part = name[8:-4].split(".")
            return _http(_piece(int(sequence), int(part)), "video/iso.segment")
        else:
            return _http(b"", "text/plain", status=404)
        # Home Assistant forces gzip on its playlists whatever the request accepts.
        return _http(gzip.compress(text.encode("ascii")), PLAYLIST_TYPE, ("Content-Encoding", "gzip"))

    async def socket(self, ws: ServerConnection) -> None:
        self.sockets += 1
        try:
            await ws.send(json.dumps({"type": "auth_required", "ha_version": "0.0.0"}))
            self.auths.append(json.loads(await ws.recv()))
            await ws.send(json.dumps({"type": self.auth_reply}))
            self.commands.append(json.loads(await ws.recv()))
            await ws.send(json.dumps(self.result(self.commands[-1])))
            await ws.wait_closed()
        except ConnectionClosed:
            pass
        finally:
            self.closed += 1


@asynccontextmanager
async def _ha() -> AsyncIterator[FakeHA]:
    fake = FakeHA()
    async with serve(fake.socket, "127.0.0.1", 0, process_request=fake.process) as server:
        port = next(iter(server.sockets)).getsockname()[1]
        fake.url = f"ws://127.0.0.1:{port}/api/websocket"
        try:
            yield fake
        finally:
            fake.release.set()


def _reader(fake: FakeHA, **options: Any) -> tuple[CameraVideoReader, list[float]]:
    reader = CameraVideoReader(fake.url, SYNTHETIC_HA_TOKEN, **options)
    pauses: list[float] = []

    async def pause(seconds: float) -> None:
        pauses.append(seconds)
        await asyncio.sleep(0.005)

    reader._sleep = pause
    return reader, pauses


async def _take(reader: CameraVideoReader, count: int, entity: str = CAMERA) -> list[bytes]:
    items: list[bytes] = []
    stream = reader.stream(entity)
    try:
        async with asyncio.timeout(DRAIN_SECONDS):
            async for item in stream:
                items.append(item)
                if len(items) == count:
                    break
    finally:
        await stream.aclose()
    return items


async def _fails(reader: CameraVideoReader, entity: Any = CAMERA) -> list[bytes]:
    """Drain until the fixed error; prove it carries no cause, context or detail."""
    items: list[bytes] = []
    with pytest.raises(VideoError) as caught:
        async with asyncio.timeout(DRAIN_SECONDS):
            async for item in reader.stream(entity):
                items.append(item)
    error = caught.value
    assert type(error) is VideoError and error.args == ("video unavailable",)
    assert error.__cause__ is None and error.__context__ is None
    return items


@async_test
async def test_yields_codec_line_then_init_then_whole_segments_in_order() -> None:
    async with _ha() as fake:
        reader, _ = _reader(fake)
        items = await _take(reader, 5)
        # Starts at the newest complete segment (9), not the oldest listed one (7).
        assert items == [CODEC_LINE, fake.init, _media(9), _media(10), _media(11)]
        assert fake.commands == [{"id": 1, "type": "camera/stream", "entity_id": CAMERA, "format": "hls"}]
        assert fake.auths == [{"type": "auth", "access_token": SYNTHETIC_HA_TOKEN}]
        await asyncio.sleep(0.05)
        assert (fake.sockets, fake.closed) == (1, 1)  # one short-lived socket, already gone
        assert fake.paths()[:4] == [
            f"{BASE}/playlist.m3u8?{COLD}", f"{BASE}/init.mp4", f"{BASE}/segment/9.m4s", f"{BASE}/playlist.m3u8",
        ]
        for path, headers in fake.requests:
            assert camera_video._HLS_PATH.fullmatch(path)
            assert set(headers) == {"host", "accept", "accept-encoding", "connection"}
            assert SYNTHETIC_HA_TOKEN not in json.dumps([path, headers])


@async_test
async def test_audio_free_stream() -> None:
    async with _ha() as fake:
        fake.init = _init(_avc(b"\x01\x4d\x40\x1f\xff\xe1\x00"))
        reader, _ = _reader(fake)
        assert await _take(reader, 4) == [b"avc1.4d401f\n", fake.init, _media(9), _media(10)]
        assert fake.awaited == [COLD]  # a source without parts is not asked to wait after that


@async_test
async def test_a_camera_that_was_asleep_is_shown_from_its_first_part() -> None:
    async with _ha() as fake:
        fake.playlist = lambda n: _filmed(1 + n)  # nothing is complete yet
        reader, pauses = _reader(fake)
        assert (await _take(reader, 7))[2:] == [_piece(7, 0), _piece(7, 1), _piece(7, 2), _piece(8, 0), _piece(8, 1)]
        assert fake.awaited == [COLD, *(f"_HLS_msn={n}&_HLS_part={k}" for n, k in ((7, 1), (7, 2), (8, 0), (8, 1)))] and not pauses


@async_test
async def test_without_parts_the_first_two_segments_are_awaited() -> None:
    async with _ha() as fake:
        fake.late.add(COLD)
        reader, _ = _reader(fake)
        assert await _take(reader, 3) == [CODEC_LINE, fake.init, _media(9)]
        assert fake.paths("/playlist.m3u8") == [f"{BASE}/playlist.m3u8"]
    async with _ha() as fake:  # what is there says nothing until a first segment has ended
        fake.playlist = lambda n: _playlist() if n == 0 else _playlist(7, 8)
        reader, _ = _reader(fake)
        assert await _take(reader, 3) == [CODEC_LINE, fake.init, _media(8)]


@async_test
async def test_a_camera_is_read_by_parts_from_the_segment_that_is_being_filmed() -> None:
    async with _ha() as fake:
        fake.film(10)  # segments 7 to 9 are complete, and 10 has one part
        reader, pauses = _reader(fake)
        assert (await _take(reader, 9))[2:] == [
            _piece(10, 0), _piece(10, 1), _piece(10, 2), _piece(11, 0), _piece(11, 1), _piece(11, 2), _piece(12, 0),
        ]
        # The next part is awaited, and then the two of 10 hold 1.8 s. A display starts 1.5 s before their end.
        stream = reader.stream(CAMERA)
        fake.film(10)
        assert [await anext(stream), await anext(stream)] == [CODEC_LINE, fake.init] and round(stream.skip, 3) == 0.3
        await stream.aclose()
        fake.awaited = fake.awaited[1:7]
        # Each part is asked for once, by its number, and Home Assistant answers when it is there.
        assert fake.awaited == [f"_HLS_msn={n}&_HLS_part={k}" for n, k in ((10, 1), (10, 2), (11, 0), (11, 1), (11, 2), (12, 0))]
        assert not pauses
        for path, headers in fake.requests:
            assert camera_video._HLS_PATH.fullmatch(path) and SYNTHETIC_HA_TOKEN not in json.dumps([path, headers])


@async_test
async def test_a_segment_that_has_just_ended_is_the_first_one_until_the_next_has_a_part() -> None:
    async with _ha() as fake:
        fake.film(9)
        reader, _ = _reader(fake)
        fake.playlist = lambda n: _filmed([9, 9, 10, 11, 12][min(n, 4)])  # the answer for 10.0 names no part of it
        fake.late = {"_HLS_msn=10&_HLS_part=0"}
        assert (await _take(reader, 5))[2:] == [_piece(10, 0), _piece(10, 1), _piece(10, 2)]


@async_test
async def test_the_last_pictures_of_a_camera_that_has_gone_are_not_shown_as_live() -> None:
    async with _ha() as fake:
        fake.playlist = lambda n: _filmed(10)
        reader, pauses = _reader(fake, start_timeout=0.1)
        assert await _fails(reader) == []
        assert pauses and not fake.paths(".m4s") and not fake.paths(".mp4")
        # It films again: the display begins with the new part.
        fake.playlist, before = (lambda n: _filmed(10 if n < before + 3 else n - before + 8)), fake.playlists
        reader, _ = _reader(fake)
        assert (await _take(reader, 5))[2:] == [_piece(10, 0), _piece(10, 1), _piece(10, 2)]
        # It came back with another start of the picture: the display asks again and gets the init that belongs to it.
        restarted = "#EXT-X-DISCONTINUITY-SEQUENCE:0", "#EXT-X-DISCONTINUITY-SEQUENCE:1"
        fake.playlist, before = (lambda n: _filmed(10) if n == before else _filmed(11).replace(*restarted)), fake.playlists
        reader, _ = _reader(fake)
        assert await _fails(reader) == []


@async_test
async def test_a_late_part_is_looked_for_again_and_nothing_is_lost_or_sent_twice() -> None:
    async with _ha() as fake:
        fake.film(10)
        fake.late = {"_HLS_msn=10&_HLS_part=1", "_HLS_msn=11&_HLS_part=0"}
        reader, pauses = _reader(fake)
        assert (await _take(reader, 7))[2:] == [_piece(10, 0), _piece(10, 1), _piece(10, 2), _piece(11, 0), _piece(11, 1)]
        assert len(pauses) == 2 and all(pause <= 1 for pause in pauses)


@async_test
async def test_an_answer_without_news_does_not_make_the_reader_spin() -> None:
    async with _ha() as fake:
        fake.playlist = lambda n: _filmed(10 if n == 0 else 11)
        reader, pauses = _reader(fake, stall_timeout=0.05)
        assert await _fails(reader) == [CODEC_LINE, fake.init, _piece(10, 0), _piece(10, 1)]
        assert 2 <= len(pauses) < 40 and len(fake.awaited) == len(pauses) + 2


@async_test
async def test_an_empty_last_part_is_skipped_and_an_invalid_one_ends_the_stream() -> None:
    for body, after in ((b"", [_piece(11, 0)]), (b"synthetic", [])):
        async with _ha() as fake:
            fake.film(10)
            fake.override["segment/10.2.m4s"] = lambda body=body: _http(body, "video/iso.segment")  # type: ignore[misc]
            fake.override["segment/11.1.m4s"] = lambda: _http(b"", "text/plain", status=404)
            reader, _ = _reader(fake)
            assert (await _fails(reader))[2:] == [_piece(10, 0), _piece(10, 1), *after]


@async_test
async def test_reloads_no_faster_than_the_source_produces_segments() -> None:
    async with _ha() as fake:
        # Reloads 0, 1 and 2 show the same window; a new segment arrives with reload 3.
        fake.playlist = lambda n: _playlist(*range(7 + max(n - 2, 0), 10 + max(n - 2, 0)))
        reader, pauses = _reader(fake)
        assert (await _take(reader, 4))[2:] == [_media(9), _media(10)]
        # After a new segment: its own 2 s duration. After an unchanged reload: half the target.
        assert len(pauses) == 3 and 1.5 < pauses[0] <= 2.0
        assert all(0.5 < pause <= 1.0 for pause in pauses[1:])
        assert fake.playlists == 4 and len(fake.paths(".m4s")) == 2


@async_test
async def test_pause_is_clamped_for_tiny_and_huge_segment_durations() -> None:
    for duration, low, high in (("0.001", 0.4, 0.5), ("999.0", 9.5, 10.0)):
        async with _ha() as fake:
            fake.playlist = lambda n, d=duration: _playlist(7 + n, 8 + n, duration=d)  # type: ignore[misc]
            reader, pauses = _reader(fake)
            await _take(reader, 4)
            assert pauses and all(low < pause <= high for pause in pauses)


@pytest.mark.parametrize(
    "init",
    [
        _init(b"hvc1", b"mp4a"), _init(b"hev1"), _init(b"avc3"), _init(b"av01"), _init(b"avc1", b"avc1", b"mp4a"), _init(b"mp4a"),
        _init(b"avc1", b"hvc1"), _init(b"avc1", b"mp4a", b"Opus"), _init(b"avc1", b"mp4a", b"mp4a"), _init(), b"",
        _box(b"moov", b""), _init(b"avc1", b"mp4a")[:-3], _init(b"avc1", b"mp4a") + b"x", _init(b"avc1", b"mp4a") + _media(1),
        _box(b"ftyp") + _box(b"moov", _box(b"trak", _box(b"mdia"))),
        _init(_box(b"avc1", b"synthetic")), _init(_box(b"avc1", bytes(78))), _init(_avc(b"\x02\x64\x00\x28\xff\xe1\x00")), _init(_avc(b"\x01\x64")),
        _init(b"avc1", _box(b"mp4a", b"synthetic")), _init(b"avc1", _aac(b"")), _init(b"avc1", _aac(b"\x03" + b"\x80" * 99)),
        _init(b"avc1", _aac(b"\x03\x19\x00\x02\x00\x04\x11\x6b" + bytes(12) + b"\x05\x02\x11\x90")),  # MPEG-1 audio
        _init(b"avc1", _aac(b"\x03\x19\x00\x02\x00\x04\x11\x40" + bytes(12) + b"\x05\x02\xf9\x90")),  # another kind of MPEG-4 audio
        _init(b"avc1", _aac(b"\x03\x19\x00\x02\x00\x04\x11\x40" + bytes(12) + b"\x05")),
    ],
)
@async_test
async def test_init_segment_must_describe_h264_and_nothing_but_aac_beside_it(init: bytes) -> None:
    async with _ha() as fake:
        fake.init = init
        reader, _ = _reader(fake)
        assert await _fails(reader) == []
        assert fake.paths(".mp4") and not fake.paths(".m4s")


def test_codecs_are_named_as_home_assistant_names_them() -> None:
    assert camera_video._init_codecs(_init(b"mp4a", b"avc1")) == "avc1.640028,mp4a.40.2"
    assert camera_video._init_codecs(_init(_avc(b"\x01\x64\x00\x33\xff\xe1\x00"))) == "avc1.640029"  # never above level 4.1
    short = b"\x03\x19\x00\x02\x00\x04\x11\x40" + bytes(12) + b"\x05\x02\x2b\x90"  # lengths in one byte, HE-AAC
    assert camera_video._init_codecs(_init(b"avc1", _aac(short))) == "avc1.640028,mp4a.40.5"


@pytest.mark.parametrize(
    "entity",
    ["camera.Synthetic", "light.synthetic", "camera.a/../b", "camera.a?x=1", f"{BASE}/playlist.m3u8", "http://127.0.0.1/",
     "camera.", "camera.a b", "camera.a\n", "", None, 7, b"camera.synthetic_yard"],
)
@async_test
async def test_invalid_entity_opens_no_connection(entity: Any) -> None:
    async with _ha() as fake:
        reader, _ = _reader(fake)
        assert await _fails(reader, entity) == []
        assert fake.sockets == 0 and fake.requests == []


@pytest.mark.parametrize(
    "result",
    [
        {"type": "result", "success": False, "error": {"code": "start_stream_failed", "message": "synthetic detail"}},
        {"type": "result", "success": True, "result": None},
        {"type": "result", "success": True, "result": {"url": "http://127.0.0.1:1/api/hls/" + STREAM + "/master_playlist.m3u8"}},
        {"type": "result", "success": True, "result": {"url": f"//other.invalid{BASE}/master_playlist.m3u8"}},
        {"type": "result", "success": True, "result": {"url": f"{BASE}/master_playlist.m3u8?token=synthetic"}},
        {"type": "result", "success": True, "result": {"url": f"{BASE}/../../config/master_playlist.m3u8"}},
        {"type": "result", "success": True, "result": {"url": "/api/hls/ABCD/master_playlist.m3u8"}},
        {"type": "result", "success": True, "result": {"url": f"/api/camera_proxy_stream/{CAMERA}"}},
        {"type": "result", "success": True, "result": {"url": [f"{BASE}/master_playlist.m3u8"]}},
        {"type": "event", "success": True, "result": {"url": f"{BASE}/master_playlist.m3u8"}},
        {"type": "result", "success": 1, "result": {"url": f"{BASE}/master_playlist.m3u8"}},
    ],
)
@async_test
async def test_only_the_exact_published_stream_path_is_followed(result: dict[str, Any]) -> None:
    async with _ha() as fake:
        fake.result = lambda command: {"id": command.get("id"), **result}
        reader, _ = _reader(fake)
        assert await _fails(reader) == []
        assert fake.requests == []


@async_test
async def test_rejected_credential_wrong_reply_id_and_oversized_reply_fail() -> None:
    async with _ha() as fake:
        fake.auth_reply = "auth_invalid"
        reader, _ = _reader(fake)
        assert await _fails(reader) == []
        assert fake.commands == [] and fake.requests == []
    async with _ha() as fake:
        fake.result = lambda command: {"id": 2, "type": "result", "success": True, "result": {"url": f"{BASE}/master_playlist.m3u8"}}
        reader, _ = _reader(fake)
        assert await _fails(reader) == [] and fake.requests == []
    async with _ha() as fake:
        fake.result = lambda command: {"id": 1, "type": "result", "success": True, "result": {"url": f"{BASE}/master_playlist.m3u8", "pad": "x" * 20000}}
        reader, _ = _reader(fake)
        assert await _fails(reader) == [] and fake.requests == []


@async_test
async def test_redirects_are_never_followed() -> None:
    async with _ha() as other, _ha() as fake:
        fake.redirect_ws = other.url
        reader, _ = _reader(fake)
        assert await _fails(reader) == []
        assert other.sockets == 0 and other.requests == []
    async with _ha() as other, _ha() as fake:
        target = other.url.replace("ws://", "http://").replace("/api/websocket", f"{BASE}/segment/9.m4s")
        fake.playlist = lambda n: _playlist(7, 8, 9)
        for status in (301, 302, 303, 307, 308):
            fake.override["segment/9.m4s"] = lambda s=status: _http(b"", "video/iso.segment", ("Location", target), status=s)  # type: ignore[misc]
            reader, _ = _reader(fake)
            assert await _fails(reader) == [CODEC_LINE, fake.init]
        assert other.requests == []


@pytest.mark.parametrize(
    "name, response",
    [
        ("segment/9.m4s", lambda: _http(_media(9), "video/iso.segment", status=404)),
        ("segment/9.m4s", lambda: _http(_media(9), "video/iso.segment", status=206)),
        ("segment/9.m4s", lambda: _http(_media(9), "video/mp4")),
        ("segment/9.m4s", lambda: _http(_media(9), "text/html")),
        ("segment/9.m4s", lambda: _http(_media(9)[:-1], "video/iso.segment")),
        ("segment/9.m4s", lambda: _http(_media(9) + b"\x00", "video/iso.segment")),
        ("segment/9.m4s", lambda: _http(_box(b"mdat", b"x") + _box(b"moof"), "video/iso.segment")),
        ("segment/9.m4s", lambda: _http(_box(b"moof"), "video/iso.segment")),
        ("segment/9.m4s", lambda: _http(_init(b"avc1", b"mp4a"), "video/iso.segment")),
        ("segment/9.m4s", lambda: _http(b"", "video/iso.segment")),
        ("segment/9.m4s", lambda: _http(b"<html>synthetic</html>", "video/iso.segment")),
        ("segment/9.m4s", lambda: _http(_media(9), "video/iso.segment", ("Content-Length", "999"), length=False)),
        ("segment/9.m4s", lambda: _http(_media(9), "video/iso.segment", ("Content-Length", str(MAX_SEGMENT_BYTES + 1)), length=False)),
        ("segment/9.m4s", lambda: _http(gzip.compress(_media(9)), "video/iso.segment", ("Content-Encoding", "gzip"))),
        ("segment/9.m4s", lambda: _http(_media(9), "video/iso.segment", ("Transfer-Encoding", "gzip"), length=False)),
        ("segment/9.m4s", lambda: _http(b"zz\r\n", "video/iso.segment", ("Transfer-Encoding", "chunked"), length=False)),
        ("init.mp4", lambda: _http(_init(b"avc1", b"mp4a"), "video/iso.segment")),
        ("init.mp4", lambda: _http(bytes(camera_video._MAX_INIT_BYTES + 1), "video/mp4")),
        ("playlist.m3u8", lambda: _http(_playlist(7, 8, 9).encode(), "text/plain")),
        ("playlist.m3u8", lambda: _http(b"\x1f\x8b-not-gzip", PLAYLIST_TYPE, ("Content-Encoding", "gzip"))),
        ("playlist.m3u8", lambda: _http(gzip.compress(b"#EXTM3U\n" + b"#" * 200_000), PLAYLIST_TYPE, ("Content-Encoding", "gzip"))),
        ("playlist.m3u8", lambda: _http(_playlist(7, 8, 9).encode(), PLAYLIST_TYPE, ("Content-Encoding", "br"))),
        ("playlist.m3u8", lambda: _http("#EXTM3U\n#café\n".encode(), PLAYLIST_TYPE)),
    ],
)
@async_test
async def test_bad_upstream_content_fails_closed(name: str, response: Callable[[], Response]) -> None:
    async with _ha() as fake:
        fake.override[name] = response
        reader, _ = _reader(fake)
        items = await _fails(reader)
        assert items == ([CODEC_LINE, fake.init] if name == "segment/9.m4s" else [])


@async_test
async def test_plain_chunked_and_unframed_bodies_are_read_within_the_limit() -> None:
    body = _media(9)
    chunked = b"%x\r\n%s\r\n%x\r\n%s\r\n0\r\n\r\n" % (5, body[:5], len(body) - 5, body[5:])
    async with _ha() as fake:
        fake.override["segment/9.m4s"] = lambda: _http(chunked, "video/iso.segment", ("Transfer-Encoding", "chunked"), length=False)
        fake.override["segment/10.m4s"] = lambda: _http(_media(10), "video/iso.segment; codecs=synthetic", length=False)
        windows = iter([(7, 8, 9), (8, 9, 10)])
        fake.override["playlist.m3u8"] = lambda: _http(_playlist(*next(windows)).replace("\n", "\r\n").encode(), PLAYLIST_TYPE)
        reader, _ = _reader(fake, max_segment_bytes=len(_media(10)))
        assert (await _take(reader, 4))[2:] == [body, _media(10)]
    for size in (len(body) - 1, 4):
        async with _ha() as fake:
            fake.override["segment/9.m4s"] = lambda: _http(chunked, "video/iso.segment", ("Transfer-Encoding", "chunked"), length=False)
            reader, _ = _reader(fake, max_segment_bytes=size)
            assert await _fails(reader) == [CODEC_LINE, fake.init]
    async with _ha() as fake:
        fake.override["segment/9.m4s"] = lambda: _http(body, "video/iso.segment", length=False)
        reader, _ = _reader(fake, max_segment_bytes=len(body) - 1)
        assert await _fails(reader) == [CODEC_LINE, fake.init]


@pytest.mark.parametrize(
    "text",
    [
        _playlist(),
        _playlist(7, 8, 9).replace("#EXTM3U\n", ""),
        _playlist(7, 8, 9).replace('#EXT-X-MAP:URI="init.mp4"\n', ""),
        _playlist(7, 8, 9).replace("init.mp4", "http://other.invalid/init.mp4"),
        _playlist(7, 8, 9).replace("init.mp4", "../init.mp4"),
        _playlist(7, 8, 9).replace('"init.mp4"', '"init.mp4",BYTERANGE="10@0"'),
        _playlist(7, 8, 9).replace("#EXT-X-TARGETDURATION:2\n", ""),
        _playlist(7, 8, 9).replace("#EXT-X-TARGETDURATION:2", "#EXT-X-TARGETDURATION:0"),
        _playlist(7, 8, 9).replace("#EXT-X-DISCONTINUITY-SEQUENCE:0\n", ""),
        _playlist(7, 8, 9).replace("#EXT-X-DISCONTINUITY-SEQUENCE:0", "#EXT-X-DISCONTINUITY-SEQUENCE:-1"),
        _playlist(7, 8, 9).replace("#EXT-X-DISCONTINUITY-SEQUENCE:0", "#EXT-X-DISCONTINUITY-SEQUENCE:00"),
        _playlist(7, 8, 9, extra="#EXT-X-DISCONTINUITY-SEQUENCE:0\n"),
        _playlist(7, 8, 9).replace("./segment/9.m4s", "http://other.invalid/segment/9.m4s"),
        _playlist(7, 8, 9).replace("./segment/9.m4s", "//other.invalid/segment/9.m4s"),
        _playlist(7, 8, 9).replace("./segment/9.m4s", "./segment/9.m4s?token=synthetic"),
        _playlist(7, 8, 9).replace("./segment/9.m4s", "./segment/../../config/9.m4s"),
        _playlist(7, 8, 9).replace("./segment/9.m4s", "/api/camera_proxy/camera.synthetic_other"),
        _playlist(7, 8, 9).replace("./segment/9.m4s", "./segment/9.0.m4s"),
        _playlist(7, 8, 9).replace("./segment/9.m4s", "./segment/09.m4s"),
        _playlist(7, 8, 9).replace("./segment/9.m4s", "./segment/99999999999.m4s"),
        _playlist(7, 8, 11),
        _playlist(9, 8),
        _playlist(7, 8, 9).replace("#EXTINF:2.000,\n./segment/9", "./segment/9"),
        _playlist(7, 8, 9) + "#EXTINF:2.000,\n",
        _playlist(7, 8, 9).replace("#EXTINF:2.000,\n./segment/9", "#EXTINF:nan,\n./segment/9"),
        _playlist(7, 8, 9).replace("#EXTINF:2.000,\n./segment/9", "#EXT-X-DISCONTINUITY\n#EXTINF:2.000,\n./segment/9"),
        _playlist(7, 8, 9, extra='#EXT-X-DISCONTINUITY\n#EXT-X-PRELOAD-HINT:TYPE=PART,URI="./segment/10.0.m4s"\n'),
        _playlist(7, 8, 9, extra='#EXT-X-KEY:METHOD=AES-128,URI="synthetic"\n'),
        _playlist(7, 8, 9, extra="#EXT-X-ENDLIST\n"),
        _playlist(7, 8, 9).replace("#EXTINF:2.000,\n./segment/9", "#EXT-X-BYTERANGE:10@0\n#EXTINF:2.000,\n./segment/9"),
        _playlist(*range(1, 40)),
        _filmed(11).replace("./segment/10.1.m4s", "http://other.invalid/segment/10.1.m4s"),
        _filmed(11).replace("./segment/10.1.m4s", "./segment/../10.1.m4s"),
        _filmed(11).replace("./segment/10.0.m4s", "./segment/10.4.m4s"),
        _filmed(11).replace("./segment/10.", "./segment/12."),
        _filmed(2).replace("./segment/7.1", "./segment/8.0"),
        _filmed(11).replace('10.0.m4s",INDEPENDENT=YES', '10.0.m4s",BYTERANGE="10@0"'),
        _playlist(7, 8, 9) + "#synthetic\n" * 600,
    ],
)
@async_test
async def test_media_playlist_is_parsed_strictly(text: str) -> None:
    async with _ha() as fake:
        fake.playlist = lambda n: text
        reader, _ = _reader(fake)
        assert await _fails(reader) == []
        # Nothing a playlist names is ever requested: only the fixed paths were asked for.
        assert fake.paths() == [f"{BASE}/playlist.m3u8?{COLD}", f"{BASE}/playlist.m3u8"]


@pytest.mark.parametrize(
    "later",
    [
        _playlist(11, 12, 13),  # the window moved past the next segment
        _playlist(3, 4, 5),  # the source restarted its numbering
        _playlist(10, 11, 12, discontinuity_sequence=1),  # restart marker has left the window
        _playlist(8, 9).replace("#EXTINF", "#EXT-X-DISCONTINUITY\n#EXTINF", 1) + "#EXT-X-DISCONTINUITY\n#EXTINF:2.000,\n./segment/10.m4s\n",
    ],
)
@async_test
async def test_gap_restart_and_discontinuity_end_the_stream(later: str) -> None:
    async with _ha() as fake:
        fake.playlist = lambda n: _playlist(7, 8, 9) if n == 0 else later
        reader, _ = _reader(fake)
        assert await _fails(reader) == [CODEC_LINE, fake.init, _media(9)]
        assert fake.paths(".m4s") == [f"{BASE}/segment/9.m4s"]


@async_test
async def test_join_after_restart_waits_for_old_init_to_leave_ha_buffer() -> None:
    async with _ha() as fake:
        fake.playlist = lambda n: _playlist(7 + n, 8 + n, 9 + n, discontinuity_sequence=1)
        old_init = fake.init + _box(b"free", b"previous generation")
        fake.override["init.mp4"] = lambda: _http(old_init if fake.playlists < 3 else fake.init, "video/mp4")
        reader, pauses = _reader(fake)
        assert await _take(reader, 3) == [CODEC_LINE, fake.init, _media(11)]
        assert pauses == [2.0, 2.0]
        assert fake.paths("/init.mp4") == [f"{BASE}/init.mp4"]


@async_test
async def test_join_after_restart_refuses_another_restart_before_reading_init() -> None:
    async with _ha() as fake:
        fake.playlist = lambda n: _playlist(7 + n, 8 + n, 9 + n, discontinuity_sequence=1 + n)
        reader, _ = _reader(fake)
        assert await _fails(reader) == []
        assert fake.playlists == 2 and not fake.paths("/init.mp4")


@async_test
async def test_join_after_restart_times_out_if_old_init_cannot_be_excluded() -> None:
    async with _ha() as fake:
        fake.playlist = lambda n: _playlist(7, 8, 9, discontinuity_sequence=1)
        reader, _ = _reader(fake, start_timeout=0.15)
        assert await _fails(reader) == []
        assert fake.playlists >= 1 and not fake.paths("/init.mp4")


@async_test
async def test_stalled_source_is_bounded() -> None:
    async with _ha() as fake:
        fake.playlist = lambda n: _playlist(7, 8, 9)
        reader, pauses = _reader(fake, stall_timeout=0.05)
        assert await _fails(reader) == [CODEC_LINE, fake.init, _media(9)]
        assert 2 <= len(pauses) < 40


@pytest.mark.parametrize("name", ["playlist.m3u8", "init.mp4", "segment/9.m4s"])
@async_test
async def test_hung_request_times_out(name: str) -> None:
    async with _ha() as fake:
        fake.hang.add(name)
        reader, _ = _reader(fake, timeout=0.1, start_timeout=0.2)
        await asyncio.wait_for(_fails(reader), 3)


@pytest.mark.parametrize("name", ["playlist.m3u8", "segment/9.m4s"])
@async_test
async def test_cancel_and_close_release_every_connection(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    writers: list[asyncio.StreamWriter] = []
    opener = asyncio.open_connection

    async def spy(*args: Any, **kwargs: Any) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        reader, writer = await opener(*args, **kwargs)
        writers.append(writer)
        return reader, writer

    monkeypatch.setattr(asyncio, "open_connection", spy)
    async with _ha() as fake:
        fake.hang.add(name)
        reader, _ = _reader(fake)
        task = asyncio.create_task(_take(reader, 9))
        while not any(name in path for path in fake.paths()):
            await asyncio.sleep(0.005)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert writers and all(writer.transport.is_closing() for writer in writers)
        await asyncio.sleep(0.05)
        assert (fake.sockets, fake.closed) == (1, 1)
    async with _ha() as fake:
        reader, _ = _reader(fake)
        opened = len(writers)
        assert len(await _take(reader, 3)) == 3  # closed by the caller between segments
        assert len(writers) > opened and all(writer.transport.is_closing() for writer in writers)


@async_test
async def test_cancel_during_the_socket_exchange_drops_the_socket() -> None:
    async with _ha() as fake:
        held = asyncio.Event()

        def hold(command: dict[str, Any]) -> dict[str, Any]:
            held.set()
            return {"id": 99, "type": "pong"}

        fake.result = hold
        reader, _ = _reader(fake, start_timeout=0.3)
        await asyncio.wait_for(_fails(reader), 3)  # an unrelated reply is not waited past
        assert held.is_set() and fake.requests == []
        await asyncio.sleep(0.05)
        assert (fake.sockets, fake.closed) == (1, 1)


@pytest.mark.parametrize(
    "ha_url, token, options",
    [
        ("http://127.0.0.1:8123/api/websocket", SYNTHETIC_HA_TOKEN, {}),
        ("ws://127.0.0.1:8123/api/websocket?x=1", SYNTHETIC_HA_TOKEN, {}),
        ("ws://user:pass@127.0.0.1:8123/api/websocket", SYNTHETIC_HA_TOKEN, {}),
        ("ws://127.0.0.1:8123/api/hls", SYNTHETIC_HA_TOKEN, {}),
        ("ws://127.0.0.1:0/api/websocket", SYNTHETIC_HA_TOKEN, {}),
        ("ws://127.0.0.1:99999/api/websocket", SYNTHETIC_HA_TOKEN, {}),
        ("ws://127.0.0.1:8123/api/websocket", "", {}),
        ("ws://127.0.0.1:8123/api/websocket", "synthetic token\r\nX: y", {}),
        ("ws://127.0.0.1:8123/api/websocket", None, {}),
        (None, SYNTHETIC_HA_TOKEN, {}),
        ("ws://127.0.0.1:8123/api/websocket", SYNTHETIC_HA_TOKEN, {"timeout": 0}),
        ("ws://127.0.0.1:8123/api/websocket", SYNTHETIC_HA_TOKEN, {"start_timeout": float("inf")}),
        ("ws://127.0.0.1:8123/api/websocket", SYNTHETIC_HA_TOKEN, {"stall_timeout": float("nan")}),
        ("ws://127.0.0.1:8123/api/websocket", SYNTHETIC_HA_TOKEN, {"stall_timeout": -1}),
        ("ws://127.0.0.1:8123/api/websocket", SYNTHETIC_HA_TOKEN, {"max_segment_bytes": 0}),
        ("ws://127.0.0.1:8123/api/websocket", SYNTHETIC_HA_TOKEN, {"max_segment_bytes": MAX_SEGMENT_BYTES + 1}),
        ("ws://127.0.0.1:8123/api/websocket", SYNTHETIC_HA_TOKEN, {"timeout": "5"}),
    ],
)
def test_invalid_configuration_raises_the_fixed_error(ha_url: Any, token: Any, options: dict[str, Any]) -> None:
    with pytest.raises(VideoError) as caught:
        CameraVideoReader(ha_url, token, **options)
    assert caught.value.args == ("video unavailable",) and caught.value.__context__ is None
    assert isinstance(CameraVideoReader("wss://ha.invalid/api/websocket", SYNTHETIC_HA_TOKEN), CameraVideoReader)


@async_test
async def test_unreachable_origin_fails_and_nothing_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    async with _ha() as fake:
        url = fake.url
    reader = CameraVideoReader(url, SYNTHETIC_HA_TOKEN, start_timeout=1)
    assert await _fails(reader) == []
    async with _ha() as fake:
        fake.override["segment/9.m4s"] = lambda: _http(b"synthetic detail", "video/iso.segment", status=500)
        reader, _ = _reader(fake)
        await _fails(reader)
    # The stand-in server may log what it received; nothing on the reader's side may log at all,
    # including the WebSocket client, whose debug output would otherwise print the credential.
    ours = [record for record in caplog.records if not record.name.startswith("websockets.server")]
    assert not [record for record in ours if record.name.startswith(("panel_gateway", "websockets"))]
    assert not [record for record in ours if SYNTHETIC_HA_TOKEN in record.getMessage()]
