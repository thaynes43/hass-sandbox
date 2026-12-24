"""Per-display demand for Home camera stills over one shared broker (OP1276).

An adapter the gateway itself never imports: it adds no endpoint, message, dependency
or thread. Only the LAN runtime builds one, behind its explicit camera opt-in
(``panel/runtime/serve.py``). It sits between the real :class:`Gateway` sessions and one shared :class:`~panel_gateway.camera_stills.CameraStills`. The
broker sees only the union of keys that authorised displays want now; each display
is checked again on its own before it receives a frame.

A display may want or receive a still only while all of these hold, re-checked
before and after every await:

* its :class:`Session` is still admitted by the gateway and not closing, and its
  profile is the broker's profile and allows Home;
* its active view is Home and the caller names the exact epoch of its open Home
  snapshot, which was taken with the Home scope ready;
* HA is available, the snapshot's generation is the current one, and the Home scope
  is initialised on this connection;
* the key is a Home camera key this display declared under that epoch, its demand
  has not expired, and HA reports a usable state for its entity.

Demand is dropped on view change (new epoch), disconnect, upstream availability loss,
generation change or 150 seconds in which the display neither made an admitted media
request nor took a part of a running stream (:meth:`CameraGrant.keep`). A fetch is
refused once its display stops qualifying, even if another display receives the
same frame. Callers pass only a session object the gateway built, an epoch and
opaque keys. Entity IDs, URLs and upstream detail stay in this module or the
broker. Errors carry one fixed reason from :data:`REASONS`.

A display that qualifies for a key can also be given a :class:`CameraGrant` by
:meth:`CameraViews.grant`: the same checks as a still, held open and re-checked by
:meth:`CameraGrant.valid`. It is the one place the policy's entity ID is handed to
another server-side reader (a selected stream); it holds no URL and nothing the caller
supplied but the opaque key.

Lifecycle hooks a mount must invoke (the gateway is not changed here):

* :meth:`CameraViews.attach` once after the gateway starts. It registers this object
  as an upstream listener, so availability, generation and entity state changes
  re-scope the broker automatically.
* On view change call :meth:`CameraViews.refresh` synchronously when ``_activate``
  clears the epoch, before its first scope or snapshot await. Do the same at every
  snapshot epoch rollover. On disconnect call :meth:`CameraViews.leave` as soon as
  the session is marked closed, before any cleanup await, and refresh after removal.
  Waiting until the transition finishes can start a queued upstream read after
  demand has ended, even though the post-read check refuses delivery.
* :meth:`CameraViews.close` before the broker is closed. The broker belongs to its
  owner; this adapter only empties its scope.
"""

from __future__ import annotations

import itertools
import logging
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from typing import Final, Literal

from panel_gateway.camera_stills import (
    HOME_VIEW,
    MAX_CAMERAS,
    CameraStills,
    StillError,
    home_cameras,
)
from panel_gateway.connected import PROFILE_ID
from panel_gateway.gateway import Gateway, Session

log = logging.getLogger("panel_gateway.camera_views")

_DEMAND_IDLE_SECONDS: Final = 150.0  # a display whose release was lost, or that stopped reading

Reason = Literal[
    "not_authorized", "invalid_request", "unknown_camera", "not_in_scope",
    "throttled", "busy", "unavailable", "closed",
]
REASONS: Final[frozenset[str]] = frozenset(
    {
        "not_authorized", "invalid_request", "unknown_camera", "not_in_scope",
        "throttled", "busy", "unavailable", "closed",
    }
)


class CameraViewError(Exception):
    """A still is refused; ``reason`` is one fixed value from :data:`REASONS`."""

    def __init__(self, reason: Reason) -> None:
        super().__init__(reason)
        self.reason: Reason = reason


@dataclass(frozen=True, slots=True, eq=False)
class _Demand:
    """One marker per continuously requested key within a Home epoch."""

    epoch: int
    generation: int
    keys: Mapping[str, object]
    expires_at: float


@dataclass(frozen=True, slots=True, eq=False)
class CameraGrant:
    """One display may read one Home camera for as long as :meth:`valid` holds.

    ``entity_id`` comes from the trusted policy and is for a server-side reader only:
    never send it to a display, log it or build it from anything a caller supplied.
    """

    key: str
    entity_id: str
    _check: Callable[[], bool]
    _renew: Callable[[], None]

    def valid(self) -> bool:
        """Whether the display still qualifies right now. Check before every use."""
        try:
            return self._check()
        except Exception:  # noqa: BLE001 - a fault while checking is a refusal
            return False

    def keep(self) -> None:
        """The display just took a part of its stream, so it still shows it. Call after each delivery.

        Cameras stay on screen for as long as someone leaves them open. Touch says nothing
        about that, but a display that still reads its stream does. This never revives a grant.
        """
        if self.valid():
            self._renew()


class CameraViews:
    """Gate one shared :class:`CameraStills` broker by live gateway session state."""

    def __init__(
        self,
        gateway: Gateway,
        stills: CameraStills,
        *,
        profile_id: str = PROFILE_ID,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        policy = gateway.config.policy
        cameras = home_cameras(policy, profile_id)
        if not stills.matches(policy, profile_id):
            raise ValueError("the broker must be built from the gateway policy and profile")
        self._gw = gateway
        self._stills = stills
        self._profile_id = profile_id
        self._cameras = cameras
        self._home_entities = policy.view_entities(HOME_VIEW)
        self._clock = clock
        self._demands: dict[Session, _Demand] = {}
        self._attached = False
        self._closed = False

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def displays(self) -> int:
        """How many sessions held demand as of the last refresh."""
        return len(self._demands)

    # --- lifecycle hooks ------------------------------------------------------------

    def attach(self) -> None:
        """Listen to the upstream so availability, generation and state changes re-scope."""
        if self._closed:
            raise CameraViewError("closed")
        if not self._attached:
            self._gw.upstream.add_listener(self)
            self._attached = True
        self.refresh()

    def close(self) -> None:
        """Stop listening, forget every display and empty the broker scope. Idempotent."""
        if self._closed:
            return
        self._closed = True
        if self._attached:
            self._gw.upstream.remove_listener(self)
            self._attached = False
        self._demands.clear()
        self._apply(frozenset())

    def leave(self, session: Session) -> None:
        """Forget one display's demand now (view left, disconnect) and re-scope the broker."""
        if self._demands.pop(session, None) is not None:
            self.refresh()

    def refresh(self) -> frozenset[str]:
        """Drop demand that no longer qualifies and give the broker what remains.

        Synchronous and cheap (sessions x nine keys). Returns the broker scope applied.
        """
        if self._closed:
            return frozenset()
        generation = self._gw.upstream.generation
        now = self._clock()
        for session, demand in list(self._demands.items()):
            if (now >= demand.expires_at or demand.generation != generation
                    or not self._authorized(session, demand.epoch)):
                del self._demands[session]
        wanted = frozenset(
            key for demand in self._demands.values() for key in demand.keys if self._usable(key)
        )
        return self._apply(wanted)

    # Upstream listener (synchronous, called from the upstream task: must never raise).

    def upstream_changed(self) -> None:
        self._safe_refresh()

    def upstream_availability(self, available: bool) -> None:
        self._safe_refresh()

    # --- display requests -----------------------------------------------------------

    def demand(self, session: Session, epoch: object, keys: Iterable[object]) -> frozenset[str]:
        """Replace what ``session`` wants under its open Home ``epoch``; empty clears it."""
        if self._closed or self._stills.closed:
            raise CameraViewError("closed")
        if not self._authorized(session, epoch):
            # Check stored demand against its own epoch. A delayed request
            # for a previous view cannot withdraw the current view's demand.
            self.refresh()
            raise CameraViewError("not_authorized")
        if isinstance(keys, (str, bytes)):
            raise CameraViewError("invalid_request")
        try:
            batch = list(itertools.islice(iter(keys), MAX_CAMERAS + 1))
        except TypeError:
            raise CameraViewError("invalid_request") from None
        if len(batch) > MAX_CAMERAS:
            raise CameraViewError("invalid_request")
        if not all(isinstance(key, str) and key in self._cameras for key in batch):
            raise CameraViewError("unknown_camera")
        wanted = frozenset(key for key in batch if isinstance(key, str))
        assert isinstance(epoch, int)
        if wanted:
            # Revoke expired demand before reusing markers or adding keys back to scope.
            self.refresh()
            generation = self._gw.upstream.generation
            prior = self._demands.get(session)
            # Retain a key's marker only across uninterrupted demand. A leave
            # followed by a re-add cannot revive an old outstanding read.
            markers: Mapping[str, object] = {}
            expires_at = self._clock() + _DEMAND_IDLE_SECONDS
            if prior and prior.epoch == epoch and prior.generation == generation:
                markers = prior.keys
                expires_at = prior.expires_at
            self._demands[session] = _Demand(
                epoch, generation, {key: markers.get(key, object()) for key in wanted}, expires_at,
            )
        else:
            self._demands.pop(session, None)
        self.refresh()
        return wanted

    async def get(self, session: Session, epoch: object, key: object) -> bytes:
        """One still for ``key`` if ``session`` still qualifies once it is ready."""
        demand, key = self._admit(session, epoch, key)
        try:
            data = await self._stills.get(key)
        except StillError as exc:
            self._recheck(session, demand, key)  # a stale display learns it is stale, not why the fetch failed
            raise CameraViewError(exc.reason) from None
        self._recheck(session, demand, key)
        return data

    def grant(self, session: Session, epoch: object, key: object, *, offline: bool = False) -> CameraGrant:
        """Standing permission for ``key`` if ``session`` qualifies for a still of it now.

        Nothing is read. The grant stops being valid on view change, a new epoch,
        disconnect, upstream loss, a new generation, inactivity, or when the display
        stops demanding the key (a later re-add does not revive it). It also stops while HA
        reports the camera itself unavailable, unless ``offline`` says that the caller shows
        others beside it.
        """
        demand, name = self._admit(session, epoch, key, offline=offline)

        def check() -> bool:
            if self._stills.closed:
                return False
            try:
                self._recheck(session, demand, name, offline=offline)
            except CameraViewError:
                return False
            return True

        def renew() -> None:
            current = self._demands[session]
            self._demands[session] = replace(current, expires_at=self._clock() + _DEMAND_IDLE_SECONDS)

        return CameraGrant(name, self._cameras[name], check, renew)

    # --- internals ------------------------------------------------------------------

    def _admit(self, session: Session, epoch: object, key: object, *, offline: bool = False) -> tuple[_Demand, str]:
        """Renew standing demand only when admitting a browser media request."""
        if self._closed or self._stills.closed:
            raise CameraViewError("closed")
        self.refresh()
        demand = self._demands.get(session)
        if demand is None or demand.epoch != epoch or not self._authorized(session, epoch):
            raise CameraViewError("not_authorized")
        if not isinstance(key, str) or key not in self._cameras:
            raise CameraViewError("unknown_camera")
        if key not in demand.keys:
            raise CameraViewError("not_in_scope")
        if not offline and not self._usable(key):
            raise CameraViewError("unavailable")
        self._demands[session] = replace(demand, expires_at=self._clock() + _DEMAND_IDLE_SECONDS)
        return demand, key

    def _recheck(self, session: Session, demand: _Demand, key: str, *, offline: bool = False) -> None:
        """After an await: the same demand must still stand and still qualify."""
        if self._closed:
            raise CameraViewError("closed")
        current = self._demands.get(session)
        if current is not None and self._clock() >= current.expires_at:
            self.refresh()
            raise CameraViewError("not_authorized")
        if (current is None or current.keys.get(key) is not demand.keys[key]
                or not self._authorized(session, demand.epoch)):
            raise CameraViewError("not_authorized")
        if demand.generation != self._gw.upstream.generation or not (offline or self._usable(key)):
            raise CameraViewError("unavailable")

    def _authorized(self, session: Session, epoch: object) -> bool:
        gw = self._gw
        upstream = gw.upstream
        # The gateway's own admission record: a session leaves it on disconnect, and is
        # marked closed while it shuts down. Both are read, never changed.
        if session not in gw._sessions or session._closed:
            return False
        profile = session.profile
        if session.identity.profile_id != profile.profile_id:
            return False
        if profile.profile_id != self._profile_id:
            # Only the compiler's additional display profile shares this broker.
            # Sessions still need their exact admission, view, epoch and live scope.
            controls = gw.config.lan_controls
            if (self._profile_id != PROFILE_ID or controls is None
                    or session.identity not in controls.lan_displays.values()
                    or profile.views != controls.policy.profiles[PROFILE_ID].views):
                return False
        if gw.config.policy.profiles.get(profile.profile_id) is not profile or HOME_VIEW not in profile.views:
            return False
        if type(epoch) is not int or session.view_id != HOME_VIEW or session.epoch != epoch:
            return False
        if not session.ready or session.generation != upstream.generation:
            return False
        return upstream.scope_ready(self._home_entities)

    def _usable(self, key: str) -> bool:
        state = self._gw.upstream.target_state(self._cameras[key])
        return bool(state and state.strip())

    def _apply(self, scope: frozenset[str]) -> frozenset[str]:
        if self._stills.closed:
            self._demands.clear()
            return frozenset()
        try:
            return self._stills.set_scope(scope)
        except StillError:
            self._demands.clear()
            return frozenset()

    def _safe_refresh(self) -> None:
        try:
            self.refresh()
        except Exception:  # noqa: BLE001 - a listener fault must not break the upstream; fail closed
            log.warning("camera views refresh failed; demand cleared")
            self._demands.clear()
            try:
                self._apply(frozenset())
            except Exception:  # noqa: BLE001
                log.warning("camera views could not empty the broker scope")
