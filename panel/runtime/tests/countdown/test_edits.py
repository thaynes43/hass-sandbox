"""Replay edits even when only the AppDaemon publisher changes and CI skips Chromium."""

import json
import os
import subprocess
import sys
from pathlib import Path


def test_edit_replay() -> None:
    root = Path(__file__).resolve().parents[3]
    peer = Path(__file__).with_name("peer.py")
    paths = os.pathsep.join(
        str(root / name) for name in ("gateway", "features/countdown")
    )
    with subprocess.Popen(
        [sys.executable, str(peer)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        env={"PYTHONPATH": paths},
    ) as proc:
        assert proc.stdin and proc.stdout

        def send(command, revision, payload):
            print(
                json.dumps(
                    {"command": command, "revision": revision, "payload": payload}
                ),
                file=proc.stdin,
                flush=True,
            )
            return json.loads(proc.stdout.readline())

        row = {
            "id": "",
            "title": "  Camp  ",
            "subtitle": "",
            "target_datetime": "2031-03-14T19:30",
        }
        added = send("save_countdown", 0, row)
        (first,) = added["model"]["countdowns"]
        assert first["title"] == "Camp"
        second = send("save_countdown", 1, dict(row, title="Trip"))
        assert len(second["model"]["countdowns"]) == 2
        assert (
            send("set_rotation_interval", 2, {"seconds": 20})["model"][
                "rotation_interval_s"
            ]
            == 20
        )
        key = {"id": first["id"]}
        assert send("delete_countdown", 2, key)["result"] == "conflict"
        revised = send("save_countdown", 3, dict(first, title="Campout"))
        assert revised["model"]["countdowns"][0]["title"] == "Campout"
        final = send("delete_countdown", 4, key)
        assert final["model"]["countdowns"] == second["model"]["countdowns"][1:]
        proc.stdin.close()
        assert proc.wait(timeout=10) == 0
