"""Published art for admitted Home displays: posters, countdown and notice images (OP1327).

Read-only, and separate from the wall photo frame: :class:`ArtFrame` has its own cache,
budgets and worker, and works whether or not the photo publisher is bound.

A request names a revision, never a path. ``panel_gateway.art_reference`` decides
which revisions are published now and which approved ``/local/...`` path each one
names. A revision is served while it is in that current set, an admitted display has
Home open and HA has reported the Home entities on this connection. The covers of a room's
players are served in the same way while that room is open. That is checked
before the read, after the fetch, after the render and again before returning bytes. If the
sibling module is missing or returns anything unexpected, nothing is served. The
published map is reused until the upstream connection, scope or entity cache changes.

The upstream read is one GET of that path on the HA origin derived from the configured
WebSocket URL: no cookies, no redirect (only 200), bounded size and time, JPEG, PNG or
WebP only. It carries no credential, except for a media player's cover, which HA serves
only to an authenticated caller. Whatever arrives is decoded within fixed byte and pixel
limits and re-encoded as a JPEG with every metadata block dropped: at most 48000 bytes and
320x480 for a 2:3 poster or 360x360 for a cover, at most 180000 bytes and 960x600 for a
notice, whose sheet draws it as large. A countdown picture is composed instead (``render_wide``), at most 64000 bytes: the whole picture in the middle of
an 880x320 canvas that carries its own edges outward, so a card of any width can be covered
without cutting the picture.

A hidden film's poster can be read too, while the publisher lists it. It is on no card, so its
revision, which nobody can guess, is told only by the Movies sheet's own answers.

A path is treated as immutable: once rendered, a revision is not fetched again while it
stays cached, and every display and tab shares it. Posters are many and paged through, so
they have their own cache, loads and fetch budget (``_Lane``) and cannot push out or hold
up a countdown, notice or cover. A lookup drops entries that are known to be withdrawn.
While Home is closed or HA is away none of its pictures is served and the answer is ``unavailable``,
but the rendered bytes stay: reading every picture again is what left cards without one
after each visit to a room. Reads of one revision share a fetch, and one image is
transformed at a time. A picture that HA could not send is ``unavailable``, so a display asks
again soon. One that HA does not have, or that is no picture, is ``not_found``, and a display
asks for it seldom. Both can be read again after two seconds. Fetches and refusals draw on
separate token buckets, so refusals cannot delay a valid read. Errors carry a fixed reason
only, and nothing here logs a path, URL or upstream error text.
"""

from __future__ import annotations

import asyncio
import io
import re
from collections import OrderedDict
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import replace
from functools import partial
from itertools import islice
from types import MappingProxyType
from typing import TYPE_CHECKING, Final

from PIL import Image, ImageFilter, ImageOps

from panel_gateway.art_reference import (
    HOME_VIEW,
    MAX_PATH_SEGMENT,
    countdown_path,
    idle_art,
    player_art,
    poster_art,
)
from panel_gateway.camera_reader import MAX_CAMERA_BYTES, CameraReader, CameraReadError
from panel_gateway.clock import Clock, MonotonicClock
from panel_gateway.connected import PROFILE_ID
from panel_gateway.photo_frame import FrameError, Reader, _Bucket
from panel_gateway.stills import (
    MALFORMED,
    TOO_LARGE_BYTES,
    TOO_LARGE_PIXELS,
    StillLimits,
    _decode,
    render_still,
)

if TYPE_CHECKING:
    from panel_gateway.gateway import Gateway

_JPEG: Final = b"\xff\xd8\xff"
_PNG: Final = b"\x89PNG\r\n\x1a\n"
_RIFF: Final = b"RIFF"
REVISION: Final = re.compile(r"[0-9a-f]{24}", re.ASCII)
# Defense in depth behind the sibling's own check: a plain /local path that is safe to
# put on a request line, with at most one short cache-busting parameter, or a player's cover.
_SAFE_PATH: Final = re.compile(
    rf"/local(?:/[A-Za-z0-9_-][A-Za-z0-9._-]{{0,{MAX_PATH_SEGMENT - 1}}}){{1,8}}"
    r"(?:\?[a-z]{1,8}=[0-9]{1,20})?"
    r"|/api/media_player_proxy/media_player\.[a-z0-9_]{1,64}\?cache=[0-9a-f]{8,64}",
    re.ASCII,
)
_MAX_PATH: Final = 512
_MAX_CURRENT: Final = 256
_EMPTY_ART: Final[Mapping[str, str]] = MappingProxyType({})
_MAX_PENDING: Final = 96  # one full burst of posters; a waiting load holds no image
_MAX_FAILED: Final = 64
_FAILURE_COOLDOWN: Final = 2.0  # as long as a display's carousel waits before it asks again
_UNREAD: Final = frozenset({"timeout", "transport", "credential", "status"})  # says nothing about the picture
ART_LIMITS: Final = StillLimits(
    max_input_bytes=MAX_CAMERA_BYTES,
    max_width=480,
    max_height=300,
    max_output_bytes=48_000,
    quality=85,
    fallback_quality=72,
)
POSTER_LIMITS: Final = replace(ART_LIMITS, max_width=320, max_height=480)
COVER_LIMITS: Final = replace(ART_LIMITS, max_width=360, max_height=360)
# A notice alone in its sheet is up to half of a 1920 pixel display wide. The client refuses more
# bytes than this: change ``notice-view.ts`` with it.
NOTICE_LIMITS: Final = replace(ART_LIMITS, max_width=960, max_height=600, max_output_bytes=180_000)
# The widest card is a little under 2.75 times its height (1280x720). The client refuses more
# bytes than this: change ``Photo.svelte`` with it.
WIDE_LIMITS: Final = replace(
    ART_LIMITS, max_width=880, max_height=320, max_output_bytes=64_000, quality=80, fallback_quality=60,
)
_SHAPE: Final = 1.5  # a card is at least this many times as wide as it is high
_SEAM: Final = 24  # columns over which the picture gives way to its extension
_SHADE: Final = 90  # columns over which the extension darkens to _DEPTH of black
_DEPTH: Final = 0.6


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


def _columns(size: tuple[int, int], span: int, end: int) -> Image.Image:
    """A mask that rises from 0 at the left column to ``end`` at ``span`` and stays there."""
    row = Image.new("L", (size[0], 1))
    row.putdata([round(end * min(1.0, x / span)) for x in range(size[0])])
    return row.resize(size)


def _drawn_out(picture: Image.Image, canvas: int) -> Image.Image:
    """The picture centered on ``canvas`` columns. Each side stretches its outermost ones, softened and darkened."""
    width, height = picture.size
    left = (canvas - width) // 2
    if left <= _SEAM or width <= 4 * _SEAM:
        return picture
    out = Image.new("RGB", (canvas, height))
    size = (canvas - width - left + _SEAM, height)
    shade = _columns(size, _SHADE, round(255 * _DEPTH))
    for flip in (True, False):
        edge = picture.crop((0, 0, _SEAM, height)) if flip else picture.crop((width - _SEAM, 0, width, height))
        # Outermost column first, as it leaves the picture on the right.
        edge = edge if flip else ImageOps.mirror(edge)
        edge = edge.resize(size, Image.Resampling.BICUBIC).filter(ImageFilter.GaussianBlur(height / 20))
        edge.paste((6, 9, 16), mask=shade)
        out.paste(ImageOps.mirror(edge) if flip else edge, (left + _SEAM - size[0] if flip else canvas - size[0], 0))
    fade = _columns((width, height), _SEAM, 255)
    fade.paste(ImageOps.mirror(fade).crop((width // 2, 0, width, height)), (width // 2, 0))
    out.paste(picture, (left, 0), fade)
    return out


def render_wide(source: bytes, limits: StillLimits = WIDE_LIMITS) -> bytes:
    """The whole picture, centered on the full canvas, with its edges drawn out around it.

    The picture keeps its shape and loses nothing: ``object-fit: cover`` fills a card of any
    shape between ``_SHAPE`` and the canvas's. A wider picture is drawn out above and below first.
    """
    if not isinstance(source, bytes):
        raise TypeError("source must be bytes")
    if len(source) > limits.max_input_bytes:
        raise ValueError(TOO_LARGE_BYTES)
    if _is_webp(source):
        source = _webp_to_png(source, limits)
    elif not source.startswith((_JPEG, _PNG)):
        raise ValueError(MALFORMED)
    picture = _decode(source, limits)
    turned = _drawn_out(picture.transpose(Image.Transpose.ROTATE_90), round(picture.width / _SHAPE))
    picture = turned.transpose(Image.Transpose.ROTATE_270)
    picture = _drawn_out(picture, round(picture.height * limits.max_width / limits.max_height))
    buf = io.BytesIO()
    picture.save(buf, "PNG", compress_level=1)
    return render_still(buf.getvalue(), limits)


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
    """One GET of an approved art path on the HA origin; only a cover carries the token."""

    _signatures: Mapping[bytes, bytes] = {b"image/jpeg": _JPEG, b"image/png": _PNG, b"image/webp": _RIFF}

    # The existing poster cache can store a PNG under a .jpg name. HA
    # labels it by extension. Only that publisher gets the extra prefix.
    _poster_signatures: Mapping[bytes, bytes | tuple[bytes, ...]] = {**_signatures, b"image/jpeg": (_JPEG, _PNG)}
    # HA passes on the music provider's own label.
    _cover_signatures: Mapping[bytes, bytes] = {**_signatures, b"image/jpg": _JPEG}

    def __init__(
        self,
        ws_url: str,
        *,
        token: Callable[[], str] = lambda: "",
        timeout: float = 5.0,
        max_bytes: int = MAX_CAMERA_BYTES,
    ) -> None:
        super().__init__(ws_url, token, frozenset(), timeout=timeout, max_bytes=max_bytes)

    async def __call__(self, entity_id: str) -> bytes:
        path = _approved(entity_id)
        if path is None:
            raise CameraReadError("path")
        try:
            async with asyncio.timeout(self._timeout):
                signatures: Mapping[bytes, bytes | tuple[bytes, ...]] = self._signatures
                if poster_art(path):
                    signatures = self._poster_signatures
                elif player_art(path):
                    signatures = self._cover_signatures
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
        # No credential for /local, HA's public static path, and never a cookie.
        credential = f"Authorization: Bearer {self._credential()}\r\n" if player_art(path) else ""
        return (
            f"GET {path} HTTP/1.1\r\nHost: {self._authority}\r\n{credential}"
            "Accept: image/jpeg, image/png, image/webp\r\nAccept-Encoding: identity\r\n"
            "Cache-Control: no-cache, no-store\r\nConnection: close\r\n\r\n"
        ).encode("ascii")


class _Lane:
    """What one kind of picture may hold and ask for, apart from every other kind."""

    def __init__(self, clock: Clock, *, cached: int, burst: int, per_second: float) -> None:
        self.cached = cached
        self.cache: OrderedDict[str, tuple[str, bytes]] = OrderedDict()
        self.inflight: dict[str, tuple[str, asyncio.Task[bytes]]] = {}
        self.fetches = _Bucket(clock, burst=burst, per_second=per_second)
        self.reads = asyncio.Semaphore(3)

    def keep(self, revision: str, path: str, data: bytes) -> None:
        self.cache[revision] = (path, data)
        self.cache.move_to_end(revision)
        while len(self.cache) > self.cached:
            self.cache.popitem(last=False)


class ArtFrame:
    def __init__(
        self,
        gateway: Gateway,
        reader: Reader,
        *,
        clock: Clock | None = None,
        render: Callable[[bytes, StillLimits], bytes] = render_art,
        hidden: Callable[[], Mapping[str, str]] = dict,
    ) -> None:
        self._gw = gateway
        self._reader = reader
        self._render = render
        self._hidden = hidden
        self._clock = clock or MonotonicClock()
        # At most 96 x 48 kB and 48 x 180 kB: under 14 MB in all. A picture is read once and
        # kept, so a burst covers a gateway start: every poster of a full sheet, and for the
        # cards on Home the shown picture with both neighbors, before a finger asks for one.
        self._posters = _Lane(self._clock, cached=96, burst=96, per_second=4.0)
        self._others = _Lane(self._clock, cached=48, burst=32, per_second=2.0)
        self._misses = _Bucket(self._clock, burst=20, per_second=0.5)
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="art-frame")
        self._current_key: tuple[int, int, frozenset[str], frozenset[str], frozenset[str]] | None = None
        self._current_art: Mapping[str, str] = _EMPTY_ART
        self._failed_until: dict[str, tuple[float, str]] = {}
        self._certain = False  # whether a revision missing from the current set is withdrawn
        self._closed = False
        policy = gateway.config.policy
        # The views that can show a picture: Home, and each room with a player.
        self._pictured = frozenset(
            view for view, each in policy.views.items()
            if view == HOME_VIEW or any(getattr(policy.features[key], "cover", False) for key in each.features)
        )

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
        views = self._gw.open_views & self._pictured
        if self._closed or not views or not upstream.scope_ready(frozenset()):
            # Nothing is known to be withdrawn: serve nothing, and keep what is rendered.
            self._certain = False
            self._current_key = None
            self._current_art = _EMPTY_ART
            return _EMPTY_ART
        # Include both scopes: a dropped entity is revoked as soon as demand changes,
        # and an added one only counts once HA has delivered its subscription snapshot.
        key = (upstream.generation, upstream.state_revision, upstream.desired, upstream.subscribed, views)
        if key != self._current_key:
            art = self._published(upstream.desired & upstream.subscribed, views)
            self._current_key = key
            self._current_art = MappingProxyType(art)
            # Coming back to Home, some entities can still wait for their first reading. A room alone
            # says nothing about the pictures of Home, which stay for the way back.
            self._certain = HOME_VIEW in views and upstream.scope_ready(self._gw.config.policy.view_entities("home"))
            if self._certain:
                self._revoke(art)
        return self._current_art

    def _published(self, scope: frozenset[str], views: frozenset[str]) -> dict[str, str]:
        try:
            policy = self._gw.config.policy
            upstream = self._gw.upstream
            ready = frozenset().union(*(policy.view_entities(view) for view in views)) & scope
            if not ready:
                return {}
            states = {e: s for e in ready if isinstance(s := upstream.states.get(e), str)}
            attributes = {e: dict(a) for e in ready if e in states and isinstance(a := upstream.attributes.get(e), dict)}
            from panel_gateway.art_reference import current_art

            maps = [current_art(policy, states, attributes, view) for view in sorted(views)]
            if any(not isinstance(published, dict) or len(published) > _MAX_CURRENT for published in maps):
                return {}
            # Hidden films are on no card. Only a display that may bring one back is told its revision, and that is on Home.
            hidden = self._hidden() if HOME_VIEW in views else {}
            room = max(0, _MAX_CURRENT - sum(map(len, maps)))
            # A bad entry is never served, and never costs the other cards their pictures.
            return {
                revision: path
                for revision, path in (*(pair for published in maps for pair in published.items()), *islice(hidden.items(), room))
                if isinstance(revision, str) and REVISION.fullmatch(revision) and _approved(path) is not None
            }
        except Exception:  # noqa: BLE001 - a missing or failing reference policy publishes nothing
            return {}

    def _is_current(self, revision: str, path: str) -> bool:
        return self.current().get(revision) == path

    def _revoke(self, art: Mapping[str, str]) -> None:
        """Drop every cached image whose revision no longer names the same published path."""
        for lane in (self._posters, self._others):
            for revision in [r for r, (path, _) in lane.cache.items() if art.get(r) != path]:
                del lane.cache[revision]

    async def get(self, revision: str) -> bytes:
        if not isinstance(revision, str) or not REVISION.fullmatch(revision):
            raise FrameError(self.deny())
        path = self.current().get(revision)
        if path is None:
            # Before HA has reported, a display that asks again can still be right.
            raise FrameError(self.deny() if self._certain else "unavailable")
        lane = self._posters if poster_art(path) else self._others
        hit = lane.cache.get(revision)
        if hit is not None:
            lane.cache.move_to_end(revision)
            return hit[1]
        if (failed := self._failed_until.get(revision)) is not None:
            if self._clock.now() < failed[0]:
                raise FrameError(failed[1])
            del self._failed_until[revision]
        pending = lane.inflight.get(revision)
        if pending is not None and pending[0] == path:
            task = pending[1]
        else:
            if pending is not None or len(lane.inflight) >= _MAX_PENDING or not lane.fetches.take():
                raise FrameError("throttled")
            task = asyncio.create_task(self._load(lane, revision, path))
            lane.inflight[revision] = (path, task)
            task.add_done_callback(partial(self._load_finished, lane, revision))
        try:
            data = await asyncio.shield(task)
        except FrameError:
            raise
        except Exception:  # noqa: BLE001 - every fault is the same opaque refusal
            raise FrameError("unavailable") from None
        if not self._is_current(revision, path):
            raise FrameError(self._gone())  # revoked or changed while this caller waited
        return data

    def _gone(self) -> str:
        return "not_found" if self._certain else "unavailable"

    def _load_finished(self, lane: _Lane, revision: str, task: asyncio.Task[bytes]) -> None:
        pending = lane.inflight.get(revision)
        if pending is not None and pending[1] is task:
            del lane.inflight[revision]
        # A waiting HTTP request can be canceled while the shared task finishes.
        if not task.cancelled():
            task.exception()

    def _shape(self, path: str) -> tuple[Callable[[bytes, StillLimits], bytes], StillLimits]:
        """How the picture at ``path`` is made ready for its card."""
        if countdown_path(path):
            return render_wide, WIDE_LIMITS
        if poster_art(path):
            return self._render, POSTER_LIMITS
        return self._render, COVER_LIMITS if player_art(path) else NOTICE_LIMITS

    async def _load(self, lane: _Lane, revision: str, path: str) -> bytes:
        data: bytes | None = None
        reason = "not_found"
        try:
            # A body holds its place until it is rendered, so few wait in memory for the one worker.
            async with lane.reads:
                raw = await self._reader(path) if self._is_current(revision, path) else None
                if raw is not None and self._is_current(revision, path):
                    loop = asyncio.get_running_loop()
                    # One worker: images are transformed strictly one at a time.
                    render, limits = self._shape(path)
                    data = await loop.run_in_executor(self._worker, render, bytes(raw), limits)
        except Exception as exc:  # noqa: BLE001 - reader and decoder faults are not logged or exposed
            if isinstance(exc, CameraReadError) and str(exc) in _UNREAD:
                reason = "unavailable"
        if not self._is_current(revision, path):
            raise FrameError(self._gone())  # stale after the fetch or render: drop it
        if not data or not data.startswith(_JPEG):
            now = self._clock.now()
            self._failed_until = {key: each for key, each in self._failed_until.items() if now < each[0]}
            while len(self._failed_until) >= _MAX_FAILED:
                del self._failed_until[next(iter(self._failed_until))]
            self._failed_until[revision] = (now + _FAILURE_COOLDOWN, reason)
            raise FrameError(reason)
        lane.keep(revision, path, data)
        return data

    def close(self) -> None:
        self._closed = True
        self._current_key = None
        self._current_art = _EMPTY_ART
        self._failed_until.clear()
        for lane in (self._posters, self._others):
            lane.cache.clear()
            for _, task in lane.inflight.values():
                task.cancel()
            lane.inflight.clear()
        self._worker.shutdown(wait=False, cancel_futures=True)
