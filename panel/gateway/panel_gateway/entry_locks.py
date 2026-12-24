"""What was asked of each lock and is not done yet, for every display that shows it (OP1449).

Two sources ask: the wall dashboard, through the request helper Home binds beside the
lock, and a panel, through the gateway's own lock command. Both read the same way:
``locking`` or ``unlocking`` while the lock has not arrived, then ``error``. This is a
reading only. Nothing here calls a service, retries, or writes a helper.
"""

from __future__ import annotations

import asyncio
import logging
import math
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from panel_gateway.clock import Clock
from panel_gateway.connected import ConnectedFeature, lock_helpers
from panel_gateway.policy import LAST_CHANGED_MARKER, Policy, last_changed_seconds
from panel_gateway.upstream import Upstream

log = logging.getLogger("panel_gateway")

# wall_display_entry_locks_pending.yaml waits this long for the lock and then writes "error".
# A panel's command that nobody answers waits as long.
HOUSE_WAIT = 60.0
# A failed call or a restart ends that automation early, and the helper then keeps the
# request forever. This is late enough never to run ahead of the automation's own answer.
REQUEST_LIMIT = HOUSE_WAIT + 30.0
# Only the wall dashboard resets a helper, so a failure nobody acts on is dropped after this.
FAILURE_LIMIT = 30 * 60.0
# A helper that HA does not report for this long is gone, not restarting.
_LOST_LIMIT = 60.0
_SECOND = 1.0  # HA's times are read in whole seconds

ARRIVAL = {"locking": "locked", "unlocking": "unlocked"}
SERVICES = {"lock": "locking", "unlock": "unlocking"}
# Where a lock can stand. A lock that starts to move and falls back has not changed.
_STANDS = frozenset({"locked", "unlocked", "jammed", "open"})


@dataclass(eq=False)
class Ask:
    """One request or reported failure. Times are the gateway's clock; ``asked`` is HA's own."""

    word: str
    late: float  # when it counts as failed
    asked: int | None = None
    generation: int = 0
    done: bool = False

    def failed(self, now: float) -> bool:
        return self.word == "error" or now >= self.late

    def reads(self, state: str, now: float) -> str | None:
        if self.done or ARRIVAL.get(self.word) == state:
            return None
        if not self.failed(now):
            return self.word
        return "error" if now < self.late + FAILURE_LIMIT else None


class EntryLocks:
    """An upstream listener. It is told of every HA event before any display is projected."""

    def __init__(
        self, policy: Policy, upstream: Upstream, clock: Clock, wall: Callable[[], datetime], changed: Callable[[], None],
    ) -> None:
        self._upstream, self._clock, self._wall, self._changed = upstream, clock, wall, changed
        views: dict[str, tuple[tuple[str, str], ...]] = {}
        self._helpers = lock_helpers(policy)
        for view_id, view in policy.views.items():
            locks = [
                feature for key in view.features
                if isinstance(feature := policy.features[key], ConnectedFeature) and feature.kind == "lock"
            ]
            if locks:
                views[view_id] = tuple((feature.key, feature.entity) for feature in locks)
        self.views = views
        self._locks = frozenset(entity for rows in views.values() for _, entity in rows)
        self._stands: dict[str, str] = {}
        self._moved: dict[str, float] = {}  # when the lock last really changed
        self._helper_asks: dict[str, Ask] = {}
        self._panel_asks: dict[str, Ask] = {}
        self._lost: dict[str, float] = {}
        self._lost_noted = 0
        self._due: float | None = None
        self._timer: asyncio.Task[None] | None = None

    def stop(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
        self._timer = self._due = None

    def _plan(self) -> None:
        """Wake every display at the next moment that time alone changes what a request reads."""
        now = self._clock.now()
        due = min((
            at for ask in (*self._helper_asks.values(), *self._panel_asks.values()) if not ask.done
            for at in (ask.late, ask.late + FAILURE_LIMIT) if at > now
        ), default=None)
        if due != self._due:
            self.stop()
            if due is not None:
                self._due = due
                self._timer = asyncio.ensure_future(self._wake(due - now))

    async def _wake(self, delay: float) -> None:
        await self._clock.sleep(delay)
        self._timer = self._due = None
        self._changed()
        self._plan()

    def helpers(self, views: Iterable[str | None]) -> frozenset[str]:
        """Every request helper while an open view shows a lock. They are read beside it, and no view waits for them."""
        return frozenset(self._helpers.values()) if any(view in self.views for view in views) else frozenset()

    # -- the wall's helpers and the locks themselves ---------------------------------

    def upstream_availability(self, available: bool) -> None:
        """A new connection's first snapshot is announced only here. An outage changes nothing."""
        self.upstream_changed()

    def upstream_changed(self) -> None:
        upstream, now = self._upstream, self._clock.now()
        for lock in self._locks:
            if (helper := self._helpers.get(lock)) is not None:
                if upstream.optional_wanted(helper):
                    word, asked = upstream.optional.get(helper, (None, None))
                    self._hear(lock, word, asked, now)
                else:
                    self._lost.pop(lock, None)
            if upstream.scope_ready(frozenset({lock})):
                changed = upstream.attributes.get(lock, {}).get(LAST_CHANGED_MARKER)
                self._stand(lock, upstream.states.get(lock), last_changed_seconds(changed), now)
            # HA sends the lock and its helper in any order, and after an outage both at once.
            ask, state = self._helper_asks.get(lock), self._stands.get(lock)
            if ask is not None and state is not None and (
                ARRIVAL.get(ask.word) == state or self._moved.get(lock, -math.inf) >= ask.late - _SECOND / 2
            ):
                ask.done = True
        self._plan()

    def _age(self, at: int | None) -> float:
        return max(0.0, self._wall().timestamp() - at) if at is not None else 0.0

    def _hear(self, lock: str, word: str | None, asked: int | None, now: float) -> None:
        generation = self._upstream.generation
        if word not in ("idle", "error", *ARRIVAL):
            self._lost.setdefault(lock, now)  # Its last word stands until it reports again.
            return
        returned = self._lost.pop(lock, None) is not None
        if word == "idle":
            self._helper_asks.pop(lock, None)
            return
        prior = self._helper_asks.get(lock)
        if prior is not None and prior.word == word and (
            prior.asked == asked or returned or prior.generation != generation
        ):
            # A restart restores the helper with a new time. It is still the same request.
            prior.asked, prior.generation = asked, generation
            return
        limit = 0.0 if word == "error" or asked is None else REQUEST_LIMIT
        self._helper_asks[lock] = Ask(word, now - self._age(asked) + limit, asked, generation)
        panel = self._panel_asks.get(lock)
        if word in ARRIVAL and panel is not None and panel.failed(now):
            del self._panel_asks[lock]

    def _stand(self, lock: str, state: str | None, changed: int | None, now: float) -> None:
        """Note where the lock stands. An outage in between is not a change, whatever its time says."""
        if state is None or state not in _STANDS:
            return
        moved = self._stands.get(lock, state) != state
        self._stands[lock] = state
        if moved:
            self._moved[lock] = now - self._age(changed)
        panel = self._panel_asks.get(lock)
        if panel is not None and (ARRIVAL.get(panel.word) == state or (moved and panel.failed(now))):
            del self._panel_asks[lock]

    # -- requests made on a panel ----------------------------------------------------

    def ask(self, lock: str, service: str) -> Ask | None:
        """A panel's command is on its way to HA. It clears an older failure on every display."""
        if (word := SERVICES.get(service)) is None:
            return None
        now = self._clock.now()
        ask = self._panel_asks[lock] = Ask(word, now + HOUSE_WAIT)
        helper = self._helper_asks.get(lock)
        if helper is not None and helper.failed(now):
            helper.done = True
        self._changed()
        self._plan()
        return ask

    def answer(self, lock: str, ask: Ask, status: str | None) -> None:
        """The command let go of the lock. ``None`` is silence: the request then keeps its own limit."""
        if self._panel_asks.get(lock) is not ask:
            return  # The lock arrived, or a newer request took its place.
        if status == "error":
            ask.word, ask.late = "error", self._clock.now()
        elif status in ("confirmed", "rejected", "interrupted") or self._stands.get(lock) == ARRIVAL[ask.word]:
            # A lock asked for the state it already reports stays silent. It owes nothing after that.
            del self._panel_asks[lock]
        self._changed()
        self._plan()

    # -- what displays are sent ------------------------------------------------------

    def mark(self, lock: str, item: dict[str, Any] | None) -> None:
        """Add what was asked of ``lock`` to its reading. A command is judged by the same reading."""
        # A jammed, moving or missing lock already says more than its request.
        if lock not in self._locks or item is None or item["state"] not in ARRIVAL.values():
            return
        now = self._clock.now()
        asks = (self._helper_asks.get(lock), self._panel_asks.get(lock))
        words = {word for ask in asks if ask is not None and (word := ask.reads(item["state"], now)) is not None}
        if words:
            item["pending"] = "error" if "error" in words else words.pop()

    def overlay(self, view_id: str, model: dict[str, Any]) -> None:
        now = self._clock.now()
        for key, lock in self.views.get(view_id, ()):
            self.mark(lock, model.get(key))
        lost = sum(now - since >= _LOST_LIMIT for since in self._lost.values())
        if lost > self._lost_noted:
            log.warning("Home locks: %d with a pending helper, %d of them no longer reported", len(self._helpers), lost)
        self._lost_noted = lost
