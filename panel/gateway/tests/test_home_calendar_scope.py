"""Room bindings must not expand the family calendar into a week."""

from tests.harness import async_test
from tests.test_calendar_feed import CAL, SAMPLE, CalHarness, FakeFetcher, binding, body


@async_test
async def test_room_only_alias_does_not_trigger_calendar_fetch() -> None:
    data = binding()
    data["views"]["rooms/shed"][0].update({"entity": CAL, "group": "sensors"})
    fetcher = FakeFetcher(body(SAMPLE))
    async with CalHarness(fetcher, data=data) as harness:
        client = await harness.client(view="rooms/shed")
        await harness.tick(client, 30)
        assert fetcher.calls == []


@async_test
async def test_aliases_expand_once_and_finish_a_busy_day() -> None:
    data = binding()
    home = data["views"]["home"]
    home.append({**home[1], "id": "alias"})
    events = [{"summary": f"Event {n}", "start": {"date": "2026-12-15"},
               "end": {"date": "2026-12-16"}} for n in range(20)]
    fetcher = FakeFetcher(body(events))
    async with CalHarness(fetcher, data=data) as harness:
        client = await harness.client()
        await harness.tick(client, 3)
        model = harness.gateway.project("home")
        assert len(fetcher.calls) == 1
        messages = [entry["attributes"]["message"] for entry in model.values() if entry["group"] == "calendar"]
        assert sorted(messages) == sorted(event["summary"] for event in events)
