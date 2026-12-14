"""One test peer. Real gateway over stdio and in-process ASGI with an in-memory HA."""

import asyncio
import json
import sys

from tests.access_controls import access_policy, access_states
from tests.harness import Harness
from tests.room_controls import EXPECTED_CALLS, room_policy, room_states

# Independent of the policy under test. Refuse to simulate an unexpected target.
ACCESS_CALLS = {
    ("lock.set", True): ("lock", "lock", "lock.synthetic_entry"),
    ("lock.set", False): ("lock", "unlock", "lock.synthetic_entry"),
    ("garage.set", True): ("cover", "open_cover", "cover.synthetic_garage"),
    ("garage.set", False): ("cover", "close_cover", "cover.synthetic_garage"),
}
OBSERVED = {
    "turn_on": "on", "turn_off": "off", "lock": "locked", "unlock": "unlocked",
    "open_cover": "open", "close_cover": "closed",
}


async def main():
    access = sys.argv[1] == "access"
    policy = access_policy() if access else room_policy()
    states = access_states() if access else room_states()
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
                        state = OBSERVED[call["service"]]
                        harness.ha.set_state(call["target"]["entity_id"], state, context)
                    context = None
                elif frame == "moving":
                    harness.ha.set_state("cover.synthetic_garage", "opening")
                elif frame == "jammed":
                    harness.ha.set_state("lock.synthetic_entry", "jammed")
                elif frame == "settled":
                    harness.ha.set_state("cover.synthetic_garage", "closed")
                    harness.ha.set_state("lock.synthetic_entry", "locked")
                elif frame == "offline":
                    harness.ha.go_down()
                elif frame == "recover":
                    harness.ha.up = True
                    await harness.clock.advance(3)
                elif frame == "expire":
                    await harness.clock.advance(3.1)
                else:
                    if frame["type"] == "command":
                        action, args = frame["actionId"], frame["args"]
                        if access:
                            field = {"lock.set": "locked", "garage.set": "open"}[action]
                            expected = ACCESS_CALLS[action, args[field]]
                        else:
                            expected = EXPECTED_CALLS.get((action, args.get("on")))
                        context = harness.ha.new_context()
                        harness.ha.ack_context = context
                    await client.send(frame)
                await harness.clock.advance(0)
            print(json.dumps({"frames": client.drain(), "calls": len(harness.ha.service_calls)}), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
