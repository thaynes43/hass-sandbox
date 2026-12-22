"""In-memory H.264 conversion for the 3x3 camera wall (OP1353).

Each decode consumes one independent fragment sequence validated by CameraVideoReader.
The caller owns scheduling, tile freshness and the lifetime of a single wall encoder.
"""

from __future__ import annotations

from collections.abc import Sequence
from io import BytesIO

import av
from av.video.reformatter import Interpolation, VideoReformatter
from PIL import Image, ImageDraw

from panel_gateway.camera_video import MAX_SEGMENT_BYTES

FPS = 5
TILE_WIDTH = 384
TILE_HEIGHT = 216
_ROW = TILE_WIDTH * 3
_TILE_BYTES = _ROW * TILE_HEIGHT
_MAX_SAMPLES = 60
_MAX_PACKETS = 60 * _MAX_SAMPLES // FPS
_MAX_FRAGMENT = 4 * 1024 * 1024
# Allow both the 1600x1200 4:3 camera and padded 1080p at one pixel budget.
_MAX_PIXELS = 1920 * 1088


def _deny_open(url: str, flags: int, options: dict[str, str]) -> object:
    raise ValueError("external media reference")


def _tile(frame: av.VideoFrame, scaler: VideoReformatter) -> bytes:
    # Center-crop the original YUV planes without allocating a full-size RGB copy.
    # Keep both crop offsets even for subsampled chroma.
    width = min(frame.width, frame.height * TILE_WIDTH // TILE_HEIGHT)
    height = min(frame.height, frame.width * TILE_HEIGHT // TILE_WIDTH)
    if (width, height) != (frame.width, frame.height):
        frame.crop_left = (frame.width - width) // 2 & ~1
        frame.crop_right = frame.width - width - frame.crop_left
        frame.crop_top = (frame.height - height) // 2 & ~1
        frame.crop_bottom = frame.height - height - frame.crop_top
        frame.apply_cropping(unaligned=True)

    rgb = scaler.reformat(
        frame, TILE_WIDTH, TILE_HEIGHT, "rgb24",
        interpolation=Interpolation.FAST_BILINEAR, threads=1,
    )
    plane = rgb.planes[0]
    if plane.line_size == _ROW and plane.buffer_size == _TILE_BYTES:
        return bytes(plane)
    return rgb.to_image().tobytes()


def decode(init: bytes, segment: bytes) -> list[bytes]:
    """Sample video at FPS relative to the segment's first presentation timestamp."""
    if not 0 < len(init) <= 256 * 1024 or not 0 < len(segment) <= MAX_SEGMENT_BYTES:
        raise ValueError("invalid clip size")
    tiles: list[bytes] = []
    scaler = VideoReformatter()
    # Constrain probing too, before PyAV hands us the stream's decoder. Only
    # this BytesIO may supply data, including when a MOV track contains a dref.
    with av.open(
        BytesIO(init + segment), "r", format="mov", io_open=_deny_open,
        options={"threads": "1", "max_pixels": str(_MAX_PIXELS)},
        container_options={
            "protocol_whitelist": "none",
            "enable_drefs": "0",
            "use_absolute_path": "0",
            "codec_whitelist": "h264,aac",
            "max_streams": "2",
        },
    ) as source:
        stream, = source.streams.video
        codec = stream.cctx
        width, height = codec.width, codec.height
        if (
            codec.name != "h264"
            or not (16 <= width <= 1920 and 16 <= height <= 1200)
            or width * height > _MAX_PIXELS
        ):
            raise ValueError("invalid camera format")
        codec.thread_count = 1
        codec.options = {"max_pixels": str(_MAX_PIXELS)}
        codec.skip_frame = "NONREF"
        first: int | None = None
        last_slot = -1
        for index, packet in enumerate(source.demux(stream)):
            if index >= _MAX_PACKETS and packet.size:  # allow the final drain packet
                raise ValueError("too many camera frames")
            for frame in packet.decode():
                if frame.is_corrupt or frame.pts is None or (frame.width, frame.height) != (width, height):
                    raise ValueError("invalid camera frame")
                if first is None:
                    if not frame.key_frame:
                        raise ValueError("missing keyframe")
                    first = frame.pts
                slot = int((frame.pts - first) * stream.time_base * FPS)
                if tiles and slot > last_slot + 1:
                    # Non-reference frames may have been skipped. Preserve PTS
                    # spacing with shared references, even at the clip boundary.
                    tiles.extend([tiles[-1]] * (min(slot, _MAX_SAMPLES) - last_slot - 1))
                if slot >= _MAX_SAMPLES:
                    return tiles
                if slot > last_slot:
                    tiles.append(_tile(frame, scaler))
                    last_slot = slot
                    if len(tiles) == _MAX_SAMPLES:
                        return tiles
    if not tiles:
        raise ValueError("empty camera clip")
    return tiles


def _offline() -> bytes:
    tile = Image.new("RGB", (TILE_WIDTH, TILE_HEIGHT))
    draw = ImageDraw.Draw(tile)
    x, y = TILE_WIDTH // 2, TILE_HEIGHT // 2
    ink = (139, 151, 165)
    draw.rounded_rectangle((x - 14, y - 8, x + 4, y + 8), 3, outline=ink, width=2)
    draw.line(((x + 4, y - 3), (x + 12, y - 8), (x + 12, y + 8), (x + 4, y + 3)), ink, 2)
    slash = (x - 13, y - 13, x + 13, y + 13)
    draw.line(slash, "black", 6)
    draw.line(slash, ink, 2)
    return tile.tobytes()


_OFFLINE = _offline()


class _Sink:
    """Non-seekable muxer output, emptied on each tick."""

    def __init__(self) -> None:
        self.data = bytearray()

    def write(self, data: bytes) -> int:
        if len(self.data) + len(data) > _MAX_FRAGMENT:
            raise ValueError("wall fragment too large")
        self.data.extend(data)
        return len(data)

    def drain(self) -> bytes:
        chunk = bytes(self.data)
        self.data.clear()
        return chunk


class WallEncoder:
    """One silent, single-threaded output stream per active wall."""

    def __init__(self) -> None:
        self._sink = _Sink()
        self._scaler = VideoReformatter()
        self._tick = 0
        self._out = av.open(
            self._sink, "w", format="mp4",
            container_options={
                "movflags": "empty_moov+default_base_moof+frag_keyframe+skip_trailer",
                "flush_packets": "1",
            },
        )
        self._stream: av.VideoStream | None = self._out.add_stream(
            "libx264", rate=FPS, width=TILE_WIDTH * 3, height=TILE_HEIGHT * 3,
            pix_fmt="yuv420p", gop_size=FPS, thread_count=1,
            options={"preset": "ultrafast", "tune": "zerolatency", "crf": "24",
                     "maxrate": "4M", "bufsize": "4M"},
        )

    def encode(self, tiles: Sequence[bytes | None]) -> bytes:
        """Encode one row-major frame. The first chunk includes the codec line."""
        if self._stream is None:
            raise ValueError("closed wall")
        if len(tiles) != 9 or any(t is not None and len(t) != _TILE_BYTES for t in tiles):
            raise ValueError("invalid camera tiles")
        rgb = av.VideoFrame(TILE_WIDTH * 3, TILE_HEIGHT * 3, "rgb24")
        plane = rgb.planes[0]
        pixels = memoryview(plane)
        for index, tile in enumerate(tiles):
            data = memoryview(_OFFLINE if tile is None else tile)
            start = index // 3 * TILE_HEIGHT * plane.line_size + index % 3 * _ROW
            for row in range(TILE_HEIGHT):
                dst = start + row * plane.line_size
                pixels[dst : dst + _ROW] = data[row * _ROW : (row + 1) * _ROW]

        frame = self._scaler.reformat(rgb, format="yuv420p", threads=1)
        frame.pts = self._tick
        self._out.mux(self._stream.encode(frame))
        self._tick += 1
        chunk = self._sink.drain()
        if self._tick == 1:
            # Read profile, compatibility and level from our own muxer's
            # AVCDecoderConfigurationRecord in the newly written moov.
            offset = chunk.index(b"avcC\x01") + 5
            return f"avc1.{chunk[offset : offset + 3].hex().upper()}\n".encode("ascii") + chunk
        return chunk

    def close(self) -> None:
        """Discard the partial fragment when demand ends."""
        if self._stream is not None:
            self._stream = None
            try:
                self._out.close()
            finally:
                self._sink.data.clear()
