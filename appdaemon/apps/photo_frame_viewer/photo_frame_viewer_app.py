from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Optional

# AppDaemon only adds `appdaemon/apps` to sys.path. Our shared libraries
# live at `appdaemon/providers`, so add the AppDaemon root directory.
sys.path.append(str(Path(__file__).resolve().parents[2]))

import hassapi as hass

from photo_frame_viewer.gen_helpers import (
    basename,
    build_label_maps,
    compute_fingerprint,
    gen_path_to_local_url,
    parse_gen_id_from_url,
    source_paths_to_gen_paths,
)
from providers.ha_provisioner.local_file_check import (
    DEFAULT_TIMEOUT_S as PROBE_TIMEOUT_S,
    STATUS_UNREACHABLE,
    local_file_status,
)
from providers.late_start import LateStart, read_saved, write_saved
from providers.secrets import resolve_arg_secret


def _as_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return bool(value)


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except Exception:
        return default


class PhotoFrameViewerApp(hass.Hass):
    """Photo frame viewer with generation-based atomic batch swap.

    Discovers available images by scanning ``source_dir`` directly via
    ``os.listdir()`` (AppDaemon has filesystem access to ``/media/``),
    copies them into a versioned "generation" directory under
    ``/config/www/photo-frame/live/<gen>/`` via HA ``shell_command``
    services, and keeps a dashboard ``input_select`` + virtual sensor
    in sync.

    State (pause, interval, image URL, cache-bust) is published on a
    virtual sensor ``sensor.<prefix>_photo_frame_status``.  An
    ``input_select.<prefix>_photo_frame_image`` helper is auto-provisioned
    for the image picker.  A relay script
    ``script.<prefix>_photo_frame_relay`` is provisioned to allow the
    Lovelace card to send commands without admin privileges.
    """

    IMAGE_EXTENSIONS: frozenset[str] = frozenset(
        {".jpg", ".jpeg", ".png", ".gif", ".webp"}
    )

    # A generation id far beyond anything a real deployment reaches.  A larger
    # persisted value is corruption, not state worth honouring — accepting it
    # would poison the counter permanently.
    MAX_SANE_GEN_ID: int = 1_000_000_000

    # Fixed slack on top of the *derived* watchdog margin — see
    # _stage_watchdog_delay_s().  This absorbs scheduling jitter only; the
    # parts that scale with configuration are computed, not constant.
    STAGE_WATCHDOG_SLACK_S: float = 5.0

    DEFAULTS: dict[str, Any] = {
        "source_dir": "/media/immich-photos",
        "ha_local_url_base": "/local/photo-frame/live",
        "stage_shell_command": "photo_frame_stage_gen",
        "cleanup_shell_command": "photo_frame_cleanup_gen",
        "source_poll_interval_s": 30,
        "stage_settle_delay_s": 3,
        "stage_verify_interval_s": 5,
        "stage_verify_timeout_s": 240,
        "fallback_image_path": "/config/www/immich-album/no-image.jpg",
        "options_max": 100,
        "refresh_options_every_s": 60,
        "auto_cycle": True,
        "reset_timer_on_manual_nav": True,
        "default_interval_s": 10,
        "pause_auto_resume_s": 600,
    }

    # Process-global ownership, keyed by entity_prefix.  Every AppDaemon
    # reload (notably on each HA-websocket reconnect) constructs a NEW
    # instance, but the previous instance's self-rescheduling run_in() tick
    # chain keeps it alive and driving.  Multiple live instances then fight
    # over the one shared input_select/sensor — each on its own generation —
    # which makes the slideshow "skip around".  The most-recently-initialized
    # instance for a given prefix becomes the sole owner; older (zombie)
    # instances detect they are no longer the owner and stop driving (and stop
    # rescheduling, so their tick chains die).  Keyed by prefix so legitimate
    # multi-display setups (distinct prefixes) each keep their own owner.
    _instance_counter: int = 0
    _active_by_prefix: dict[str, int] = {}

    # ------------------------------------------------------------------
    # Initialization
    # ------------------------------------------------------------------

    def initialize(self) -> None:
        cfg = {**self.DEFAULTS, **(self.args or {})}

        self.source_dir: str = str(cfg["source_dir"])
        self.ha_source_dir: str = str(cfg.get("ha_source_dir") or cfg["source_dir"])
        self.ha_local_url_base: str = str(cfg["ha_local_url_base"]).rstrip("/")
        self.stage_shell_command: str = str(cfg["stage_shell_command"])
        self.cleanup_shell_command: str = str(cfg["cleanup_shell_command"])
        self.source_poll_interval_s: float = max(5.0, float(cfg["source_poll_interval_s"]))
        self.stage_settle_delay_s: float = max(1.0, float(cfg["stage_settle_delay_s"]))
        # Staging verification: how often to re-probe HA for the staged gen,
        # and how long to keep probing before declaring the stage a failure.
        self.stage_verify_interval_s: float = max(
            1.0, _safe_float(cfg.get("stage_verify_interval_s"), 5.0)
        )
        self.stage_verify_timeout_s: float = max(
            self.stage_settle_delay_s,
            _safe_float(cfg.get("stage_verify_timeout_s"), 240.0),
        )
        # TODO: fallback_image_path currently points into source_dir (immich-photos), which
        # immich_fetcher clears on every run. The image will never exist; we show broken image
        # instead of a fallback. Move to a dir the fetcher doesn't touch (e.g. state_dir) or
        # have immich_fetcher preserve it.
        self.fallback_image_path: str = str(cfg["fallback_image_path"])
        self.options_max: int = max(1, int(cfg["options_max"]))
        self.refresh_options_every_s: float = max(10.0, float(cfg["refresh_options_every_s"]))
        self.auto_cycle: bool = _as_bool(cfg["auto_cycle"], True)
        self.reset_timer_on_manual_nav: bool = _as_bool(cfg["reset_timer_on_manual_nav"], True)
        self.pause_auto_resume_s: float = max(
            0.0, _safe_float(cfg.get("pause_auto_resume_s"), 600.0)
        )

        # Entity prefix — derives entity IDs for all provisioned entities.
        self._entity_prefix: str = self._derive_entity_prefix(cfg)

        # Claim sole ownership for this prefix.  Any previously-constructed
        # instance for the same prefix is now a zombie and will self-disable
        # on its next callback (see _is_active_owner / the callback guards).
        type(self)._instance_counter += 1
        self._instance_seq: int = type(self)._instance_counter
        type(self)._active_by_prefix[self._entity_prefix] = self._instance_seq
        self.log(
            f"PhotoFrameViewerApp: instance seq={self._instance_seq} "
            f"claimed owner for prefix={self._entity_prefix!r}",
            level="INFO",
        )

        # State persistence directory
        state_dir_default = f"/media/photo-frame-viewer/{self._entity_prefix}"
        self._state_dir: str = str(cfg.get("state_dir") or state_dir_default)
        self._state_file: str = os.path.join(self._state_dir, "state.json")

        # Derived entity IDs
        self.picker_entity_id: str = str(
            cfg.get("picker_entity_id")
            or f"input_select.{self._entity_prefix}_photo_frame_image"
        )
        self._sensor_entity_id: str = f"sensor.{self._entity_prefix}_photo_frame_status"
        self._relay_script_id: str = f"{self._entity_prefix}_photo_frame_relay"
        self._command_event: str = f"{self._entity_prefix}_photo_frame_command"

        # Internal state (replaces input_boolean and input_number helpers)
        self._paused: bool = False
        self._default_interval_s: float = float(cfg.get("default_interval_s", 10))
        self._cache_bust: str = "0"
        self._pause_auto_resume_handle: Optional[Any] = None
        self._pause_auto_resume_deadline: Optional[float] = None

        # Filter name of the batch currently being displayed.  Updated only
        # when the viewer *actually* swaps to a new generation, not when the
        # fetcher finishes downloading (which races ahead of the viewer).
        # Recovered from sensor (primary) or state file (backup) on startup.
        self._displaying_filter_name: str = ""

        # Slideshow timer
        self._timer_handle: Optional[Any] = None
        self._periodic_handle: Optional[Any] = None
        self._poll_handle: Optional[Any] = None

        # Label maps (current live generation)
        self._label_to_path: dict[str, str] = {}
        self._path_to_label: dict[str, str] = {}
        self._last_published_local_url: Optional[str] = None
        self._last_published_source_path: Optional[str] = None

        # Generation state
        self._current_gen_id: Optional[str] = None
        self._current_fingerprint: Optional[str] = None
        self._next_gen_counter: int = 1
        self._staging_in_progress: bool = False

        # In-flight staging context.  A generation is *never* promoted to
        # pending until HA is verifiably serving it (see _on_stage_verify):
        # HA kills shell_commands at 60s, so the service call returning tells
        # us nothing about whether the atomic `mv` into the gen directory
        # actually happened.
        self._staging_gen_id: Optional[str] = None
        self._staging_source_paths: list[str] = []
        self._staging_fingerprint: Optional[str] = None
        self._staging_started_at: Optional[float] = None
        self._staging_verify_url_path: str = ""
        self._staging_checks: int = 0
        # Last HTTP status HA answered for the in-flight generation's probe
        # (``None`` until the first result arrives).  What makes the difference
        # between "the copy has not landed yet" (404, self-healing) and
        # "ha_url is wrong or HA is down" (a redirect, or STATUS_UNREACHABLE —
        # never self-healing) legible in the give-up WARNING.
        self._staging_last_status: Optional[int] = None
        # Album title snapshotted for the generation being staged.  Kept apart
        # from _staged_filter_name (which means "title for the NEXT stage")
        # because the verification window can run for minutes while fresh
        # batch_ready events keep arriving.
        self._staging_filter_name: str = ""
        self._verify_handle: Optional[Any] = None
        self._watchdog_handle: Optional[Any] = None

        # Pending generation (staged but not yet displayed)
        self._pending_gen_id: Optional[str] = None
        self._pending_labels: list[str] = []
        self._pending_label_to_path: dict[str, str] = {}
        self._pending_path_to_label: dict[str, str] = {}
        self._pending_fingerprint: Optional[str] = None
        self._pending_filter_name: str = ""

        # Filter name received from the most recent batch_ready event,
        # consumed when the staging flow captures it for the pending gen.
        self._staged_filter_name: str = ""

        # Labels we expect back from HA state-change echoes after programmatic
        # picker updates.  Each entry maps label -> monotonic deadline.  An
        # echo whose new_label is present in this dict is absorbed and the
        # entry removed.  Multiple in-flight programmatic publishes can occur
        # back-to-back (e.g. set_options + select_option during a gen swap,
        # or stacked timers during a transient cascade) — a single-slot
        # tracker would lose all but the latest target and misclassify
        # earlier echoes as manual navigation.
        self._programmatic_targets: dict[str, float] = {}

        # Monotonically increasing epoch bumped by every _schedule_next.
        # Each scheduled _on_tick captures the epoch at schedule time; on
        # fire, the callback bails if its captured epoch no longer matches.
        # Defeats stale-timer cascades when cancel_timer races or fails.
        self._tick_epoch: int = 0
        # TTL for programmatic echo absorption.  HA state-change round-trips
        # under load have been observed at >1s; 5s gives generous headroom
        # without persisting stale entries indefinitely.
        self._programmatic_target_ttl_s: float = 5.0

        # Base URL used to verify that HA is actually serving a staged
        # generation.  Resolved once — resolve_arg_secret() raises when a
        # *_env key points at an unset variable, which must not break init.
        try:
            self._ha_url: str = str(
                resolve_arg_secret(self.args, "ha_url", default="") or ""
            ).strip().rstrip("/")
        except Exception as exc:
            self._ha_url = ""
            self.log(
                f"PhotoFrameViewerApp: could not resolve ha_url ({exc}) — "
                f"staging verification disabled",
                level="WARNING",
            )
        self._stage_verification_enabled: bool = bool(self._ha_url)

        self.log(
            f"PhotoFrameViewerApp init "
            f"prefix={self._entity_prefix} "
            f"source_dir={self.source_dir} "
            f"ha_source_dir={self.ha_source_dir} "
            f"ha_local_url_base={self.ha_local_url_base} "
            f"picker={self.picker_entity_id} "
            f"sensor={self._sensor_entity_id} "
            f"stage_verify={self._stage_verification_enabled} "
            f"stage_verify_interval_s={self.stage_verify_interval_s} "
            f"stage_verify_timeout_s={self.stage_verify_timeout_s}",
            level="INFO",
        )

        # One-time warning (not per generation) so legacy/dev configs without
        # an HA URL are obvious in the log without becoming noise.
        if not self._stage_verification_enabled:
            self.log(
                "PhotoFrameViewerApp: no ha_url configured — staging "
                "verification is DISABLED; generations are assumed staged "
                f"after stage_settle_delay_s={self.stage_settle_delay_s}s "
                "(a failed stage will publish broken image URLs)",
                level="WARNING",
            )

        # Both wait until the saved settings are there. What the card asked for meanwhile is saved
        # however late; a turn of the pictures is not made up for.
        self._late = LateStart(self)

        # React to fetcher batch-ready events for faster detection.
        self.listen_event(self._late.holds(self._on_batch_ready), "immich_fetcher_batch_ready")

        # Relay command listener — card sends commands via script that fires this event.
        self.listen_event(
            self._late.holds(self._on_command, settings={"set_interval", "set_pause_auto_resume"}),
            self._command_event,
        )

        self._late.when_read(self._read_runtime_state, self._use_runtime_state, self._async_startup)

    def _use_runtime_state(self, saved: dict[str, Any]) -> None:
        """Go on with the saved settings, in the app's own thread: from here on it reads the photo folder."""
        self._saved = saved
        self._interval: float = self._load_interval(self._default_interval_s)
        self.pause_auto_resume_s = self._load_pause_auto_resume(self.pause_auto_resume_s)
        self._displaying_filter_name = self._load_displaying_filter_name()

        # Recover generation counter from previously published virtual sensor
        self._recover_gen_from_sensor()

        # Generation ids must be unique across AppDaemon reloads.  The counter
        # is seeded from the *displayed* generation, and initialize() always
        # re-stages — so two instances coming up while a stage is still in
        # flight would each hand out the same id.  With detached HA-side
        # workers the loser's cleanup can then delete a directory the winner
        # already verified and promoted, and a reused id can make the probe
        # return 200 from a leftover directory holding the previous album.
        # The persisted counter is advanced at allocation time, so a reload
        # reads a value beyond anything currently in flight.
        recovered_next_gen = self._next_gen_counter
        persisted_next_gen = self._load_next_gen(recovered_next_gen)
        self._next_gen_counter = max(recovered_next_gen, persisted_next_gen)
        if persisted_next_gen > recovered_next_gen:
            next_gen_source = "persisted"
        elif recovered_next_gen > persisted_next_gen:
            next_gen_source = "sensor"
        else:
            next_gen_source = "agree"
        self.log(
            f"PhotoFrameViewerApp: next_gen={self._next_gen_counter} "
            f"(sensor={recovered_next_gen} persisted={persisted_next_gen} "
            f"source={next_gen_source})",
            level="INFO",
        )

        # Watch picker selection (manual nav or auto-advance echo).
        self.listen_state(self._on_picker_change, self.picker_entity_id)

        # Poll source directory for changes periodically.
        self._poll_handle = self.run_every(
            self._poll_for_changes_cb,
            self.datetime(),
            self.source_poll_interval_s,
        )

        # Kick off: always stage on startup to guarantee files exist on HA.
        # If we recovered a gen, populate the picker first so the dashboard
        # has *something* while the new gen stages.
        if self._current_gen_id is not None:
            self._refresh_picker_from_current_gen(reason="init")
            self._publish_selected_local_url(self._picker_value(), reason="init")
            self._current_fingerprint = None  # force re-stage
        self._poll_for_changes(reason="init")

        self._sync_timer(reason="init")

    # ------------------------------------------------------------------
    # Ownership + teardown
    # ------------------------------------------------------------------

    def _is_active_owner(self) -> bool:
        """True if this instance is the current owner for its prefix.

        Stale (zombie) instances left over from AppDaemon reloads return
        False and disable their drivers so only the newest instance drives
        the shared input_select/sensor.
        """
        return (
            getattr(self, "_instance_seq", -1)
            == type(self)._active_by_prefix.get(self._entity_prefix)
        )

    def terminate(self) -> None:
        """Cancel timers on reload/teardown so this instance stops driving.

        AppDaemon calls this on reload.  Even when it doesn't (observed: some
        reload paths re-init without terminating), the ownership guard in the
        callbacks ensures a stale instance disables itself; cancelling here is
        the clean path that stops the tick chain immediately.
        """
        for attr in (
            "_timer_handle",
            "_poll_handle",
            "_periodic_handle",
            "_pause_auto_resume_handle",
            "_verify_handle",
            "_watchdog_handle",
        ):
            handle = getattr(self, attr, None)
            setattr(self, attr, None)
            if handle is None:
                continue
            try:
                if self.timer_running(handle):
                    self.cancel_timer(handle)
            except Exception:
                pass
        # A verification window may have been open; never leave the staging
        # latch set on a torn-down instance.
        self._staging_in_progress = False
        self.log(
            f"PhotoFrameViewerApp: terminate() seq={getattr(self, '_instance_seq', None)} "
            f"prefix={getattr(self, '_entity_prefix', None)!r}",
            level="INFO",
        )

    # ------------------------------------------------------------------
    # Entity prefix derivation
    # ------------------------------------------------------------------

    def _derive_entity_prefix(self, cfg: dict) -> str:
        """Derive entity prefix from config or app instance name.

        Priority:
          1. ``entity_prefix`` key in apps.yaml
          2. Suffix after ``photo_frame_viewer_`` in the app instance name
          3. Fallback: ``wall_display``
        """
        explicit = cfg.get("entity_prefix")
        if explicit:
            return str(explicit)

        try:
            app_name = str(self.name) if hasattr(self, "name") else ""
        except Exception:
            app_name = ""

        marker = "photo_frame_viewer_"
        if marker in app_name:
            suffix = app_name[app_name.index(marker) + len(marker):]
            if suffix:
                return suffix

        return "wall_display"

    # ------------------------------------------------------------------
    # Interval persistence
    # ------------------------------------------------------------------

    def _read_runtime_state(self) -> dict[str, Any]:
        """The runtime settings from the state file; empty when none were saved yet."""

        def parse(text: str) -> dict[str, Any]:
            data = json.loads(text)
            if not isinstance(data, dict):
                raise TypeError(f"expected an object, not {type(data).__name__}")
            return data

        return read_saved(self._state_file, lambda text: self.log(text, level="ERROR"), parse) or {}

    def _load_interval(self, default: float) -> float:
        """Load persisted interval from state file, or return default."""
        val = _safe_float(self._saved.get("interval_seconds", default), default)
        if val > 0:
            return max(1.0, val)
        return max(1.0, default)

    def _load_pause_auto_resume(self, default: float) -> float:
        """Load persisted auto-resume seconds from state file, or return default."""
        return max(0.0, _safe_float(self._saved.get("pause_auto_resume_s", default), default))

    def _load_displaying_filter_name(self) -> str:
        """Load persisted filter name from state file, or return empty string."""
        return str(self._saved.get("displaying_filter_name", "") or "").strip()

    def _load_next_gen(self, default: int) -> int:
        """Load the persisted next generation id, or return *default*.

        Never raises.  A missing, non-integer, negative or absurd value falls
        back to *default* (the id recovered from the sensor) — honouring a
        corrupt value would poison the counter permanently.
        """
        raw = self._saved.get("next_gen")
        if raw is None:
            return default
        try:
            value = int(raw)
        except (TypeError, ValueError):
            self.log(
                f"PhotoFrameViewerApp: ignoring non-integer persisted "
                f"next_gen={raw!r}, using {default}",
                level="WARNING",
            )
            return default
        if value < 1 or value > self.MAX_SANE_GEN_ID:
            self.log(
                f"PhotoFrameViewerApp: ignoring out-of-range persisted "
                f"next_gen={value}, using {default}",
                level="WARNING",
            )
            return default
        return value

    def _save_runtime_state(self) -> None:
        """Persist runtime settings to state file."""
        try:
            write_saved(
                self._state_file,
                # The whole document is rebuilt from live fields on every save,
                # so every writer (interval, auto-resume, filter name, the
                # generation counter) preserves the others' values.
                json.dumps({
                    "interval_seconds": self._interval,
                    "pause_auto_resume_s": self.pause_auto_resume_s,
                    "displaying_filter_name": self._displaying_filter_name,
                    "next_gen": self._next_gen_counter,
                }),
            )
            self.log(
                "PhotoFrameViewerApp: runtime state persisted "
                f"(interval={self._interval}s pause_auto_resume_s={self.pause_auto_resume_s}s "
                f"filter={self._displaying_filter_name!r} "
                f"next_gen={self._next_gen_counter})",
                level="DEBUG",
            )
        except Exception as exc:
            self.log(
                f"PhotoFrameViewerApp: failed to save runtime state: {exc}",
                level="ERROR",
            )

    # ------------------------------------------------------------------
    # Recovery
    # ------------------------------------------------------------------

    def _recover_gen_from_sensor(self) -> None:
        """On startup, recover the generation counter and filter name from the existing virtual sensor."""
        try:
            state = self.get_state(self._sensor_entity_id, attribute="all")
            if not isinstance(state, dict):
                return
            attrs = state.get("attributes", {})
            raw = str(attrs.get("image_url", "")).strip()
        except Exception:
            return

        if not raw:
            return

        gen = parse_gen_id_from_url(raw, self.ha_local_url_base)
        if gen is not None:
            gen_int = int(gen)
            self._current_gen_id = gen
            self._next_gen_counter = gen_int + 1
            self._last_published_local_url = raw

            # Recover the filter name so the card title stays correct
            # across restarts (without this, the card falls back to the
            # fetcher's last_fetch_filter which may already point to the
            # next filter in the rotation).
            recovered_filter = str(attrs.get("displaying_filter_name", "") or "").strip()
            if recovered_filter:
                self._displaying_filter_name = recovered_filter

            self.log(
                f"PhotoFrameViewerApp: recovered gen={gen} from sensor url={raw!r}, "
                f"next_counter={self._next_gen_counter} "
                f"filter={self._displaying_filter_name!r}",
                level="INFO",
            )

    # ------------------------------------------------------------------
    # Startup + provisioning
    # ------------------------------------------------------------------

    async def _async_startup(self) -> None:
        """Provision entities, then publish initial sensor state."""
        await self._provision_entities()
        self._publish_sensor_state()

    async def _provision_entities(self) -> None:
        """Provision relay script and input_select via ha_provisioner."""
        ha_url = str(resolve_arg_secret(self.args, "ha_url", default=""))
        ha_token_env = self.args.get("ha_token_env")
        if not ha_url or not ha_token_env:
            self.log(
                "ha_url / ha_token_env not configured — skipping entity provisioning",
                level="WARNING",
            )
            return

        from providers.ha_provisioner import HAProvisioner

        prov = HAProvisioner(ha_url=ha_url, ha_token_env=ha_token_env)

        # Provision relay script
        try:
            prefix_title = self._entity_prefix.replace("_", " ").title()
            created = await prov.ensure_script(
                self._relay_script_id,
                {
                    "alias": f"{prefix_title} Photo Frame Relay",
                    "description": "Relays dashboard commands to AppDaemon",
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
                    "sequence": [
                        {
                            "event": self._command_event,
                            "event_data": {
                                "command": "{{ command }}",
                                "payload": "{{ payload | default('{}') }}",
                            },
                        }
                    ],
                },
            )
            if created:
                self.log(
                    f"Relay script created: script.{self._relay_script_id}",
                    level="INFO",
                )
            else:
                self.log(
                    f"Relay script already exists: script.{self._relay_script_id}",
                    level="DEBUG",
                )
        except Exception as exc:
            self.log(
                f"PhotoFrameViewerApp: failed to provision relay script: {exc}",
                level="ERROR",
            )

        # Provision input_select picker helper
        try:
            picker_name = (
                f"{self._entity_prefix.replace('_', ' ').title()} Photo Frame Image"
            )
            created = await prov.ensure_helper("input_select", picker_name)
            if created:
                self.log(
                    f"Picker helper created: {self.picker_entity_id}",
                    level="INFO",
                )
            else:
                self.log(
                    f"Picker helper already exists: {self.picker_entity_id}",
                    level="DEBUG",
                )
        except Exception as exc:
            self.log(
                f"PhotoFrameViewerApp: failed to provision picker helper: {exc}",
                level="ERROR",
            )

    # ------------------------------------------------------------------
    # Virtual sensor publishing
    # ------------------------------------------------------------------

    def _publish_sensor_state(self) -> None:
        """Publish the virtual status sensor with all state as attributes."""
        status = "paused" if self._paused else "playing"
        self.set_state(
            self._sensor_entity_id,
            state=status,
            attributes={
                "image_url": self._last_published_local_url or "",
                "cache_bust": self._cache_bust,
                "paused": "true" if self._paused else "false",
                "interval_seconds": self._interval,
                "pause_auto_resume_s": self.pause_auto_resume_s,
                "pause_resume_at": self._pause_auto_resume_deadline,
                "current_gen": self._current_gen_id or "",
                "displaying_filter_name": self._displaying_filter_name,
                "friendly_name": f"{self._entity_prefix.replace('_', ' ').title()} Photo Frame",
            },
        )

    def _version_token_for_path(self, path: str) -> str:
        candidate = str(path or "").strip()
        if not candidate:
            return "0"
        try:
            return str(int(os.path.getmtime(candidate)))
        except Exception:
            return "0"

    # ------------------------------------------------------------------
    # Relay command handler
    # ------------------------------------------------------------------

    def _on_command(self, event_name: str, data: dict, kwargs: Any) -> None:
        """Route relay commands from the dashboard card."""
        if not self._is_active_owner():
            return
        cmd = data.get("command")
        raw = data.get("payload", "{}")
        try:
            payload = json.loads(raw) if isinstance(raw, str) else (raw or {})
        except (json.JSONDecodeError, TypeError):
            self.log(
                f"PhotoFrameViewerApp: invalid command payload: {raw!r}",
                level="WARNING",
            )
            return

        if cmd == "toggle_pause":
            self._handle_toggle_pause()
        elif cmd == "set_interval":
            self._handle_set_interval(payload)
        elif cmd == "set_pause_auto_resume":
            self._handle_set_pause_auto_resume(payload)
        elif cmd == "next":
            self._handle_next()
        elif cmd == "previous":
            self._handle_previous()
        elif cmd == "select":
            self._handle_select(payload)
        else:
            self.log(
                f"PhotoFrameViewerApp: unknown command: {cmd!r}",
                level="WARNING",
            )

    def _handle_toggle_pause(self) -> None:
        self._set_paused(not self._paused, reason="toggle_pause")

    def _set_paused(self, paused: bool, *, reason: str) -> None:
        self._paused = paused
        if paused:
            self._schedule_pause_auto_resume(reason=reason)
        else:
            self._cancel_pause_auto_resume()
        self.log(
            f"PhotoFrameViewerApp: paused={self._paused} reason={reason}",
            level="INFO",
        )
        self._sync_timer(reason=reason)
        self._publish_sensor_state()

    def _cancel_pause_auto_resume(self) -> None:
        handle = self._pause_auto_resume_handle
        self._pause_auto_resume_handle = None
        self._pause_auto_resume_deadline = None
        if handle is None:
            return
        try:
            if self.timer_running(handle):
                self.cancel_timer(handle)
        except Exception:
            pass

    def _schedule_pause_auto_resume(self, *, reason: str) -> None:
        self._cancel_pause_auto_resume()
        timeout = self.pause_auto_resume_s
        if timeout <= 0:
            return
        self._pause_auto_resume_deadline = time.time() + timeout
        self._pause_auto_resume_handle = self.run_in(
            self._handle_pause_auto_resume,
            timeout,
        )
        self.log(
            f"PhotoFrameViewerApp: auto-resume scheduled in {timeout:.1f}s "
            f"reason={reason}",
            level="INFO",
        )

    def _handle_pause_auto_resume(self, kwargs: Any) -> None:
        self._pause_auto_resume_handle = None
        self._pause_auto_resume_deadline = None
        if not self._is_active_owner():
            return
        if not self._paused:
            return
        self._set_paused(False, reason="auto_resume")

    def _handle_set_interval(self, payload: dict) -> None:
        raw = payload.get("seconds")
        try:
            seconds = float(raw)
        except (TypeError, ValueError):
            self.log(
                f"PhotoFrameViewerApp: set_interval invalid value: {raw!r}",
                level="WARNING",
            )
            return
        if seconds <= 0:
            self.log(
                f"PhotoFrameViewerApp: set_interval non-positive value: {seconds}",
                level="WARNING",
            )
            return
        self._interval = max(1.0, seconds)
        self._save_runtime_state()
        self.log(
            f"PhotoFrameViewerApp: interval={self._interval}s via relay",
            level="INFO",
        )
        self._sync_timer(reason="set_interval")
        self._publish_sensor_state()

    def _handle_set_pause_auto_resume(self, payload: dict) -> None:
        raw = payload.get("seconds", 0)
        seconds = _safe_float(raw, -1.0)
        if seconds < 0:
            self.log(
                f"PhotoFrameViewerApp: set_pause_auto_resume invalid value: {raw!r}",
                level="WARNING",
            )
            return
        self.pause_auto_resume_s = max(0.0, seconds)
        self._save_runtime_state()
        if self._paused:
            self._schedule_pause_auto_resume(reason="set_pause_auto_resume")
        else:
            self._cancel_pause_auto_resume()
        self.log(
            f"PhotoFrameViewerApp: pause_auto_resume_s={self.pause_auto_resume_s}s via relay",
            level="INFO",
        )
        self._publish_sensor_state()

    def _handle_next(self) -> None:
        self.call_service(
            "input_select/select_next",
            entity_id=self.picker_entity_id,
            cycle=True,
        )

    def _handle_previous(self) -> None:
        self.call_service(
            "input_select/select_previous",
            entity_id=self.picker_entity_id,
            cycle=True,
        )

    def _handle_select(self, payload: dict) -> None:
        image = payload.get("image", "")
        if image:
            self.call_service(
                "input_select/select_option",
                entity_id=self.picker_entity_id,
                option=image,
            )

    # ------------------------------------------------------------------
    # Source reading
    # ------------------------------------------------------------------

    def _read_source_file_list(self) -> list[str]:
        """Read the source file list by scanning source_dir on disk.

        AppDaemon has direct filesystem access to /media/ so we can
        use os.listdir() instead of relying on an HA folder sensor.
        """
        try:
            entries = os.listdir(self.source_dir)
        except FileNotFoundError:
            self.log(
                f"PhotoFrameViewerApp: source_dir not found: {self.source_dir}",
                level="WARNING",
            )
            return []
        except OSError as exc:
            self.log(
                f"PhotoFrameViewerApp: error reading source_dir: {exc}",
                level="WARNING",
            )
            return []

        out: list[str] = []
        for name in sorted(entries):
            ext = os.path.splitext(name)[1].lower()
            if ext in self.IMAGE_EXTENSIONS:
                out.append(os.path.join(self.source_dir, name))
        return out[: self.options_max]

    @staticmethod
    def _stat_files(paths: list[str]) -> dict[str, tuple[int, float]]:
        """Return {path: (size_bytes, mtime)} for each path that exists."""
        stats: dict[str, tuple[int, float]] = {}
        for p in paths:
            try:
                st = os.stat(p)
                stats[p] = (st.st_size, st.st_mtime)
            except OSError:
                pass
        return stats

    # ------------------------------------------------------------------
    # Change detection + staging
    # ------------------------------------------------------------------

    def _poll_for_changes(
        self,
        *,
        reason: str,
        precomputed: Optional[tuple[list[str], str]] = None,
    ) -> None:
        """Check for source changes and trigger staging if needed.

        *precomputed* lets a caller that has already scanned and hashed the
        source directory (``_on_batch_ready``) hand the result over instead of
        paying for a second scan.
        """
        # Ownership guard.  Every caller already guards, but this is the single
        # funnel into _stage_new_generation — which allocates and persists a
        # generation id — and a zombie instance from an older reload doing that
        # is exactly how two instances ended up staging the same gen.
        if not self._is_active_owner():
            self.log(
                f"PhotoFrameViewerApp: stale instance seq="
                f"{getattr(self, '_instance_seq', None)}; skipping poll "
                f"reason={reason}",
                level="DEBUG",
            )
            return

        if precomputed is not None:
            source_paths, fp = precomputed
        else:
            source_paths = self._read_source_file_list()
            if not source_paths:
                self.log(
                    "PhotoFrameViewerApp: source file list empty, skipping poll",
                    level="DEBUG",
                )
                return
            fp = compute_fingerprint(
                source_paths, file_stats=self._stat_files(source_paths)
            )
        if fp == self._current_fingerprint and self._current_gen_id is not None:
            return  # No change

        # Source already matches the pending gen — no need to re-stage.
        # Without this, the periodic poll sees a fingerprint that differs from
        # _current_fingerprint (which only updates on finalization) and triggers
        # a redundant re-stage that replaces the pending gen and loses its
        # filter name, causing a title/image mismatch on the card.
        if self._pending_fingerprint is not None and fp == self._pending_fingerprint:
            return

        if self._staging_in_progress:
            self.log("PhotoFrameViewerApp: staging already in progress, skipping", level="DEBUG")
            return

        self.log(
            f"PhotoFrameViewerApp: source changed (reason={reason}) "
            f"old_fp={self._current_fingerprint!r} new_fp={fp[:12]}... "
            f"files={len(source_paths)}",
            level="INFO",
        )
        self._stage_new_generation(source_paths, fp)

    def _stage_new_generation(self, source_paths: list[str], fingerprint: str) -> None:
        """Ask HA to stage a new generation, then verify it over HTTP.

        The shell_command's return value is deliberately NOT the source of
        truth.  HA kills shell_commands at 60s; when the NFS source stalls
        mid-copy the shell dies before the atomic ``mv``, so the generation
        directory never appears even though the service call "completed".
        Publishing on that signal is what put broken images on the wall
        display.  Instead we poll the exact URL the card will load until HA
        serves it (or we give up and let the next poll re-stage).
        """
        gen_id = str(self._next_gen_counter)
        self._next_gen_counter += 1
        # Persist the advanced counter BEFORE asking HA to stage anything: an
        # AppDaemon reload that lands mid-stage must read a value beyond the id
        # now in flight, or it hands the same id out again.  _save_runtime_state
        # logs and swallows its own failures, so a write error degrades to
        # "ids may collide after a reload" instead of blocking the slideshow.
        self._save_runtime_state()
        self._cancel_verify_timer()
        self._cancel_watchdog()
        self._staging_in_progress = True

        # If there's an existing pending gen that was never adopted, clean it up
        if self._pending_gen_id is not None:
            old_pending = self._pending_gen_id
            # Carry forward the filter name so it survives re-staging.  The
            # original batch_ready's title was snapshotted at stage time and
            # settled into _pending_filter_name; without this carry-forward a
            # re-stage (e.g. from an mtime change) would lose it and the card
            # title would go stale.  It feeds _staged_filter_name so that the
            # snapshot below picks it up — and is skipped when a newer batch
            # has already claimed the slot, since that title is more current.
            if self._pending_filter_name and not self._staged_filter_name:
                self._staged_filter_name = self._pending_filter_name
            self._clear_pending()
            self.log(
                f"PhotoFrameViewerApp: replacing pending gen={old_pending} with gen={gen_id}",
                level="INFO",
            )
            self._call_cleanup(old_pending, reason="replace_pending")

        # Generations the HA-side prune must NOT delete.  A generation we
        # abandon can still be completed minutes later by the detached worker
        # (our cleanup ran while the directory did not exist yet), and nothing
        # would ever reclaim it — same class of orphan as the stale gens left
        # behind by earlier gen-counter epochs.  Each successful stage prunes
        # the OLDER generations it is not told to keep, which reclaims a
        # late-landed orphan on the next stage.
        #
        # Why this is safe: the latch means the current generation is in the
        # list and the one being staged is always kept by the script.  The
        # list alone is NOT enough, though - _abandon_staging releases the
        # latch while the abandoned generation's detached worker may still be
        # alive, so two workers can be queued on the HA-side lock with
        # different keep lists and flock gives waiters no ordering.  The
        # script therefore only ever prunes generations numbered LOWER than
        # the one it staged: a stale worker can never delete a generation
        # staged after it, whatever this list says.  That relies on gen ids
        # being monotonic, which _next_gen_counter guarantees within an
        # epoch; a higher-numbered leftover from an earlier epoch is simply
        # left alone.  The pending gen is included for completeness; in practice it
        # is None here because the block above already replaced (and cleaned
        # up) any pending generation this stage supersedes.
        keep_gens = self._build_keep_gens(self._current_gen_id, self._pending_gen_id)

        self.log(
            f"PhotoFrameViewerApp: staging gen={gen_id} from {self.source_dir} "
            f"({len(source_paths)} files) keep_gens={keep_gens!r}",
            level="INFO",
        )

        # Stash staging context BEFORE the service call so the verification
        # chain (and any re-entrant poll) sees a consistent view.
        self._staging_gen_id = gen_id
        self._staging_source_paths = source_paths
        self._staging_fingerprint = fingerprint
        self._staging_started_at = time.monotonic()
        self._staging_checks = 0
        self._staging_verify_url_path = gen_path_to_local_url(
            source_paths[0], self.ha_local_url_base, gen_id
        )
        # Snapshot the album title for THIS generation and hand
        # _staged_filter_name back to whatever batch arrives next.  Verification
        # can hold the latch for minutes, and _on_batch_ready keeps writing
        # _staged_filter_name throughout; without the snapshot this generation
        # would be published under the NEXT album's title.
        self._staging_filter_name = self._staged_filter_name
        self._staged_filter_name = ""

        # `callback=` makes AppDaemon fire-and-forget the service call
        # (adapi.call_service creates a task and returns immediately) instead
        # of pinning this app's worker thread for up to the 60s internal
        # function timeout — which used to starve the slideshow tick.
        # An HA-side script that predates keep_gens simply ignores the extra
        # service-data field; an app that predates it sends none and the
        # script then prunes nothing.  Both directions degrade safely.
        self.call_service(
            f"shell_command/{self.stage_shell_command}",
            callback=self._on_stage_service_result,
            source_dir=self.ha_source_dir,
            gen_id=gen_id,
            keep_gens=keep_gens,
        )

        self._verify_handle = self.run_in(
            self._on_stage_verify, self.stage_settle_delay_s, gen_id=gen_id
        )

        # Absolute-deadline backstop.  stage_verify_timeout_s is only evaluated
        # when a probe result arrives, so a verification chain that stops
        # responding (a lost run_in bounce, a cancelled task) would otherwise
        # hold the staging latch until AppDaemon restarts and block every
        # future stage.  Only armed when there is a chain to watch.
        if self._stage_verification_enabled:
            self._watchdog_handle = self.run_in(
                self._on_stage_watchdog,
                self._stage_watchdog_delay_s(),
                gen_id=gen_id,
            )

    def _stage_watchdog_delay_s(self) -> float:
        """When the absolute-deadline watchdog fires, derived from live config.

        The normal give-up path only runs when a probe *result* arrives.  The
        last probe can be scheduled as late as ``stage_verify_timeout_s`` and
        then take a full HEAD timeout to answer, so the watchdog has to sit
        beyond ``timeout + one re-check interval + one probe timeout``.

        A fixed margin only held at the default ``stage_verify_interval_s``.
        At, say, 30s the watchdog would fire first and abandon a *healthy*
        generation — cleaning up a directory the in-flight probe was about to
        see as 200, and logging a phantom "chain stopped responding".  Since
        the interval is a documented tunable with no clamp, the margin has to
        scale with it.
        """
        margin = (
            self.stage_verify_interval_s
            + PROBE_TIMEOUT_S
            + self.STAGE_WATCHDOG_SLACK_S
        )
        return self.stage_verify_timeout_s + margin

    @staticmethod
    def _build_keep_gens(*gen_ids: Optional[str]) -> str:
        """Space-separated generation ids for the HA-side prune's keep list.

        Digits only — the value is interpolated into a shell script (which
        also refuses a non-numeric keep list itself).  Blanks, duplicates and
        anything non-numeric are dropped; an empty result means "prune
        nothing", which is what the script does when the field is empty.
        """
        keep: list[str] = []
        for raw in gen_ids:
            candidate = str(raw or "").strip()
            if not candidate.isdigit():
                continue
            if candidate not in keep:
                keep.append(candidate)
        return " ".join(keep)

    def _on_shell_service_result(self, service: str, result: Any = None) -> None:
        """Completion callback for a fire-and-forget ``shell_command`` call.

        Runs on the event loop thread, so it must not touch HA state — it
        deliberately does nothing but log at DEBUG.  Nothing reads these
        results: the staging command's exit status is not trustworthy (see
        ``_stage_new_generation``, the HTTP probe is the truth) and the cleanup
        command's is uninteresting.  Passing a callback is what keeps the app's
        worker thread off the 60s internal-function timeout.
        """
        self.log(
            f"PhotoFrameViewerApp: shell_command/{service} returned {result!r}",
            level="DEBUG",
        )

    def _on_stage_service_result(self, result: Any = None) -> None:
        self._on_shell_service_result(self.stage_shell_command, result)

    def _on_cleanup_service_result(self, result: Any = None) -> None:
        self._on_shell_service_result(self.cleanup_shell_command, result)

    # ------------------------------------------------------------------
    # Staging verification
    # ------------------------------------------------------------------

    def _staging_elapsed_s(self) -> float:
        started = self._staging_started_at
        if started is None:
            return 0.0
        return max(0.0, time.monotonic() - started)

    def _cancel_verify_timer(self) -> None:
        handle = self._verify_handle
        self._verify_handle = None
        if handle is None:
            return
        try:
            if self.timer_running(handle):
                self.cancel_timer(handle)
        except Exception:
            pass

    def _cancel_watchdog(self) -> None:
        handle = self._watchdog_handle
        self._watchdog_handle = None
        if handle is None:
            return
        try:
            if self.timer_running(handle):
                self.cancel_timer(handle)
        except Exception:
            pass

    def _restore_staged_filter_name(self) -> None:
        """Hand this generation's album title back for the automatic retry.

        Only when no newer batch has claimed the slot: a batch_ready that
        arrived during the verification window describes a *newer* album and
        must win over the title of the generation we are giving up on.

        Must be called before ``_clear_staging_context()``, which drops the
        snapshot.
        """
        if self._staging_filter_name and not self._staged_filter_name:
            self._staged_filter_name = self._staging_filter_name

    def _clear_staging_context(self) -> None:
        """Release the staging latch and forget the in-flight generation."""
        self._cancel_verify_timer()
        self._cancel_watchdog()
        self._staging_in_progress = False
        self._staging_gen_id = None
        self._staging_source_paths = []
        self._staging_fingerprint = None
        self._staging_started_at = None
        self._staging_verify_url_path = ""
        self._staging_checks = 0
        self._staging_last_status = None
        self._staging_filter_name = ""

    def _on_stage_verify(self, kwargs: Any) -> None:
        """Timer callback: probe HA for the staged generation."""
        data = kwargs if isinstance(kwargs, dict) else {}
        gen_id = data.get("gen_id")

        if not self._is_active_owner():
            # Zombie instance left over from an AppDaemon reload — release the
            # latch and stop the verification chain.
            self._clear_staging_context()
            return

        if not gen_id or gen_id != self._staging_gen_id:
            # A newer generation superseded this one; the stale chain dies here.
            self.log(
                f"PhotoFrameViewerApp: ignoring stale stage verification for "
                f"gen={gen_id!r} (in-flight gen={self._staging_gen_id!r})",
                level="DEBUG",
            )
            # Leave _verify_handle alone: it belongs to the in-flight
            # generation, and dropping it here would stop
            # _cancel_verify_timer() from ever cancelling that timer.
            return

        # This timer is ours and has fired — only now is the handle spent.
        self._verify_handle = None

        if not self._stage_verification_enabled:
            # Legacy behaviour: no ha_url means we cannot verify anything, so
            # assume the settle delay was enough (warned about once at init).
            self._on_stage_settled({"gen_id": gen_id})
            return

        self.create_task(self._verify_stage_async(gen_id))

    async def _verify_stage_async(self, gen_id: str) -> None:
        """Run the HTTP probe off the app thread, then hand the result back.

        The result is bounced through ``run_in(..., 0)`` because everything in
        the settle path (``get_state``/``call_service``) must run on the app's
        worker thread, not the event loop.
        """
        status = STATUS_UNREACHABLE
        try:
            url_path = self._staging_verify_url_path
            if url_path:
                status = await local_file_status(self._ha_url, url_path)
        except Exception as exc:  # local_file_status swallows, belt and braces
            self.log(
                f"PhotoFrameViewerApp: stage verification probe failed for "
                f"gen={gen_id}: {exc!r}",
                level="WARNING",
            )
            status = STATUS_UNREACHABLE

        # The latch is released only by _on_stage_verify_result, so failing to
        # hand the result back would strand it: stage_verify_timeout_s is only
        # evaluated when a result arrives.  The watchdog armed in
        # _stage_new_generation is the backstop, but release here too so the
        # next poll can re-stage immediately instead of waiting it out.
        try:
            self.run_in(
                self._on_stage_verify_result, 0, gen_id=gen_id, status=int(status)
            )
        except Exception as exc:
            self.log(
                f"PhotoFrameViewerApp: could not hand back the stage "
                f"verification result for gen={gen_id}: {exc!r} — releasing the "
                f"staging latch so the next poll can re-stage",
                level="WARNING",
            )
            # Guard on the gen: a newer staging may already own the context.
            if gen_id == self._staging_gen_id:
                # A re-stage follows, so keep the album title like _abandon_staging.
                self._restore_staged_filter_name()
                self._clear_staging_context()

    def _on_stage_verify_result(self, kwargs: Any) -> None:
        """Act on one probe result: promote, re-probe, or give up."""
        data = kwargs if isinstance(kwargs, dict) else {}
        gen_id = data.get("gen_id")
        try:
            status = int(data.get("status"))
        except (TypeError, ValueError):
            status = STATUS_UNREACHABLE

        if not self._is_active_owner():
            self._clear_staging_context()
            return

        if not gen_id or gen_id != self._staging_gen_id:
            self.log(
                f"PhotoFrameViewerApp: ignoring stale stage verification result "
                f"for gen={gen_id!r} (in-flight gen={self._staging_gen_id!r})",
                level="DEBUG",
            )
            return

        self._staging_checks += 1
        self._staging_last_status = status
        checks = self._staging_checks
        elapsed = self._staging_elapsed_s()

        if status == 200:
            if checks > 1:
                self.log(
                    f"PhotoFrameViewerApp: gen={gen_id} verified staged after "
                    f"{elapsed:.1f}s ({checks} checks)",
                    level="INFO",
                )
            else:
                self.log(
                    f"PhotoFrameViewerApp: gen={gen_id} verified staged after "
                    f"{elapsed:.1f}s",
                    level="DEBUG",
                )
            self._on_stage_settled({"gen_id": gen_id})
            return

        if elapsed >= self.stage_verify_timeout_s:
            self._abandon_staging(gen_id, elapsed, checks, reason="deadline")
            return

        self.log(
            f"PhotoFrameViewerApp: gen={gen_id} not staged yet "
            f"(elapsed={elapsed:.1f}s check={checks} status={status} "
            f"url_path={self._staging_verify_url_path!r})",
            level="DEBUG",
        )
        self._verify_handle = self.run_in(
            self._on_stage_verify, self.stage_verify_interval_s, gen_id=gen_id
        )

    def _on_stage_watchdog(self, kwargs: Any) -> None:
        """Absolute-deadline backstop for a verification chain that went quiet.

        ``stage_verify_timeout_s`` is only evaluated when a probe result
        arrives; if the chain breaks (a lost ``run_in`` bounce, a cancelled
        task) nothing reschedules and the staging latch would block every
        future stage until AppDaemon restarts.  This timer fires regardless.
        """
        data = kwargs if isinstance(kwargs, dict) else {}
        gen_id = data.get("gen_id")

        if not self._is_active_owner():
            self._clear_staging_context()
            return

        if not gen_id or gen_id != self._staging_gen_id:
            # Superseded, or the chain already resolved — nothing to do.
            self.log(
                f"PhotoFrameViewerApp: ignoring stale stage watchdog for "
                f"gen={gen_id!r} (in-flight gen={self._staging_gen_id!r})",
                level="DEBUG",
            )
            # Same rule as the verify timer: a stale watchdog must not drop
            # the in-flight generation's handle.
            return

        self._watchdog_handle = None
        self._abandon_staging(
            gen_id, self._staging_elapsed_s(), self._staging_checks, reason="watchdog"
        )

    def _abandon_staging(
        self, gen_id: str, elapsed: float, checks: int, *, reason: str
    ) -> None:
        """Give up on a generation HA never served — publish nothing.

        Hands this generation's album title back for the automatic re-stage
        (unless a newer batch already claimed it), and leaves
        ``_current_fingerprint`` alone so the next poll still sees a change
        and re-stages.
        """
        # The hint is driven by what HA actually answered, not by why we gave
        # up: a 404 is a staging problem and usually self-heals on the next
        # poll, while a redirect or an unreachable HA means ha_url or HA itself
        # is wrong — every generation will be abandoned forever, the display
        # silently freezes, and .stage.log will happily report "staged N files"
        # and send the operator hunting in the wrong subsystem.
        last_status = self._staging_last_status
        log_path = "/config/www/photo-frame/live/.stage.log"
        if last_status is None:
            hint = (
                "no probe result was ever observed, so this generation's real "
                f"state is unknown; check {log_path}"
            )
        elif last_status == 404:
            hint = (
                "HA answered 404 — the generation directory never appeared, so "
                "the copy did not land; the stage shell_command was most likely "
                "killed by HA's 60s timeout before the atomic mv, check "
                f"{log_path}"
            )
        elif last_status == STATUS_UNREACHABLE:
            hint = (
                "could not reach HA at the configured ha_url (connection error "
                "or timeout) — check ha_url and whether HA is up; unless HA was "
                "merely restarting this will NOT self-heal, and "
                f"{log_path} will not explain it"
            )
        else:
            hint = (
                f"HA answered {last_status}, neither 200 nor 404 — ha_url is "
                "probably wrong (scheme, host or a proxy in front of HA); this "
                f"will NOT self-heal and {log_path} will not explain it"
            )
        self.log(
            f"PhotoFrameViewerApp: staging gen={gen_id} FAILED verification "
            f"(reason={reason}) after {elapsed:.1f}s ({checks} checks) "
            f"last_status={last_status} — HA never served "
            f"{self._staging_verify_url_path!r}: {hint}. Not publishing this "
            f"generation — the next source poll re-stages.",
            level="WARNING",
        )
        self._restore_staged_filter_name()
        self._call_cleanup(gen_id, reason=f"stage_verify_{reason}")
        self._clear_staging_context()

    def _on_stage_settled(self, kwargs: Any) -> None:
        """Promote the staged generation to pending (verified, or legacy settle)."""
        gen_id = getattr(self, "_staging_gen_id", None)
        source_paths = list(getattr(self, "_staging_source_paths", None) or [])
        fingerprint = getattr(self, "_staging_fingerprint", None)
        # Read the snapshot before clearing: _staged_filter_name may already
        # hold a NEWER album's title, set by a batch_ready that arrived while
        # this generation was being verified.
        filter_name = str(getattr(self, "_staging_filter_name", "") or "")

        # Release the latch first: every exit path below must leave it clear.
        self._clear_staging_context()

        if not self._is_active_owner():
            return

        if not gen_id or not source_paths:
            # Do NOT touch _staged_filter_name here — with no staging context
            # there is no snapshot to consume, and whatever it holds belongs to
            # the next stage.
            self.log("PhotoFrameViewerApp: stage settled but no staging context", level="WARNING")
            return

        # Build gen paths and label maps for the new generation
        gen_paths = source_paths_to_gen_paths(source_paths, gen_id)
        labels, l2p, p2l = build_label_maps(gen_paths, self.options_max)

        self._pending_gen_id = gen_id
        self._pending_labels = labels
        self._pending_label_to_path = l2p
        self._pending_path_to_label = p2l
        self._pending_fingerprint = fingerprint
        # The snapshot taken when THIS generation was staged — not the live
        # field, which may already describe the next album.
        self._pending_filter_name = filter_name

        self.log(
            f"PhotoFrameViewerApp: gen={gen_id} ready as pending "
            f"({len(labels)} labels, filter={self._pending_filter_name!r})",
            level="INFO",
        )

        # Do NOT update picker options here. Changing options while the user
        # is viewing (especially paused) causes HA to reset the selected value,
        # which triggers an unwanted image change. Options are updated only
        # when the image would naturally change (tick advance or manual nav)
        # via _apply_pending_gen().

        # Exception: very first generation -- there's nothing displayed yet.
        if self._current_gen_id is None:
            self.log("PhotoFrameViewerApp: first gen, applying immediately", level="INFO")
            self._apply_pending_gen(reason="first_gen")

    # ------------------------------------------------------------------
    # Picker options management
    # ------------------------------------------------------------------

    def _refresh_picker_from_current_gen(self, *, reason: str) -> None:
        """Rebuild label maps from the current gen using the source file list.

        Used on startup recovery when we have a current gen but need to
        populate the in-memory maps.
        """
        source_paths = self._read_source_file_list()
        if not source_paths:
            source_paths = [self.fallback_image_path]

        gen_paths = source_paths_to_gen_paths(source_paths, self._current_gen_id or "1")
        labels, l2p, p2l = build_label_maps(gen_paths, self.options_max)

        self._label_to_path = l2p
        self._path_to_label = p2l
        self._current_fingerprint = compute_fingerprint(
            source_paths, file_stats=self._stat_files(source_paths)
        )

        existing_opts = self._picker_options()
        if existing_opts != labels:
            self.call_service(
                "input_select/set_options",
                entity_id=self.picker_entity_id,
                options=labels,
            )

    def _refresh_picker_options(self, *, reason: str) -> None:
        """Update the input_select options from the current generation's maps."""
        source_paths = self._read_source_file_list()
        if not source_paths:
            source_paths = [self.fallback_image_path]
        gen_id = self._current_gen_id or "1"
        gen_paths = source_paths_to_gen_paths(source_paths, gen_id)
        labels, label_to_path, path_to_label = build_label_maps(gen_paths, self.options_max)

        current_label = self._picker_value()
        current_path = self._label_to_path.get(current_label)
        current_basename = basename(current_path) if current_path else ""

        desired_label = ""
        if current_basename:
            for lbl, pth in label_to_path.items():
                if basename(pth) == current_basename:
                    desired_label = lbl
                    break
        if not desired_label and current_label in labels:
            desired_label = current_label
        if not desired_label:
            desired_label = labels[0] if labels else ""

        existing_opts = self._picker_options()
        if existing_opts != labels:
            self.log(
                f"PhotoFrameViewerApp: updating picker options "
                f"count={len(labels)} reason={reason}",
                level="INFO",
            )
            self.call_service(
                "input_select/set_options",
                entity_id=self.picker_entity_id,
                options=labels,
            )

        if desired_label and desired_label != current_label:
            self.call_service(
                "input_select/select_option",
                entity_id=self.picker_entity_id,
                option=desired_label,
            )

    # ------------------------------------------------------------------
    # Publish URL + generation swap
    # ------------------------------------------------------------------

    def _set_displaying_filter_name(
        self, name: str, *, reason: str, publish: bool = True
    ) -> bool:
        """Adopt *name* as the album title the card shows.

        The single place that changes the displayed title: it persists to the
        state file and (by default) republishes the sensor, so the change
        reaches the card even when the image URL did not move (a late
        ``batch_ready`` naming the album already on screen).

        ``publish=False`` is for the generation swap: the sensor carries the
        title, ``image_url`` and ``current_gen`` in ONE attribute set, so
        publishing here - before ``_finalize_pending()`` - would show the new
        title over the old image for the length of two picker round trips.
        The swap publishes once, consistently, when it is complete.

        Returns ``True`` when something changed.
        """
        name = str(name or "").strip()
        if not name or name == self._displaying_filter_name:
            return False
        self._displaying_filter_name = name
        self._save_runtime_state()
        if publish:
            self._publish_sensor_state()
        self.log(
            f"PhotoFrameViewerApp: displaying filter name -> {name!r} "
            f"reason={reason}",
            level="INFO",
        )
        return True

    def _apply_pending_gen(self, *, reason: str) -> None:
        """Promote the pending generation to current and update the picker.

        Called at the moment the displayed image would naturally change
        (tick advance, manual nav, or first-gen init) so the user never
        sees an unexpected image swap.
        """
        if self._pending_gen_id is None:
            return

        # Promote the filter name so the card knows which filter is actually
        # being displayed (not the one the fetcher is already fetching next).
        # publish=False: never emit the new title over the old image - the
        # swap below publishes title, URL and gen together.
        self._set_displaying_filter_name(
            self._pending_filter_name, reason=f"apply_{reason}", publish=False
        )

        pending_labels = self._pending_labels[:]
        self._finalize_pending(reason=reason)

        existing_opts = self._picker_options()
        if existing_opts != pending_labels:
            self.log(
                f"PhotoFrameViewerApp: updating picker options "
                f"count={len(pending_labels)} reason=apply_{reason}",
                level="INFO",
            )
            self.call_service(
                "input_select/set_options",
                entity_id=self.picker_entity_id,
                options=pending_labels,
            )

        if pending_labels:
            first_label = pending_labels[0]
            self._mark_programmatic_target(first_label)
            self.call_service(
                "input_select/select_option",
                entity_id=self.picker_entity_id,
                option=first_label,
            )
            self._publish_selected_local_url(first_label, reason=reason)
        else:
            # No labels means _publish_selected_local_url never runs; publish
            # once here so the promoted title and gen still reach the card.
            self._publish_sensor_state()

    def _publish_selected_local_url(self, label: str, *, reason: str) -> None:
        """Publish the ``/local/...`` URL for the selected label via the virtual sensor."""
        label = str(label or "").strip()
        path = (self._label_to_path.get(label) or "").strip()

        if not path:
            path = self.fallback_image_path

        gen_id = self._current_gen_id
        local_url = gen_path_to_local_url(path, self.ha_local_url_base, gen_id or "")

        if self._last_published_local_url == local_url:
            return

        self.log(
            f"PhotoFrameViewerApp: publish url={local_url!r} "
            f"label={label!r} gen={gen_id} reason={reason}",
            level="INFO",
        )
        self._last_published_local_url = local_url
        self._last_published_source_path = path
        self._cache_bust = self._version_token_for_path(path)
        self._publish_sensor_state()

    def _finalize_pending(self, *, reason: str) -> None:
        """Promote pending gen to current and clean up the old gen."""
        old_gen = self._current_gen_id
        new_gen = self._pending_gen_id

        self._current_gen_id = new_gen
        self._current_fingerprint = self._pending_fingerprint
        self._label_to_path = self._pending_label_to_path.copy()
        self._path_to_label = self._pending_path_to_label.copy()

        self._clear_pending()

        self.log(
            f"PhotoFrameViewerApp: finalized swap old_gen={old_gen} -> "
            f"new_gen={new_gen} reason={reason}",
            level="INFO",
        )

        if old_gen is not None and old_gen != new_gen:
            self._call_cleanup(old_gen, reason=f"finalize_{reason}")

    def _clear_pending(self) -> None:
        self._pending_gen_id = None
        self._pending_labels = []
        self._pending_label_to_path = {}
        self._pending_path_to_label = {}
        self._pending_filter_name = ""
        self._pending_fingerprint = None

    def _call_cleanup(self, gen_id: str, *, reason: str) -> None:
        self.log(
            f"PhotoFrameViewerApp: cleanup gen={gen_id} reason={reason}",
            level="INFO",
        )
        # Fire-and-forget like the stage call: nothing reads the result, and two
        # of the three callers are latency-sensitive — _finalize_pending runs on
        # the _on_tick path (a blocking call stalls the slideshow) and
        # _abandon_staging runs precisely when HA may already be unhealthy and
        # slow to answer.
        self.call_service(
            f"shell_command/{self.cleanup_shell_command}",
            callback=self._on_cleanup_service_result,
            gen_id=gen_id,
        )

    # ------------------------------------------------------------------
    # HA state helpers
    # ------------------------------------------------------------------

    def _is_paused(self) -> bool:
        return self._paused

    def _interval_s(self) -> float:
        return self._interval

    def _picker_options(self) -> list[str]:
        st = self.get_state(self.picker_entity_id, attribute="all")
        if not isinstance(st, dict):
            return []
        attrs = st.get("attributes")
        if not isinstance(attrs, dict):
            return []
        opts = attrs.get("options")
        if isinstance(opts, list):
            return [str(o) for o in opts]
        return []

    def _picker_value(self) -> str:
        return str(self.get_state(self.picker_entity_id) or "").strip()

    # ------------------------------------------------------------------
    # Timer control
    # ------------------------------------------------------------------

    def _cancel_timer(self) -> None:
        handle = self._timer_handle
        if handle is None:
            return
        self._timer_handle = None
        try:
            if self.timer_running(handle):
                self.cancel_timer(handle)
        except Exception:
            pass

    def _schedule_next(self, *, reason: str) -> None:
        if not self._is_active_owner():
            self._cancel_timer()
            return
        if self._is_paused():
            self._cancel_timer()
            return
        interval = self._interval_s()
        self._cancel_timer()
        self._tick_epoch += 1
        epoch = self._tick_epoch
        self._timer_handle = self.run_in(self._on_tick, interval, epoch=epoch)
        self.log(
            f"PhotoFrameViewerApp: scheduled tick in {interval:.1f}s "
            f"reason={reason} epoch={epoch}",
            level="INFO",
        )

    def _sync_timer(self, *, reason: str) -> None:
        if self._is_paused():
            self._cancel_timer()
            self.log(
                f"PhotoFrameViewerApp: paused; timer cancelled reason={reason}",
                level="INFO",
            )
            return
        self._schedule_next(reason=reason)

    # ------------------------------------------------------------------
    # Programmatic echo absorption
    # ------------------------------------------------------------------

    def _mark_programmatic_target(self, label: str) -> None:
        """Record an in-flight programmatic picker target with a TTL."""
        now = time.monotonic()
        self._prune_programmatic_targets(now)
        self._programmatic_targets[label] = now + self._programmatic_target_ttl_s

    def _absorb_programmatic_echo(self, new_label: str) -> bool:
        """If new_label matches a recent programmatic target, consume and return True."""
        now = time.monotonic()
        self._prune_programmatic_targets(now)
        if new_label in self._programmatic_targets:
            del self._programmatic_targets[new_label]
            return True
        return False

    def _prune_programmatic_targets(self, now: float) -> None:
        expired = [k for k, deadline in self._programmatic_targets.items() if deadline <= now]
        for k in expired:
            del self._programmatic_targets[k]

    # ------------------------------------------------------------------
    # Callbacks
    # ------------------------------------------------------------------

    def _poll_for_changes_cb(self, kwargs: Any) -> None:
        if not self._is_active_owner():
            return
        self._poll_for_changes(reason="poll")

    def _on_batch_ready(self, event_name: str, data: dict, kwargs: Any) -> None:
        """Fetcher wrote a new batch — attribute its title, then poll."""
        if not self._is_active_owner():
            return

        batch_filter = str(data.get("filter", "") or "").strip()
        precomputed: Optional[tuple[list[str], str]] = None

        if batch_filter:
            source_paths = self._read_source_file_list()
            if source_paths:
                fp = compute_fingerprint(
                    source_paths, file_stats=self._stat_files(source_paths)
                )
                # Reused by the poll below so the scan+hash happens once.
                precomputed = (source_paths, fp)
                self._route_batch_filter_name(batch_filter, fp)
            else:
                # Nothing on disk to attribute it to — it must describe a
                # future batch.
                self._staged_filter_name = batch_filter
                self.log(
                    f"PhotoFrameViewerApp: batch_ready filter={batch_filter!r} "
                    f"routed to next_stage (no source files on disk)",
                    level="DEBUG",
                )

        self._poll_for_changes(reason="batch_ready", precomputed=precomputed)

    def _route_batch_filter_name(self, name: str, fp: str) -> None:
        """Attribute an album title to the generation whose files it describes.

        Arrival time is not a reliable signal.  The fetcher writes every file,
        *then* publishes its sensor (an HA round trip), *then* fires
        ``batch_ready`` — so our periodic poll can stage that album's complete
        files a moment before the event lands.  Routing purely by arrival
        would leave the new photos under the previous album's title forever:
        nothing re-stages afterwards, because the fingerprint already matches
        the current generation and every poll returns early.

        The fingerprint of what is on disk when the event fires says which
        generation the title is actually about, so route by that.
        """
        if self._staging_in_progress and fp == self._staging_fingerprint:
            # Names the generation currently being staged/verified.  Goes to
            # the snapshot, which _restore_staged_filter_name hands back if
            # that generation is later abandoned.
            self._staging_filter_name = name
            route = "staging"
        elif self._pending_gen_id is not None and fp == self._pending_fingerprint:
            # Names a generation already staged and waiting to be swapped in.
            self._pending_filter_name = name
            route = "pending"
        elif self._current_gen_id is not None and fp == self._current_fingerprint:
            # The album is already on screen — retitle it in place.
            changed = self._set_displaying_filter_name(name, reason="batch_ready")
            route = "current" if changed else "current_unchanged"
        else:
            # Files differ from everything we know about: the title belongs to
            # the stage the poll below is about to start.
            self._staged_filter_name = name
            route = "next_stage"

        self.log(
            f"PhotoFrameViewerApp: batch_ready filter={name!r} routed to "
            f"{route} (fp={fp[:12]}...)",
            level="DEBUG",
        )

    def _on_picker_change(self, entity: str, attribute: str, old: Any, new: Any, kwargs: Any) -> None:
        if not self._is_active_owner():
            return
        new_label = str(new or "").strip()
        if not new_label:
            return

        # Ignore attribute-only updates where the selected value didn't change.
        old_label = str(old or "").strip()
        if new_label == old_label:
            return

        # Absorb async state-change events from our own programmatic calls.
        # Multiple targets may be in flight simultaneously (rapid succession
        # of select_option calls): match any of them, not just the most
        # recent.  This prevents the single-slot overwrite bug that caused
        # earlier echoes to be misclassified as manual nav whenever a later
        # publish landed before the earlier echo arrived.
        if self._absorb_programmatic_echo(new_label):
            self.log(
                f"PhotoFrameViewerApp: ignoring picker echo {new_label!r} "
                f"(programmatic)",
                level="INFO",
            )
            return
        pending_targets = list(self._programmatic_targets.keys())

        # Manual navigation while a pending gen is queued.
        if self._pending_gen_id is not None:
            self.log(
                f"PhotoFrameViewerApp: manual nav to {new_label!r} "
                f"(applying pending gen, old={old_label!r}, pending_targets={pending_targets!r})",
                level="INFO",
            )
            self._apply_pending_gen(reason="manual_nav")
            if self.reset_timer_on_manual_nav:
                self._schedule_next(reason="manual_nav")
            return

        self.log(
            f"PhotoFrameViewerApp: manual nav to {new_label!r} "
            f"(old={old_label!r}, pending_targets={pending_targets!r})",
            level="INFO",
        )
        self._publish_selected_local_url(new_label, reason="manual_nav")
        if self.reset_timer_on_manual_nav:
            self._schedule_next(reason="manual_nav")

    def _on_tick(self, kwargs: Any) -> None:
        # Ownership guard: a stale instance left over from an AppDaemon reload
        # must not drive the shared picker/sensor.  Bail WITHOUT rescheduling
        # so its self-perpetuating tick chain dies out.
        if not self._is_active_owner():
            self.log(
                f"PhotoFrameViewerApp: stale instance seq="
                f"{getattr(self, '_instance_seq', None)} "
                f"(active={type(self)._active_by_prefix.get(self._entity_prefix)}); "
                f"stopping tick chain",
                level="INFO",
            )
            self._cancel_timer()
            return
        # Epoch guard: each _schedule_next bumps self._tick_epoch and stashes
        # the captured epoch in the run_in kwargs.  If a stale timer (one
        # that cancel_timer failed to remove) fires, its captured epoch will
        # be less than the current epoch and we bail before doing any work
        # or scheduling a new tick.  This terminates the rapid-skip cascade.
        fired_epoch = None
        if isinstance(kwargs, dict):
            fired_epoch = kwargs.get("epoch")
        if fired_epoch is not None and fired_epoch != self._tick_epoch:
            self.log(
                f"PhotoFrameViewerApp: ignoring stale tick "
                f"fired_epoch={fired_epoch} current_epoch={self._tick_epoch}",
                level="INFO",
            )
            return
        self._timer_handle = None
        current_at_entry = self._picker_value()
        self.log(
            f"PhotoFrameViewerApp: _on_tick fired interval={self._interval}s "
            f"current={current_at_entry!r} pending={self._pending_gen_id} "
            f"targets={list(self._programmatic_targets.keys())!r} "
            f"epoch={self._tick_epoch}",
            level="INFO",
        )
        if self._is_paused():
            self._cancel_timer()
            return

        if self._pending_gen_id is not None:
            self._apply_pending_gen(reason="tick")
            # Gen swap already selected photo_0000 and published its URL.
            # Advancing further would overwrite _programmatic_target causing
            # the echo for photo_0000 to be misclassified as manual nav,
            # which triggers a visible double-advance (rapid skip).
            self._schedule_next(reason="tick_gen_swap")
            return

        opts = self._picker_options()
        if len(opts) <= 1:
            self._schedule_next(reason="tick_no_options")
            return

        # Compute next label locally instead of calling select_next and
        # waiting for the async state-change round-trip.  This avoids the
        # race where the echo event arrives after the debounce flag clears.
        try:
            idx = opts.index(current_at_entry)
        except ValueError:
            idx = -1

        if self.auto_cycle:
            next_idx = (idx + 1) % len(opts)
        else:
            next_idx = min(idx + 1, len(opts) - 1)
        next_label = opts[next_idx]

        self._mark_programmatic_target(next_label)
        self.call_service(
            "input_select/select_option",
            entity_id=self.picker_entity_id,
            option=next_label,
        )
        self._publish_selected_local_url(next_label, reason="tick")
        self._schedule_next(reason="tick")
