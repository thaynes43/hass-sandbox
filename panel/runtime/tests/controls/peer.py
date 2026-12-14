"""One test peer. Real gateway over stdio and in-process ASGI with an in-memory HA."""

import asyncio
import json
import sys

from tests.harness import Harness
from tests.room_controls import EXPECTED_CALLS, room_policy, room_states


async def main():
    policy = room_policy()
    states = room_states()
    async with Harness(states=states, policy=policy) as harness:
        client = await harness.client(view=None)
        assert client.accepted
        # Acknowledge first. Publish a separate, correlated observation on demand.
        harness.ha.apply_service_calls = False
        context = expected = None
        for line in sys.stdin:
            batch = json.loads(line)
            for frame in batch:
                if frame == "deliver":
                    call = harness.ha.service_calls[-1]
                    assert (call["domain"], call["service"], call["target"]["entity_id"]) == expected
                    if call["domain"] != "scene":
                        assert context
                        state = {"turn_on": "on", "turn_off": "off"}[call["service"]]
                        harness.ha.set_state(call["target"]["entity_id"], state, context)
                    context = None
                elif frame == "expire":
                    await harness.clock.advance(3.1)
                else:
                    if frame["type"] == "command":
                        expected = EXPECTED_CALLS.get((frame["actionId"], frame["args"].get("on")))
                        context = harness.ha.new_context()
                        harness.ha.ack_context = context
                    await client.send(frame)
                await harness.clock.advance(0)
            print(json.dumps({"frames": client.drain(), "calls": len(harness.ha.service_calls)}), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
