"""Observe two synthetic players independently of their volume receipts."""

import json
import sys

from tests.volume_relay import VolumeRelay


def main():
    calls = []
    relay = VolumeRelay(calls.append)
    model = {"kitchen": {"state": "paused", "volume": 35}, "den": {"state": "playing", "volume": 45}}
    for speaker, reading in model.items():
        assert relay.observe(speaker, reading) is None
    script = iter([("kitchen", 40), ("den", 35), ("kitchen", 45), ("den", 100), ("den", 0)])
    pending = {}
    seq = 0
    for line in sys.stdin:
        frames = []
        for step in json.loads(line):
            if step == "expire":
                request = pending.pop("kitchen")
                assert relay.expire("kitchen", request) == "error"
                frames.append({"type": "result", "requestId": request, "status": "error"})
            elif isinstance(step, str):
                speaker, value, cause = {
                    "external": ("kitchen", 45, None),
                    "restore": ("kitchen", 35, None),
                    "other": ("den", 40, "kitchen"),
                    "quieter": ("den", 35, "den"),
                    "louder": ("kitchen", 40, "kitchen"),
                    "missing": ("den", None, None),
                    "near_top": ("den", 98, None),
                    "top": ("den", 100, "den"),
                    "near_bottom": ("den", 2, None),
                    "bottom": ("den", 0, "den"),
                }[step]
                reading = {"state": model[speaker]["state"]}
                if value is not None:
                    reading["volume"] = value
                model[speaker] = reading
                result = relay.observe(speaker, reading, pending[cause] if cause else None)
                seq += 1
                frames.append({"type": "diff", "epoch": 1, "seq": seq, "changes": {speaker: reading}, "removed": []})
                if result:
                    frames.append({"type": "result", "requestId": pending.pop(speaker), "status": result})
            elif step["type"] == "hello":
                assert step["viewId"] == "home"
            elif step["type"] == "view":
                assert step["viewId"] == "rooms/kitchen"
                frames.append({
                    "type": "snapshot", "requestId": step["requestId"], "viewId": step["viewId"],
                    "schemaVersion": 1, "epoch": 1, "seq": 0, "available": True, "model": model,
                })
            else:
                speaker, level = next(script)
                assert step["type"] == "command" and step["epoch"] == 1
                assert step["actionId"] == f"{speaker}.volume" and step["args"] == {"from": model[speaker]["volume"], "level": level}
                request = step["requestId"]
                assert speaker not in pending
                assert relay.request(step["actionId"], step["args"], request) == "accepted"
                assert calls[-1] == {
                    "entity_id": f"media_player.synthetic_{speaker}",
                    "service": "volume_set",
                    "data": {"volume_level": level / 100},
                }
                pending[speaker] = request
                frames.append({"type": "result", "requestId": request, "status": "accepted"})
        print(json.dumps({"frames": frames, "calls": len(calls)}), flush=True)


if __name__ == "__main__":
    main()
