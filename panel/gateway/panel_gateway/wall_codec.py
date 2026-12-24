"""In-memory H.264 conversion for the 3x3 camera wall (OP1353).

Each decoder takes one camera's media in order, in pieces validated by CameraVideoReader.
The caller owns scheduling, tile freshness and the lifetime of the decoders and of the
single wall encoder.
"""

from __future__ import annotations

from collections.abc import Sequence
from io import BytesIO

import av
from av.video.reformatter import ColorRange, Colorspace, Interpolation, VideoReformatter
from PIL import Image, ImageDraw

from panel_gateway.camera_video import MAX_SEGMENT_BYTES

# Nine of these make a picture of 1920x1080, one pixel for each of the large display's.
FPS = 10
TILE_WIDTH = 640
TILE_HEIGHT = 360
# A tile holds its three planes one after another (width, height, where it begins), as the encoder takes them.
_LUMA = TILE_WIDTH * TILE_HEIGHT
_PLANES = (
    (TILE_WIDTH, TILE_HEIGHT, 0),
    (TILE_WIDTH // 2, TILE_HEIGHT // 2, _LUMA),
    (TILE_WIDTH // 2, TILE_HEIGHT // 2, _LUMA * 5 // 4),
)
_TILE_BYTES = _LUMA * 3 // 2
_BT601 = (5, 6)  # as H.264 numbers it, for 625 and for 525 lines
# A camera without parts sends ten seconds at once. It then plays at fewer pictures, so that nine such
# cameras hold less than 200 MiB.
_MAX_SAMPLES = 64
_MAX_PACKETS = 60 * 60  # one minute, the longest segment the reader takes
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

    # A display reads a video of this size as BT.709 with black at 16 and white at 235. A camera can send 0 to
    # 255 or say BT.601, and a still is RGB. A camera that names no matrix keeps its values.
    other = frame.format.is_rgb or frame.colorspace in _BT601
    return _packed(scaler.reformat(
        frame, TILE_WIDTH, TILE_HEIGHT, "yuv420p",
        interpolation=Interpolation.AREA, threads=1,
        dst_color_range=ColorRange.MPEG, dst_colorspace=Colorspace.ITU709 if other else None,
    ))


def still_tile(data: bytes) -> bytes:
    """A still that the gateway has already checked and scaled down."""
    with Image.open(BytesIO(data)) as still:
        return _tile(av.VideoFrame.from_image(still.convert("RGB")), VideoReformatter())


def _packed(frame: av.VideoFrame) -> bytes:
    """The planes without the unused bytes that can stand at the end of a line."""
    rows = []
    for plane, (width, height, _) in zip(frame.planes, _PLANES, strict=True):
        data, line = memoryview(plane), plane.line_size
        rows += [data[: width * height]] if line == width else [data[at : at + width] for at in range(0, line * height, line)]
    return b"".join(rows)


class TileDecoder:
    """One camera's pictures for the wall. It stays open: a part of a segment needs the pictures before it."""

    def __init__(self, init: bytes, skip: float = 0.0) -> None:
        """``skip``: how many seconds at the start are already old. They are decoded, but give no pictures."""
        if not 0 < len(init) <= 256 * 1024:
            raise ValueError("invalid clip size")
        self._init = init
        self._scaler = VideoReformatter()
        self._codec: av.VideoCodecContext | None = None
        self._slot = -1
        self._skip = skip
        self._from = 0.0

    def _open(self, stream: av.VideoStream) -> av.VideoCodecContext:
        seen = stream.cctx
        if (
            seen.name != "h264"
            or not (16 <= seen.width <= 1920 and 16 <= seen.height <= 1200)
            or seen.width * seen.height > _MAX_PIXELS
        ):
            raise ValueError("invalid camera format")
        codec = av.VideoCodecContext.create("h264", "r")
        codec.extradata = seen.extradata
        codec.width, codec.height = seen.width, seen.height
        codec.thread_count = 1
        codec.options = {"max_pixels": str(_MAX_PIXELS)}
        codec.skip_frame = "NONREF"
        return codec

    def decode(self, media: bytes) -> list[tuple[float, bytes]]:
        """At most FPS pictures a second, each with its time on the camera's own clock. The first piece opens on a keyframe."""
        if not 0 < len(media) <= MAX_SEGMENT_BYTES:
            raise ValueError("invalid clip size")
        tiles: list[tuple[float, bytes]] = []
        every = 1
        # Constrain probing too, before PyAV hands us the stream's decoder. Only
        # this BytesIO may supply data, including when a MOV track contains a dref.
        # The init segment describes the stream, so nothing else has to be probed.
        with av.open(
            BytesIO(self._init + media), "r", format="mov", io_open=_deny_open,
            options={"threads": "1", "max_pixels": str(_MAX_PIXELS)},
            container_options={
                "protocol_whitelist": "none",
                "enable_drefs": "0",
                "use_absolute_path": "0",
                "codec_whitelist": "h264,aac",
                "max_streams": "2",
                "probesize": "32",
                "analyzeduration": "1",
                "fpsprobesize": "0",
            },
        ) as source:
            stream, = source.streams.video
            codec = self._codec = self._codec or self._open(stream)
            for index, packet in enumerate(source.demux(stream)):
                if not packet.size:
                    break  # the end of this piece, not of the camera
                if index >= _MAX_PACKETS:
                    raise ValueError("too many camera frames")
                for frame in codec.decode(packet):
                    if frame.is_corrupt or frame.time is None or (frame.width, frame.height) != (stream.cctx.width, stream.cctx.height):
                        raise ValueError("invalid camera frame")
                    slot = int(frame.time * FPS)
                    if self._slot < 0 and not frame.key_frame:
                        raise ValueError("missing keyframe")
                    if slot < self._slot:
                        raise ValueError("camera clock went back")
                    if self._slot < 0:
                        self._from = frame.time + self._skip
                    if frame.time < self._from:
                        self._slot = slot
                        continue
                    if self._slot < 0 or slot >= self._slot + every:
                        if len(tiles) == _MAX_SAMPLES:
                            del tiles[1::2]
                            every *= 2
                        tiles.append((frame.time, _tile(frame, self._scaler)))
                        self._slot = slot
        return tiles


def _offline() -> bytes:
    tile = Image.new("RGB", (TILE_WIDTH, TILE_HEIGHT))
    draw = ImageDraw.Draw(tile)
    x, y = TILE_WIDTH // 2, TILE_HEIGHT // 2
    ink = (139, 151, 165)
    draw.rounded_rectangle((x - 23, y - 13, x + 7, y + 13), 5, outline=ink, width=3)
    draw.line(((x + 7, y - 5), (x + 20, y - 13), (x + 20, y + 13), (x + 7, y + 5)), ink, 3)
    slash = (x - 22, y - 22, x + 22, y + 22)
    draw.line(slash, "black", 10)
    draw.line(slash, ink, 3)
    return _packed(av.VideoFrame.from_image(tile).reformat(format="yuv420p"))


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
                     "maxrate": "8M", "bufsize": "8M"},
        )
        self._stream.codec_context.color_range = ColorRange.MPEG
        self._stream.codec_context.colorspace = Colorspace.ITU709

    def encode(self, tiles: Sequence[bytes | None]) -> bytes:
        """Encode one row-major frame. The first chunk includes the codec line."""
        if self._stream is None:
            raise ValueError("closed wall")
        if len(tiles) != 9 or any(t is not None and len(t) != _TILE_BYTES for t in tiles):
            raise ValueError("invalid camera tiles")
        frame = av.VideoFrame(TILE_WIDTH * 3, TILE_HEIGHT * 3, "yuv420p")
        views = [memoryview(_OFFLINE if tile is None else tile) for tile in tiles]
        for plane, (width, height, first) in zip(frame.planes, _PLANES, strict=True):
            pixels, line = memoryview(plane), plane.line_size
            for index, data in enumerate(views):
                to = index // 3 * height * line + index % 3 * width
                for at in range(first, first + width * height, width):
                    pixels[to : to + width] = data[at : at + width]
                    to += line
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
