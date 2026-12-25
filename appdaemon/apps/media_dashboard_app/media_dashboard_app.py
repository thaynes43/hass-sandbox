"""Media Dashboard AppDaemon app.

Orchestrates Tautulli, TMDb, and SerpApi fetchers to produce a media
dashboard sensor that drives the wall-display media card.  Supports
user preference commands (dismiss / like / undo_dismiss) and showtime
lookups via a relay script pattern.

All external HTTP calls are delegated to providers (security rule S2).
"""

from __future__ import annotations

import datetime
import json
import os
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

# AppDaemon only adds `appdaemon/apps` to sys.path.  Providers live at
# `appdaemon/providers`, so append the AppDaemon root directory.
sys.path.append(str(Path(__file__).resolve().parents[2]))

import hassapi as hass

from providers.file_worker import FileWorker, StorageStuck
from providers.media_providers.mdblist_client import MdbListClient
from providers.media_providers.tautulli_fetcher import TautulliFetcher
from providers.media_providers.tmdb_fetcher import TmdbFetcher
from providers.media_providers.serpapi_fetcher import SerpApiFetcher
from providers.media_providers.types import MediaItem, ShowtimeCache
from providers.secrets import resolve_arg_secret

import logging
import math

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

SENSOR_STATUS = "sensor.media_dashboard_status"

# ---------------------------------------------------------------------------
# Ranking heuristic
# ---------------------------------------------------------------------------
# Unified score = quality * W_Q + recency * W_R + prominence * W_P
# Each component is 0..1.  Higher score = more interesting to the user.

_W_QUALITY = 0.45      # How good is it? (TMDb score or runtime proxy)
_W_RECENCY = 0.25      # How new is it? (release date or added date)
_W_PROMINENCE = 0.30   # How well-known is it? (popularity / vote count / genre presence)


def _compute_rank_score(item: MediaItem, now: datetime.datetime) -> float:
    """Compute a 0..1 ranking score for a media item.

    Works for both TMDb items (have tmdb_score, popularity, vote_count)
    and Plex items (have runtime, rating, genres, added_at).
    """
    # --- Quality (0..1) ---
    if item.tmdb_score > 0:
        # TMDb items: score is 0-10
        quality = item.tmdb_score / 10.0
    else:
        # Plex items without TMDb data: use runtime as a proxy.
        # Real movies are 80-180 min; TV episodes are 20-60 min.
        if item.media_type == "tv":
            quality = min(1.0, max(0.0, item.runtime_min / 50.0))
        else:
            quality = min(1.0, max(0.0, item.runtime_min / 120.0))

    # --- Recency (0..1) ---
    # For past dates: 1.0 = today, 0.0 = 30+ days ago (rewards recent releases).
    # For future dates: 1.0 = tomorrow, 0.0 = 90+ days away (rewards soonest).
    date_str = item.release_date or item.added_at or ""
    if date_str:
        try:
            if "T" in date_str:
                dt = datetime.datetime.fromisoformat(date_str)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=datetime.timezone.utc)
            else:
                dt = datetime.datetime.fromisoformat(date_str).replace(
                    tzinfo=datetime.timezone.utc
                )
            days_delta = (now - dt).total_seconds() / 86400
            if days_delta >= 0:
                # Past: newer is better
                recency = max(0.0, 1.0 - days_delta / 30.0)
            else:
                # Future: sooner is better (days_delta is negative)
                days_away = abs(days_delta)
                recency = max(0.0, 1.0 - days_away / 90.0)
        except (ValueError, TypeError):
            recency = 0.5
    else:
        recency = 0.5

    # --- Prominence (0..1) ---
    if item.tmdb_popularity > 0:
        # TMDb items: log-scale popularity.  Values range ~5-500+.
        # log10(300) ≈ 2.48, log10(50) ≈ 1.70, log10(10) ≈ 1.0
        prominence = min(1.0, math.log10(max(1, item.tmdb_popularity)) / 3.0)
    elif item.vote_count > 0:
        prominence = min(1.0, math.log10(max(1, item.vote_count)) / 4.0)
    else:
        # Plex items: genre presence + movie-like rating as proxy.
        has_genres = 1.0 if item.genres else 0.0
        is_movie_rating = 1.0 if item.rating in ("G", "PG", "PG-13", "R", "NC-17") else 0.0
        prominence = 0.2 + 0.4 * has_genres + 0.4 * is_movie_rating

    score = _W_QUALITY * quality + _W_RECENCY * recency + _W_PROMINENCE * prominence
    return round(score, 4)
SENSOR_DETAIL = "sensor.media_dashboard_detail"
RELAY_SCRIPT_ID = "media_dashboard_relay"
COMMAND_EVENT = "media_dashboard_command"


# ---------------------------------------------------------------------------
# Showtime title matching
# ---------------------------------------------------------------------------

def _normalize_showtime_title(title: str) -> str:
    """Normalise a film title to lowercase words separated by single spaces.

    Case-folds, expands ``&`` to ``and``, turns every character that is not a
    letter or digit into a space, and collapses runs of whitespace.  Punctuation
    becomes a word boundary rather than vanishing, so "Spider-Man: Brand New
    Day" normalises to "spider man brand new day" — which keeps the
    prefix-with-boundary rule below working on hyphenated titles.
    """
    text = (title or "").casefold().replace("&", " and ")
    cleaned = "".join(ch if ch.isalnum() else " " for ch in text)
    return " ".join(cleaned.split())


def _compact_showtime_title(title: str) -> str:
    """Normalise a title down to letters and digits only (no spaces).

    Used for the *equality* test only, so "Spider-Man", "Spider Man" and
    "Spiderman" compare equal.  Never used for the prefix test — without a
    word boundary "hope" would prefix-match "hopeless".
    """
    return _normalize_showtime_title(title).replace(" ", "")


def _showtime_title_matches(tmdb_title: str, cache_title: str) -> bool:
    """True when a showtime-cache film title refers to a TMDb title.

    Two rules:

    - **Equality** on the compact form (letters and digits only), so the two
      sources may disagree about hyphens and spacing.
    - **Prefix with a word boundary** on the spaced form, because cinemas
      append qualifiers ("Ghost in the Shell 30th Anniversary 4K" for "Ghost
      in the Shell").

    Deliberately **not** a substring test: that let "Hope" match "Hopeless" and
    any foreign-language title that happened to contain the word.
    """
    tmdb_norm = _normalize_showtime_title(tmdb_title)
    cache_norm = _normalize_showtime_title(cache_title)
    if not tmdb_norm or not cache_norm:
        return False
    if _compact_showtime_title(tmdb_title) == _compact_showtime_title(cache_title):
        return True
    return cache_norm.startswith(tmdb_norm + " ")


# ---------------------------------------------------------------------------
# Showtime cache freshness
# ---------------------------------------------------------------------------

def _cache_has_current_entries(cache: ShowtimeCache, today_iso: str) -> bool:
    """True when any film in the cache has an entry dated today or later."""
    for entries in cache.films.values():
        for entry in entries:
            if entry.date and entry.date >= today_iso:
                return True
    return False


def _classify_showtime_cache(
    cache: Optional[ShowtimeCache], today: datetime.date
) -> tuple[bool, str, str]:
    """Decide whether an on-disk showtime cache may be used, by calendar day.

    The fetcher stamps ``cache.date`` with the *local* date, so freshness is a
    calendar-day comparison — not an hour count.  (An hour count against UTC
    midnight declared a cache fetched this morning "stale" by 20:00 local and
    dropped it entirely the next evening, while it was only one day old.)

    Returns:
        ``(usable, note, reason)`` — ``note`` is the human-readable staleness
        line for a cache fetched yesterday (empty for today's), ``reason``
        explains an unusable cache for the log (empty when usable).
    """
    if cache is None:
        return False, "", "no cache on disk"

    raw_date = (cache.date or "").strip()
    if not raw_date:
        return False, "", "cache has no date"

    try:
        cache_date = datetime.date.fromisoformat(raw_date[:10])
    except ValueError:
        return False, "", f"unparseable cache date {raw_date!r}"

    age_days = (today - cache_date).days
    if age_days not in (0, 1):
        return False, "", f"cache is dated {raw_date}"

    if not _cache_has_current_entries(cache, today.isoformat()):
        return False, "", f"cache {raw_date} has no showtimes dated today or later"

    note = "" if age_days == 0 else f"Showtimes were fetched yesterday ({raw_date})"
    return True, note, ""


class MediaDashboardApp(hass.Hass):
    """Wall-display media dashboard with Plex, TMDb, and theater showtimes."""

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def initialize(self) -> None:
        cfg = self.args or {}

        # --- Tautulli config ---
        self._tautulli_url: str = str(resolve_arg_secret(cfg, "tautulli_url", default=""))
        self._tautulli_api_key_env: str = str(cfg.get("tautulli_api_key_env", ""))

        # --- TMDb config ---
        self._tmdb_api_key_env: str = str(cfg.get("tmdb_api_key_env", ""))

        # --- SerpApi config ---
        self._serpapi_api_key_env: str = str(cfg.get("serpapi_api_key_env", ""))
        self._location: str = str(cfg.get("location", ""))
        self._theaters: List[str] = list(cfg.get("theaters", []))

        # --- Refresh intervals ---
        self._tautulli_refresh_interval: int = int(cfg.get("tautulli_refresh_interval", 7200))
        self._tmdb_refresh_interval: int = int(cfg.get("tmdb_refresh_interval", 43200))
        self._showtimes_refresh_interval: int = int(cfg.get("showtimes_refresh_interval", 86400))

        # --- Item filtering ---
        self._max_items_per_category: int = int(cfg.get("max_items_per_category", 10))
        self._popularity_threshold: float = float(cfg.get("popularity_threshold", 10.0))
        self._vote_count_threshold: int = int(cfg.get("vote_count_threshold", 50))
        self._genre_filter: List[str] = list(cfg.get("genre_filter", []))
        self._stale_ttl_days: int = int(cfg.get("stale_ttl_days", 7))

        # --- Filesystem paths ---
        media_fs_root: str = str(
            resolve_arg_secret(cfg, "media_fs_root", default="/media")
        ).rstrip("/") or "/media"

        self._poster_media_subdir: str = str(cfg.get("poster_media_subdir", "media-dashboard/posters"))
        self._poster_www_subdir: str = str(cfg.get("poster_www_subdir", "media-dashboard/posters"))
        self._preferences_file_subdir: str = str(cfg.get("preferences_file_subdir", "media-dashboard"))
        self._showtime_cache_subdir: str = str(cfg.get("showtime_cache_subdir", "media-dashboard"))

        self._poster_dir: str = os.path.join(media_fs_root, self._poster_media_subdir)
        self._preferences_dir: str = os.path.join(media_fs_root, self._preferences_file_subdir)
        self._showtime_cache_dir: str = os.path.join(media_fs_root, self._showtime_cache_subdir)

        self._preferences_file: str = os.path.join(self._preferences_dir, "preferences.json")
        self._showtime_cache_file: str = os.path.join(self._showtime_cache_dir, "showtime-cache.json")

        # Poster image settings
        self._poster_width: int = int(cfg.get("poster_width", 342))
        self._poster_sync_shell_command: str = str(
            cfg.get("poster_sync_shell_command", "media_dashboard_sync_posters")
        )

        # --- HA provisioning ---
        self._ha_url: str = str(resolve_arg_secret(cfg, "ha_url", default=""))
        self._ha_token_env: str = str(cfg.get("ha_token_env", ""))

        # --- Ensure directories exist ---
        os.makedirs(self._poster_dir, exist_ok=True)
        os.makedirs(self._preferences_dir, exist_ok=True)
        os.makedirs(self._showtime_cache_dir, exist_ok=True)

        # --- State ---
        self._categories: Dict[str, List[MediaItem]] = {
            "in_theaters": [],
            "plex_movies": [],
            "plex_shows": [],
            "coming_soon": [],
        }
        # Unfiltered TMDb result for the In Theaters row.  The published row is
        # composed from this pool plus the showtime cache (see
        # _compose_in_theaters), so a TMDb refresh cannot drop showtime flags.
        self._tmdb_in_theaters_pool: List[MediaItem] = []
        # The showtime cache the row was last composed against, kept in memory so
        # a per-tap detail lookup does not re-read the file (and so a failed
        # cache write cannot strand the detail popup on stale disk data).
        self._showtime_cache: Optional[ShowtimeCache] = None
        # Date stamp of that cache, and which branch of _compose_in_theaters
        # produced the published row ("showtimes" / "tmdb_fallback").
        self._showtimes_date: str = ""
        self._in_theaters_source: str = ""
        self._fetch_status: Dict[str, str] = {
            "tautulli": "pending",
            "tmdb": "pending",
            "serpapi": "pending",
        }
        self._preferences: Dict[str, Any] = {
            "hidden": [],
            "liked": [],
            "hidden_at": {},
            "liked_at": {},
        }

        # --- Load persisted preferences ---
        self._load_preferences()

        # --- Instantiate fetchers ---
        self._files = FileWorker()
        self._tautulli = TautulliFetcher(
            base_url=self._tautulli_url,
            api_key_env=self._tautulli_api_key_env,
            poster_dir=self._poster_dir,
            poster_width=self._poster_width,
            files=self._files,
        )
        self._tmdb = TmdbFetcher(
            api_key_env=self._tmdb_api_key_env,
            poster_dir=self._poster_dir,
            poster_width=self._poster_width,
            popularity_threshold=self._popularity_threshold,
            vote_count_threshold=self._vote_count_threshold,
            genre_filter=self._genre_filter if self._genre_filter else None,
            files=self._files,
        )
        self._serpapi = SerpApiFetcher(
            api_key_env=self._serpapi_api_key_env,
            location=self._location,
            theater_names=self._theaters,
        )

        # --- MDbList client (optional — external ratings) ---
        mdblist_api_key = str(resolve_arg_secret(cfg, "mdblist_api_key", default=""))
        self._mdblist: Optional[MdbListClient] = None
        if mdblist_api_key:
            self._mdblist = MdbListClient(api_key=mdblist_api_key)
            self.log("MDbList client initialized", level="INFO")
        else:
            self.log(
                "MDbList API key not configured — external ratings disabled",
                level="WARNING",
            )

        self.log(
            f"MediaDashboardApp initializing: "
            f"tautulli_url={self._tautulli_url}, "
            f"location={self._location}, "
            f"theaters={self._theaters}, "
            f"poster_dir={self._poster_dir}",
            level="INFO",
        )

        self.run_in(self._on_startup, 0)

    # ------------------------------------------------------------------
    # Startup
    # ------------------------------------------------------------------

    def _on_startup(self, kwargs: Any) -> None:
        """run_in callback — launches the async startup coroutine."""
        self.create_task(self._async_startup())

    async def _async_startup(self) -> None:
        """Provision relay, fetch data, register listeners."""
        await self._provision_relay()

        # Initial data fetch
        await self._refresh_all()

        # Register relay command listener
        self.listen_event(self._on_command, COMMAND_EVENT)

        # Schedule periodic refreshes
        self.run_every(
            self._on_tautulli_refresh_timer,
            f"now+{self._tautulli_refresh_interval}",
            self._tautulli_refresh_interval,
        )
        self.run_every(
            self._on_tmdb_refresh_timer,
            f"now+{self._tmdb_refresh_interval}",
            self._tmdb_refresh_interval,
        )
        self.run_every(
            self._on_showtimes_refresh_timer,
            f"now+{self._showtimes_refresh_interval}",
            self._showtimes_refresh_interval,
        )

        self.log("MediaDashboardApp started", level="INFO")

    async def _provision_relay(self) -> None:
        """Create the relay script if it does not exist."""
        if not self._ha_url or not self._ha_token_env:
            self.log(
                "ha_url / ha_token_env not configured — skipping provisioning",
                level="WARNING",
            )
            return

        from providers.ha_provisioner import HAProvisioner

        prov = HAProvisioner(ha_url=self._ha_url, ha_token_env=self._ha_token_env)

        try:
            created = await prov.ensure_script(RELAY_SCRIPT_ID, {
                "alias": "Media Dashboard Relay",
                "description": "Relays dashboard card commands to AppDaemon",
                "mode": "queued",
                "max": 10,
                "fields": {
                    "command": {
                        "name": "Command",
                        "description": "Command name",
                        "required": True,
                        "selector": {"text": {}},
                    },
                    "payload": {
                        "name": "Payload",
                        "description": "JSON-encoded command data",
                        "required": False,
                        "selector": {"text": {}},
                    },
                },
                "sequence": [{
                    "event": COMMAND_EVENT,
                    "event_data": {
                        "command": "{{ command }}",
                        "payload": "{{ payload | default('{}') }}",
                    },
                }],
            })
            msg = "created" if created else "already exists"
            self.log(
                f"Relay script.{RELAY_SCRIPT_ID} {msg}",
                level="INFO" if created else "DEBUG",
            )
        except Exception as exc:
            self.log(
                f"Failed to provision relay script: {exc!r}",
                level="ERROR",
            )

    # ------------------------------------------------------------------
    # Refresh timer callbacks
    # ------------------------------------------------------------------

    def _on_tautulli_refresh_timer(self, kwargs: Any) -> None:
        self.create_task(self._refresh_tautulli())

    def _on_tmdb_refresh_timer(self, kwargs: Any) -> None:
        self.create_task(self._refresh_tmdb())

    def _on_showtimes_refresh_timer(self, kwargs: Any) -> None:
        self.create_task(self._refresh_showtimes())

    # ------------------------------------------------------------------
    # Refresh methods (stale-retention pattern)
    # ------------------------------------------------------------------

    async def _in_worker(self, work: Callable[..., None], *args: Any) -> None:
        """Run what reads or writes files on /media, which would stop every app on the event loop.

        When the share does not answer, what was published last stays.
        """
        try:
            await self._files.run(work, *args)
        except StorageStuck as exc:
            self.log(f"{work.__name__} given up: {exc}", level="WARNING")

    async def _known_showtimes(self) -> Optional[ShowtimeCache]:
        """The showtimes in memory, or else those on disk.

        Only this app writes the file, so it is never the newer one. It is the older one after a
        write that failed. A read that comes back late changes nothing.
        """
        return self._showtime_cache or await self._files.run(self._read_showtime_cache)

    async def _refresh_tautulli(self) -> None:
        """Fetch recently-added from Tautulli; retain last-good on failure."""
        self.log("Refreshing Tautulli data", level="DEBUG")
        try:
            result = await self._tautulli.fetch_recently_added(count=50)
            if result.status == "error":
                raise RuntimeError(result.error_message)

            await self._tautulli.download_posters(result.items)
            await self._enrich_mdblist_ratings(result.items)
            movies = [item for item in result.items if item.media_type == "movie"]
            shows = [item for item in result.items if item.media_type == "tv"]
            self._categories["plex_movies"] = self._rank_items(movies, "plex_movies")
            self._categories["plex_shows"] = self._rank_items(shows, "plex_shows")
            self._fetch_status["tautulli"] = "ok"
            self._sync_posters()
            await self._in_worker(self._publish_sensor)
            self.log(
                f"Tautulli refresh complete: {len(result.items)} items",
                level="INFO",
            )
        except Exception as exc:
            self.log(
                f"Tautulli refresh failed (retaining previous data): {exc!r}",
                level="ERROR",
            )
            self._fetch_status["tautulli"] = "error"
            await self._in_worker(self._publish_sensor)

    async def _refresh_tmdb(self) -> None:
        """Fetch in-theaters and coming-soon from TMDb; retain last-good on failure."""
        self.log("Refreshing TMDb data", level="DEBUG")
        try:
            theaters_result = await self._tmdb.fetch_in_theaters()
            coming_result = await self._tmdb.fetch_coming_soon()

            if theaters_result.status == "error":
                raise RuntimeError(theaters_result.error_message)
            if coming_result.status == "error":
                raise RuntimeError(coming_result.error_message)

            all_items = theaters_result.items + coming_result.items
            await self._tmdb.download_posters(all_items)
            await self._enrich_mdblist_ratings(all_items)

            # Keep the full TMDb result; the published row is composed from it
            # against the showtime cache so the flags survive this refresh.
            self._tmdb_in_theaters_pool = list(theaters_result.items)
            self._compose_in_theaters(await self._known_showtimes())
            self._categories["coming_soon"] = self._rank_items(
                coming_result.items, "coming_soon"
            )
            self._fetch_status["tmdb"] = "ok"
            self._sync_posters()
            await self._in_worker(self._publish_sensor)
            self.log(
                f"TMDb refresh complete: "
                f"{len(theaters_result.items)} in_theaters, "
                f"{len(coming_result.items)} coming_soon",
                level="INFO",
            )
        except Exception as exc:
            self.log(
                f"TMDb refresh failed (retaining previous data): {exc!r}",
                level="ERROR",
            )
            self._fetch_status["tmdb"] = "error"
            await self._in_worker(self._publish_sensor)

    async def _refresh_showtimes(self, force: bool = False) -> None:
        """Fetch showtimes from SerpApi; retain cached version on failure.

        Daily-cache guard: each fetch costs one SerpApi search *per
        configured theater*, and showtimes change at most once a day.  To
        stay inside the SerpApi monthly quota across pod restarts and
        dashboard "refresh" commands, skip the network fetch entirely when
        the cache (in memory, or else on disk) holds today's date — unless ``force`` (an
        explicit, user-initiated showtimes refresh) is set.  The cache lives
        on the persistent /media volume, so the guard survives restarts and
        caps automatic usage at one fetch per calendar day.
        """
        self.log("Refreshing showtimes", level="DEBUG")

        if not force:
            today = datetime.date.today().isoformat()
            try:
                cached = await self._known_showtimes()
            except StorageStuck as exc:
                # Not without the daily guard: then every try could cost searches.
                self.log(f"Showtimes not refreshed: {exc}", level="WARNING")
                return
            if cached is not None and cached.date == today:
                self._compose_in_theaters(cached)
                self._fetch_status["serpapi"] = "ok"
                await self._in_worker(self._publish_sensor)
                self.log(
                    f"Showtimes already cached for {today} "
                    f"({len(cached.films)} films) — skipped SerpApi fetch",
                    level="INFO",
                )
                return

        try:
            cache = await self._serpapi.fetch_showtimes()

            if not cache.films:
                # SerpApiFetcher never raises: an outage, an auth failure or a
                # spent quota all come back as an empty cache stamped today.
                # Writing that over yesterday's good data would lose the
                # showtimes *and* make the daily guard skip every retry until
                # tomorrow.  Keep the previous cache and report the failure.
                self.log(
                    f"Showtime refresh returned 0 films for "
                    f"{len(self._theaters)} theaters — keeping the previous cache",
                    level="ERROR",
                )
                self._fetch_status["serpapi"] = "error"
                self._compose_in_theaters(await self._known_showtimes())
                await self._in_worker(self._publish_sensor)
                return

            # Write cache to disk
            await self._in_worker(self._write_showtime_cache, cache)

            # Compose against the cache we just fetched, not a re-read: a failed
            # write is logged and swallowed, and the row must not silently fall
            # back to whatever (if anything) is still on disk.
            self._compose_in_theaters(cache)

            self._fetch_status["serpapi"] = "ok"
            await self._in_worker(self._publish_sensor)
            self.log(
                f"Showtime refresh complete: {len(cache.films)} films",
                level="INFO",
            )
        except Exception as exc:
            self.log(
                f"Showtime refresh failed (retaining cached data): {exc!r}",
                level="ERROR",
            )
            self._fetch_status["serpapi"] = "error"
            await self._in_worker(self._publish_sensor)

    def _theater_list_text(self) -> str:
        """Configured theater names as user-facing prose ("A or B")."""
        return " or ".join(self._theaters) or "the configured theaters"

    def _compose_in_theaters(self, cache: Optional[ShowtimeCache]) -> None:
        """Rebuild the In Theaters row from the TMDb pool + the showtime cache.

        "In Theaters" means *playing at the configured theaters this week*, so
        the row is the TMDb pool intersected with the showtime cache.  The row
        falls back to TMDb's now-playing list only — never to trending, which
        carries streaming hits and months-old releases that are not in any
        local cinema — when either:

        - the cache is unusable (missing, older than yesterday, or carrying
          nothing dated today or later), or
        - a usable cache matches *no* pool title at all, which means something
          is wrong with the data (a locale regression, a theater that stopped
          answering) rather than that nothing is playing.

        Both the TMDb refresh and the showtime refresh call this, so the
        ``has_showtimes`` flags cannot be dropped by whichever runs last.

        Args:
            cache: The cache to compose against, None when there is none.  The
                   showtime refresh passes the one it just fetched or read, so
                   a failed cache *write* (which is logged and swallowed) does
                   not silently compose against a stale or missing file.
        """
        pool = self._tmdb_in_theaters_pool
        self._showtime_cache = cache
        today = datetime.date.today()
        usable, _note, reason = _classify_showtime_cache(cache, today)
        today_iso = today.isoformat()

        self._showtimes_date = (cache.date or "") if cache is not None else ""

        matched = 0
        for item in pool:
            has = False
            if usable and cache is not None:
                for film_title, entries in cache.films.items():
                    if not _showtime_title_matches(item.title, film_title):
                        continue
                    if any(e.date and e.date >= today_iso for e in entries):
                        has = True
                        break
            item.has_showtimes = has
            if has:
                matched += 1

        now_playing = [item for item in pool if item.release_type == "in_theaters"]

        if usable and matched:
            self._in_theaters_source = "showtimes"
            selected = [item for item in pool if item.has_showtimes]
            self.log(
                f"In Theaters: {matched} of {len(pool)} TMDb titles have showtimes "
                f"at {self._theater_list_text()} (cache {self._showtimes_date})",
                level="INFO",
            )
        elif usable:
            # A cache that is fresh and full of screenings but matches nothing
            # is a data fault, not an empty week — never publish an empty row
            # because of it.
            self._in_theaters_source = "tmdb_fallback"
            selected = now_playing
            self.log(
                f"In Theaters: usable cache ({self._showtimes_date}) matched none "
                f"of {len(pool)} TMDb titles — falling back to TMDb now-playing",
                level="WARNING",
            )
        else:
            self._in_theaters_source = "tmdb_fallback"
            selected = now_playing
            self.log(
                f"In Theaters: no usable showtime data ({reason}); "
                f"showing TMDb now-playing ({len(selected)})",
                level="INFO",
            )

        self._categories["in_theaters"] = self._rank_items(selected, "in_theaters")

    async def _refresh_all(self) -> None:
        """Run all three refreshes sequentially to avoid API rate limits."""
        await self._refresh_tautulli()
        await self._refresh_tmdb()
        await self._refresh_showtimes()

    async def _enrich_mdblist_ratings(self, items: List[MediaItem]) -> None:
        """Batch-fetch ratings from MDbList for items that have a tmdb_id.

        Skips silently if MDbList is not configured.  Individual item failures
        are logged at WARNING level and do not abort the rest.
        """
        if not self._mdblist:
            return

        eligible = [item for item in items if item.tmdb_id is not None]
        if not eligible:
            return

        self.log(
            f"Enriching {len(eligible)} items with MDbList ratings",
            level="DEBUG",
        )

        enriched = 0
        async with MdbListClient(api_key=self._mdblist._api_key) as client:
            for item in eligible:
                try:
                    mdb_type = "show" if item.media_type == "tv" else item.media_type
                    data = await client.get_ratings(item.tmdb_id, mdb_type)  # type: ignore[arg-type]
                    ratings = MdbListClient.extract_ratings(data)
                    if ratings.get("imdb_rating"):
                        item.imdb_rating = ratings["imdb_rating"]
                    if ratings.get("rt_critics"):
                        item.rt_critics = ratings["rt_critics"]
                    if ratings.get("rt_audience"):
                        item.rt_audience = ratings["rt_audience"]
                    if ratings.get("metacritic"):
                        item.metacritic = ratings["metacritic"]
                    enriched += 1
                except Exception as exc:
                    self.log(
                        f"MDbList rating fetch failed for {item.id}: {exc!r}",
                        level="WARNING",
                    )

        self.log(
            f"MDbList enrichment complete: {enriched}/{len(eligible)} items rated",
            level="INFO",
        )

    # ------------------------------------------------------------------
    # Sensor publication
    # ------------------------------------------------------------------

    def _publish_sensor(self) -> None:
        """Build and publish the main status sensor."""
        published_categories: Dict[str, List[dict]] = {}
        hidden_eligible: Dict[str, List[dict]] = {}

        liked_set = set(self._preferences.get("liked", []))
        hidden_set = set(self._preferences.get("hidden", []))

        for cat_name, items in self._categories.items():
            filtered = self._apply_stale_ttl(items)

            # Collect hidden-eligible items: pass stale filter but are in the hidden list.
            # Do this BEFORE _apply_preferences() strips them out.
            hidden_items_for_cat = [
                item for item in filtered if item.id in hidden_set
            ]
            if hidden_items_for_cat:
                hidden_serialized = []
                for item in hidden_items_for_cat[: self._max_items_per_category]:
                    d = item.to_dict()
                    if item.local_poster:
                        hp = os.path.join(self._poster_dir, item.local_poster)
                        try:
                            hmt = int(os.path.getmtime(hp))
                        except OSError:
                            hmt = 0
                        d["poster"] = f"/local/{self._poster_www_subdir}/{item.local_poster}?t={hmt}"
                    d["hidden"] = True
                    hidden_serialized.append(d)
                hidden_eligible[cat_name] = hidden_serialized

            filtered = self._apply_preferences(filtered)
            filtered = [item for item in filtered if item.local_poster]
            capped = filtered[: self._max_items_per_category]
            serialized = []
            for item in capped:
                d = item.to_dict()
                # Build full /local/ URL from the poster filename
                if item.local_poster:
                    poster_path = os.path.join(self._poster_dir, item.local_poster)
                    try:
                        mtime = int(os.path.getmtime(poster_path))
                    except OSError:
                        mtime = 0
                    d["poster"] = f"/local/{self._poster_www_subdir}/{item.local_poster}?t={mtime}"
                if item.id in liked_set:
                    d["liked"] = True
                serialized.append(d)
            published_categories[cat_name] = serialized

        # Compute overall state
        statuses = list(self._fetch_status.values())
        if all(s == "ok" for s in statuses):
            overall = "ok"
        elif all(s == "error" for s in statuses):
            overall = "error"
        else:
            overall = "partial"

        attrs = {
            "categories": published_categories,
            "hidden_eligible": hidden_eligible,
            "fetch_status": dict(self._fetch_status),
            "showtimes_date": self._showtimes_date,
            "in_theaters_source": self._in_theaters_source,
            "last_updated": datetime.datetime.now().isoformat(timespec="seconds"),
            "friendly_name": "Media Dashboard Status",
            "icon": "mdi:movie-roll",
        }

        total_hidden = sum(len(v) for v in hidden_eligible.values())
        self.log(
            f"Publishing sensor: state={overall}, "
            f"in_theaters={len(published_categories.get('in_theaters', []))}, "
            f"plex_movies={len(published_categories.get('plex_movies', []))}, "
            f"plex_shows={len(published_categories.get('plex_shows', []))}, "
            f"coming_soon={len(published_categories.get('coming_soon', []))}, "
            f"hidden_eligible={total_hidden}",
            level="DEBUG",
        )
        self.set_state(SENSOR_STATUS, state=overall, attributes=attrs)

    def _publish_detail(self, item: MediaItem, showtimes: dict) -> None:
        """Publish full item detail (including summary + showtimes) to detail sensor."""
        attrs = item.to_detail_dict()
        if item.local_poster:
            dp = os.path.join(self._poster_dir, item.local_poster)
            try:
                dmt = int(os.path.getmtime(dp))
            except OSError:
                dmt = 0
            attrs["poster"] = f"/local/{self._poster_www_subdir}/{item.local_poster}?t={dmt}"
        attrs["showtimes"] = showtimes
        # The date the cache was fetched — not "today", which claimed freshness
        # the cache did not have.
        attrs["showtimes_date"] = self._showtimes_date
        attrs["friendly_name"] = f"Media Dashboard Detail: {item.title}"

        self.log(f"Publishing detail sensor for item: {item.id}", level="DEBUG")
        self.set_state(SENSOR_DETAIL, state=item.id, attributes=attrs)

    # ------------------------------------------------------------------
    # Command handler
    # ------------------------------------------------------------------

    def _on_command(self, event_name: str, data: dict, kwargs: Any) -> None:
        """Route commands dispatched by the relay script."""
        cmd = data.get("command")
        raw = data.get("payload", "{}")
        try:
            payload = json.loads(raw) if isinstance(raw, str) else (raw or {})
        except (json.JSONDecodeError, TypeError):
            self.log(f"Invalid command payload: {raw!r}", level="WARNING")
            return

        self.log(f"Received command: {cmd}", level="DEBUG")

        if cmd == "refresh":
            source = payload.get("source", "all")
            if source == "tautulli":
                self.create_task(self._refresh_tautulli())
            elif source == "tmdb":
                self.create_task(self._refresh_tmdb())
            elif source == "showtimes":
                # Explicit, user-initiated showtimes refresh bypasses the
                # daily-cache guard (deliberate action, not an auto-refresh).
                self.create_task(self._refresh_showtimes(force=True))
            else:
                self.create_task(self._refresh_all())
        elif cmd == "get_detail":
            self.create_task(self._handle_get_detail(payload))
        elif cmd == "dismiss":
            self._handle_dismiss(payload)
        elif cmd == "like":
            self._handle_like(payload)
        elif cmd == "unlike":
            self._handle_unlike(payload)
        elif cmd == "undo_dismiss":
            self._handle_undo_dismiss(payload)
        else:
            self.log(f"Unknown command: {cmd!r}", level="WARNING")

    # ------------------------------------------------------------------
    # Command handlers
    # ------------------------------------------------------------------

    async def _handle_get_detail(self, payload: dict) -> None:
        """Find item, optionally enrich from TMDb, look up showtimes, publish detail."""
        item_id = payload.get("id", "")
        if not item_id:
            self.log("get_detail command missing 'id'", level="WARNING")
            return

        # Find item across all categories
        item: Optional[MediaItem] = None
        for items in self._categories.values():
            for candidate in items:
                if candidate.id == item_id:
                    item = candidate
                    break
            if item is not None:
                break

        if item is None:
            self.log(f"get_detail: item not found: {item_id}", level="WARNING")
            return

        # Enrich from TMDb if detail fields are missing and we have a tmdb_id
        needs_detail = not item.summary or not item.director or not item.certification
        if item.tmdb_id and needs_detail:
            try:
                detailed = await self._tmdb.fetch_detail(item.tmdb_id, item.media_type)
                item.summary = detailed.summary
                if detailed.runtime_min:
                    item.runtime_min = detailed.runtime_min
                if detailed.genres:
                    item.genres = detailed.genres
                # New detail fields
                if detailed.director:
                    item.director = detailed.director
                if detailed.certification:
                    item.certification = detailed.certification
                    item.rating = detailed.certification
                if detailed.revenue:
                    item.revenue = detailed.revenue
                if detailed.tagline:
                    item.tagline = detailed.tagline
            except Exception as exc:
                self.log(
                    f"TMDb detail fetch failed for {item_id}: {exc!r}",
                    level="WARNING",
                )

        await self._in_worker(self._publish_detail_with_showtimes, item)

    def _publish_detail_with_showtimes(self, item: MediaItem) -> None:
        # Read showtime cache from disk — only for in_theaters items
        showtimes: dict = {"entries": []}
        if item.id in {i.id for i in self._categories.get("in_theaters", [])}:
            showtimes = self._get_showtimes_for_item(item)

        self._publish_detail(item, showtimes)

    def _handle_dismiss(self, payload: dict) -> None:
        """Add item to hidden list and re-publish sensor."""
        item_id = payload.get("id", "")
        if not item_id:
            self.log("dismiss command missing 'id'", level="WARNING")
            return

        if item_id in self._preferences["hidden"]:
            self.log(f"Item already dismissed: {item_id}", level="DEBUG")
            return
        self._preferences["hidden"].append(item_id)
        self._preferences["hidden_at"][item_id] = datetime.datetime.now().isoformat()
        self._save_preferences()
        self._publish_sensor()
        self.log(f"Dismissed item: {item_id}", level="INFO")

    def _handle_like(self, payload: dict) -> None:
        """Add item to liked list and re-publish sensor."""
        item_id = payload.get("id", "")
        if not item_id:
            self.log("like command missing 'id'", level="WARNING")
            return

        if item_id in self._preferences["liked"]:
            self.log(f"Item already liked: {item_id}", level="DEBUG")
            return
        self._preferences["liked"].append(item_id)
        self._preferences["liked_at"][item_id] = datetime.datetime.now().isoformat()
        self._save_preferences()
        self._publish_sensor()
        self.log(f"Liked item: {item_id}", level="INFO")

    def _handle_unlike(self, payload: dict) -> None:
        """Remove item from liked list and re-publish sensor."""
        item_id = payload.get("id", "")
        if not item_id:
            self.log("unlike command missing 'id'", level="WARNING")
            return

        if item_id in self._preferences["liked"]:
            self._preferences["liked"].remove(item_id)
            self._preferences["liked_at"].pop(item_id, None)
        self._save_preferences()
        self._publish_sensor()
        self.log(f"Unliked item: {item_id}", level="INFO")

    def _handle_undo_dismiss(self, payload: dict) -> None:
        """Remove item from hidden list and re-publish sensor."""
        item_id = payload.get("id", "")
        if not item_id:
            self.log("undo_dismiss command missing 'id'", level="WARNING")
            return

        if item_id in self._preferences["hidden"]:
            self._preferences["hidden"].remove(item_id)
            self._preferences["hidden_at"].pop(item_id, None)
        self._save_preferences()
        self._publish_sensor()
        self.log(f"Undo-dismissed item: {item_id}", level="INFO")

    # ------------------------------------------------------------------
    # Preference helpers
    # ------------------------------------------------------------------

    def _apply_preferences(self, items: List[MediaItem]) -> List[MediaItem]:
        """Filter out hidden items; boost liked items to the top.

        Preserves the existing sort order (set per-category in the refresh
        methods) — only moves liked items ahead of non-liked.
        """
        hidden = set(self._preferences.get("hidden", []))
        liked = set(self._preferences.get("liked", []))

        visible = [item for item in items if item.id not in hidden]

        # Stable sort: liked items first, preserve order within each group
        visible.sort(key=lambda x: 0 if x.id in liked else 1)
        return visible

    def _apply_stale_ttl(self, items: List[MediaItem]) -> List[MediaItem]:
        """Remove items older than stale_ttl_days based on added_at.

        Only applies to Plex items (which have ``added_at``).  TMDb items
        use ``release_date`` which can be weeks/months in the past for
        movies still in theaters — those should NOT be evicted.
        """
        if self._stale_ttl_days <= 0:
            return list(items)

        cutoff = datetime.datetime.now(tz=datetime.timezone.utc) - datetime.timedelta(
            days=self._stale_ttl_days
        )

        result = []
        for item in items:
            # Only evict based on added_at (Plex items), not release_date
            date_str = item.added_at
            if not date_str:
                result.append(item)
                continue
            try:
                # Parse as ISO date or datetime
                if "T" in date_str:
                    # Full ISO datetime — may or may not have tz info
                    dt = datetime.datetime.fromisoformat(date_str)
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=datetime.timezone.utc)
                else:
                    # Date only (YYYY-MM-DD)
                    dt = datetime.datetime.fromisoformat(date_str).replace(
                        tzinfo=datetime.timezone.utc
                    )
                if dt >= cutoff:
                    result.append(item)
                else:
                    self.log(
                        f"Evicting stale item {item.id} (date={date_str})",
                        level="DEBUG",
                    )
            except (ValueError, TypeError):
                # Unparseable date — keep the item
                result.append(item)

        return result

    def _rank_items(self, items: List[MediaItem], category: str) -> List[MediaItem]:
        """Sort items by the unified ranking heuristic, log the top 10."""
        now = datetime.datetime.now(tz=datetime.timezone.utc)
        scored = [(item, _compute_rank_score(item, now)) for item in items]
        scored.sort(key=lambda x: -x[1])

        # Log top 10 for tuning
        for i, (item, score) in enumerate(scored[:10]):
            if item.tmdb_score > 0:
                q = item.tmdb_score / 10.0
            elif item.media_type == "tv":
                q = min(1.0, item.runtime_min / 50.0)
            else:
                q = min(1.0, item.runtime_min / 120.0)
            self.log(
                f"  [{category}] #{i+1}: {item.title} "
                f"(score={score:.3f}, quality={q:.2f}, "
                f"pop={item.tmdb_popularity:.0f}, votes={item.vote_count}, "
                f"year={item.year}, runtime={item.runtime_min}m, "
                f"rating={item.rating}, genres={'Y' if item.genres else 'N'})",
                level="INFO",
            )

        return [item for item, _ in scored]

    def _load_preferences(self) -> None:
        """Load preferences from the JSON file; reset to defaults on any error."""
        try:
            with open(self._preferences_file, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            self._preferences = {
                "hidden": list(data.get("hidden", [])),
                "liked": list(data.get("liked", [])),
                "hidden_at": dict(data.get("hidden_at", {})),
                "liked_at": dict(data.get("liked_at", {})),
            }
            self.log(
                f"Loaded preferences: "
                f"{len(self._preferences['hidden'])} hidden, "
                f"{len(self._preferences['liked'])} liked",
                level="INFO",
            )
        except FileNotFoundError:
            self.log("No preferences file found — starting fresh", level="INFO")
        except Exception as exc:
            self.log(
                f"Failed to load preferences ({exc!r}) — starting fresh",
                level="WARNING",
            )

    def _save_preferences(self) -> None:
        """Persist preferences to the JSON file."""
        try:
            os.makedirs(self._preferences_dir, exist_ok=True)
            with open(self._preferences_file, "w", encoding="utf-8") as fh:
                json.dump(self._preferences, fh, indent=2)
        except Exception as exc:
            self.log(f"Failed to save preferences: {exc!r}", level="ERROR")

    # ------------------------------------------------------------------
    # Showtime cache helpers
    # ------------------------------------------------------------------

    def _write_showtime_cache(self, cache: ShowtimeCache) -> None:
        """Write a ShowtimeCache to disk."""
        try:
            os.makedirs(self._showtime_cache_dir, exist_ok=True)
            with open(self._showtime_cache_file, "w", encoding="utf-8") as fh:
                json.dump(cache.to_dict(), fh, indent=2)
        except Exception as exc:
            self.log(f"Failed to write showtime cache: {exc!r}", level="ERROR")

    def _read_showtime_cache(self) -> Optional[ShowtimeCache]:
        """Read the showtime cache from disk. Returns None if missing or corrupt."""
        try:
            with open(self._showtime_cache_file, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            return ShowtimeCache.from_dict(data)
        except FileNotFoundError:
            return None
        except Exception as exc:
            self.log(f"Failed to read showtime cache: {exc!r}", level="WARNING")
            return None

    def _get_showtimes_for_item(self, item: MediaItem) -> dict:
        """Find showtimes for an item from the on-disk cache.

        Returns a dict with:
        - ``entries``: list of {cinema_name, times, day, date} per cinema/day,
          never including days already past
        - ``stale``: boolean (the cache was fetched yesterday)
        - ``note``: human-readable explanation when there is nothing to show,
          or the staleness line when there is
        """
        # The cache the row was composed against, so the popup and the row
        # always agree — and a tap costs no disk read.
        cache = self._showtime_cache
        if cache is None:
            cache = self._read_showtime_cache()
        if cache is None:
            return {"entries": [], "note": "No showtime data available"}

        today = datetime.date.today()
        today_iso = today.isoformat()
        usable, note, _reason = _classify_showtime_cache(cache, today)

        entries: List[dict] = []
        if usable:
            for film_title, showtime_list in cache.films.items():
                if not _showtime_title_matches(item.title, film_title):
                    continue
                for st_entry in showtime_list:
                    # Yesterday's fetch carries yesterday's screenings too.
                    if not st_entry.date or st_entry.date < today_iso:
                        continue
                    entries.append({
                        "cinema_name": st_entry.cinema_name,
                        "times": st_entry.times,
                        "day": st_entry.day,
                        "date": st_entry.date,
                    })

        if not entries:
            if usable:
                empty_note = (
                    f"Not playing at {self._theater_list_text()} this week"
                )
            elif cache.date:
                empty_note = f"Showtimes not available (last fetched {cache.date})"
            else:
                empty_note = "No showtime data available"
            return {"entries": [], "note": empty_note}

        result: dict = {"entries": entries}
        if note:
            result["stale"] = True
            result["note"] = note
        return result

    # ------------------------------------------------------------------
    # Poster management
    # ------------------------------------------------------------------

    def _sync_posters(self) -> None:
        """Trigger the shell_command that rsync/copies posters to www."""
        self.call_service(f"shell_command/{self._poster_sync_shell_command}")

    def _cleanup_stale_posters(self) -> None:
        """Delete poster files not referenced by any active category item."""
        active_posters: set = set()
        for items in self._categories.values():
            for item in items:
                if item.local_poster:
                    active_posters.add(item.local_poster)

        try:
            for fname in os.listdir(self._poster_dir):
                if fname not in active_posters:
                    fpath = os.path.join(self._poster_dir, fname)
                    try:
                        os.remove(fpath)
                        self.log(f"Removed stale poster: {fname}", level="DEBUG")
                    except OSError as exc:
                        self.log(
                            f"Failed to remove stale poster {fname}: {exc!r}",
                            level="WARNING",
                        )
            self._sync_posters()
        except OSError as exc:
            self.log(f"Failed to list poster dir: {exc!r}", level="ERROR")
