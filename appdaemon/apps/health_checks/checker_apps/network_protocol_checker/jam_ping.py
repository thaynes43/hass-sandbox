"""Free a jammed Z-Wave controller with an ordinary ping.

Why (2026-12-28 and 2026-12-29)
-------------------------------
When the Z-Wave radio cannot send for a few seconds, zwave-js sets the
controller to ``jammed``, soft-resets it and puts the failed message back in
its queue.  If that message is an answer a device is waiting for, it goes to
the *immediate* queue, and that queue starts nothing while the status is
``jammed``.  The status only changes after a message was sent.  So the driver
waits for itself: devices still report, no command goes out, and nothing ends
it but another message from the *normal* queue.  On 2026-12-28 that took 66
minutes and three useless restarts of the ESP32; on 2026-12-29 one ping ended
it within 60 ms.

What it does
------------
While the controller reads ``jam_state``, it presses the ping button of a
mains-powered node that is alive, one node after the other:

* the first one ``jam_grace_s`` after the jam began, because the driver mostly
  recovers by itself;
* at most one per node and jam, at least ``jam_ping_interval_s`` after the last
  ping of any jam, and at most ``jam_ping_max_per_hour`` (counted since the
  start of AppDaemon);
* only while auto-repair is on, and never during a restart of the ESP32.

It only adds, and must stay that way
------------------------------------
The checker does not know about the pings.  They hold back no restart and no
page, change none of its state and publish nothing: the next regular check
finds the controller ``ready``, or it does not.  That is soon enough when the
outage began with the jam.  The pings are over 150 s after that, and the
second check that could find the jam comes after 180 s at the earliest, while
a restart and a page both need 300 s from the first one.  When auto-repair is
switched on again during a jam, a ping can go out seconds before the restart.
Two earlier versions held the restart and the page back "until the pings are
through".  Each had patterns of short jams in which a page came late, was
resolved too early or never came.

A press that Home Assistant accepts proves nothing: it only schedules the
ping.  The controller's own state is the only evidence, and only the healthy
state is a success.
"""

from __future__ import annotations

import asyncio
import datetime
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional, Set

#: How often the controller is looked at during a jam.
POLL_INTERVAL_S = 2

#: State of a Z-Wave JS "node status" sensor that means "a ping can arrive".
NODE_ALIVE_STATE = "alive"

HOUR_S = 3600


@dataclass(frozen=True)
class PingNode:
    """A mains-powered node whose ping button may free the controller."""

    name: str
    button: str
    status_entity: str


@dataclass
class Jam:
    """One jam, from ``jammed`` to the next other state."""

    #: Home Assistant's ``last_changed``, so it is right after a restart of
    #: AppDaemon too, and tells one jam from the next.
    since: datetime.datetime
    #: Monotonic: the wait must not follow a clock that someone sets.
    grace_end: float
    #: Buttons pressed in this jam, by the checker or by anybody else.
    pinged: Set[str] = field(default_factory=set)
    #: Monotonic time of the checker's own last ping in this jam.
    last_ping: Optional[float] = None
    #: Why a node gets no ping, by button.
    blocked: Dict[str, str] = field(default_factory=dict)


def _utc_now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def _parse_utc(raw: Any) -> Optional[datetime.datetime]:
    """Parse a Home Assistant time. ``None`` for "unknown" and the like."""
    try:
        return datetime.datetime.fromisoformat(str(raw)).astimezone(
            datetime.timezone.utc
        )
    except ValueError:
        return None


class JamPinger:
    """Watches one controller entity and pings nodes while it is jammed."""

    def __init__(
        self,
        app: Any,
        args: Dict[str, Any],
        *,
        entity_id: str,
        healthy_state: str,
        restart_button: str,
        why_not_now: Callable[[], Awaitable[str]],
        on_freed: Callable[[int], None],
    ) -> None:
        self._app = app
        self._entity_id = entity_id
        self._healthy_state = healthy_state
        self._why_not_now = why_not_now
        self._on_freed = on_freed

        self.jam_state = str(args.get("jam_state", "jammed"))
        self._grace_s = int(args.get("jam_grace_s", 60))
        self._interval_s = int(args.get("jam_ping_interval_s", 30))
        self._max_per_hour = int(args.get("jam_ping_max_per_hour", 6))
        #: Without usable nodes there is nothing to do.
        self.nodes = self._read_nodes(args.get("jam_ping_nodes"), restart_button)

        self._watching = False
        self._jam: Optional[Jam] = None
        #: Why no ping goes to any node at present, or "".
        self._on_hold = ""
        #: Monotonic times of the checker's own pings in the last hour.
        self._pings: List[float] = []

    def _read_nodes(self, raw_nodes: Any, restart_button: str) -> List[PingNode]:
        nodes: List[PingNode] = []
        for raw in raw_nodes or []:
            button = str(raw.get("button", "")) if isinstance(raw, dict) else ""
            # Only what is called a ping, and never the restart: a press from
            # here is outside every limit of the restart. One typo must not
            # take the checker down with it either.
            if (
                not button.startswith("button.")
                or not button.endswith("_ping")
                or button == restart_button
            ):
                self._app.log(
                    f"Ignoring jam_ping_nodes entry without a ping button: {raw!r}",
                    level="WARNING",
                )
                continue
            nodes.append(PingNode(
                name=str(raw.get("name") or button),
                button=button,
                status_entity=str(raw.get("status_entity") or ""),
            ))
        return nodes

    async def watch(self) -> None:
        """Stay with a jam until it is over. Returns at once if there is none."""
        if self._watching:
            return
        self._watching = True
        jammed, failing = True, False
        try:
            while jammed:
                try:
                    jammed, failing = await self._step(), False
                except Exception as exc:
                    # One bad reading must not cost the rest of the jam, for
                    # nothing calls again before the next one. Logged once.
                    if not failing:
                        self._app.log(f"Jam pings failed: {exc!r}", level="ERROR")
                    failing = True
                if jammed:
                    await asyncio.sleep(POLL_INTERVAL_S)
        finally:
            self._jam = None
            self._watching = False

    async def _step(self) -> bool:
        """One look at the controller, at most one ping. False: no jam."""
        entity = await self._app.get_state(self._entity_id, attribute="all") or {}
        if entity.get("state") != self.jam_state:
            self._note_end(str(entity.get("state")))
            return False

        since = _parse_utc(entity.get("last_changed"))
        if self._jam is None or since not in (None, self._jam.since):
            since = since or _utc_now()
            waited = (_utc_now() - since).total_seconds()
            left = min(max(self._grace_s - waited, 0), self._grace_s)
            self._jam = Jam(since=since, grace_end=time.monotonic() + left)

        due = await self._look_at_nodes(self._jam)
        self._on_hold = await self._why_not_now()
        if due and not self._on_hold and time.monotonic() >= self._jam.grace_end:
            self._ping(self._jam, due)
        return True

    async def _look_at_nodes(self, jam: Jam) -> Optional[PingNode]:
        """Note what is possible with each node. Returns the one that is due."""
        now, utc_now = time.monotonic(), _utc_now()
        self._pings = [at for at in self._pings if now - at < HOUR_S]
        limit_reached = len(self._pings) >= self._max_per_hour
        paused = bool(self._pings) and now - self._pings[-1] < self._interval_s

        due: Optional[PingNode] = None
        jam.blocked = {}
        for node in self.nodes:
            # The state of a button is the time of its last press, whoever
            # pressed it. It outlives a restart of AppDaemon. "unknown": never.
            button_state = await self._app.get_state(node.button)
            pressed = _parse_utc(button_state)
            if pressed is not None:
                if pressed >= jam.since:
                    jam.pinged.add(node.button)
                if 0 <= (utc_now - pressed).total_seconds() < self._interval_s:
                    paused = True
            if node.button in jam.pinged:
                continue

            status = NODE_ALIVE_STATE
            if node.status_entity:
                status = str(await self._app.get_state(node.status_entity))
            if button_state is None or str(button_state) == "unavailable":
                jam.blocked[node.button] = "ping button missing"
            elif status != NODE_ALIVE_STATE:
                jam.blocked[node.button] = f"node is {status}"
            elif limit_reached:
                jam.blocked[node.button] = f"limit of {self._max_per_hour} pings an hour"
            elif due is None:
                due = node
        return None if paused else due

    def _ping(self, jam: Jam, node: PingNode) -> None:
        jam.last_ping = time.monotonic()
        jam.pinged.add(node.button)
        self._pings.append(jam.last_ping)
        self._app.log(
            f"Controller jammed for {self._age_s(jam)}s: pinging {node.name} via "
            f"{node.button} (a ping is ordinary traffic, not a restart)",
            level="WARNING",
        )
        self._app.call_service("button/press", entity_id=node.button)

    def _note_end(self, state: str) -> None:
        jam = self._jam
        if jam is None:
            return
        by_ping = (
            jam.last_ping is not None
            and time.monotonic() - jam.last_ping <= self._interval_s
        )
        self._app.log(
            f"Controller was jammed for {self._age_s(jam)}s and is now '{state}' "
            f"({'after a ping' if by_ping else 'not by a ping'}; pings in this "
            f"jam: {len(jam.pinged)})",
            level="INFO",
        )
        if by_ping and state == self._healthy_state:
            self._on_freed(self._age_s(jam))

    @staticmethod
    def _age_s(jam: Jam) -> int:
        return round(max((_utc_now() - jam.since).total_seconds(), 0))

    def describe(self) -> str:
        """The jam in plain words for the tile and the alert, or "".

        From memory and without an ``await``: the check that asks must not
        take a different course because of it.
        """
        jam = self._jam
        if jam is None:
            return ""
        pinged = [n.name for n in self.nodes if n.button in jam.pinged]
        skipped = [
            f"{n.name} ({jam.blocked[n.button]})"
            for n in self.nodes if n.button in jam.blocked
        ]
        left = [
            n for n in self.nodes
            if n.button not in jam.pinged and n.button not in jam.blocked
        ]
        text = (
            f"Controller is jammed since "
            f"{jam.since.astimezone().strftime('%H:%M')}: devices still report, "
            f"but no command goes out"
        )
        if pinged:
            text += f". Pinged without success: {', '.join(pinged)}"
        if skipped:
            text += f". Not pinged: {', '.join(skipped)}"
        if left and self._on_hold:
            text += (
                f". {self._on_hold}, so no ping goes out. Pressing "
                f"{left[0].button} in Home Assistant is harmless and mostly ends it"
            )
        return text
