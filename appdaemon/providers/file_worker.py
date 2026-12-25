"""File calls that must not run on AppDaemon's event loop.

``/media`` is a network folder. When its server does not answer, a file call blocks in the kernel
and nothing can interrupt it. On the event loop one such call stops every app (25 Dec 2026), in a
thread of its own only what waits for it.
"""

from __future__ import annotations

import asyncio
import threading
from concurrent.futures import Future
from typing import Any, Callable, Optional, TypeVar

T = TypeVar("T")


class StorageStuck(TimeoutError):
    """A file call has not come back in time, or an earlier one still has not."""


class FileWorker:
    """Runs the file calls of one app from its async code: one at a time, each with a time limit.

    A stuck call keeps its thread. Until it comes back no other one is started, so there is never
    more than one thread. It is not one of the shared pools, which AppDaemon and the name lookups
    need, and it is a daemon, so it does not hold up the end of the process either.
    """

    #: The share is known to stall for about 100 seconds and then to go on.
    TIME_LIMIT_S = 120.0

    def __init__(self, time_limit_s: float = TIME_LIMIT_S) -> None:
        self._time_limit_s = time_limit_s
        self._turn = asyncio.Lock()
        self._call: Optional[Future] = None

    @property
    def stuck(self) -> bool:
        """Whether a call that took too long still has not come back."""
        return not self._turn.locked() and self._unanswered

    @property
    def _unanswered(self) -> bool:
        return self._call is not None and not self._call.done()

    async def run(self, work: Callable[..., T], *args: Any, **kwargs: Any) -> T:
        """What ``work(*args, **kwargs)`` returns or raises. ``StorageStuck`` when it takes too long.

        A call that took too long is not undone: it ends when the share answers again.
        """
        async with self._turn:
            if self._unanswered:
                raise StorageStuck("an earlier file call still has not come back")
            self._call = call = Future()

            def carry_out() -> None:
                try:
                    result = work(*args, **kwargs)
                except BaseException as exc:
                    call.set_exception(exc)
                else:
                    call.set_result(result)

            threading.Thread(target=carry_out, name="file-worker", daemon=True).start()
            answer = asyncio.wrap_future(call)
            answer.add_done_callback(lambda late: late.cancelled() or late.exception())  # perhaps nobody waits any more
            # Not ``wait_for``: it cancels, and then nobody would know when the call has come back.
            await asyncio.wait({answer}, timeout=self._time_limit_s)
            if not answer.done():
                raise StorageStuck(f"no answer from the storage within {self._time_limit_s:g} seconds")
            return answer.result()
