"""Room sensor history: exact sensors, the caller's own open room, bounded answers. Synthetic HA only."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from httpx2 import ASGITransport, AsyncClient, Response

from panel_gateway.board_shown import SHOWN
from panel_gateway.connected import BOARD_PUBLISHER
from panel_gateway.history_view import LOOKS
from panel_gateway.lan_controls import compile_lan_controls
from panel_gateway.room_history import (
    KEEP,
    PATH,
    mount_room_history,
    summarize,
    telling,
)
from panel_gateway.room_power import item_key
from panel_gateway.state_history import (
    DAY,
    LATEST,
    MOST,
    HttpStateReader,
    averaged,
    changes,
    held,
    timeline,
)
from panel_gateway.upstream import UpstreamError
from tests.fakes import SYNTHETIC_HA_TOKEN
from tests.harness import ORIGIN, async_test, of_type
from tests.test_lan_controls import FIRST, READER, LanHarness, approval, identities
from tests.test_room_device_policy import OTHER, ROOM, binding

LOOK = {fill: look for look, (fill, _) in LOOKS.items()}
POWER = "sensor.fixture_heater_power"
WASHER = "sensor.fixture_washer"
HEAT = "climate.fixture_heat"
SCENE = "scene.fixture_evening"
PRIVATE = ("lock.fixture_side", "cover.fixture_garage_left", "binary_sensor.fixture_hall")
AWAY = "sensor.fixture_other_room"
KEY, AWAY_KEY = item_key(ROOM, POWER), item_key(OTHER, AWAY)
NOW = 1_900_000_000 // 300 * 300 + 17
START = NOW // 300 * 300 - 3 * 3600


def row(place: int, mean: Any, start: int = START) -> dict[str, Any]:
    return {"start": (start + place * 300) * 1000, "end": 0, "mean": mean}


def state(at: float, value: str, **attributes: Any) -> dict[str, Any]:
    """HA's row: ``at`` seconds after the day began."""
    stamp = datetime.fromtimestamp(NOW - DAY + at, UTC).isoformat()
    return {"state": value, "last_changed": stamp} | ({"last_updated": stamp, "attributes": attributes} if attributes else {})


class Reader:
    """HA's state history: rows per entity, and what was asked."""

    def __init__(self) -> None:
        self.rows: dict[str, list[dict[str, Any]] | None] = {}
        self.asked: list[tuple[str, int, bool]] = []

    async def read(self, entity: str, start: int, attributes: bool) -> bytes:
        self.asked.append((entity, start, attributes))
        rows = self.rows.get(entity, [])
        if rows is None:
            raise UpstreamError("history_failed")
        return json.dumps([rows] if rows else []).encode()


class Rooms(LanHarness):
    def __init__(self, heat: list[str] | None = None, home: dict[str, str] | None = None) -> None:
        data = binding()
        for entity, group in ((WASHER, "sensors"), (HEAT, "climate"), (SCENE, "scenes"), *zip(PRIVATE, ("doors", "covers", "sensors"), strict=True)):
            data["views"][ROOM].append({
                "id": item_key(ROOM, entity), "entity": entity, "label": "Fixture", "group": group,
                "attributes": heat or [] if entity == HEAT else [],
            })
        for view, entity in ((ROOM, POWER), (OTHER, AWAY), ("home", POWER)):
            data["views"][view].append({
                "id": item_key(view, entity), "entity": entity, "label": "Fixture power",
                "group": "sensors" if view != "home" else "climate", "attributes": ["unit_of_measurement"],
            })
        data["views"]["home"].append({"id": item_key("home", BOARD_PUBLISHER), "entity": BOARD_PUBLISHER, "label": "Board", "group": "board", "attributes": []})
        data["views"]["home"].append({"id": item_key("home", WASHER), "entity": WASHER, "label": "Fixture", "group": "health", "attributes": []})
        for entity, group in (home or {}).items():
            data["views"]["home"].append({"id": item_key("home", entity), "entity": entity, "label": "Fixture", "group": group, "attributes": []})
        super().__init__(compile_lan_controls(data, identities(), approval()))
        self.ha.states.update({POWER: "41.5", AWAY: "3", WASHER: "running", HEAT: "heat", BOARD_PUBLISHER: "ok", SCENE: "2030-01-01T00:00:00+00:00"})
        self.ha.states.update(zip(PRIVATE, ("locked", "closed", "off"), strict=True))
        self.ha.attributes[POWER] = {"unit_of_measurement": "W"}
        self.ha.last_changed |= {POWER: NOW - 60.5, WASHER: NOW - 600, HEAT: NOW - 5000}
        self.reader = Reader()
        self.ha.statistics = {POWER: [row(0, 40), row(35, 42.128)]}
        mount_room_history(self.app, self.gateway, self.reader, now=lambda: NOW)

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
    day = summarize(rows, START, 36, 1)
    assert day.values[:8] == [1, 2, None, None, 0, None, None, None]
    assert (day.start, day.step, len(day.values)) == (START, 300, 36)
    assert summarize(rows, START, 72, 4).values[:3] == [1.5, 0, None]
    assert summarize(None, START, 36, 1).values == [None] * 36


@pytest.mark.parametrize("address", [FIRST, READER])
@async_test
async def test_any_admitted_display_reads_a_sensor_of_the_room_it_shows(address: str) -> None:
    async with Rooms() as h:
        epoch = await h.open(address)
        reply = await h.ask(epoch, address=address)
        assert reply.status_code == 200
        # Two readings alone are two dots, drawn from zero up. The tile says the rest.
        assert reply.json() == {"note": "", "line": ["", "M0,10.6L0,10.6M300,6L300,6"]}
        assert POWER not in reply.text
        (read,) = h.ha.statistics_reads
        assert {k: v for k, v in read.items() if k not in ("id", "start_time")} == {
            "type": "recorder/statistics_during_period", "statistic_ids": [POWER], "period": "5minute", "types": ["mean"],
        }
        assert not h.ha.service_calls
        body = (await h.ask(epoch, hours="24", address=address)).json()
        assert (body["note"], len(body["points"])) == ("Low 40 W · High 42.1 W · Changed 1 minute ago", 72)


@async_test
async def test_readings_are_kept_for_a_while_and_reads_are_limited() -> None:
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
        for key in (AWAY_KEY, item_key("home", POWER), item_key(ROOM, SCENE), POWER, "x"):
            assert (await h.ask(epoch, key)).status_code == 403
        assert (await h.ask(epoch, hours="48")).status_code == 404
        assert (await h.ask(epoch, item_key(ROOM, WASHER))).status_code == 404  # three hours are for numbers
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
        assert not h.reader.asked


@pytest.mark.parametrize("address", [FIRST, READER])
@async_test
async def test_a_device_answers_with_the_words_of_its_tile_and_when_each_began(address: str) -> None:
    async with Rooms() as h:
        h.reader.rows[WASHER] = [state(-900, "power_off"), state(100, "running"), state(100, "unavailable"), state(400.25, "end")]
        epoch = await h.open(address)
        reply = await h.ask(epoch, item_key(ROOM, WASHER), "24", address=address)
        body = reply.json()
        # The recorder had not written the newest change yet. HA's own live state adds it.
        assert [[LOOK[fill], word] for fill, word, _ in body["rows"]] == [["s0", "Running"], ["idle", "End"], ["na", "Unavailable"]]
        assert body["note"] == "Running 1 time, 10 min in all · Changed 10 minutes ago" and body["rows"][0][2].endswith(" · now")
        assert [[left, width, LOOK[fill], word] for left, width, fill, word, _ in body["bars"]] == [
            [0.463, 98.842, "idle", "End"], [0.116, 0.347, "na", ""], [99.306, 0.694, "s0", ""],
        ]
        assert h.reader.asked == [(WASHER, NOW - DAY, False)] and WASHER not in reply.text
        assert not h.ha.statistics_reads and not h.ha.service_calls


@async_test
async def test_home_answers_for_its_cards_of_devices_and_for_no_other() -> None:
    async with Rooms() as h:
        epoch = await h.open(view="home")
        assert len((await h.ask(epoch, item_key("home", POWER), "24")).json()["points"]) == 72
        assert (await h.ask(epoch, item_key("home", WASHER), "24")).status_code == 403
        assert not h.reader.asked


@async_test
async def test_a_bar_has_words_where_its_sheet_has_room_for_them() -> None:
    lock = PRIVATE[0]
    async with Rooms(home={lock: "locks"}) as h:
        # A sixth of the day is enough for "Locked" in the lock's own sheet, not where locks stand side by side.
        h.reader.rows[lock] = [state(-900, "unlocked"), state(DAY * 5 // 6, "locked")]
        for view, words in ((ROOM, ["Locked", "Unlocked"]), ("home", ["", "Unlocked"])):
            body = (await h.ask(await h.open(view=view), item_key(view, lock), "24")).json()
            assert sorted(word for _, _, _, word, _ in body["bars"]) == [word for word in words if view == ROOM or word]


@async_test
async def test_a_kept_timeline_ends_when_the_device_changes() -> None:
    async with Rooms() as h:
        h.reader.rows[WASHER] = [state(0, "running")]
        epoch, key = await h.open(), item_key(ROOM, WASHER)
        for _ in range(3):
            assert (await h.ask(epoch, key, "24")).status_code == 200
        assert len(h.reader.asked) == 1
        h.ha.connections[-1].push({"id": h.gateway.upstream._sub_id, "type": "event", "event": {"c": {WASHER: {"+": {"s": "end", "lc": NOW - 1}}}}})
        await h.clock.advance(0)
        body = (await h.ask(epoch, key, "24")).json()
        assert body["rows"][0][1] == "End" and body["note"].endswith("Changed just now") and len(h.reader.asked) == 2
        h.reader.rows[WASHER] = None
        await h.clock.advance(KEEP + 1)
        assert (await h.ask(await h.open(), key, "24")).status_code == 503


@async_test
async def test_a_sensor_without_statistics_is_averaged_from_its_states() -> None:
    async with Rooms() as h:
        h.ha.statistics = {}
        h.reader.rows[POWER] = [state(DAY - 4 * 3600, "10"), state(DAY - 3 * 3600 + 133, "20"), state(DAY - 3 * 3600 + 733, "unknown")]
        body = (await h.ask(await h.open())).json()
        assert body["line"][1] == "M0,28.5Q8.6,6 12.9,6L17.1,6" and h.reader.asked == [(POWER, START, False)]


@async_test
async def test_a_thermostat_draws_its_temperature_its_targets_and_what_it_did() -> None:
    async with Rooms() as h:
        h.reader.rows[HEAT] = [
            state(-60, "heat", current_temperature=68, temperature=70, hvac_action="heating", secret="x"),
            state(600, "heat", current_temperature=70, temperature=70, hvac_action="idle"),
            state(1500, "heat", current_temperature=70, temperature=64, hvac_action="<b>"),
            state(2400, "unavailable", restored=True),
        ]
        h.ha.states[HEAT] = "unavailable"
        body = (await h.ask(await h.open(), item_key(ROOM, HEAT), "24")).json()
        assert body["note"] == "Low 69° · High 70° · Changed 1 hour ago" and len(body["line"]) == 3 and body["line"][2].count("M") == 1
        assert [row[1] for row in body["rows"]] == ["Unavailable", "Heat", "Idle"]
        assert [text.split(" · ", 1)[1] for _, text in body["points"][:5]] == [
            "69° · Heating", "69° · Idle", "70° · Idle", "70° · Heat", "No reading · Unavailable",
        ]
        assert h.reader.asked == [(HEAT, NOW - DAY, True)]


@async_test
async def test_what_a_thermostat_does_now_is_known_before_its_state_changes() -> None:
    async with Rooms(heat=["hvac_action"]) as h:
        h.reader.rows[HEAT] = [state(-60, "heat", hvac_action="idle")]
        h.ha.attributes[HEAT] = {"hvac_action": "idle"}
        epoch, key = await h.open(), item_key(ROOM, HEAT)
        assert (await h.ask(epoch, key, "24")).json()["rows"] == []
        h.ha.connections[-1].push({"id": h.gateway.upstream._sub_id, "type": "event", "event": {"c": {HEAT: {"+": {"a": {"hvac_action": "heating"}}}}}})
        await h.clock.advance(0)
        (row,) = (await h.ask(epoch, key, "24")).json()["rows"]
        assert row[:2] == ["var(--warm)", "Heating"] and row[2].endswith(" · now") and len(h.reader.asked) == 2


@async_test
async def test_the_board_tells_what_its_flaps_showed() -> None:
    text = "\n".join(["HI".ljust(22), *[" " * 22] * 5])
    async with Rooms() as h:
        h.reader.rows[SHOWN] = [state(-50, text), state(100, text.replace("HI", "HO")), state(200, "unavailable")]
        h.ha.states[SHOWN] = text
        h.ha.last_changed[SHOWN] = NOW - 60
        body = (await h.ask(await h.open(view="home"), item_key("home", BOARD_PUBLISHER), "24")).json()
        assert [row[1][:12].rstrip() for row in body["rows"]] == ["HI", "Not reported", "HO"]
        assert body["note"] == "3 messages · Changed 1 minute ago" and "bars" not in body and h.reader.asked == [(SHOWN, NOW - DAY, False)]


def _feature(kind: str, entity: str, group: str, label: str = "Fixture") -> Any:
    return SimpleNamespace(kind=kind, entity=f"{kind}.fixture_{entity}", group=group, label=label)


@pytest.mark.parametrize(("expected", "feature", "attributes"), [
    (True, _feature("lock", "side", "locks"), {}),
    (True, _feature("lock", "side", "controls"), {}),
    (True, _feature("sensor", "status", "locks"), {}),
    (True, _feature("cover", "bay", "garage"), {}),
    (True, _feature("cover", "bay", "covers"), {"device_class": "garage"}),
    (True, _feature("cover", "garage_left", "covers"), {}),
    (True, _feature("cover", "frontdoor", "covers"), {}),
    (True, _feature("cover", "5", "covers"), {}),
    (True, _feature("cover", "shades", "covers"), {"device_class": "gate"}),
    (False, _feature("cover", "5", "covers", "Shade 5"), {}),
    (False, _feature("cover", "study_shades", "covers"), {}),
    (False, _feature("cover", "study", "covers"), {"device_class": "shade"}),
    *((True, _feature("binary_sensor", "x", "sensors"), {"device_class": name})
      for name in ("door", "garage_door", "window", "opening", "lock", "motion", "occupancy", "presence", "sound", None)),
    (False, _feature("binary_sensor", "x", "sensors"), {"device_class": "moisture"}),
    (True, _feature("person", "x", "sensors"), {}),
    (True, _feature("input_select", "x", "sensors"), {}),
    (True, _feature("sensor", "hall_occupancy", "sensors"), {}),
    (True, _feature("sensor", "hall_target", "sensors"), {"device_class": "distance", "unit_of_measurement": "m"}),
    (False, _feature("sensor", "outdoor_block_clock", "sensors"), {}),
    (False, _feature("sensor", "garage_temperature", "sensors"), {"unit_of_measurement": "°F"}),
    *((False, _feature(kind, "x", "sensors"), {}) for kind in ("light", "climate", "weather", "media_player", "switch", "fan")),
])
def test_doors_and_people_are_told_apart_from_the_rest(expected: bool, feature: Any, attributes: dict[str, Any]) -> None:
    assert telling(feature, attributes) is expected


@async_test
async def test_a_viewer_never_learns_when_a_door_was_locked_or_somebody_was_home() -> None:
    # Its rows say nothing of a past there, and asking for it all the same is refused.
    async with Rooms() as h:
        for entity in PRIVATE:
            h.reader.rows[entity] = [state(0, "off"), state(100, "on")]
        wall, viewer = await h.open(), await h.open(READER)
        for entity in PRIVATE:
            key = item_key(ROOM, entity)
            assert (await h.ask(wall, key, "24")).status_code == 200, entity
            # Not from what the wall display's own question left behind either.
            refused = await h.ask(viewer, key, "24", address=READER)
            assert (refused.status_code, refused.content) == (404, b""), entity
        assert len(h.reader.asked) == len(PRIVATE)
        assert (await h.ask(viewer, item_key(ROOM, WASHER), "24", address=READER)).status_code == 200


def test_only_well_formed_rows_count_and_they_come_back_in_order() -> None:
    rows = [state(50, "b"), state(-20, "a"), {"state": 3, "last_changed": "2030"}, {"state": "c", "last_changed": "soon"}, 7, {}]
    assert changes(json.dumps([rows]).encode(), NOW - DAY) == [(0, "a", {}), (50, "b", {})]
    assert changes(b"[]", 0) == []
    for bad in (b"{", b"{}", b"[1]", b"[[],[]]"):
        with pytest.raises(UpstreamError):
            changes(bad, 0)


def test_a_timeline_starts_at_once_and_joins_equal_words() -> None:
    assert timeline([]) == [(0, None)]
    assert timeline([(30, "on"), (30, "off"), (40, "off"), (50, "on")]) == [(0, None), (30, "off"), (50, "on")]


def test_a_busy_day_is_drawn_coarser_but_keeps_its_shares_and_its_newest_changes() -> None:
    def share(runs: list[tuple[float, str | None]], word: str) -> float:
        return sum(end - at for (at, said), (end, _) in zip(runs, [*runs[1:], (80_000.0, None)], strict=True) if said == word)

    # On for 5 of every 20 seconds, all day: it must not look calm.
    busy: list[tuple[float, str | None]] = [
        run for place in range(4000) for run in ((place * 20.0, "on"), (place * 20.0 + 5, "off"))
    ]
    runs = timeline(busy)
    assert 200 < len(runs) <= MOST and runs[-LATEST:] == busy[-LATEST:]
    assert abs(share(runs, "on") - 20_000) < 60 and abs(share(runs, "off") - 60_000) < 60
    endless = timeline([(place * 2.0, str(place)) for place in range(40_000)])
    assert len(endless) == MOST and endless[0] == (0, None) and endless[-1] == (79_998, "39999")


def test_a_mean_counts_how_long_each_reading_stood_and_a_target_is_the_one_that_stands() -> None:
    readings = [(0.0, 10.0), (30.0, 40.0), (150.0, None), (190.0, 5.0)]
    assert averaged(readings, 4, 60, 200) == [25, 40, 40, 5]
    assert averaged([], 2, 60, 120) == [None, None]
    assert held(readings, 5, 60, 200) == [40, 40, None, 5, None]


async def _asked(entity: str, attributes: bool, reply: bytes) -> tuple[bytes, str]:
    seen: list[bytes] = []

    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        seen.append(await reader.readuntil(b"\r\n\r\n"))
        writer.write(reply)
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    try:
        url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}/api/websocket"
        return await HttpStateReader(url, lambda: SYNTHETIC_HA_TOKEN).read(entity, 1_900_000_000, attributes), seen[0].decode()
    finally:
        server.close()
        await server.wait_closed()


@async_test
async def test_the_history_is_one_bounded_read_that_names_the_entity_and_the_day() -> None:
    good = b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 2\r\n\r\n[]"
    body, request = await _asked(WASHER, False, good)
    assert body == b"[]" and request.startswith(
        f"GET /api/history/period/2030-03-17T17:46:40Z?filter_entity_id={WASHER}&minimal_response=1&no_attributes=1 HTTP/1.1\r\n"
    )
    assert f"?filter_entity_id={HEAT}&significant_changes_only=0 HTTP" in (await _asked(HEAT, True, good))[1]
    large = b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 1048577\r\n\r\n"
    for bad, reason in ((b"HTTP/1.1 401 Unauthorized\r\n\r\n", "status"), (large, "size")):
        with pytest.raises(UpstreamError) as failed:
            await _asked(WASHER, False, bad)
        assert failed.value.__cause__ and failed.value.__cause__.args == (reason,)
    with pytest.raises(UpstreamError) as failed:
        await HttpStateReader("ws://127.0.0.1:9/api/websocket", lambda: "x").read("sensor.a&end_time=1", 0, False)
    assert failed.value.__cause__ is None  # nothing was sent


@async_test
async def test_the_rows_say_whose_past_this_display_may_ask_for_and_which_reading_is_power() -> None:
    async with Rooms() as h:
        marked = {}
        for address in (FIRST, READER):
            client = await h.display(address, view=ROOM)
            model = of_type(client.drain(), "snapshot")[-1]["model"]
            assert all(row.get("past", True) is row.get("power", True) is True for row in model.values())
            marked[address] = {key for key, row in model.items() if "past" in row}
            # What the row says is what the route does.
            epoch = await h.open(address)
            for key in model:
                h.reader.rows = {entity: [state(0, "on")] for entity in (*PRIVATE, WASHER, HEAT)}
                assert ((await h.ask(epoch, key, "24", address=address)).status_code == 200) is (key in marked[address]), key
            assert {key for key, row in model.items() if "power" in row} == {KEY}
        assert marked[FIRST] - marked[READER] == {item_key(ROOM, entity) for entity in PRIVATE}
        assert item_key(ROOM, SCENE) not in marked[FIRST] and {KEY, item_key(ROOM, WASHER), item_key(ROOM, HEAT)} <= marked[READER]
        # A change of the device sends its row again, marked like before.
        client.drain()
        h.ha.set_state(WASHER, "end")
        h.ha.set_state(PRIVATE[0], "unlocked")
        (diff,) = of_type(await h.tick(client, 1), "diff")
        assert [(row["state"], "past" in row) for _, row in sorted(diff["changes"].items(), key=lambda item: item[1]["state"])] == [("end", True), ("unlocked", False)]


@async_test
async def test_home_marks_only_the_devices_whose_sheet_has_a_button_for_it() -> None:
    items = {
        "lock.fixture_front": "locks", "input_select.fixture_front_pending": "locks", "cover.fixture_garage": "garage",
        "media_player.fixture": "music", "climate.fixture_hall": "climate", "sensor.fixture_heater": "climate",
    }
    async with Rooms(home=items) as h:
        for entity in items:
            h.ha.states[entity] = "on"
        for address, expected in ((FIRST, {"lock", "cover", "media_player"}), (READER, {"media_player"})):
            client = await h.display(address, view="home")
            model = of_type(client.drain(), "snapshot")[-1]["model"]
            assert {model[key]["kind"] for entity in items if "past" in model[key := item_key("home", entity)]} == expected
            assert not any("power" in row for row in model.values())
