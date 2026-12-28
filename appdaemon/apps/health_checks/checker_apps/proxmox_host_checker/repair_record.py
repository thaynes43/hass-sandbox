"""What must not be forgotten about the power cycles of one host.

It is one line of JSON in an ``input_text`` helper of Home Assistant, at most 255 characters:

``a``  when the last automatic and manual power cycles began (unix seconds, oldest first)
``p``  where the current outage stands: ``""`` nothing tried yet, ``"armed"`` an attempt is written
       down and nothing is switched yet, ``"cut"`` the outlet may be off (the "off" is sent only after
       this is written), ``"unseen"`` it was switched on, but Home Assistant only shows an "on" from
       before the cut, ``"wait"`` it is on again and the server has time to start, ``"failed"`` it
       did not
``t``  since when that is so
``c``  when a person last cancelled a planned repair

A text that is not exactly this is no record at all (``decode`` returns None). It is never patched up:
a guess here could mean a second power cut, or an outlet nobody switches on again.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from typing import Any, Optional, Tuple

#: The longest text a Home Assistant state can hold.
MAX_LENGTH = 255

#: No limit looks further back, and more would not fit.
_KEEP_S = 24 * 3600
_KEEP = 10

ARMED, CUT, UNSEEN, WAIT, FAILED = "armed", "cut", "unseen", "wait", "failed"
_PHASES = ("", ARMED, CUT, UNSEEN, WAIT, FAILED)


@dataclass(frozen=True)
class RepairRecord:
    attempts: Tuple[int, ...] = ()
    phase: str = ""
    at: int = 0
    cancelled: int = 0

    def begin(self, now: float) -> "RepairRecord":
        """A power cycle begins, and it counts. Written down before anything is switched."""
        kept = [at for at in self.attempts if now - at < _KEEP_S]
        return replace(self, attempts=tuple([*kept, int(now)][-_KEEP:]), phase=ARMED, at=int(now))

    def cut(self, now: float) -> "RepairRecord":
        """The "off" goes out right after this is written. From here on the outlet may be off."""
        return replace(self, phase=CUT, at=int(now))

    def release(self) -> "RepairRecord":
        """The attempt that ``begin`` wrote down never sent its "off": it was none."""
        attempts = self.attempts[:-1] if self.attempts and self.attempts[-1] == self.at else self.attempts
        return replace(self, attempts=attempts, phase="", at=0)

    def powered(self, now: float, seen: bool = True) -> "RepairRecord":
        return replace(self, phase=WAIT if seen else UNSEEN, at=int(now))

    def seen_on(self) -> "RepairRecord":
        return replace(self, phase=WAIT)

    def failed(self, now: float) -> "RepairRecord":
        return replace(self, phase=FAILED, at=int(now))

    def over(self) -> "RepairRecord":
        """The host is online again. What was done stays written down."""
        return replace(self, phase="", at=0)

    def cancel(self, now: float) -> "RepairRecord":
        return replace(self, cancelled=int(now))

    def encode(self) -> str:
        return json.dumps(
            {"v": 1, "a": list(self.attempts), "p": self.phase, "t": self.at, "c": self.cancelled},
            separators=(",", ":"),
        )

    @staticmethod
    def decode(text: Any) -> Optional["RepairRecord"]:
        try:
            found = json.loads(text)
        except (TypeError, ValueError):
            return None
        if not isinstance(found, dict) or found.get("v") != 1:
            return None
        attempts, phase, at, cancelled = (found.get(key) for key in ("a", "p", "t", "c"))
        if not isinstance(attempts, list) or phase not in _PHASES:
            return None
        if not all(type(number) is int and number >= 0 for number in (*attempts, at, cancelled)):
            return None
        if phase and not at:
            return None
        return RepairRecord(tuple(attempts), phase, at, cancelled)
