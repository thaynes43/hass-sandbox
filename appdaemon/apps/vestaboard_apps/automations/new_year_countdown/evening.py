"""When the New Year countdown shows which frame. Pure Python, no AppDaemon.

Everything follows from the clock and never from a counter: given the time, ``Evening.plan`` says what should be pushed
now and when to look again. A restart at any second finds its place, and a timer that comes late shows the present and
never an older step.

The steps: every 5-minute mark of the clock while more than an hour is left, every minute down to 5 minutes, then every
30 seconds, then 60, 45, 30 and 10 seconds, midnight, a second scene 20 seconds later and one every 5 minutes until the
end. Each step is pushed ``lead_s`` before its moment, so the flaps have stopped when it is true. Two pushes are never
less than ``MIN_GAP_S`` apart: the board may drop a write that comes sooner. Before and after midnight the planned
distance is ``MIDNIGHT_GAP_S``: the 10 seconds are written 2 seconds early and settle before their moment.

A timer that comes late never pushes a count that is false when it settles: it pushes the present, or nothing when a
step is near. Midnight is pushed however late; the scene after it then keeps its distance or is left out.
"""

from __future__ import annotations

import bisect
import math
import time
from dataclasses import dataclass, replace
from typing import Optional

from vestaboard_apps.automations.new_year_countdown import scenes

#: The shortest time between two writes. Vestaboard may drop a second one within 15 seconds.
MIN_GAP_S = 15
#: The planned distance before and after midnight: 2 seconds of reserve for a write that comes a little late.
MIDNIGHT_GAP_S = MIN_GAP_S + 2
#: A push this late still stands for its step: it was planned ``lead_s`` ahead, so it still settles close to its moment.
#: On the live system a timer came up to 0.4 seconds late (30 of them measured, 31 Dec 2026).
ON_TIME_S = 2
#: After a first push (a start, a controller that started anew, a switch on) the frame is pushed once more so much
#: later. When the board took a second write in the same second it may have dropped the first.
REPEAT_S = 17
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
    must: bool = False  # midnight is never left out


@dataclass(frozen=True)
class Push:
    """A frame to push: its cells, the time it stands for, and until when a failed write of it may be tried again."""

    grid: list[list[int]]
    slot: float
    retry_until: float
    label: str
    first: bool = False  # pushed when the controller may have nothing of the countdown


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

    @staticmethod
    def _gap(before: str, after: str) -> float:
        return MIDNIGHT_GAP_S if "midnight" in (before, after) else MIN_GAP_S

    def _steps(self) -> list[Step]:
        writes: list[list] = []  # [write_at, moment, kind, number]
        for moment, kind, number in self._moments():
            write_at = max(self.starts_at, moment - self.lead_s)
            if writes:
                after = writes[-1][0] + self._gap(writes[-1][2], kind)
                # Midnight is not written after midnight to keep the distance: the step before it moves earlier.
                write_at = max(write_at, min(moment, after) if kind == "midnight" else after)
            if kind == "count" and number <= 300 and write_at + self.lead_s > moment + ON_TIME_S:
                continue  # it would settle too late to be true: left out
            writes.append([write_at, moment, kind, number])
        # Before midnight: a step that is too near it is written earlier and settles before its moment.
        index = next((i for i, w in enumerate(writes) if w[2] == "midnight"), None)
        while index:
            before, after = writes[index - 1], writes[index]
            limit = after[0] - self._gap(before[2], after[2])
            if before[0] <= limit:
                break
            if limit < self.starts_at:
                del writes[index - 1]
            else:
                before[0] = limit
            index -= 1
        steps = []
        for index, (write_at, moment, kind, number) in enumerate(writes):
            limit = writes[index + 1][0] - MIN_GAP_S if index + 1 < len(writes) else self.ends_at
            steps.append(Step(write_at, moment, kind, number, self._retry_until(kind, number, write_at, limit),
                              must=kind == "midnight"))
        return steps

    def _retry_until(self, kind: str, number: int, write_at: float, limit: float) -> float:
        """Until when it may still be pushed or written: while it settles true and the next push stays far enough.
        *limit* is the time from which the next push would be too near."""
        if kind != "count":
            return max(write_at, limit)  # a scene is true until the next
        if number > 300:  # minutes are counted up: 22:59 left is still 23 minutes
            true_until = self.midnight - 60 * (math.ceil(number / 60) - 1)
        else:
            true_until = self.midnight - number + ON_TIME_S
        return max(write_at, min(limit, true_until - self.lead_s))

    def _on_time_until(self, step: Step) -> float:
        return max(step.write_at + ON_TIME_S, step.retry_until)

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

    def _of(self, step: Step, now: float) -> Push:
        slot = step.write_at if now <= step.write_at + ON_TIME_S else now
        return Push(self._grid(step.kind, step.number), slot, max(slot, step.retry_until),
                    self._label(step.kind, step.number, slot))

    def present(self, now: float, following: float) -> Push:
        """The frame that is true when a push of *now* has settled. *following* is the next push."""
        settles = now + self.lead_s
        if settles < self.midnight:
            left = max(1, round(self.midnight - settles))
            kind = "count"
        else:
            last = max((s for s in self.steps if s.kind != "count" and s.moment <= settles), key=lambda s: s.moment)
            kind, left = last.kind, last.number
        retry = self._retry_until(kind, left, now, following - MIN_GAP_S)
        return Push(self._grid(kind, left), now, retry, self._label(kind, left, now) + " (now)")

    # ------------------------------------------------------------------
    # What to do now
    # ------------------------------------------------------------------

    def plan(self, now: float, last: Optional[Push]) -> Plan:
        """What to push at *now*, and when to look again. *last* is what this countdown pushed last, or None when the
        controller may have nothing of it: after a start, a restart of the controller or a switch on. Then the present
        is pushed at once, so that the board is the countdown's, and once more ``REPEAT_S`` later."""
        if now >= self.ends_at or not self.steps:
            return Plan(None, None)
        if now < self.starts_at:
            return Plan(None, self.steps[0].write_at)
        index = bisect.bisect_right(self._writes, now) - 1
        push = self._choose(now, last, index)
        first = push is not None and last is None
        if first:
            push = replace(push, first=True)
        pushed = push or last
        wake = self._wake(index, pushed)
        # The second write of a first push, also when a look comes in between. When the next step is too near for
        # it, that step is the second write.
        if pushed is not None and pushed.first and now < pushed.slot + REPEAT_S <= wake - MIN_GAP_S:
            wake = pushed.slot + REPEAT_S
        return Plan(push, wake)

    def _choose(self, now: float, last: Optional[Push], index: int) -> Optional[Push]:
        due = self.steps[index] if index >= 0 else None
        ahead = self.steps[index + 1:]
        following = ahead[0].write_at if ahead else self.ends_at
        # Midnight is never left out: as long as this countdown has not pushed it, it is pushed, however late.
        midnight = next((s for s in self.steps if s.must), None)
        if midnight is not None and last is not None and last.slot < midnight.write_at <= now:
            return self._of(midnight, now)
        # The second write after a first push: the same frame, unless a step came since or comes too soon.
        if (last is not None and last.first and now >= last.slot + REPEAT_S - ON_TIME_S
                and (due is None or due.write_at <= last.slot) and following >= now + MIN_GAP_S):
            again = self.present(now, following)
            return replace(again, label=again.label.replace(" (now)", " (again)"))
        if due is not None and now <= self._on_time_until(due):
            push: Optional[Push] = self._of(due, now)
        else:
            # Late or a start: the present, which is true when it settles. A start pushes it at once and leaves out
            # what is near, except midnight; a late timer only when no step is near, because the board is the
            # countdown's already.
            soon = [s for s in ahead if s.write_at < now + MIN_GAP_S]
            push = None
            if not any(s.must for s in soon) and (last is None or not soon):
                push = self.present(now, next((s.write_at for s in ahead if s.write_at >= now + MIN_GAP_S),
                                              self.ends_at))
        if push is not None and last is not None and (push.grid == last.grid or max(push.slot, now) < last.slot + MIN_GAP_S):
            return None
        return push

    def _wake(self, index: int, pushed: Optional[Push]) -> float:
        """When the next step is pushed. One that would come too soon after *pushed* waits while it stays true, or is
        left out. Midnight is never moved and never left out."""
        for step in self.steps[index + 1:]:
            if pushed is None or (step.must and pushed.slot < step.write_at):
                return step.write_at
            at = max(step.write_at, pushed.slot + MIN_GAP_S)
            if at <= self._on_time_until(step):
                return at
        return self.ends_at
