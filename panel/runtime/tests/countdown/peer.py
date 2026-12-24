"""Offline edit comparison. Only the candidate writes, to a temporary database."""

from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from typing import Any

from server.source import run
from server.store import Conflict, Store
from tests.countdown_reference import _load_app

NOW = datetime(2030, 1, 1, 12)
FIELDS = ("id", "title", "subtitle", "target_datetime")


def compare(snapshot: dict[str, Any], app: Any) -> None:
    rows, index = snapshot["countdowns"], snapshot["active_index"]
    assert rows == [{k: row[k] for k in FIELDS} for row in app._countdowns]
    assert index == app._active_index
    assert snapshot["rotation_interval_s"] == app._rotation_interval_s
    assert run([dict(row, hidden=False) for row in rows], NOW, index) == app.published


def exercise(path: Path) -> None:
    module = _load_app(NOW)
    app = module.CountdownApp([], 0)
    app._save_state = lambda: None
    app.run_every = lambda *_args, **_kwargs: None  # no clock here: only the saved interval is compared
    app._publish_sensor()
    for line in sys.stdin:
        edit = json.loads(line)
        result = "read"
        if edit is not None:
            try:
                saved = Store(path).apply(edit)
            except Conflict:
                result = "conflict"
            else:
                result = "saved"
                # Replay independently via the checked-in handlers. Use the same
                # generated id so we can compare the next edit without a mapping.
                payload = edit["payload"].copy()
                # Compare the same editor inputs. The legacy handler itself
                # would retain surrounding whitespace on a raw title.
                if edit["command"] == "save_countdown":
                    payload["title"] = payload["title"].strip()
                if edit["command"] == "save_countdown" and not payload["id"]:
                    key = saved["countdowns"][-1]["id"]
                    module.uuid = SimpleNamespace(uuid4=lambda key=key: key)
                app.published = None
                app._on_command(
                    "edit", {"command": edit["command"], "payload": payload}, {}
                )
        snapshot = Store(path).read()
        compare(snapshot, app)
        print(json.dumps({"result": result, "model": snapshot}), flush=True)


if __name__ == "__main__":
    with TemporaryDirectory() as temporary:
        exercise(Path(temporary) / "countdowns.sqlite")
