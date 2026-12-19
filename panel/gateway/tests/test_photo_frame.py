"""Current wall-frame still (OP1310): server-only reference, opaque revision, bounded read.

Synthetic only: invented paths, generated pixels, fake readers. No network.
"""

from __future__ import annotations

import asyncio
import io
import random
import re
from typing import Any

import pytest
from PIL import Image

from panel_gateway.connected import project_view
from panel_gateway.photo_frame import FRAME_LIMITS, FrameError, PhotoFrame
from panel_gateway.photo_reference import photo_reference, photo_revision
from panel_gateway.upstream import upstream_value
from tests.test_photo_filter import FRAME, OTHER_FRAME, _policy

PATH = "/local/photo-frame/live/7/photo_0002.jpg"
NEXT = "/local/photo-frame/live/8/photo_0000.jpg"


def _jpeg(width: int = 1600, height: int = 1200, *, exif: bool = True) -> bytes:
    im = Image.new("RGB", (width, height), (40, 120, 200))
    buf = io.BytesIO()
    kwargs: dict[str, Any] = {"quality": 90}
    if exif:
        e = Image.Exif()
        e[0x010F] = "SyntheticCam"  # Make
        e[0x0112] = 6  # rotate: portrait after orientation
        kwargs["exif"] = e.tobytes()
        kwargs["comment"] = b"synthetic-comment"
    im.save(buf, "JPEG", **kwargs)
    return buf.getvalue()


# --- reference policy -------------------------------------------------------------------


@pytest.mark.parametrize("path", [PATH, "/local/photo-frame/live/0/photo_0000.jpg", "/local/photo-frame/live/123456789/photo_9999.jpg"])
def test_reference_accepts_only_the_exact_publisher_format(path: str) -> None:
    assert photo_reference(path) == path
    assert upstream_value("image_url", path) == path


@pytest.mark.parametrize("value", [
    None, 7, "", " " + PATH, PATH + " ", PATH + "?v=1", PATH + "#x", "/local/photo-frame/live/07/photo_0002.jpg",
    "/local/photo-frame/live/x/photo_0002.jpg", "/local/photo-frame/live/7/photo_002.jpg",
    "/local/photo-frame/live/7/photo_00002.jpg", "/local/photo-frame/live/7/photo_0002.png",
    "/local/photo-frame/live/7/../photo_0002.jpg", "http://ha.test/local/photo-frame/live/7/photo_0002.jpg",
    "//ha.test/local/photo-frame/live/7/photo_0002.jpg", "/local/photo-frame/live/1234567890/photo_0002.jpg",
    "/local/photo-frame/live/7/photo_0002.JPG", "/local/immich-album/x.jpg", "/api/camera_proxy/camera.x",
    "/local/photo-frame/live/7/photo_0002.jpg\n", "/local/photo-frame/live/٧/photo_0002.jpg",
])
def test_reference_rejects_everything_else_before_storing(value: object) -> None:
    assert photo_reference(value) is None
    assert upstream_value("image_url", value) is None


def test_revision_is_opaque_lower_hex_and_changes_with_the_frame() -> None:
    rev = photo_revision(PATH)
    assert re.fullmatch(r"[0-9a-f]{24}", rev)
    assert rev == photo_revision(PATH)
    assert rev != photo_revision(NEXT)
    assert "7" not in rev or rev != "7"  # not the generation
    import hashlib
    assert rev != hashlib.sha256(PATH.encode()).hexdigest()[:24]  # keyed, not a guessable digest


def _home(state: str | None, url: object) -> dict[str, Any]:
    attrs = {"displaying_filter_name": "Beach Days", "image_url": url, "current_gen": "7", "cache_bust": 3}
    clean = {k: c for k, r in attrs.items() if (c := upstream_value(k, r)) is not None}
    states = {FRAME: state, OTHER_FRAME: "playing"} if state else {OTHER_FRAME: "playing"}
    return project_view(_policy(), "home", states, {FRAME: clean, OTHER_FRAME: clean})


def test_model_carries_only_the_revision_beside_the_filter() -> None:
    model = _home("playing", PATH)
    entry = model["frame"]
    assert entry["photoRevision"] == photo_revision(PATH)
    assert entry["photoFilter"] == "Beach Days"
    text = repr(model)
    for leak in ("/local", "photo_0002", "photo-frame", "image_url", "current_gen", "cache_bust"):
        assert leak not in text
    # Only the exact publisher bound in Home photos; never a copy elsewhere or another frame.
    assert "photoRevision" not in model["frame_weather"]
    assert "photoRevision" not in model["other_frame"]
    assert _home("paused", PATH)["frame"]["photoRevision"] == photo_revision(PATH)


@pytest.mark.parametrize("state,url", [
    ("idle", PATH), ("unavailable", PATH), (None, PATH), ("playing", PATH + "?v=1"), ("playing", None),
])
def test_model_omits_revision_without_a_valid_playing_reference(state: str | None, url: object) -> None:
    assert "photoRevision" not in _home(state, url).get("frame", {})


# --- PhotoFrame ---------------------------------------------------------------------------


class _Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def now(self) -> float:
        return self.t


class _Upstream:
    def __init__(self) -> None:
        self.available = True
        self.ready = True
        self.states: dict[str, str] = {FRAME: "playing"}
        self.attributes: dict[str, dict[str, object]] = {FRAME: {"image_url": PATH}}

    def scope_ready(self, entities: frozenset[str]) -> bool:
        return self.available and self.ready

    def publish(self, path: str | None, state: str = "playing") -> None:
        self.states[FRAME] = state
        self.attributes[FRAME] = {} if path is None else {"image_url": path}


class _Config:
    def __init__(self) -> None:
        self.policy = _policy()


class _Gateway:
    def __init__(self) -> None:
        self.config = _Config()
        self.upstream = _Upstream()
        self.home_active = True


class _Reader:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.calls: list[str] = []
        self.hook: Any = None

    async def __call__(self, path: str) -> bytes:
        self.calls.append(path)
        if self.hook is not None:
            await self.hook()
        if isinstance(self.data, Exception):
            raise self.data
        return self.data


def _frame(data: bytes | Exception | None = None) -> tuple[PhotoFrame, _Gateway, _Reader, _Clock]:
    gw, clock = _Gateway(), _Clock()
    reader = _Reader(_jpeg() if data is None else data)  # type: ignore[arg-type]
    return PhotoFrame(gw, reader, clock=clock), gw, reader, clock  # type: ignore[arg-type]


def run(coro: Any) -> Any:
    return asyncio.run(coro)


def test_current_read_is_bounded_portrait_and_stripped() -> None:
    frame, _, reader, _ = _frame()

    async def go() -> bytes:
        try:
            return await frame.get(photo_revision(PATH))
        finally:
            frame.close()

    data = run(go())
    assert reader.calls == [PATH]
    assert 0 < len(data) <= 24_000 and data.startswith(b"\xff\xd8\xff")
    im = Image.open(io.BytesIO(data))
    assert im.width <= 600 and im.height <= 800 and im.height > im.width  # orientation applied
    assert not im.getexif() and "comment" not in im.info and "icc_profile" not in im.info and "exif" not in im.info
    assert b"SyntheticCam" not in data and b"synthetic-comment" not in data
    assert FRAME_LIMITS.max_width == 600 and FRAME_LIMITS.max_height == 800 and FRAME_LIMITS.max_output_bytes == 24_000


def test_detailed_frame_fits_the_cold_load_budget() -> None:
    pixels = random.Random(42).randbytes(600 * 800 * 3)
    buf = io.BytesIO()
    Image.frombytes("RGB", (600, 800), pixels).save(buf, "JPEG", quality=90)
    assert buf.tell() > 24_000
    frame, _, _, _ = _frame(buf.getvalue())

    async def go() -> bytes:
        try:
            return await frame.get(photo_revision(PATH))
        finally:
            frame.close()

    assert 0 < len(run(go())) <= 24_000


def test_repeat_reads_use_the_one_cached_current_frame() -> None:
    frame, _, reader, _ = _frame()

    async def go() -> list[bytes]:
        try:
            rev = photo_revision(PATH)
            return list(await asyncio.gather(*(frame.get(rev) for _ in range(5))))
        finally:
            frame.close()

    out = run(go())
    assert len(set(out)) == 1 and reader.calls == [PATH]


def test_returning_to_a_pending_revision_shares_its_fetch() -> None:
    frame, gw, reader, _ = _frame()

    async def go() -> None:
        started = {path: asyncio.Event() for path in (PATH, NEXT)}
        release = {path: asyncio.Event() for path in (PATH, NEXT)}
        return_requested = asyncio.Event()

        async def hold_read() -> None:
            path = reader.calls[-1]
            started[path].set()
            await release[path].wait()

        async def read(path: str) -> bytes | str:
            try:
                return await frame.get(photo_revision(path))
            except FrameError as err:
                return err.reason

        async def read_returning_frame() -> bytes | str:
            return_requested.set()
            return await read(PATH)

        reader.hook = hold_read
        try:
            async with asyncio.timeout(2), asyncio.TaskGroup() as group:
                first = group.create_task(read(PATH))
                await started[PATH].wait()
                gw.upstream.publish(NEXT)
                second = group.create_task(read(NEXT))
                await started[NEXT].wait()
                gw.upstream.publish(PATH)
                returning = group.create_task(read_returning_frame())
                await return_requested.wait()
                release[PATH].set()
                release[NEXT].set()
            assert isinstance(first.result(), bytes) and first.result() == returning.result()
            assert second.result() == "not_found"
            assert reader.calls == [PATH, NEXT]
        finally:
            frame.close()

    run(go())


def test_pending_read_capacity_is_bounded_even_after_rate_budget_refills() -> None:
    frame, gw, reader, clock = _frame()

    async def go() -> None:
        started: asyncio.Queue[str] = asyncio.Queue()
        release = asyncio.Event()
        tasks: list[asyncio.Task[bytes]] = []

        async def hold_read() -> None:
            started.put_nowait(reader.calls[-1])
            await release.wait()

        reader.hook = hold_read
        try:
            async with asyncio.timeout(2):
                for gen in range(3):
                    path = f"/local/photo-frame/live/{gen}/photo_0001.jpg"
                    gw.upstream.publish(path)
                    tasks.append(asyncio.create_task(frame.get(photo_revision(path))))
                    assert await started.get() == path
                clock.t += 20
                gw.upstream.publish(NEXT)
                with pytest.raises(FrameError, match="throttled"):
                    await frame.get(photo_revision(NEXT))
                assert len(reader.calls) == 3
        finally:
            frame.close()
            results = await asyncio.gather(*tasks, return_exceptions=True)
        assert all(isinstance(result, asyncio.CancelledError) for result in results)

    run(go())


def _reason(frame: PhotoFrame, revision: str) -> str:
    async def go() -> str:
        try:
            await frame.get(revision)
        except FrameError as err:
            return err.reason
        return "ok"
    return str(run(go()))


@pytest.mark.parametrize("mutate", ["unavailable", "not_ready", "inactive_home", "idle", "missing", "malformed"])
def test_loss_or_malformed_reference_fails_closed(mutate: str) -> None:
    frame, gw, reader, _ = _frame()
    up = gw.upstream
    if mutate == "unavailable":
        up.available = False
    elif mutate == "not_ready":
        up.ready = False
    elif mutate == "inactive_home":
        gw.home_active = False
    elif mutate == "idle":
        up.publish(PATH, state="idle")
    elif mutate == "missing":
        up.publish(None)
    else:
        up.attributes[FRAME] = {"image_url": PATH + "?v=2"}
    assert _reason(frame, photo_revision(PATH)) == "not_found"
    assert reader.calls == []
    frame.close()


def test_wrong_or_earlier_revision_is_refused_without_fetch() -> None:
    frame, gw, reader, _ = _frame()
    gw.upstream.publish(NEXT)
    assert _reason(frame, photo_revision(PATH)) == "not_found"  # an earlier frame
    assert _reason(frame, "0" * 24) == "not_found"
    assert _reason(frame, "../../etc") == "not_found"
    assert reader.calls == []
    frame.close()


def test_new_generation_replaces_the_cache_and_never_returns_the_old_frame() -> None:
    frame, gw, reader, _ = _frame()
    first = photo_revision(PATH)
    second = photo_revision(NEXT)

    async def go() -> tuple[bytes, str, bytes]:
        try:
            a = await frame.get(first)
            gw.upstream.publish(NEXT)
            reader.data = _jpeg(800, 1200, exif=False)
            try:
                await frame.get(first)
                old = "served"
            except FrameError as err:
                old = err.reason
            b = await frame.get(second)
            return a, old, b
        finally:
            frame.close()

    a, old, b = run(go())
    assert old == "not_found" and a != b and reader.calls == [PATH, NEXT]


def test_frame_changing_during_fetch_is_dropped_as_stale() -> None:
    frame, gw, reader, _ = _frame()

    async def swap() -> None:
        gw.upstream.publish(NEXT)

    reader.hook = swap
    assert _reason(frame, photo_revision(PATH)) == "not_found"
    frame.close()
    assert frame._cached is None


@pytest.mark.parametrize("loss", ["upstream", "home"])
def test_loss_during_fetch_is_dropped(loss: str) -> None:
    frame, gw, reader, _ = _frame()

    async def lose() -> None:
        if loss == "upstream":
            gw.upstream.available = False
        else:
            gw.home_active = False

    reader.hook = lose
    assert _reason(frame, photo_revision(PATH)) == "not_found"
    frame.close()


@pytest.mark.parametrize("data", [
    b"", b"not a jpeg", b"\xff\xd8\xff" + b"\x00" * 64, ValueError("boom /local/secret"),
])
def test_failed_source_can_recover_after_cooldown(data: bytes | Exception) -> None:
    frame, gw, reader, clock = _frame(data)
    gw.upstream.publish(PATH, state="paused")
    rev = photo_revision(PATH)
    try:
        assert _reason(frame, rev) == "unavailable"
        reader.data = _jpeg()
        clock.t += 4.9
        assert _reason(frame, rev) == "unavailable"
        assert reader.calls == [PATH]
        clock.t = 5.0
        assert _reason(frame, rev) == "ok"
        assert reader.calls == [PATH, PATH]
    finally:
        frame.close()


def test_oversize_source_is_refused() -> None:
    big = _jpeg(5000, 4000)  # 20 MP: over the still pixel bound
    frame, _, _, _ = _frame(big)
    assert _reason(frame, photo_revision(PATH)) == "unavailable"
    frame.close()


def test_repeated_misses_are_clamped_without_blocking_current_frames() -> None:
    frame, _, reader, clock = _frame()
    reasons = [_reason(frame, "f" * 24) for _ in range(30)]
    assert reasons[0] == "not_found" and reasons[-1] == "throttled"
    assert reader.calls == []
    assert _reason(frame, photo_revision(PATH)) == "ok"
    assert reader.calls == [PATH]
    assert _reason(frame, "f" * 24) == "throttled"
    clock.t += 120
    assert _reason(frame, "f" * 24) == "not_found"
    frame.close()


def test_upstream_fetches_are_rate_limited_across_generations() -> None:
    frame, gw, reader, _ = _frame()
    results = []
    for gen in range(20):
        path = f"/local/photo-frame/live/{gen}/photo_0001.jpg"
        gw.upstream.publish(path)
        results.append(_reason(frame, photo_revision(path)))
    assert "throttled" in results and len(reader.calls) < 20
    frame.close()


def test_only_the_bound_home_publisher_is_eligible() -> None:
    from panel_gateway.connected import load_policy
    from tests.test_connected import binding
    gw = _Gateway()
    gw.config.policy = load_policy(binding())  # no photo publisher bound
    frame = PhotoFrame(gw, _Reader(_jpeg()), clock=_Clock())  # type: ignore[arg-type]
    assert _reason(frame, photo_revision(PATH)) == "not_found"
    assert frame.permits("everyday") is False
    frame.close()
