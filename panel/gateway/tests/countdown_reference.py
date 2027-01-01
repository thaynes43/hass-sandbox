"""Run the checked-in CountdownApp publisher on offline synthetic fixtures."""

from __future__ import annotations

import builtins
from datetime import datetime, tzinfo
from logging import Logger
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any, Self

_APP_SOURCE = (
    Path(__file__).resolve().parents[3]
    / "appdaemon/apps/countdown_app/countdown_app.py"
)
_INPUT_FIELDS = ("id", "title", "target_datetime", "hidden", "private")
_OUTPUT_FIELDS = (*_INPUT_FIELDS, "countdown_text")
_STDLIB_IMPORTS = frozenset({"__future__", "datetime", "pathlib", "typing"})


def _output_row(row: dict[str, Any]) -> dict[str, Any]:
    return {key: row[key] for key in _OUTPUT_FIELDS if key in row}


class _StateRecorder:
    def __init__(self, rows: list[dict[str, Any]], index: int) -> None:
        self._countdowns = [
            {key: row[key] for key in _INPUT_FIELDS if key in row} for row in rows
        ]
        self._active_index = index
        self._rotation_interval_s = 15
        self.published: dict[str, Any] | None = None

    def log(self, message: str, *, level: str) -> None:
        pass

    def set_state(
        self, entity_id: str, *, state: str, attributes: dict[str, Any]
    ) -> None:
        if entity_id != "sensor.countdown_status" or self.published is not None:
            raise AssertionError("expected one countdown sensor update")
        self.published = {
            "state": state,
            "attributes": {
                "countdowns": [_output_row(row) for row in attributes["countdowns"]],
                "active_countdown": _output_row(attributes["active_countdown"]),
                "visible_count": attributes["visible_count"],
                "active_index": attributes["active_index"],
            },
        }


def _deny_secret_resolution(*args: object, **kwargs: object) -> None:
    raise AssertionError("offline countdown publisher tried to resolve a secret")


def _load_app(now: datetime) -> ModuleType:
    class FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz: tzinfo | None = None) -> Self:
            if tz is not None:
                raise AssertionError("countdown publisher requested a timezone")
            return cls.combine(now.date(), now.time())

    stubs = {
        "hassapi": SimpleNamespace(Hass=_StateRecorder),
        "providers.secrets": SimpleNamespace(
            resolve_arg_secret=_deny_secret_resolution
        ),
        "sys": SimpleNamespace(path=[]),
        "logging": SimpleNamespace(getLogger=Logger),
        # These imports support lifecycle and commands outside the publisher.
        "providers.late_start": SimpleNamespace(LateStart=None, read_saved=None),
        "json": SimpleNamespace(),
        "os": SimpleNamespace(),
        "threading": SimpleNamespace(),
        "uuid": SimpleNamespace(),
    }

    def offline_import(
        name: str,
        global_scope: dict[str, Any] | None = None,
        local_scope: dict[str, Any] | None = None,
        fromlist: tuple[str, ...] | None = (),
        level: int = 0,
    ) -> object:
        if level == 0 and name in stubs:
            return stubs[name]
        if level == 0 and name in _STDLIB_IMPORTS:
            return builtins.__import__(name, global_scope, local_scope, fromlist, level)
        raise ImportError(f"unexpected offline countdown import: {name}")

    # Only this module sees the stub imports, including the path that AppDaemon
    # appends to at import time. Load source directly to avoid bytecode writes.
    app = ModuleType("_panel_countdown_reference_app")
    app.__file__ = str(_APP_SOURCE)
    app.__dict__["__builtins__"] = vars(builtins) | {"__import__": offline_import}
    code = compile(_APP_SOURCE.read_bytes(), app.__file__, "exec")
    exec(code, app.__dict__)  # noqa: S102 (fixed, checked-in AppDaemon source)
    app.__dict__["datetime"] = FrozenDatetime
    return app


def run(
    rows: list[dict[str, Any]], now: datetime, index: int, *, rotate: bool = False
) -> dict[str, Any]:
    """Capture one countdown or rotation tick with a naive local clock."""
    if now.utcoffset() is not None or type(index) is not int:
        raise ValueError("expected a naive clock and an integer cursor")

    app = _load_app(now).CountdownApp(rows, index)
    if rotate:
        app._on_rotation_tick({})
    else:
        app._on_countdown_tick({})
    result: dict[str, Any] | None = app.published
    if result is None:
        raise AssertionError("countdown sensor update was missing")
    return result
