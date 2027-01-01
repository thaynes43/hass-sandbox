"""The start of an app that needs a file from ``/media``.

AppDaemon starts its apps one after the other and waits for each ``initialize()``. ``/media`` is a
network folder. When its server does not answer, a file call in one ``initialize()`` keeps every
app after it from starting (25 Dec 2026). So ``initialize()`` makes no file call. It hands them to
a :class:`LateStart` and returns.
"""

from __future__ import annotations

import asyncio
import errno
import functools
import json
import os
import shutil
import time
import traceback
from typing import Any, Callable, Collection, Coroutine, Hashable, Optional

from providers.file_worker import FileWorker


#: Damaged files of which no copy could be kept. Nothing is saved over them until the app starts again.
_NOT_KEPT: set[str] = set()


def cannot_be_written(exc: OSError) -> bool:
    """Whether the share answered, and lets nothing be written: read-only, no permission, or full.

    That does not pass while an app waits. After any other error the next try may work.
    """
    return exc.errno in (errno.EROFS, errno.EACCES, errno.EPERM, errno.ENOSPC, errno.EDQUOT)


def read_saved(path: str, log: Callable[[str], None], parse: Callable[[str], Any] = json.loads) -> Any:
    """What the app saved in *path*, or None when there is no such file.

    Only that leads to defaults. Any other ``OSError`` goes up: the share has not answered yet. A file
    that is there and makes no sense is kept as ``<path>.damaged``, for the app saves over it. When nothing
    can be written there, as on a read-only share, the app starts too, but :meth:`LateStart.may_save` forbids to save.
    """
    _NOT_KEPT.discard(path)
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return parse(fh.read())
    except FileNotFoundError:
        return None
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        try:
            shutil.copyfile(path, f"{path}.damaged")
            kept = f"A copy is kept as {path}.damaged"
        except OSError as why:
            if not cannot_be_written(why):
                raise
            _NOT_KEPT.add(path)
            kept = f"No copy of it could be kept ({why!r}), so NOTHING IS SAVED until it is repaired and the app restarted"
        log(f"{path} is damaged ({exc!r}). {kept}. The app starts with its defaults")
        return None


def write_saved(path: str, text: str) -> None:
    """Write *path* so that it always holds the old text or the new one, never half of it."""
    LateStart.may_save(path)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    temporary = f"{path}.tmp"
    with open(temporary, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.replace(temporary, path)


#: One reader per app, also for one that AppDaemon starts again while its first try still hangs. It does that
#: with every app after each lost connection to Home Assistant, and each would leave another thread behind.
_READERS: dict[str, FileWorker] = {}


#: The apps that have not started: since when, and whether they gave up.
_NOT_STARTED: dict[str, tuple[float, bool]] = {}


def not_started() -> dict[str, tuple[float, bool]]:
    """The apps that have not finished starting, or gave up: for how many seconds, and whether they gave up.

    One that was stopped is still among them, for only AppDaemon knows that.
    """
    now = time.monotonic()
    return {name: (now - since, gave_up) for name, (since, gave_up) in _NOT_STARTED.copy().items()}


def by_command(data: dict) -> Hashable:
    return data.get("command")


class LateStart:
    """Reads the files of an app as soon as ``/media`` answers, and only then lets the app go on.

    In ``initialize()``, with :meth:`when_read` as the last thing it does::

        self._late = LateStart(self)
        self.listen_event(self._late.holds(self._on_command, settings={"set_interval"}), "my_command")
        self._late.when_read(self._read_settings, self._use_settings, self._async_startup)

    The wait takes one thread of its own and none that AppDaemon or another app needs. AppDaemon ends
    it with the app, as it does with every task.
    """

    #: How long one try may take. It is short, because a try costs nothing and the log should tell.
    ANSWER_S = 10.0
    #: The pauses between the tries. The last one repeats.
    PAUSES_S = (5.0, 10.0, 20.0, 40.0, 60.0)
    #: After this, a request that came while the app waited would surprise people.
    STILL_MEANT_S = 120.0

    def __init__(self, app: Any) -> None:
        self._app = app
        self._files = _READERS.setdefault(app.name, FileWorker(self.ANSWER_S))
        self._state = "waits"  # then "runs", or "failed"
        self._saved: Any = None
        self._then: Optional[Callable[[Any], None]] = None
        self._startup: Optional[Callable[[], Coroutine]] = None
        self._kept: dict[Hashable, tuple[float, bool, str, Callable[[], bool], Callable[[bool], None]]] = {}

    def when_read(
        self,
        read: Callable[[], Any],
        then: Optional[Callable[[Any], None]] = None,
        startup: Optional[Callable[[], Coroutine]] = None,
    ) -> None:
        """Run *read* away from AppDaemon until it raises no ``OSError``.

        *then* gets what it returned and runs in the app's own thread. *startup*, the async part of the
        start, comes after it, and last the requests that came in between.
        """
        self._then, self._startup = then, startup
        if _NOT_STARTED.get(self._app.name, (0, True))[1]:  # one that is started again waits since the first time
            _NOT_STARTED[self._app.name] = (time.monotonic(), False)
        self._app.create_task(self._wait(read))

    def holds(
        self,
        callback: Callable[[str, dict, dict], None],
        settings: Collection[str] = (),
        target: Callable[[dict], Hashable] = by_command,
        when_old: Callable[[dict], dict] = lambda data: data,
        still_true: Callable[[dict], bool] = lambda data: True,
    ) -> Callable[[str, dict, dict], None]:
        """An event callback that keeps what comes before the app has its files.

        The commands in *settings* only change what is saved: all of them are carried out, however old.
        *when_old* says what is left of one that is no longer young. Of the other commands the app gets the
        last one for each *target*, and only when it is still young and *still_true* says so.
        """

        @functools.wraps(callback)
        def held(event: str, data: dict, kwargs: dict) -> None:
            if self._state == "runs":
                callback(event, data, kwargs)
            elif self._state == "waits":
                command = data.get("command")
                lasting = command in settings
                key: Hashable = object() if lasting else (callback, target(data))
                self._kept.pop(key, None)  # so that the last one also comes last
                self._kept[key] = (
                    time.monotonic(), lasting, str(command or event), lambda: still_true(data),
                    lambda old: callback(event, when_old(data) if old else data, kwargs),
                )

        return held

    @staticmethod
    def may_save(path: str) -> None:
        """Raises when saving to *path* would destroy the only copy of a damaged file."""
        if path in _NOT_KEPT:
            raise PermissionError(f"{path} is damaged and no copy of it could be kept, so nothing is saved over it")

    async def _wait(self, read: Callable[[], Any]) -> None:
        began = time.monotonic()
        tries = 0
        while True:
            try:
                self._saved = await self._files.run(read)
                break
            except OSError as exc:  # StorageStuck is one
                if not tries:
                    self._app.log(
                        f"The files of this app cannot be read yet: {exc!r}. It waits for them and then starts by "
                        "itself, with its saved settings",
                        level="WARNING",
                    )
                pause = self.PAUSES_S[min(tries, len(self.PAUSES_S) - 1)]
                tries += 1
                await asyncio.sleep(pause)
            except Exception:
                self._fail()
                return
        if tries:
            self._app.log(f"The files can be read again after {time.monotonic() - began:.0f} s. The app starts now")
        self._app.run_in(self._go_on, 0)

    def _go_on(self, kwargs: Any = None) -> None:
        """In the app's own thread, where the events arrive too. So none of them comes in between."""
        try:
            if self._then:
                self._then(self._saved)
        except Exception:
            self._fail()
            return
        self._saved = None
        if self._startup:
            self._app.create_task(self._start_up())
        else:
            self._release()

    async def _start_up(self) -> None:
        try:
            await self._startup()
        except Exception:
            # As when it was the last thing initialize() did: the app has its settings and takes requests.
            self._app.log(f"The start is not complete:\n{traceback.format_exc()}", level="ERROR")
        self._app.run_in(self._release, 0)

    def _fail(self) -> None:
        self._state = "failed"
        _NOT_STARTED[self._app.name] = (time.monotonic(), True)
        self._kept.clear()
        self._app.log(f"This app does not start:\n{traceback.format_exc()}", level="ERROR")

    def _release(self, kwargs: Any = None) -> None:
        self._state = "runs"
        _NOT_STARTED.pop(self._app.name, None)
        kept, self._kept = self._kept, {}
        dropped = []
        for came, lasting, name, is_true, carry_out in kept.values():
            old = time.monotonic() - came > self.STILL_MEANT_S
            try:
                if not lasting and (old or not is_true()):
                    dropped.append(name)
                    continue
                carry_out(old)
            except Exception:
                self._app.log(f"{name} failed:\n{traceback.format_exc()}", level="ERROR")
        if dropped:
            self._app.log(f"Too old to be carried out now, after the wait: {', '.join(dropped)}", level="WARNING")
