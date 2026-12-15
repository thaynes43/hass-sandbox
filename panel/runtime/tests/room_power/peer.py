"""The real binding compiler and ASGI session over stdio with invented rooms."""

import asyncio
import json
import sys

from bindings.compile import VIEWS, compile_views
from panel_gateway.connected import load_policy
from panel_gateway.room_power import compile_power
from tests.harness import Harness


def rooms():
    source = {"home": {"sensor.synthetic_temperature": "weather"}}
    labels = {}
    states = {"sensor.synthetic_temperature": "78"}
    for number, view in enumerate(VIEWS[1:]):
        source[view] = {}
        for pos, (kind, group) in enumerate(
            (
                ("light", "lights"),
                ("light", "lights"),
                ("switch", "switches"),
                ("fan", "fans"),
            )
        ):
            entity = f"{kind}.synthetic_area_{number}_{pos}"
            source[view][entity] = group
            # Adjacent rooms deliberately share the same labels.
            labels[entity] = ("Reading", "Ceiling", "Outlet", "Fan")[pos]
            states[entity] = "off"
    binding = compile_views({"source": source, "labels": labels})
    grants = []
    keys = {}
    targets = {}
    for view in VIEWS[1:]:
        keys[view] = []
        for n, item in enumerate(binding["views"][view]):
            key, entity = item["id"], item["entity"]
            keys[view].append(key)
            targets[key] = entity
            if n != 1:
                grants.append({"view": view, "key": key, "entity": entity})
    policy = compile_power(binding, grants)
    assert not load_policy(binding).actions
    assert set(policy.actions) == {g["key"] + ".set" for g in grants}
    return policy, states, keys, targets


async def main():
    policy, states, keys, targets = rooms()
    async with Harness(states=states, policy=policy) as harness:
        client = await harness.client(view=None)
        assert client.accepted
        harness.ha.apply_service_calls = False
        expected = None
        print(
            json.dumps({"keys": keys, "capabilities": sorted(policy.actions)}),
            flush=True,
        )
        for line in sys.stdin:
            batch = json.loads(line)
            for frame in batch:
                if frame == "deliver":
                    assert expected is not None
                    target, on, context = expected
                    call = harness.ha.service_calls[-1]
                    assert call["target"] == {"entity_id": target}
                    assert call["domain"] == target.split(".")[0]
                    assert call["service"] == ("turn_on" if on else "turn_off")
                    assert not call.get("service_data")
                    harness.ha.set_state(target, "on" if on else "off", context)
                    expected = None
                elif frame["type"] == "outside":
                    harness.ha.set_state(
                        targets[frame["key"]], frame["state"], "someone-else"
                    )
                else:
                    if frame["type"] == "command":
                        context = harness.ha.new_context()
                        harness.ha.ack_context = context
                        # Negative frames must reach the policy unchanged too.
                        target = targets.get(frame["actionId"].removesuffix(".set"))
                        wanted = frame["args"].get("on")
                        expected = (target, wanted, context)
                    await client.send(frame)
                await harness.clock.advance(0)
            await harness.clock.advance(0.3)
            frames = client.drain()
            wire = json.dumps(
                {"frames": frames, "calls": len(harness.ha.service_calls)}
            )
            assert ".synthetic_" not in wire
            print(wire, flush=True)


if __name__ == "__main__":
    asyncio.run(main())
