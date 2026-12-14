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
