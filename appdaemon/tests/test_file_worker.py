"""A network folder that stops answering stops what waits for it, and nothing else (OP1517).

``FileWorker`` itself, and the two apps that lean on it most: the photo fetcher and the calendar.
"""

from __future__ import annotations

import asyncio
import sys
import threading
from datetime import date
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from conftest import closing_create_task, start_app, until

_ROOT = Path(__file__).resolve().parent.parent
for _path in (str(_ROOT), str(_ROOT / "apps")):
    if _path not in sys.path:
        sys.path.insert(0, _path)
if "hassapi" not in sys.modules:
    sys.modules["hassapi"] = MagicMock(Hass=type("_MockHass", (), {"__init__": lambda self, *a, **kw: None}))

from calendar_from_schedule_app.calendar_schedule_app import CalendarScheduleApp
from immich_fetcher.immich_fetcher_app import ImmichFetcherApp
from photo_frame_viewer.photo_frame_viewer_app import PhotoFrameViewerApp
from providers.file_worker import FileWorker, StorageStuck


@pytest.fixture(autouse=True)
def _secrets(monkeypatch):
    monkeypatch.setenv("IMMICH_API_KEY", "test-key")
    monkeypatch.setenv("TOKEN", "tok-123")


class Clock:
    """Counts how often the event loop got a turn."""

    ticks = 0

    async def __aenter__(self) -> "Clock":
        self._task = asyncio.create_task(self._tick())
        return self

    async def __aexit__(self, *exc: object) -> None:
        self._task.cancel()

    async def _tick(self) -> None:
        while True:
            self.ticks += 1
            await asyncio.sleep(0.005)


def _workers() -> int:
    return sum(thread.name == "file-worker" for thread in threading.enumerate())


def _levels(app) -> list[str]:
    return [call.kwargs.get("level", "INFO") for call in app.log.call_args_list if call.kwargs.get("level") != "DEBUG"]


# ------------------------------------------------------------- the worker


def test_it_returns_and_raises_what_the_call_does():
    async def scenario() -> None:
        files = FileWorker(1)
        assert await files.run(int, "ff", base=16) == 255
        with pytest.raises(FileNotFoundError):
            await files.run(Path("/no/such/file").read_text)
        assert not files.stuck

    asyncio.run(scenario())


def test_a_call_that_never_returns_leaves_the_loop_running_and_gets_no_company():
    async def scenario() -> None:
        released, others = threading.Event(), []
        files = FileWorker(0.05)
        async with Clock() as clock:
            first = asyncio.create_task(files.run(released.wait, 2))
            await until(_workers)
            assert not files.stuck, "it still has time"
            with pytest.raises(StorageStuck):
                await first
            assert clock.ticks > 3
        assert files.stuck and _workers() == 1
        for _ in range(3):
            with pytest.raises(StorageStuck):
                await files.run(others.append, 1)
        assert others == [] and _workers() == 1

        released.set()
        await until(lambda: not files.stuck)
        await files.run(others.append, 2)
        assert others == [2]

    asyncio.run(scenario())


def test_calls_at_the_same_time_take_turns():
    async def scenario() -> None:
        at_once, most = 0, 0

        def work() -> None:
            nonlocal at_once, most
            at_once += 1
            most = max(most, at_once)
            threading.Event().wait(0.01)
            at_once -= 1

        files = FileWorker(1)
        await asyncio.gather(*(files.run(work) for _ in range(5)))
        assert most == 1

    asyncio.run(scenario())


# -------------------------------------------------------- the photo fetcher


def _fetcher(tmp_path: Path, photos: int = 3) -> ImmichFetcherApp:
    app = ImmichFetcherApp(MagicMock(), MagicMock())
    app.args = {
        "immich_url": "https://immich.example.com",
        "immich_api_key_env": "IMMICH_API_KEY",
        "output_dir": str(tmp_path / "photos"),
        "config_file": str(tmp_path / "config" / "config.json"),
        "num_photos": photos,
        "default_filters": [{"name": "First", "selection": "all_photos"}, {"name": "Second", "selection": "all_photos"}],
    }
    app.get_state = MagicMock(return_value=None)
    for name in ("set_state", "listen_event", "fire_event", "run_in", "run_every", "log"):
        setattr(app, name, MagicMock())
    app.create_task = closing_create_task()
    start_app(app)
    app._files = FileWorker(0.05)
    app._refresh_caches_if_stale = AsyncMock()
    app._provider.fetch_photo_ids = AsyncMock(return_value=[f"asset-{i}" for i in range(photos)])
    app._provider.download_photo = AsyncMock(side_effect=lambda asset: f"new {asset}".encode())
    app.log.reset_mock()
    return app


def _hang(tmp_path: Path, *names: str) -> dict[str, bytes]:
    """Photos of an earlier fetch."""
    for name in names:
        (tmp_path / "photos" / name).write_bytes(b"old")
    return {name: b"old" for name in names}


def _on_disk(tmp_path: Path) -> dict[str, bytes]:
    return {file.name: file.read_bytes() for file in (tmp_path / "photos").iterdir()}


def _seen_by_the_viewer(tmp_path: Path) -> list[str]:
    viewer = PhotoFrameViewerApp(MagicMock(), MagicMock())
    viewer.source_dir, viewer.options_max, viewer.log = str(tmp_path / "photos"), 50, MagicMock()
    return [Path(path).name for path in viewer._read_source_file_list()]


def test_a_fetch_makes_no_file_call_on_the_event_loop(tmp_path, share):
    app = _fetcher(tmp_path)
    _hang(tmp_path, "photo_0000.jpg", "photo_0007.jpg")
    share.calls.clear()
    asyncio.run(app._do_fetch())
    assert share.on_the_loop == []
    assert ("replace", str(tmp_path / "photos" / ".photo_0002.jpg.tmp")) in share.calls
    assert _on_disk(tmp_path) == {f"photo_000{i}.jpg": f"new asset-{i}".encode() for i in range(3)}


def test_a_write_that_never_returns_stops_one_fetch_and_the_next_does_not_join_it(tmp_path, share):
    app = _fetcher(tmp_path)
    old = _hang(tmp_path, "photo_0000.jpg", "photo_0001.jpg")

    async def scenario() -> None:
        share.stops("photo_0001")
        async with Clock() as clock:
            await app._do_fetch()
            assert clock.ticks > 3
        assert share.waiting == 1
        assert _levels(app) == ["INFO", "WARNING"]
        assert app._status == "error" == app.set_state.call_args.kwargs["state"]
        assert _seen_by_the_viewer(tmp_path) == list(old), "one new photo is already there under its temporary name"

        app.log.reset_mock()
        await app._do_fetch()
        assert share.waiting == 1 and _workers() == 1
        assert _levels(app) == ["WARNING"]
        assert app._status == "error"
        assert app._provider.fetch_photo_ids.await_count == 1, "nothing is asked for that cannot be written"
        app.fire_event.assert_not_called()

        share.answers()
        await until(lambda: not app._files.stuck)
        assert {name: _on_disk(tmp_path)[name] for name in old} == old, "nobody waits for these photos any more"

        await app._do_fetch()

    asyncio.run(scenario())
    assert _on_disk(tmp_path) == {f"photo_000{i}.jpg": f"new asset-{i}".encode() for i in range(3)}
    assert app._status == "idle" and app._empty_filter_names == set()
    # The filter that failed was not skipped: nothing was wrong with it.
    app.fire_event.assert_called_once_with("immich_fetcher_batch_ready", count=3, filter="First")


def test_the_old_photos_stay_when_none_can_be_downloaded(tmp_path):
    app = _fetcher(tmp_path)
    old = _hang(tmp_path, "photo_0000.jpg", "photo_0001.jpg")
    app._provider.download_photo = AsyncMock(side_effect=RuntimeError("no answer"))
    asyncio.run(app._do_fetch())
    assert _on_disk(tmp_path) == old
    # The viewer would put the name of this filter on the old photos.
    app.fire_event.assert_not_called()
    assert app._status == "error"


def test_the_old_photos_stay_when_one_cannot_be_written(tmp_path, monkeypatch):
    app = _fetcher(tmp_path)
    old = _hang(tmp_path, "photo_0000.jpg", "photo_0001.jpg")
    real = open

    def full(path, mode="r", *args, **kwargs):
        if "w" in mode and "photo_0002" in str(path):
            raise OSError(28, "No space left on device")
        return real(path, mode, *args, **kwargs)

    monkeypatch.setattr("builtins.open", full)
    asyncio.run(app._do_fetch())
    monkeypatch.undo()
    assert {name: _on_disk(tmp_path)[name] for name in old} == old
    assert _seen_by_the_viewer(tmp_path) == list(old)
    assert app._status == "error"

    asyncio.run(app._do_fetch())
    assert sorted(_on_disk(tmp_path)) == _seen_by_the_viewer(tmp_path) == [f"photo_000{i}.jpg" for i in range(3)]


def test_a_batch_of_fewer_photos_leaves_nothing_of_the_last_one(tmp_path):
    app = _fetcher(tmp_path)
    _hang(tmp_path, *(f"photo_000{i}.jpg" for i in range(5)), "no-image.png", ".photo_0009.jpg.tmp")
    (tmp_path / "photos" / "keep.txt").write_bytes(b"no photo")

    async def second_fails(asset: str) -> bytes:
        if asset == "asset-1":
            raise RuntimeError("no answer")
        return b"new"

    app._provider.download_photo = second_fails
    asyncio.run(app._do_fetch())
    assert _on_disk(tmp_path) == {"photo_0000.jpg": b"new", "photo_0002.jpg": b"new", "keep.txt": b"no photo"}
    assert _seen_by_the_viewer(tmp_path) == ["photo_0000.jpg", "photo_0002.jpg"]
    assert app.fire_event.call_args.kwargs["count"] == 2


# ------------------------------------------------------------ the calendar


def _calendar(tmp_path: Path) -> CalendarScheduleApp:
    (tmp_path / "plan.yaml").write_text(
        f"schedule: {{name: Plan, plan_start: {date.today()}}}\n"
        f"tasks: [{{id: filter, title: Clean the filter, frequency_days: 30, first_due: {date.today()}}}]\n"
    )
    app = CalendarScheduleApp(MagicMock(), MagicMock())
    app.args = {
        "schedule_dir": str(tmp_path), "schedule_file": "plan.yaml", "state_dir": str(tmp_path / "state"),
        "calendar_entity_id": "calendar.plan", "ha_url": "http://ha.test", "ha_token_env": "TOKEN",
    }
    for name in ("run_in", "run_every", "log"):
        setattr(app, name, MagicMock())
    app.get_state, app.call_service = AsyncMock(return_value="off"), AsyncMock()
    app.create_task = closing_create_task()
    start_app(app)
    app._files = FileWorker(0.05)
    return app


@pytest.fixture
def home_assistant(monkeypatch):
    client = MagicMock(__aenter__=AsyncMock(), __aexit__=AsyncMock(return_value=False))
    client.__aenter__.return_value.get = AsyncMock(return_value=[])
    monkeypatch.setattr("providers.ha_provisioner.ha_rest_client.HaRestClient", lambda *args: client)
    # Its pause between two events. Not ``asyncio.sleep`` itself, which the clock above needs.
    monkeypatch.setattr("calendar_from_schedule_app.calendar_sync.asyncio", MagicMock(sleep=AsyncMock()))


def test_a_sync_makes_no_file_call_on_the_event_loop(tmp_path, share, home_assistant):
    app = _calendar(tmp_path)
    share.calls.clear()
    asyncio.run(app._async_startup())
    assert {"plan.yaml", "state", "plan.yaml.state.json"} <= {Path(path).name for _, path in share.calls}
    assert share.on_the_loop == []
    assert app.call_service.await_count > 0


def test_a_calendar_that_loses_the_share_at_its_first_sync_syncs_later(tmp_path, share, home_assistant):
    app = _calendar(tmp_path)

    async def start() -> None:
        share.stops()
        async with Clock() as clock:
            await app._async_startup()
            assert clock.ticks > 3
        app.run_every.assert_called_once()
        app.call_service.assert_not_awaited()
        assert set(_levels(app)) == {"INFO", "WARNING"}
        share.answers()
        await until(lambda: not app._files.stuck)

    asyncio.run(start())
    asyncio.run(app._do_sync())
    assert app.call_service.await_count > 0
    assert (tmp_path / "state" / "plan.yaml.state.json").exists()
