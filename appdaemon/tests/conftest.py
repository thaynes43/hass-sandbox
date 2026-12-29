"""Pytest configuration and shared test doubles for the AppDaemon suite.

## Why there is a forced GC pass after every test

A coroutine that is created but never awaited raises
``RuntimeWarning: coroutine '...' was never awaited`` from its ``__del__``.
``__del__`` runs whenever the interpreter happens to finalise the object,
which for a coroutine trapped in a ``MagicMock``'s ``call_args`` (or in any
other reference cycle) means "the next time the cyclic garbage collector
runs" — i.e. during some *other*, entirely innocent test.

That misattribution is what made this class of defect impossible to fix: the
gated suite blamed ~40 tests that were not leaking anything. The autouse
fixture below forces ``gc.collect()`` in every test's teardown, so an
un-awaited coroutine is finalised while its own test is still the current
item and the warning lands on the test that actually leaked it.

Keep the fixture. It is what makes the ``filterwarnings`` gate in
``pytest.ini`` trustworthy.
"""

import asyncio
import builtins
import errno
import gc
import inspect
import io
import os
import sys
import threading
from unittest.mock import DEFAULT, MagicMock

import pytest


@pytest.fixture(scope="session", autouse=True)
def _freeze_import_time_heap():
    """Move the import-time heap out of the collector's reach, once.

    Purely a speed measure for the per-test ``gc.collect()`` below. By the time
    the first test runs, pytest has imported every test module, so the heap is
    large and static; ``gc.freeze()`` parks all of it in the permanent
    generation, which full collections never scan. Objects created afterwards —
    including every coroutine a test might leak — are unaffected, so the gate
    is exactly as strict, it just stops re-walking the same 100+ modules 3355
    times. Measured on the full suite: 293s without, 187s with (baseline 180s).
    """
    gc.collect()
    gc.freeze()
    yield
    gc.unfreeze()


@pytest.fixture(autouse=True)
def _finalize_coroutines_in_own_test():
    """Force a GC pass in every test's teardown.

    Autouse fixtures are set up before explicitly requested ones, so this
    tears down *last* — after function-scoped fixtures have released their
    mocks. A coroutine reachable only from that function-scoped state is
    therefore collected here, and its "never awaited" RuntimeWarning is
    attributed to the test that leaked it rather than to whichever test the
    collector happened to interrupt.

    That covers every leak found so far, but it is not absolute. A coroutine
    still held by a module-, class- or session-scoped fixture outlives this
    teardown, and so does one pinned by the traceback pytest retains for a
    *failing* test. Either is finalised later and can still land on a
    bystander — so if a reported leak makes no sense for the test named,
    check for a wider-scoped holder before believing the attribution.
    """
    yield
    gc.collect()


def _close_coroutine_args(*args, **kwargs):
    """Close any coroutine passed positionally, then defer to the mock.

    Returning ``DEFAULT`` keeps ``MagicMock``'s normal return value, so a
    double built with this side effect behaves exactly like the bare
    ``MagicMock()`` it replaces — it just does not leak the coroutine.
    """
    for arg in args:
        if inspect.iscoroutine(arg):
            arg.close()
    return DEFAULT


def closing_create_task(**kwargs) -> MagicMock:
    """A ``create_task``/``run_in`` double that closes what it is handed.

    Use this in place of a bare ``MagicMock()`` whenever a test does not care
    whether the scheduled coroutine actually runs. If the test *does* care,
    capture the coroutine and await it instead — see the
    ``app.captured_tasks`` + ``_drive()`` pattern in
    ``test_repairable_network_protocol_checker.py``.
    """
    return MagicMock(side_effect=_close_coroutine_args, **kwargs)


class Share:
    """A folder that can stop answering, as ``/media`` does when its server hangs.

    It sees every file call below the folder, and which of them ran on an event loop.
    """

    #: How long a call hangs. Longer than any test waits, so that none passes because the call gave up.
    HANGS_S = 2.0

    def __init__(self, folder) -> None:
        self._folder = str(folder)
        self._answers = threading.Event()
        self._answers.set()
        self._only = ""
        self._broken = 0
        self.calls: list[tuple[str, str]] = []
        self.on_the_loop: list[tuple[str, str]] = []
        self.waiting = 0
        self.refused = 0

    def stops(self, only: str = "") -> None:
        """From now on every call waits, or every one with *only* in its path."""
        self._only = only
        self._answers.clear()

    def fails(self, times: int = sys.maxsize) -> None:
        """From now on the next *times* calls come back at once with an error."""
        self._broken = times

    def answers(self) -> None:
        self._broken = 0
        self._answers.set()

    def watch(self, name: str, call):
        def watched(path, *args, **kwargs):
            if isinstance(path, (str, os.PathLike)) and os.fspath(path).startswith((self._folder, "/media/")):
                self._seen(name, os.fspath(path))
                if os.fspath(path).startswith("/media/"):
                    raise FileNotFoundError(errno.ENOENT, "Not on this machine", os.fspath(path))
            return call(path, *args, **kwargs)

        return watched

    def _seen(self, name: str, path: str) -> None:
        self.calls.append((name, path))
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            pass
        else:
            self.on_the_loop.append((name, path))
        if self._broken:
            self._broken -= 1
            self.refused += 1
            raise OSError(errno.EIO, "Input/output error", path)
        if not self._answers.is_set() and self._only in path:
            self.waiting += 1
            # A real one never comes back. This one does, so code that waits on the loop fails and does not hang.
            self._answers.wait(self.HANGS_S)
            self.waiting -= 1


@pytest.fixture
def share(tmp_path, monkeypatch):
    """``tmp_path`` as a :class:`Share`."""
    seen = Share(tmp_path)
    for name in ("listdir", "mkdir", "open", "remove", "rename", "replace", "stat", "unlink"):
        monkeypatch.setattr(os, name, seen.watch(name, getattr(os, name)))
    opened = seen.watch("open", io.open)
    monkeypatch.setattr(builtins, "open", opened)
    monkeypatch.setattr(io, "open", opened)
    yield seen
    seen.answers()


async def until(true) -> None:
    """Wait until *true()* holds."""
    for _ in range(400):
        if true():
            return
        await asyncio.sleep(0.005)
    raise AssertionError("it never came to that")


def start_app(app) -> None:
    """``app.initialize()``, then what the app does when its files have been read.

    Only the steps of its ``LateStart`` run here, and not the async part of the start: a test that wants it
    awaits ``app._async_startup()``. Whatever else the app hands to ``create_task`` or ``run_in`` goes to the
    doubles of the test.
    """
    if not hasattr(app, "name"):  # AppDaemon has always set it
        app.name = type(app).__name__
    create_task, run_in = app.create_task, app.run_in
    reading, steps = [], []
    app.create_task = reading.append
    try:
        app.initialize()
    finally:
        app.create_task = create_task
    late = app._late

    def note(callback, delay, *args, **kwargs):
        if getattr(callback, "__self__", None) is late:
            return steps.append(callback)
        return run_in(callback, delay, *args, **kwargs)

    def skip(coroutine, *args, **kwargs):
        if coroutine.__qualname__ != "LateStart._start_up":
            return create_task(coroutine, *args, **kwargs)
        coroutine.close()
        steps.append(late._release)

    app.run_in, app.create_task = note, skip
    try:
        for wait in reading:
            # In a thread, because an async test has a loop already.
            thread = threading.Thread(target=asyncio.run, args=(wait,))
            thread.start()
            thread.join()
        for step in steps:
            step({})
    finally:
        app.run_in, app.create_task = run_in, create_task
    assert late._state == "runs", app.log.call_args
