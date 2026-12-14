"""Offline timer exercise. Model observations are separate from relay receipts."""

import json
import sys

from tests.timer_relay import TimerRelay


def main():
    sent = []
    relay = TimerRelay(sent.append)
    model = {}
    pending = {}
    seq = 0

    def reading(slot, state, episode, seconds, duration):
        model[f"timer{slot}"] = {"state": state, "episode": episode, "seconds": seconds}
        # The relay observes the configured duration. Only the UI sees time left.
        return relay.observe(slot, state, episode, duration)

    reading(1, "active", "run1", 120, 300)
    reading(2, "paused", "run2", 54, 90)
    reading(3, "ringing", "run3", 0, 60)
    for line in sys.stdin:
        frames = []
        for step in json.loads(line):
            if isinstance(step, str):
                slot, state, episode, seconds, duration = {
                    "replace": (2, "paused", "new2", 90, 150),
                    "extend": (1, "active", "run1", 179, 360),
                    "silence": (3, "idle", "run3", 0, 60),
                    "cancel": (2, "idle", "new2", 0, 150),
                }[step]
                status = reading(slot, state, episode, seconds, duration)
                seq += 1
                key = f"timer{slot}"
                frames.append({"type": "diff", "epoch": 1, "seq": seq, "changes": {key: model[key]}, "removed": []})
                if status is not None:
                    frames.append({"type": "result", "requestId": pending.pop(slot), "status": status})
            elif step["type"] == "hello":
                assert step["viewId"] == "home"
                frames.append({
                    "type": "snapshot", "requestId": step["requestId"], "viewId": "home",
                    "schemaVersion": 1, "epoch": 1, "seq": 0, "available": True, "model": model,
                })
            else:
                assert step["type"] == "command" and step["epoch"] == 1
                name, op = step["actionId"].split(".")
                slot = {"timer1": 1, "timer2": 2, "timer3": 3}[name]
                assert step["args"] == {"episode": model[name]["episode"]}
                status = relay.request(step["actionId"], step["args"])
                assert status == "accepted" and slot not in pending
                pending[slot] = step["requestId"]
                assert set(sent[-1]) == {"command", "payload"} and sent[-1]["command"] == op
                expected = {"slot": slot, "seconds": 60} if op == "add" else {"slot": slot}
                assert json.loads(sent[-1]["payload"]) == expected
                frames.append({"type": "result", "requestId": step["requestId"], "status": status})
        print(json.dumps({"frames": frames, "calls": len(sent)}), flush=True)


if __name__ == "__main__":
    main()
