"""Unit tests for MediaDashboardApp.

Mocks AppDaemon methods, HAProvisioner, and all three fetchers —
no real network or HA access required.
"""

from __future__ import annotations

import asyncio
import datetime
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# ---------------------------------------------------------------------------
# Mock hassapi before importing the app
# ---------------------------------------------------------------------------
mock_hass = MagicMock()
mock_hass.Hass = type("_MockHass", (), {"__init__": lambda self, *a, **kw: None})
sys.modules["hassapi"] = mock_hass

_repo_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_repo_root / "apps"))
sys.path.insert(0, str(_repo_root))

import media_dashboard_app.media_dashboard_app as mda
from media_dashboard_app.media_dashboard_app import (
    MediaDashboardApp,
    SENSOR_STATUS,
    SENSOR_DETAIL,
    COMMAND_EVENT,
    _classify_showtime_cache,
    _showtime_title_matches,
)
from providers.media_providers.types import (
    FetchResult,
    MediaItem,
    ShowtimeCache,
    ShowtimeEntry,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_item(
    id: str = "tmdb-1",
    title: str = "Test Movie",
    tmdb_popularity: float = 50.0,
    added_at: str = "",
    release_date: str = "",
    source: str = "tmdb",
    tmdb_id: int = 1,
    summary: str = "",
    has_showtimes: bool = False,
    local_poster: str = "",
    media_type: str = "movie",
    runtime_min: int = 0,
    release_type: str = "",
) -> MediaItem:
    return MediaItem(
        id=id,
        title=title,
        tmdb_popularity=tmdb_popularity,
        added_at=added_at,
        release_date=release_date,
        source=source,
        tmdb_id=tmdb_id,
        summary=summary,
        has_showtimes=has_showtimes,
        local_poster=local_poster or f"{id}.jpg",
        media_type=media_type,
        runtime_min=runtime_min,
        release_type=release_type,
    )


def _now_iso() -> str:
    return datetime.datetime.now(tz=datetime.timezone.utc).isoformat()


def _days_ago_iso(days: int) -> str:
    dt = datetime.datetime.now(tz=datetime.timezone.utc) - datetime.timedelta(days=days)
    return dt.isoformat()


def _today_iso() -> str:
    return datetime.date.today().isoformat()


def _date_iso(offset_days: int) -> str:
    return (datetime.date.today() + datetime.timedelta(days=offset_days)).isoformat()


def _entry(date_offset: int = 0, cinema: str = "AMC Methuen 20", times=None):
    """A ShowtimeEntry dated relative to today (the fetcher always sets a date)."""
    iso = _date_iso(date_offset)
    return ShowtimeEntry(
        cinema_name=cinema,
        times=list(times or ["7:00pm"]),
        day=iso,
        date=iso,
    )


class _FrozenDateTimeModule:
    """Stand-in for the ``datetime`` module with a pinned local clock.

    Patched onto the app module only (it rebinds that module's global name), so
    the rest of the process keeps the real clock.  Used to prove the calendar
    comparison does not care what time of day it is — the old hour-based check
    called a cache fetched this morning "stale" at 23:59 local, because 23:59
    EDT is already 03:59 UTC the next day.
    """

    def __init__(self, now_local: datetime.datetime) -> None:
        frozen = now_local

        class _Date(datetime.date):
            @classmethod
            def today(cls):
                return frozen.date()

        class _DateTime(datetime.datetime):
            @classmethod
            def now(cls, tz=None):
                return frozen.astimezone(tz) if tz else frozen.replace(tzinfo=None)

        self.date = _Date
        self.datetime = _DateTime
        self.timedelta = datetime.timedelta
        self.timezone = datetime.timezone


def _freeze(app_now: datetime.datetime):
    """Patch the app module's ``datetime`` with a frozen clock."""
    return patch.object(mda, "datetime", _FrozenDateTimeModule(app_now))


# ---------------------------------------------------------------------------
# App factory
# ---------------------------------------------------------------------------

_DEFAULT_ARGS: Dict[str, Any] = {
    "tautulli_url": "http://tautulli:8181",
    "tautulli_api_key_env": "TAUTULLI_API_KEY",
    "tmdb_api_key_env": "TMDB_API_KEY",
    "serpapi_api_key_env": "SERPAPI_KEY",
    "location": "Westford, MA",
    "theaters": ["AMC Tyngsboro 12"],
    "ha_url": "http://ha:8123",
    "ha_token_env": "TOKEN",
    "max_items_per_category": 10,
    "popularity_threshold": 10.0,
    "vote_count_threshold": 50,
    "stale_ttl_days": 7,
    "poster_sync_shell_command": "media_dashboard_sync_posters",
}


def _make_app(extra_args: dict | None = None, tmpdir: str | None = None) -> MediaDashboardApp:
    """Create a MediaDashboardApp with mocked AD methods and temp directories."""
    td = tmpdir or tempfile.mkdtemp(prefix="mda_test_")

    ad = MagicMock()
    app = MediaDashboardApp(ad, MagicMock())

    args = dict(_DEFAULT_ARGS)
    # Point filesystem paths to temp dir
    args["media_fs_root"] = td
    args["poster_media_subdir"] = "posters"
    args["poster_www_subdir"] = "posters"
    args["preferences_file_subdir"] = "prefs"
    args["showtime_cache_subdir"] = "showtimes"

    if extra_args:
        args.update(extra_args)

    app.args = args

    app.get_state = MagicMock(return_value=None)
    app.set_state = MagicMock()
    app.call_service = MagicMock()
    app.listen_state = MagicMock()
    app.listen_event = MagicMock()
    app.fire_event = MagicMock()
    app.run_in = MagicMock()
    app.run_every = MagicMock()
    app.run_daily = MagicMock()
    app.cancel_timer = MagicMock()
    app.log = MagicMock()
    app.create_task = MagicMock()
    app.name = "media_dashboard_app"

    # Patch fetcher constructors so initialize() doesn't try to resolve real secrets
    with patch("media_dashboard_app.media_dashboard_app.TautulliFetcher") as MockT, \
         patch("media_dashboard_app.media_dashboard_app.TmdbFetcher") as MockTM, \
         patch("media_dashboard_app.media_dashboard_app.SerpApiFetcher") as MockS:

        mock_tautulli = MagicMock()
        mock_tautulli.fetch_recently_added = AsyncMock(
            return_value=FetchResult(items=[], status="ok")
        )
        mock_tautulli.download_posters = AsyncMock(return_value=0)
        MockT.return_value = mock_tautulli

        mock_tmdb = MagicMock()
        mock_tmdb.fetch_in_theaters = AsyncMock(
            return_value=FetchResult(items=[], status="ok")
        )
        mock_tmdb.fetch_coming_soon = AsyncMock(
            return_value=FetchResult(items=[], status="ok")
        )
        mock_tmdb.download_posters = AsyncMock(return_value=0)
        mock_tmdb.fetch_detail = AsyncMock(
            return_value=_make_item(summary="A great film")
        )
        MockTM.return_value = mock_tmdb

        mock_serpapi = MagicMock()
        mock_serpapi.fetch_showtimes = AsyncMock(
            return_value=ShowtimeCache(date=datetime.date.today().isoformat(), films={})
        )
        MockS.return_value = mock_serpapi

        app.initialize()

    return app


def _run(coro):
    """Run a coroutine in a fresh event loop."""
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def _startup(app: MediaDashboardApp) -> None:
    """Run the async startup coroutine with provisioner mocked out."""
    mock_prov = MagicMock()
    mock_prov.ensure_script = AsyncMock(return_value=False)
    with patch("providers.ha_provisioner.HAProvisioner", return_value=mock_prov):
        _run(app._async_startup())


# ---------------------------------------------------------------------------
# Tests: Initialization
# ---------------------------------------------------------------------------

class TestInitialize:
    def test_initialize_calls_run_in(self):
        app = _make_app()
        app.run_in.assert_called_once()
        callback = app.run_in.call_args[0][0]
        delay = app.run_in.call_args[0][1]
        assert callable(callback)
        assert delay == 0

    def test_initialize_creates_directories(self):
        td = tempfile.mkdtemp(prefix="mda_dirs_")
        app = _make_app(tmpdir=td)
        assert os.path.isdir(os.path.join(td, "posters"))
        assert os.path.isdir(os.path.join(td, "prefs"))
        assert os.path.isdir(os.path.join(td, "showtimes"))

    def test_initialize_fetchers_instantiated(self):
        td = tempfile.mkdtemp(prefix="mda_fetch_")
        with patch("media_dashboard_app.media_dashboard_app.TautulliFetcher") as MockT, \
             patch("media_dashboard_app.media_dashboard_app.TmdbFetcher") as MockTM, \
             patch("media_dashboard_app.media_dashboard_app.SerpApiFetcher") as MockS:

            MockT.return_value = MagicMock()
            MockTM.return_value = MagicMock()
            MockS.return_value = MagicMock()

            ad = MagicMock()
            app = MediaDashboardApp(ad, MagicMock())
            args = dict(_DEFAULT_ARGS)
            args["media_fs_root"] = td
            args["poster_media_subdir"] = "posters"
            args["preferences_file_subdir"] = "prefs"
            args["showtime_cache_subdir"] = "showtimes"
            app.args = args
            for attr in ("get_state", "set_state", "call_service", "listen_state",
                         "listen_event", "fire_event", "run_in", "run_every",
                         "cancel_timer", "log", "create_task"):
                setattr(app, attr, MagicMock())

            app.initialize()

            MockT.assert_called_once()
            MockTM.assert_called_once()
            MockS.assert_called_once()

    def test_initialize_loads_preferences_from_file(self):
        td = tempfile.mkdtemp(prefix="mda_prefs_")
        prefs_dir = os.path.join(td, "prefs")
        os.makedirs(prefs_dir, exist_ok=True)
        prefs_file = os.path.join(prefs_dir, "preferences.json")
        prefs_data = {
            "hidden": ["tmdb-999"],
            "liked": ["plex-111"],
            "hidden_at": {"tmdb-999": "2026-01-01T00:00:00"},
            "liked_at": {"plex-111": "2026-01-02T00:00:00"},
        }
        with open(prefs_file, "w") as f:
            json.dump(prefs_data, f)

        app = _make_app(tmpdir=td)
        assert "tmdb-999" in app._preferences["hidden"]
        assert "plex-111" in app._preferences["liked"]


# ---------------------------------------------------------------------------
# Tests: Sensor publication
# ---------------------------------------------------------------------------

class TestPublishSensor:
    def test_sensor_attributes_match_schema(self):
        app = _make_app()
        app._categories["in_theaters"] = [_make_item("tmdb-1", "Movie A")]
        app._fetch_status = {"tautulli": "ok", "tmdb": "ok", "serpapi": "ok"}

        app._publish_sensor()

        app.set_state.assert_called()
        call = app.set_state.call_args
        entity_id = call[0][0]
        state = call[1]["state"]
        attrs = call[1]["attributes"]

        assert entity_id == SENSOR_STATUS
        assert state == "ok"
        assert "categories" in attrs
        assert "fetch_status" in attrs
        assert "last_updated" in attrs
        assert "friendly_name" in attrs
        assert "icon" in attrs
        assert "in_theaters" in attrs["categories"]
        assert "plex_movies" in attrs["categories"]
        assert "plex_shows" in attrs["categories"]
        assert "coming_soon" in attrs["categories"]

    def test_sensor_state_all_ok(self):
        app = _make_app()
        app._fetch_status = {"tautulli": "ok", "tmdb": "ok", "serpapi": "ok"}
        app._publish_sensor()
        assert app.set_state.call_args[1]["state"] == "ok"

    def test_sensor_state_partial_when_some_error(self):
        app = _make_app()
        app._fetch_status = {"tautulli": "ok", "tmdb": "error", "serpapi": "ok"}
        app._publish_sensor()
        assert app.set_state.call_args[1]["state"] == "partial"

    def test_sensor_state_error_when_all_error(self):
        app = _make_app()
        app._fetch_status = {"tautulli": "error", "tmdb": "error", "serpapi": "error"}
        app._publish_sensor()
        assert app.set_state.call_args[1]["state"] == "error"

    def test_caps_items_at_max(self):
        app = _make_app(extra_args={"max_items_per_category": 3})
        app._categories["in_theaters"] = [
            _make_item(f"tmdb-{i}", f"Movie {i}", tmdb_popularity=float(100 - i))
            for i in range(15)
        ]
        app._publish_sensor()

        attrs = app.set_state.call_args[1]["attributes"]
        assert len(attrs["categories"]["in_theaters"]) == 3

    def test_items_serialized_as_dicts(self):
        app = _make_app()
        app._categories["plex_movies"] = [_make_item("plex-1", "Plex Movie")]
        app._publish_sensor()

        attrs = app.set_state.call_args[1]["attributes"]
        items = attrs["categories"]["plex_movies"]
        assert len(items) == 1
        assert isinstance(items[0], dict)
        assert items[0]["id"] == "plex-1"
        assert items[0]["title"] == "Plex Movie"


# ---------------------------------------------------------------------------
# Tests: Preferences
# ---------------------------------------------------------------------------

class TestPreferences:
    def test_dismiss_adds_to_hidden(self):
        app = _make_app()
        app._categories["in_theaters"] = [_make_item("tmdb-42", "Hide Me")]

        app._handle_dismiss({"id": "tmdb-42"})

        assert "tmdb-42" in app._preferences["hidden"]

    def test_like_adds_to_liked(self):
        app = _make_app()
        app._categories["plex_movies"] = [_make_item("plex-7", "Love It")]

        app._handle_like({"id": "plex-7"})

        assert "plex-7" in app._preferences["liked"]

    def test_undo_dismiss_removes_from_hidden(self):
        app = _make_app()
        app._preferences["hidden"] = ["tmdb-42"]
        app._preferences["hidden_at"] = {"tmdb-42": "2026-01-01T00:00:00"}

        app._handle_undo_dismiss({"id": "tmdb-42"})

        assert "tmdb-42" not in app._preferences["hidden"]
        assert "tmdb-42" not in app._preferences["hidden_at"]

    def test_preferences_persist_to_file_round_trip(self):
        td = tempfile.mkdtemp(prefix="mda_roundtrip_")
        app = _make_app(tmpdir=td)

        app._handle_dismiss({"id": "tmdb-99"})
        app._handle_like({"id": "plex-55"})

        # Create a second app instance pointing at the same dir
        app2 = _make_app(tmpdir=td)

        assert "tmdb-99" in app2._preferences["hidden"]
        assert "plex-55" in app2._preferences["liked"]

    def test_hidden_items_excluded_from_sensor(self):
        app = _make_app()
        app._categories["in_theaters"] = [
            _make_item("tmdb-1", "Visible Movie"),
            _make_item("tmdb-2", "Hidden Movie"),
        ]
        app._preferences["hidden"] = ["tmdb-2"]

        app._publish_sensor()

        attrs = app.set_state.call_args[1]["attributes"]
        ids = [item["id"] for item in attrs["categories"]["in_theaters"]]
        assert "tmdb-1" in ids
        assert "tmdb-2" not in ids

    def test_liked_items_boosted_to_top(self):
        app = _make_app()
        app._categories["in_theaters"] = [
            _make_item("tmdb-1", "Normal", tmdb_popularity=100.0),
            _make_item("tmdb-2", "Liked", tmdb_popularity=5.0),
        ]
        app._preferences["liked"] = ["tmdb-2"]

        app._publish_sensor()

        attrs = app.set_state.call_args[1]["attributes"]
        ids = [item["id"] for item in attrs["categories"]["in_theaters"]]
        assert ids[0] == "tmdb-2"  # liked item first despite lower popularity

    def test_dismiss_missing_id_logs_warning(self):
        app = _make_app()
        app._handle_dismiss({})
        warn_calls = [c for c in app.log.call_args_list if c[1].get("level") == "WARNING"]
        assert len(warn_calls) > 0

    def test_like_missing_id_logs_warning(self):
        app = _make_app()
        app._handle_like({})
        warn_calls = [c for c in app.log.call_args_list if c[1].get("level") == "WARNING"]
        assert len(warn_calls) > 0

    def test_undo_dismiss_missing_id_logs_warning(self):
        app = _make_app()
        app._handle_undo_dismiss({})
        warn_calls = [c for c in app.log.call_args_list if c[1].get("level") == "WARNING"]
        assert len(warn_calls) > 0


# ---------------------------------------------------------------------------
# Tests: Partial failure retention
# ---------------------------------------------------------------------------

class TestPartialFailure:
    def test_tautulli_failure_retains_plex_items(self):
        app = _make_app()
        original_movies = [_make_item("plex-1", "Original Plex Movie")]
        original_shows = [_make_item("plex-show-1", "Original Plex Show", media_type="tv")]
        app._categories["plex_movies"] = list(original_movies)
        app._categories["plex_shows"] = list(original_shows)

        # Make the fetcher raise
        app._tautulli.fetch_recently_added = AsyncMock(
            side_effect=RuntimeError("Tautulli down")
        )

        _run(app._refresh_tautulli())

        # Items retained
        assert len(app._categories["plex_movies"]) == 1
        assert app._categories["plex_movies"][0].id == "plex-1"
        assert len(app._categories["plex_shows"]) == 1
        assert app._categories["plex_shows"][0].id == "plex-show-1"

    def test_tmdb_failure_retains_categories(self):
        app = _make_app()
        app._categories["in_theaters"] = [_make_item("tmdb-1", "In Theaters")]
        app._categories["coming_soon"] = [_make_item("tmdb-2", "Coming Soon")]

        app._tmdb.fetch_in_theaters = AsyncMock(
            side_effect=RuntimeError("TMDb down")
        )

        _run(app._refresh_tmdb())

        assert len(app._categories["in_theaters"]) == 1
        assert len(app._categories["coming_soon"]) == 1

    def test_fetch_status_updated_on_tautulli_error(self):
        app = _make_app()
        app._tautulli.fetch_recently_added = AsyncMock(
            side_effect=RuntimeError("Network error")
        )

        _run(app._refresh_tautulli())

        assert app._fetch_status["tautulli"] == "error"

    def test_fetch_status_updated_on_tmdb_error(self):
        app = _make_app()
        app._tmdb.fetch_in_theaters = AsyncMock(
            side_effect=RuntimeError("TMDb gone")
        )

        _run(app._refresh_tmdb())

        assert app._fetch_status["tmdb"] == "error"

    def test_fetch_status_ok_on_success(self):
        app = _make_app()
        app._tautulli.fetch_recently_added = AsyncMock(
            return_value=FetchResult(items=[_make_item("plex-1")], status="ok")
        )
        app._tautulli.download_posters = AsyncMock(return_value=0)

        _run(app._refresh_tautulli())

        assert app._fetch_status["tautulli"] == "ok"

    def test_tautulli_fetch_result_error_status_triggers_retention(self):
        """FetchResult with status='error' also triggers retention."""
        app = _make_app()
        original_movies = [_make_item("plex-1")]
        original_shows = [_make_item("plex-show-1", media_type="tv")]
        app._categories["plex_movies"] = list(original_movies)
        app._categories["plex_shows"] = list(original_shows)

        app._tautulli.fetch_recently_added = AsyncMock(
            return_value=FetchResult(status="error", error_message="API error")
        )

        _run(app._refresh_tautulli())

        assert app._categories["plex_movies"] == original_movies
        assert app._categories["plex_shows"] == original_shows
        assert app._fetch_status["tautulli"] == "error"


# ---------------------------------------------------------------------------
# Tests: Stale TTL
# ---------------------------------------------------------------------------

class TestStaleTTL:
    def test_old_items_evicted(self):
        app = _make_app(extra_args={"stale_ttl_days": 7})
        items = [
            _make_item("tmdb-1", added_at=_days_ago_iso(10)),
            _make_item("tmdb-2", added_at=_days_ago_iso(3)),
        ]

        result = app._apply_stale_ttl(items)

        ids = [i.id for i in result]
        assert "tmdb-1" not in ids
        assert "tmdb-2" in ids

    def test_fresh_items_retained(self):
        app = _make_app(extra_args={"stale_ttl_days": 7})
        items = [
            _make_item("tmdb-1", added_at=_days_ago_iso(1)),
            _make_item("tmdb-2", release_date=_days_ago_iso(2)[:10]),
        ]

        result = app._apply_stale_ttl(items)

        assert len(result) == 2

    def test_no_date_items_retained(self):
        """Items with no added_at or release_date are not evicted."""
        app = _make_app(extra_args={"stale_ttl_days": 7})
        items = [_make_item("tmdb-1")]  # no dates

        result = app._apply_stale_ttl(items)

        assert len(result) == 1

    def test_stale_ttl_zero_disables_eviction(self):
        app = _make_app(extra_args={"stale_ttl_days": 0})
        items = [_make_item("tmdb-1", added_at=_days_ago_iso(999))]

        result = app._apply_stale_ttl(items)

        assert len(result) == 1

    def test_item_without_added_at_is_kept(self):
        """Items without added_at (e.g. TMDb items with only release_date) are not evicted."""
        app = _make_app(extra_args={"stale_ttl_days": 5})
        old_date = (datetime.date.today() - datetime.timedelta(days=10)).isoformat()
        items = [_make_item("tmdb-1", release_date=old_date)]

        result = app._apply_stale_ttl(items)

        assert len(result) == 1


# ---------------------------------------------------------------------------
# Tests: Poster cleanup
# ---------------------------------------------------------------------------

class TestPosterCleanup:
    def test_removes_stale_posters(self):
        td = tempfile.mkdtemp(prefix="mda_posters_")
        app = _make_app(tmpdir=td)

        poster_dir = app._poster_dir
        # Create active and stale poster files
        Path(poster_dir, "tmdb-1.jpg").write_bytes(b"active")
        Path(poster_dir, "tmdb-stale.jpg").write_bytes(b"stale")

        app._categories["in_theaters"] = [
            _make_item("tmdb-1", local_poster="tmdb-1.jpg")
        ]
        app._categories["plex_movies"] = []
        app._categories["plex_shows"] = []
        app._categories["coming_soon"] = []

        app._cleanup_stale_posters()

        assert os.path.exists(os.path.join(poster_dir, "tmdb-1.jpg"))
        assert not os.path.exists(os.path.join(poster_dir, "tmdb-stale.jpg"))

    def test_shell_command_called_after_cleanup(self):
        td = tempfile.mkdtemp(prefix="mda_shell_")
        app = _make_app(tmpdir=td)

        app._categories["in_theaters"] = []
        app._categories["plex_movies"] = []
        app._categories["plex_shows"] = []
        app._categories["coming_soon"] = []

        app.call_service.reset_mock()
        app._cleanup_stale_posters()

        app.call_service.assert_called_with(
            f"shell_command/{app._poster_sync_shell_command}"
        )

    def test_cleanup_does_not_delete_active_posters(self):
        td = tempfile.mkdtemp(prefix="mda_active_")
        app = _make_app(tmpdir=td)

        poster_dir = app._poster_dir
        Path(poster_dir, "plex-10.jpg").write_bytes(b"active")
        Path(poster_dir, "tmdb-20.jpg").write_bytes(b"active")

        app._categories["plex_movies"] = [_make_item("plex-10", local_poster="plex-10.jpg")]
        app._categories["plex_shows"] = []
        app._categories["in_theaters"] = [_make_item("tmdb-20", local_poster="tmdb-20.jpg")]
        app._categories["coming_soon"] = []

        app._cleanup_stale_posters()

        assert os.path.exists(os.path.join(poster_dir, "plex-10.jpg"))
        assert os.path.exists(os.path.join(poster_dir, "tmdb-20.jpg"))


# ---------------------------------------------------------------------------
# Tests: Startup
# ---------------------------------------------------------------------------

class TestStartup:
    def test_startup_provisions_relay(self):
        app = _make_app()
        mock_prov = MagicMock()
        mock_prov.ensure_script = AsyncMock(return_value=True)

        with patch("providers.ha_provisioner.HAProvisioner", return_value=mock_prov):
            _run(app._async_startup())

        mock_prov.ensure_script.assert_called_once()
        script_id = mock_prov.ensure_script.call_args[0][0]
        assert script_id == "media_dashboard_relay"

    def test_startup_relay_script_fires_correct_event(self):
        app = _make_app()
        mock_prov = MagicMock()
        mock_prov.ensure_script = AsyncMock(return_value=False)

        with patch("providers.ha_provisioner.HAProvisioner", return_value=mock_prov):
            _run(app._async_startup())

        script_config = mock_prov.ensure_script.call_args[0][1]
        assert script_config["sequence"][0]["event"] == COMMAND_EVENT

    def test_startup_schedules_refresh_timers(self):
        app = _make_app()
        mock_prov = MagicMock()
        mock_prov.ensure_script = AsyncMock(return_value=False)

        with patch("providers.ha_provisioner.HAProvisioner", return_value=mock_prov):
            _run(app._async_startup())

        # run_every called 3 times (tautulli, tmdb, showtimes)
        assert app.run_every.call_count == 3

    def test_startup_registers_event_listener(self):
        app = _make_app()
        mock_prov = MagicMock()
        mock_prov.ensure_script = AsyncMock(return_value=False)

        with patch("providers.ha_provisioner.HAProvisioner", return_value=mock_prov):
            _run(app._async_startup())

        app.listen_event.assert_called_once()
        event_name = app.listen_event.call_args[0][1]
        assert event_name == COMMAND_EVENT

    def test_startup_skips_provisioning_without_ha_url(self):
        app = _make_app(extra_args={"ha_url": None})
        mock_prov = MagicMock()
        mock_prov.ensure_script = AsyncMock(return_value=False)

        with patch("providers.ha_provisioner.HAProvisioner", return_value=mock_prov):
            _run(app._async_startup())

        app.log.assert_any_call(
            "ha_url / ha_token_env not configured — skipping provisioning",
            level="WARNING",
        )
        mock_prov.ensure_script.assert_not_called()


# ---------------------------------------------------------------------------
# Tests: Detail sensor
# ---------------------------------------------------------------------------

class TestDetailSensor:
    def test_publish_detail_sets_correct_entity(self):
        app = _make_app()
        item = _make_item("tmdb-1", "Detail Movie", summary="Great film")
        showtimes = {"entries": [{"cinema_name": "AMC", "times": ["7pm"]}]}

        app._publish_detail(item, showtimes)

        app.set_state.assert_called_once()
        entity_id = app.set_state.call_args[0][0]
        assert entity_id == SENSOR_DETAIL

    def test_publish_detail_includes_summary(self):
        app = _make_app()
        item = _make_item("tmdb-1", summary="Fantastic film")
        showtimes = {}

        app._publish_detail(item, showtimes)

        attrs = app.set_state.call_args[1]["attributes"]
        assert attrs.get("summary") == "Fantastic film"

    def test_publish_detail_includes_showtimes(self):
        app = _make_app()
        item = _make_item("tmdb-1")
        showtimes = {"entries": [{"cinema_name": "AMC", "times": ["1pm", "4pm"]}]}

        app._publish_detail(item, showtimes)

        attrs = app.set_state.call_args[1]["attributes"]
        assert attrs["showtimes"] == showtimes


# ---------------------------------------------------------------------------
# Tests: Showtime cache
# ---------------------------------------------------------------------------

class TestShowtimeCache:
    def test_write_and_read_cache(self):
        td = tempfile.mkdtemp(prefix="mda_st_")
        app = _make_app(tmpdir=td)

        cache = ShowtimeCache(
            date=datetime.date.today().isoformat(),
            films={
                "thunderbolts": [
                    ShowtimeEntry(cinema_name="AMC Tyngsboro", times=["1:00", "4:30"])
                ]
            },
        )

        app._write_showtime_cache(cache)
        loaded = app._read_showtime_cache()

        assert loaded is not None
        assert loaded.date == cache.date
        assert "thunderbolts" in loaded.films

    def test_get_showtimes_for_item_matches_by_title(self):
        td = tempfile.mkdtemp(prefix="mda_show_")
        app = _make_app(tmpdir=td)

        cache = ShowtimeCache(
            date=_today_iso(),
            films={"thunderbolts": [_entry(0, cinema="AMC Tyngsboro")]},
        )
        app._write_showtime_cache(cache)

        item = _make_item("tmdb-1", title="Thunderbolts")
        result = app._get_showtimes_for_item(item)

        assert len(result["entries"]) == 1
        assert result["entries"][0]["cinema_name"] == "AMC Tyngsboro"
        assert "stale" not in result

    def test_get_showtimes_returns_empty_when_no_cache(self):
        td = tempfile.mkdtemp(prefix="mda_noshow_")
        app = _make_app(tmpdir=td)

        item = _make_item("tmdb-1", title="No Showtimes")
        result = app._get_showtimes_for_item(item)

        assert result["entries"] == []

    def test_get_showtimes_omits_cache_older_than_yesterday(self):
        """A cache two calendar days old is not shown, whatever it contains."""
        td = tempfile.mkdtemp(prefix="mda_stale_")
        app = _make_app(tmpdir=td)

        cache = ShowtimeCache(
            date=_date_iso(-2),
            films={"oldfilm": [_entry(0, cinema="AMC", times=["noon"])]},
        )
        app._write_showtime_cache(cache)

        item = _make_item("tmdb-1", title="Oldfilm")
        result = app._get_showtimes_for_item(item)

        assert result["entries"] == []
        assert result["note"] == f"Showtimes not available (last fetched {_date_iso(-2)})"

    # ----- Daily-cache guard (SerpApi quota protection) -----

    def test_refresh_showtimes_skips_when_today_cached(self):
        """A same-day on-disk cache skips the SerpApi fetch (restart-proof)."""
        td = tempfile.mkdtemp(prefix="mda_guard_")
        app = _make_app(tmpdir=td)
        app._write_showtime_cache(
            ShowtimeCache(date=datetime.date.today().isoformat(), films={})
        )
        app._serpapi.fetch_showtimes.reset_mock()

        _run(app._refresh_showtimes())

        app._serpapi.fetch_showtimes.assert_not_called()

    def test_refresh_showtimes_fetches_when_cache_stale(self):
        """A previous-day cache triggers a real fetch (one per calendar day)."""
        td = tempfile.mkdtemp(prefix="mda_guard_stale_")
        app = _make_app(tmpdir=td)
        yesterday = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
        app._write_showtime_cache(ShowtimeCache(date=yesterday, films={}))
        app._serpapi.fetch_showtimes.reset_mock()

        _run(app._refresh_showtimes())

        app._serpapi.fetch_showtimes.assert_called_once()

    def test_refresh_showtimes_fetches_when_no_cache(self):
        """No cache on disk → fetch."""
        td = tempfile.mkdtemp(prefix="mda_guard_nocache_")
        app = _make_app(tmpdir=td)
        app._serpapi.fetch_showtimes.reset_mock()

        _run(app._refresh_showtimes())

        app._serpapi.fetch_showtimes.assert_called_once()

    def test_refresh_showtimes_force_bypasses_guard(self):
        """force=True fetches even when today's cache exists (manual refresh)."""
        td = tempfile.mkdtemp(prefix="mda_guard_force_")
        app = _make_app(tmpdir=td)
        app._write_showtime_cache(
            ShowtimeCache(date=datetime.date.today().isoformat(), films={})
        )
        app._serpapi.fetch_showtimes.reset_mock()

        _run(app._refresh_showtimes(force=True))

        app._serpapi.fetch_showtimes.assert_called_once()


# ---------------------------------------------------------------------------
# Tests: Hidden eligible
# ---------------------------------------------------------------------------

class TestHiddenEligible:
    def test_hidden_eligible_appears_in_sensor_attributes(self):
        """hidden_eligible key is always present in sensor attributes, even when empty."""
        app = _make_app()
        app._categories["in_theaters"] = [_make_item("tmdb-1", "Visible Movie")]
        # No hidden preferences

        app._publish_sensor()

        attrs = app.set_state.call_args[1]["attributes"]
        assert "hidden_eligible" in attrs
        assert isinstance(attrs["hidden_eligible"], dict)

    def test_hidden_eligible_contains_dismissed_items(self):
        """Items in preferences hidden list appear in hidden_eligible, NOT in main categories."""
        app = _make_app()
        app._categories["in_theaters"] = [
            _make_item("tmdb-1", "Visible Movie"),
            _make_item("tmdb-2", "Hidden Movie"),
        ]
        app._preferences["hidden"] = ["tmdb-2"]

        app._publish_sensor()

        attrs = app.set_state.call_args[1]["attributes"]
        # tmdb-2 should not appear in main category
        main_ids = [item["id"] for item in attrs["categories"]["in_theaters"]]
        assert "tmdb-2" not in main_ids
        # tmdb-2 should appear in hidden_eligible
        assert "in_theaters" in attrs["hidden_eligible"]
        hidden_ids = [item["id"] for item in attrs["hidden_eligible"]["in_theaters"]]
        assert "tmdb-2" in hidden_ids

    def test_hidden_eligible_respects_stale_ttl(self):
        """Stale hidden items (older than stale_ttl_days) are NOT in hidden_eligible."""
        app = _make_app(extra_args={"stale_ttl_days": 7})
        # Item with added_at older than TTL
        stale_item = _make_item("plex-old", "Old Plex Movie", added_at=_days_ago_iso(10))
        app._categories["plex_movies"] = [stale_item]
        app._preferences["hidden"] = ["plex-old"]

        app._publish_sensor()

        attrs = app.set_state.call_args[1]["attributes"]
        # The stale item doesn't make it past _apply_stale_ttl, so it should
        # not appear in hidden_eligible
        in_plex_hidden = attrs["hidden_eligible"].get("plex_movies", [])
        hidden_ids = [item["id"] for item in in_plex_hidden]
        assert "plex-old" not in hidden_ids

    def test_hidden_eligible_capped_at_max(self):
        """No more than max_items_per_category hidden items per category."""
        app = _make_app(extra_args={"max_items_per_category": 3})
        # Create 5 hidden items
        items = [_make_item(f"tmdb-{i}", f"Movie {i}") for i in range(5)]
        app._categories["in_theaters"] = items
        app._preferences["hidden"] = [f"tmdb-{i}" for i in range(5)]

        app._publish_sensor()

        attrs = app.set_state.call_args[1]["attributes"]
        hidden_in_theaters = attrs["hidden_eligible"].get("in_theaters", [])
        assert len(hidden_in_theaters) <= 3

    def test_hidden_eligible_items_have_hidden_flag(self):
        """Each item in hidden_eligible has hidden: True."""
        app = _make_app()
        app._categories["in_theaters"] = [
            _make_item("tmdb-1", "Visible"),
            _make_item("tmdb-2", "Hidden"),
        ]
        app._preferences["hidden"] = ["tmdb-2"]

        app._publish_sensor()

        attrs = app.set_state.call_args[1]["attributes"]
        hidden_items = attrs["hidden_eligible"].get("in_theaters", [])
        assert len(hidden_items) == 1
        assert hidden_items[0]["hidden"] is True

    def test_hidden_eligible_items_have_poster_url(self):
        """Hidden items with local_poster get a /local/.../poster.jpg URL."""
        app = _make_app()
        item = _make_item("tmdb-5", "Poster Movie", local_poster="tmdb-5.jpg")
        app._categories["in_theaters"] = [item]
        app._preferences["hidden"] = ["tmdb-5"]

        app._publish_sensor()

        attrs = app.set_state.call_args[1]["attributes"]
        hidden_items = attrs["hidden_eligible"].get("in_theaters", [])
        assert len(hidden_items) == 1
        poster_url = hidden_items[0].get("poster", "")
        assert poster_url.startswith("/local/")
        assert "tmdb-5.jpg" in poster_url

    def test_hidden_eligible_empty_when_no_hidden_prefs(self):
        """No hidden preferences results in an empty hidden_eligible dict."""
        app = _make_app()
        app._categories["in_theaters"] = [_make_item("tmdb-1", "Some Movie")]
        # Explicitly clear hidden preferences
        app._preferences["hidden"] = []

        app._publish_sensor()

        attrs = app.set_state.call_args[1]["attributes"]
        assert attrs["hidden_eligible"] == {}

    def test_hidden_eligible_category_absent_when_no_hidden_items_in_cat(self):
        """Categories without hidden items don't appear as keys in hidden_eligible."""
        app = _make_app()
        app._categories["in_theaters"] = [_make_item("tmdb-1", "Visible")]
        app._categories["plex_movies"] = [_make_item("plex-1", "Plex Hidden")]
        app._categories["plex_shows"] = []
        app._categories["coming_soon"] = [_make_item("tmdb-cs", "Coming Soon Visible")]
        # Only hide one plex item
        app._preferences["hidden"] = ["plex-1"]

        app._publish_sensor()

        attrs = app.set_state.call_args[1]["attributes"]
        hidden_eligible = attrs["hidden_eligible"]
        # plex_movies should appear because it has a hidden item
        assert "plex_movies" in hidden_eligible
        # in_theaters, plex_shows, and coming_soon should NOT appear (no hidden items there)
        assert "in_theaters" not in hidden_eligible
        assert "plex_shows" not in hidden_eligible
        assert "coming_soon" not in hidden_eligible

    def test_undo_dismiss_moves_item_from_hidden_to_visible(self):
        """Full lifecycle: item starts hidden, undo_dismiss makes it visible and removes from hidden_eligible."""
        app = _make_app()
        item = _make_item("tmdb-10", "Restored Movie")
        app._categories["in_theaters"] = [item]
        app._preferences["hidden"] = ["tmdb-10"]
        app._preferences["hidden_at"] = {"tmdb-10": _now_iso()}

        # Confirm item is in hidden_eligible before undo
        app._publish_sensor()
        app.set_state.reset_mock()

        attrs_before = app.set_state.call_args  # None after reset — call again
        app._publish_sensor()
        attrs_before = app.set_state.call_args[1]["attributes"]
        assert "tmdb-10" in [i["id"] for i in attrs_before["hidden_eligible"].get("in_theaters", [])]
        assert "tmdb-10" not in [i["id"] for i in attrs_before["categories"].get("in_theaters", [])]

        # Undo the dismiss
        app._handle_undo_dismiss({"id": "tmdb-10"})

        # Verify final sensor state
        attrs_after = app.set_state.call_args[1]["attributes"]
        # Item should now be visible in main category
        main_ids = [i["id"] for i in attrs_after["categories"].get("in_theaters", [])]
        assert "tmdb-10" in main_ids
        # Item should no longer be in hidden_eligible
        hidden_ids = [i["id"] for i in attrs_after["hidden_eligible"].get("in_theaters", [])]
        assert "tmdb-10" not in hidden_ids


# ---------------------------------------------------------------------------
# Tests: Detail enrichment fields (new in this iteration)
# ---------------------------------------------------------------------------

class TestDetailEnrichmentFields:
    def test_new_fields_in_detail_sensor(self):
        """director, certification, revenue, and tagline appear in the detail sensor attributes."""
        app = _make_app()
        item = MediaItem(
            id="tmdb-999",
            title="Inside Out 3",
            tmdb_id=999,
            summary="A fantastic film",
            director="Pete Docter",
            certification="PG",
            rating="PG",
            revenue=1_500_000_000,
            tagline="Joy meets a new emotion.",
            imdb_rating=8.1,
            rt_critics=95,
            rt_audience=92,
            metacritic=88,
            local_poster="tmdb-999.jpg",
        )
        showtimes = {"entries": []}

        app._publish_detail(item, showtimes)

        attrs = app.set_state.call_args[1]["attributes"]
        assert attrs.get("director") == "Pete Docter"
        assert attrs.get("certification") == "PG"
        assert attrs.get("revenue") == 1_500_000_000
        assert attrs.get("tagline") == "Joy meets a new emotion."

    def test_mdblist_ratings_appear_in_detail_sensor(self):
        """imdb_rating, rt_critics, and rt_audience appear in the detail sensor."""
        app = _make_app()
        item = MediaItem(
            id="tmdb-100",
            title="Some Film",
            tmdb_id=100,
            summary="A film with ratings.",
            imdb_rating=7.6,
            rt_critics=80,
            rt_audience=75,
            metacritic=72,
        )
        showtimes = {}

        app._publish_detail(item, showtimes)

        attrs = app.set_state.call_args[1]["attributes"]
        assert attrs.get("imdb_rating") == 7.6
        assert attrs.get("rt_critics") == 80
        assert attrs.get("rt_audience") == 75
        assert attrs.get("metacritic") == 72

    def test_mdblist_ratings_appear_in_category_sensor(self):
        """imdb_rating, rt_critics, and rt_audience appear in the main sensor category items."""
        app = _make_app()
        app._categories["in_theaters"] = [
            MediaItem(
                id="tmdb-200",
                title="Rated Movie",
                tmdb_id=200,
                imdb_rating=8.3,
                rt_critics=91,
                rt_audience=88,
                local_poster="tmdb-200.jpg",
            )
        ]
        app._fetch_status = {"tautulli": "ok", "tmdb": "ok", "serpapi": "ok"}

        app._publish_sensor()

        attrs = app.set_state.call_args[1]["attributes"]
        items = attrs["categories"]["in_theaters"]
        assert len(items) == 1
        item_dict = items[0]
        assert item_dict.get("imdb_rating") == 8.3
        assert item_dict.get("rt_critics") == 91
        assert item_dict.get("rt_audience") == 88

    def test_new_fields_absent_when_defaults(self):
        """Fields with default values (0, empty string) are NOT included in the sensor dict."""
        app = _make_app()
        item = MediaItem(
            id="tmdb-300",
            title="No Ratings Movie",
            tmdb_id=300,
            summary="No external ratings yet.",
            # All new fields left at default: 0.0, 0, "", ""
        )
        showtimes = {}

        app._publish_detail(item, showtimes)

        attrs = app.set_state.call_args[1]["attributes"]
        # These fields should be absent because they are 0 / empty
        assert "imdb_rating" not in attrs
        assert "rt_critics" not in attrs
        assert "rt_audience" not in attrs
        assert "metacritic" not in attrs
        assert "director" not in attrs
        assert "revenue" not in attrs
        assert "tagline" not in attrs
        assert "certification" not in attrs

    def test_certification_and_rating_both_set(self):
        """When certification is set, both certification and rating reflect it."""
        app = _make_app()
        item = MediaItem(
            id="tmdb-400",
            title="Certified Movie",
            tmdb_id=400,
            certification="R",
            rating="R",
        )
        showtimes = {}

        app._publish_detail(item, showtimes)

        attrs = app.set_state.call_args[1]["attributes"]
        assert attrs.get("certification") == "R"
        assert attrs.get("rating") == "R"


# ---------------------------------------------------------------------------
# Tests: Plex category split (movies vs shows)
# ---------------------------------------------------------------------------

class TestPlexCategorySplit:
    def test_tautulli_refresh_splits_by_media_type(self):
        """_refresh_tautulli splits items into plex_movies and plex_shows."""
        app = _make_app()
        movie = _make_item("plex-m1", "Plex Movie", media_type="movie")
        show = _make_item("plex-s1", "Plex Show", media_type="tv")

        app._tautulli.fetch_recently_added = AsyncMock(
            return_value=FetchResult(items=[movie, show], status="ok")
        )
        app._tautulli.download_posters = AsyncMock(return_value=0)

        _run(app._refresh_tautulli())

        assert len(app._categories["plex_movies"]) == 1
        assert app._categories["plex_movies"][0].id == "plex-m1"
        assert len(app._categories["plex_shows"]) == 1
        assert app._categories["plex_shows"][0].id == "plex-s1"

    def test_plex_movies_and_shows_both_appear_in_sensor(self):
        """Both plex_movies and plex_shows appear in published sensor categories."""
        app = _make_app()
        app._categories["plex_movies"] = [_make_item("plex-m1", "Plex Movie")]
        app._categories["plex_shows"] = [_make_item("plex-s1", "Plex Show", media_type="tv")]
        app._fetch_status = {"tautulli": "ok", "tmdb": "ok", "serpapi": "ok"}

        app._publish_sensor()

        attrs = app.set_state.call_args[1]["attributes"]
        assert "plex_movies" in attrs["categories"]
        assert "plex_shows" in attrs["categories"]
        assert len(attrs["categories"]["plex_movies"]) == 1
        assert len(attrs["categories"]["plex_shows"]) == 1
        assert attrs["categories"]["plex_movies"][0]["id"] == "plex-m1"
        assert attrs["categories"]["plex_shows"][0]["id"] == "plex-s1"

    def test_tautulli_failure_retains_both_plex_categories(self):
        """On Tautulli failure, both plex_movies and plex_shows are retained."""
        app = _make_app()
        original_movies = [_make_item("plex-m1", "Plex Movie")]
        original_shows = [_make_item("plex-s1", "Plex Show", media_type="tv")]
        app._categories["plex_movies"] = list(original_movies)
        app._categories["plex_shows"] = list(original_shows)

        app._tautulli.fetch_recently_added = AsyncMock(
            side_effect=RuntimeError("Tautulli connection refused")
        )

        _run(app._refresh_tautulli())

        assert app._categories["plex_movies"] == original_movies
        assert app._categories["plex_shows"] == original_shows
        assert app._fetch_status["tautulli"] == "error"

    def test_all_movies_no_shows(self):
        """When all Tautulli items are movies, plex_shows is empty."""
        app = _make_app()
        movies = [
            _make_item("plex-m1", "Movie One", media_type="movie"),
            _make_item("plex-m2", "Movie Two", media_type="movie"),
        ]
        app._tautulli.fetch_recently_added = AsyncMock(
            return_value=FetchResult(items=movies, status="ok")
        )
        app._tautulli.download_posters = AsyncMock(return_value=0)

        _run(app._refresh_tautulli())

        assert len(app._categories["plex_movies"]) == 2
        assert len(app._categories["plex_shows"]) == 0

    def test_all_shows_no_movies(self):
        """When all Tautulli items are TV shows, plex_movies is empty."""
        app = _make_app()
        shows = [
            _make_item("plex-s1", "Show One", media_type="tv"),
            _make_item("plex-s2", "Show Two", media_type="tv"),
        ]
        app._tautulli.fetch_recently_added = AsyncMock(
            return_value=FetchResult(items=shows, status="ok")
        )
        app._tautulli.download_posters = AsyncMock(return_value=0)

        _run(app._refresh_tautulli())

        assert len(app._categories["plex_movies"]) == 0
        assert len(app._categories["plex_shows"]) == 2


# ---------------------------------------------------------------------------
# Tests: showtime title matching
# ---------------------------------------------------------------------------

class TestShowtimeTitleMatching:
    def test_identical_titles_match(self):
        assert _showtime_title_matches("Thunderbolts*", "thunderbolts*")

    def test_case_and_punctuation_ignored(self):
        assert _showtime_title_matches("Wicked: For Good", "wicked for good")

    def test_ampersand_expanded_to_and(self):
        assert _showtime_title_matches("Tom & Jerry", "tom and jerry")

    def test_cinema_qualifier_suffix_matches(self):
        """Cinemas append re-release qualifiers to the title."""
        assert _showtime_title_matches(
            "Ghost in the Shell", "ghost in the shell 30th anniversary 4k"
        )

    def test_hyphen_and_space_variants_are_equal(self):
        """TMDb and Google disagree about hyphens; that must not split a title."""
        assert _showtime_title_matches("Spider-Man", "spider man")
        assert _showtime_title_matches("Spider Man", "spider-man")

    def test_no_space_variant_is_equal(self):
        assert _showtime_title_matches("Spider-Man", "spiderman")
        assert _showtime_title_matches("Spiderman", "spider man")

    def test_hyphenated_title_still_prefix_matches_a_qualifier(self):
        assert _showtime_title_matches("Spider-Man", "spider man brand new day")

    def test_substring_alone_does_not_match(self):
        """The old substring rule let 'Hope' match anything containing it."""
        assert not _showtime_title_matches("Hope", "hopeless")
        assert not _showtime_title_matches("Hope", "the hope diamond")

    def test_foreign_language_titles_do_not_match(self):
        """A locale regression must not silently cross-match."""
        assert not _showtime_title_matches("Resident Evil", "absoliutus blogis")
        assert not _showtime_title_matches("Hope", "vilties uostas")
        assert not _showtime_title_matches("Avengers: Endgame", "keršytojai. pabaiga")

    def test_prefix_rule_is_one_directional(self):
        """A shorter cache title is not a match for a longer TMDb title."""
        assert not _showtime_title_matches(
            "Ghost in the Shell 30th Anniversary", "ghost in the shell"
        )

    def test_empty_titles_never_match(self):
        assert not _showtime_title_matches("", "")
        assert not _showtime_title_matches("Thunderbolts", "")
        assert not _showtime_title_matches("", "thunderbolts")


# ---------------------------------------------------------------------------
# Tests: calendar-day showtime freshness
# ---------------------------------------------------------------------------

class TestShowtimeFreshness:
    def test_cache_fetched_today_is_fresh_at_2359_local(self):
        """23:59 local is the same calendar day, even though UTC has rolled over."""
        td = tempfile.mkdtemp(prefix="mda_fresh_2359_")
        app = _make_app(tmpdir=td)
        # A date that is deliberately NOT the real "today", so the test fails
        # outright if the frozen clock is not in effect.
        app._write_showtime_cache(
            ShowtimeCache(
                date="2027-03-14",
                films={
                    "thunderbolts": [
                        ShowtimeEntry(
                            cinema_name="AMC Methuen 20",
                            times=["7:00pm"],
                            day="2027-03-14",
                            date="2027-03-14",
                        )
                    ]
                },
            )
        )
        item = _make_item("tmdb-1", title="Thunderbolts")

        eastern = datetime.timezone(datetime.timedelta(hours=-4))
        # 23:59 EDT on the 14th == 03:59 UTC on the 15th
        with _freeze(datetime.datetime(2027, 3, 14, 23, 59, tzinfo=eastern)):
            result = app._get_showtimes_for_item(item)

        assert len(result["entries"]) == 1
        assert "stale" not in result
        assert "note" not in result

    def test_yesterdays_cache_is_usable_with_note(self):
        td = tempfile.mkdtemp(prefix="mda_fresh_yday_")
        app = _make_app(tmpdir=td)
        yesterday = _date_iso(-1)
        app._write_showtime_cache(
            ShowtimeCache(date=yesterday, films={"thunderbolts": [_entry(0)]})
        )

        result = app._get_showtimes_for_item(_make_item("tmdb-1", title="Thunderbolts"))

        assert len(result["entries"]) == 1
        assert result["stale"] is True
        assert result["note"] == f"Showtimes were fetched yesterday ({yesterday})"

    def test_entries_dated_before_today_are_dropped(self):
        """Yesterday's fetch carries yesterday's screenings — they are past."""
        td = tempfile.mkdtemp(prefix="mda_fresh_past_")
        app = _make_app(tmpdir=td)
        app._write_showtime_cache(
            ShowtimeCache(
                date=_date_iso(-1),
                films={"thunderbolts": [_entry(-1), _entry(0), _entry(1)]},
            )
        )

        result = app._get_showtimes_for_item(_make_item("tmdb-1", title="Thunderbolts"))

        dates = [e["date"] for e in result["entries"]]
        assert dates == [_date_iso(0), _date_iso(1)]

    def test_yesterdays_cache_with_only_past_entries_is_unusable(self):
        td = tempfile.mkdtemp(prefix="mda_fresh_allpast_")
        app = _make_app(tmpdir=td)
        yesterday = _date_iso(-1)
        app._write_showtime_cache(
            ShowtimeCache(date=yesterday, films={"thunderbolts": [_entry(-1)]})
        )

        result = app._get_showtimes_for_item(_make_item("tmdb-1", title="Thunderbolts"))

        assert result["entries"] == []
        assert result["note"] == f"Showtimes not available (last fetched {yesterday})"

    def test_note_names_configured_theaters_when_film_absent(self):
        td = tempfile.mkdtemp(prefix="mda_fresh_absent_")
        app = _make_app(
            tmpdir=td,
            extra_args={
                "theaters": ["Cinemark Rockingham Park and XD", "AMC Methuen 20"]
            },
        )
        app._write_showtime_cache(
            ShowtimeCache(date=_today_iso(), films={"some other film": [_entry(0)]})
        )

        result = app._get_showtimes_for_item(_make_item("tmdb-1", title="Thunderbolts"))

        assert result["entries"] == []
        assert result["note"] == (
            "Not playing at Cinemark Rockingham Park and XD or AMC Methuen 20 this week"
        )

    def test_no_cache_file_keeps_original_note(self):
        td = tempfile.mkdtemp(prefix="mda_fresh_nocache_")
        app = _make_app(tmpdir=td)

        result = app._get_showtimes_for_item(_make_item("tmdb-1", title="Anything"))

        assert result["entries"] == []
        assert result["note"] == "No showtime data available"

    def test_classify_rejects_unparseable_date(self):
        cache = ShowtimeCache(date="not-a-date", films={"f": [_entry(0)]})
        usable, note, reason = _classify_showtime_cache(cache, datetime.date.today())
        assert usable is False
        assert note == ""
        assert "unparseable" in reason

    def test_classify_rejects_missing_date(self):
        cache = ShowtimeCache(date="", films={"f": [_entry(0)]})
        usable, _note, reason = _classify_showtime_cache(cache, datetime.date.today())
        assert usable is False
        assert reason == "cache has no date"

    def test_classify_rejects_missing_cache(self):
        usable, _note, reason = _classify_showtime_cache(None, datetime.date.today())
        assert usable is False
        assert reason == "no cache on disk"


# ---------------------------------------------------------------------------
# Tests: In Theaters composition
# ---------------------------------------------------------------------------

class TestComposeInTheaters:
    def _app_with_pool(self, pool, cache=None, extra_args=None):
        td = tempfile.mkdtemp(prefix="mda_compose_")
        app = _make_app(tmpdir=td, extra_args=extra_args)
        app._tmdb_in_theaters_pool = pool
        if cache is not None:
            app._write_showtime_cache(cache)
        return app

    def test_only_titles_with_showtimes_are_published(self):
        app = self._app_with_pool(
            [
                _make_item("tmdb-1", "Playing Movie", release_type="in_theaters"),
                _make_item("tmdb-2", "Not Playing Movie", release_type="in_theaters"),
            ],
            ShowtimeCache(date=_today_iso(), films={"playing movie": [_entry(0)]}),
        )

        app._compose_in_theaters(app._read_showtime_cache())

        assert [i.id for i in app._categories["in_theaters"]] == ["tmdb-1"]
        assert app._tmdb_in_theaters_pool[0].has_showtimes is True
        assert app._tmdb_in_theaters_pool[1].has_showtimes is False

    def test_trending_only_rerelease_with_showtimes_is_included(self):
        """A trending-only title playing locally (a re-release) still belongs."""
        app = self._app_with_pool(
            [
                _make_item("tmdb-1", "Now Playing Movie", release_type="in_theaters"),
                _make_item("tmdb-2", "Ghost in the Shell", release_type="trending"),
            ],
            ShowtimeCache(
                date=_today_iso(),
                films={
                    "now playing movie": [_entry(0)],
                    "ghost in the shell 30th anniversary 4k": [_entry(1)],
                },
            ),
        )

        app._compose_in_theaters(app._read_showtime_cache())

        assert sorted(i.id for i in app._categories["in_theaters"]) == [
            "tmdb-1",
            "tmdb-2",
        ]

    def test_trending_only_without_showtimes_is_excluded(self):
        """Trending injected months-old films into the row — no longer."""
        app = self._app_with_pool(
            [
                _make_item("tmdb-1", "Now Playing Movie", release_type="in_theaters"),
                _make_item("tmdb-2", "Toy Story 5", release_type="trending"),
            ],
            ShowtimeCache(date=_today_iso(), films={"now playing movie": [_entry(0)]}),
        )

        app._compose_in_theaters(app._read_showtime_cache())

        assert [i.id for i in app._categories["in_theaters"]] == ["tmdb-1"]

    def test_usable_cache_matching_nothing_falls_back_instead_of_emptying(self):
        """A fresh cache that matches no pool title is a data fault, not an empty week."""
        app = self._app_with_pool(
            [
                _make_item("tmdb-1", "Now Playing Movie", release_type="in_theaters"),
                _make_item("tmdb-2", "Toy Story 5", release_type="trending"),
            ],
            ShowtimeCache(
                date=_today_iso(),
                films={"absoliutus blogis": [_entry(0)], "sukilimas": [_entry(1)]},
            ),
        )

        app._compose_in_theaters(app._read_showtime_cache())

        assert [i.id for i in app._categories["in_theaters"]] == ["tmdb-1"]
        assert all(not i.has_showtimes for i in app._tmdb_in_theaters_pool)

    def test_usable_cache_matching_nothing_logs_a_warning(self):
        app = self._app_with_pool(
            [
                _make_item("tmdb-1", "Now Playing Movie", release_type="in_theaters"),
                _make_item("tmdb-2", "Toy Story 5", release_type="trending"),
            ],
            ShowtimeCache(date=_today_iso(), films={"absoliutus blogis": [_entry(0)]}),
        )
        app.log.reset_mock()  # drop the init-time MDbList warning

        app._compose_in_theaters(app._read_showtime_cache())

        warnings = [
            c[0][0]
            for c in app.log.call_args_list
            if c[0] and c[1].get("level") == "WARNING"
        ]
        assert warnings == [
            f"In Theaters: usable cache ({_today_iso()}) matched none of 2 "
            "TMDb titles — falling back to TMDb now-playing"
        ]

    def test_composes_against_a_passed_cache_when_the_write_fails(self):
        """A failed cache write is logged and swallowed — the row must not suffer."""
        td = tempfile.mkdtemp(prefix="mda_compose_nowrite_")
        app = _make_app(tmpdir=td)
        app._tmdb_in_theaters_pool = [
            _make_item("tmdb-1", "Playing Movie", release_type="in_theaters"),
            _make_item("tmdb-2", "Toy Story 5", release_type="trending"),
        ]
        fetched = ShowtimeCache(date=_today_iso(), films={"playing movie": [_entry(0)]})
        app._serpapi.fetch_showtimes = AsyncMock(return_value=fetched)
        # Simulate the disk write failing the way _write_showtime_cache does:
        # log it and carry on, leaving nothing on disk.
        app._write_showtime_cache = MagicMock()

        _run(app._refresh_showtimes(force=True))

        assert app._read_showtime_cache() is None  # nothing was persisted
        assert [i.id for i in app._categories["in_theaters"]] == ["tmdb-1"]
        assert app._tmdb_in_theaters_pool[0].has_showtimes is True

    def test_fallback_shows_now_playing_only_when_no_cache(self):
        app = self._app_with_pool(
            [
                _make_item("tmdb-1", "Now Playing Movie", release_type="in_theaters"),
                _make_item("tmdb-2", "Toy Story 5", release_type="trending"),
            ]
        )

        app._compose_in_theaters(app._read_showtime_cache())

        assert [i.id for i in app._categories["in_theaters"]] == ["tmdb-1"]
        assert all(not i.has_showtimes for i in app._tmdb_in_theaters_pool)

    def test_fallback_clears_flags_from_an_older_cache(self):
        app = self._app_with_pool(
            [
                _make_item(
                    "tmdb-1",
                    "Now Playing Movie",
                    release_type="in_theaters",
                    has_showtimes=True,
                )
            ],
            ShowtimeCache(date=_date_iso(-3), films={"now playing movie": [_entry(0)]}),
        )

        app._compose_in_theaters(app._read_showtime_cache())

        assert app._tmdb_in_theaters_pool[0].has_showtimes is False
        assert [i.id for i in app._categories["in_theaters"]] == ["tmdb-1"]

    def test_tmdb_refresh_keeps_showtime_flags(self):
        """Regression: the 12h TMDb refresh used to wipe has_showtimes."""
        td = tempfile.mkdtemp(prefix="mda_compose_tmdb_")
        app = _make_app(tmpdir=td)
        app._write_showtime_cache(
            ShowtimeCache(date=_today_iso(), films={"playing movie": [_entry(0)]})
        )
        app._tmdb.fetch_in_theaters = AsyncMock(
            return_value=FetchResult(
                items=[
                    _make_item("tmdb-1", "Playing Movie", release_type="in_theaters"),
                    _make_item("tmdb-2", "Toy Story 5", release_type="trending"),
                ],
                status="ok",
            )
        )

        _run(app._refresh_tmdb())

        row = app._categories["in_theaters"]
        assert [i.id for i in row] == ["tmdb-1"]
        assert row[0].has_showtimes is True

    def test_cached_showtimes_skip_path_composes_the_row(self):
        """The daily-cache skip path must compose the row, not just flag it."""
        td = tempfile.mkdtemp(prefix="mda_compose_skip_")
        app = _make_app(tmpdir=td)
        app._tmdb_in_theaters_pool = [
            _make_item("tmdb-1", "Playing Movie", release_type="in_theaters"),
            _make_item("tmdb-2", "Toy Story 5", release_type="trending"),
        ]
        app._write_showtime_cache(
            ShowtimeCache(date=_today_iso(), films={"playing movie": [_entry(0)]})
        )
        app._serpapi.fetch_showtimes.reset_mock()

        _run(app._refresh_showtimes())

        app._serpapi.fetch_showtimes.assert_not_called()
        assert [i.id for i in app._categories["in_theaters"]] == ["tmdb-1"]

    def test_fetched_showtimes_path_composes_the_row(self):
        td = tempfile.mkdtemp(prefix="mda_compose_fetch_")
        app = _make_app(tmpdir=td)
        app._tmdb_in_theaters_pool = [
            _make_item("tmdb-1", "Playing Movie", release_type="in_theaters"),
            _make_item("tmdb-2", "Toy Story 5", release_type="trending"),
        ]
        app._serpapi.fetch_showtimes = AsyncMock(
            return_value=ShowtimeCache(
                date=_today_iso(), films={"playing movie": [_entry(0)]}
            )
        )

        _run(app._refresh_showtimes(force=True))

        assert [i.id for i in app._categories["in_theaters"]] == ["tmdb-1"]
        assert app._tmdb_in_theaters_pool[0].has_showtimes is True

    def test_zero_film_fetch_keeps_the_previous_cache(self):
        """SerpApiFetcher returns an empty cache on outage/auth/quota failure."""
        td = tempfile.mkdtemp(prefix="mda_zero_films_")
        app = _make_app(tmpdir=td)
        app._tmdb_in_theaters_pool = [
            _make_item("tmdb-1", "Playing Movie", release_type="in_theaters"),
            _make_item("tmdb-2", "Toy Story 5", release_type="trending"),
        ]
        app._write_showtime_cache(
            ShowtimeCache(date=_today_iso(), films={"playing movie": [_entry(0)]})
        )
        app._compose_in_theaters(app._read_showtime_cache())  # loads the good cache into memory
        app._serpapi.fetch_showtimes = AsyncMock(
            return_value=ShowtimeCache(date=_today_iso(), films={})
        )
        app.log.reset_mock()

        _run(app._refresh_showtimes(force=True))

        # The good cache is still on disk — the empty one was not written
        on_disk = app._read_showtime_cache()
        assert on_disk is not None
        assert "playing movie" in on_disk.films
        # ...the failure is reported, not swallowed as "ok"
        assert app._fetch_status["serpapi"] == "error"
        # ...and the row is still composed from the previous cache
        assert [i.id for i in app._categories["in_theaters"]] == ["tmdb-1"]
        assert app._tmdb_in_theaters_pool[0].has_showtimes is True
        assert app._in_theaters_source == "showtimes"

    def test_zero_film_fetch_logs_an_error(self):
        td = tempfile.mkdtemp(prefix="mda_zero_films_log_")
        app = _make_app(tmpdir=td)
        app._write_showtime_cache(
            ShowtimeCache(date=_today_iso(), films={"playing movie": [_entry(0)]})
        )
        app._serpapi.fetch_showtimes = AsyncMock(
            return_value=ShowtimeCache(date=_today_iso(), films={})
        )
        app.log.reset_mock()

        _run(app._refresh_showtimes(force=True))

        errors = [
            c[0][0]
            for c in app.log.call_args_list
            if c[0] and c[1].get("level") == "ERROR"
        ]
        assert errors == [
            "Showtime refresh returned 0 films for 1 theaters — "
            "keeping the previous cache"
        ]

    def test_in_theaters_source_is_showtimes_when_backed(self):
        app = self._app_with_pool(
            [_make_item("tmdb-1", "Playing Movie", release_type="in_theaters")],
            ShowtimeCache(date=_today_iso(), films={"playing movie": [_entry(0)]}),
        )

        app._compose_in_theaters(app._read_showtime_cache())
        app._publish_sensor()

        assert app.set_state.call_args[1]["attributes"]["in_theaters_source"] == (
            "showtimes"
        )

    def test_in_theaters_source_is_fallback_when_cache_unusable(self):
        app = self._app_with_pool(
            [_make_item("tmdb-1", "Playing Movie", release_type="in_theaters")]
        )

        app._compose_in_theaters(app._read_showtime_cache())
        app._publish_sensor()

        assert app.set_state.call_args[1]["attributes"]["in_theaters_source"] == (
            "tmdb_fallback"
        )

    def test_in_theaters_source_is_fallback_on_zero_match(self):
        app = self._app_with_pool(
            [_make_item("tmdb-1", "Playing Movie", release_type="in_theaters")],
            ShowtimeCache(date=_today_iso(), films={"absoliutus blogis": [_entry(0)]}),
        )

        app._compose_in_theaters(app._read_showtime_cache())
        app._publish_sensor()

        assert app.set_state.call_args[1]["attributes"]["in_theaters_source"] == (
            "tmdb_fallback"
        )

    def test_detail_lookup_uses_the_composed_cache_not_the_disk(self):
        """A failed cache write must not strand the popup on stale disk data."""
        td = tempfile.mkdtemp(prefix="mda_detail_memcache_")
        app = _make_app(tmpdir=td)
        item = _make_item("tmdb-1", "Playing Movie", release_type="in_theaters")
        app._tmdb_in_theaters_pool = [item]
        app._serpapi.fetch_showtimes = AsyncMock(
            return_value=ShowtimeCache(
                date=_today_iso(), films={"playing movie": [_entry(0)]}
            )
        )
        app._write_showtime_cache = MagicMock()  # write fails, logged and swallowed

        _run(app._refresh_showtimes(force=True))

        assert app._read_showtime_cache() is None  # nothing on disk to read
        disk_reads = MagicMock(wraps=app._read_showtime_cache)
        app._read_showtime_cache = disk_reads

        result = app._get_showtimes_for_item(item)

        assert len(result["entries"]) == 1
        assert disk_reads.call_count == 0  # served from memory, no per-tap read

    def test_detail_sensor_date_matches_the_entries_it_published(self):
        td = tempfile.mkdtemp(prefix="mda_detail_datematch_")
        app = _make_app(tmpdir=td)
        item = _make_item("tmdb-1", "Playing Movie", release_type="in_theaters")
        app._tmdb_in_theaters_pool = [item]
        app._serpapi.fetch_showtimes = AsyncMock(
            return_value=ShowtimeCache(
                date=_today_iso(), films={"playing movie": [_entry(0)]}
            )
        )
        app._write_showtime_cache = MagicMock()

        _run(app._refresh_showtimes(force=True))
        _run(app._handle_get_detail({"id": "tmdb-1"}))

        attrs = app.set_state.call_args[1]["attributes"]
        assert attrs["showtimes_date"] == _today_iso()
        assert len(attrs["showtimes"]["entries"]) == 1

    def test_showtimes_date_published_on_status_sensor(self):
        app = self._app_with_pool(
            [_make_item("tmdb-1", "Playing Movie", release_type="in_theaters")],
            ShowtimeCache(date=_today_iso(), films={"playing movie": [_entry(0)]}),
        )

        app._compose_in_theaters(app._read_showtime_cache())
        app._publish_sensor()

        attrs = app.set_state.call_args[1]["attributes"]
        assert attrs["showtimes_date"] == _today_iso()

    def test_showtimes_date_empty_without_cache(self):
        app = self._app_with_pool(
            [_make_item("tmdb-1", "Playing Movie", release_type="in_theaters")]
        )

        app._compose_in_theaters(app._read_showtime_cache())
        app._publish_sensor()

        attrs = app.set_state.call_args[1]["attributes"]
        assert attrs["showtimes_date"] == ""

    def test_logs_match_count_and_theaters(self):
        app = self._app_with_pool(
            [
                _make_item("tmdb-1", "Playing Movie", release_type="in_theaters"),
                _make_item("tmdb-2", "Toy Story 5", release_type="trending"),
            ],
            ShowtimeCache(date=_today_iso(), films={"playing movie": [_entry(0)]}),
            extra_args={
                "theaters": ["Cinemark Rockingham Park and XD", "AMC Methuen 20"]
            },
        )

        app._compose_in_theaters(app._read_showtime_cache())

        messages = [c[0][0] for c in app.log.call_args_list if c[0]]
        assert any(
            m.startswith(
                "In Theaters: 1 of 2 TMDb titles have showtimes at "
                "Cinemark Rockingham Park and XD or AMC Methuen 20 (cache "
            )
            for m in messages
        )

    def test_logs_fallback_reason(self):
        app = self._app_with_pool(
            [_make_item("tmdb-1", "Now Playing Movie", release_type="in_theaters")]
        )

        app._compose_in_theaters(app._read_showtime_cache())

        messages = [c[0][0] for c in app.log.call_args_list if c[0]]
        assert any(
            m == "In Theaters: no usable showtime data (no cache on disk); "
                 "showing TMDb now-playing (1)"
            for m in messages
        )


# ---------------------------------------------------------------------------
# Tests: files on a network folder (OP1517)
# ---------------------------------------------------------------------------

class TestShare:
    """One file call that hangs on the event loop would stop every app of AppDaemon."""

    def _app(self, tmp_path: Path) -> MediaDashboardApp:
        """With the real fetchers, which write the posters. Only their HTTP clients are stand-ins."""
        app = _make_app(tmpdir=str(tmp_path))
        with patch("providers.secrets.resolve_secret", return_value="test-key"):
            app._tautulli = mda.TautulliFetcher("http://tautulli.test", "KEY", app._poster_dir, files=app._files)
            app._tmdb = mda.TmdbFetcher("KEY", app._poster_dir, files=app._files)
        self.client = MagicMock(__aexit__=AsyncMock(return_value=False), download_poster=AsyncMock(return_value=b"JPEG"))
        self.client.__aenter__ = AsyncMock(return_value=self.client)
        app._tautulli._create_client = app._tmdb._create_client = lambda: self.client
        plex = _make_item("plex-7", source="plex", added_at=_now_iso())
        playing = _make_item("tmdb-1", "Playing Movie", summary="Seen", release_type="in_theaters")
        playing.poster_path, playing.director, playing.certification = "/poster.jpg", "Somebody", "PG"
        app._tautulli.fetch_recently_added = AsyncMock(return_value=FetchResult(items=[plex], status="ok"))
        app._tmdb.fetch_in_theaters = AsyncMock(return_value=FetchResult(items=[playing], status="ok"))
        app._tmdb.fetch_coming_soon = AsyncMock(return_value=FetchResult(items=[], status="ok"))
        app._serpapi.fetch_showtimes = AsyncMock(
            return_value=ShowtimeCache(date=_today_iso(), films={"playing movie": [_entry(0)]})
        )
        return app

    def test_no_file_call_runs_on_the_event_loop(self, tmp_path, share):
        app = self._app(tmp_path)
        share.calls.clear()

        async def scenario() -> None:
            await app._refresh_all()
            await app._refresh_showtimes()  # today's searches are paid for
            await app._refresh_tmdb()  # the posters are there
            await app._handle_get_detail({"id": "tmdb-1"})
            app._serpapi.fetch_showtimes = AsyncMock(side_effect=[ShowtimeCache(date=_today_iso(), films={}), OSError])
            app._showtime_cache = None
            await app._refresh_showtimes(force=True)  # nothing found
            await app._refresh_showtimes(force=True)  # failed

        _run(scenario())
        assert {Path(path).name for _, path in share.calls} >= {"plex-7.jpg", "tmdb-1.jpg", "showtime-cache.json"}
        assert share.on_the_loop == []
        assert self.client.download_poster.await_count == 2
        detail = next(c for c in app.set_state.call_args_list if c.args[0] == SENSOR_DETAIL)
        assert "7:00pm" in str(detail)

    def test_a_share_that_hangs_costs_no_search_and_what_was_shown_stays(self, tmp_path, share):
        app = self._app(tmp_path)
        _run(app._refresh_all())
        shown = [item.id for item in app._categories["plex_movies"]]
        app._showtime_cache = None  # as after a restart
        app.set_state.reset_mock()
        app._files._time_limit_s = 0.05

        async def scenario() -> None:
            share.stops()
            await app._refresh_showtimes()
            for refresh in (app._refresh_tautulli, app._refresh_tmdb):
                await refresh()
            assert share.waiting == 1, "one call waits, and no other one joins it"
            share.answers()
            while app._files.stuck:
                await asyncio.sleep(0.005)

        _run(scenario())
        assert app._serpapi.fetch_showtimes.await_count == 1
        assert [item.id for item in app._categories["plex_movies"]] == shown == ["plex-7"]
        app.set_state.assert_not_called()

        _run(app._refresh_all())
        assert app._fetch_status["tautulli"] == app._fetch_status["tmdb"] == "ok"
        assert app.set_state.called

    def test_a_read_that_comes_back_late_does_not_undo_what_came_after_it(self, tmp_path, share):
        app = self._app(tmp_path)
        app._write_showtime_cache(ShowtimeCache(date=_date_iso(-1), films={}))
        app._files._time_limit_s = 0.05

        async def scenario() -> None:
            share.stops("showtime-cache")
            await app._refresh_tmdb()
            await app._refresh_showtimes(force=True)
            share.answers()
            while app._files.stuck:
                await asyncio.sleep(0.005)
            assert app._read_showtime_cache().date == _date_iso(-1), "the write was given up"
            await app._refresh_tmdb()
            await app._refresh_showtimes()

        _run(scenario())
        assert app._serpapi.fetch_showtimes.await_count == 1, "today's searches are paid for"
        assert app._showtime_cache.date == _today_iso()
        assert [item.has_showtimes for item in app._categories["in_theaters"]] == [True]
