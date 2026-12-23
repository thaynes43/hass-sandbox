"""Published art for admitted Home displays: posters, countdown and notice images (OP1327).

Read-only, and separate from the wall photo frame: :class:`ArtFrame` has its own cache,
budgets and worker, and works whether or not the photo publisher is bound.

A request names a revision, never a path. ``panel_gateway.art_reference`` decides
which revisions are published now and which approved ``/local/...`` path each one
names. A revision is served while it is in that current set, an admitted display has
Home open and HA has reported the Home entities on this connection. That is checked
before the read, after the fetch, after the render and again before returning bytes. If the
sibling module is missing or returns anything unexpected, nothing is served. The
published map is reused until the upstream connection, scope or entity cache changes.

The upstream read is one unauthenticated GET of that path on the HA origin derived
from the configured WebSocket URL: no token, no cookies, no redirect (only 200),
bounded size and time, JPEG, PNG or WebP only. Whatever arrives is decoded within
fixed byte and pixel limits and re-encoded as a JPEG of at most 480x300 and 48000
bytes with every metadata block dropped: a landscape image fills the box, and a 2:3
poster comes out at 200x300.

A path is treated as immutable: once rendered, a revision is not fetched again while
it stays cached. The cache is shared by every display and tab and holds at most 32
revisions. A lookup drops entries whose revisions are no longer current. Reads of
one revision share a fetch. At most eight loads are pending, three upstream reads run
at once and one image is transformed at a time. A failed revision can be tried again
after five seconds. Fetches and refusals draw on separate token buckets, so refusals
cannot delay a valid read. Errors carry a fixed reason only, and nothing here logs a
path, URL or upstream error text.
"""

from __future__ import annotations

import asyncio
import io
import re
from collections import OrderedDict
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from functools import partial
from types import MappingProxyType
from typing import TYPE_CHECKING, Final

from PIL import Image, ImageOps

from panel_gateway.art_reference import MAX_PATH_SEGMENT, idle_art, poster_art
from panel_gateway.camera_reader import MAX_CAMERA_BYTES, CameraReader, CameraReadError
from panel_gateway.clock import Clock, MonotonicClock
from panel_gateway.connected import PROFILE_ID
from panel_gateway.photo_frame import FrameError, Reader, _Bucket
from panel_gateway.stills import (
    MALFORMED,
    TOO_LARGE_BYTES,
    TOO_LARGE_PIXELS,
    StillLimits,
    render_still,
)

if TYPE_CHECKING:
    from panel_gateway.gateway import Gateway

_JPEG: Final = b"\xff\xd8\xff"
_PNG: Final = b"\x89PNG\r\n\x1a\n"
_RIFF: Final = b"RIFF"
REVISION: Final = re.compile(r"[0-9a-f]{24}", re.ASCII)
# Defense in depth behind the sibling's own check: a plain /local path that is safe to
# put on a request line, with at most one short cache-busting parameter.
_SAFE_PATH: Final = re.compile(
    rf"/local(?:/[A-Za-z0-9_-][A-Za-z0-9._-]{{0,{MAX_PATH_SEGMENT - 1}}}){{1,8}}"
    r"(?:\?[a-z]{1,8}=[0-9]{1,20})?",
    re.ASCII,
)
_MAX_PATH: Final = 512
_MAX_CURRENT: Final = 256
_EMPTY_ART: Final[Mapping[str, str]] = MappingProxyType({})
_MAX_CACHED: Final = 32
_MAX_PENDING: Final = 8
_MAX_READS: Final = 3
_MAX_FAILED: Final = 64
_FAILURE_COOLDOWN: Final = 5.0
ART_LIMITS: Final = StillLimits(
    max_input_bytes=MAX_CAMERA_BYTES,
    max_width=480,
    max_height=300,
    max_output_bytes=48_000,
    quality=85,
    fallback_quality=72,
)


def _is_webp(source: bytes) -> bool:
    return source.startswith(_RIFF) and source[8:12] == b"WEBP"


def _webp_to_png(source: bytes, limits: StillLimits) -> bytes:
    """Decode one still WebP within ``limits`` and return a small metadata-free PNG."""
    try:
        im: Image.Image = Image.open(io.BytesIO(source), formats=("WEBP",))
        width, height = im.size
        if width < 1 or height < 1 or getattr(im, "is_animated", False):
            raise ValueError(MALFORMED)
        if width * height > limits.max_input_pixels:
            raise ValueError(TOO_LARGE_PIXELS)
        im.load()
        im = im.convert("RGBA" if im.mode in ("RGBA", "LA", "PA", "La", "RGBa") or "transparency" in im.info else "RGB")
        with suppress(Exception):  # a damaged EXIF block must not reject an image that decodes
            im = ImageOps.exif_transpose(im)
        im.thumbnail((limits.max_width, limits.max_height), Image.Resampling.LANCZOS, reducing_gap=3.0)
        out = Image.new("RGB", im.size, (0, 0, 0))
        if im.mode == "RGBA":
            out.paste(im, mask=im.getchannel("A"))
        else:
            out.paste(im)
        buf = io.BytesIO()
        out.save(buf, "PNG", compress_level=1)
        return buf.getvalue()
    except Image.DecompressionBombError:
        raise ValueError(TOO_LARGE_PIXELS) from None
    except ValueError as exc:
        reason = exc.args[0] if exc.args and exc.args[0] in (TOO_LARGE_PIXELS, MALFORMED) else MALFORMED
        raise ValueError(reason) from None
    except Exception:  # noqa: BLE001 - every decoder fault is the same opaque rejection
        raise ValueError(MALFORMED) from None


def render_art(source: bytes, limits: StillLimits = ART_LIMITS) -> bytes:
    """Convert one JPEG, PNG or WebP into a bounded, upright, metadata-free JPEG.

    Raises ``ValueError`` with a fixed message (no input content) for anything else.
    """
    if not isinstance(source, bytes):
        raise TypeError("source must be bytes")
    if len(source) > limits.max_input_bytes:
        raise ValueError(TOO_LARGE_BYTES)
    if _is_webp(source):
        source = _webp_to_png(source, limits)
    elif not source.startswith((_JPEG, _PNG)):
        raise ValueError(MALFORMED)
    return render_still(source, limits)


def _approved(path: object) -> str | None:
    """``path`` when both the sibling's check and the local one accept it unchanged."""
    if not isinstance(path, str) or len(path) > _MAX_PATH or not _SAFE_PATH.fullmatch(path):
        return None
    if "/." in path or ".." in path:
        return None
    try:
        from panel_gateway.art_reference import art_reference

        return path if path in (art_reference(path), idle_art(path)) else None
    except Exception:  # noqa: BLE001 - a missing or failing reference policy approves nothing
        return None


class ArtReader(CameraReader):
    """One unauthenticated GET of an approved art path on the HA origin."""

    _signatures: Mapping[bytes, bytes] = {b"image/jpeg": _JPEG, b"image/png": _PNG, b"image/webp": _RIFF}

    # The existing poster cache can store a PNG under a .jpg name. HA
    # labels it by extension. Only that publisher gets the extra prefix.
    _poster_signatures: Mapping[bytes, bytes | tuple[bytes, ...]] = {**_signatures, b"image/jpeg": (_JPEG, _PNG)}

    def __init__(self, ws_url: str, *, timeout: float = 5.0, max_bytes: int = MAX_CAMERA_BYTES) -> None:
        super().__init__(ws_url, lambda: "", frozenset(), timeout=timeout, max_bytes=max_bytes)

    async def __call__(self, entity_id: str) -> bytes:
        path = _approved(entity_id)
        if path is None:
            raise CameraReadError("path")
        try:
            async with asyncio.timeout(self._timeout):
                signatures = self._poster_signatures if poster_art(path) else self._signatures
                body = await self._fetch(self._art_request(path), signatures=signatures)
        except TimeoutError:
            reason = "timeout"
        except (OSError, EOFError, UnicodeError, asyncio.LimitOverrunError):
            reason = "transport"
        except CameraReadError as exc:
            reason = str(exc)
        else:
            if body.startswith((_JPEG, _PNG)) or _is_webp(body):
                return body
            reason = "image"
        raise CameraReadError(reason)

    def _art_request(self, path: str) -> bytes:
        # No Authorization and no cookies: /local is HA's public static path.
        return (
            f"GET {path} HTTP/1.1\r\nHost: {self._authority}\r\n"
            "Accept: image/jpeg, image/png, image/webp\r\nAccept-Encoding: identity\r\n"
            "Cache-Control: no-cache, no-store\r\nConnection: close\r\n\r\n"
        ).encode("ascii")


class ArtFrame:
    def __init__(
        self,
        gateway: Gateway,
        reader: Reader,
        *,
        clock: Clock | None = None,
        render: Callable[[bytes, StillLimits], bytes] = render_art,
        limits: StillLimits = ART_LIMITS,
    ) -> None:
        self._gw = gateway
        self._reader = reader
        self._render = render
        self._limits = limits
        self._clock = clock or MonotonicClock()
        # Five cards can each need an image at once and then rotate; a refill of one a
        # second covers rotation without letting a display drive upstream reads freely.
        self._fetches = _Bucket(self._clock, burst=12, per_second=1.0)
        self._misses = _Bucket(self._clock, burst=20, per_second=0.5)
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="art-frame")
        self._reads: asyncio.Semaphore | None = None
        self._current_key: tuple[int, int, frozenset[str], frozenset[str]] | None = None
        self._current_art: Mapping[str, str] = _EMPTY_ART
        self._cache: OrderedDict[str, tuple[str, bytes]] = OrderedDict()
        self._failed_until: dict[str, float] = {}
        self._inflight: dict[str, tuple[str, asyncio.Task[bytes]]] = {}
        self._closed = False

    def permits(self, profile_id: str) -> bool:
        """Only the read-only everyday profile, and only when it may open Home."""
        profile = self._gw.config.policy.profiles.get(profile_id)
        return profile_id == PROFILE_ID and profile is not None and "home" in profile.views and not profile.actions

    def deny(self) -> str:
        """Count a refused request; the reason to answer with (``throttled`` once clamped)."""
        return "not_found" if self._misses.take() else "throttled"

    def current(self) -> Mapping[str, str]:
        """Every revision published now and its approved path; empty when unsure (fail closed)."""
        upstream = self._gw.upstream
        # A room can keep the same entities in scope after the last display leaves Home.
        if self._closed or not self._gw.home_active or not upstream.scope_ready(frozenset()):
            if self._current_key is not None:
                self._current_key = None
                self._current_art = _EMPTY_ART
                self._revoke(_EMPTY_ART)
            return _EMPTY_ART
        # Include both scopes: a dropped entity is revoked as soon as demand changes,
        # and an added one only counts once HA has delivered its subscription snapshot.
        key = (upstream.generation, upstream.state_revision, upstream.desired, upstream.subscribed)
        if key != self._current_key:
            art = self._published(upstream.desired & upstream.subscribed)
            self._current_key = key
            self._current_art = MappingProxyType(art)
            self._revoke(art)
        return self._current_art

    def _published(self, scope: frozenset[str]) -> dict[str, str]:
        try:
            policy = self._gw.config.policy
            upstream = self._gw.upstream
            ready = policy.view_entities("home") & scope
            if not ready:
                return {}
            states = {e: s for e in ready if isinstance(s := upstream.states.get(e), str)}
            attributes = {e: dict(a) for e in ready if e in states and isinstance(a := upstream.attributes.get(e), dict)}
            from panel_gateway.art_reference import current_art

            published = current_art(policy, states, attributes)
            if not isinstance(published, dict) or len(published) > _MAX_CURRENT:
                return {}
            art: dict[str, str] = {}
            for revision, path in published.items():
                if not isinstance(revision, str) or not REVISION.fullmatch(revision) or _approved(path) is None:
                    return {}  # one bad entry means the mapping cannot be trusted
                art[revision] = path
            return art
        except Exception:  # noqa: BLE001 - a missing or failing reference policy publishes nothing
            return {}

    def _is_current(self, revision: str, path: str) -> bool:
        return self.current().get(revision) == path

    def _revoke(self, art: Mapping[str, str]) -> None:
        """Drop every cached image whose revision no longer names the same published path."""
        for revision in [r for r, (path, _) in self._cache.items() if art.get(r) != path]:
            del self._cache[revision]

    async def get(self, revision: str) -> bytes:
        if not isinstance(revision, str) or not REVISION.fullmatch(revision):
            raise FrameError(self.deny())
        path = self.current().get(revision)
        if path is None:
            raise FrameError(self.deny())
        hit = self._cache.get(revision)
        if hit is not None:
            self._cache.move_to_end(revision)
            return hit[1]
        if (retry_at := self._failed_until.get(revision)) is not None:
            if self._clock.now() < retry_at:
                raise FrameError("unavailable")
            del self._failed_until[revision]
        pending = self._inflight.get(revision)
        if pending is not None and pending[0] == path:
            task = pending[1]
        else:
            if pending is not None or len(self._inflight) >= _MAX_PENDING or not self._fetches.take():
                raise FrameError("throttled")
            task = asyncio.create_task(self._load(revision, path))
            self._inflight[revision] = (path, task)
            task.add_done_callback(partial(self._load_finished, revision))
        try:
            data = await asyncio.shield(task)
        except FrameError:
            raise
        except Exception:  # noqa: BLE001 - every fault is the same opaque refusal
            raise FrameError("unavailable") from None
        if not self._is_current(revision, path):
            raise FrameError("not_found")  # revoked or changed while this caller waited
        return data

    def _load_finished(self, revision: str, task: asyncio.Task[bytes]) -> None:
        pending = self._inflight.get(revision)
        if pending is not None and pending[1] is task:
            del self._inflight[revision]
        # A waiting HTTP request can be canceled while the shared task finishes.
        if not task.cancelled():
            task.exception()

    async def _load(self, revision: str, path: str) -> bytes:
        if self._reads is None:
            self._reads = asyncio.Semaphore(_MAX_READS)
        data: bytes | None = None
        try:
            async with self._reads:
                raw = await self._reader(path) if self._is_current(revision, path) else None
            if raw is not None and self._is_current(revision, path):
                loop = asyncio.get_running_loop()
                # One worker: images are transformed strictly one at a time.
                data = await loop.run_in_executor(self._worker, self._render, bytes(raw), self._limits)
        except Exception:  # noqa: BLE001 - reader and decoder faults are not logged or exposed
            data = None
        if not self._is_current(revision, path):
            raise FrameError("not_found")  # stale after the fetch or render: drop it
        if not data or len(data) > self._limits.max_output_bytes or not data.startswith(_JPEG):
            now = self._clock.now()
            self._failed_until = {key: until for key, until in self._failed_until.items() if now < until}
            while len(self._failed_until) >= _MAX_FAILED:
                del self._failed_until[next(iter(self._failed_until))]
            self._failed_until[revision] = now + _FAILURE_COOLDOWN
            raise FrameError("unavailable")
        self._cache[revision] = (path, data)
        self._cache.move_to_end(revision)
        while len(self._cache) > _MAX_CACHED:
            self._cache.popitem(last=False)
        return data

    def close(self) -> None:
        self._closed = True
        self._current_key = None
        self._current_art = _EMPTY_ART
        self._cache.clear()
        self._failed_until.clear()
        for _, task in self._inflight.values():
            task.cancel()
        self._inflight.clear()
        self._worker.shutdown(wait=False, cancel_futures=True)
