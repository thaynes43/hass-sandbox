"""A door's Stop that reaches the gateway together with a change of view. Synthetic HA only."""

from __future__ import annotations

import json
from typing import Any

import pytest

from tests.fakes import PanelClient, settle
from tests.harness import async_test, of_type
from tests.test_entry_commands import DOOR
from tests.test_garage_reverse import CLOSE, seen, services
from tests.test_garage_stop import STOP, command, harness
from tests.test_room_device_policy import ROOM, results


async def at_once(client: PanelClient, *messages: dict[str, Any]) -> None:
    """As after a stall of the link: all of them are there before the gateway looks at the first one."""
    for message in messages:
        await client.send_text(json.dumps(message))
    await settle()


def view(name: str) -> dict[str, Any]:
    return {"type": "view", "viewId": name, "requestId": "next"}


@pytest.mark.parametrize("place", [ROOM, "home"])
@async_test
async def test_a_doors_stop_goes_out_though_its_view_goes_in_the_same_moment(place: str) -> None:
    async with harness("closing", 60) as h:
        client, epoch = await seen(h)
        await at_once(client, command(epoch, "stop", STOP), view(place))
        await h.clock.advance(0)
        assert services(h) == ["stop_cover"]
        said = client.drain()
        assert results(said)[0] == ("stop", "accepted")
        # The view is not held up by it.
        assert [message["viewId"] for message in of_type(said, "snapshot")] == [place]


@async_test
async def test_a_stop_given_after_the_change_of_view_is_refused_as_before() -> None:
    async with harness("closing", 60) as h:
        client, epoch = await seen(h)
        await at_once(client, view("home"), command(epoch, "stop", STOP))
        assert (results(client.drain()), services(h)) == ([("stop", "rejected")], [])


@async_test
async def test_only_a_stop_outlives_its_view() -> None:
    async with harness("open") as h:
        client, epoch = await seen(h)
        await at_once(client, command(epoch, "close", CLOSE), view("home"))
        assert (results(client.drain()), services(h)) == ([("close", "rejected")], [])


@pytest.mark.parametrize("gone", ["house", "still"])
@async_test
async def test_every_other_check_of_that_stop_stays(gone: str) -> None:
    async with harness("closing", 60) as h:
        client, epoch = await seen(h)
        for message in (command(epoch, "stop", STOP), view("home")):
            await client.send_text(json.dumps(message))
        if gone == "house":
            h.ha.go_down()
        else:
            h.gateway.upstream.states[DOOR] = "closed"
        await settle()
        assert services(h) == []
