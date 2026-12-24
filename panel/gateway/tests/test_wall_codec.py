"""Small synthetic fMP4 clips and an end-to-end silent camera wall."""

from __future__ import annotations

from io import BytesIO

import av
import pytest

from panel_gateway.camera_video import _check_media, _init_codecs
from panel_gateway.wall_codec import (
    FPS,
    TILE_HEIGHT,
    TILE_WIDTH,
    TileDecoder,
    WallEncoder,
)


def _clip(width: int, height: int, count: int, step: int = 1, *, gop: int = 10, fragment: int = 0) -> tuple[bytes, bytes]:
    """10 fps, a keyframe per second, grayscale with bright top and bottom bars. A fragment per keyframe or of so many frames."""
    sink = BytesIO()
    cut = {"frag_duration": str(fragment * 100_000)} if fragment else {}
    with av.open(
        sink, "w", format="mp4",
        container_options={"movflags": "empty_moov+default_base_moof+skip_trailer" + "+frag_keyframe" * (not fragment), **cut},
    ) as out:
        stream = out.add_stream(
            "libx264", rate=10, width=width, height=height, thread_count=1,
            gop_size=gop, pix_fmt="yuv420p",
            options={"preset": "ultrafast", "tune": "zerolatency",
                     "x264-params": "scenecut=0:repeat-headers=1"},
        )
        for index in range(count):
            frame = av.VideoFrame(width, height, "yuv420p")
            y, u, v = frame.planes
            bar = bytes([235]) * (y.line_size * (height // 8))
            middle = bytes([32 + (index % 20) * 8]) * (y.buffer_size - len(bar) * 2)
            y.update(bar + middle + bar)
            u.update(bytes([128]) * u.buffer_size)
            v.update(bytes([128]) * v.buffer_size)
            frame.pts = index * step
            out.mux(stream.encode(frame))
        out.mux(stream.encode())
    data = sink.getvalue()
    split = data.index(b"moof") - 4
    init, segment = data[:split], data[split:]
    assert _init_codecs(init).startswith("avc1.")
    _check_media(segment)
    return init, segment


def decode(init: bytes, media: bytes) -> list[bytes]:
    return [tile for _, tile in TileDecoder(init).decode(media)]


def _fragments(media: bytes) -> list[bytes]:
    starts = [0]
    while (at := media.find(b"moof", starts[-1] + 8)) > 0:
        starts.append(at - 4)
    return [media[start:end] for start, end in zip(starts, [*starts[1:], len(media)], strict=True)]


def test_decode_samples_by_time_and_crops_center() -> None:
    init, media = _clip(128, 128, 20)
    decoder = TileDecoder(init)
    for second, fragment in enumerate(_fragments(media)):
        tiles = decoder.decode(fragment)
        assert [at for at, _ in tiles] == pytest.approx([second + index / FPS for index in range(FPS)])
        for index, (_, tile) in enumerate(tiles):
            assert len(tile) == TILE_WIDTH * TILE_HEIGHT * 3
            # Cropping to 16:9 removes both bars. A 10 fps source advances two
            # intensity steps between successive 5 fps samples.
            expected = (32 + (10 * second + 2 * index) * 8 - 16) * 255 / 219
            assert tile[0] == pytest.approx(expected, abs=6)
            assert tile[-1] == pytest.approx(expected, abs=6)


def test_a_part_without_a_keyframe_needs_the_parts_before_it() -> None:
    init, media = _clip(128, 128, 20, gop=20, fragment=5)
    whole, parts = decode(init, media), _fragments(media)
    assert len(parts) == 4 and len(whole) == 2 * FPS
    decoder = TileDecoder(init)
    assert [tile for part in parts for _, tile in decoder.decode(part)] == whole
    assert TileDecoder(init).decode(parts[1]) == []


def test_decode_caps_output_and_rejects_wrong_dimensions() -> None:
    init, media = _clip(64, 64, 122)
    tiles = TileDecoder(init).decode(media)
    assert len(tiles) == 60 and tiles[-1][0] == pytest.approx(12)  # the newest ones
    tile, = decode(*_clip(1600, 1200, 1))
    assert len(tile) == TILE_WIDTH * TILE_HEIGHT * 3
    assert tile[0] < 40 and tile[-1] < 40
    with pytest.raises(ValueError, match="camera format"):
        decode(*_clip(1936, 64, 1))
    with pytest.raises(ValueError, match="camera format"):
        decode(*_clip(64, 1216, 1))
    first, segment = _clip(128, 128, 10)
    _, changed = _clip(96, 96, 20)
    # A later in-band SPS changes the dimensions while the old init is active.
    with pytest.raises(ValueError, match="camera frame"):
        decode(first, segment + changed[changed.index(b"moof", 8) - 4 :])
    decoder = TileDecoder(first)
    decoder.decode(_fragments(_clip(128, 128, 20)[1])[1])
    with pytest.raises(ValueError, match="clock"):
        decoder.decode(segment)


def test_invalid_inputs_and_closed_encoder() -> None:
    with pytest.raises(ValueError):
        decode(b"", b"")
    with pytest.raises(ValueError):
        decode(bytes(256 * 1024 + 1), b"x")
    wall = WallEncoder()
    try:
        with pytest.raises(ValueError, match="tiles"):
            wall.encode([None] * 8)
        with pytest.raises(ValueError, match="tiles"):
            wall.encode([None] * 8 + [b"short"])
    finally:
        wall.close()
    wall.close()
    with pytest.raises(ValueError, match="closed"):
        wall.encode([None] * 9)


def test_wall_round_trip_preserves_order_timing_and_offline_mark() -> None:
    colors = [bytes([20 + 24 * i]) * (TILE_WIDTH * TILE_HEIGHT * 3) for i in range(9)]
    wall = WallEncoder()
    try:
        first = wall.encode(colors)
        more = [wall.encode(colors) for _ in range(FPS - 1)]
        more += [wall.encode([None] * 9) for _ in range(FPS + 1)]
    finally:
        wall.close()

    line, init = first.split(b"\n", 1)
    assert _init_codecs(init).startswith("avc1.")
    position = init.index(b"avcC") + 5
    assert line == b"avc1." + init[position : position + 3].hex().upper().encode("ascii")
    assert any(more[:FPS])
    fragments = [chunk for chunk in more if chunk]
    assert len(fragments) == 2
    for fragment in fragments:
        _check_media(fragment)
    with av.open(BytesIO(init + b"".join(fragments)), "r", options={"threads": "1"}) as video:
        assert not video.streams.audio
        stream, = video.streams.video
        assert stream.cctx.name == "h264"
        stream.cctx.thread_count = 1
        times: list[float] = []
        for index, frame in enumerate(video.decode(stream)):
            assert (frame.width, frame.height) == (TILE_WIDTH * 3, TILE_HEIGHT * 3)
            assert frame.time is not None
            times.append(frame.time)
            if index % FPS:
                continue
            assert frame.key_frame
            image = frame.to_image(threads=1)
            for i, color in enumerate(colors):
                left = i % 3 * TILE_WIDTH
                top = i // 3 * TILE_HEIGHT
                if index == 0:
                    center = (left + TILE_WIDTH // 2, top + TILE_HEIGHT // 2)
                    assert image.getpixel(center) == pytest.approx(tuple(color[:3]), abs=6)
                else:
                    assert image.getpixel((left + 8, top + 8)) == pytest.approx((0, 0, 0), abs=6)
                    center = (left + TILE_WIDTH // 2, top + TILE_HEIGHT // 2)
                    mark = image.crop((center[0] - 16, center[1] - 16, center[0] + 16, center[1] + 16))
                    assert max(mark.tobytes()) > 80
        assert times == pytest.approx([tick / FPS for tick in range(FPS * 2)])


def test_sparse_frames_retain_their_timestamps() -> None:
    frames = TileDecoder((clip := _clip(96, 54, 3, step=4))[0]).decode(clip[1])
    assert [at for at, _ in frames] == pytest.approx([0, 0.4, 0.8])
    assert len({tile for _, tile in frames}) == 3
