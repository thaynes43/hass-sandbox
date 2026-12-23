"""Room sensor history: exact sensors, the caller's own open room, bounded answers. Synthetic HA only."""

from __future__ import annotations

from typing import Any

import pytest
from httpx2 import ASGITransport, AsyncClient, Response

from panel_gateway.lan_controls import compile_lan_controls
from panel_gateway.room_history import KEEP, PATH, mount_room_history, summarize
from panel_gateway.room_power import item_key
from tests.harness import ORIGIN, async_test, of_type
from tests.test_lan_controls import FIRST, READER, LanHarness, approval, identities
from tests.test_room_device_policy import LAMP, OTHER, ROOM, binding

POWER = "sensor.fixture_heater_power"
AWAY = "sensor.fixture_other_room"
KEY, AWAY_KEY = item_key(ROOM, POWER), item_key(OTHER, AWAY)
NOW = 1_900_000_000 // 300 * 300 + 17
START = NOW // 300 * 300 - 3 * 3600


def row(place: int, mean: Any, start: int = START) -> dict[str, Any]:
    return {"start": (start + place * 300) * 1000, "end": 0, "mean": mean}


class Rooms(LanHarness):
    def __init__(self) -> None:
        data = binding()
        for view, entity in ((ROOM, POWER), (OTHER, AWAY), ("home", POWER)):
            data["views"][view].append({
                "id": item_key(view, entity), "entity": entity, "label": "Fixture power",
                "group": "sensors" if view != "home" else "climate", "attributes": ["unit_of_measurement"],
            })
        super().__init__(compile_lan_controls(data, identities(), approval()))
        self.ha.states.update({POWER: "41.5", AWAY: "3"})
        self.ha.statistics = {POWER: [row(0, 40), row(35, 42.128)]}
        mount_room_history(self.app, self.gateway, now=lambda: NOW)

    async def open(self, address: str = FIRST, view: str = ROOM) -> int:
        client = await self.display(address, view=view)
        epoch: int = of_type(client.drain(), "snapshot")[-1]["epoch"]
        return epoch

    async def ask(
        self, epoch: object, key: str = KEY, hours: str = "3", *, address: str = FIRST, method: str = "GET",
        query: str = "", **changed: str | None,
    ) -> Response:
        headers: dict[str, Any] = {
            "sec-fetch-site": "same-origin", "x-panel-epoch": str(epoch), "x-forwarded-for": address,
        } | {name.replace("_", "-"): value for name, value in changed.items()}
        async with AsyncClient(transport=ASGITransport(app=self.app), base_url=ORIGIN) as client:
            reply = await client.request(
                method, PATH.format(key=key, hours=hours) + query, headers=[(k, v) for k, v in headers.items() if v is not None],
            )
        assert reply.headers["cache-control"] == "no-store"
        assert reply.status_code == 200 or reply.content == b""
        return reply


def test_each_point_is_a_mean_and_a_gap_stays_a_gap() -> None:
    rows: list[Any] = [row(0, 1), row(1, 2), row(4, 0), row(-1, 9), row(400, 9), row(5, None), row(6, True), row(7, float("nan")), {}, 3]
    answer = summarize(rows, START, 36, 1)
    assert answer["values"][:8] == [1, 2, None, None, 0, None, None, None]
    assert len(answer["values"]) == 36 and answer["step"] == 300
    assert summarize(rows, START, 72, 4)["values"][:3] == [1.5, 0, None]
    assert summarize(None, START, 36, 1)["values"] == [None] * 36


@pytest.mark.parametrize("address", [FIRST, READER])
@async_test
async def test_any_admitted_display_reads_a_sensor_of_the_room_it_shows(address: str) -> None:
    async with Rooms() as h:
        epoch = await h.open(address)
        reply = await h.ask(epoch, address=address)
        assert reply.status_code == 200
        body = reply.json()
        assert (body["start"], body["step"], len(body["values"])) == (START, 300, 36)
        assert (body["values"][0], body["values"][1], body["values"][-1]) == (40, None, 42.13)
        assert POWER not in reply.text
        (read,) = h.ha.statistics_reads
        assert {k: v for k, v in read.items() if k not in ("id", "start_time")} == {
            "type": "recorder/statistics_during_period", "statistic_ids": [POWER], "period": "5minute", "types": ["mean"],
        }
        assert not h.ha.service_calls
        assert len((await h.ask(epoch, hours="24", address=address)).json()["values"]) == 72


@async_test
async def test_answers_are_kept_for_two_minutes_and_reads_are_limited() -> None:
    async with Rooms() as h:
        epoch = await h.open()
        for _ in range(40):
            assert (await h.ask(epoch)).status_code == 200
        assert len(h.ha.statistics_reads) == 1
        await h.clock.advance(KEEP + 1)
        epoch = await h.open()
        assert (await h.ask(epoch)).status_code == 200
        assert len(h.ha.statistics_reads) == 2
        h.ha.statistics = None  # a failed read is not kept, so only the limit stops a retry
        statuses = [(await h.ask(epoch, hours="24")).status_code for _ in range(40)]
        assert set(statuses) == {503, 429} and statuses.count(503) <= 24


@async_test
async def test_everything_but_the_open_rooms_own_sensor_is_refused_without_a_read() -> None:
    async with Rooms() as h:
        epoch = await h.open()
        for key in (AWAY_KEY, item_key("home", POWER), item_key(ROOM, LAMP), POWER, "x"):
            assert (await h.ask(epoch, key)).status_code == 403
        assert (await h.ask(epoch, hours="48")).status_code == 404
        assert (await h.ask(epoch + 1)).status_code == 403
        assert (await h.ask(None, x_panel_epoch=None)).status_code == 403
        assert (await h.ask(epoch, address="192.168.1.250")).status_code == 403
        assert (await h.ask(epoch, address=READER)).status_code == 403
        assert (await h.ask(epoch, sec_fetch_site="cross-site")).status_code == 403
        assert (await h.ask(epoch, origin="https://elsewhere.invalid")).status_code == 403
        assert (await h.ask(epoch, query="?hours=999")).status_code == 400
        assert (await h.ask(epoch, method="POST")).status_code == 405
        home = await h.open(view="home")
        assert (await h.ask(home)).status_code == 403
        h.ha.set_state(POWER, "unavailable")
        await h.clock.advance(0)
        assert not h.ha.statistics_reads
