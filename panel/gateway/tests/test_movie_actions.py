"""The Movies sheet's commands against a publisher that behaves like MediaDashboardApp (OP1420).

Every title, name and time here is made up. Nothing is household data.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from panel_gateway import movie_actions as movies
from panel_gateway.movie_rows import movie_rows
from panel_gateway.photo_reference import photo_revision

NOW = datetime(2031, 1, 10, 12, 0, tzinfo=ZoneInfo("America/New_York")).timestamp()
TODAY = "2031-01-10"
Item = dict[str, Any]


def film(number: int, title: str, **fields: Any) -> Item:
    return {"id": f"tmdb-{number}", "title": title, "year": 2031, **fields}


class Publisher:
    """The app's side: its preferences, its capped lists and its one merged detail slot."""

    def __init__(self) -> None:
        self.categories: dict[str, list[Item]] = {
            "in_theaters": [film(1, "Harbor"), film(2, "Tide")],
            "plex_movies": [{**film(3, "Harbor"), "id": "plex-3"}],
            "plex_shows": [], "coming_soon": [film(4, "Lantern")],
        }
        self.extra: dict[str, Item] = {
            "tmdb-1": {"summary": "A port town waits.", "director": "A. Sample", "runtime_min": 118,
                       "certification": "PG", "revenue": 1200000},
            "tmdb-2": {"summary": "The water rises.", "certification": "R"},
            "plex-3": {"summary": "An older port."},
        }
        self.shows: dict[str, Item] = {
            "tmdb-1": {"entries": [
                {"cinema_name": "Example Cinema", "times": ["7:00pm", "9:30pm"], "day": "Today", "date": TODAY},
                {"cinema_name": "Example Cinema", "times": ["1:00pm"], "day": "Old", "date": "2031-01-09"},
            ]},
            "tmdb-2": {"entries": [], "note": "Not playing at Example Cinema this week"},
        }
        self.hidden: list[str] = []
        self.liked: list[str] = []
        self.cap = 20
        self.state = "ok"
        self.stamp = "2031-01-10T11:59:00"
        self.states: dict[str, str] = {}
        self.attributes: dict[str, dict[str, Any]] = {movies.STATUS: {}, movies.DETAIL: {}}
        self.publish()

    def publish(self) -> None:
        shown: dict[str, list[Item]] = {}
        away: dict[str, list[Item]] = {}
        for slug, items in self.categories.items():
            gone = [{**i, "hidden": True} for i in items if i["id"] in self.hidden][: self.cap]
            if gone:
                away[slug] = gone
            shown[slug] = [
                {**i, **({"liked": True} if i["id"] in self.liked else {})} for i in items if i["id"] not in self.hidden
            ][: self.cap]
        self.states[movies.STATUS] = self.state
        self.attributes[movies.STATUS] = {
            "categories": shown, "hidden_eligible": away, "showtimes_date": TODAY, "last_updated": self.stamp,
        }

    def run(self, command: str, payload: Item) -> None:
        item = payload.get("id", "")
        if command == "get_detail":
            found = next((i for items in self.categories.values() for i in items if i["id"] == item), None)
            if found is None:
                return
            playing = any(i["id"] == item for i in self.categories["in_theaters"])
            self.states[movies.DETAIL] = item
            # AppDaemon's set_state merges: nothing an earlier title left behind is removed.
            self.attributes[movies.DETAIL] = {
                **self.attributes[movies.DETAIL], **found, **self.extra.get(item, {}),
                "showtimes": self.shows.get(item, {"entries": []}) if playing else {"entries": []},
                "showtimes_date": TODAY,
            }
            return
        if command == "refresh":
            return
        chosen = self.liked if command in ("like", "unlike") else self.hidden
        if command in ("like", "dismiss"):
            chosen.append(item)
        elif item in chosen:
            chosen.remove(item)
        self.publish()


class Context:
    """A strict stand-in for the gateway's CardContext: scoped fields, declared service, one send."""

    def __init__(self, app: Publisher) -> None:
        self.app = app
        self.sent: list[tuple[str, Item]] = []
        self.live = True
        self.now = NOW
        self.entities = frozenset(movies.FIELDS)
        self.fail = ""
        self.mute = False
        self.lost = False

    def valid(self) -> bool:
        return self.live

    @property
    def states(self) -> Mapping[str, str]:
        return dict(self.app.states) if self.live else {}

    @property
    def attributes(self) -> Mapping[str, Mapping[str, Any]]:
        if not self.live:
            return {}
        return {
            entity: {k: v for k, v in self.app.attributes[entity].items() if k in fields}
            for entity, fields in movies.FIELDS.items()
        }

    async def call(
        self, domain: str, service: str, target: str | None, data: Item, *, response: bool = False,
    ) -> Item:
        assert (domain, service) in movies.SERVICES and target is None and response is False
        assert data.keys() == {"command", "payload"} and all(type(v) is str for v in data.values())
        if self.fail:
            raise ValueError(self.fail)
        payload = json.loads(data["payload"])
        self.sent.append((data["command"], payload))
        if self.lost:
            self.live = False
        elif not self.mute:
            asyncio.get_running_loop().call_later(0.002, self.app.run, data["command"], payload)
        return {"context": {"id": "x"}}


@pytest.fixture(autouse=True)
def fresh(monkeypatch: pytest.MonkeyPatch) -> None:
    movies._known.clear()
    movies._refreshed.clear()
    movies._asking.clear()
    monkeypatch.setattr(movies, "WAIT", 0.05)
    monkeypatch.setattr(movies, "POLL", 0.001)


@pytest.fixture
def ctx() -> Context:
    return Context(Publisher())


def ask(ctx: Context, **body: Any) -> Item:
    return asyncio.run(movies.handle(ctx, body))


def refused(ctx: Context, code: str, **body: Any) -> None:
    with pytest.raises(ValueError) as caught:
        ask(ctx, **body)
    assert str(caught.value) == code


def key(ctx: Context, title: str, category: str = "in_theaters", source: str = "titles") -> str:
    rows = [row for row in ask(ctx, op="read")[source] if (row["title"], row["category"]) == (title, category)]
    assert len(rows) == 1
    return str(rows[0]["key"])


def test_read_names_every_home_row_without_any_id(ctx: Context) -> None:
    ctx.app.hidden = ["tmdb-4"]
    ctx.app.liked = ["tmdb-2"]
    ctx.app.publish()
    seen = ask(ctx, op="read")
    home = movie_rows(ctx.app.attributes[movies.STATUS])
    names = ("category", "title", "year")
    assert [[t[n] for n in names] for t in seen["titles"]] == [[r[n] for n in names] for r in home]
    assert [t["title"] for t in seen["titles"] if t["liked"]] == ["Tide"]
    assert [(t["title"], t["category"]) for t in seen["hidden"]] == [("Lantern", "coming_soon")]
    assert not any({"art", "note"} & t.keys() for t in seen["titles"])
    assert seen["actions"] == ["detail", "like", "dismiss", "restore", "refresh"]
    assert seen["updated"] == int(NOW) - 60
    text = json.dumps(seen)
    assert "tmdb" not in text and "plex-3" not in text and "sensor." not in text
    assert len({t["key"] for t in seen["titles"]}) == 3 and ctx.sent == []


def test_a_hidden_title_comes_with_its_poster_and_its_line(ctx: Context) -> None:
    poster = "/local/media-dashboard/posters/tmdb-{}.jpg?t=42"
    ctx.app.categories["coming_soon"] = [
        film(4, "Lantern", poster=poster.format(4), subtitle="2031 · Added Jan 2"),
        film(5, "Bell", poster="https://elsewhere.test/5.jpg"), film(6, "Shown", poster=poster.format(6)),
    ]
    ctx.app.hidden = ["tmdb-4", "tmdb-5"]
    ctx.app.publish()
    fields = {movies.STATUS: ctx.app.attributes[movies.STATUS]}
    # The display is told exactly the revisions that can be read, and no path.
    assert movies.hidden_art(fields) == {photo_revision(poster.format(4)): poster.format(4)}
    seen = ask(ctx, op="read")
    assert [(t["title"], t["art"], t["note"]) for t in seen["hidden"]] == [
        ("Lantern", photo_revision(poster.format(4)), "2031 · Jan 2"), ("Bell", None, "2031"),
    ]
    assert "/local" not in json.dumps(seen) and "elsewhere" not in json.dumps(seen)
    ctx.app.hidden = []
    ctx.app.publish()
    assert movies.hidden_art({movies.STATUS: ctx.app.attributes[movies.STATUS]}) == {} == movies.hidden_art({})


def test_a_row_home_drops_or_an_odd_id_gets_no_key(ctx: Context) -> None:
    ctx.app.categories["in_theaters"] = [
        film(1, "Harbor"), film(9, "harbor "), film(5, "Private", private=True), film(6, "<b>Bold</b>"),
        {**film(7, "No number"), "id": "plex-"}, {**film(8, "Odd"), "id": "tmdb-8\n"}, {**film(8, "Int"), "id": 8},
    ]
    ctx.app.publish()
    assert [t["title"] for t in ask(ctx, op="read")["titles"] if t["category"] == "in_theaters"] == ["Harbor"]


@pytest.mark.parametrize("body", [
    {}, {"op": None}, {"op": ["read"]}, {"op": "read", "key": "0" * 24}, {"op": "unlike", "key": "0" * 24},
    {"op": "get_detail", "key": "0" * 24}, {"op": "detail"}, {"op": "detail", "key": "tmdb-1"},
    {"op": "detail", "key": "0" * 24 + "\n"}, {"op": "detail", "key": 1}, {"op": "detail", "key": "0" * 24, "id": "tmdb-1"},
    {"op": "like", "key": "0" * 24}, {"op": "like", "key": "0" * 24, "on": 1}, {"op": "like", "key": "0" * 24, "on": "true"},
    {"op": "refresh", "source": "showtimes"}, {"op": "dismiss", "key": None},
])
def test_any_other_shape_is_rejected_and_sends_nothing(ctx: Context, body: Item) -> None:
    refused(ctx, "rejected", **body)
    assert ctx.sent == []


@pytest.mark.parametrize("op", ["detail", "dismiss", "restore", "like"])
def test_a_key_that_is_not_listed_now_is_a_conflict(ctx: Context, op: str) -> None:
    more = {"on": True} if op == "like" else {}
    refused(ctx, "conflict", op=op, key="0" * 24, **more)
    # Listed, but not on the list this command works from.
    held = key(ctx, "Tide")
    if op == "restore":
        refused(ctx, "conflict", op=op, key=held)
    else:
        ctx.app.hidden = ["tmdb-2"]
        ctx.app.publish()
        refused(ctx, "conflict", op=op, key=held, **more)
    assert ctx.sent == []


def test_nothing_is_offered_without_a_live_reported_list(ctx: Context) -> None:
    held = key(ctx, "Tide")
    for state in ("error", "unavailable", "unknown"):
        ctx.app.states[movies.STATUS] = state
        refused(ctx, "unavailable", op="read")
        refused(ctx, "unavailable", op="dismiss", key=held)
    ctx.app.states[movies.STATUS] = "partial"
    assert ask(ctx, op="read")["titles"]
    ctx.app.attributes[movies.STATUS]["categories"] = None
    refused(ctx, "unavailable", op="read")
    ctx.app.publish()
    ctx.live = False
    refused(ctx, "unavailable", op="read")
    assert ctx.sent == []


def test_like_and_unlike_wait_for_the_list_and_skip_what_is_already_so(ctx: Context) -> None:
    held = key(ctx, "Tide")
    after = ask(ctx, op="like", key=held, on=True)
    assert [t["title"] for t in after["titles"] if t["liked"]] == ["Tide"]
    ask(ctx, op="like", key=held, on=True)
    assert ctx.sent == [("like", {"id": "tmdb-2"})]
    after = ask(ctx, op="like", key=held, on=False)
    assert not any(t["liked"] for t in after["titles"])
    assert ctx.sent[1:] == [("unlike", {"id": "tmdb-2"})]


def test_dismiss_then_restore_moves_only_that_title(ctx: Context) -> None:
    held = key(ctx, "Harbor", "plex_movies")
    after = ask(ctx, op="dismiss", key=held)
    assert [t["key"] for t in after["hidden"]] == [held]
    assert [(t["title"], t["category"]) for t in after["titles"]] == [
        ("Harbor", "in_theaters"), ("Tide", "in_theaters"), ("Lantern", "coming_soon")]
    after = ask(ctx, op="restore", key=held)
    assert after["hidden"] == [] and held in [t["key"] for t in after["titles"]]
    assert ctx.sent == [("dismiss", {"id": "plex-3"}), ("undo_dismiss", {"id": "plex-3"})]


def test_a_move_past_a_full_list_is_still_confirmed(ctx: Context) -> None:
    ctx.app.cap = 1
    ctx.app.categories["in_theaters"] = [film(1, "Harbor"), film(2, "Tide"), film(5, "Ember")]
    ctx.app.hidden = ["tmdb-1"]
    ctx.app.publish()
    # Hidden shows only Harbor, so Tide leaves the list without appearing there; Ember moves up.
    after = ask(ctx, op="dismiss", key=key(ctx, "Tide"))
    assert [t["title"] for t in after["hidden"]] == ["Harbor"]
    assert [t["title"] for t in after["titles"] if t["category"] == "in_theaters"] == ["Ember"]


def test_an_acknowledged_write_without_its_result_is_unconfirmed_and_never_resent(ctx: Context) -> None:
    held = key(ctx, "Tide")
    ctx.mute = True
    refused(ctx, "unconfirmed", op="dismiss", key=held)
    refused(ctx, "unconfirmed", op="like", key=held, on=True)
    assert [command for command, _ in ctx.sent] == ["dismiss", "like"]


def test_a_refreshed_list_without_the_title_does_not_confirm_a_dismiss(ctx: Context) -> None:
    held = key(ctx, "Tide")

    def replaced(command: str, payload: Item) -> None:
        ctx.app.categories["in_theaters"] = [film(7, "Ember")]
        ctx.app.publish()

    ctx.app.run = replaced  # type: ignore[method-assign]
    refused(ctx, "unconfirmed", op="dismiss", key=held)


def test_a_lost_connection_after_sending_is_unconfirmed(ctx: Context) -> None:
    held = key(ctx, "Tide")
    ctx.lost = True
    refused(ctx, "unconfirmed", op="dismiss", key=held)
    assert len(ctx.sent) == 1


@pytest.mark.parametrize("code", ["unavailable", "unconfirmed"])
def test_a_failed_call_keeps_its_own_code(ctx: Context, code: str) -> None:
    held = key(ctx, "Tide")
    ctx.fail = code
    refused(ctx, code, op="dismiss", key=held)
    refused(ctx, code, op="detail", key=held)
    refused(ctx, code, op="refresh")
    ctx.fail = ""
    # A call Home Assistant never took does not use up the refresh. An unknown one does.
    if code == "unavailable":
        assert ask(ctx, op="refresh")["requested"] is True
    else:
        refused(ctx, "busy", op="refresh")


def test_refresh_asks_for_all_sources_at_most_once_a_minute(ctx: Context) -> None:
    result = ask(ctx, op="refresh")
    assert result["requested"] is True and result["titles"]
    ctx.now = NOW + 59
    refused(ctx, "busy", op="refresh")
    ctx.now = NOW + 60
    ask(ctx, op="refresh")
    assert ctx.sent == [("refresh", {"source": "all"})] * 2


def test_detail_sends_the_facts_and_only_the_times_still_to_come(ctx: Context) -> None:
    held = key(ctx, "Harbor")
    assert ask(ctx, op="detail", key=held) == {
        "key": held,
        "facts": {"director": "A. Sample", "certification": "PG", "summary": "A port town waits.",
                  "revenue": "1200000", "runtime": "118",
                  # Its row alone knows the year. The rest of these lines is this answer.
                  "lines": ["PG · 1h 58m", "Dir. A. Sample · 2031 · $1M box office"]},
        "showtimes": {"note": "", "days": [
            {"date": TODAY, "theaters": [{"name": "Example Cinema", "times": ["7:00pm", "9:30pm"]}]},
        ]},
    }
    assert ctx.sent == [("get_detail", {"id": "tmdb-1"})]


def test_a_fact_left_in_the_slot_by_another_film_is_not_shown(ctx: Context) -> None:
    ask(ctx, op="detail", key=key(ctx, "Harbor"))
    tide = ask(ctx, op="detail", key=key(ctx, "Tide"))
    assert ctx.app.attributes[movies.DETAIL]["director"] == "A. Sample"  # the merge left it there
    assert tide["facts"] == {"certification": "R", "summary": "The water rises.", "lines": ["R", "2031"]}
    assert tide["showtimes"] == {"note": "Not playing at Example Cinema this week", "days": []}
    # A title with no facts at all takes nothing from the film before it, not even the synopsis.
    assert ask(ctx, op="detail", key=key(ctx, "Lantern", "coming_soon"))["facts"] == {"lines": ["2031"]}


def test_a_title_opened_again_costs_no_second_request(ctx: Context) -> None:
    harbor, tide = key(ctx, "Harbor"), key(ctx, "Tide")
    first = ask(ctx, op="detail", key=harbor)
    ask(ctx, op="detail", key=tide)
    assert ask(ctx, op="detail", key=harbor) == first
    assert len(ctx.sent) == 2
    # A new day starts again, and yesterday's times are never offered.
    ctx.now = NOW + 86_400
    assert ask(ctx, op="detail", key=harbor)["showtimes"]["days"] == []
    assert len(ctx.sent) == 3


def test_an_answer_already_in_the_slot_is_used_without_asking(ctx: Context) -> None:
    ctx.app.run("get_detail", {"id": "tmdb-1"})
    found = ask(ctx, op="detail", key=key(ctx, "Harbor"))
    # Only the synopsis is certain: the rest could be from a film opened before it.
    assert found["facts"] == {"summary": "A port town waits.", "lines": ["2031"]}
    assert found["showtimes"]["days"] and ctx.sent == []


def test_an_old_answer_in_the_slot_is_asked_for_again(ctx: Context) -> None:
    ctx.app.run("get_detail", {"id": "tmdb-1"})
    ctx.app.attributes[movies.DETAIL]["showtimes_date"] = "2031-01-08"
    ctx.mute = True
    refused(ctx, "unconfirmed", op="detail", key=key(ctx, "Harbor"))
    ctx.mute = False
    assert ask(ctx, op="detail", key=key(ctx, "Harbor"))["showtimes"]["days"]


def test_a_title_without_a_synopsis_is_asked_for_again_after_ten_minutes(ctx: Context) -> None:
    held = key(ctx, "Lantern", "coming_soon")
    for later, sent in ((0, 1), (599, 1), (600, 2)):
        ctx.now = NOW + later
        assert ask(ctx, op="detail", key=held)["facts"] == {"lines": ["2031"]}
        assert len(ctx.sent) == sent


def test_the_answers_kept_are_bounded(ctx: Context) -> None:
    ctx.app.categories["coming_soon"] = [film(100 + n, f"Film {n}") for n in range(6)]
    ctx.app.publish()
    movies._MAX_KNOWN, limit = 4, movies._MAX_KNOWN
    try:
        for n in range(6):
            ask(ctx, op="detail", key=key(ctx, f"Film {n}", "coming_soon"))
    finally:
        movies._MAX_KNOWN = limit
    assert list(movies._known) == [f"tmdb-{n}" for n in range(102, 106)]


def test_a_slow_title_holds_back_no_like_and_the_next_title_waits_for_the_slot(ctx: Context) -> None:
    harbor, tide = key(ctx, "Harbor"), key(ctx, "Tide")
    assert movies.SHARED == {"read", "detail"}

    async def together() -> list[Any]:
        async def later(**body: Any) -> Item:
            await asyncio.sleep(0)
            return await movies.handle(ctx, body)

        return list(await asyncio.gather(
            movies.handle(ctx, {"op": "detail", "key": harbor}),
            later(op="detail", key=tide), later(op="detail", key=harbor), later(op="like", key=tide, on=True),
        ))

    first, second, again, _ = asyncio.run(together())
    # The other display wants the same title: that is asked for once.
    assert ctx.sent == [("get_detail", {"id": "tmdb-1"}), ("like", {"id": "tmdb-2"}), ("get_detail", {"id": "tmdb-2"})]
    assert [each["facts"].get("summary") for each in (first, second, again)] == ["A port town waits.", "The water rises.", "A port town waits."]
    # One that fails, or whose display has gone, does not keep the slot.
    ctx.app.attributes[movies.DETAIL].clear()
    movies._known.clear()
    ctx.lost = True
    refused(ctx, "unconfirmed", op="detail", key=harbor)
    ctx.live, ctx.lost = True, False
    assert ask(ctx, op="detail", key=harbor)["facts"]["summary"] == "A port town waits."


def test_another_displays_title_is_not_an_answer(ctx: Context) -> None:
    held = key(ctx, "Tide")
    app = ctx.app
    real = app.run
    app.run = lambda command, payload: real(command, {"id": "tmdb-1"})  # type: ignore[method-assign]
    refused(ctx, "unconfirmed", op="detail", key=held)


def test_an_unmapped_detail_sensor_leaves_the_other_commands(ctx: Context) -> None:
    ctx.entities = frozenset({movies.STATUS})
    assert ask(ctx, op="read")["actions"] == ["like", "dismiss", "restore", "refresh"]
    refused(ctx, "unavailable", op="detail", key=key(ctx, "Tide"))
    assert ctx.sent == []


def test_malformed_showtimes_and_text_cost_only_themselves() -> None:
    good = {"cinema_name": "Example  Cinema", "times": ["7:00\u202fpm", 7, "<b>", "7:00 pm"], "date": TODAY}
    shows = movies._showtimes({"note": "See http://example.test", "entries": [
        good, None, {**good, "date": "Jan 10"}, {**good, "times": "7"}, {**good, "cinema_name": None},
        {**good, "times": []}, {**good, "date": "2031-01-09", "times": ["8:00pm"]},
    ]})
    assert shows["note"] == ""
    assert [day["date"] for day in shows["days"]] == ["2031-01-09", TODAY]
    assert shows["days"][1]["theaters"] == [{"name": "Example Cinema", "times": ["7:00 pm"]}]
    odd: tuple[object, ...] = (None, [], {"entries": "x"}, {"entries": {}})
    for bad in odd:
        assert movies._showtimes(bad) == {"note": "", "days": []}
    assert movies._synopsis("It ends.Then\nit\u200b begins.") == "It ends.Then it begins."
    assert movies._synopsis("<script>") == movies._synopsis("ftp://x") == movies._synopsis(4) == ""
    assert len(movies._synopsis("x" * 5000)) == 1000


def test_the_most_a_title_can_send_is_bounded() -> None:
    entries = [
        {"cinema_name": f"Cinema {n}", "times": [f"{t}:00pm" for t in range(200)], "date": f"2031-01-{10 + d}"}
        for d in range(15) for n in range(17)
    ]
    ctx = Context(Publisher())
    ctx.app.shows["tmdb-1"] = {"entries": entries}
    days = ask(ctx, op="detail", key=key(ctx, "Harbor"))["showtimes"]["days"]
    assert len(days) == 8 and all(len(day["theaters"]) == 12 for day in days)
    assert all(len(theater["times"]) == 40 for day in days for theater in day["theaters"])


def test_a_looked_up_fact_has_the_shape_of_a_listed_one() -> None:
    """The sheet words the two alike and looks at neither again."""
    def facts(**after: object) -> dict[str, str]:
        return movies._facts("tmdb-1", after, None, {})

    # A score or a date is never taken from here.
    assert facts(revenue=120_000_000, runtime_min=95, tmdb_score=99, release_date="soon") == {"revenue": "120000000", "runtime": "95"}
    for odd in (0, -5, 1.5, True, "120", None, 10**12):
        assert facts(revenue=odd, runtime_min=odd) == {}
