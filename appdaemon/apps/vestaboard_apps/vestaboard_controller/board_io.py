"""Board I/O — sleep window logic, write-success tracking and when a failed write is tried again."""

from __future__ import annotations

from datetime import datetime as dt, time as dtime
from typing import Callable


# Seconds from a failed write to the next one. The last distance stays.
RETRY_S = (5, 15, 30, 60, 300)


class BoardIO:
    """Manages sleep-window checks and board-write status tracking.

    Pure Python — no AppDaemon dependency.  The actual ``VestaboardClient``
    calls remain on the controller app (for test-patch compatibility).
    """

    def __init__(
        self,
        sleep_enabled: bool,
        sleep_start: str,
        sleep_end: str,
        log_fn: Callable[[str], None],
    ) -> None:
        self._sleep_enabled = sleep_enabled
        self._sleep_start = sleep_start
        self._sleep_end = sleep_end
        self._log = log_fn
        self.last_write_ok: bool | None = None
        # The cells that the board took last. After a write that failed nobody knows what it shows.
        self._shows: list[list[int]] | None = None
        # An outage lasts from the first write that failed to the next one that works, whatever was to be written.
        self._failed_since: float | None = None
        self._failed = 0
        # What waits to be written again, how often it was tried, and when its turn is.
        self.waits_for: str | None = None
        self._writing: str | None = None
        self._tries = 0
        self._again_at: float | None = None

    # ------------------------------------------------------------------
    # Failed writes
    # ------------------------------------------------------------------

    def write_state(self, characters: list[list[int]]) -> str:
        """Whether these cells hang there: ``written``, ``asleep`` when they wait for the end of the sleep window,
        else ``trying``."""
        return "written" if self._shows == characters else "asleep" if self.is_sleeping() else "trying"

    def begin(self, what: str) -> None:
        """A write of ``what``, the ID of a frame or a clear, goes out. With another one the distance begins anew."""
        if self.waits_for != what:
            self.stop_retry()
        self._writing = what

    def write_worked(self, characters: list[list[int]], now: float) -> str:
        """Note a write that the board took. Returns what it has to say about the outage it ends, or ""."""
        since, failed = self._failed_since, self._failed
        self.last_write_ok, self._shows, self._failed_since, self._failed = True, characters, None, 0
        if self.waits_for == self._writing:  # a clear that came meanwhile still waits
            self.stop_retry()
        return "" if since is None else f" after {failed} failed in {round(now - since)} s"

    def write_failed(self, now: float) -> bool:
        """Note a write that did not reach the board, and when its next turn is. Returns whether it is the first of an
        outage."""
        first = self._failed_since is None
        if first:
            self._failed_since = now
        self._failed += 1
        self.last_write_ok, self._shows = False, None
        if self.waits_for in (None, self._writing):
            self._tries = self._tries + 1 if self.waits_for else 0
            self.waits_for = self._writing
            self._again_at = now + RETRY_S[min(self._tries, len(RETRY_S) - 1)]
        return first

    def wait_for(self, what: str, now: float) -> None:
        """Have it written with the next tick that may write."""
        self.waits_for, self._tries, self._again_at = what, 0, now

    def settled(self, what: str, characters: list[list[int]]) -> bool:
        """The write before this one brought it already, or tried just now and has set the time of the next try."""
        return self._shows == characters or self.waits_for == what

    def retry_due(self, now: float) -> bool:
        return self._again_at is not None and now >= self._again_at

    def stop_retry(self) -> None:
        self.waits_for, self._tries, self._again_at = None, 0, None

    # ------------------------------------------------------------------
    # Sleep window
    # ------------------------------------------------------------------

    @staticmethod
    def parse_time(time_str: str) -> tuple[int, int, int]:
        """Parse 'HH:MM:SS' or 'HH:MM' into (hour, minute, second)."""
        parts = str(time_str).split(":")
        h = int(parts[0]) if len(parts) > 0 else 0
        m = int(parts[1]) if len(parts) > 1 else 0
        s = int(parts[2]) if len(parts) > 2 else 0
        return h, m, s

    def is_sleeping(self) -> bool:
        """Return True if the current time is within the sleep window."""
        if not self._sleep_enabled:
            return False
        now = dt.now().time()
        sh, sm, ss = self.parse_time(self._sleep_start)
        eh, em, es = self.parse_time(self._sleep_end)
        start = dtime(sh, sm, ss)
        end = dtime(eh, em, es)
        if start < end:
            return start <= now < end
        else:
            return now >= start or now < end

    def sleeps_for_s(self) -> int:
        """Seconds until the board wakes, 0 while it is awake."""
        if not self.is_sleeping():
            return 0
        now, end = dt.now(), dt.combine(dt.now(), dtime(*self.parse_time(self._sleep_end)))
        return int((end - now).total_seconds()) % 86400

    @property
    def sleep_end(self) -> str | None:
        """Return the sleep end time string, or None if sleep is disabled."""
        return self._sleep_end if self._sleep_enabled else None
