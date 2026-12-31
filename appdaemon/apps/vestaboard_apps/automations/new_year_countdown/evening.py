"""When the New Year countdown shows which frame. Pure Python, no AppDaemon.

Everything follows from the clock and never from a counter: given the time, ``Evening.plan`` says what should be pushed
now and when to look again. A restart at any second finds its place, and a timer that comes late shows the present and
never an older step.

The steps: every 5-minute mark of the clock while more than an hour is left, every minute down to 5 minutes, then every
30 seconds, then 60, 45, 30 and 10 seconds, midnight, a second scene 20 seconds later and one every 5 minutes until the
end. Each step is pushed ``lead_s`` before its moment, so the flaps have stopped when it is true. Two pushes are never
less than ``MIN_GAP_S`` apart: the board may drop a write that comes sooner.
"""

from __future__ import annotations

import bisect
import math
import time
from dataclasses import dataclass
from typing import Optional

from vestaboard_apps.automations.new_year_countdown import scenes

#: The shortest time between two writes. Vestaboard may drop a second one within 15 seconds.
MIN_GAP_S = 15
#: A timer that fires this late still pushes its own step.
ON_TIME_S = 2
#: From so long before midnight, nobody's message takes the board, not even a person's.
QUIET_S = 600
#: The lead may be from 0 to 10 seconds. Longer would push a step before the one ahead of it has settled.
MAX_LEAD_S = 10


@dataclass(frozen=True)
class Step:
    """One frame of the evening: pushed at ``write_at``, true from ``moment``."""

    write_at: float
    moment: float
    kind: str  # "count", "midnight", "cheers" or "afterglow"
    number: int = 0  # the seconds left of a count, the number of an afterglow
    retry_until: float = 0.0
    must: bool = False  # midnight is never left out to keep the distance


@dataclass(frozen=True)
class Push:
    """A frame to push: its cells, the time it stands for, and until when a failed write of it may be tried again."""

    grid: list[list[int]]
    slot: float
    retry_until: float
    label: str


@dataclass(frozen=True)
class Plan:
    push: Optional[Push]
    wake: Optional[float]  # when to look again, None for never


def clock(at: float) -> str:
    return time.strftime("%H:%M:%S", time.localtime(at))


class Evening:
    """One countdown to *midnight*, from *starts_at* until *ends_at*. All times are Unix seconds."""

    def __init__(self, starts_at: float, midnight: float, ends_at: float, year: int, lead_s: float = 5,
                 holds_until: Optional[float] = None) -> None:
        if not starts_at <= midnight < ends_at:
            raise ValueError("starts_at <= midnight < ends_at is needed")
        self.starts_at, self.midnight, self.ends_at, self.year = starts_at, midnight, ends_at, year
        self.lead_s = min(MAX_LEAD_S, max(0.0, float(lead_s)))
        #: The board belongs to the countdown until then, and from ``holds_from_all`` to everybody's frames.
        self.holds_until = ends_at if holds_until is None else holds_until
        self.holds_from_all = midnight - QUIET_S
        self.steps = self._steps()
        self._writes = [step.write_at for step in self.steps]

    # ------------------------------------------------------------------
    # The steps
    # ------------------------------------------------------------------

    def _moments(self) -> list[tuple[float, str, int]]:
        m = self.midnight
        found: list[tuple[float, str, int]] = []
        k = math.floor((m - self.starts_at) / 300)
        found += [(m - 300 * k, "count", 300 * k) for k in range(k, 12, -1)]  # more than an hour: every 5 minutes
        found += [(m - 60 * k, "count", 60 * k) for k in range(60, 5, -1)]  # down to 6 minutes: every minute
        found += [(m - s, "count", s) for s in range(300, 60, -30)]  # 5:00 to 1:30
        found += [(m - s, "count", s) for s in (60, 45, 30, 10)]
        found += [(m, "midnight", 0), (m + 20, "cheers", 0)]
        found += [(m + 300 * n, "afterglow", n) for n in range(1, 1 + math.ceil((self.ends_at - m) / 300))]
        return [moment for moment in found if self.starts_at <= moment[0] < self.ends_at]

    def _steps(self) -> list[Step]:
        writes: list[tuple[float, float, str, int]] = []
        for moment, kind, number in self._moments():
            write_at = max(self.starts_at, moment - self.lead_s)
            if writes:
                write_at = max(write_at, writes[-1][0] + MIN_GAP_S)
            writes.append((write_at, moment, kind, number))
        steps = []
        for index, (write_at, moment, kind, number) in enumerate(writes):
            following = writes[index + 1][0] - MIN_GAP_S if index + 1 < len(writes) else self.ends_at
            settles = max(moment, write_at + self.lead_s)
            steps.append(Step(write_at, moment, kind, number, self._retry_until(kind, number, settles, write_at, following),
                              must=kind == "midnight"))
        return steps

    def _retry_until(self, kind: str, left_s: int, settles: float, write_at: float, following: float) -> float:
        """Until when a failed write may be tried again: while it still settles true, and the next push stays far."""
        if kind != "count":
            return max(write_at, following)
        if left_s > 300:  # minutes are counted up: 22:59 left is still 23 minutes
            true_until = self.midnight - 60 * (math.ceil(left_s / 60) - 1)
            return max(write_at, min(following, true_until - self.lead_s))
        return write_at  # seconds are true for a moment only, and the next step is near

    def _grid(self, kind: str, number: int) -> list[list[int]]:
        if kind == "count":
            return scenes.countdown(number)
        if kind == "midnight":
            return scenes.midnight(self.year)
        if kind == "cheers":
            return scenes.cheers(self.year)
        return scenes.afterglow(number, self.year)

    def _label(self, kind: str, number: int, at: float) -> str:
        what = " ".join(scenes.left_lines(number)) if kind == "count" else kind if kind != "afterglow" else f"afterglow {number}"
        return f"{clock(at)} {what}"

    def _of(self, step: Step) -> Push:
        return Push(self._grid(step.kind, step.number), step.write_at, step.retry_until,
                    self._label(step.kind, step.number, step.write_at))

    def present(self, now: float, following: float) -> Push:
        """The frame that is true when a push of *now* has settled."""
        settles = now + self.lead_s
        if settles < self.midnight:
            left = max(1, round(self.midnight - settles))
            kind = "count"
        else:
            last = max((s for s in self.steps if s.kind != "count" and s.moment <= settles), key=lambda s: s.moment)
            kind, left = last.kind, last.number
        retry = self._retry_until(kind, left, settles, now, following - MIN_GAP_S)
        return Push(self._grid(kind, left), now, retry, self._label(kind, left, now) + " (now)")

    # ------------------------------------------------------------------
    # What to do now
    # ------------------------------------------------------------------

    def plan(self, now: float, last: Optional[Push]) -> Plan:
        """What to push at *now*, and when to look again. *last* is what this countdown pushed last, or None when the
        controller may have nothing of it: after a start, a restart of the controller or a switch on. Then the present
        is pushed at once, so that the board is the countdown's."""
        if now >= self.ends_at or not self.steps:
            return Plan(None, None)
        if now < self.starts_at:
            return Plan(None, self.steps[0].write_at)
        index = bisect.bisect_right(self._writes, now) - 1
        step = self.steps[index] if index >= 0 else None
        ahead = self.steps[index + 1:]
        push: Optional[Push] = None
        if step is not None and now - step.write_at <= ON_TIME_S:
            push = self._of(step)
        else:
            soon = [s for s in ahead if s.write_at < now + MIN_GAP_S]
            # Midnight is never left out. Else a start pushes the present and leaves out what is near; a late timer
            # waits for the next step when that is near, because the board is the countdown's already.
            if not any(s.must for s in soon) and (last is None or not soon):
                following = next((s.write_at for s in ahead if s.write_at >= now + MIN_GAP_S), self.ends_at)
                push = self.present(now, following)
        if push is not None and last is not None:
            if push.grid == last.grid or (push.slot < last.slot + MIN_GAP_S and not (step and push.slot == step.write_at and step.must)):
                push = None
        pushed = push or last
        wake = next((s.write_at for s in ahead
                     if s.write_at > now and (pushed is None or s.must or s.write_at >= pushed.slot + MIN_GAP_S)), self.ends_at)
        return Plan(push, wake)
