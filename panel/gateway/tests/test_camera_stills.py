"""Home camera stills: policy binding, scope gating, throttling, coalescing and cancellation.

Images are tiny synthetic PNGs made in the test and rendered by a real StillCache. The
loader is a fake; no network, device or real data is touched.
"""

from __future__ import annotations

import asyncio
import dataclasses
import io
import threading
from collections.abc import Callable
from typing import Any

import pytest
from PIL import Image

from panel_gateway.camera_stills import REASONS, CameraStills, StillError, home_cameras
from panel_gateway.connected import VIEW_IDS, load_policy
from panel_gateway.policy import Policy, PolicyError, Profile
from panel_gateway.stills import StillCache, StillLimits, render_still
from tests.harness import async_test

FRONT = "camera.synthetic_front"
BACK = "camera.synthetic_back"
LEAK = "SECRET-UPSTREAM-https://10.0.0.9/token=abc"


def _item(fid: str, entity: str, group: str, label: str = "Item") -> dict[str, Any]:
    return {"id": fid, "entity": entity, "label": label, "group": group, "attributes": []}


def binding(extra_home: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    home = [
        _item("cam_front", FRONT, "cameras", "Front"),
        _item("cam_back", BACK, "cameras", "Back"),
        _item("weather_now", "sensor.synthetic_temp", "weather", "Outside"),
        _item("cam_sensor", "binary_sensor.synthetic_motion", "cameras", "Motion"),
        *(extra_home or []),
    ]
    views: dict[str, list[dict[str, Any]]] = {"home": home}
    for n, view_id in enumerate(VIEW_IDS[1:], start=10):
        views[view_id] = [_item(f"item_{n:03d}", "light.synthetic_lamp", "lights", "Lamp")]
    views["rooms/shed"].append(_item("room_cam", "camera.synthetic_shed", "sensors", "Shed"))
    return {"version": 1, "views": views}


def png(color: tuple[int, int, int] = (200, 40, 40), size: int = 8) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (size, size), color).save(buf, "PNG")
    return buf.getvalue()


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class Loader:
    """Fake upstream: returns ``images[entity]``, optionally gated or failing."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.images: dict[str, object] = {FRONT: png(), BACK: png((10, 120, 220))}
        self.gate: asyncio.Event | None = None
        self.fail: Exception | None = None
        self.active = 0
        self.peak = 0
        self.cancelled = 0

    async def __call__(self, entity_id: str) -> bytes:
        self.calls.append(entity_id)
        self.active += 1
        self.peak = max(self.peak, self.active)
        try:
            if self.gate is not None:
                await self.gate.wait()
            if self.fail is not None:
                raise self.fail
            return self.images[entity_id]  # type: ignore[return-value]
        except asyncio.CancelledError:
            self.cancelled += 1
            raise
        finally:
            self.active -= 1


def make(
    loader: Loader | None = None,
    render: Callable[[bytes, StillLimits], bytes] = render_still,
    **kwargs: Any,
) -> tuple[CameraStills, Loader, Clock]:
    loader = loader or Loader()
    clock = Clock()
    cache = StillCache(render=render, clock=clock)
    stills = CameraStills(load_policy(binding()), loader, cache, clock=clock, **kwargs)
    return stills, loader, clock


async def tick(n: int = 5) -> None:
    for _ in range(n):
        await asyncio.sleep(0)


async def reason(coro: Any) -> str:
    with pytest.raises(StillError) as info:
        await coro
    assert info.value.reason in REASONS and str(info.value) == info.value.reason
    assert info.value.__cause__ is None
    return info.value.reason


def is_jpeg(data: bytes) -> bool:
    return data[:3] == b"\xff\xd8\xff" and data[-2:] == b"\xff\xd9"


# --- policy binding ---------------------------------------------------------------------


def test_only_home_camera_group_camera_kind_is_bound() -> None:
    cameras = home_cameras(load_policy(binding()))
    assert dict(cameras) == {"cam_front": FRONT, "cam_back": BACK}
    with pytest.raises(TypeError):
        cameras["cam_x"] = "camera.x"  # type: ignore[index]


def test_garage_reuses_only_the_exact_home_wall_camera() -> None:
    garage = "camera.garage_g5_dome_medium_resolution_channel"
    policy = load_policy(binding([
        _item("cam_g", garage, "cameras", "Renamed"),
        _item("cam_other", "camera.garage", "cameras", "Garage"),
    ]))
    assert home_cameras(policy)["cam_g"] == garage
    for key in ("cam_g", "cam_other", "cam_front", "room_cam"):
        value = policy.features[key].value({garage: "idle"})
        assert ("garageCamera" in value) == (key == "cam_g")
        assert garage not in str(value)


def test_more_than_nine_cameras_or_shared_entity_fails_closed() -> None:
    nine = [_item(f"cam_{n}", f"camera.synthetic_{n}", "cameras", f"Cam {n}") for n in range(7)]
    assert len(home_cameras(load_policy(binding(nine)))) == 9
    ten = [*nine, _item("cam_9", "camera.synthetic_9", "cameras", "Cam 9")]
    with pytest.raises(PolicyError, match="camera_limit"):
        home_cameras(load_policy(binding(ten)))
    with pytest.raises(PolicyError, match="camera_duplicate"):
        home_cameras(load_policy(binding([_item("cam_again", FRONT, "cameras", "Again")])))


def test_profile_must_exist_and_allow_home() -> None:
    policy = load_policy(binding())
    with pytest.raises(PolicyError, match="camera_profile"):
        home_cameras(policy, "kiosk")
    rooms_only = dataclasses.replace(
        policy, profiles={"rooms": Profile("rooms", frozenset(v for v in VIEW_IDS if v != "home"))}
    )
    with pytest.raises(PolicyError, match="camera_profile"):
        home_cameras(rooms_only, "rooms")
    with pytest.raises(PolicyError):
        CameraStills(rooms_only, Loader(), StillCache(), profile_id="rooms")


def test_construction_bounds() -> None:
    policy: Policy = load_policy(binding())
    for kwargs in (
        {"min_interval": 4.9},
        {"min_interval": float("nan")},
        {"reuse_seconds": -1.0},
        {"timeout": 0.0},
        {"timeout": float("inf")},
        {"max_pending": 0},
        {"max_pending": 10},
    ):
        with pytest.raises(ValueError):
            CameraStills(policy, Loader(), StillCache(), **kwargs)


# --- keys and scope ---------------------------------------------------------------------


@async_test
async def test_malicious_and_foreign_keys_never_reach_the_loader() -> None:
    stills, loader, _ = make()
    stills.set_scope(["cam_front"])
    for key in ("weather_now", "cam_sensor", "room_cam", FRONT, "camera.synthetic_shed", "", "CAM_FRONT", "../cam_front"):
        assert await reason(stills.get(key)) == "unknown_camera"
    for bad in (None, 1, b"cam_front", ["cam_front"]):
        assert await reason(stills.get(bad)) == "unknown_camera"  # type: ignore[arg-type]
    assert await reason(stills.get("cam_back")) == "not_in_scope"
    assert loader.calls == []
    assert stills.set_scope(["cam_back", "room_cam", FRONT, 3, "weather_now"]) == {"cam_back"}  # type: ignore[list-item]
    with pytest.raises(TypeError):
        stills.set_scope("cam_front")
    assert stills.scope == {"cam_back"} and stills.cameras == {"cam_front", "cam_back"}
    await stills.close()


@async_test
async def test_in_scope_camera_returns_a_rendered_jpeg_and_reuses_it_in_window() -> None:
    stills, loader, clock = make()
    stills.set_scope(["cam_front", "cam_back"])
    data = await stills.get("cam_front")
    assert is_jpeg(data) and loader.calls == [FRONT]
    clock.now += 4.9
    assert await stills.get("cam_front") is data and loader.calls == [FRONT]
    clock.now += 0.1
    loader.images[FRONT] = png((0, 200, 0))
    fresh = await stills.get("cam_front")
    assert is_jpeg(fresh) and fresh != data and loader.calls == [FRONT, FRONT]
    await stills.close()


# --- failures and throttle --------------------------------------------------------------


@async_test
async def test_failure_is_opaque_throttled_and_never_serves_a_previous_frame() -> None:
    stills, loader, clock = make()
    stills.set_scope(["cam_front"])
    assert is_jpeg(await stills.get("cam_front"))
    clock.now += 5.0
    loader.fail = RuntimeError(LEAK)
    with pytest.raises(StillError) as info:
        await stills.get("cam_front")
    assert info.value.reason == "unavailable" and LEAK not in repr(info.value) and FRONT not in str(info.value)
    assert await reason(stills.get("cam_front")) == "throttled"  # not the earlier frame
    clock.now += 4.99
    assert await reason(stills.get("cam_front")) == "throttled"
    assert loader.calls == [FRONT, FRONT]
    loader.fail = None
    clock.now += 0.01
    assert is_jpeg(await stills.get("cam_front")) and len(loader.calls) == 3
    await stills.close()


@async_test
async def test_bad_upstream_bytes_fail_closed() -> None:
    stills, loader, clock = make()
    stills.set_scope(["cam_front"])
    limit = StillLimits().max_input_bytes
    for payload in (b"", b"not an image " + LEAK.encode(), "text", bytearray(png()), b"\x00" * (limit + 1)):
        loader.images[FRONT] = payload
        assert await reason(stills.get("cam_front")) == "unavailable"
        clock.now += 5.0
    await stills.close()


@async_test
async def test_upstream_read_times_out_and_is_cancelled() -> None:
    loader = Loader()
    loader.gate = asyncio.Event()
    stills, _, _ = make(loader, timeout=0.05)
    stills.set_scope(["cam_front"])
    assert await reason(stills.get("cam_front")) == "unavailable"
    assert loader.cancelled == 1 and loader.active == 0
    assert await reason(stills.get("cam_front")) == "throttled"
    await stills.close()


# --- coalescing and serial work ---------------------------------------------------------


@async_test
async def test_concurrent_calls_share_one_attempt_and_survive_a_cancelled_waiter() -> None:
    loader = Loader()
    loader.gate = asyncio.Event()
    stills, _, _ = make(loader)
    stills.set_scope(["cam_front"])
    first = asyncio.create_task(stills.get("cam_front"))
    second = asyncio.create_task(stills.get("cam_front"))
    third = asyncio.create_task(stills.get("cam_front"))
    await tick()
    second.cancel()
    await tick()
    loader.gate.set()
    a, c = await first, await third
    assert a is c and is_jpeg(a) and second.cancelled()
    assert loader.calls == [FRONT] and loader.cancelled == 0
    await stills.close()


@async_test
async def test_only_one_upstream_and_render_at_once_with_bounded_pending() -> None:
    loader = Loader()
    loader.gate = asyncio.Event()
    stills, _, _ = make(loader, max_pending=2)
    stills.set_scope(["cam_front", "cam_back"])
    front = asyncio.create_task(stills.get("cam_front"))
    back = asyncio.create_task(stills.get("cam_back"))
    await tick()
    assert loader.calls == [FRONT]  # the second camera waits for the slot
    stills2, loader2, _ = make(max_pending=1)
    loader2.gate = asyncio.Event()
    stills2.set_scope(["cam_front", "cam_back"])
    held = asyncio.create_task(stills2.get("cam_front"))
    await tick()
    assert await reason(stills2.get("cam_back")) == "busy" and loader2.calls == [FRONT]
    loader.gate.set()
    loader2.gate.set()
    assert is_jpeg(await front) and is_jpeg(await back) and is_jpeg(await held)
    assert loader.peak == 1 and loader.calls == [FRONT, BACK]
    await stills.close()
    await stills2.close()


# --- scope races and cancellation boundary ----------------------------------------------


@async_test
async def test_scope_removal_cancels_and_readd_ignores_the_old_attempt() -> None:
    loader = Loader()
    loader.gate = asyncio.Event()
    stills, _, clock = make(loader)
    stills.set_scope(["cam_front"])
    waiter = asyncio.create_task(stills.get("cam_front"))
    await tick()
    stills.set_scope([])
    assert await reason(waiter) == "not_in_scope"
    assert loader.cancelled == 1
    stills.set_scope(["cam_front"])
    loader.gate.set()
    assert await reason(stills.get("cam_front")) == "throttled"  # still within five seconds
    clock.now += 5.0
    assert is_jpeg(await stills.get("cam_front")) and loader.calls == [FRONT, FRONT]
    await stills.close()


@async_test
async def test_late_render_after_remove_and_readd_is_discarded_and_holds_the_slot() -> None:
    started, release = threading.Event(), threading.Event()
    renders: list[bytes] = []

    def gated(source: bytes, limits: StillLimits) -> bytes:
        started.set()
        release.wait(5)
        out = render_still(source, limits)
        renders.append(out)
        return out

    stills, loader, clock = make(render=gated)
    stills.set_scope(["cam_front", "cam_back"])
    old = asyncio.create_task(stills.get("cam_front"))
    assert await asyncio.to_thread(started.wait, 5)
    stills.set_scope(["cam_back"])
    stills.set_scope(["cam_front", "cam_back"])  # re-added while the old render runs
    assert await reason(old) == "not_in_scope"
    back = asyncio.create_task(stills.get("cam_back"))
    await tick()
    assert loader.calls == [FRONT]  # the slot is held until the thread job returns
    release.set()
    assert is_jpeg(await back) and loader.calls == [FRONT, BACK] and len(renders) == 2
    assert await reason(stills.get("cam_front")) == "throttled"  # the late frame was dropped
    clock.now += 5.0
    assert is_jpeg(await stills.get("cam_front")) and loader.calls == [FRONT, BACK, FRONT]
    await stills.close()


@async_test
async def test_reset_drops_frames_and_scope_and_readd_does_not_revive_them() -> None:
    stills, loader, clock = make()
    stills.set_scope(["cam_front"])
    assert is_jpeg(await stills.get("cam_front"))
    stills.reset()
    assert stills.scope == frozenset()
    assert await reason(stills.get("cam_front")) == "not_in_scope"
    stills.set_scope(["cam_front"])
    assert await reason(stills.get("cam_front")) == "throttled"  # never the pre-reset frame
    clock.now += 5.0
    assert is_jpeg(await stills.get("cam_front")) and len(loader.calls) == 2
    await stills.close()


@async_test
async def test_close_ends_attempts_and_refuses_further_use() -> None:
    loader = Loader()
    loader.gate = asyncio.Event()
    stills, _, _ = make(loader)
    stills.set_scope(["cam_front"])
    waiter = asyncio.create_task(stills.get("cam_front"))
    await tick()
    await stills.close()
    assert await reason(waiter) == "closed" and loader.cancelled == 1 and stills.closed
    assert await reason(stills.get("cam_front")) == "closed"
    with pytest.raises(StillError):
        stills.set_scope(["cam_front"])
    await stills.close()  # idempotent


@async_test
async def test_waiting_for_another_camera_does_not_consume_the_refresh_window() -> None:
    loader = Loader()
    loader.gate = asyncio.Event()
    stills, _, clock = make(loader)
    try:
        stills.set_scope(["cam_front", "cam_back"])
        front = asyncio.create_task(stills.get("cam_front"))
        back = asyncio.create_task(stills.get("cam_back"))
        await tick()
        assert loader.calls == [FRONT]
        clock.now += 7
        loader.fail = RuntimeError("offline")
        loader.gate.set()
        assert await reason(front) == await reason(back) == "unavailable"
        assert loader.calls == [FRONT, BACK]
        loader.fail = None
        clock.now += 4
        assert await reason(stills.get("cam_back")) == "throttled"
        assert loader.calls == [FRONT, BACK]
        clock.now += 1
        assert is_jpeg(await stills.get("cam_back"))
    finally:
        await stills.close()


@async_test
async def test_late_image_after_loader_suppresses_timeout_is_discarded() -> None:
    async def late(_: str) -> bytes:
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            return png()
        raise AssertionError("unexpected release")

    stills = CameraStills(load_policy(binding()), late, StillCache(), timeout=0.05)
    stills.set_scope(["cam_front"])
    try:
        assert await reason(stills.get("cam_front")) == "unavailable"
        assert await reason(stills.get("cam_front")) == "throttled"
    finally:
        await stills.close()


@async_test
async def test_cancelled_close_still_shuts_down_the_executor() -> None:
    from unittest.mock import patch

    reading, cleaning = asyncio.Event(), asyncio.Event()

    async def slow_cleanup(_: str) -> bytes:
        reading.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cleaning.set()
            await asyncio.Event().wait()
        raise AssertionError

    stills = CameraStills(load_policy(binding()), slow_cleanup, StillCache())
    stills.set_scope(["cam_front"])
    with patch.object(stills._worker, "shutdown", wraps=stills._worker.shutdown) as shutdown:
        waiter = asyncio.create_task(stills.get("cam_front"))
        await asyncio.wait_for(reading.wait(), 2)
        closer = asyncio.create_task(stills.close())
        await asyncio.wait_for(cleaning.wait(), 2)
        closer.cancel()
        with pytest.raises(asyncio.CancelledError):
            await closer
        await stills.close()
        assert await reason(waiter) == "closed"
        shutdown.assert_called_once()
