"""OP1319. Browser and gateway communicate over stdio, with only synthetic state in memory."""

import asyncio
import json
import sys

from bindings.compile import VIEWS, compile_views
from panel_gateway.connected import load_policy
from tests.harness import Harness
from tests.room_levels import compile_levels


def rooms():
    source = {"home": {"sensor.synthetic_weather": "weather"}}
    labels = {}
    states = {"sensor.synthetic_weather": "16"}
    for i, view in enumerate(VIEWS[1:]):
        source[view] = {}
        for j, name in enumerate(("West reading light", "Unassigned", "Ceiling fan")):
            domain = "fan" if j == 2 else "light"
            entity = f"{domain}.synthetic_area_{i}_{j}"
            source[view][entity] = domain + "s"
            labels[entity] = name  # deliberately repeated in adjacent rooms
            states[entity] = "off"
    binding = compile_views({"source": source, "labels": labels})
    grants = []
    keys, targets = {}, {}
    for view in VIEWS[1:]:
        keys[view] = []
        for j, row in enumerate(binding["views"][view]):
            key, entity = row["id"], row["entity"]
            keys[view].append(key)
            targets[key] = entity
            if j != 1:
                grants.append({"view": view, "key": key, "entity": entity})
    policy = compile_levels(binding, grants)
    assert not load_policy(binding).actions
    assert set(policy.actions) == {g["key"] + ".level" for g in grants}
    return policy, states, keys, targets


def attributes(entity, percent):
    if entity.startswith("fan."):
        return {"percentage": percent}
    return {"brightness": (255 * percent + 50) // 100}


def observe(ha, entity, percent, context):
    state = "unavailable" if percent is None else "on" if percent else "off"
    ha.states[entity] = state
    ha.contexts[entity] = context
    change = {"s": state, "c": context}
    if percent:
        change["a"] = ha.attributes[entity] = attributes(entity, percent)
    # An off or absent observation can retain the last level.
    ha.push_raw_event({"c": {entity: {"+": change}}})


def verify(call, entity, percent):
    assert call["target"] == {"entity_id": entity}
    domain = entity.split(".")[0]
    assert call["domain"] == domain
    if percent == 0:
        assert call["service"] == "turn_off"
        assert "service_data" not in call
    else:
        assert call["service"] == ("turn_on" if domain == "light" else "set_percentage")
        assert call["service_data"] == attributes(entity, percent)


async def main():
    policy, states, keys, targets = rooms()
    async with Harness(states=states, policy=policy) as h:
        client = await h.client(view=None)
        assert client.accepted
        h.ha.apply_service_calls = False
        pending = None
        print(json.dumps({"keys": keys, "capabilities": sorted(policy.actions)}), flush=True)
        for line in sys.stdin:
            for frame in json.loads(line):
                if frame == "deliver":
                    assert pending is not None
                    observe(h.ha, *pending)
                    pending = None
                elif frame == "mismatch":
                    assert pending is not None
                    entity, wanted, context = pending
                    observe(h.ha, entity, 12 if wanted != 12 else 13, context)
                elif frame["type"] == "outside":
                    observe(h.ha, targets[frame["key"]], frame["percent"], "another-display")
                else:
                    before = len(h.ha.service_calls)
                    if frame["type"] == "command":
                        context = h.ha.new_context()
                        h.ha.ack_context = context
                    await client.send(frame)
                    await h.clock.advance(0)
                    if len(h.ha.service_calls) != before:
                        assert len(h.ha.service_calls) == before + 1
                        assert pending is None and frame["type"] == "command"
                        entity = targets[frame["actionId"].removesuffix(".level")]
                        percent = frame["args"]["percent"]
                        verify(h.ha.service_calls[-1], entity, percent)
                        pending = (entity, percent, context)
                await h.clock.advance(0)
            await h.clock.advance(0.3)
            wire = json.dumps({"frames": client.drain(), "calls": len(h.ha.service_calls)})
            assert ".synthetic_" not in wire
            print(wire, flush=True)
        assert pending is None


if __name__ == "__main__":
    asyncio.run(main())
