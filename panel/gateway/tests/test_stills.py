"""Still resizing and caching: bounds, orientation, metadata, input guards and the LRU/TTL cache.

Every image is generated in the test from gradients, flat shapes or seeded noise; no
image file is stored or read.
"""

from __future__ import annotations

import io
import math
import random
import struct
import zlib
from collections.abc import Callable
from typing import Any, cast

import pytest
from PIL import Image, ImageChops, ImageCms, ImageDraw, ImageFile, ImageStat

from panel_gateway import stills
from panel_gateway.stills import (
    MALFORMED,
    TOO_LARGE_BYTES,
    TOO_LARGE_PIXELS,
    StillCache,
    StillLimits,
    compose_frame,
    render_still,
)

MARKER = b"SYNTHETIC-LOCATION-MARKER"
GPS_IFD = 0x8825


# --- synthetic sources -------------------------------------------------------------


def scene(width: int, height: int) -> Image.Image:
    """Smooth gradients plus a few flat shapes: a stand-in for an ordinary photo."""
    red = Image.linear_gradient("L").resize((width, height))
    green = Image.radial_gradient("L").resize((width, height))
    blue = red.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    im = Image.merge("RGB", (red, green, blue))
    draw = ImageDraw.Draw(im)
    for i in range(6):
        x, y = width * i // 7, height * (i % 3) // 4
        draw.rectangle((x, y, x + width // 10, y + height // 8), fill=(40 * i, 200 - 30 * i, 90))
        draw.ellipse((x, height - y - height // 6, x + width // 12, height - y), fill=(220, 30 * i, 140))
    return im


def noise(width: int, height: int, seed: int = 1194) -> Image.Image:
    return Image.frombytes("RGB", (width, height), random.Random(seed).randbytes(width * height * 3))


def quadrants(width: int, height: int) -> Image.Image:
    """Four flat colours, so every flip and rotation is identifiable after JPEG coding."""
    im = Image.new("RGB", (width, height))
    draw = ImageDraw.Draw(im)
    w, h = width // 2, height // 2
    draw.rectangle((0, 0, w - 1, h - 1), fill=(255, 0, 0))
    draw.rectangle((w, 0, width - 1, h - 1), fill=(0, 255, 0))
    draw.rectangle((0, h, w - 1, height - 1), fill=(0, 0, 255))
    draw.rectangle((w, h, width - 1, height - 1), fill=(255, 255, 0))
    return im


def jpeg(im: Image.Image, **kwargs: object) -> bytes:
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=92, **kwargs)
    return buf.getvalue()


def png(im: Image.Image, **kwargs: object) -> bytes:
    buf = io.BytesIO()
    im.save(buf, "PNG", **kwargs)
    return buf.getvalue()


def exif_with(orientation: int | None = None, gps: bool = False) -> Image.Exif:
    exif = Image.Exif()
    exif[0x010E] = MARKER.decode()  # ImageDescription
    exif[0x013B] = "Synthetic Artist"
    if orientation is not None:
        exif[0x0112] = orientation
    if gps:
        exif[GPS_IFD] = {1: "N", 2: (51.0, 30.0, 12.5), 3: "W", 4: (0.0, 7.0, 39.0)}
    return exif


def decode(data: bytes) -> Image.Image:
    im = Image.open(io.BytesIO(data))
    im.load()
    return im


def jpeg_markers(data: bytes) -> list[int]:
    """Marker bytes of every JPEG segment up to start-of-scan."""
    assert data[:2] == b"\xff\xd8"
    markers, pos = [], 2
    while pos < len(data):
        assert data[pos] == 0xFF
        marker = data[pos + 1]
        markers.append(marker)
        if marker == 0xDA:
            break
        (length,) = struct.unpack(">H", data[pos + 2 : pos + 4])
        pos += 2 + length
    return markers


def psnr(a: Image.Image, b: Image.Image) -> float:
    diff = ImageChops.difference(a.convert("RGB"), b.convert("RGB"))
    mse = sum(v * v for v in ImageStat.Stat(diff).rms) / 3
    return math.inf if mse == 0 else 10 * math.log10(255 * 255 / mse)


def png_chunk(kind: bytes, payload: bytes) -> bytes:
    return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload))


def png_header_only(width: int, height: int) -> bytes:
    """A PNG whose IHDR claims ``width`` x ``height`` with a tiny IDAT: decoding it would be a bomb."""
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    idat = zlib.compress(b"\x00" * 64)
    return b"\x89PNG\r\n\x1a\n" + png_chunk(b"IHDR", ihdr) + png_chunk(b"IDAT", idat) + png_chunk(b"IEND", b"")


def assert_still(data: bytes, limits: StillLimits = stills.DEFAULT_LIMITS) -> Image.Image:
    assert len(data) <= limits.max_output_bytes
    im = decode(data)
    assert im.format == "JPEG"
    assert im.mode == "RGB"
    assert im.width <= limits.max_width and im.height <= limits.max_height
    return im


def assert_no_metadata(data: bytes) -> None:
    markers = jpeg_markers(data)
    assert all(not 0xE1 <= m <= 0xEF for m in markers), [hex(m) for m in markers]  # APP1..APP15: EXIF, XMP, ICC
    assert 0xFE not in markers  # COM
    assert MARKER not in data and b"Synthetic Artist" not in data and b"Exif" not in data
    im = decode(data)
    assert len(im.getexif()) == 0
    for key in ("exif", "icc_profile", "comment", "xmp", "dpi"):
        assert key not in im.info


# --- output bounds and quality --------------------------------------------------------


@pytest.mark.parametrize(
    ("size", "expected"),
    [
        ((3200, 2400), (1440, 1080)),  # 4:3 photo, height bound
        ((3840, 1080), (1920, 540)),  # panorama, width bound
        ((2560, 1440), (1920, 1080)),  # exact 16:9
        ((1080, 1920), (608, 1080)),  # portrait
    ],
)
def test_large_jpeg_fits_the_display_box_with_its_aspect(size: tuple[int, int], expected: tuple[int, int]) -> None:
    out = render_still(jpeg(scene(*size)))
    assert assert_still(out).size == expected


def test_small_images_are_not_upscaled() -> None:
    for source in (jpeg(scene(640, 480)), png(scene(320, 200)), png(Image.new("RGB", (1, 1), (9, 9, 9)))):
        before = decode(source).size
        assert assert_still(render_still(source)).size == before


def test_normal_photo_keeps_quality_in_one_encode(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []
    real = stills._encode

    def counting(im: Image.Image, quality: int) -> bytes:
        calls.append(quality)
        return real(im, quality)

    monkeypatch.setattr(stills, "_encode", counting)
    source = scene(1920, 1080)
    out = render_still(png(source))
    assert calls == [stills.DEFAULT_LIMITS.quality]
    assert psnr(assert_still(out), source) > 38


def test_noise_is_held_to_the_byte_limit_within_four_encodes(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[int, int]] = []
    real = stills._encode

    def counting(im: Image.Image, quality: int) -> bytes:
        calls.append((im.width * im.height, quality))
        return real(im, quality)

    monkeypatch.setattr(stills, "_encode", counting)
    out = render_still(png(noise(1920, 1080)))
    im = assert_still(out)
    assert 2 <= len(calls) <= 4
    assert im.width * im.height >= 200_000  # degraded, not collapsed
    assert abs(im.width / im.height - 16 / 9) < 0.02


def fake_encoder(
    size_for: Callable[[int, int], int], calls: list[tuple[int, int]]
) -> Callable[[Image.Image, int], bytes]:
    def encode(im: Image.Image, quality: int) -> bytes:
        calls.append((im.width * im.height, quality))
        return b"\0" * size_for(im.width * im.height, quality)

    return encode


def test_third_encode_corrects_a_near_miss_from_the_measured_size(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[int, int]] = []
    bytes_per_kpx = {85: 160, 70: 155, 60: 150}  # a miss at q85 and a near miss at q70
    monkeypatch.setattr(stills, "_encode", fake_encoder(lambda px, q: px * bytes_per_kpx[q] // 1000, calls))
    out = render_still(png(scene(1920, 1080)))
    limits = stills.DEFAULT_LIMITS
    assert [q for _, q in calls] == [limits.quality, limits.fallback_quality, limits.floor_quality]
    assert len(out) <= limits.max_output_bytes
    assert calls[1][0] == 1920 * 1080  # q70 alone was predicted to fit
    assert calls[2][0] > 1_500_000  # sized from the measured miss, not the worst-case cap


def test_fourth_encode_guarantees_the_byte_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    budget = stills.DEFAULT_LIMITS.max_output_bytes
    calls: list[tuple[int, int]] = []
    monkeypatch.setattr(stills, "_encode", fake_encoder(lambda px, q: budget + 1 if px > budget else px, calls))
    out = render_still(png(scene(1920, 1080)))
    assert len(calls) == 4 and calls[3][0] <= budget
    assert len(out) <= budget


def test_an_image_no_encode_can_fit_is_a_value_error(monkeypatch: pytest.MonkeyPatch) -> None:
    budget = stills.DEFAULT_LIMITS.max_output_bytes
    calls: list[tuple[int, int]] = []
    monkeypatch.setattr(stills, "_encode", fake_encoder(lambda px, q: budget + 1, calls))
    with pytest.raises(ValueError, match=stills.UNENCODABLE):
        render_still(png(scene(640, 480)))
    assert len(calls) == 4


def test_detailed_photo_prefers_lower_quality_over_lower_resolution() -> None:
    # Moderate texture over a scene: too big at the first quality, fine at the fallback.
    base = scene(1920, 1080)
    textured = Image.blend(base, noise(1920, 1080, seed=7), 0.12)
    out = render_still(png(textured))
    assert assert_still(out).size == (1920, 1080)


def test_custom_limits_are_honoured() -> None:
    limits = StillLimits(max_width=320, max_height=320, max_output_bytes=20_000)
    out = render_still(png(noise(900, 600)), limits)
    im = assert_still(out, limits)
    assert im.width <= 320 and len(out) <= 20_000


@pytest.mark.parametrize(
    "kwargs",
    [
        {"max_input_bytes": 0},
        {"max_width": 0},
        {"max_output_bytes": 100},
        {"quality": 99},
        {"quality": 60, "fallback_quality": 70},
    ],
)
def test_invalid_limits_are_rejected(kwargs: dict[str, int]) -> None:
    with pytest.raises(ValueError):
        StillLimits(**kwargs)


# --- orientation and metadata ---------------------------------------------------------

EXPECTED_TRANSPOSE: dict[int, Callable[[Image.Image], Image.Image]] = {
    1: lambda im: im,
    2: lambda im: im.transpose(Image.Transpose.FLIP_LEFT_RIGHT),
    3: lambda im: im.transpose(Image.Transpose.ROTATE_180),
    4: lambda im: im.transpose(Image.Transpose.FLIP_TOP_BOTTOM),
    5: lambda im: im.transpose(Image.Transpose.TRANSPOSE),
    6: lambda im: im.transpose(Image.Transpose.ROTATE_270),
    7: lambda im: im.transpose(Image.Transpose.TRANSVERSE),
    8: lambda im: im.transpose(Image.Transpose.ROTATE_90),
}


def corner_colours(im: Image.Image) -> list[tuple[int, ...]]:
    w, h = im.size
    rgb = im.convert("RGB")
    points = [(w // 4, h // 4), (3 * w // 4, h // 4), (w // 4, 3 * h // 4), (3 * w // 4, 3 * h // 4)]
    return [tuple(round(c / 64) for c in rgb.getpixel(p)) for p in points]  # type: ignore[union-attr]


@pytest.mark.parametrize("orientation", range(1, 9))
@pytest.mark.parametrize("encoder", ["jpeg", "png"])
def test_exif_orientation_is_applied_and_removed(orientation: int, encoder: str) -> None:
    source = quadrants(400, 200)
    exif = exif_with(orientation=orientation)
    data = jpeg(source, exif=exif) if encoder == "jpeg" else png(source, exif=exif)
    out = assert_still(render_still(data))
    expected = EXPECTED_TRANSPOSE[orientation](source)
    assert out.size == expected.size
    assert corner_colours(out) == corner_colours(expected)
    assert out.getexif().get(0x0112) is None


def test_rotated_large_jpeg_is_bounded_in_upright_space() -> None:
    # Stored 3000x2000 landscape, displayed portrait: bound is 1080 high in the upright frame.
    data = jpeg(quadrants(3000, 2000), exif=exif_with(orientation=6))
    out = assert_still(render_still(data))
    assert out.size == (720, 1080)
    assert corner_colours(out) == corner_colours(quadrants(3000, 2000).transpose(Image.Transpose.ROTATE_270))


def test_mpo_uses_its_primary_image() -> None:
    buf = io.BytesIO()
    quadrants(3000, 2000).save(buf, "MPO", save_all=True, append_images=[scene(3000, 2000)], exif=exif_with(gps=True))
    out = render_still(buf.getvalue())
    assert corner_colours(assert_still(out)) == corner_colours(quadrants(3000, 2000))
    assert_no_metadata(out)


def test_jpeg_metadata_including_location_is_stripped() -> None:
    data = jpeg(
        scene(800, 600),
        exif=exif_with(gps=True),
        icc_profile=b"\x00" * 128 + MARKER,
        comment=MARKER,
        xmp=b"<x:xmpmeta>" + MARKER + b"</x:xmpmeta>",
        dpi=(300, 300),
    )
    source = decode(data)
    assert source.getexif().get_ifd(GPS_IFD), "fixture must carry GPS"
    assert MARKER in data
    assert_no_metadata(render_still(data))


def test_png_metadata_is_stripped() -> None:
    from PIL import PngImagePlugin

    info = PngImagePlugin.PngInfo()
    info.add_text("Location", MARKER.decode())
    info.add_text("Comment", MARKER.decode(), zip=True)
    info.add_itxt("XML:com.adobe.xmp", MARKER.decode())
    data = png(scene(500, 300), pnginfo=info, exif=exif_with(gps=True), icc_profile=b"\x00" * 128 + MARKER)
    assert MARKER in data  # the tEXt chunk is stored uncompressed
    assert_no_metadata(render_still(data))


# --- colour modes ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "make",
    [
        lambda: png(scene(300, 200).convert("RGBA")),
        lambda: png(scene(300, 200).convert("LA")),
        lambda: png(scene(300, 200).convert("L")),
        lambda: png(scene(300, 200).convert("1")),
        lambda: png(scene(300, 200).convert("P", palette=Image.Palette.ADAPTIVE)),
        lambda: png(scene(300, 200).convert("P"), transparency=0),
        lambda: png(scene(300, 200).convert("L").convert("I;16")),
        lambda: jpeg(scene(300, 200).convert("L")),
        lambda: jpeg(scene(300, 200).convert("CMYK")),
        lambda: jpeg(scene(3000, 2000).convert("CMYK")),
        lambda: jpeg(scene(3000, 2000).convert("L")),
    ],
)
def test_colour_modes_become_rgb_jpeg(make: Callable[[], bytes]) -> None:
    out = assert_still(render_still(make()))
    assert out.size in ((300, 200), (1620, 1080))


def test_alpha_is_flattened_over_black() -> None:
    im = Image.new("RGBA", (64, 64), (255, 255, 255, 0))
    ImageDraw.Draw(im).rectangle((0, 0, 31, 63), fill=(255, 255, 255, 255))
    out = assert_still(render_still(png(im)))
    assert max(out.getpixel((48, 32))) < 16  # type: ignore[arg-type]
    assert min(out.getpixel((8, 32))) > 240  # type: ignore[arg-type]


def test_sixteen_bit_png_keeps_its_tonal_range() -> None:
    gradient = Image.linear_gradient("L").resize((256, 64)).convert("I").point(lambda v: v * 257).convert("I;16")
    data = png(gradient)
    assert data[24] == 16  # IHDR bit depth
    out = assert_still(render_still(data))
    lo, hi = cast(tuple[int, int], out.convert("L").getextrema())
    assert lo < 8 and hi > 240


# --- input guards ---------------------------------------------------------------------


def test_compressed_input_limit_is_checked_before_decoding(monkeypatch: pytest.MonkeyPatch) -> None:
    def never(*_args: object, **_kwargs: object) -> Image.Image:
        raise AssertionError("decoder reached")

    monkeypatch.setattr(Image, "open", never)
    limits = StillLimits(max_input_bytes=1000)
    with pytest.raises(ValueError, match=TOO_LARGE_BYTES):
        render_still(b"\xff\xd8" + b"\x00" * 1000, limits)
    with pytest.raises(ValueError, match=TOO_LARGE_BYTES):
        StillCache(limits=limits).get(b"\x00" * 1001)


def test_pixel_limit_is_checked_from_the_header(monkeypatch: pytest.MonkeyPatch) -> None:
    def never(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("pixels decoded")

    small_jpeg = jpeg(scene(300, 200))
    monkeypatch.setattr(ImageFile.ImageFile, "load", never)
    for data in (png_header_only(5000, 3000), png_header_only(8000, 6000), png_header_only(50_000, 50_000)):
        with pytest.raises(ValueError, match=TOO_LARGE_PIXELS):
            render_still(data)
    with pytest.raises(ValueError, match=TOO_LARGE_PIXELS):
        render_still(small_jpeg, StillLimits(max_input_pixels=300 * 200 - 1))


def test_pixel_limit_allows_exactly_the_limit() -> None:
    assert_still(render_still(jpeg(scene(300, 200)), StillLimits(max_input_pixels=300 * 200)))


def malformed_inputs() -> list[bytes]:
    good_jpeg = jpeg(scene(400, 300))
    good_png = png(scene(400, 300))
    gif, bmp, webp = io.BytesIO(), io.BytesIO(), io.BytesIO()
    scene(40, 30).save(gif, "GIF")
    scene(40, 30).save(bmp, "BMP")
    frames = [scene(40, 30), quadrants(40, 30)]
    apng = io.BytesIO()
    frames[0].save(apng, "PNG", save_all=True, append_images=frames[1:])
    try:
        scene(40, 30).save(webp, "WEBP")
    except (KeyError, OSError):
        webp.write(b"RIFF\x00\x00\x00\x00WEBPVP8 ")
    corrupt_png = bytearray(good_png)
    corrupt_png[29] ^= 0xFF  # IHDR CRC
    return [
        b"",
        b"not an image at all " + MARKER,
        random.Random(3).randbytes(4096),
        good_jpeg[: len(good_jpeg) // 2],
        good_jpeg[:200],
        good_png[: len(good_png) // 2],
        bytes(corrupt_png),
        png_header_only(0, 10),
        b"\xff\xd8\xff\xe0" + MARKER,
        gif.getvalue(),
        bmp.getvalue(),
        webp.getvalue(),
        apng.getvalue(),
    ]


@pytest.mark.parametrize("index", range(13))
def test_malformed_or_unsupported_input_is_an_opaque_value_error(index: int) -> None:
    data = malformed_inputs()[index]
    with pytest.raises(ValueError) as caught:
        render_still(data)
    assert str(caught.value) in (MALFORMED, TOO_LARGE_PIXELS)
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None or caught.value.__suppress_context__
    assert MARKER.decode() not in str(caught.value)


def test_non_bytes_input_is_a_type_error() -> None:
    with pytest.raises(TypeError):
        render_still("image")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        StillCache().get(None)  # type: ignore[arg-type]


def test_bytearray_input_is_a_type_error() -> None:
    with pytest.raises(TypeError):
        render_still(bytearray(png(scene(64, 48))))  # type: ignore[arg-type]


@pytest.mark.filterwarnings("ignore:Corrupt EXIF data")
def test_damaged_exif_does_not_reject_a_decodable_image() -> None:
    data = bytearray(jpeg(scene(200, 100), exif=exif_with(orientation=6)))
    start = data.index(b"Exif\x00\x00") + 6
    data[start + 4 : start + 8] = b"\xff\xff\xff\x7f"  # first IFD offset far past the segment
    out = assert_still(render_still(bytes(data)))
    assert out.size in ((200, 100), (100, 200))


# --- cache ----------------------------------------------------------------------------


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class CountingRender:
    def __init__(self, size: int = 100) -> None:
        self.calls: list[bytes] = []
        self.size = size

    def __call__(self, source: bytes, limits: StillLimits) -> bytes:
        self.calls.append(source)
        return source[:1] * self.size


def test_default_cache_renders_and_hits() -> None:
    cache = StillCache()
    source = jpeg(scene(2400, 1600), exif=exif_with(gps=True))
    first = cache.get(source)
    assert cache.get(source) is first
    assert len(cache) == 1 and cache.size_bytes == len(first)
    assert_no_metadata(first)
    assert assert_still(first).size == (1620, 1080)


def test_cache_does_not_rerender_a_hit_and_is_keyed_by_content() -> None:
    render = CountingRender()
    cache = StillCache(render=render)
    cache.get(b"a-source")
    cache.get(b"a-" + b"source")
    cache.get(b"b-source")
    assert render.calls == [b"a-source", b"b-source"]


def test_cache_evicts_least_recently_used_by_entry_count() -> None:
    render = CountingRender()
    cache = StillCache(max_entries=2, render=render)
    cache.get(b"a")
    cache.get(b"b")
    cache.get(b"a")  # a is now most recent
    cache.get(b"c")  # evicts b
    assert len(cache) == 2
    cache.get(b"a")
    cache.get(b"b")
    assert render.calls == [b"a", b"b", b"c", b"b"]


def test_cache_evicts_to_stay_within_its_byte_budget() -> None:
    render = CountingRender(size=400)
    cache = StillCache(max_bytes=1000, render=render)
    for key in (b"a", b"b", b"c"):
        cache.get(key)
    assert len(cache) == 2 and cache.size_bytes == 800
    cache.get(b"a")  # evicted first
    assert render.calls == [b"a", b"b", b"c", b"a"]
    assert cache.size_bytes <= 1000


def test_oversized_output_is_returned_but_not_cached() -> None:
    render = CountingRender(size=2000)
    cache = StillCache(max_bytes=1000, render=render)
    cache.get(b"x")
    assert len(cache.get(b"x")) == 2000
    assert len(cache) == 0 and cache.size_bytes == 0
    assert len(render.calls) == 2


def test_cache_entries_expire_after_ttl() -> None:
    clock = Clock()
    render = CountingRender()
    cache = StillCache(ttl_seconds=60, clock=clock, render=render)
    cache.get(b"a")
    clock.now += 59.9
    cache.get(b"a")
    assert len(render.calls) == 1
    clock.now += 0.1
    cache.get(b"b")  # purges the expired entry
    assert len(cache) == 1 and cache.size_bytes == 100
    cache.get(b"a")
    assert render.calls == [b"a", b"b", b"a"]


def test_a_hit_does_not_extend_ttl() -> None:
    clock = Clock()
    render = CountingRender()
    cache = StillCache(ttl_seconds=10, clock=clock, render=render)
    cache.get(b"a")
    for _ in range(3):
        clock.now += 4
        cache.get(b"a")
    assert len(render.calls) == 2


def test_clear_empties_the_cache() -> None:
    render = CountingRender()
    cache = StillCache(render=render)
    cache.get(b"a")
    cache.clear()
    assert len(cache) == 0 and cache.size_bytes == 0
    cache.get(b"a")
    assert len(render.calls) == 2


def test_failed_render_is_not_cached() -> None:
    cache = StillCache()
    for _ in range(2):
        with pytest.raises(ValueError, match=MALFORMED):
            cache.get(b"garbage")
    assert len(cache) == 0


@pytest.mark.parametrize(
    "kwargs",
    [{"max_entries": 0}, {"max_bytes": 0}, {"ttl_seconds": 0}, {"ttl_seconds": math.inf}, {"ttl_seconds": math.nan}],
)
def test_invalid_cache_bounds_are_rejected(kwargs: dict[str, float]) -> None:
    with pytest.raises(ValueError):
        StillCache(**kwargs)  # type: ignore[arg-type]


def test_cache_holds_digests_not_sources() -> None:
    cache = StillCache(render=CountingRender())
    cache.get(MARKER * 10)
    assert all(len(k) == 32 for k in cache._entries)


@pytest.mark.parametrize("mode", ["RGB", "L"])
def test_color_key_pixels_are_hidden_before_encoding(mode: str) -> None:
    key = (240, 128, 144) if mode == "RGB" else 222
    source = Image.new(mode, (64, 64), key)
    source.paste("white", (0, 0, 32, 64))
    result = assert_still(render_still(png(source, transparency=key))).convert("L")
    assert result.getpixel((48, 32)) == 0
    assert result.getpixel((16, 32)) == 255


@pytest.mark.parametrize(("depth", "kind"), [(2, 0), (4, 0), (16, 2)])
def test_reject_inexact_png_color_key(depth: int, kind: int) -> None:
    header = struct.pack(">IIBBBBB", 1, 1, depth, kind, 0, 0, 0)
    key = b"\x00\x01" * (3 if kind == 2 else 1)
    sample = key if kind == 2 else bytes([1 << (8 - depth)])
    data = (
        b"\x89PNG\r\n\x1a\n"
        + png_chunk(b"IHDR", header)
        + png_chunk(b"tRNS", key)
        + png_chunk(b"IDAT", zlib.compress(b"\0" + sample))
        + png_chunk(b"IEND", b"")
    )
    with pytest.raises(ValueError, match=MALFORMED):
        render_still(data)


# --- composed frames --------------------------------------------------------------------


def _bands(width: int, height: int, orientation: int | None = None, icc: bytes | None = None) -> bytes:
    """Red, green and blue thirds along the longer side, so cropping and stretching both show."""
    im = Image.new("RGB", (width, height))
    wide = width >= height
    for n, color in enumerate(((210, 40, 40), (40, 190, 60), (40, 60, 210))):
        box = (width * n // 3, 0, width * (n + 1) // 3, height) if wide else (0, height * n // 3, width, height * (n + 1) // 3)
        im.paste(color, box)
    options: dict[str, Any] = {"icc_profile": icc} if icc else {}
    if orientation:
        exif = Image.Exif()
        exif[0x0112] = orientation
        options["exif"] = exif.tobytes()
    out = io.BytesIO()
    im.save(out, "JPEG", quality=95, subsampling=0, **options)
    return out.getvalue()


def _composed(source: bytes, width: int = 432, height: int = 554) -> Image.Image:
    im = Image.open(io.BytesIO(compose_frame(source, width, height)))
    assert im.format == "JPEG" and im.size == (width, height)
    return im.convert("RGB")


def _at(im: Image.Image, x: float, y: float) -> tuple[int, ...]:
    return cast("tuple[int, ...]", im.getpixel((round(x), round(y))))


def _strong(im: Image.Image, x: float, y: float) -> bool:
    return max(_at(im, x, y)) > 170


def _hue(im: Image.Image, x: float, y: float) -> int:
    pixel = _at(im, x, y)
    return pixel.index(max(pixel))


@pytest.mark.parametrize(("width", "height"), [(1600, 1200), (1000, 1000), (3000, 900), (900, 3000), (160, 120), (16, 9)])
def test_other_shapes_lie_whole_over_a_dark_copy_of_themselves(width: int, height: int) -> None:
    im = _composed(_bands(width, height))
    scale = min(432 / width, 554 / height)
    w, h = width * scale, height * scale
    left, top = (432 - w) / 2, (554 - h) / 2
    for n in range(3):  # every third is present, in place and unscaled along both sides
        x, y = (left + w * (n + 0.5) / 3, 277) if width >= height else (216, top + h * (n + 0.5) / 3)
        assert _hue(im, x, y) == n and _strong(im, x, y)
    for x, y in ((216, 2), (216, 551)) if top > left else ((2, 277), (429, 277)):
        assert 20 < max(_at(im, x, y)) < 150  # never bare, always behind


def test_photo_of_the_frames_shape_fills_it_and_rounding_leaves_no_hairline() -> None:
    for width, height in ((426, 568), (426, 566), (425, 568)):
        im = _composed(_bands(1200, 1600), width, height)
        assert all(_strong(im, x, y) for x in (1, width // 2, width - 2) for y in (1, height - 2))


def test_photo_is_never_cropped_even_when_it_nearly_fits() -> None:
    source = Image.new("RGB", (1200, 1600), (20, 60, 200))
    source.paste((230, 230, 40), (0, 0, 40, 1600))
    source.paste((230, 230, 40), (1160, 0, 1200, 1600))
    out = io.BytesIO()
    source.save(out, "JPEG", quality=95)
    im = _composed(out.getvalue(), 432, 554)  # 3:4 in a frame 4 percent wider
    edges = [x for x in range(432) if min(_at(im, x, 277)[:2]) > 170]
    assert min(edges) in range(6, 12) and max(edges) in range(420, 427)  # both marked edges are there


@pytest.mark.parametrize("orientation", [6, 8])
def test_stored_sideways_photo_is_composed_upright(orientation: int) -> None:
    im = _composed(_bands(1600, 1200, orientation))
    assert [_hue(im, 216, y) for y in (60, 277, 500)] == ([0, 1, 2] if orientation == 6 else [2, 1, 0])
    assert _strong(im, 12, 2) and _strong(im, 419, 551)


def test_embedded_color_profile_is_converted_and_a_broken_one_ignored() -> None:
    srgb = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    lab = ImageCms.ImageCmsProfile(ImageCms.createProfile("LAB")).tobytes()
    plain = _at(_composed(_bands(1200, 1600)), 216, 60)
    for ignored in (b"not a profile", lab, srgb + bytes(70_000)):
        assert _at(_composed(_bands(1200, 1600, icc=ignored)), 216, 60) == plain
    assert all(abs(a - b) <= 3 for a, b in zip(_at(_composed(_bands(1200, 1600, icc=srgb)), 216, 60), plain, strict=True))
    # The same profile with its red and blue primaries exchanged: the pixels must be read through it.
    swapped = srgb.replace(b"rXYZ", b"____").replace(b"bXYZ", b"rXYZ").replace(b"____", b"bXYZ")
    im = _composed(_bands(1200, 1600, icc=swapped))
    assert (_hue(im, 216, 60), _hue(im, 216, 500)) == (2, 0)


@pytest.mark.parametrize("source", [b"", b"not an image"])
def test_compose_refuses_what_it_cannot_decode(source: bytes) -> None:
    with pytest.raises(ValueError, match=MALFORMED):
        compose_frame(source, 432, 554)
