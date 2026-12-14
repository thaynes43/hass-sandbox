"""One test peer. Real gateway over stdio and in-process ASGI with an in-memory HA."""

import asyncio
import json
import sys

from tests.access_controls import access_policy, access_states
from tests.harness import Harness
from tests.room_controls import EXPECTED_CALLS, room_policy, room_states
from tests.shade_controls import shade_policy, shade_states
from tests.transport_controls import transport_policy, transport_states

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
    "media_play": "playing", "media_pause": "paused",
}


async def main():
    suite = sys.argv[1]
    make_policy, make_states = {
        "room": (room_policy, room_states),
        "access": (access_policy, access_states),
        "shades": (shade_policy, shade_states),
        "transport": (transport_policy, transport_states),
    }[suite]
    policy, states = make_policy(), make_states()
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
                    elif suite == "shades":
                        assert context
                        harness.ha.set_state(call["target"]["entity_id"], "2031-01-01T00:01:00+00:00", context)
                    context = None
                elif frame == "other_speaker":
                    assert expected and expected[2] == "media_player.synthetic_den"
                    harness.ha.set_state("media_player.synthetic_kitchen", "paused", context)
                elif frame == "unrelated_resume":
                    call = harness.ha.service_calls[-1]
                    assert (call["domain"], call["service"], call["target"]["entity_id"]) == (
                        "media_player", "media_play", "media_player.synthetic_den"
                    )
                    harness.ha.set_state("media_player.synthetic_den", "playing", "other-actor")
                elif frame == "shade_moving":
                    harness.ha.set_state("cover.synthetic_one", "opening")
                    harness.ha.set_state("cover.synthetic_kitchen", "opening")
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
                        if suite == "shades":
                            key, operation = action.split(".")
                            if key in {"one", "two"}:
                                assert operation == "set" and set(args) == {"open"}
                                service = "open_cover" if args["open"] else "close_cover"
                                expected = ("cover", service, f"cover.synthetic_{key}")
                            else:
                                assert key in {"kitchen", "dining"} and operation in {"tilt", "open", "close"}
                                assert args == {}
                                expected = ("scene", "turn_on", f"scene.synthetic_{key}_{operation}")
                        elif suite == "transport":
                            player = {
                                "kitchen.playback": "media_player.synthetic_kitchen",
                                "den.playback": "media_player.synthetic_den",
                            }[action]
                            service = "media_play" if args["playing"] else "media_pause"
                            expected = ("media_player", service, player)
                        elif suite == "access":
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
