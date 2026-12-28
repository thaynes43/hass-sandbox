"""Gateway core: admission, per-display sessions, epochs, commands and telemetry."""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
import logging
import random
from collections import OrderedDict, deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from starlette.websockets import WebSocket

from panel_gateway import protocol as p
from panel_gateway.board_keeper import Keeper
from panel_gateway.board_shown import SHOWN, board_item, overlay_board, shown_frame
from panel_gateway.calendar_feed import CalendarFeed, CalendarFetcher, CalendarLimits
from panel_gateway.calendar_layout import home_card, stand_in
from panel_gateway.checker_rows import hide_notes
from panel_gateway.clock import Clock, MonotonicClock, wait_for
from panel_gateway.config import DisplayIdentity, GatewayConfig, token_digest
from panel_gateway.connected import (
    ConnectedFeature,
    checker_prefix,
    kitchen_alarm_pairs,
    lock_helpers,
    overlay_home,
)
from panel_gateway.entry_locks import Ask, EntryLocks
from panel_gateway.policy import (
    ActionSpec,
    FeatureSpec,
    PolicyError,
    Profile,
    ServiceCall,
)
from panel_gateway.room_glance import add_room_glance
from panel_gateway.row_words import add_row_facts, add_row_words
from panel_gateway.school_card import hide_people
from panel_gateway.transport import Transport
from panel_gateway.upstream import Dispatch, Upstream, UpstreamError
from panel_gateway.weather_home import FIELDS as WEATHER_FIELDS
from panel_gateway.weather_home import HomeWeather, utc_now

log = logging.getLogger("panel_gateway")
# Nothing configures the loggers above in the pod. The web server's is the one that reaches its log.
pod_log = logging.getLogger("uvicorn.error")

SESSION_COOKIE = "panel_session"
_MAX_TOKEN_LEN = 256


class TokenBucket:
    def __init__(self, clock: Clock, burst: int, per_second: float) -> None:
        self._clock = clock
        self._burst = float(burst)
        self._rate = per_second
        self._tokens = float(burst)
        self._at = clock.now()

    def take(self) -> bool:
        now = self._clock.now()
        self._tokens = min(self._burst, self._tokens + (now - self._at) * self._rate)
        self._at = now
        if self._tokens >= 1.0:
            self._tokens -= 1.0
            return True
        return False


# One entity of these is one device, unless HA lists others behind it. Anything else may reach several, like a scene.
_DEVICES = frozenset({"light", "switch", "fan", "cover", "media_player", "climate", "lock"})
_SHADE_MOTIONS = frozenset({"shade_open", "shade_close", "position", "tilt", "key_tilt_open", "key_tilt_close"})


def _stops_door(action: ActionSpec, call: ServiceCall | None) -> bool:
    """Whether this is the Stop of a garage door."""
    return (
        call is not None and call.domain == "cover" and call.service == "stop_cover"
        and action.action_id == action.feature + ".stop_door"
    )


# A door that HA's present report still shows moving this long after HA took its Stop takes another one. This is only
# right for an opener with a real Stop. Its controller sends a Stop of its own, and nothing while it sees no motion.
# Where "stop" is a press of the wall button, a second one would start a door that has stopped by now.
_STOP_AGAIN_SECONDS = 3.0
# A shade takes its Stop whether it reports a motion or not. So a second one within this time counts as any other press.
_SHADE_STOP_SECONDS = 1.0
# What was given on a view goes on when the display leaves it. A command of a card may go out this long after that,
# and one for a device, which starts something that nobody watches any more, only this long.
_CARD_SECONDS = 10.0
_DEVICE_SECONDS = 5.0
NOT_DONE = "Given before leaving, not done: %s, %s"  # the kind of device or card, and why. No name.
# An answer of HA that takes this long is worth a line in the log.
_SLOW_SECONDS = 1.0


@dataclass(eq=False)
class _Queued:
    request_id: str
    epoch: int
    generation: int
    action: ActionSpec
    args: Any
    call: ServiceCall | None = None
    state: str | None = None  # what HA reported of the target when the command was accepted
    confirming: bool = False
    initial_value: Any = None
    interrupted: bool = False
    seen: int = 0  # the last report of the target that ``_arrival`` has judged
    under_way: bool = False  # the target has reported the motion that this command started
    ended: str | None = None  # the answer to it since that motion ended
    answer: str | None = None  # the last result sent to the display
    asked: Ask | None = None  # what every display shows of a lock command, once it was sent
    silent: bool = False  # nobody answered it: neither HA with a failure nor the target
    due: float | None = None  # when it is too old to go out
    overtaken: bool = False  # a door's or a shade's motion that still waited here when its Stop was given
    taken: float | None = None  # when HA took it
    replaced: bool = False  # a door's Stop that did not end the motion, once another one was given
    group: bool = False  # HA lists several devices behind its target
    after: set[_Queued] = field(default_factory=set)  # what was given before it on this display and has to end first
    turn: asyncio.Event = field(default_factory=asyncio.Event)  # nothing of that is left, or it never goes out
    sent: float | None = None  # when it went to HA
    refusal: str = "no answer"  # why it was not done, for the log
    left: bool = False  # the display has left the view since
    number: int = field(default_factory=itertools.count().__next__)

    @property
    def door_stop(self) -> bool:
        return _stops_door(self.action, self.call)

    @property
    def door_motion(self) -> bool:
        return (
            self.call is not None and self.call.domain == "cover"
            and self.call.service in ("open_cover", "close_cover")
            and self.action.action_id in (self.action.feature + ".open_door", self.action.feature + ".close_door")
        )

    @property
    def shade_stop(self) -> bool:
        return (
            self.call is not None and self.call.domain == "cover" and self.call.service == "stop_cover"
            and self.action.action_id == self.action.feature + ".shade_stop"
        )

    @property
    def shade_motion(self) -> bool:
        return (
            self.call is not None and self.call.domain == "cover"
            and self.action.action_id.removeprefix(self.action.feature + ".") in _SHADE_MOTIONS
        )

    @property
    def scene(self) -> bool:
        return self.call is None or self.call.domain not in _DEVICES

    @property
    def many(self) -> bool:
        """Whether it reaches several devices, and the gateway cannot tell which ones."""
        return self.scene or self.group

    @property
    def entry(self) -> bool:
        """Open, Close, Lock and Unlock."""
        return self.door_motion or (self.call is not None and self.call.domain == "lock")

    @property
    def kind(self) -> str:
        """What kind of device it is for, for the log."""
        kind = "device" if self.call is None else self.call.domain
        if kind == "cover":
            kind = "door" if self.door_stop or self.door_motion else "shade"
        return kind + (" group" if self.group else "")

    def follows(self, prior: _Queued) -> bool:
        """Whether that one, given before on the same display, has to have its answer before this one goes out.

        One device gets its commands in the order they were given, also when a scene or a group is among them. A door
        or a lock waits for everything. HA carries out the others side by side, so nobody waits for a slow device. Only
        the shades share one hub, and HA gives that one command at a time. Here a Stop can still pass them, but not there.
        """
        if self.door_stop or prior.door_stop:
            return False
        if self.shade_stop:
            # It waits for nobody's answer. But a movement that is still in the line would start behind it. The
            # shade's own ones never go out any more. For a scene, or where a group is concerned, it goes last.
            return prior.sent is None and (
                prior.scene or (prior.shade_motion and (prior.group or self.group))
            )
        if self.shade_motion and prior.shade_motion:
            return True
        return self.many or self.entry or prior.many or self.action.feature == prior.action.feature or (
            self.call is not None and prior.call is not None and self.call.entity_id == prior.call.entity_id
        )

    def stops(self, motion: _Queued) -> bool:
        """Whether this is the Stop for that motion: a garage's or a shade's own, never the other's."""
        return (self.door_stop and motion.door_motion) or (self.shade_stop and motion.shade_motion)

    def repeats(self, stop: _Queued, now: float) -> bool:
        """Whether this is a further Stop of a door that did not heed that one. Intake has seen that it moves."""
        return self.door_stop and stop.door_stop and stop.taken is not None and now - stop.taken >= _STOP_AGAIN_SECONDS

    @property
    def turns(self) -> bool:
        """Whether it was given to a door on its way. That door has to stop before it can go the other way."""
        return self.door_motion and self.state in ("opening", "closing")

    def ends(self, motion: _Queued) -> bool:
        """Whether this may go out while that motion has no answer yet, and is what ends it: its Stop, or a
        later command that turns the door round while it moves that way."""
        return self.stops(motion) or (
            self.turns and motion.door_motion and self.state == motion.action.motion and self.number > motion.number
        )

    @property
    def reserved_target(self) -> str | None:
        if self.call is None or (self.call.volume_level is None and not self.action.reserve_target):
            return None
        return self.call.entity_id


@dataclass(eq=False)
class CardWork:
    """One request of a card."""

    epoch: int
    view_id: str
    given: int | None  # the command it belongs to, by the display's own count. A plain reading belongs to none.
    left: bool = False  # the display has left the view since that command was given
    card: str = ""  # known once its body has been read


@dataclass(eq=False)
class _Left:
    """A view that the display has left before everything given on it had ended.

    It backs only that, and nothing new. What such a command needs of HA stays subscribed as long.
    """

    view_id: str
    generation: int
    at: float
    given: set[int]  # commands of cards that were named and have not gone out: each may, once
    under_way: set[CardWork | _Queued]
    ended: asyncio.Event = field(default_factory=asyncio.Event)

    def drop(self, work: CardWork | _Queued) -> None:
        self.under_way.discard(work)
        if not (self.given or self.under_way):
            self.ended.set()


class Gateway:
    def __init__(
        self,
        config: GatewayConfig,
        transport: Transport,
        clock: Clock | None = None,
        rng: random.Random | None = None,
        calendar_fetcher: CalendarFetcher | None = None,
        calendar_wall: Callable[[], datetime] | None = None,
        calendar_limits: CalendarLimits | None = None,
        wall: Callable[[], datetime] = utc_now,
    ) -> None:
        self.config = config
        self.clock: Clock = clock or MonotonicClock()
        policy = config.policy
        home = policy.views.get("home")
        self._forecast_features = tuple(
            feature for key in (home.features if home is not None else ())
            if isinstance(feature := policy.features[key], ConnectedFeature)
            and feature.group == feature.kind == "weather"
            and "temperature" in feature.attributes
        )
        self._forecast_entities = frozenset(feature.entity for feature in self._forecast_features)
        # OP1329: set only when Home health binds the health check publisher.
        self._checker_prefix = checker_prefix(policy)
        attribute_keys = dict(policy.entity_attributes)
        # Whether a reading was measured or set decides who may see its past. No display gets the word itself.
        for feature in policy.features.values():
            if isinstance(feature, ConnectedFeature) and feature.kind == "sensor" and "device_class" in feature.attributes:
                attribute_keys[feature.entity] = attribute_keys.get(feature.entity, frozenset()) | {"state_class"}
        # Read for Home's weather only. The projection still carries just the approved fields.
        self._wall = wall
        self._calendar_wall = calendar_wall or wall
        self._weather = HomeWeather()
        for entity in self._forecast_entities:
            attribute_keys[entity] = attribute_keys.get(entity, frozenset()) | WEATHER_FIELDS
        if config.photo_settings:
            from panel_gateway.config import ConfigError
            from panel_gateway.photo_config import FETCH_FIELDS
            from panel_gateway.photo_settings import FETCHER, PUBLISHERS, VIEWER

            photo_entities = {
                feature.entity for key in (home.features if home else ())
                if isinstance(feature := policy.features[key], ConnectedFeature) and feature.group == "photos"
            }
            if not PUBLISHERS <= photo_entities:
                raise ConfigError("Photo settings require both Home photo publishers")
            # Cache under fixed publishers only. Never add these private fields to
            # the shared policy projection, the public Home snapshot or telemetry.
            attribute_keys[FETCHER] = attribute_keys.get(FETCHER, frozenset()) | (
                FETCH_FIELDS - {"config_save_error", "paused_filters", "status"}
            )
            attribute_keys[VIEWER] = attribute_keys.get(VIEWER, frozenset()) | {
                "paused", "interval_seconds", "pause_auto_resume_s",
            }
        self._home_players: frozenset[str] = frozenset()
        # The card actions installed for control displays, named to them with their Home snapshot.
        self.card_names: tuple[str, ...] = ()
        # The same for the rooms whose own thermostat or speaker may act.
        self.room_cards: dict[str, tuple[str, ...]] = {}
        self._alarm_pairs = kitchen_alarm_pairs(policy) if config.card_actions else ()
        self._alarm_entities = frozenset(entity for _, timer, indicator in self._alarm_pairs for entity in (timer, indicator))
        self._board = board_item(policy)
        self.keeper: Keeper | None = None
        if config.board_url:
            self.keeper = Keeper(config.board_url, config.board_token, self.clock, self._model_changed)
        # Says in the rows of a view what this display may ask the past of. Set where the history is mounted.
        self.mark_past: Callable[[str, dict[str, Any], bool], None] | None = None
        changed = config.policy.last_changed_entities
        if config.card_actions:
            from panel_gateway.music_actions import TARGETS

            self._home_players = TARGETS & policy.entity_ids & frozenset(
                call.entity_id for call in policy.allowed_calls if call.domain == "media_player"
            )
            # Tie a ringing slot to the start of that alarm, even if a later run
            # has the same duration and label. This mark is never a feature field.
            changed = changed | (policy.view_entities("home") & {
                f"input_boolean.kitchen_timer_{n}_ringing" for n in (1, 2, 3)
            })
        self.upstream = Upstream(
            transport=transport,
            url=config.ha_url,
            token=config.ha_token,
            entity_ids=config.policy.entity_ids,  # allowlist; the live scope follows active views
            allowed_calls=config.policy.allowed_calls,
            attribute_keys=attribute_keys,
            photo_settings=config.photo_settings,
            clock=self.clock,
            rng=rng or random.Random(),  # jitter only, not security
            limits=config.limits,
            forecast_entities=self._forecast_entities,
            weather_extras=True,
            observed_attributes=config.policy.confirm_attributes,
            observed_states=config.policy.confirm_state_entities,
            unknown_calls=config.policy.unknown_calls,
            last_changed_entities=changed,
            optional_entities=frozenset(lock_helpers(policy).values()) | ({SHOWN} if self._board else frozenset()),
            tracker=config.chime_tracker if config.card_actions else None,
        )
        self.locks = EntryLocks(policy, self.upstream, self.clock, wall, self._model_changed)
        self.upstream.add_listener(self.locks)
        # The seven-day calendar feed exists only when a fetcher is explicitly wired.
        self.calendar: CalendarFeed | None = None
        if calendar_fetcher is not None:
            feed = CalendarFeed(
                calendar_fetcher,
                config.policy,
                self.upstream,
                self.clock,
                self._model_changed,
                wall=calendar_wall,
                limits=calendar_limits,
            )
            if feed.sources:
                self.calendar = feed
                self.upstream.add_listener(feed)
        self._epochs = itertools.count(1)
        self._sessions: set[Session] = set()
        self._seen: dict[str, OrderedDict[str, None]] = {}
        self.shades_stopped: dict[str, float] = {}  # per feature, when a display last gave it a Stop
        self.denials: dict[str, int] = {}
        self.telemetry: dict[str, dict[str, float]] = {
            name: {"count": 0, "sum": 0.0, "max": 0.0} for name in p.TELEMETRY_FIELDS
        }

    async def start(self) -> None:
        await self.upstream.start()
        if self.calendar is not None:
            await self.calendar.start()
        if self.keeper is not None:
            await self.keeper.start()

    async def stop(self) -> None:
        self.locks.stop()
        if self.keeper is not None:
            await self.keeper.stop()
        if self.calendar is not None:
            await self.calendar.stop()
        await self.upstream.stop()

    def _model_changed(self) -> None:
        for session in list(self._sessions):
            session.model_changed()

    def project(self, view_id: str) -> dict[str, Any]:
        """The policy projection with any authorised Home detail available now."""
        model = self.config.policy.project(view_id, self.upstream.states, self.upstream.attributes)
        self.locks.overlay(view_id, model)
        if view_id == "home":
            if self.keeper is None:
                overlay_board(model, self._board, self.upstream.optional)
            else:
                self.keeper.overlay(model, self._board, shown_frame(self.upstream.optional.get(SHOWN, ("",))[0]))
            for feature in self._forecast_features:
                item = model.get(feature.key)
                if item is not None and item["state"]:
                    self._weather.overlay(
                        item, feature.entity,
                        daily=self.upstream.forecast(feature.entity, "daily"),
                        hourly=self.upstream.forecast(feature.entity, "hourly"),
                        attributes=self.upstream.attributes.get(feature.entity, {}),
                        updated=self.upstream.updated.get(feature.entity),
                        sun=self.upstream.forecast(feature.entity, "sun") or {},
                        now=self._wall(),
                    )
            # Before the calendar overlay, which treats every model key as taken.
            overlay_home(model, self._checker_prefix, self.upstream.states, self.upstream.attributes, now=self._wall())
        else:
            add_room_glance(model)
        add_row_words(model)
        calendars = {key: [item] for key, item in model.items() if view_id == "home" and item.get("group") == "calendar"}
        if self.calendar is not None:
            model = self.calendar.overlay(view_id, model, calendars)
        listed = {key: item for key, item in model.items() if view_id == "home" and item.get("group") == "calendar"}
        if card := home_card(listed, now := self._calendar_wall()):
            # Beside the first entry: the card, and the week that the sheet shows while the calendar itself cannot be read.
            first = next(item for item in listed.values() if item["kind"] == "calendar")
            first["agenda"] = card
            if week := stand_in(calendars, now):
                first["week"] = week
        add_row_facts(model)
        return model

    @property
    def session_count(self) -> int:
        return len(self._sessions)

    def scope(self) -> frozenset[str]:
        """Entities the authorised, active views of connected displays need right now."""
        scope = frozenset(e for s in self._sessions if s.view_id is not None for e in s._view_scope())
        scope |= frozenset(e for s in self._sessions for v in s.left_views() for e in self.config.policy.view_entities(v))
        # A speaker's sheet, on Home or in its room, tells and moves the others that it can play together with.
        if self._home_players and self.config.lan_controls is not None and any(
            any(v == "home" or "music" in self.room_cards.get(v or "", ()) for v in (s.view_id, *s.left_views()))
            and not s._closed and s.identity.profile_id == s.profile.profile_id == "lan-room-controls"
            for s in self._sessions
        ):
            return scope | self._home_players
        return scope

    @property
    def home_active(self) -> bool:
        """Whether an admitted display currently has Home open."""
        return any(session.view_id == "home" for session in self._sessions)

    @property
    def open_views(self) -> frozenset[str]:
        """Every view that an admitted display has open."""
        return frozenset(session.view_id for session in self._sessions if session.view_id is not None)

    def view_active(self, view_id: str) -> bool:
        """Whether an admitted display has ``view_id`` open with a ready snapshot HA still backs."""
        if not any(
            s.view_id == view_id and not s._closed and s.ready and s.epoch is not None
            and s.generation == self.upstream.generation
            for s in self._sessions
        ):
            return False
        return self.upstream.scope_ready(self.config.policy.view_entities(view_id))

    async def refresh_scope(self) -> None:
        scope = self.scope()
        # Rooms can bind the same entities. Only an active Home view needs their detail.
        home = self.home_active
        if self.calendar is not None:
            self.calendar.set_scope(scope if home else frozenset())
        if self.keeper is not None:
            self.keeper.set_open(home)
        # They share one subscription. The board stays in it, so that a change of view does not drop a lock's request.
        beside = self.locks.helpers(s.view_id for s in self._sessions)
        await self.upstream.set_scope(
            scope, forecast_demand=self._forecast_entities if home else frozenset(),
            optional=beside | {SHOWN} if home or beside else beside,
        )

    def next_epoch(self) -> int:
        return next(self._epochs)

    def deny(self, reason: str, display: str = "-") -> None:
        self.denials[reason] = self.denials.get(reason, 0) + 1
        log.warning("deny reason=%s display=%s", reason, display)

    def first_use(self, display_id: str, request_id: str) -> bool:
        """Record a command request ID for this display; False if it was already used."""
        seen = self._seen.setdefault(display_id, OrderedDict())
        if request_id in seen:
            return False
        seen[request_id] = None
        while len(seen) > self.config.limits.dedup_per_display:
            seen.popitem(last=False)
        return True

    def record_telemetry(self, metrics: dict[str, float]) -> None:
        for name, value in metrics.items():
            agg = self.telemetry[name]
            agg["count"] += 1
            agg["sum"] += value
            agg["max"] = max(agg["max"], value)

    def health(self) -> tuple[int, dict[str, str]]:
        if self.upstream.available:
            return 200, {"status": "ok", "upstream": "available"}
        return 503, {"status": "degraded", "upstream": "unavailable"}

    def metrics(self) -> dict[str, Any]:
        return {
            "sessions": len(self._sessions),
            "upstreamAvailable": self.upstream.available,
            "upstreamReconnects": self.upstream.reconnects,
            "upstreamFailedAttempts": self.upstream.failed_attempts,
            "denials": dict(self.denials),
            "telemetry": {k: dict(v) for k, v in self.telemetry.items()},
        }

    async def handle(self, ws: WebSocket) -> None:
        admitted = self._admit(ws)
        if isinstance(admitted, int):
            return await ws.close(code=admitted)  # before accept: the handshake is refused
        identity, profile = admitted
        # Reserve capacity before yielding. An unaccepted session has no view
        # and contributes nothing to the upstream scope.
        session = Session(self, ws, identity, profile)
        self._sessions.add(session)
        try:
            await ws.accept()
            self.upstream.add_listener(session)
            await session.run()
        finally:
            self.upstream.remove_listener(session)
            self._sessions.discard(session)
            with contextlib.suppress(Exception):
                await self.refresh_scope()  # release this display's scope

    def _admit(self, ws: WebSocket) -> tuple[DisplayIdentity, Profile] | int:
        origin = ws.headers.get("origin")
        if origin is None or origin not in self.config.allowed_origins:
            self.deny("origin")
            return p.CLOSE_FORBIDDEN
        if self.config.lan_displays:
            identity = self.config.via_ingress(ws.headers.getlist("x-forwarded-for"))
        else:
            token = ws.cookies.get(SESSION_COOKIE)
            identity = None
            if token and len(token) <= _MAX_TOKEN_LEN:
                identity = self.config.displays.get(token_digest(token))
        if identity is None:
            self.deny("identity")
            return p.CLOSE_UNAUTHENTICATED
        profile = self.config.policy.profiles.get(identity.profile_id)
        if profile is None:
            self.deny("profile", identity.display_id)
            return p.CLOSE_FORBIDDEN
        limits = self.config.limits
        same = sum(1 for s in self._sessions if s.identity.display_id == identity.display_id)
        if len(self._sessions) >= limits.max_sessions or same >= limits.max_sessions_per_display:
            self.deny("session_limit", identity.display_id)
            return p.CLOSE_BUSY
        return identity, profile


class Session:
    """One authenticated display connection."""

    def __init__(self, gw: Gateway, ws: WebSocket, identity: DisplayIdentity, profile: Profile) -> None:
        self.gw = gw
        self.ws = ws
        self.identity = identity
        self.profile = profile
        limits = gw.config.limits
        self.limits = limits
        self.view_id: str | None = None
        self._opening: asyncio.Task[None] | None = None
        self.request_id: str | None = None
        self.epoch: int | None = None
        self.generation: int | None = None  # upstream generation the current snapshot came from
        self.ready = False  # the current snapshot was taken with this view's scope initialised
        self.chimes = False  # the current snapshot tells this display to sound its timers from the start
        self.seq = 0
        self.model: dict[str, Any] = {}
        self._send_lock = asyncio.Lock()
        self._done = asyncio.Event()
        self._closed = False
        self._wake = asyncio.Event()
        self._availability_changed = False
        self._state_changed = asyncio.Event()
        self._probes: OrderedDict[str, float] = OrderedDict()  # unanswered, and when each was sent
        # When the newest frame left that the display had read before its next command: a heartbeat it
        # has answered, or the snapshot whose epoch the command names. No command is older than that.
        self._read = gw.clock.now()
        # Probes that time a view (config.time_views): when its snapshot left, and when the display had read it.
        self._timed: dict[str, tuple[float, float | None]] = {}
        self._since = gw.clock.now()
        self._probe_ids = itertools.count(1)
        self._last_refresh_minute = int(gw.clock.now() // 60)
        self._last_echo = gw.clock.now()
        self._last_telemetry: float | None = None
        self._inbound = TokenBucket(gw.clock, limits.inbound_burst, limits.inbound_per_second)
        self._commands = TokenBucket(gw.clock, limits.command_burst, limits.command_per_second)
        self._line: list[_Queued] = []  # what HA has not answered yet, in the order it was given
        self._cards: set[CardWork] = set()  # requests of cards under way
        self._spent: deque[int] = deque(maxlen=p.MAX_GIVEN)  # commands of cards that went out on this view
        self._left: dict[int, _Left] = {}  # by the epoch that each view had
        self._tasks: set[asyncio.Task[None]] = set()
        # Other sessions may target this same entity. Disconnect removes this session.
        self._reserved_targets: dict[str, list[_Queued]] = {}

    # -- upstream callbacks (synchronous) --------------------------------------------

    def upstream_changed(self) -> None:
        self._state_changed.set()
        self._state_changed = asyncio.Event()
        self._wake.set()

    def upstream_availability(self, available: bool) -> None:
        self._availability_changed = True
        self.upstream_changed()

    def model_changed(self) -> None:
        """Derived content changed (calendar feed, a lock's request): re-project, without touching confirmations."""
        self._wake.set()

    # -- lifecycle -------------------------------------------------------------------

    def _spawn(self, coro: Any) -> asyncio.Task[None]:
        task: asyncio.Task[None] = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def run(self) -> None:
        reader = asyncio.ensure_future(self._reader())
        done_wait = asyncio.ensure_future(self._done.wait())
        try:
            await asyncio.wait({reader, done_wait}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            self._closed = True
            for task in [reader, done_wait, *self._tasks]:
                task.cancel()
            for task in [reader, done_wait, *list(self._tasks)]:
                with contextlib.suppress(BaseException):
                    await task

    async def close(self, code: int) -> None:
        if self._closed:
            return
        self._closed = True
        with contextlib.suppress(Exception):
            await self.ws.close(code=code)
        self._done.set()

    async def _send(self, msg: dict[str, Any]) -> None:
        if self._closed:
            return
        try:
            await self.ws.send_text(json.dumps(msg, separators=(",", ":")))
        except Exception:  # noqa: BLE001 - peer gone
            self._closed = True
            self._done.set()

    def deny(self, reason: str) -> None:
        self.gw.deny(reason, self.identity.display_id)

    # -- inbound ---------------------------------------------------------------------

    async def _receive_text(self) -> str | None:
        msg = await self.ws.receive()
        if msg["type"] == "websocket.disconnect":
            # 1001 is a page that was left or loaded again. 1006 is one that died, or a link that broke.
            self._note("Panel gone: code %s after %d s", msg.get("code"), self.gw.clock.now() - self._since)
            return None
        text = msg.get("text")
        if text is None:
            raise p.ProtocolError("binary")
        assert isinstance(text, str)
        return text

    async def _reader(self) -> None:
        try:
            try:
                first = await wait_for(self.gw.clock, self._receive_text(), self.limits.hello_timeout)
            except TimeoutError:
                self.deny("hello_timeout")
                return await self.close(p.CLOSE_TIMEOUT)
            if first is None:
                return
            hello = p.parse(first, self.limits.max_message_bytes)
            if not isinstance(hello, p.Hello):
                raise p.ProtocolError("hello_required")
            if not self._view_allowed(hello.view_id):
                self.deny("view_not_allowed")
                return await self.close(p.CLOSE_FORBIDDEN)
            # Which build a wall runs, and no more: no address and no name of a display.
            role = "control display" if self.identity.profile_id == self.profile.profile_id == "lan-room-controls" else "viewer"
            pod_log.info("Panel connected: build %s, %s", hello.build or "not named", role)
            self._open(hello.view_id, hello.request_id)
            self._spawn(self._heartbeat())
            self._spawn(self._pump())
            while not self._closed:
                text = await self._receive_text()
                if text is None:
                    return
                if not self._inbound.take():
                    self.deny("rate")
                    return await self.close(p.CLOSE_RATE)
                try:
                    await self._handle(text)
                except p.ProtocolError as exc:
                    if exc.request_id is None:
                        raise
                    # A malformed command with a valid request ID is answered, not fatal.
                    self.deny(f"command_{exc.reason}")
                    await self._send(p.result(exc.request_id, "rejected"))
        except p.ProtocolError as exc:
            self.deny(exc.reason)
            await self.close(exc.code)
        finally:
            self._done.set()

    async def _handle(self, text: str) -> None:
        try:
            msg = p.parse(text, self.limits.max_message_bytes)
        except p.TelemetryError as exc:
            self.deny(exc.reason)
            return
        if isinstance(msg, p.View):
            if not self._view_allowed(msg.view_id):
                self.deny("view_not_allowed")
                return await self.close(p.CLOSE_FORBIDDEN)
            self._leave(msg.given)
            self._open(msg.view_id, msg.request_id)
        elif isinstance(msg, p.HeartbeatEcho):
            if msg.probe_id in self._probes:
                self._read = max(self._read, self._probes.pop(msg.probe_id))
                self._last_echo = self.gw.clock.now()
                await self._time_echo(msg.probe_id)
        elif isinstance(msg, p.Command):
            await self._command(msg)
        elif isinstance(msg, p.Telemetry):
            now = self.gw.clock.now()
            if self._last_telemetry is not None and now - self._last_telemetry < self.limits.telemetry_min_interval:
                self.deny("telemetry_rate")
                return
            self._last_telemetry = now
            self.gw.record_telemetry(msg.metrics)
            self._note("Panel measured: %s", ", ".join(f"{name} {value:.0f}" for name, value in sorted(msg.metrics.items())))
        else:
            raise p.ProtocolError("unexpected_hello")

    def _room_alarms(self) -> bool:
        """A shared upstream subscription never confers access on another display."""
        return (
            bool(self.gw._alarm_pairs) and not self._closed and self.gw.config.lan_controls is not None
            and self.identity.profile_id == self.profile.profile_id == "lan-room-controls"
            and self.view_id is not None and self.view_id.startswith("rooms/")
            and self._view_allowed(self.view_id) and self._view_allowed("home")
        )

    def _view_scope(self) -> frozenset[str]:
        assert self.view_id is not None
        scope = self.gw.config.policy.view_entities(self.view_id)
        return scope | self.gw._alarm_entities if self._room_alarms() else scope

    def _scope_ready(self) -> bool:
        """HA has sent the first event for every entity the current view reads, on this connection."""
        return self.gw.upstream.scope_ready(self._view_scope())

    def _project(self) -> dict[str, Any]:
        assert self.view_id is not None
        model = self.gw.project(self.view_id)
        if self.ready and self._room_alarms():
            states = self.gw.upstream.states
            ringing = [
                slot for slot, timer, indicator in self.gw._alarm_pairs
                if states.get(timer) == "idle" and states.get(indicator) == "on"
            ]
            if ringing:
                # Reserved camelCase key outside the binding ID alphabet.
                # No timer names, command tickets or Home grants enter a room.
                model["ringingSlots"] = ringing
        if self.view_id == "home" and not self._may_act():
            hide_notes(model)
            hide_people(model)
        elif self.view_id == "home" and self.gw.keeper is not None:
            self.gw.keeper.open(model, self.gw._board)
        if self.gw.mark_past is not None:
            self.gw.mark_past(self.view_id, model, self._may_act())
        return model

    def _may_act(self) -> bool:
        """One of the displays that the household chose for control. Every other one only looks."""
        return (
            self.gw.config.lan_controls is not None
            and self.identity.profile_id == self.profile.profile_id == "lan-room-controls"
        )

    def _view_allowed(self, view_id: str) -> bool:
        return p.valid_view_id(view_id) and view_id in self.gw.config.policy.views and view_id in self.profile.views

    # -- commands given on a view that was left --------------------------------------

    def _leave(self, given: frozenset[int]) -> None:
        """Let what was given on this view end by itself. ``given`` names the commands of cards that have not ended for
        the display. It could give them until now, so this grants it nothing. One of them that is not here yet, or
        that first has to read, may still come, and no other. Nor does a request that has not yet said what it wants."""
        epoch = self.epoch
        if epoch is None or self.view_id is None or self.generation is None or not self.ready or not self._may_act():
            return
        cards = {work for work in self._cards if work.epoch == epoch and (work.card or work.given in given)}
        under_way: set[CardWork | _Queued] = {*cards, *(item for item in self._line if item.epoch == epoch)}
        left = _Left(self.view_id, self.generation, self.gw.clock.now(), set(given - set(self._spent)), under_way)
        for work in under_way:
            work.left = True
            if isinstance(work, _Queued) and work.entry:
                work.turn.set()  # If it still waits, it never goes out, and its door is free for others.
        if left.given or under_way:
            self._left[epoch] = left
            self._spawn(self._let_go(epoch, left))

    async def _let_go(self, epoch: int, left: _Left) -> None:
        with contextlib.suppress(TimeoutError):
            await wait_for(self.gw.clock, left.ended.wait(), _CARD_SECONDS)
        del self._left[epoch]
        await self.gw.refresh_scope()

    def left_views(self) -> list[str]:
        return [left.view_id for left in self._left.values()]

    def _behind(self, epoch: int) -> _Left | None:
        """The view of that epoch, if it was left and still stands behind what was given on it."""
        left = self._left.get(epoch)
        return left if left is not None and left.generation == self.gw.upstream.generation else None

    def takes(self, epoch: int, given: int | None) -> bool:
        """Whether a request of a card may name this epoch: the present one, or one left with this very command."""
        return self.epoch == epoch or (
            (left := self._behind(epoch)) is not None and given in left.given
            and not any(isinstance(work, CardWork) and work.given == given for work in left.under_way)  # one at a time
        )

    def begin(self, epoch: int, given: int | None) -> CardWork:
        """The caller has asked ``takes`` in the same step."""
        left = self._left.get(epoch)
        view_id = self.view_id if left is None else left.view_id
        assert view_id is not None
        work = CardWork(epoch, view_id, given, left is not None)
        self._cards.add(work)
        if left is not None:
            left.under_way.add(work)
        return work

    def end(self, work: CardWork, *, sent: bool) -> None:
        """A command that did not go out may be tried again."""
        self._cards.discard(work)
        if (left := self._left.get(work.epoch)) is not None:
            if sent and work.given is not None:
                left.given.discard(work.given)
            left.drop(work)
        elif sent and work.given is not None:
            self._spent.append(work.given)

    def backs(self, work: CardWork) -> bool:
        """Whether the view that this request was made on still stands behind it."""
        if work.epoch == self.epoch:
            return self.ready and self.generation == self.gw.upstream.generation
        return (left := self._behind(work.epoch)) is not None and work in left.under_way

    # -- state stream ----------------------------------------------------------------

    def _open(self, view_id: str, request_id: str) -> None:
        """Answer the newest request. A room that still waits for HA never holds up the way back Home."""
        if self._opening is not None:
            self._opening.cancel()
        self.epoch = None  # no command is valid from here until the snapshot
        self._opening = self._spawn(self._activate(view_id, request_id))
        self._opening.add_done_callback(self._opened)

    def _opened(self, opening: asyncio.Task[None]) -> None:
        if not opening.cancelled() and opening.exception() is not None:
            log.info("view failed kind=%s display=%s", type(opening.exception()).__name__, self.identity.display_id)
            self._done.set()  # the display reconnects rather than wait for an answer that never comes

    async def _activate(self, view_id: str, request_id: str) -> None:
        self.view_id = view_id
        self.request_id = request_id
        self.epoch = None  # no command is valid while the scope moves
        now = self.gw.clock.now
        asked = now()
        async with self._send_lock:
            turn = now()
            await self.gw.refresh_scope()
            read = now()
            await self._snapshot()
            sent = now()
            self._note(
                "View %s answered in %d ms: waited %d, house %d, sent %d%s", "home" if view_id == "home" else "room",
                *(1000 * t for t in (sent - asked, turn - asked, read - turn, sent - read)), "" if self.ready else ", not ready",
            )
            if self.gw.config.time_views:
                await self._probe((sent, None))

    async def _time_echo(self, probe_id: str) -> None:
        """The display echoes in order. The first echo follows the snapshot, the second one the work it caused."""
        if (timed := self._timed.pop(probe_id, None)) is None:
            return
        sent, shown = timed
        now = self.gw.clock.now()
        if shown is None:
            await self._probe((sent, now))
        else:
            self._note("View read by the display after %d ms, free again after %d ms", 1000 * (shown - sent), 1000 * (now - sent))

    def _note(self, line: str, *values: object) -> None:
        """One line with times only: no room, name or address."""
        if self.gw.config.time_views:
            pod_log.info(line + ", %s", *values, "control display" if self._may_act() else "viewer")

    async def _snapshot(self) -> None:
        """Send a snapshot of the current view under a new epoch. Caller holds the send lock.

        It reports ``available`` only once HA has initialised this view's scope; until
        then commands under its epoch are refused and a fresh snapshot follows when ready.
        """
        assert self.view_id is not None and self.request_id is not None
        upstream = self.gw.upstream
        self.epoch = self.gw.next_epoch()
        self._read = self.gw.clock.now()
        self.generation = upstream.generation
        self.ready = self._scope_ready()
        self.chimes = self._chimes()
        self.seq = 0
        self.model = self._project()
        await self._send(
            p.snapshot(
                self.request_id,
                self.view_id,
                self.epoch,
                self.ready,
                self.model,
                grants=self._snapshot_grants(),
                cards=self._snapshot_cards(),
            )
        )

    def _snapshot_cards(self) -> tuple[str, ...]:
        """Name the card actions this view may use, so its buttons need no question first.

        Presentation metadata, as with grants: the card route checks every request again.
        ``chime`` is no action. It tells the kitchen's own display, in every view, to sound
        its timers from the start.
        """
        if not (self.ready and self._controls()):
            return ()
        names = self.gw.card_names if self.view_id == "home" else self.gw.room_cards.get(self.view_id or "", ())
        return (*names, "chime") if self.chimes else names

    def _controls(self) -> bool:
        return (
            self.gw.config.lan_controls is not None
            and self.identity.profile_id == self.profile.profile_id == "lan-room-controls"
        )

    def _chimes(self) -> bool:
        """The original's rule: the display is at the tracked address, or named in the setting."""
        config = self.gw.config
        tracked = config.lan_displays.get(self.gw.upstream.address or "")
        return self._controls() and "timer" in self.gw.card_names and (
            self.identity == tracked or self.identity.display_id in config.chime_displays
        )

    def _snapshot_grants(self) -> list[str] | None:
        """Advertise only explicitly compiled actions in this admitted view.

        This is presentation metadata; command authority still comes from the
        admitted profile and the existing command guards.
        """
        pilot = (
            self.identity.profile_id == self.profile.profile_id == "kitchen-light-pilot"
            and self.view_id == "rooms/kitchen-dining"
        )
        controls = (
            self.gw.config.lan_controls is not None
            and self.identity.profile_id == self.profile.profile_id == "lan-room-controls"
            and self.view_id is not None
        )
        if not self.ready or not (pilot or controls):
            return None
        assert self.view_id is not None
        policy = self.gw.config.policy
        view = policy.views[self.view_id]
        grants = []
        for action_id in sorted(self.profile.actions):
            action = policy.actions.get(action_id)
            if action is None or action.feature not in view.features:
                continue
            feature = policy.features[action.feature]
            if controls:
                if action in feature.actions:
                    grants.append(action_id)
                continue
            if (
                not isinstance(feature, ConnectedFeature)
                or (feature.kind, feature.group) != ("light", "lights")
                or feature.entities != frozenset({feature.entity})
                or action_id not in {feature.key + ".set", feature.key + ".level"}
                or action not in feature.actions
                or any(call.domain != feature.kind or call.entity_id != feature.entity for call in action.allowed_calls)
            ):
                continue
            grants.append(action_id)
        return grants or None

    async def _resync_if_new_generation(self) -> bool:
        """Publish a readiness change with a fresh snapshot.

        A pre-restart or not-yet-initialised snapshot is replaced once the view's scope
        is ready. A ready snapshot whose scope stops being initialised while HA stays
        available is replaced by an ``available:false`` one, so readiness is never
        advertised for an uninitialised subscription. The kitchen display at another address is
        told the same way. During an outage the heartbeat
        reports it and the next generation resyncs.
        """
        async with self._send_lock:
            if self.view_id is None:
                return False
            if not self._scope_ready():
                if not (self.ready and self.gw.upstream.available):
                    return False
            elif self.ready and self.generation == self.gw.upstream.generation and self.chimes == self._chimes():
                return False
            await self._snapshot()
            return True

    async def _emit_diff(self) -> None:
        async with self._send_lock:
            if self.view_id is None or self.epoch is None or not self.ready:
                return  # never diff onto a snapshot taken before the scope was initialised
            if self.generation != self.gw.upstream.generation or not self._scope_ready():
                return  # nor from a cache this snapshot's scope and generation do not cover
            new = self._project()
            changes = {k: v for k, v in new.items() if self.model.get(k) != v or k not in self.model}
            removed = sorted(k for k in self.model if k not in new)
            if not changes and not removed:
                return
            self.model = new
            self.seq += 1
            await self._send(p.diff(self.epoch, self.seq, changes, removed))

    async def _pump(self) -> None:
        while not self._closed:
            await self._wake.wait()
            self._wake.clear()
            if self._availability_changed:
                self._availability_changed = False
                await self._probe()
            if not await self._resync_if_new_generation():
                await self._emit_diff()

    async def _probe(self, timed: tuple[float, float | None] | None = None) -> None:
        probe_id = f"hb-{next(self._probe_ids)}"
        self._probes[probe_id] = self.gw.clock.now()
        while len(self._probes) > 8:
            self._probes.popitem(last=False)
        if timed is not None:
            self._timed = {probe_id: timed}  # one view at a time: a newer one replaces it
        await self._send(p.heartbeat(probe_id, self.gw.upstream.available))

    async def _heartbeat(self) -> None:
        clock = self.gw.clock
        while not self._closed:
            await clock.sleep(self.limits.heartbeat_interval)
            if clock.now() - self._last_echo >= self.limits.heartbeat_timeout:
                self.deny("heartbeat_timeout")
                return await self.close(p.CLOSE_TIMEOUT)
            await self._probe()
            # A menu can roll over even if its source posts no event at the daily cutoff.
            if self.view_id == "home" and self._clock_refresh_due():
                self._wake.set()

    def _clock_refresh_due(self) -> bool:
        minute = int(self.gw.clock.now() // 60)
        if minute == self._last_refresh_minute:
            return False
        self._last_refresh_minute = minute
        return True

    # -- commands --------------------------------------------------------------------

    async def _command(self, cmd: p.Command) -> None:
        reason, status, call = self._check_command(cmd)
        if reason is not None:
            self.deny(reason)
            return await self._send(p.result(cmd.request_id, status))
        action = self.gw.config.policy.actions[cmd.action_id]
        assert self.generation is not None and call is not None
        # Check and reserve without yielding. The reservation covers time
        # waiting in the queue as well as dispatch and confirmation.
        item = _Queued(cmd.request_id, cmd.epoch, self.generation, action, cmd.args, call, self._state(action, call))
        item.group = self.gw.upstream.is_group(call.entity_id)
        if action.timely and cmd.heard is not None and not item.door_stop:
            item.due = self._read + cmd.heard / 1000 + self.limits.press_age
        target, now = item.reserved_target, self.gw.clock.now()
        # Only a separately granted Stop can overlap a motion: a garage's, while the
        # door moves, or a shade's. So can the opposite of a garage door's motion. It
        # holds its own reservation until its answer, even if the original command
        # finishes first or belongs to another display. A Stop that HA took and the door did not heed
        # gives way to the next one.
        if target is not None and any(
            not (item.ends(prior) or item.repeats(prior, now))
            for session in self.gw._sessions for prior in session._reserved_targets.get(target, ())
        ):
            self.deny("volume_pending" if call.volume_level is not None else "target_pending")
            return await self._send(p.result(cmd.request_id, "rejected"))
        if item.door_stop or item.shade_stop:
            # It takes no place in the line: HA may take 5 seconds to answer each command, and the door or the shade
            # moves on. A motion of it that is still in the line, here or at another display, was given before it.
            # That one never goes out any more, whatever becomes of the Stop. One that was sent is past the check
            # of this mark.
            assert target is not None
            for session in self.gw._sessions:
                for prior in session._reserved_targets.get(target, ()):
                    if item.stops(prior):
                        prior.overtaken = True
                        prior.turn.set()  # it is answered now
                    if item.repeats(prior, now):
                        prior.replaced = True
                        session.upstream_changed()
            if item.shade_stop:
                self.gw.shades_stopped[action.feature] = now
        elif sum(not (prior.door_stop or prior.shade_stop) for prior in self._line) > self.limits.command_queue:
            self.deny("command_queue_full")
            return await self._send(p.result(cmd.request_id, "rejected"))
        item.after = {prior for prior in self._line if item.follows(prior)}
        if not item.after:
            item.turn.set()
        self._line.append(item)
        if target is not None:
            self._reserved_targets.setdefault(target, []).append(item)
        self._spawn(self._carry_out(item))

    def _check_command(self, cmd: p.Command) -> tuple[str | None, str, ServiceCall | None]:
        if not self.gw.first_use(self.identity.display_id, cmd.request_id):
            return "duplicate_request", "rejected", None
        action = self.gw.config.policy.actions.get(cmd.action_id)
        if not self._commands.take() and not (action is not None and self._may_stop(action)):
            return "command_rate", "rejected", None
        if cmd.epoch != self.epoch:
            return "stale_epoch", "rejected", None
        if action is None or cmd.action_id not in self.profile.actions:
            return "action_not_allowed", "rejected", None
        assert self.view_id is not None
        if action.feature not in self.gw.config.policy.views[self.view_id].features:
            return "action_not_in_view", "rejected", None
        try:
            action.validate_args(cmd.args)
            call = action.service_call(cmd.args)
        except PolicyError as exc:
            return str(exc), "rejected", None
        # A Stop has the longer time, on its way and in the queue: late is better than never. It can only end a
        # motion, never begin one, and it goes out only while the door reports one.
        if self._late(action, None if _stops_door(action, call) else cmd.heard):
            return "late_command", "rejected", None
        if not self.gw.upstream.available:
            return "upstream_unavailable", "error", None
        if self.generation != self.gw.upstream.generation:
            return (
                "stale_generation",
                "rejected",
                None,
            )  # snapshot predates the current HA connection
        if not self.ready or not self._scope_ready():
            return "scope_not_ready", "error", None  # HA has not sent this view's first event yet
        if action.feature not in self.model or not self.gw.upstream.controllable(call.entity_id, allow_unknown=action.allow_unknown):
            return "target_unavailable", "rejected", None  # never shown as controllable, or HA lacks it
        if not action.permits(cmd.args, self._state(action, call)):
            return "target_ineligible", "rejected", None  # the opted-in rule refuses HA's latest state
        if not self._admits(action, cmd.args):
            return "target_ineligible", "rejected", None  # the opted-in rule refuses HA's latest value
        return None, "accepted", call

    def _may_stop(self, action: ActionSpec) -> bool:
        """The presses before it do not cost a door or a shade its Stop. Only one can be under way for each of them."""
        if action.action_id == action.feature + ".stop_door":
            return True
        last = self.gw.shades_stopped.get(action.feature)
        return action.action_id == action.feature + ".shade_stop" and (
            last is None or self.gw.clock.now() - last >= _SHADE_STOP_SECONDS
        )

    def _late(self, action: ActionSpec, heard: float | None = None) -> bool:
        """Whether a door or lock command may have been held up on its way from the display.

        Frames arrive in the order they were sent, so this needs no clock of the display and holds
        however slow the link is. It counts from when a frame was sent, not from when its answer came:
        an answer can be held up together with the command.

        ``heard`` is how many ms before the command the display had read that frame. It can only make
        the time shorter: a figure that cannot be true, longer than the frame is old, refuses as well.
        """
        if not action.timely:
            return False
        age = self.gw.clock.now() - self._read
        return age >= self.limits.command_age or (
            heard is not None and not -0.1 <= age - heard / 1000 < self.limits.press_age
        )

    def _state(self, action: ActionSpec, call: ServiceCall) -> str | None:
        return self.gw.upstream.target_state(call.entity_id, allow_unknown=action.allow_unknown)

    def _admits(self, action: ActionSpec, args: Any) -> bool:
        """The opted-in ``admit`` rule on the feature's latest value from HA's scoped cache."""
        if action.admit is None:
            return True
        upstream = self.gw.upstream
        feature = self.gw.config.policy.features[action.feature]
        value = feature.value(upstream.states, upstream.attributes)
        for entity in feature.entities:
            self.gw.locks.mark(entity, value)
        return action.admits(args, value)

    async def _carry_out(self, item: _Queued) -> None:
        try:
            await item.turn.wait()
            await self._dispatch(item)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - one command never ends the session
            log.info(
                "command error kind=%s display=%s",
                type(exc).__name__,
                self.identity.display_id,
            )
            await self._answer(item, "error")
        finally:
            self._line.remove(item)
            for later in self._line:
                later.after.discard(item)
                if not later.after:
                    later.turn.set()
            if (left := self._left.get(item.epoch)) is not None:
                left.drop(item)
            if item.left and item.answer in ("rejected", "error"):
                pod_log.info(NOT_DONE, item.kind, item.refusal)
            if not item.confirming:
                self._release_target(item)

    def _release_target(self, item: _Queued) -> None:
        if (target := item.reserved_target) is not None:
            held = self._reserved_targets[target]
            held.remove(item)
            if not held:
                del self._reserved_targets[target]
            if item.door_stop or item.shade_stop or item.turns:
                for session in self.gw._sessions:  # A motion that waited for this answer can give its own.
                    session.upstream_changed()
            if item.asked is not None:
                self.gw.locks.answer(target, item.asked, None if item.silent else item.answer)

    async def _refuse(self, item: _Queued, reason: str, status: str = "rejected") -> None:
        self.deny(reason)
        item.refusal = reason
        await self._answer(item, status)

    async def _answer(self, item: _Queued, status: str) -> None:
        item.answer = status
        await self._send(p.result(item.request_id, status))

    def _interrupt_motion(self, stop: _Queued, entity_id: str, generation: int) -> None:
        # An ACK, a timeout or an unrelated change is never proof of a stop. A shade that does
        # not report its movement gives no proof at all: there the accepted Stop ends the motion's
        # command, so that nobody waits for an end it was told not to reach. It claims no more.
        for session in self.gw._sessions:
            for prior in session._reserved_targets.get(entity_id, ()):
                if stop.ends(prior) and prior.generation == generation:
                    prior.interrupted = True
                    session.upstream_changed()

    async def _dispatch(self, item: _Queued) -> None:
        # Re-check policy and connection state at dispatch, before any service call.
        if self._closed:
            return
        if item.interrupted or item.overtaken:
            return await self._answer(item, "interrupted")
        # A previously queued motion must not restart a stopped door or shade
        # while the Stop is still awaiting its own correlated observation.
        if (target := item.reserved_target) is not None and any(
            prior.ends(item) for session in self.gw._sessions
            for prior in session._reserved_targets.get(target, ())
        ):
            return await self._refuse(item, "target_pending")
        # After a stall of the link, a door's Stop and the change of view behind it can arrive together. It was
        # given on the view that shows the door, and it waited for nothing here. No door or lock starts to move for
        # somebody who has left its view. Anything else does, but not much later. A shade's Stop only ends something.
        left = None if item.epoch == self.epoch else self._left.get(item.epoch)
        if item.epoch != self.epoch and not item.door_stop and (left is None or item.entry or not (
            item.shade_stop or self.gw.clock.now() - left.at < _DEVICE_SECONDS
        )):
            return await self._refuse(item, "stale_epoch_at_dispatch")
        if item.action.action_id not in self.profile.actions:
            return await self._refuse(item, "action_not_allowed")
        # It waited for the commands before it. The display may be gone since, or whoever pressed.
        if self._late(item.action) or (item.due is not None and self.gw.clock.now() >= item.due):
            return await self._refuse(item, "late_command_at_dispatch")
        if not self.gw.upstream.available:
            return await self._refuse(item, "upstream_unavailable", "error")
        if item.generation != self.gw.upstream.generation or (left is None and item.generation != self.generation):
            return await self._refuse(item, "stale_generation_at_dispatch")
        if left is None and not self._scope_ready():
            return await self._refuse(item, "scope_not_ready_at_dispatch", "error")
        try:
            call = item.action.service_call(item.args)
            if item.call is not None and item.call != call:
                raise PolicyError("call_changed")
            if not self.gw.upstream.controllable(call.entity_id, allow_unknown=item.action.allow_unknown):
                return await self._refuse(item, "target_unavailable_at_dispatch")
            # No await between this check and the call being sent: a change queued while
            # the command waited is judged here, on HA's latest state.
            state = self._state(item.action, call)
            if (item.action.same_state and state != item.state) or not item.action.permits(item.args, state) or not (
                self._admits(item.action, item.args)
            ):
                return await self._refuse(item, "target_ineligible_at_dispatch")
            if item.action.confirm_observation is not None or item.action.settled is not None:
                feature = self.gw.config.policy.features[item.action.feature]
                item.initial_value = feature.value(self.gw.upstream.states, self.gw.upstream.attributes)

            def sending() -> None:
                item.sent = self.gw.clock.now()
                # Every display shows this as asked of the lock. A command that is still queued,
                # or is refused before it leaves, is news only to the display that made it.
                if call.domain == "lock":
                    item.asked = self.gw.locks.ask(call.entity_id, call.service)

            dispatch = await self.gw.upstream.call_service(call, item.generation, sending)
            item.taken = self.gw.clock.now()
            self._time(item, "answered")
        except PolicyError as exc:
            return await self._refuse(item, str(exc))
        except UpstreamError as exc:
            item.refusal = str(exc)
            item.silent = str(exc) in ("timeout", "disconnected")
            self._time(item, "gave no answer" if item.silent else "refused")
            log.info("command error kind=%s display=%s", exc, self.identity.display_id)
            if item.interrupted:  # A Stop was faster than this answer, and the door has reported that it stands.
                return await self._answer(item, "interrupted")
            # A thermostat may report minutes later, so its display waits on after an "error". Not after a no.
            refused = call.domain == "climate" and not item.silent
            return await self._answer(item, "rejected" if refused else "error")
        await self._answer(item, "accepted")
        self._spawn(self._confirm(item, call.entity_id, dispatch))
        item.confirming = True

    def _time(self, item: _Queued, what: str) -> None:
        """One line for a slow answer, with the kind of device and the time only."""
        if item.sent is None or (seconds := self.gw.clock.now() - item.sent) < _SLOW_SECONDS:
            return
        pod_log.info("House slow: %s %s after %.1f s", item.kind, what, seconds)

    async def _confirm(self, item: _Queued, entity_id: str, dispatch: Dispatch) -> None:
        try:
            if item.action.settled is not None and item.action.settled(item.initial_value):
                self._interrupt_motion(item, entity_id, dispatch.generation)
                return await self._answer(item, "confirmed")
            await self._await_observation(item, entity_id, dispatch)
        finally:
            self._release_target(item)

    async def _await_observation(self, item: _Queued, entity_id: str, dispatch: Dispatch) -> None:
        """Confirm only on a post-dispatch HA observation of the target, never on the ACK or cache.

        ``_confirm`` has already answered an action whose ``settled`` rule held at dispatch.
        """
        clock = self.gw.clock
        upstream = self.gw.upstream
        feature = self.gw.config.policy.features[item.action.feature]
        timeout = self.limits.confirm_timeout if item.action.confirm_timeout is None else item.action.confirm_timeout
        deadline = clock.now() + timeout
        while not self._closed:
            if item.interrupted:
                return await self._answer(item, "interrupted")
            if item.replaced:
                return await self._answer(item, "error")
            if upstream.generation != dispatch.generation:
                break  # HA reconnected: nothing on the new connection proves this command
            observed_rule = item.action.confirm_observation
            if item.action.arrived is not None and (ended := self._arrival(item, entity_id, dispatch)) is not None:
                return await self._answer(item, ended)
            if item.action.motion is not None:
                pass  # Only its own arrival answers it.
            elif observed_rule is not None:
                for states, reported in upstream.correlated_observations(entity_id, dispatch, item.action.require_context):
                    attributes = {key: value for key, value in reported.items() if key in item.action.confirm_attributes}
                    if observed_rule(item.args, item.initial_value, states.get(entity_id), attributes):
                        return await self._answer(item, "confirmed")
            else:
                for value in self._correlated_values(item.action, feature, entity_id, dispatch):
                    # Judge this observation, never a mix with the cache now.
                    if item.action.confirm(item.args, value):
                        self._interrupt_motion(item, entity_id, dispatch.generation)
                        return await self._answer(item, "confirmed")
            remaining = deadline - clock.now()
            if remaining <= 0:
                break
            changed = self._state_changed
            with contextlib.suppress(TimeoutError):
                await wait_for(clock, changed.wait(), remaining)
        if item.ended is not None:  # A Stop still waits, but this is known.
            return await self._answer(item, item.ended)
        item.silent = True
        log.info(
            "command error kind=confirmation_timeout display=%s",
            self.identity.display_id,
        )
        await self._answer(item, "error")

    def _arrival(self, item: _Queued, entity_id: str, dispatch: Dispatch) -> str | None:
        """The answer in where the target went, also once HA has dropped the call's context."""
        action = item.action
        assert action.arrived is not None
        for report in self.gw.upstream.reports(entity_id, dispatch, item.seen):
            item.seen = report.seq
            if item.ended is not None:
                break
            there = action.arrived(item.args, report.state, report.known)
            if action.motion is None:
                if report.late and there:
                    item.ended = "confirmed"
                continue
            if report.state is None or not (item.under_way or report.own):
                continue  # It names no state, or somebody else moves the target.
            if report.state == action.motion:
                item.under_way = True
                self._interrupt_motion(item, entity_id, dispatch.generation)
            elif there and (
                item.under_way or not item.turns or report.state != "open" or report.known.get("current_position") is not None
            ):
                # Only "open" without a position may also be the stop before the turn.
                self._interrupt_motion(item, entity_id, dispatch.generation)
                item.ended = "confirmed"
            elif item.under_way:
                item.ended = "error"
        # A Stop or a turn that waits for its own answer speaks first: where the door rests may be its doing.
        stopping = any(
            prior.ends(item) for session in self.gw._sessions for prior in session._reserved_targets.get(entity_id, ())
        )
        return None if stopping else item.ended

    def _correlated_values(
        self, action: ActionSpec, feature: FeatureSpec, entity_id: str, dispatch: Dispatch
    ) -> list[Any]:
        """The feature's value at each correlated observation of the target.

        Legacy actions see the observation's states only, exactly as before. An action
        with ``confirm_attributes`` also sees the target's attributes as that one
        observation reported them: an observation without them projects without them.
        """
        upstream = self.gw.upstream
        if not action.confirm_attributes:
            return [feature.value(states) for states in upstream.correlated_states(entity_id, dispatch, action.require_context)]
        return [
            feature.value(states, {entity_id: {k: v for k, v in reported.items() if k in action.confirm_attributes}})
            for states, reported in upstream.correlated_observations(entity_id, dispatch, action.require_context)
        ]
