"""Published art stills (OP1327): opaque revisions, bounded reads, shared cache.

Synthetic only: invented paths, generated pixels, fake readers and an in-process HA.
Tests that inject unexpected publisher data use a stand-in for the reference module.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import random
import re
import sys
import threading
import time
import types
from collections.abc import Iterator, Mapping
from typing import Any

import pytest
from PIL import Image

from panel_gateway.art_frame import (
    ART_LIMITS,
    NOTICE_LIMITS,
    WIDE_LIMITS,
    ArtFrame,
    ArtReader,
    render_art,
    render_wide,
)
from panel_gateway.camera_reader import CameraReadError
from panel_gateway.connected import load_policy
from panel_gateway.photo_frame import FrameError
from panel_gateway.photo_reference import photo_revision
from panel_gateway.stills import StillLimits
from tests.harness import Harness, async_test
from tests.test_connected import TEMP, _item, binding

_PATH = re.compile(
    r"/local/synthetic-art/[a-z0-9_-]{1,40}\.(?:jpg|png|webp)(?:\?t=[0-9]{1,10})?"
    r"|/local/media-dashboard/posters/tmdb-[0-9]{1,4}\.jpg\?t=1"
    r"|/local/countdown/images/[0-9a-f-]{36}\.png\?v=1"
    r"|/api/media_player_proxy/media_player\.[a-z_]{1,20}\?cache=[0-9a-f]{16}"
)
COUNTDOWN = "/local/countdown/images/00000000-0000-4000-8000-000000000001.png?v=1"
COVER = "/api/media_player_proxy/media_player.synthetic?cache=0123456789abcdef"

_UNSET: Any = object()


def _path(name: str) -> str:
    return f"/local/synthetic-art/{name}.jpg"


def _poster(number: int) -> str:
    return f"/local/media-dashboard/posters/tmdb-{number}.jpg?t=1"


def _rev(path: str) -> str:
    return hashlib.sha256(b"synthetic-key" + path.encode()).hexdigest()[:24]


class _Published:
    """What the stand-in reference module reports as published now."""

    def __init__(self) -> None:
        self.paths: list[str] = [_path("poster_a")]
        self.override: Any = _UNSET
        self.calls: list[tuple[set[str], set[str]]] = []


@pytest.fixture
def published(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Published]:
    state = _Published()
    module = types.ModuleType("panel_gateway.art_reference")

    def art_reference(value: object) -> str | None:
        return value if isinstance(value, str) and _PATH.fullmatch(value) else None

    def current_art(policy: Any, states: Mapping[str, str], attributes: Mapping[str, Mapping[str, object]], view: str) -> Any:
        state.calls.append((set(states), set(attributes)))
        if state.override is not _UNSET:
            return state.override
        return {_rev(path): path for path in state.paths} if states.get(TEMP) == "21" else {}

    module.art_reference = art_reference  # type: ignore[attr-defined]
    module.current_art = current_art  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "panel_gateway.art_reference", module)
    yield state


def _image(fmt: str, width: int = 1600, height: int = 1000, *, noise: bool = False, **kwargs: Any) -> bytes:
    if noise:
        im = Image.frombytes("RGB", (width, height), random.Random(7).randbytes(width * height * 3))
    else:
        im = Image.new("RGB", (width, height), (40, 120, 200))
    buf = io.BytesIO()
    if fmt == "JPEG":
        exif = Image.Exif()
        exif[0x010F] = "SyntheticCam"
        kwargs = {"quality": 90, "exif": exif.tobytes(), "comment": b"synthetic-comment", **kwargs}
    im.save(buf, fmt, **kwargs)
    return buf.getvalue()


class _Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def now(self) -> float:
        return self.t


class _Upstream:
    def __init__(self) -> None:
        self.available = True
        self.generation = 1
        self.state_revision = 0
        self.desired = self.subscribed = load_policy(binding()).view_entities("home")
        self.states: dict[str, str] = {TEMP: "21", "sensor.synthetic_elsewhere": "on"}
        self.attributes: dict[str, dict[str, object]] = {TEMP: {"unit_of_measurement": "C"}}

    def scope_ready(self, entities: frozenset[str]) -> bool:
        return self.available and entities <= self.subscribed


class _Config:
    def __init__(self) -> None:
        self.policy = load_policy(binding())  # no photo publisher bound


class _Gateway:
    def __init__(self) -> None:
        self.config = _Config()
        self.upstream = _Upstream()
        self.home_active = True
        self.rooms: frozenset[str] = frozenset()

    @property
    def open_views(self) -> frozenset[str]:
        return self.rooms | ({"home"} if self.home_active else frozenset())


class _Reader:
    def __init__(self, data: bytes | Exception) -> None:
        self.data = data
        self.calls: list[str] = []
        self.hook: Any = None
        self.active = 0
        self.peak = 0

    async def __call__(self, path: str) -> bytes:
        self.calls.append(path)
        self.active += 1
        self.peak = max(self.peak, self.active)
        try:
            if self.hook is not None:
                await self.hook(path)
        finally:
            self.active -= 1
        if isinstance(self.data, Exception):
            raise self.data
        return self.data


def _art(data: bytes | Exception | None = None, **kwargs: Any) -> tuple[ArtFrame, _Gateway, _Reader, _Clock]:
    gw, clock = _Gateway(), _Clock()
    reader = _Reader(_image("JPEG") if data is None else data)
    return ArtFrame(gw, reader, clock=clock, **kwargs), gw, reader, clock  # type: ignore[arg-type]


def _reason(art: ArtFrame, revision: str) -> str:
    async def go() -> str:
        try:
            await art.get(revision)
        except FrameError as err:
            return err.reason
        return "ok"

    return asyncio.run(go())


A = _path("poster_a")


# --- transform -------------------------------------------------------------------------


@pytest.mark.parametrize("fmt,kwargs", [("JPEG", {}), ("PNG", {}), ("WEBP", {"quality": 90}), ("WEBP", {"lossless": True})])
def test_publisher_formats_become_a_bounded_stripped_jpeg(fmt: str, kwargs: dict[str, Any]) -> None:
    out = render_art(_image(fmt, **kwargs))
    assert out.startswith(b"\xff\xd8\xff") and 0 < len(out) <= 48_000
    im = Image.open(io.BytesIO(out))
    assert im.format == "JPEG" and im.size == (480, 300)
    assert not im.getexif() and "comment" not in im.info and "icc_profile" not in im.info
    assert b"SyntheticCam" not in out and b"synthetic-comment" not in out
    poster = Image.open(io.BytesIO(render_art(_image(fmt, 1000, 1500, **kwargs))))
    assert poster.size == (200, 300)
    small = Image.open(io.BytesIO(render_art(_image(fmt, 120, 90, **kwargs))))
    assert small.size == (120, 90)  # never upscaled
    assert (ART_LIMITS.max_width, ART_LIMITS.max_height, ART_LIMITS.max_output_bytes) == (480, 300, 48_000)
    assert (NOTICE_LIMITS.max_width, NOTICE_LIMITS.max_height, NOTICE_LIMITS.max_output_bytes) == (960, 600, 180_000)


@pytest.mark.parametrize("fmt", ["JPEG", "PNG", "WEBP"])
def test_detailed_art_still_fits_the_byte_limit(fmt: str) -> None:
    source = _image(fmt, 960, 600, noise=True, **({"lossless": True} if fmt == "WEBP" else {}))
    assert len(source) > 180_000
    assert 0 < len(render_art(source)) <= 48_000
    assert 0 < len(render_art(source, NOTICE_LIMITS)) <= 180_000


def _framed(width: int = 1536, height: int = 1024) -> Image.Image:
    """A gray picture with a red line on its top and bottom edge and blue at both sides."""
    im = Image.new("RGB", (width, height), (120, 120, 120))
    im.paste((20, 40, 220), (0, 0, 60, height))
    im.paste((20, 40, 220), (width - 60, 0, width, height))
    im.paste((230, 20, 20), (0, 0, width, 30))
    im.paste((230, 20, 20), (0, height - 30, width, height))
    return im


def _png(im: Image.Image) -> bytes:
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


@pytest.mark.parametrize("box", [(480, 320), (440, 248), (460, 269), (460, 195), (306, 136), (306, 112)])
def test_a_card_of_any_shape_covers_itself_without_cutting_a_countdown_picture(box: tuple[int, int]) -> None:
    wide = Image.open(io.BytesIO(render_wide(_png(_framed())))).convert("RGB")
    assert wide.size == (880, 320) == (WIDE_LIMITS.max_width, WIDE_LIMITS.max_height)
    # What ``object-fit: cover`` leaves visible of the wide picture in this card.
    scale = max(box[0] / wide.width, box[1] / wide.height)
    left, top = (wide.width - box[0] / scale) / 2, (wide.height - box[1] / scale) / 2
    assert top <= 0.5  # its full height: Tom saw 64 percent
    assert left <= (880 - 480) / 2 + 0.5  # and its full width
    for y in (3, 316):
        for x in (230, 440, 650):
            red, green, blue = wide.getpixel((x, y))  # type: ignore[misc]
            assert red > 150 and green < 90 and blue < 90
    # The sides carry the picture's own edge outward and darken; they are never a flat bar.
    near, far = wide.getpixel((190, 160)), wide.getpixel((20, 160))
    assert near[2] > near[0] + 60 and 20 < far[2] < near[2]  # type: ignore[index]


def test_the_picture_itself_keeps_its_place_and_its_pixels() -> None:
    source = _framed()
    source.paste((250, 220, 40), (736, 480, 800, 544))
    wide = Image.open(io.BytesIO(render_wide(_png(source)))).convert("RGB")
    red, green, blue = wide.getpixel((440, 160))  # type: ignore[misc]
    assert red > 220 and green > 190 and blue < 90


@pytest.mark.parametrize("size", [(300, 900), (1000, 1000), (2000, 500), (40, 40), (1, 1)])
def test_an_unusual_countdown_picture_still_renders_within_its_limits(size: tuple[int, int]) -> None:
    out = render_wide(_png(Image.new("RGB", size, (90, 160, 60))))
    im = Image.open(io.BytesIO(out))
    assert im.width <= 880 and im.height <= 320 and len(out) <= WIDE_LIMITS.max_output_bytes


def test_a_detailed_countdown_picture_fits_its_byte_limit() -> None:
    assert 40_000 < len(render_wide(_image("JPEG", 1536, 1024, noise=True))) <= WIDE_LIMITS.max_output_bytes


@pytest.mark.parametrize("size", [(1600, 900), (1600, 800), (2400, 800)])
@pytest.mark.parametrize("box", [(480, 320), (460, 269), (306, 136)])
def test_a_wide_countdown_picture_is_whole_too(size: tuple[int, int], box: tuple[int, int]) -> None:
    source = Image.new("RGB", size, (90, 160, 60))
    band = size[0] // 10
    source.paste((230, 40, 40), (0, 0, band, size[1]))
    source.paste((40, 40, 230), (size[0] - band, 0, *size))
    wide = Image.open(io.BytesIO(render_wide(_png(source)))).convert("RGB")
    assert wide.size == (880, 320)
    # Both ends of the picture stay in view.
    inside = min(box[0] * wide.height / box[1], wide.width) / 2
    shown = [wide.getpixel((x, 160)) for x in range(round(440 - inside), round(440 + inside))]
    assert any(red > 150 and blue < 90 for red, _, blue in shown)  # type: ignore[misc]
    assert any(blue > 150 and red < 90 for red, _, blue in shown)  # type: ignore[misc]


@pytest.mark.parametrize("source", [b"", b"not an image", b"GIF89a" + b"\x00" * 64, b"\x89PNG\r\n\x1a\n" + b"\x00" * 64])
def test_a_countdown_picture_that_is_not_one_is_rejected(source: bytes) -> None:
    with pytest.raises(ValueError, match="malformed"):
        render_wide(source)


def test_transparent_webp_is_flattened_over_black() -> None:
    buf = io.BytesIO()
    Image.new("RGBA", (300, 300), (255, 0, 0, 0)).save(buf, "WEBP", lossless=True, exact=True)
    out = Image.open(io.BytesIO(render_art(buf.getvalue()))).convert("RGB")
    assert max(out.getpixel((150, 150))) < 16  # type: ignore[arg-type]


def _animated_webp() -> bytes:
    buf = io.BytesIO()
    frames = [Image.new("RGB", (64, 64), color) for color in ((255, 0, 0), (0, 255, 0))]
    frames[0].save(buf, "WEBP", save_all=True, append_images=frames[1:], duration=100)
    return buf.getvalue()


@pytest.mark.parametrize("source", [
    b"", b"not an image", b"\xff\xd8\xff" + b"\x00" * 64, b"RIFF\x00\x00\x00\x00WEBP" + b"\x00" * 64,
    b"GIF89a" + b"\x00" * 64, b"<svg xmlns='http://www.w3.org/2000/svg'/>", b"BM" + b"\x00" * 64,
])
def test_anything_else_is_rejected_with_a_fixed_message(source: bytes) -> None:
    with pytest.raises(ValueError, match="malformed or unsupported image"):
        render_art(source)


def test_gif_animation_and_oversize_inputs_are_rejected() -> None:
    with pytest.raises(ValueError, match="malformed"):
        render_art(_image("GIF", 64, 64))
    with pytest.raises(ValueError, match="malformed"):
        render_art(_animated_webp())
    tight = StillLimits(max_input_bytes=1_000_000, max_input_pixels=10_000, max_width=480, max_height=300, max_output_bytes=48_000)
    for fmt in ("JPEG", "PNG", "WEBP"):
        with pytest.raises(ValueError, match="pixel limit"):
            render_art(_image(fmt, 200, 200), tight)
    with pytest.raises(ValueError, match="byte limit"):
        render_art(b"\xff\xd8\xff" + b"\x00" * 1_000_001, tight)
    with pytest.raises(TypeError):
        render_art(bytearray(b"x"))  # type: ignore[arg-type]


# --- ArtFrame ----------------------------------------------------------------------------


def test_current_read_is_served_once_and_cached_for_every_display(published: _Published) -> None:
    art, _, reader, _ = _art()

    async def go() -> list[bytes]:
        try:
            first = await asyncio.gather(*(art.get(_rev(A)) for _ in range(5)))
            return [*first, await art.get(_rev(A))]
        finally:
            art.close()

    out = asyncio.run(go())
    assert len(set(out)) == 1 and reader.calls == [A]
    assert out[0].startswith(b"\xff\xd8\xff") and len(out[0]) <= 180_000
    assert Image.open(io.BytesIO(out[0])).size == (960, 600)
    # Only Home entities HA has reported on this connection reach the reference policy.
    assert published.calls == [({TEMP}, {TEMP})]


def test_five_cards_load_at_once_with_bounded_reads_and_one_transform(published: _Published) -> None:
    paths = [_path(f"card_{i}") for i in range(5)]
    published.paths = paths
    rendering = threading.Lock()
    overlaps: list[bool] = []

    def render(source: bytes, limits: StillLimits) -> bytes:
        overlaps.append(not rendering.acquire(blocking=False))
        try:
            return render_art(source, limits)
        finally:
            if not overlaps[-1]:
                rendering.release()

    art, _, reader, _ = _art(render=render)

    async def hold(_: str) -> None:
        await asyncio.sleep(0.01)

    reader.hook = hold

    async def go() -> list[bytes]:
        try:
            # Five cards on each of two displays ask for the same five images together.
            return list(await asyncio.gather(*(art.get(_rev(path)) for path in paths * 2)))
        finally:
            art.close()

    out = asyncio.run(go())
    assert all(data.startswith(b"\xff\xd8\xff") for data in out)
    assert sorted(reader.calls) == sorted(paths)  # shared in flight: one read per image
    assert 1 <= reader.peak <= 3
    assert len(overlaps) == 5 and not any(overlaps)


def test_a_read_picture_keeps_its_place_until_it_is_rendered(published: _Published) -> None:
    """Else every body of a burst waits in memory for the one worker."""
    paths = [_poster(i) for i in range(12)]
    published.paths = paths
    held: list[int] = []
    done = 0

    def render(source: bytes, limits: StillLimits) -> bytes:
        nonlocal done
        held.append(len(reader.calls) - done)
        time.sleep(0.005)
        done += 1
        return render_art(source, limits)

    art, _, reader, _ = _art(render=render)

    async def go() -> None:
        try:
            await asyncio.gather(*(art.get(_rev(path)) for path in paths))
        finally:
            art.close()

    asyncio.run(go())
    assert len(held) == 12 and max(held) <= 3


def test_rotation_keeps_within_the_fetch_budget_and_the_cache_limit(published: _Published) -> None:
    paths = [_path(f"rot_{i}") for i in range(90)]
    published.paths = paths
    art, _, reader, clock = _art(_image("JPEG", 64, 64))
    results = []
    for path in paths[:40]:
        results.append(_reason(art, _rev(path)))
    assert results[:32] == ["ok"] * 32 and results[32] == "throttled"  # burst, then the refill rate
    clock.t += 60
    for path in paths[40:]:
        clock.t += 1
        assert _reason(art, _rev(path)) == "ok"
    assert len(art._others.cache) == 48
    before = len(reader.calls)
    assert _reason(art, _rev(paths[-1])) == "ok" and len(reader.calls) == before  # immutable: not read again
    art.close()


def test_pending_loads_are_capped(published: _Published) -> None:
    paths = [_poster(i) for i in range(97)]
    published.paths = paths
    art, _, reader, _ = _art()

    async def go() -> None:
        release = asyncio.Event()

        async def hold(_: str) -> None:
            await release.wait()

        reader.hook = hold
        tasks = [asyncio.create_task(art.get(_rev(path))) for path in paths[:96]]
        try:
            await asyncio.sleep(0.01)
            assert len(reader.calls) == 3  # three upstream reads at once; the rest wait
            with pytest.raises(FrameError, match="throttled"):
                await art.get(_rev(paths[96]))
        finally:
            art.close()
            results = await asyncio.gather(*tasks, return_exceptions=True)
        assert all(isinstance(result, asyncio.CancelledError) for result in results)

    asyncio.run(go())


def test_wrong_or_unpublished_revision_is_refused_without_fetch(published: _Published) -> None:
    art, _, reader, clock = _art()
    for revision in (_rev(A).upper(), _rev(A)[:-1], "../../etc", A, ""):
        assert _reason(art, revision) == "not_found"
    assert published.calls == []
    for revision in ("0" * 24, _rev(_path("never_published"))):
        assert _reason(art, revision) == "not_found"
    reasons = [_reason(art, "f" * 24) for _ in range(30)]
    assert reasons[-1] == "throttled" and reader.calls == []
    assert _reason(art, _rev(A)) == "ok"  # refusals never delay a valid read
    clock.t += 120
    assert _reason(art, "f" * 24) == "not_found"
    assert published.calls == [({TEMP}, {TEMP})]
    art.close()


def test_the_poster_of_a_hidden_film_is_read_while_it_is_listed_and_costs_no_card_its_picture(published: _Published) -> None:
    hidden = {_rev(_path("poster_b")): _path("poster_b"), "bad": _path("poster_c")}
    art, gw, reader, _ = _art(hidden=lambda: hidden)
    assert _reason(art, _rev(_path("poster_b"))) == "ok" and reader.calls == [_path("poster_b")]
    assert set(art.current().values()) == {A, _path("poster_b")}
    hidden.clear()
    gw.upstream.state_revision += 1
    assert _reason(art, _rev(_path("poster_b"))) == "not_found" and reader.calls == [_path("poster_b")]
    # The cards of Home come first when there is no room for every picture.
    published.paths = [_path(f"poster_{n}") for n in range(255)]
    hidden.update({_rev(path): path for path in (_path("hidden_1"), _path("hidden_2"))})
    gw.upstream.state_revision += 1
    assert list(art.current().values()) == [*published.paths, _path("hidden_1")]
    gw.home_active = False
    assert _reason(art, _rev(_path("hidden_1"))) == "unavailable"


def test_posters_cannot_push_out_or_hold_up_any_other_picture(published: _Published) -> None:
    posters = [_poster(i) for i in range(200)]
    published.paths = [A, COUNTDOWN, *posters]
    art, _, reader, clock = _art(_image("JPEG", 600, 900))
    assert _reason(art, _rev(A)) == "ok" and _reason(art, _rev(COUNTDOWN)) == "ok"
    # A whole sheet of posters loads at once after a start; then the budget is spent.
    assert [_reason(art, _rev(path)) for path in posters[:97]] == ["ok"] * 96 + ["throttled"]
    published.paths.append(B := _path("late_notice"))
    art._gw.upstream.state_revision += 1
    assert _reason(art, _rev(B)) == "ok"  # and nothing else waits for it
    for path in posters[97:]:
        clock.t += 1
        assert _reason(art, _rev(path)) == "ok"
    assert len(art._posters.cache) == 96
    before = len(reader.calls)
    assert [_reason(art, _rev(path)) for path in (A, COUNTDOWN, B)] == ["ok"] * 3
    assert len(reader.calls) == before
    art.close()


def test_each_kind_of_picture_gets_the_shape_its_card_needs(published: _Published) -> None:
    published.paths = [A, COUNTDOWN, COVER, _poster(1)]
    art, _, reader, _ = _art()
    sizes = []
    for path, source in ((A, (1536, 1024)), (COUNTDOWN, (1536, 1024)), (COVER, (640, 640)), (_poster(1), (342, 513))):
        reader.data = _image("PNG", *source)
        sizes.append(Image.open(io.BytesIO(asyncio.run(art.get(_rev(path))))).size)
    assert sizes == [(900, 600), (880, 320), (360, 360), (320, 480)]
    art.close()


@pytest.mark.parametrize("loss", ["revoked", "state", "closed"])
def test_withdrawn_art_is_dropped_and_never_served_again(published: _Published, loss: str) -> None:
    art, gw, reader, _ = _art()
    assert _reason(art, _rev(A)) == "ok"
    if loss == "revoked":
        published.paths = [_path("poster_b")]
        gw.upstream.state_revision += 1
    elif loss == "state":
        gw.upstream.states[TEMP] = "unavailable"
        gw.upstream.state_revision += 1
    else:
        art.close()
    assert _reason(art, _rev(A)) == ("unavailable" if loss == "closed" else "not_found")
    assert art._others.cache == {} and reader.calls == [A]
    art.close()


@pytest.mark.parametrize("loss", ["home", "upstream", "unsubscribed", "partly", "undesired"])
def test_art_is_refused_but_kept_while_nothing_says_it_is_withdrawn(published: _Published, loss: str) -> None:
    # Opening a room closes Home on the only display. Every picture was read again on the
    # way back, and a countdown card without its picture is what Tom saw.
    art, gw, reader, _ = _art()
    assert _reason(art, _rev(A)) == "ok"
    before = (gw.upstream.desired, gw.upstream.subscribed)
    if loss == "home":
        gw.home_active = False
    elif loss == "upstream":
        gw.upstream.available = False
    elif loss == "unsubscribed":
        gw.upstream.subscribed = frozenset()
    elif loss == "partly":
        gw.upstream.subscribed = before[1] - {TEMP}
    else:
        gw.upstream.desired = gw.upstream.subscribed = frozenset()
    assert _reason(art, _rev(A)) == "unavailable"  # ask again: not a final "not found"
    published.paths = [A, _path("poster_b")]
    gw.home_active = gw.upstream.available = True
    gw.upstream.desired, gw.upstream.subscribed = before
    gw.upstream.generation += 1
    assert _reason(art, _rev(A)) == "ok" and reader.calls == [A]
    # What was withdrawn meanwhile goes at the first look after the return.
    gw.home_active = False
    assert _reason(art, _rev(A)) == "unavailable"
    published.paths = []
    gw.home_active = True
    assert _reason(art, _rev(A)) == "not_found" and art._others.cache == {}
    art.close()


@pytest.mark.parametrize("loss", ["revoked", "home", "upstream"])
def test_loss_during_the_fetch_is_dropped_and_not_cached(published: _Published, loss: str) -> None:
    art, gw, reader, _ = _art()

    async def lose(_: str) -> None:
        if loss == "revoked":
            published.paths = []
            gw.upstream.state_revision += 1
        elif loss == "home":
            gw.home_active = False
        else:
            gw.upstream.available = False

    reader.hook = lose
    assert _reason(art, _rev(A)) == ("not_found" if loss == "revoked" else "unavailable")
    assert art._others.cache == {} and art._failed_until == {}
    art.close()


def test_revocation_while_a_caller_waits_is_not_served(published: _Published) -> None:
    art, gw, _, _ = _art()

    def render(source: bytes, limits: StillLimits) -> bytes:
        data = render_art(source, limits)
        published.paths = []  # revoked while the image was being transformed
        gw.upstream.state_revision += 1
        return data

    art._render = render
    assert _reason(art, _rev(A)) == "not_found"
    assert art._others.cache == {}
    art.close()


@async_test
async def test_a_rooms_cover_is_served_while_that_room_is_open_and_costs_home_no_picture() -> None:
    speaker, notices, room = "media_player.synthetic_speaker", "sensor.synthetic_notices", "rooms/shed"
    good, film = "/local/dashboard-notify/synthetic.png?v=7", "/local/dashboard-notify/hidden.png?v=7"
    cover = f"/api/media_player_proxy/{speaker}?cache=0123456789abcdef"
    data = binding()
    data["views"]["home"].append(_item("notices", notices, "notifications", label="Notifications"))
    data["views"][room] = [_item("speaker", speaker, "media", ["media_title"])]
    async with Harness({notices: "1 notification", speaker: "playing"}, policy=load_policy(data)) as h:
        h.ha.attributes[notices] = {"notifications": [{"text": "Bring an umbrella", "image_url": good}], "active_index": 0}
        h.ha.attributes[speaker] = {
            "media_title": "Made Up Song", "entity_picture": f"/api/media_player_proxy/{speaker}?token=synthetic&cache=0123456789abcdef",
        }
        display = await h.client()
        reader = _Reader(_image("JPEG", 64, 64))
        art = ArtFrame(h.gateway, reader, clock=h.clock, hidden=lambda: {photo_revision(film): film})
        try:
            assert (await art.get(photo_revision(good))).startswith(b"\xff\xd8\xff")
            assert art.current().keys() == {photo_revision(good), photo_revision(film)}
            with pytest.raises(FrameError, match="not_found"):
                await art.get(photo_revision(cover))
            await display.send({"type": "view", "viewId": room, "requestId": "r-room"})
            assert h.gateway.open_views == {room}
            assert h.gateway.project(room)["speaker"]["art"] == photo_revision(cover)
            assert (await art.get(photo_revision(cover))).startswith(b"\xff\xd8\xff")
            assert art.current().keys() == {photo_revision(cover)}, "a hidden film belongs to Home's Movies sheet"
            # Home's picture is not served meanwhile, and not lost: it is there for the way back.
            with pytest.raises(FrameError, match="unavailable"):
                await art.get(photo_revision(good))
            h.ha.set_state(speaker, "idle")
            await h.clock.advance(0)
            with pytest.raises(FrameError, match="unavailable"):
                await art.get(photo_revision(cover))
            await display.send({"type": "view", "viewId": "home", "requestId": "r-home"})
            assert (await art.get(photo_revision(good))).startswith(b"\xff\xd8\xff")
            assert reader.calls == [good, cover]
            assert photo_revision(cover) not in art._others.cache
        finally:
            art.close()


@async_test
async def test_actual_ha_attribute_and_state_changes_revoke_cached_notice_art() -> None:
    entity = "sensor.synthetic_notices"
    good = f"/local/dashboard-notify/{'a' * 124}.png?v=7"
    oversize = f"/local/dashboard-notify/{'b' * 125}.png?v=7"
    rows = [{"text": "Bring an umbrella", "image_url": good}, {"text": "Bus soon", "image_url": oversize}]
    revision = photo_revision(good)
    data = binding()
    data["views"]["home"].append(_item("notices", entity, "notifications", label="Notifications"))
    async with Harness({entity: "2 notifications"}, policy=load_policy(data)) as h:
        h.ha.attributes[entity] = {"notifications": rows, "active_index": 0}
        await h.client()
        reader = _Reader(_image("JPEG", 64, 64))
        art = ArtFrame(h.gateway, reader, clock=h.clock)
        try:
            assert h.gateway.project("home")["notices"]["notices"] == [
                {"text": "Bring an umbrella", "active": True, "art": revision},
                {"text": "Bus soon", "active": False},
            ]
            assert (await art.get(revision)).startswith(b"\xff\xd8\xff")
            with pytest.raises(FrameError, match="not_found"):
                await art.get(photo_revision(oversize))
            h.ha.push_raw_event({"c": {entity: {"-": {"a": ["notifications"]}}}})
            await h.clock.advance(0)
            with pytest.raises(FrameError, match="not_found"):
                await art.get(revision)
            assert art._others.cache == {} and reader.calls == [good]

            h.ha.push_raw_event({"c": {entity: {"+": {"a": {"notifications": rows}}}}})
            await h.clock.advance(0)
            assert (await art.get(revision)).startswith(b"\xff\xd8\xff")
            h.ha.set_state(entity, "unavailable")
            await h.clock.advance(0)
            with pytest.raises(FrameError, match="not_found"):
                await art.get(revision)
            assert art._others.cache == {} and reader.calls == [good, good]
        finally:
            art.close()


@pytest.mark.parametrize(("reason", "answer"), [
    ("timeout", "unavailable"), ("transport", "unavailable"), ("credential", "unavailable"), ("status", "unavailable"),
    ("missing", "not_found"), ("content_type", "not_found"), ("size", "not_found"), ("image", "not_found"),
])
def test_a_picture_that_was_not_read_is_not_a_picture_that_does_not_exist(
    published: _Published, reason: str, answer: str,
) -> None:
    art, _, reader, clock = _art(CameraReadError(reason))
    # A display soon asks again for the first kind, and seldom for the second.
    assert _reason(art, _rev(A)) == answer and reader.calls == [A]
    clock.t = 1.9
    assert _reason(art, _rev(A)) == answer and reader.calls == [A]  # the same answer, and no read
    reader.data = _image("JPEG")
    clock.t = 2.0
    assert _reason(art, _rev(A)) == "ok" and reader.calls == [A, A]
    art.close()


@pytest.mark.parametrize("data", [b"", b"not an image", b"GIF89a" + b"\x00" * 64, ValueError("boom /local/secret")])
def test_failed_source_can_recover_after_a_short_cooldown(published: _Published, data: bytes | Exception) -> None:
    art, _, reader, clock = _art(data)
    assert _reason(art, _rev(A)) == "not_found"
    reader.data = _image("PNG")
    clock.t = 1.9
    assert _reason(art, _rev(A)) == "not_found" and reader.calls == [A]
    clock.t = 2.0
    assert _reason(art, _rev(A)) == "ok" and reader.calls == [A, A]
    art.close()


def test_missing_reference_module_serves_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "panel_gateway.art_reference", None)  # import fails
    art, _, reader, _ = _art()
    assert art.current() == {} and _reason(art, _rev(A)) == "not_found" and reader.calls == []
    art.close()


@pytest.mark.parametrize("mapping", [
    None, [], "x", {"short": A}, {_rev(A).upper(): A}, {7: A}, {_rev(A): 7}, {_rev(A): A + "/../x.jpg"},
    {_rev(A): "/api/camera_proxy/camera.x"}, {_rev(A): "http://ha.test" + A}, {_rev(A): "//ha.test" + A},
    {_rev(A): "/local/other/x.jpg"}, {_rev(A): A + "\r\nX: y"}, {_rev(A): A + " "}, {_rev(A): A + "?t=1&x=2"},
    {f"{i:024x}": _path(f"many_{i}") for i in range(257)},
])
def test_an_unexpected_reference_result_publishes_nothing(published: _Published, mapping: object) -> None:
    published.override = mapping
    art, _, reader, _ = _art()
    assert art.current() == {} and _reason(art, _rev(A)) == "not_found" and reader.calls == []
    art.close()


@pytest.mark.parametrize("bad", [
    {"0" * 24: "/local/synthetic-art/../secret.jpg"}, {"0" * 24: "/api/camera_proxy/camera.x"}, {"0" * 24: None}, {"short": A}, {7: A},
])
def test_one_bad_entry_is_refused_and_every_other_picture_still_shows(published: _Published, bad: dict[Any, Any]) -> None:
    published.override = {**bad, _rev(A): A}
    art, _, reader, _ = _art()
    assert art.current() == {_rev(A): A}
    assert _reason(art, "0" * 24) == "not_found" and _reason(art, _rev(A)) == "ok" and reader.calls == [A]
    art.close()


def test_reference_policy_errors_publish_nothing(published: _Published, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_: object) -> dict[str, str]:
        raise RuntimeError("boom /local/secret")

    monkeypatch.setattr(sys.modules["panel_gateway.art_reference"], "current_art", boom)
    art, _, reader, _ = _art()
    assert _reason(art, _rev(A)) == "not_found" and reader.calls == []
    art.close()


def test_art_needs_only_the_everyday_home_profile_not_the_photo_publisher(published: _Published) -> None:
    art, _, _, _ = _art()
    assert art.permits("everyday") is True
    assert art.permits("admin") is False and art.permits("") is False
    art.close()


# --- ArtReader ---------------------------------------------------------------------------


def _serve(responses: dict[str, bytes], seen: list[bytes]) -> Any:
    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        head = await reader.readuntil(b"\r\n\r\n")
        seen.append(head)
        target = head.split(b" ", 2)[1].decode()
        writer.write(responses.get(target, b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\n\r\n"))
        await writer.drain()
        writer.close()

    return asyncio.start_server(handle, "127.0.0.1", 0)


def _ok(content_type: str, body: bytes) -> bytes:
    return f"HTTP/1.1 200 OK\r\nContent-Type: {content_type}\r\nContent-Length: {len(body)}\r\n\r\n".encode() + body


def test_reader_gets_only_approved_local_paths_without_credentials(published: _Published) -> None:
    webp, png, jpeg = _image("WEBP", 64, 64), _image("PNG", 64, 64), _image("JPEG", 64, 64)
    responses = {
        "/local/synthetic-art/a.webp": _ok("image/webp", webp),
        "/local/synthetic-art/b.png?t=17": _ok("image/png", png),
        "/local/synthetic-art/c.jpg": _ok("image/jpeg", jpeg),
        "/local/synthetic-art/moved.jpg": b"HTTP/1.1 302 Found\r\nLocation: /local/synthetic-art/c.jpg\r\nContent-Length: 0\r\n\r\n",
        "/local/synthetic-art/gif.jpg": _ok("image/gif", b"GIF89a" + b"\x00" * 32),
        "/local/synthetic-art/lie.webp": _ok("image/webp", b"RIFF\x00\x00\x00\x00AVI " + b"\x00" * 32),
        "/local/synthetic-art/html.jpg": _ok("image/jpeg", b"<html>login</html>"),
        "/local/synthetic-art/big.jpg": b"HTTP/1.1 200 OK\r\nContent-Type: image/jpeg\r\nContent-Length: 99999999\r\n\r\n",
    }
    seen: list[bytes] = []

    async def go() -> None:
        async with await _serve(responses, seen) as server:
            port = server.sockets[0].getsockname()[1]
            read = ArtReader(f"ws://127.0.0.1:{port}/api/websocket", timeout=2.0)
            assert await read("/local/synthetic-art/a.webp") == webp
            assert await read("/local/synthetic-art/b.png?t=17") == png
            assert await read("/local/synthetic-art/c.jpg") == jpeg
            for name, reason in (("moved.jpg", "status"), ("gone.jpg", "missing"), ("gif.jpg", "content_type"),
                                 ("lie.webp", "image"), ("html.jpg", "image"), ("big.jpg", "size")):
                with pytest.raises(CameraReadError, match=reason):
                    await read(f"/local/synthetic-art/{name}")
            count = len(seen)
            for refused in (
                "/api/camera_proxy/camera.x", "/local/other/x.jpg", "/local/synthetic-art/../c.jpg",
                "/local/synthetic-art/c.jpg HTTP/1.1\r\nAuthorization: x", f"http://127.0.0.1:{port}/local/synthetic-art/c.jpg",
                "//other.test/local/synthetic-art/c.jpg", "/local/synthetic-art/c.jpg#x", "",
            ):
                with pytest.raises(CameraReadError, match="path"):
                    await read(refused)
            assert len(seen) == count  # refused before any connection

    asyncio.run(go())
    assert len(seen) == 9
    for head in seen:
        lowered = head.lower()
        assert b"authorization" not in lowered and b"cookie" not in lowered
        assert head.startswith(b"GET /local/synthetic-art/")


@pytest.mark.parametrize("label", ["image/jpeg", "image/jpg", "image/png", "image/webp"])
def test_only_a_player_cover_is_read_with_the_token(label: str) -> None:
    body = _image({"image/png": "PNG", "image/webp": "WEBP"}.get(label, "JPEG"), 64, 64)
    replies = {COVER: _ok(label, body), "/local/dashboard-notify/a.png": _ok("image/png", _image("PNG", 8, 8))}
    seen: list[bytes] = []

    async def go() -> None:
        async with await _serve(replies, seen) as server:
            port = server.sockets[0].getsockname()[1]
            read = ArtReader(f"ws://127.0.0.1:{port}/api/websocket", token=lambda: "tok-123")
            assert await read(COVER) == body
            await read("/local/dashboard-notify/a.png")
            for refused in (COVER + "&token=x", COVER.replace("?cache=0123456789abcdef", ""), COVER.replace("synthetic", "Other"),
                            COVER.replace("media_player.", "camera."), COVER + " HTTP/1.1\r\nX: y"):
                with pytest.raises(CameraReadError, match="path"):
                    await read(refused)

    asyncio.run(go())
    assert len(seen) == 2
    assert seen[0].count(b"Authorization: Bearer tok-123\r\n") == 1 and b"tok-123" not in seen[1]
    assert not any(b"cookie" in head.lower() for head in seen)


@pytest.mark.parametrize("token", ["", "tok 123", "tok\r\nX: y", None])
def test_a_cover_without_a_usable_token_is_never_requested(token: Any) -> None:
    seen: list[bytes] = []

    async def go() -> None:
        async with await _serve({}, seen) as server:
            port = server.sockets[0].getsockname()[1]
            with pytest.raises(CameraReadError, match="credential"):
                await ArtReader(f"ws://127.0.0.1:{port}/api/websocket", token=lambda: token)(COVER)

    asyncio.run(go())
    assert seen == []


def test_png_in_jpeg_cache_is_limited_to_actual_poster_paths() -> None:
    png = _image("PNG", 342, 513)
    poster = "/local/media-dashboard/posters/plex-5.jpg?t=10"
    notice = "/local/dashboard-notify/front.png?v=1"
    other = "/local/media-dashboard/posters/tmdb-1.jpg?t=10"
    replies = {
        poster: _ok("image/jpeg", png),
        notice: _ok("image/jpeg", png),
        other: _ok("image/jpeg", b"<html>not art</html>"),
    }

    async def go() -> None:
        async with await _serve(replies, []) as server:
            port = server.sockets[0].getsockname()[1]
            read = ArtReader(f"ws://127.0.0.1:{port}/api/websocket")
            assert await read(poster) == png
            for path in [notice, other]:
                with pytest.raises(CameraReadError, match="image"):
                    await read(path)

    asyncio.run(go())
