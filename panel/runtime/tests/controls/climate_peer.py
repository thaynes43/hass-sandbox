"""Isolated thermostat observations for the browser. No sockets or live targets."""

import json
import sys

from tests.climate_relay import ClimateRelay


def main():
    sent = []
    relay = ClimateRelay(sent.append)
    model = {
        "zone1": {"mode": "heat", "current": 68.4, "target": 70},
        "zone2": {"mode": "auto", "current": 71, "low": 65, "high": 75},
    }
    for zone in (1, 2):
        assert relay.observe(zone, model[f"zone{zone}"]) is None
    pending = {}
    seq = 0
    # Independent expectations for each tap, including the zone, the service and the full payload.
    script = iter([
        (1, "set", {"target": 71}, {"temperature": 71}),
        (2, "set", {"low": 66, "high": 75}, {"target_temp_low": 66, "target_temp_high": 75}),
        (2, "set", {"low": 66, "high": 74}, {"target_temp_low": 66, "target_temp_high": 74}),
        (1, "mode", {"mode": "cool"}, {"hvac_mode": "cool"}),
        (1, "mode", {"mode": "off"}, {"hvac_mode": "off"}),
        (1, "mode", {"mode": "auto"}, {"hvac_mode": "auto"}),
        (1, "mode", {"mode": "heat"}, {"hvac_mode": "heat"}),
    ])
    for line in sys.stdin:
        frames = []
        for step in json.loads(line):
            if isinstance(step, str):
                if step == "expire":
                    request = pending.pop(1)
                    assert relay.expire(1, request) == "error"
                    frames.append({"type": "result", "requestId": request, "status": "error"})
                    continue
                zone, reading = {
                    "raised": (1, {"mode": "heat", "current": 68.4, "target": 72}),
                    "measured": (1, {"mode": "heat", "current": 68.5, "target": 70}),
                    "reset": (1, {"mode": "heat", "current": 68.4, "target": 70}),
                    "wider": (2, {"mode": "auto", "current": 71, "low": 65, "high": 77}),
                    "single": (2, {"mode": "heat", "current": 71, "target": 70}),
                    "normal": (2, {"mode": "auto", "current": 71, "low": 65, "high": 75}),
                    "other": (1, {"mode": "heat", "current": 67, "target": 71}),
                    "heat": (1, {"mode": "heat", "current": 68, "target": 71}),
                    "low": (2, {"mode": "auto", "current": 71, "low": 66, "high": 75}),
                    "high": (2, {"mode": "auto", "current": 71, "low": 66, "high": 74}),
                    "cool": (1, {"mode": "cool", "current": 69, "target": 73}),
                    "off": (1, {"mode": "off", "current": 69}),
                    "auto": (1, {"mode": "auto", "current": 69, "low": 67, "high": 76}),
                }[step]
                request = pending.get(zone, "external")
                status = relay.observe(zone, reading, "unrelated" if step == "other" else request)
                seq += 1
                key = f"zone{zone}"
                model[key] = reading
                frames.append({"type": "diff", "epoch": 1, "seq": seq, "changes": {key: reading}, "removed": []})
                if status is not None:
                    frames.append({"type": "result", "requestId": pending.pop(zone), "status": status})
            elif step["type"] == "hello":
                assert step["viewId"] == "home"
                frames.append({
                    "type": "snapshot", "requestId": step["requestId"], "viewId": "home",
                    "schemaVersion": 1, "epoch": 1, "seq": 0, "available": True, "model": model,
                })
            else:
                assert step["type"] == "command" and step["epoch"] == 1
                zone, action, args, data = next(script)
                assert step["actionId"] == f"zone{zone}.{action}" and step["args"] == args
                request = step["requestId"]
                assert zone not in pending
                assert relay.request(step["actionId"], step["args"], request) == "accepted"
                pending[zone] = request
                assert sent[-1] == {
                    "entity_id": f"climate.synthetic_zone{zone}",
                    "service": "set_temperature" if action == "set" else "set_hvac_mode",
                    "data": data,
                }
                frames.append({"type": "result", "requestId": request, "status": "accepted"})
        print(json.dumps({"frames": frames, "calls": len(sent)}), flush=True)


if __name__ == "__main__":
    main()
