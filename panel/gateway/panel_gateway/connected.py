"""Connected read-only policy (OP1119): the private binding of views to HA entities.

The binding is supplied at runtime from outside the repository. Its shape is exactly::

    {"version": 1, "views": {"home": [item, ...], "rooms/shed": [...], ...}}

with all 13 views present and non-empty, and each item exactly
``{"id", "entity", "label", "group", "attributes"}``. The model is flat: each key
is an opaque feature ID, each value ``{label, group, kind, state, attributes}``.
In-season school sensors may also carry sanitized schoolDays rows. The Home
schedule sensor can carry a six-day scheduleCycle and, with a readable summary,
a scheduleGlance of one or two rows (OP1043 H11, see schedule_glance). Notification
sources may carry notices (with the publisher's boolean notificationPaused when it
reports one), and matched kitchen timers and alarms carry timerSlot. The Home photos
binding of the wall photo frame publisher may carry photoFilter, its displayed filter name,
and photoRevision, an opaque name for its current frame (OP1310; see photo_reference),
with photoRail, the same kind of names for the few photos on either side of it.
A movieRows, countdowns or notices row may carry art, the same kind of opaque name for
that row's published image, only when its path is exactly an approved publisher shape;
a row without one keeps its earlier shape and the path never leaves the server (OP1327;
see art_reference).
The Home board binding of the Vestaboard configuration publisher may carry boardFrame,
its current frame as 132 cells (OP1043 H12; see board_frame).
The Home photos binding of the Immich fetcher publisher may carry lastFetch and nextFetch
(UTC ``YYYY-MM-DDTHH:MM:SSZ``) and lastFetchCount (0..100000, only beside a valid
lastFetch), only while it reports idle, fetching or error (OP1311; see fetch_time).
Home garage covers with a valid reported state may carry attributes.last_changed, the UTC
time HA last changed the state (``YYYY-MM-DDTHH:MM:SSZ``, OP1043 H4p), only from the
compact top-level ``lc`` the upstream kept for them (see last_changed_text).
The Home locks group may mark the lock expected to be unlocked with
``expectUnlocked: true`` when it binds the complete wall-display entry lock set.
Any lock may also carry ``pending`` (locking, unlocking or error), which the gateway adds
for the wall's request helper that Home binds beside it, or for a panel's own command
(see entry_locks). A lock's change time is never sent: HA counts a return from an outage
as a change, so the time would be wrong for every lock after each one.
A Home camera whose label names its model or channel may carry ``cameraName``, the short
name for its tile on the camera wall (see camera_names).
Room scenes carry a last activation in household time or a null reading.
The unknown flag distinguishes an unreported activation from a missing scene.
The Home health binding of the health check publisher keeps its own reading; beside it
the Home model may gain one flat entry per checker that publisher reports, from a fixed
table of labels (kind ``dependency`` or ``checker``, state ok, warning, degraded,
critical or null). The optional healthReport carries bounded public results and
counts on those entries (OP1329, OP1393, see checker_rows). The input_datetime in that group,
the controller's heartbeat, carries its moment as ``beat`` in epoch seconds (see beat_seconds).
Bound Front Yard lights carry their integer ``yard`` marker (1 through 19) even
when no state is reported. The marker identifies their position on the yard map.
A room entry whose view, domain and complete entity match a room_facts row, and whose
entity that view binds exactly once, carries glanceLabel (fixed code text, at most 26
characters) and glanceOrder (1 through 12) even when no state is reported (OP1337; see
room_facts). The unknown flag identifies an explicit unknown state on those entries.
The Back Yard spa fact uses the exact current sensor when that room binds it.
Direct room cards whose view and complete entity match the public room tables, and
whose entity is bound exactly once there, use the curated label and carry roomSection
(including an empty top-grid heading) and one-based roomOrder. These annotations add
no entries or subscriptions (OP1341). The one tile the original wires the other way
round also carries ``iconSwitch: true``. A shade scene carries the key of the shade it
belongs to in ``shade``, with ``shadeOrder`` and ``shadeAction`` (see room_shades), when
the room binds that shade once.
There are no actions. Errors carry a fixed reason only, never configuration or
state values, so nothing private reaches a log.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from panel_gateway.art_reference import (
    ART_KEY,
    COVER_KEYS,
    IDLE_KEY,
    IDLE_URL_KEY,
    shown_cover,
)
from panel_gateway.board_frame import valid_frame
from panel_gateway.board_status import BOARD_FIELDS, board_status
from panel_gateway.camera_names import NAME_KEY as _CAMERA_NAME_KEY
from panel_gateway.camera_names import WALL as _CAMERA_WALL
from panel_gateway.camera_names import camera_names
from panel_gateway.checker_rows import ATTRIBUTE as _CHECKER_KEY
from panel_gateway.checker_rows import GROUP as _CHECKER_GROUP
from panel_gateway.checker_rows import PUBLISHED as _CHECKER_STATES
from panel_gateway.checker_rows import PUBLISHER as _CHECKER_PUBLISHER
from panel_gateway.checker_rows import beat_seconds, checker_rows, row_prefix
from panel_gateway.climate_facts import FLOORS as _CLIMATE_FLOORS
from panel_gateway.climate_facts import READS as _CLIMATE_READS
from panel_gateway.climate_facts import climate_details, climate_reading
from panel_gateway.countdown_rows import add_target_words, countdown_rows
from panel_gateway.lunch_week import lunch_menus, lunch_week
from panel_gateway.media_track import TRACK_KEYS, track_row
from panel_gateway.movie_rows import MovieListing, art_rows
from panel_gateway.photo_reference import (
    PHOTO_OPTIONS_KEY,
    PHOTO_PICKER,
    PHOTO_URL_KEY,
    photo_rail,
    photo_reference,
    photo_revision,
)
from panel_gateway.policy import (
    LAST_CHANGED_MARKER,
    Attributes,
    AttributeValue,
    FeatureSpec,
    Policy,
    PolicyError,
    Profile,
    ViewSpec,
    last_changed_seconds,
)
from panel_gateway.room_exterior import ROOMS as _EXTERIOR_ROOMS
from panel_gateway.room_facts import LABEL_KEY as _GLANCE_LABEL_KEY
from panel_gateway.room_facts import ORDER_KEY as _GLANCE_ORDER_KEY
from panel_gateway.room_facts import TEXT_KEY as _GLANCE_TEXT_KEY
from panel_gateway.room_facts import GlanceFact, GlanceWords, glance_fact, glance_words
from panel_gateway.room_glance import add_room_glance
from panel_gateway.room_icons import ICON_KEY as _ICON_KEY
from panel_gateway.room_icons import room_icon
from panel_gateway.room_main import ROOMS as _MAIN_ROOMS
from panel_gateway.room_names import NAMES as ROOM_NAMES
from panel_gateway.room_shades import SHADE_PRESETS
from panel_gateway.room_upstairs import ROOMS as _UPSTAIRS_ROOMS
from panel_gateway.row_words import add_row_facts, add_row_words
from panel_gateway.schedule_cycle import Rotation, schedule_cycle
from panel_gateway.schedule_glance import GlanceRow, schedule_glance
from panel_gateway.schedule_week import schedule_week, withhold
from panel_gateway.school_card import OUT as _SCHOOL_OUT
from panel_gateway.school_card import add_school_cards, updated_line
from panel_gateway.summaries import (
    _UNSAFE_TEXT,
    KEYS,
    SCHOOL_FACTS,
    notification_idle_art,
    notification_paused,
    notification_rows,
    summary,
)
from panel_gateway.upstream import (
    REJECTED_SCHEDULE_FIELD,
    attribute_value,
    upstream_value,
)
from panel_gateway.weather_sky import add_sky

PROFILE_ID = "everyday"

ROOM_SLUGS: tuple[str, ...] = (
    "shed",
    "front-yard",
    "back-yard",
    "driveway-garage",
    "entrance",
    "kitchen-dining",
    "living-room",
    "study-foyer",
    "primary",
    "cloffice",
    "kids-bedrooms",
    "bed-bath-beyond",
)
VIEW_IDS: tuple[str, ...] = ("home", *(f"rooms/{slug}" for slug in ROOM_SLUGS))

_ROOM_CARDS: dict[tuple[str, str], tuple[str, str, int]] = {
    (view_id, entity): (label, section, order)
    for rooms in (_EXTERIOR_ROOMS, _MAIN_ROOMS, _UPSTAIRS_ROOMS)
    for view_id, cards in rooms.items()
    for order, (entity, section, label) in enumerate(cards, start=1)
}

# On the original, a tap on a tile's name switches it and a tap on its icon opens
# details. Only this fan is configured the other way round.
_ICON_SWITCHES = frozenset({("rooms/primary", "fan.primary_bedroom_fan_fan")})

HOME_GROUPS = frozenset(
    {
        "weather",
        "music",
        "notifications",
        "garage",
        "locks",
        "cameras",
        "climate",
        "countdown",
        "timers",
        "lunch",
        "schedule",
        "board",
        "calendar",
        "movies",
        "photos",
        "health",
    }
)
ROOM_GROUPS = frozenset({"lights", "switches", "climate", "sensors", "covers", "media", "doors", "fans", "scenes"})
ATTRIBUTE_KEYS = frozenset(
    {
        "unit_of_measurement",
        "temperature",
        "current_temperature",
        "target_temp_low",
        "target_temp_high",
        "current_humidity",
        "humidity",
        "brightness",
        "percentage",
        "percentage_step",
        "current_position",
        "media_title",
        "media_artist",
        "volume_level",
        "message",
        "start_time",
        "end_time",
        "remaining",
        "finishes_at",
        "duration",
        "device_class",
        "hvac_action",
    }
)

MAX_ITEMS_PER_VIEW = 128
MAX_LABEL_LEN = 80
MAX_ENTITY_LEN = 255
_ITEM_KEYS = frozenset({"id", "entity", "label", "group", "attributes"})
_FEATURE_ID = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
# Home Assistant's own entity ID rule: lowercase domain and object ID, no leading,
# trailing or doubled underscores.
_ENTITY_ID = re.compile(r"^(?!.+__)(?!_)[\da-z_]+(?<!_)\.(?!_)[\da-z_]+(?<!_)$")
# OP1328: first conditional occurrence in front-yard-popup.yaml. Keep these
# markers stable regardless of the order and completeness of the private binding.
_FRONT_YARD_POSITIONS = {
    "light.front_yard_hue_lily_lights": 1,
    "light.front_yard_hue_calla_lights": 2,
    "light.outdoor_front_porch_lights": 3,
    "light.downstairs_front_door_inovelli_on_off": 4,
    "light.front_yard_lamp_post_hue_edison": 5,
    "light.front_yard_right_hue_calla_01": 6,
    "light.front_yard_right_hue_calla_02": 7,
    "light.front_yard_right_hue_calla_03": 8,
    "light.front_yard_right_hue_calla_04": 9,
    "light.front_yard_left_hue_calla_01": 10,
    "light.front_yard_left_hue_calla_02": 11,
    "light.front_yard_left_hue_calla_03": 12,
    "light.front_yard_left_hue_calla_04": 13,
    "light.front_yard_right_hue_lily_01": 14,
    "light.front_yard_right_hue_lily_02": 15,
    "light.front_yard_right_hue_lily_03": 16,
    "light.front_yard_left_hue_lily_01": 17,
    "light.front_yard_left_hue_lily_02": 18,
    "light.front_yard_left_hue_lily_03": 19,
}
_BACK_YARD_SPA_REFERENCE = "binary_sensor.westford_spa_transport_connection"
_BACK_YARD_SPA_ENTITY = "binary_sensor.back_yard_westford_spa_transport_connection"
_MOVIE_PUBLISHER = "sensor.media_dashboard_status"
# PhotoFrameViewerApp publishes this sensor with state "playing" or "paused" and the
# album title it shows as displaying_filter_name (OP1256). Only that key is retained.
_PHOTO_PUBLISHER = "sensor.wall_display_photo_frame_status"
_MUTED_KEY = "is_volume_muted"  # server-only: Home's speaker card says when the sound is off
_PHOTO_FILTER_KEY = "displaying_filter_name"
_PHOTO_STATES = frozenset({"playing", "paused"})
_PHOTO_FILTER_UNITS = 80  # UTF-16 code units; longer names are dropped, never truncated.
_PHOTO_FILTER_JOINERS = frozenset({"\u200c", "\u200d"})  # ZWNJ/ZWJ inside scripts and emoji
_PHOTO_FILTER_UNSAFE = re.compile(
    r"[\\`{}]|[/\\]{2}|(?<!\S)(?:~|\.{1,2})?/|/\S*/|\b[a-z]:[/\\]"  # templates, paths
    r"|\b[a-z][a-z0-9+.-]*:(?://|[^\s\d])"  # URL and URI schemes
    r"|\b\w+_\w+\b"  # identifiers such as snake_case object IDs
    r"|\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b"  # UUIDs
    r"|\b(?=[a-z0-9]*\d)(?=[a-z0-9]*[a-z])[a-z0-9]{16,}\b"  # token-like runs
    r"|\b[0-9a-f]{12,}\b|\d{8,}|\b\d{1,3}(?:\.\d{1,3}){3}\b"  # hex blobs, numeric IDs, IPs
    r"|\b(?:img|dsc|dscn|dscf|pxl|mvimg|vid|pano|screenshot)[_-]?\d"  # camera file names
    r"|\.(?:jpe?g|png|gif|webp|heic|heif|tiff?|bmp|avif|dng|raw|mp4|mov|m4v)\b",
    re.ASCII | re.IGNORECASE,
)
# VestaboardConfigurationApp publishes this sensor with state "ok" and current_frame, a
# JSON string of 6x22 codes. Keep the cells and a bounded schedule summary.
BOARD_PUBLISHER = "sensor.vestaboard_configuration_status"
_BOARD_FRAME_KEY = "current_frame"
# OP1331 H5: the expected readings in wall_display_entry_locks_status.yaml.
_ENTRY_LOCK_EXPECTATIONS = {
    "lock.front_door_lock": "locked",
    "lock.side_door_lock": "locked",
    "lock.bulkhead_lock": "locked",
    "lock.mudroom_door_lock": "unlocked",
}
# The request helper of each lock in wall_display_entry_locks_pending.yaml: it reads
# "locking" or "unlocking" until the lock arrives, and "error" after a minute without it.
_ENTRY_LOCK_PENDING = {
    "lock.front_door_lock": "input_select.front_door_lock_pending",
    "lock.side_door_lock": "input_select.side_door_lock_pending",
    "lock.bulkhead_lock": "input_select.bulkhead_lock_pending",
    "lock.mudroom_door_lock": "input_select.mudroom_lock_pending",
}
# ImmichFetcherApp publishes this sensor with state "idle", "fetching" or "error" and
# timezone-aware ISO last_fetch / next_fetch beside an int last_fetch_count, people,
# album, filter and path details. Only these three keys are retained (OP1311).
_FETCH_PUBLISHER = "sensor.immich_fetcher_status"
_FETCH_KEYS = ("last_fetch", "next_fetch", "last_fetch_count")
_FETCH_STATES = frozenset({"idle", "fetching", "error"})
_FETCH_COUNT_MAX = 100_000
_HOME_ZONE = ZoneInfo("America/New_York")
_FETCH_TIME = re.compile(
    r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:[0-5]\d)", re.ASCII
)
_NO_STATE = frozenset({"unavailable", "unknown"})
_TURNS = {"opening": "close_door", "closing": "open_door"}
_HTML_OR_URL = re.compile(r"<\s*[A-Za-z/!?]|://|&#|&[A-Za-z]+;")
_BIDI_CONTROLS = frozenset(chr(c) for c in (*range(0x202A, 0x202F), *range(0x2066, 0x206A)))
_KITCHEN_TIMER_SLOTS = tuple(
    (f"timer.kitchen_timer_{slot}", f"input_text.kitchen_timer_{slot}_name", f"input_boolean.kitchen_timer_{slot}_ringing")
    for slot in (1, 2, 3)
)
_KITCHEN_TIMER_NAME_ENTITIES = frozenset(name for _, name, _ in _KITCHEN_TIMER_SLOTS)
_NAMED_TIMER_STATES = {"timer": frozenset({"active", "paused"}), "input_boolean": frozenset({"on"})}
_UNNAMED_TIMER = re.compile(r"(?:kitchen )?timer(?:\s+[0-9]+)?", re.IGNORECASE)
_ENTITY_ID_IN_TEXT = re.compile(r"\b[a-z_][a-z0-9_]*\.[a-z0-9_]+\b", re.ASCII | re.IGNORECASE)
_RINGING_PREFIX = "Ringing · "
_CLIENT_LABEL_LIMIT = 120  # UTF-16 code units, including the ringing prefix.


@dataclass(frozen=True)
class ConnectedFeature(FeatureSpec):
    """One read-only display item: one HA entity, its label, group and attribute keys."""

    entity: str = ""
    label: str = ""
    group: str = ""
    kind: str = ""
    selection: str | None = None
    season: str | None = None
    summary_source: bool = False
    timer_name: str | None = None
    yard_position: int | None = None
    expect_unlocked: bool = False
    pending_helper: str | None = None
    glance: GlanceFact | None = None
    glance_words: GlanceWords | None = None
    icon: str | None = None
    details: Callable[[Mapping[str, object]], dict[str, Any]] | None = None
    unbound: frozenset[str] = frozenset()  # read for ``details`` only, so never shown as an attribute
    members: tuple[str, ...] = ()  # items of this view that belong below this one, in order
    room_card: tuple[str, str, int] | None = None
    icon_switch: bool = False
    camera_name: str | None = None
    shade_preset: tuple[str, int, str] | None = None
    speaker_card: bool = False
    cover: bool = False  # a player in a room, whose tile shows what plays with its picture

    def value(self, states: Mapping[str, str], attributes: Attributes | None = None) -> dict[str, Any] | None:
        if self.group == "lunch" and self.kind in ("input_text", "binary_sensor"):
            return None  # Gate and selection are inputs, never display items.
        state = states.get(self.entity)
        if self.entity == _CHECKER_PUBLISHER and state not in _CHECKER_STATES:
            state = None  # Do not expose error messages in the aggregate either.
        if self.group == "scenes" and self.kind == "scene":
            # A scene reports its last activation, never an on/off state. Format
            # once per update so every display uses the household time zone.
            stamp = fetch_time(state)
            activation = datetime.fromisoformat(stamp).astimezone(_HOME_ZONE) if stamp else None
            scene: dict[str, Any] = {
                "label": self.label, "group": self.group, "kind": self.kind, "attributes": {},
                "state": activation.strftime("%b %-d, %Y · %-I:%M %p") if activation else None,
            }
            if not activation and state is not None and state != "unavailable":
                scene["unknown"] = True
            if self.room_card is not None:
                _, scene["roomSection"], scene["roomOrder"] = self.room_card
            if self.shade_preset is not None:
                scene["shade"], scene["shadeOrder"], scene["shadeAction"] = self.shade_preset
            return scene
        label = self.label
        days: Sequence[Mapping[str, object]] = []
        menus: dict[str, object] | None = None
        glance: list[GlanceRow] | None = None
        cycle: Rotation | None = None
        countdowns: list[dict[str, str | bool]] = []
        notices: list[dict[str, str | bool | int]] = []
        idle: str | None = None
        paused: bool | None = None
        attrs: dict[str, AttributeValue] = {}
        # The deployed dashboard hides both school cards while this input is off. An input
        # that is missing or unknown is a fault, and is never read as a day off.
        season = states.get(self.season) if self.season and self.group in ("lunch", "schedule") else None
        if not isinstance(state, str) or state in _NO_STATE:
            state = None  # unavailable or loading is never rendered as a reading
        elif self.group == "timers" and self.entity in _KITCHEN_TIMER_NAME_ENTITIES and _ENTITY_ID_IN_TEXT.search(state):
            state = None  # Even the separate name detail must not expose an entity ID.
        if state is not None:
            if self.timer_name and state in _NAMED_TIMER_STATES[self.kind]:
                name = _timer_display_name(states.get(self.timer_name))
                if name is not None:
                    label = f"{_RINGING_PREFIX}{name}" if self.kind == "input_boolean" else name
            reported = (attributes or {}).get(self.entity, {})
            for key in sorted((self.attributes & ATTRIBUTE_KEYS) - self.unbound):
                if key in reported:
                    value: AttributeValue | None
                    if self.kind == "calendar" and key == "message":
                        value = calendar_display_title(reported[key])
                    else:
                        value = attribute_value(reported[key])
                    if value is not None:
                        attrs[key] = value
            if self.last_changed and self.kind == "cover":
                changed = last_changed_text(reported.get(LAST_CHANGED_MARKER))
                if changed is not None:
                    attrs["last_changed"] = changed
            if self.kind == "media_player" and state not in ("playing", "paused", "buffering"):
                # Some stopped players still report the last track. Keep the card and detail consistent.
                attrs.pop("media_title", None)
                attrs.pop("media_artist", None)
            # A display draws these two as they come, so only a real share of the whole may leave.
            for kind, key, whole in (("media_player", "volume_level", 1), ("weather", "humidity", 100)):
                share = attrs.get(key)
                if self.kind == kind and (type(share) not in (int, float) or not 0 <= share <= whole):  # type: ignore[operator]
                    attrs.pop(key, None)
            if self.summary_source:
                # School visibility and selection are existing HA inputs, never inferred from a name.
                selected = states.get(self.selection) if self.selection else None
                school_summary = self.group in ("lunch", "schedule")
                lunch_error = self.group == "lunch" and state == "error"
                # Check before any fallback can reconstruct a rejected private
                # date or class from another copy of the same publication.
                rejected = self.group == "schedule" and any(
                    value is REJECTED_SCHEDULE_FIELD for value in reported.values()
                )
                if rejected or (school_summary and season not in ("on", "off")):
                    state = None
                    attrs.clear()
                elif lunch_error or state not in ("error", "failed", "stale"):
                    now = datetime.now(UTC)
                    # Apply the same season and selection gates to detail. A day out of
                    # season keeps the next listed menu and rotation.
                    # A valid later menu can exist without a summary for today.
                    if self.group == "lunch":
                        days = lunch_week(reported, selection=selected, now=now, source_state=state, season=True)
                        menus = lunch_menus(reported, selection=selected, now=now, source_state=state, season=True)
                    elif self.group == "schedule":
                        reported = withhold(reported)
                        days = schedule_week(reported, now=now, source_state=state, season=True, out=season == "off")
                        glance = schedule_glance(reported, now=now, source_state=state)
                        cycle = schedule_cycle(reported, source_state=state)
                    elif self.group == "countdown" and state != "idle":
                        countdowns = countdown_rows(reported)
                    elif self.group == "notifications":
                        notices = notification_rows(reported)
                        # The pause flag only describes a published list the panel can show.
                        paused = notification_paused(reported) if notices else None
                        idle = None if notices else notification_idle_art(reported)
                    text = summary(
                        self.group, reported, selection=selected, now=now, source_state=state
                    )
                    if text:
                        state = text
                    else:
                        glance = None  # Only beside a readable published summary.
                        if school_summary and not lunch_error:
                            state = None
                            attrs.clear()
        if season == "off":
            state = None  # The listings stay; a day off has no summary or fault of its own.
            attrs.clear()
        # The declared contact type is needed even with no reading. Never keep
        # a previous measurement or message alongside unknown/unavailable.
        if (state is None and self.group in ("garage", "locks") and self.kind == "binary_sensor"
                and "device_class" in self.attributes):
            contact = (attributes or {}).get(self.entity, {}).get("device_class")
            if isinstance(contact, str) and contact in ("door", "garage_door", "window", "opening", "lock"):
                attrs["device_class"] = contact
        result: dict[str, Any] = {
            "label": label, "group": self.group, "kind": self.kind, "state": state, "attributes": attrs,
        }
        if self.entity == _CHECKER_PUBLISHER and _CHECKER_KEY in self.attributes:
            # Let the client expire this aggregate without affecting independent sensors.
            result["kind"] = "appdaemon"
        if self.group == "health" and self.kind == "input_datetime":
            changed_at = last_changed_seconds((attributes or {}).get(self.entity, {}).get(LAST_CHANGED_MARKER))
            if (beat := beat_seconds(state, changed_at)) is not None:
                result["beat"] = beat
        if self.yard_position is not None:
            result["yard"] = self.yard_position
        # Reuse only the Home wall camera named by the Connect garage popup.
        # A display label is not evidence of location. Send no entity ID or URL.
        if self.group == "cameras" and self.entity == "camera.garage_g5_dome_medium_resolution_channel":
            result["garageCamera"] = True
        if self.camera_name is not None:
            result[_CAMERA_NAME_KEY] = self.camera_name
        if self.expect_unlocked:
            result["expectUnlocked"] = True
        if self.glance is not None:
            result[_GLANCE_LABEL_KEY], result[_GLANCE_ORDER_KEY] = self.glance
        if self.glance_words is not None:
            result[_GLANCE_TEXT_KEY] = self.glance_words.text(state)
            if state is not None and self.kind == "sensor":
                # A machine's own word for "finished" is not a reading. The tile says what the summary says.
                result["state"] = self.glance_words.states.get(state, state)
        if self.icon is not None:
            result[_ICON_KEY] = self.icon
        found = self.details({**(attributes or {}).get(self.entity, {}), "state": state}) if self.details and state is not None else {}
        if self.kind == "climate":
            # Also without a reading: its sheet and its place on Home say so in the same words.
            found |= climate_reading(label, state if state is not None else "unknown" if states.get(self.entity) == "unknown" else "unavailable", attrs)
        if found:
            result["details"] = found
        if attrs.get("device_class") == "garage" and any(a.action_id == self.key + ".stop_door" for a in self.actions):
            # Where a door can be stopped, it can also be sent the other way from there.
            position = attrs.get("current_position")
            # HA calls a door that stands half way open as well. Only its position tells.
            half = state == "open" and type(position) is int and 0 <= position < 100
            if also := "open_door" if half else _TURNS.get(state or ""):
                result["also"] = also
        if self.members:
            result["members"] = list(self.members)
        if self.room_card is not None:
            _, result["roomSection"], result["roomOrder"] = self.room_card
            if self.icon_switch:
                result["iconSwitch"] = True
        if states.get(self.entity) == "unknown" and (
            self.glance is not None or self.group in {"climate", "garage", "locks"} or self.kind in {"lock", "media_player"}
        ):
            result["unknown"] = True
        if self.entity == _MOVIE_PUBLISHER and self.group == "movies" and state in ("ok", "partial"):
            movies = (attributes or {}).get(self.entity, {}).get("categories")
            if isinstance(movies, MovieListing):
                # OP1327: a row with an approved poster gains an opaque ``art``; the path stays here.
                result["movieRows"] = art_rows(movies)
                result["movieCategories"] = list(movies.reported)
        if self.speaker_card and state is not None:
            reported = (attributes or {}).get(self.entity, {})
            if reported.get(_MUTED_KEY) is True:
                result["muted"] = True
        if (self.speaker_card or self.cover) and state is not None:
            reported = (attributes or {}).get(self.entity, {})
            if state in ("playing", "paused", "buffering") and (cover := shown_cover(self.entity, reported)):
                result[ART_KEY] = photo_revision(cover)  # opaque, like every other picture
            if track := track_row(reported, state):
                result["track"] = track
        if season == "off":
            result[_SCHOOL_OUT] = states.get(self.entity) not in (None, *_NO_STATE, "error", "failed", "stale")
        if days:
            result["schoolDays"] = days
        if menus:
            result["lunchMenus"] = menus
        if (days or menus or cycle) and (updated := updated_line((attributes or {}).get(self.entity, {}))):
            result["schoolUpdated"] = updated
        if glance:
            result["scheduleGlance"] = glance
        if cycle:
            result["scheduleCycle"] = cycle
        if countdowns:
            result["countdowns"] = countdowns
        if notices:
            result["notices"] = notices
            if paused is not None:
                result["notificationPaused"] = paused
        if idle is not None:
            result[IDLE_KEY] = idle
        if self.entity == _PHOTO_PUBLISHER and self.group == "photos" and state in _PHOTO_STATES:
            name = photo_filter((attributes or {}).get(self.entity, {}).get(_PHOTO_FILTER_KEY))
            if name is not None:
                result["photoFilter"] = name
            # OP1310: an opaque name for the current frame. The path itself stays on the server.
            path = photo_reference((attributes or {}).get(self.entity, {}).get(PHOTO_URL_KEY))
            if path is not None:
                result["photoRevision"] = photo_revision(path)
                if rail := photo_rail(attributes or {}):
                    result["photoRail"] = rail
        if self.entity == _FETCH_PUBLISHER and self.group == "photos" and state in _FETCH_STATES:
            reported = (attributes or {}).get(self.entity, {})
            last = fetch_time(reported.get("last_fetch"))
            upcoming = fetch_time(reported.get("next_fetch"))
            if last is not None:
                result["lastFetch"] = last
                count = reported.get("last_fetch_count")
                # A count only describes the fetch it came from; 0 is a real result.
                if type(count) is int and 0 <= count <= _FETCH_COUNT_MAX:
                    result["lastFetchCount"] = count
            if upcoming is not None:
                result["nextFetch"] = upcoming
        if self.entity == BOARD_PUBLISHER and self.group == "board" and state == "ok":
            frame = (attributes or {}).get(self.entity, {}).get(_BOARD_FRAME_KEY)
            if valid_frame(frame):
                result["boardFrame"] = frame
            if status := board_status((attributes or {}).get(self.entity, {})):
                result["boardStatus"] = status
        if self.timer_name is not None:
            for slot, (timer, name, ringing) in enumerate(_KITCHEN_TIMER_SLOTS, start=1):
                if self.timer_name == name and self.entity in (timer, ringing):
                    result["timerSlot"] = slot
                    break
        return result


def last_changed_text(value: object) -> str | None:
    """HA's last-changed epoch seconds as ``YYYY-MM-DDTHH:MM:SSZ`` UTC; ``None`` when invalid."""
    seconds = last_changed_seconds(value)
    if seconds is None:
        return None
    return datetime.fromtimestamp(seconds, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def fetch_time(value: object) -> str | None:
    """A timezone-aware ISO time as ``YYYY-MM-DDTHH:MM:SSZ`` UTC; ``None`` otherwise (fail closed)."""
    if not isinstance(value, str) or not _FETCH_TIME.fullmatch(value):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    try:
        utc = parsed.astimezone(UTC)
    except (OverflowError, ValueError):
        return None
    if not 2000 <= utc.year <= 2999:
        return None
    return utc.strftime("%Y-%m-%dT%H:%M:%SZ")


def _no_project(states: Mapping[str, str]) -> None:
    return None  # ConnectedFeature.value replaces the generic projection


# More than a calendar text has. Home Assistant takes no longer one from the panel.
_LONGEST_TEXT = 65_536


def calendar_title(value: object, limit: int = 120) -> str | None:
    """Strict text policy for calendar fields and other plain labels."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if len(text) > limit or not _valid_label_text(text) or _ENTITY_ID_IN_TEXT.search(text):
        return None
    if _UNSAFE_TEXT.search(text) or any(unicodedata.category(ch) == "Cf" for ch in text):
        return None
    return text


def calendar_display_title(value: object, limit: int = 120) -> str | None:
    """Render plain breadcrumb separators while keeping the full title policy. A title that is too long is cut."""
    if isinstance(value, str) and " > " in value:
        parts = value.split(" > ")
        if all(part and part == part.strip() for part in parts):
            value = " › ".join(parts)
    title = calendar_title(value, _LONGEST_TEXT)
    return title if title is None or len(title) <= limit else title[:limit - 1].rstrip() + "…"


def calendar_display_text(value: object, limit: int) -> str:
    """An event's place or notes for reading, with its own line breaks.

    Every line meets the title policy except for its length. A line that does not
    is replaced, so that a reader knows something is missing. Never use the result
    to decide on a write or to confirm one.
    """
    if not isinstance(value, str):
        return ""
    lines: list[str] = []
    for raw in value.splitlines():
        line = " ".join(raw.split(" ")).strip().replace(" > ", " › ")
        if line and (
            not _valid_label_text(line) or _ENTITY_ID_IN_TEXT.search(line) or _UNSAFE_TEXT.search(line)
            or any(unicodedata.category(ch) == "Cf" for ch in line)
        ):
            line = "[not shown]"
        if line or (lines and lines[-1]):
            lines.append(line)
    text = "\n".join(lines).strip()
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def photo_filter(value: object) -> str | None:
    """The photo frame's displayed filter name as a plain label, or ``None`` (fail closed).

    Whole names only: a name over the limit or with any unsafe part is dropped, never cut.
    """
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or len(text) > _PHOTO_FILTER_UNITS or "/" in text:
        return None
    if not _valid_label_text(text) or text.casefold() in _NO_STATE | {"none", "null"}:
        return None
    if not any(unicodedata.category(ch)[0] in "LNPS" for ch in text):
        return None
    if len(text.encode("utf-16-le")) > 2 * _PHOTO_FILTER_UNITS:
        return None
    if any(unicodedata.category(ch) == "Cf" and ch not in _PHOTO_FILTER_JOINERS for ch in text):
        return None
    if _ENTITY_ID_IN_TEXT.search(text) or _UNSAFE_TEXT.search(text) or _PHOTO_FILTER_UNSAFE.search(text):
        return None
    return text


def _valid_label(label: object) -> bool:
    return isinstance(label, str) and len(label) <= MAX_LABEL_LEN and _valid_label_text(label)


def _valid_label_text(label: str) -> bool:
    if not label.strip():
        return False
    if _HTML_OR_URL.search(label):
        return False
    for ch in label:
        if unicodedata.category(ch) in ("Cc", "Cs", "Co", "Cn", "Zl", "Zp") or ch in _BIDI_CONTROLS:
            return False
    return True


def _timer_display_name(state: str | None) -> str | None:
    if not isinstance(state, str) or not _valid_label(state) or _ENTITY_ID_IN_TEXT.search(state):
        return None
    name = state.strip()
    if name.casefold() in _NO_STATE or _UNNAMED_TIMER.fullmatch(name):
        return None
    if len(name.encode("utf-16-le")) // 2 + len(_RINGING_PREFIX) > _CLIENT_LABEL_LIMIT:
        return None
    return name


def _timer_names(features: list[ConnectedFeature]) -> dict[str, str]:
    counts = Counter(feature.entity for feature in features if feature.group == "timers")
    names: dict[str, str] = {}
    for timer, name, ringing in _KITCHEN_TIMER_SLOTS:
        if counts[timer] == counts[name] == counts[ringing] == 1:
            names[timer] = name
            names[ringing] = name
    return names


def kitchen_alarm_pairs(policy: Policy) -> tuple[tuple[int, str, str], ...]:
    """Only Home pairs verified by the timer binding compiler. Room alarms need no names."""
    home = policy.views.get("home")
    bound = {
        feature.entity: feature.timer_name
        for key in (home.features if home else ())
        if isinstance(feature := policy.features[key], ConnectedFeature)
        and feature.group == "timers" and feature.entities == {feature.entity}
    }
    return tuple(
        (slot, timer, indicator)
        for slot, (timer, name, indicator) in enumerate(_KITCHEN_TIMER_SLOTS, start=1)
        if bound.get(timer) == name == bound.get(indicator)
    )


def lock_helpers(policy: Policy) -> dict[str, str]:
    """The request helper of each entry lock that Home binds one for. They are no items of any view."""
    return {
        feature.entity: feature.pending_helper for feature in policy.features.values()
        if isinstance(feature, ConnectedFeature) and feature.pending_helper is not None
    }


def home_lock_counts(policy: Policy) -> tuple[int, int, int]:
    """How many entry locks Home binds, how many of them have their request helper, and how many exist."""
    home = policy.views.get("home")
    helped = {
        feature.entity: feature.pending_helper is not None for key in (home.features if home else ())
        if isinstance(feature := policy.features[key], ConnectedFeature)
        and feature.group == "locks" and feature.entity in _ENTRY_LOCK_PENDING
    }
    return len(helped), sum(helped.values()), len(_ENTRY_LOCK_PENDING)


def _feature(view_id: str, item: object) -> ConnectedFeature:
    if not isinstance(item, dict) or set(item) != _ITEM_KEYS:
        raise PolicyError("item_shape")
    feature_id, entity, label, group, attributes = (item[k] for k in ("id", "entity", "label", "group", "attributes"))
    if not isinstance(feature_id, str) or not _FEATURE_ID.match(feature_id):
        raise PolicyError("item_id")
    if not isinstance(entity, str) or len(entity) > MAX_ENTITY_LEN or not _ENTITY_ID.match(entity):
        raise PolicyError("item_entity")
    if not _valid_label(label) or label == entity:
        raise PolicyError("item_label")
    groups = HOME_GROUPS if view_id == "home" else ROOM_GROUPS
    if not isinstance(group, str) or group not in groups:
        raise PolicyError("item_group")
    if (
        not isinstance(attributes, list)
        or not all(isinstance(a, str) and a in ATTRIBUTE_KEYS for a in attributes)
        or len(set(attributes)) != len(attributes)
    ):
        raise PolicyError("item_attributes")
    # Some integrations publish the bare object name as the friendly name, alone or before
    # the reading's own name. Match the compiler's fallback for these room rows. Keep custom
    # labels verbatim.
    name, _, reading = label.partition(" ")
    if view_id != "home" and "_" in name and (entity.partition(".")[2] + "_").startswith(name + "_"):
        label = " ".join(filter(None, (name.replace("_", " ").title(), reading)))
    return ConnectedFeature(
        key=feature_id,
        entities=frozenset({entity}),
        project=_no_project,
        attributes=frozenset(attributes),
        entity=entity,
        label=label,
        group=group,
        kind=entity.split(".", 1)[0],
        yard_position=_FRONT_YARD_POSITIONS.get(entity) if view_id == "rooms/front-yard" and group == "lights" else None,
    )


def load_policy(data: object) -> Policy:
    """Validate the private binding and build the read-only policy; reject anything else."""
    if not isinstance(data, dict) or set(data) != {"version", "views"}:
        raise PolicyError("policy_shape")
    version = data["version"]
    if type(version) is not int or version != 1:
        raise PolicyError("policy_version")
    views_data = data["views"]
    if not isinstance(views_data, dict) or set(views_data) != set(VIEW_IDS):
        raise PolicyError("policy_views")
    features: dict[str, ConnectedFeature] = {}
    views: dict[str, ViewSpec] = {}
    withheld: dict[str, str] = {}  # Bound helpers that belong to a lock, by item id.
    for view_id in VIEW_IDS:
        items = views_data[view_id]
        if not isinstance(items, list) or not items or len(items) > MAX_ITEMS_PER_VIEW:
            raise PolicyError("view_items")
        keys: list[str] = []
        declared = [_feature(view_id, item) for item in items]
        timer_names = _timer_names(declared) if view_id == "home" else {}
        lock_entities = [f.entity for f in declared if f.group == "locks" and f.kind == "lock"]
        entry_locks_match = (
            view_id == "home"
            and len(lock_entities) == len(_ENTRY_LOCK_EXPECTATIONS)
            and set(lock_entities) == _ENTRY_LOCK_EXPECTATIONS.keys()
        )
        selectors = [f.entity for f in declared if f.kind == "input_text" and f.group == "lunch"]
        seasons = [f.entity for f in declared if f.kind == "binary_sensor" and f.group == "lunch"]
        bound = Counter(f.entity for f in declared)
        # A helper belongs to its lock. It is read beside the view, so HA can neither keep the
        # view from opening by refusing it nor show it as a card of its own.
        helpers = {
            f.entity for f in declared
            if view_id == "home" and f.group == "locks" and f.kind == "input_select" and bound[f.entity] == 1
            and any(_ENTRY_LOCK_PENDING.get(lock) == f.entity for lock in lock_entities)
        }
        # The current spa sensor takes precedence only if this room binds it.
        # A duplicate current binding fails the same uniqueness check as any room fact.
        use_current_spa = view_id == "rooms/back-yard" and _BACK_YARD_SPA_ENTITY in bound
        for feature in declared:
            entity = feature.entity
            if bound[entity] == 1 and (room_card := _ROOM_CARDS.get((view_id, entity))) is not None:
                feature = replace(
                    feature, label=room_card[0], room_card=room_card, icon_switch=(view_id, entity) in _ICON_SWITCHES,
                )
            if bound[entity] == 1 and (icon := room_icon(view_id, entity)) is not None:
                feature = replace(feature, icon=icon)
            if view_id != "home" and bound[entity] == 1 and not (use_current_spa and entity == _BACK_YARD_SPA_REFERENCE):
                reference = _BACK_YARD_SPA_REFERENCE if use_current_spa and entity == _BACK_YARD_SPA_ENTITY else entity
                if (fact := glance_fact(view_id, feature.kind, reference)) is not None:
                    feature = replace(feature, glance=fact, glance_words=glance_words(view_id, reference))
                if feature.room_card is None and (name := ROOM_NAMES.get((view_id, entity)) or (fact and fact[0])):
                    feature = replace(feature, label=name)
            if feature.group == feature.kind == "climate":
                ids = {f.entity: f.key for f in declared if f.group == "climate" and bound[f.entity] == 1}
                feature = replace(
                    feature, attributes=feature.attributes | _CLIMATE_READS, details=climate_details,
                    members=tuple(ids[sensor] for sensor in _CLIMATE_FLOORS.get(entity, ()) if sensor in ids),
                )
            if feature.group == "timers" and feature.entity in timer_names:
                feature = replace(feature, timer_name=timer_names[feature.entity])
            if view_id == "home" and feature.kind == "sensor" and feature.group in KEYS:
                selection = selectors[0] if len(selectors) == 1 and feature.group == "lunch" else None
                season = seasons[0] if len(seasons) == 1 and feature.group in ("lunch", "schedule") else None
                feature = replace(
                    feature, summary_source=True, selection=selection, season=season,
                    attributes=feature.attributes | KEYS[feature.group] | (
                        {"days", "cycle", "last_updated", "school", "cycle_length", *SCHOOL_FACTS} if feature.group == "schedule" else
                        {"last_updated"} if feature.group == "lunch" else
                        {"countdowns"} if feature.group == "countdown" else
                        {"paused", IDLE_URL_KEY} if feature.group == "notifications" else set()
                    ),
                )
            if view_id == "home" and feature.group == "music" and feature.kind == "media_player":
                feature = replace(feature, speaker_card=True, attributes=feature.attributes | {_MUTED_KEY, *COVER_KEYS, *TRACK_KEYS})
            if view_id != "home" and feature.kind == "media_player":
                feature = replace(feature, cover=True, attributes=feature.attributes | {*COVER_KEYS, *TRACK_KEYS})
            if view_id == "home" and feature.group == "garage" and feature.kind == "cover":
                feature = replace(feature, last_changed=True)  # OP1043 H4p: Home garage covers only
            if view_id == "home" and feature.group == "health" and feature.kind == "input_datetime":
                feature = replace(feature, last_changed=True)  # tells the hour apart that autumn runs twice
            if view_id == "home" and feature.group == "locks" and (helper := _ENTRY_LOCK_PENDING.get(entity)) is not None:
                # A missing lock takes only the "normally unlocked" mark from the others, so that the
                # card cannot say all is well for three doors. Each keeps its own request and error.
                feature = replace(
                    feature, last_changed=True,
                    expect_unlocked=entry_locks_match and _ENTRY_LOCK_EXPECTATIONS[entity] == "unlocked",
                    pending_helper=helper if helper in helpers else None,
                )
            if view_id == "home" and feature.group == "movies" and feature.entity == _MOVIE_PUBLISHER:
                feature = replace(feature, attributes=feature.attributes | {"categories"})
            if view_id == "home" and feature.group == "photos" and feature.entity == _PHOTO_PUBLISHER:
                feature = replace(feature, attributes=feature.attributes | {_PHOTO_FILTER_KEY, PHOTO_URL_KEY})
            if view_id == "home" and feature.group == "photos" and feature.entity == PHOTO_PICKER:
                feature = replace(feature, attributes=feature.attributes | {PHOTO_OPTIONS_KEY})
            if view_id == "home" and feature.group == "photos" and feature.entity == _FETCH_PUBLISHER:
                feature = replace(feature, attributes=feature.attributes | set(_FETCH_KEYS))
            if view_id == "home" and feature.group == "board" and feature.entity == BOARD_PUBLISHER:
                feature = replace(feature, attributes=feature.attributes | {_BOARD_FRAME_KEY, *BOARD_FIELDS})
            if view_id == "home" and feature.group == _CHECKER_GROUP and feature.entity == _CHECKER_PUBLISHER:
                feature = replace(feature, attributes=feature.attributes | {_CHECKER_KEY})  # OP1329
            if feature.key in features or feature.key in withheld:
                raise PolicyError("duplicate_id")
            if entity in helpers:
                withheld[feature.key] = entity
                continue
            features[feature.key] = feature
            keys.append(feature.key)
        shades = {features[key].entity: key for key in keys if bound[features[key].entity] == 1}
        for key in keys:
            preset = SHADE_PRESETS.get((view_id, features[key].entity))
            if preset is not None and preset[0] in shades:
                features[key] = replace(features[key], shade_preset=(shades[preset[0]], *preset[1:]))
        if view_id == "home":
            # A display puts its cameras in key order, and a number counts the places in that order.
            wall = sorted(key for key in keys if features[key].group == "cameras" and features[key].kind == "camera")[:_CAMERA_WALL]
            for key, name in zip(wall, camera_names([features[key].label for key in wall]), strict=True):
                if name != features[key].label:
                    features[key] = replace(features[key], camera_name=name)
        views[view_id] = ViewSpec(view_id, tuple(keys))
    private_inputs = {
        f.entity for f in features.values()
        if f.group == "lunch" and f.kind in ("input_text", "binary_sensor")
    }
    if any(f.entity in private_inputs and f.group != "lunch" for f in features.values()):
        raise PolicyError("private_input")
    entity_ids = {f.entity for f in features.values()} | set(withheld.values())
    if any(f.label in entity_ids for f in features.values()):
        raise PolicyError("item_label")
    profiles = {PROFILE_ID: Profile(PROFILE_ID, frozenset(views))}
    return Policy(features=features, views=views, profiles=profiles)


def checker_prefix(policy: Policy) -> str | None:
    """The health row key prefix, or ``None`` unless Home health binds the health publisher.

    Only that binding authorises the rows (OP1329). The prefix keeps every row key apart
    from every policy key, in any view.
    """
    home = policy.views.get("home")
    for key in home.features if home is not None else ():
        feature = policy.features[key]
        if (
            isinstance(feature, ConnectedFeature)
            and feature.entity == _CHECKER_PUBLISHER
            and feature.group == _CHECKER_GROUP
            and _CHECKER_KEY in feature.attributes
        ):
            return row_prefix(policy.features)
    return None


def overlay_checker_rows(
    model: dict[str, Any],
    prefix: str | None,
    states: Mapping[str, str],
    attributes: Mapping[str, Mapping[str, object]],
) -> None:
    """Add the Home health rows to ``model`` from sanitized upstream data; never replace a key."""
    report = attributes.get(_CHECKER_PUBLISHER, {}).get(_CHECKER_KEY)
    for key, row in checker_rows(states.get(_CHECKER_PUBLISHER), report, prefix).items():
        model.setdefault(key, row)


def overlay_home(
    model: dict[str, Any],
    prefix: str | None,
    states: Mapping[str, str],
    attributes: Mapping[str, Mapping[str, object]],
    *, now: datetime,
) -> None:
    """What Home gets on top of the policy, for the live gateway and for ``project_view`` alike."""
    overlay_checker_rows(model, prefix, states, attributes)
    add_school_cards(model, now=now)
    add_sky(model, now)
    add_target_words(model, now)


def project_view(
    policy: Policy,
    view_id: str,
    states: Mapping[str, str],
    attributes: Mapping[str, Mapping[str, object]],
) -> dict[str, Any]:
    """The view's flat model from HA states and attributes, exactly as the gateway sends it.

    Forecast and calendar detail need the live gateway and are not part of it.
    School guard inputs stay on the server. A missing, unavailable or unknown entity has
    ``state: None`` and no attributes. Only the feature's allowlisted attribute keys
    with bounded scalar values appear.
    """
    if view_id not in policy.views:
        raise PolicyError("unknown_view")
    clean: dict[str, dict[str, object]] = {}
    for entity, allowed in policy.entity_attributes.items():
        data = attributes.get(entity, {})
        clean[entity] = {k: v for k in allowed if k in data and (v := upstream_value(k, data[k])) is not None}
    model = policy.project(view_id, states, clean)
    if view_id == "home":
        overlay_home(model, checker_prefix(policy), states, clean, now=datetime.now(UTC))
    else:
        add_room_glance(model)
    add_row_words(model)
    add_row_facts(model)
    return model
