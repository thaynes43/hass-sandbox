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
import types
from collections.abc import Iterator, Mapping
from typing import Any

import pytest
from PIL import Image

from panel_gateway.art_frame import ART_LIMITS, ArtFrame, ArtReader, render_art
from panel_gateway.camera_reader import CameraReadError
from panel_gateway.connected import load_policy
from panel_gateway.photo_frame import FrameError
from panel_gateway.photo_reference import photo_revision
from panel_gateway.stills import StillLimits
from tests.harness import Harness, async_test
from tests.test_connected import TEMP, _item, binding

_PATH = re.compile(r"/local/synthetic-art/[a-z0-9_-]{1,40}\.(?:jpg|png|webp)(?:\?t=[0-9]{1,10})?")

_UNSET: Any = object()


def _path(name: str) -> str:
    return f"/local/synthetic-art/{name}.jpg"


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

    def current_art(policy: Any, states: Mapping[str, str], attributes: Mapping[str, Mapping[str, object]]) -> Any:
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
        self.desired = frozenset({TEMP})
        self.subscribed = frozenset({TEMP})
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


@pytest.mark.parametrize("fmt", ["JPEG", "PNG", "WEBP"])
def test_detailed_art_still_fits_the_byte_limit(fmt: str) -> None:
    source = _image(fmt, 960, 600, noise=True, **({"lossless": True} if fmt == "WEBP" else {}))
    assert len(source) > 48_000
    assert 0 < len(render_art(source)) <= 48_000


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
    assert out[0].startswith(b"\xff\xd8\xff") and len(out[0]) <= 48_000
    assert Image.open(io.BytesIO(out[0])).size == (480, 300)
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


def test_rotation_keeps_within_the_fetch_budget_and_the_cache_limit(published: _Published) -> None:
    paths = [_path(f"rot_{i}") for i in range(40)]
    published.paths = paths
    art, _, reader, clock = _art(_image("JPEG", 64, 64))
    results = []
    for path in paths[:20]:
        results.append(_reason(art, _rev(path)))
    assert results[:12] == ["ok"] * 12 and results[12] == "throttled"  # burst, then the refill rate
    clock.t += 60
    for path in paths[20:]:
        clock.t += 1
        assert _reason(art, _rev(path)) == "ok"
    assert len(art._cache) == 32
    before = len(reader.calls)
    assert _reason(art, _rev(paths[-1])) == "ok" and len(reader.calls) == before  # immutable: not read again
    art.close()


def test_pending_loads_are_capped(published: _Published) -> None:
    paths = [_path(f"slow_{i}") for i in range(9)]
    published.paths = paths
    art, _, reader, _ = _art()

    async def go() -> None:
        release = asyncio.Event()

        async def hold(_: str) -> None:
            await release.wait()

        reader.hook = hold
        tasks = [asyncio.create_task(art.get(_rev(path))) for path in paths[:8]]
        try:
            await asyncio.sleep(0.01)
            assert len(reader.calls) == 3  # three upstream reads at once; the rest wait
            with pytest.raises(FrameError, match="throttled"):
                await art.get(_rev(paths[8]))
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


@pytest.mark.parametrize("loss", ["revoked", "home", "upstream", "unsubscribed", "undesired", "state", "closed"])
def test_cached_art_is_dropped_on_revocation_or_loss(published: _Published, loss: str) -> None:
    art, gw, reader, _ = _art()
    assert _reason(art, _rev(A)) == "ok"
    if loss == "revoked":
        published.paths = [_path("poster_b")]
        gw.upstream.state_revision += 1
    elif loss == "home":
        gw.home_active = False
    elif loss == "upstream":
        gw.upstream.available = False
    elif loss == "unsubscribed":
        gw.upstream.subscribed = frozenset()
    elif loss == "undesired":
        gw.upstream.desired = frozenset()
    elif loss == "state":
        gw.upstream.states[TEMP] = "unavailable"
        gw.upstream.state_revision += 1
    else:
        art.close()
    assert _reason(art, _rev(A)) == "not_found"
    assert art._cache == {} and reader.calls == [A]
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
    assert _reason(art, _rev(A)) == "not_found"
    assert art._cache == {} and art._failed_until == {}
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
    assert art._cache == {}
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
            assert art._cache == {} and reader.calls == [good]

            h.ha.push_raw_event({"c": {entity: {"+": {"a": {"notifications": rows}}}}})
            await h.clock.advance(0)
            assert (await art.get(revision)).startswith(b"\xff\xd8\xff")
            h.ha.set_state(entity, "unavailable")
            await h.clock.advance(0)
            with pytest.raises(FrameError, match="not_found"):
                await art.get(revision)
            assert art._cache == {} and reader.calls == [good, good]
        finally:
            art.close()


@pytest.mark.parametrize("data", [b"", b"not an image", b"GIF89a" + b"\x00" * 64, ValueError("boom /local/secret")])
def test_failed_source_can_recover_after_a_short_cooldown(published: _Published, data: bytes | Exception) -> None:
    art, _, reader, clock = _art(data)
    assert _reason(art, _rev(A)) == "unavailable"
    reader.data = _image("PNG")
    clock.t = 4.9
    assert _reason(art, _rev(A)) == "unavailable" and reader.calls == [A]
    clock.t = 5.0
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
    {_rev(A): A, "0" * 24: "/local/synthetic-art/../secret.jpg"},
    {f"{i:024x}": _path(f"many_{i}") for i in range(257)},
])
def test_an_unexpected_reference_result_publishes_nothing(published: _Published, mapping: object) -> None:
    published.override = mapping
    art, _, reader, _ = _art()
    assert art.current() == {} and _reason(art, _rev(A)) == "not_found" and reader.calls == []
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
            for name, reason in (("moved.jpg", "status"), ("gone.jpg", "status"), ("gif.jpg", "content_type"),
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
