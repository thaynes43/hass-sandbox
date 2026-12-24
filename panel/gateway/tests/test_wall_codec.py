"""Small synthetic fMP4 clips and an end-to-end silent camera wall."""

from __future__ import annotations

import itertools
from io import BytesIO

import av
import pytest
from av.video.reformatter import ColorRange, Colorspace
from PIL import Image

from panel_gateway.camera_video import _check_media, _init_codecs
from panel_gateway.wall_codec import (
    FPS,
    TILE_HEIGHT,
    TILE_WIDTH,
    TileDecoder,
    WallEncoder,
    still_tile,
)

RATE = 2 * FPS  # of the made-up camera
LUMA = TILE_WIDTH * TILE_HEIGHT
SIZE = LUMA * 3 // 2


def _clip(
    width: int, height: int, count: int, step: int = 1, *, gop: int = RATE, fragment: int = 0,
    pixels: str = "yuv420p", matrix: int = 2, chroma: int = 128,
) -> tuple[bytes, bytes]:
    """Twice the wall's pictures a second, a keyframe per second, grayscale with bright top and bottom bars. A fragment per keyframe or of so many frames."""
    sink = BytesIO()
    cut = {"frag_duration": str(fragment * 1_000_000 // RATE)} if fragment else {}
    with av.open(
        sink, "w", format="mp4",
        container_options={"movflags": "empty_moov+default_base_moof+skip_trailer" + "+frag_keyframe" * (not fragment), **cut},
    ) as out:
        stream = out.add_stream(
            "libx264", rate=RATE, width=width, height=height, thread_count=1,
            gop_size=gop, pix_fmt=pixels,
            options={"preset": "ultrafast", "tune": "zerolatency",
                     "x264-params": "scenecut=0:repeat-headers=1"},
        )
        stream.codec_context.colorspace = matrix
        for index in range(count):
            frame = av.VideoFrame(width, height, pixels)
            y, u, v = frame.planes
            bar = bytes([235]) * (y.line_size * (height // 8))
            middle = bytes([32 + (index % 20) * 8]) * (y.buffer_size - len(bar) * 2)
            y.update(bar + middle + bar)
            u.update(bytes([chroma]) * u.buffer_size)
            v.update(bytes([chroma]) * v.buffer_size)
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
    init, media = _clip(128, 128, 2 * RATE)
    decoder = TileDecoder(init)
    for second, fragment in enumerate(_fragments(media)):
        tiles = decoder.decode(fragment)
        assert [at for at, _ in tiles] == pytest.approx([second + index / FPS for index in range(FPS)])
        for index, (_, tile) in enumerate(tiles):
            assert len(tile) == SIZE
            # Cropping to 16:9 removes both bars. The camera advances two steps of
            # brightness between two pictures of the wall. The color stays gray.
            expected = 32 + (RATE * second + 2 * index) % 20 * 8
            assert (tile[0], tile[LUMA - 1]) == pytest.approx((expected, expected), abs=4)
            assert (tile[LUMA], tile[-1]) == pytest.approx((128, 128), abs=1)


@pytest.mark.parametrize("size", [(640, 360), (480, 360), (360, 480)])
def test_a_still_fills_its_tile_like_the_live_picture(size: tuple[int, int]) -> None:
    out = BytesIO()
    Image.new("RGB", size, (200, 30, 30)).save(out, "JPEG", quality=90)
    tile = still_tile(out.getvalue())
    assert len(tile) == SIZE
    # Red as BT.709 has it, in the video's own color range, right up to the edges.
    for plane, want in ((tile[:LUMA], 73), (tile[LUMA : LUMA * 5 // 4], 111), (tile[LUMA * 5 // 4 :], 203)):
        assert max(abs(value - want) for value in plane) <= 3


@pytest.mark.parametrize(("pixels", "bar", "middle"), [("yuv420p", 235, 32), ("yuvj420p", 218, 43)])
def test_a_camera_with_the_full_range_comes_out_in_the_range_of_the_wall(pixels: str, bar: int, middle: int) -> None:
    # The same numbers mean another brightness in the full range: 0 to 255 there is 16 to 235 in the wall's video.
    tile = decode(*_clip(TILE_WIDTH, TILE_HEIGHT, 1, pixels=pixels))[0]
    for row, want in ((4, bar), (TILE_HEIGHT // 2, middle)):
        assert abs(tile[row * TILE_WIDTH + 9] - want) <= 2
    assert set(tile[LUMA:]) == {128}


@pytest.mark.parametrize(("matrix", "want"), [(1, (112, 110, 110)), (2, (112, 110, 110)), (5, (118, 108, 108)), (6, (118, 108, 108))])
def test_only_a_camera_that_says_bt601_is_converted_to_the_colors_of_the_wall(matrix: int, want: tuple[int, ...]) -> None:
    # 1 is BT.709 and 2 says nothing. The eleventh picture has a middle of 112.
    tile = decode(*_clip(TILE_WIDTH, TILE_HEIGHT, 11, matrix=matrix, chroma=110))[-1]
    middle = TILE_HEIGHT // 4 * TILE_WIDTH // 2 + 9
    got = tile[TILE_HEIGHT // 2 * TILE_WIDTH + 9], tile[LUMA + middle], tile[LUMA * 5 // 4 + middle]
    assert got == pytest.approx(want, abs=2)


def test_a_part_without_a_keyframe_needs_the_parts_before_it() -> None:
    init, media = _clip(128, 128, 2 * RATE, gop=2 * RATE, fragment=RATE // 2)
    whole, parts = decode(init, media), _fragments(media)
    assert len(parts) == 4 and len(whole) == 2 * FPS
    decoder = TileDecoder(init)
    assert [tile for part in parts for _, tile in decoder.decode(part)] == whole
    assert TileDecoder(init).decode(parts[1]) == []


def test_the_old_start_of_a_stream_gives_no_pictures() -> None:
    init, media = _clip(128, 128, 3 * RATE)
    whole, late = TileDecoder(init), TileDecoder(init, 1.5)
    first, second, third = _fragments(media)
    every = [tile for piece in (first, second, third) for tile in whole.decode(piece)]
    assert late.decode(first) == []
    assert [*late.decode(second), *late.decode(third)] == [tile for tile in every if tile[0] >= 1.5]
    assert every[0][0] == 0


@pytest.mark.parametrize("seconds", [2, 10, 30])
def test_a_long_piece_plays_at_fewer_pictures_from_its_first_to_its_last(seconds: int) -> None:
    init, media = _clip(64, 64, seconds * RATE)
    decoder = TileDecoder(init)
    tiles = decoder.decode(media)
    assert min(32, seconds * FPS) <= len(tiles) <= 64
    times = [at for at, _ in tiles]
    gaps = {round((after - at) * FPS) for at, after in itertools.pairwise(times)}
    assert len(gaps) == 1 and times[0] == 0 and times[-1] > seconds - (gaps.pop() + 1) / FPS


def test_decode_rejects_wrong_dimensions() -> None:
    tile, = decode(*_clip(1600, 1200, 1))
    assert len(tile) == SIZE
    assert tile[0] < 40 and tile[LUMA - 1] < 40
    with pytest.raises(ValueError, match="camera format"):
        decode(*_clip(1936, 64, 1))
    with pytest.raises(ValueError, match="camera format"):
        decode(*_clip(64, 1216, 1))
    first, segment = _clip(128, 128, RATE)
    _, changed = _clip(96, 96, 2 * RATE)
    # A later in-band SPS changes the dimensions while the old init is active.
    with pytest.raises(ValueError, match="camera frame"):
        decode(first, segment + changed[changed.index(b"moof", 8) - 4 :])
    decoder = TileDecoder(first)
    decoder.decode(_fragments(_clip(128, 128, 2 * RATE)[1])[1])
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
    grays = [30 + 24 * i for i in range(9)]
    colors = [bytes([gray]) * LUMA + bytes([128]) * (LUMA // 2) for gray in grays]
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
            assert (frame.color_range, frame.colorspace) == (ColorRange.MPEG, Colorspace.ITU709)
            assert frame.time is not None
            times.append(frame.time)
            if index % FPS:
                continue
            assert frame.key_frame
            image = frame.to_image(threads=1)
            for i, gray in enumerate(grays):
                left = i % 3 * TILE_WIDTH
                top = i // 3 * TILE_HEIGHT
                if index == 0:
                    center = (left + TILE_WIDTH // 2, top + TILE_HEIGHT // 2)
                    assert image.getpixel(center) == pytest.approx(((gray - 16) * 255 / 219,) * 3, abs=6)
                else:
                    assert image.getpixel((left + 8, top + 8)) == pytest.approx((0, 0, 0), abs=6)
                    center = (left + TILE_WIDTH // 2, top + TILE_HEIGHT // 2)
                    mark = image.crop((center[0] - 16, center[1] - 16, center[0] + 16, center[1] + 16))
                    assert max(mark.tobytes()) > 80
        assert times == pytest.approx([tick / FPS for tick in range(FPS * 2)])


def test_sparse_frames_retain_their_timestamps() -> None:
    frames = TileDecoder((clip := _clip(96, 54, 3, step=RATE // 5))[0]).decode(clip[1])
    assert [at for at, _ in frames] == pytest.approx([0, 0.2, 0.4])
    assert len({tile for _, tile in frames}) == 3
