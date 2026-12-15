"""Run the offline browser through the ASGI gateway and synthetic player subscriptions."""

import asyncio
import json
import sys

from tests.harness import Harness
from tests.volume_controls import volume_attributes, volume_policy, volume_states

# Independent expectations for each tap: player, reported baseline and requested percent.
STEPS = [("kitchen", 35, 40), ("den", 40, 35), ("kitchen", 40, 45), ("den", 98, 100), ("den", 2, 0)]
REPORTS = {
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
}


async def main():
    harness = Harness(states=volume_states(), policy=volume_policy())
    ha = harness.ha
    ha.attributes.update(volume_attributes())
    ha.apply_service_calls = False
    contexts = {}
    async with harness:
        client = await harness.client(view=None)
        assert client.accepted
        for line in sys.stdin:
            for step in json.loads(line):
                if step == "expire":
                    await harness.clock.advance(3.1)
                elif step == "offline":
                    ha.go_down()
                elif step == "recover":
                    ha.up = True
                    await harness.clock.advance(3)
                elif isinstance(step, str):
                    speaker, value, cause = REPORTS[step]
                    entity = f"media_player.synthetic_{speaker}"
                    context = contexts[cause] if cause else ha.new_context()
                    change = {"+": {"c": context}}
                    if value is None:
                        ha.attributes[entity].pop("volume_level")
                        change["-"] = {"a": ["volume_level"]}
                    else:
                        attrs = {"volume_level": value / 100}
                        ha.attributes[entity].update(attrs)
                        change["+"]["a"] = attrs
                    ha.push_raw_event({"c": {entity: change}})
                elif step["type"] == "command":
                    count = len(ha.service_calls)
                    speaker, baseline, level = STEPS[count]
                    assert step["actionId"] == f"{speaker}.volume"
                    assert step["args"] == {"from": baseline, "level": level}
                    contexts[speaker] = ha.ack_context = ha.new_context()
                    await client.send(step)
                    await harness.clock.advance(0)
                    assert len(ha.service_calls) == count + 1
                    call = ha.service_calls[-1]
                    assert call["domain"] == "media_player" and call["service"] == "volume_set"
                    assert call["target"] == {"entity_id": f"media_player.synthetic_{speaker}"}
                    assert call["service_data"] == {"volume_level": level / 100}
                else:
                    await client.send(step)
                await harness.clock.advance(0)
            print(json.dumps({"frames": client.drain(), "calls": len(ha.service_calls)}), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
