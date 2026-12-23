"""Bounded still-image resizing and caching for the panel media service.

Turns one untrusted JPEG or PNG into a display-ready JPEG: upright (EXIF orientation
applied), no larger than 1920x1080 and 300000 bytes, never upscaled, and with every
metadata block (EXIF, GPS, XMP, ICC, comments, PNG text) dropped. Compressed size and
pixel count are checked from the header before any pixel is decoded, and anything that
does not decode cleanly raises ``ValueError`` with a fixed message that carries none of
the input.

The library is synchronous. The connected runtime imports it only for the photo frame still (OP1310), and
Pillow is a runtime dependency for that. A caller on an event
loop should run :meth:`StillCache.get` in a worker thread; the cache is thread-safe.

Encoding is a fixed ladder of at most four encodes, never an open-ended search: one at
``quality`` fits normal photographs; a second at ``fallback_quality`` (smaller only if
the first result predicts it must be) covers detailed ones; a third at
``floor_quality`` sized from the second result covers near misses; and a fourth at a
pixel count that cannot exceed the byte limit is the guarantee for pathological noise.
"""

from __future__ import annotations

import hashlib
import io
import math
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass

from PIL import Image, ImageCms, ImageEnhance, ImageFilter

_ORIENTATION_TAG = 0x0112
_TRANSPOSE: dict[int, Image.Transpose] = {
    2: Image.Transpose.FLIP_LEFT_RIGHT,
    3: Image.Transpose.ROTATE_180,
    4: Image.Transpose.FLIP_TOP_BOTTOM,
    5: Image.Transpose.TRANSPOSE,
    6: Image.Transpose.ROTATE_270,
    7: Image.Transpose.TRANSVERSE,
    8: Image.Transpose.ROTATE_90,
}
_SWAPS_AXES = frozenset({5, 6, 7, 8})
_FORMATS = ("JPEG", "PNG")
_FILL_RATIO = 11 / 12
_FALLBACK_RATIO = 0.5  # measured q85 -> q70 size ratio on textured content is ~0.47
_MAX_PROFILE = 65_536
_HIGH_BIT_MODES = frozenset({"I", "I;16", "I;16L", "I;16B", "I;16N", "F"})

MALFORMED = "malformed or unsupported image"
TOO_LARGE_BYTES = "image exceeds the input byte limit"
TOO_LARGE_PIXELS = "image exceeds the input pixel limit"
UNENCODABLE = "image cannot be encoded within the output byte limit"


@dataclass(frozen=True, slots=True)
class StillLimits:
    """Input guards and output targets for one still."""

    max_input_bytes: int = 20 * 1024 * 1024
    max_input_pixels: int = 13_000_000
    max_width: int = 1920
    max_height: int = 1080
    max_output_bytes: int = 300_000
    quality: int = 85
    fallback_quality: int = 70
    floor_quality: int = 60

    def __post_init__(self) -> None:
        for name in ("max_input_bytes", "max_input_pixels", "max_width", "max_height", "max_output_bytes"):
            if getattr(self, name) < 1:
                raise ValueError(f"{name} must be positive")
        if self.max_output_bytes < 4096:
            raise ValueError("max_output_bytes must be at least 4096")
        if not 1 <= self.floor_quality <= self.fallback_quality <= self.quality <= 95:
            raise ValueError("qualities must satisfy 1 <= floor <= fallback <= quality <= 95")


DEFAULT_LIMITS = StillLimits()


def _fit(width: int, height: int, max_width: int, max_height: int) -> tuple[int, int]:
    """Largest size with the source aspect ratio inside the box; never larger than the source."""
    scale = min(1.0, max_width / width, max_height / height)
    if scale >= 1.0:
        return width, height
    return max(1, min(max_width, round(width * scale))), max(1, min(max_height, round(height * scale)))


def _orientation(im: Image.Image) -> int:
    """EXIF orientation 1-8; a missing or unreadable tag means upright."""
    try:
        value = im.getexif().get(_ORIENTATION_TAG, 1)
    except Exception:  # noqa: BLE001 - a damaged EXIF block must not reject an image that decodes
        return 1
    return value if isinstance(value, int) and value in range(1, 9) else 1


def _normalize(im: Image.Image) -> Image.Image:
    """Return RGB or RGBA (alpha is flattened after resizing, which Pillow does premultiplied)."""
    if "transparency" in im.info:
        # A color key is an alpha mask too. Never turn hidden colors into visible pixels.
        if im.mode not in ("RGB", "L", "P"):
            raise ValueError(MALFORMED)
        return im.convert("RGBA")
    if im.mode in ("RGB", "RGBA"):
        return im
    if im.mode in _HIGH_BIT_MODES:
        return im.convert("I").point(lambda v: v * (1 / 256)).convert("L").convert("RGB")
    if im.mode in ("LA", "La", "PA", "RGBa"):
        return im.convert("RGBA")
    return im.convert("RGB")


def _flatten(im: Image.Image) -> Image.Image:
    """Composite any alpha over black and return a metadata-free RGB image."""
    if im.mode == "RGBA":
        out = Image.new("RGB", im.size, (0, 0, 0))
        out.paste(im, mask=im.getchannel("A"))
        return out
    out = im.convert("RGB") if im.mode != "RGB" else im.copy()
    out.info.clear()
    return out


def _encode(im: Image.Image, quality: int) -> bytes:
    """Baseline 4:2:0 JPEG with no EXIF, ICC, XMP or comment segments."""
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=quality, subsampling=2, optimize=True, progressive=False)
    return buf.getvalue()


def _shrink(im: Image.Image, area_factor: float) -> Image.Image:
    if area_factor >= 1.0:
        return im
    side = math.sqrt(max(area_factor, 1e-9))
    size = (max(1, int(im.width * side)), max(1, int(im.height * side)))
    return im.resize(size, Image.Resampling.LANCZOS)


def _to_srgb(im: Image.Image, profile: object) -> Image.Image:
    """Convert from the embedded color profile. Phones save Display P3, which looks dull if read as sRGB."""
    if im.mode != "RGB" or not isinstance(profile, bytes) or not 0 < len(profile) <= _MAX_PROFILE:
        return im
    try:
        source = ImageCms.ImageCmsProfile(io.BytesIO(profile))
        converted = ImageCms.profileToProfile(im, source, ImageCms.createProfile("sRGB"), outputMode="RGB")
    except Exception:  # noqa: BLE001 - an unusable profile leaves the pixels as they are
        return im
    return converted or im


def _decode(
    source: bytes, limits: StillLimits, size: Callable[[int, int], tuple[int, int]] | None = None,
) -> Image.Image:
    """Header-check, draft, decode, resize and orient one image; any decoder fault is ``ValueError``.

    ``size`` maps the upright source size to the wanted one and may enlarge. It also asks for sRGB colors.
    """
    try:
        im: Image.Image = Image.open(io.BytesIO(source), formats=_FORMATS)
        width, height = im.size
        if width < 1 or height < 1:
            raise ValueError(MALFORMED)
        if width * height > limits.max_input_pixels:
            raise ValueError(TOO_LARGE_PIXELS)
        if im.format == "PNG" and getattr(im, "is_animated", False):
            raise ValueError(MALFORMED)
        orientation = _orientation(im)
        profile = im.info.get("icc_profile")
        swap = orientation in _SWAPS_AXES
        upright = (height, width) if swap else (width, height)
        target_w, target_h = size(*upright) if size else _fit(*upright, limits.max_width, limits.max_height)
        raw_target = (target_h, target_w) if swap else (target_w, target_h)
        if im.format in ("JPEG", "MPO") and raw_target != (width, height):
            im.draft("RGB", raw_target)  # DCT-domain 1/2, 1/4 or 1/8 decode, never below target
        im.load()
        # Pillow rescales non-8-bit samples without rescaling their color key.
        # IHDR bit depth is byte 24. Palette keys are indices, independent of depth.
        if im.format == "PNG" and "transparency" in im.info and im.mode != "P" and source[24] != 8:
            raise ValueError(MALFORMED)
        im = _normalize(im)
        if im.size != raw_target:
            im = im.resize(raw_target, Image.Resampling.LANCZOS, reducing_gap=3.0)
        if size:
            im = _to_srgb(im, profile)
        if orientation in _TRANSPOSE:
            im = im.transpose(_TRANSPOSE[orientation])
        return _flatten(im)
    except Image.DecompressionBombError:
        raise ValueError(TOO_LARGE_PIXELS) from None
    except ValueError as exc:
        if exc.args and exc.args[0] in (TOO_LARGE_PIXELS, MALFORMED):
            raise ValueError(exc.args[0]) from None
        raise ValueError(MALFORMED) from None
    except Exception:  # noqa: BLE001 - every decoder fault is the same opaque rejection
        raise ValueError(MALFORMED) from None


def render_still(source: bytes, limits: StillLimits = DEFAULT_LIMITS) -> bytes:
    """Convert one JPEG or PNG into a bounded, upright, metadata-free JPEG.

    Raises ``ValueError`` with a fixed message (no input content) when the input is too
    large, malformed, animated or not a JPEG/PNG.
    """
    if not isinstance(source, bytes):
        raise TypeError("source must be bytes")
    if len(source) > limits.max_input_bytes:
        raise ValueError(TOO_LARGE_BYTES)
    if not source:
        raise ValueError(MALFORMED)
    im = _decode(source, limits)
    budget = limits.max_output_bytes

    out = _encode(im, limits.quality)
    if len(out) <= budget:
        return out
    # Dropping to the fallback quality roughly halves a detailed photo; only when even
    # that cannot fit is the area cut in proportion, with a 10% margin.
    im = _shrink(im, budget * 0.9 / (len(out) * _FALLBACK_RATIO))
    out = _encode(im, limits.fallback_quality)
    if len(out) <= budget:
        return out
    # Size scales with area for the same content, so predict from the measured miss.
    im = _shrink(im, budget * 0.85 / len(out))
    out = _encode(im, limits.floor_quality)
    if len(out) <= budget:
        return out
    # Guarantee: at most one pixel per output byte. Baseline 4:2:0 JPEG at the floor
    # quality stays near 4 bits per pixel even on random noise, half of that bound.
    im = _shrink(im, budget / (im.width * im.height))
    out = _encode(im, limits.floor_quality)
    if len(out) <= budget:
        return out
    raise ValueError(UNENCODABLE)


def compose_frame(source: bytes, width: int, height: int, limits: StillLimits = DEFAULT_LIMITS) -> bytes:
    """One photo as a JPEG of exactly ``width`` by ``height``, never stretched and never on bare bars.

    A photo close to the frame's shape fills it and loses at most a twelfth of one side. Any other
    is shown whole over a blurred, darkened copy of itself, so the display never runs a filter.
    """
    if not isinstance(source, bytes):
        raise TypeError("source must be bytes")
    if len(source) > limits.max_input_bytes:
        raise ValueError(TOO_LARGE_BYTES)
    if not source:
        raise ValueError(MALFORMED)

    def size(w: int, h: int) -> tuple[int, int]:
        inside, cover = sorted((width / w, height / h))
        if inside / cover >= _FILL_RATIO:
            return max(width, round(w * cover)), max(height, round(h * cover))
        return max(1, min(width, round(w * inside))), max(1, min(height, round(h * inside)))

    photo = _decode(source, limits, size)
    left, top = (width - photo.width) // 2, (height - photo.height) // 2
    if photo.width >= width and photo.height >= height:
        out = photo.crop((-left, -top, width - left, height - top))
    else:
        out = _backdrop(photo, width, height)
        out.paste(photo, (left, top))
    for quality in (limits.quality, limits.fallback_quality, limits.floor_quality, 60, 50, 35, 20):
        data = _encode(out, quality)
        if len(data) <= limits.max_output_bytes:
            return data
    raise ValueError(UNENCODABLE)


def _backdrop(photo: Image.Image, width: int, height: int) -> Image.Image:
    """``photo`` cropped to fill, blurred and darkened. An eighth of the size holds all the detail left."""
    small_w, small_h = max(1, width // 8), max(1, height // 8)
    scale = max(small_w / photo.width, small_h / photo.height)
    # A panorama keeps only the strip that fills the frame, so a long one is never enlarged whole.
    crop_w, crop_h = min(photo.width, small_w / scale), min(photo.height, small_h / scale)
    x, y = (photo.width - crop_w) / 2, (photo.height - crop_h) / 2
    small = photo.resize((small_w, small_h), Image.Resampling.BILINEAR, box=(x, y, x + crop_w, y + crop_h))
    small = small.filter(ImageFilter.GaussianBlur(max(small_w, small_h) / 18))
    small = ImageEnhance.Brightness(ImageEnhance.Color(small).enhance(0.9)).enhance(0.6)
    return small.resize((width, height), Image.Resampling.BICUBIC)


@dataclass(slots=True)
class _Entry:
    data: bytes
    expires: float


class StillCache:
    """LRU + TTL cache from source bytes to rendered stills, bounded by entries and bytes.

    Keys are SHA-256 digests of the source, so the cache never holds input bytes. A render
    that fails is not cached; the ``ValueError`` propagates. Outputs larger than
    ``max_bytes`` are returned but not stored.
    """

    def __init__(
        self,
        *,
        limits: StillLimits = DEFAULT_LIMITS,
        max_entries: int = 32,
        max_bytes: int = 8 * 1024 * 1024,
        ttl_seconds: float = 600.0,
        clock: Callable[[], float] = time.monotonic,
        render: Callable[[bytes, StillLimits], bytes] = render_still,
    ) -> None:
        if max_entries < 1:
            raise ValueError("max_entries must be positive")
        if max_bytes < 1:
            raise ValueError("max_bytes must be positive")
        if not ttl_seconds > 0 or math.isinf(ttl_seconds):
            raise ValueError("ttl_seconds must be positive and finite")
        self.limits = limits
        self.max_entries = max_entries
        self.max_bytes = max_bytes
        self.ttl_seconds = float(ttl_seconds)
        self._clock = clock
        self._render = render
        self._entries: OrderedDict[bytes, _Entry] = OrderedDict()
        self._bytes = 0
        self._lock = threading.Lock()

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)

    @property
    def size_bytes(self) -> int:
        with self._lock:
            return self._bytes

    def get(self, source: bytes) -> bytes:
        """Return the rendered still for ``source``, rendering and caching it on a miss."""
        if not isinstance(source, bytes):
            raise TypeError("source must be bytes")
        if len(source) > self.limits.max_input_bytes:
            raise ValueError(TOO_LARGE_BYTES)
        key = hashlib.sha256(source).digest()
        with self._lock:
            now = self._clock()
            self._purge_expired(now)
            hit = self._entries.get(key)
            if hit is not None:
                self._entries.move_to_end(key)
                return hit.data
        data = self._render(source, self.limits)  # outside the lock: concurrent misses may both render
        with self._lock:
            self._store(key, data, self._clock())
        return data

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._bytes = 0

    def _drop(self, key: bytes) -> None:
        entry = self._entries.pop(key)
        self._bytes -= len(entry.data)

    def _purge_expired(self, now: float) -> None:
        for key in [k for k, e in self._entries.items() if e.expires <= now]:
            self._drop(key)

    def _store(self, key: bytes, data: bytes, now: float) -> None:
        if key in self._entries:
            self._drop(key)
        if len(data) > self.max_bytes:
            return
        self._purge_expired(now)
        while self._entries and (len(self._entries) >= self.max_entries or self._bytes + len(data) > self.max_bytes):
            self._drop(next(iter(self._entries)))
        self._entries[key] = _Entry(data, now + self.ttl_seconds)
        self._bytes += len(data)
