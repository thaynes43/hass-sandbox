"""The reader against a small server on this machine that answers as Home Assistant does."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

import pytest

from boardkeeper.home_assistant import HomeAssistant
from boardkeeper.house import House, Menu, SchoolDay
from boardkeeper.sources.calendar import Agenda
from tests.day import MORNING

STATE = {"state": "partlycloudy", "attributes": {"temperature": 67.6, "humidity": 45, "wind_speed": 8.2}}
FORECAST = {"service_response": {"weather.home": {"forecast": [
    {"datetime": "2026-01-04T17:00:00+00:00", "temperature": 1, "templow": 1},
    {"datetime": "2026-01-05T17:00:00+00:00", "temperature": 72, "templow": 55.4, "condition": "snowy-rainy"}]}}}
EVENTS = [
    {"summary": "Chess club", "start": {"dateTime": "2026-01-05T16:00:00-05:00"}, "end": {"dateTime": "2026-01-05T17:00:00-05:00"}},
    {"start": {"date": "2026-01-06"}, "end": {"date": "2026-01-07"}},
]


MENUS = {"state": "ok", "attributes": {"schools": [
    {"name": "Ours", "days": [
        {"day": 5, "month": 1, "year": 2026, "items": [{"name": "Tacos", "role": "option"}, {"name": "Milk", "role": "includes"}]},
        {"day": 6, "month": 1, "year": 2026, "items": [], "notice": "NO SCHOOL"}]},
    {"name": "Also ours", "days": [{"day": 5, "month": 1, "year": 2026, "items": [{"name": "Soup", "role": "option"}]}]},
    {"name": "Another", "days": [{"day": 5, "month": 1, "year": 2026, "items": [{"name": "Stew", "role": "option"}]}]}]}}
WATER: dict[str, Any] = {"state": "71.5", "attributes": {"unit_of_measurement": "°F"}}
SCHOOL = {"state": "ok", "attributes": {
    "dates": {"2026-01-05": 1, "2026-01-06": 2}, "closures": {"2026-01-07": "Founders Day-No School"}, "notes": {"2026-01-06": "Early Release- Star Day"},
    "days": {"2026-01-05": [{"class": "Music", "teacher": "Nobody needs to know"}]}}}


class House_(HTTPServer):
    asked: list[tuple[str, str, str | None]]
    answers: dict[str, Any]
    #: Bytes that are no good answer.
    raw: dict[str, bytes]


@pytest.fixture
def server() -> Iterator[House_]:
    class Answer(BaseHTTPRequestHandler):
        server: House_

        def do_GET(self) -> None:
            self.server.asked.append((self.command, self.path, self.headers["Authorization"]))
            self.rfile.read(int(self.headers["Content-Length"] or 0))
            for path, raw in self.server.raw.items():
                if self.path.startswith(path):
                    self.wfile.write(raw)
                    return
            found = next((answer for path, answer in self.server.answers.items() if self.path.startswith(path)), None)
            self.send_response(200 if found is not None else 500)
            self.end_headers()
            self.wfile.write(json.dumps(found).encode())

        do_POST = do_GET

        def log_message(self, format: str, *args: Any) -> None:
            pass

    server = House_(("127.0.0.1", 0), Answer)
    server.asked, server.raw = [], {}
    server.answers = {"/api/states/weather.home": STATE, "/api/states/sensor.menus": MENUS, "/api/states/sensor.school": SCHOOL, "/api/states/sensor.water": WATER, "/api/services/weather/get_forecasts": FORECAST, "/api/calendars/calendar.family": EVENTS}
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def reader(server: House_) -> HomeAssistant:
    return HomeAssistant(f"http://127.0.0.1:{server.server_port}/", "test-token", "weather.home", {"family": "calendar.family"},
                         "sensor.school", "sensor.menus", ("Ours", "Also ours"), {"Water": "sensor.water"})  # fmt: skip


def test_it_reads_the_weather_and_the_calendar(server: House_) -> None:
    house = House()
    assert reader(server).read(house, MORNING) == []
    weather = house.weather
    assert weather and (weather.sky, weather.now, weather.high, weather.low, weather.humidity, weather.wind) == ("Partly cloudy", 68, 72, 55, 45, 8.2)
    chess, all_day = house.calendars["family"]
    assert (chess.title, chess.start, chess.all_day) == ("Chess club", MORNING.replace(hour=16), False)
    assert (all_day.title, all_day.start, all_day.end - all_day.start, all_day.all_day) == (
        "Something", MORNING.replace(day=6, hour=0), timedelta(days=1), True)


def test_it_reads_what_the_day_will_bring_the_days_of_the_school_and_the_menus_of_ours(server: House_) -> None:
    house = House()
    reader(server).read(house, MORNING)
    assert house.weather and house.weather.today == "Snow and rain"
    assert house.school == {
        date(2026, 1, 5): SchoolDay(True), date(2026, 1, 6): SchoolDay(True, "Early Release- Star Day"), date(2026, 1, 7): SchoolDay(False, "Founders Day-No School")}
    assert house.menus == {"Ours": {date(2026, 1, 5): Menu(("Tacos",)), date(2026, 1, 6): Menu((), "NO SCHOOL")}, "Also ours": {date(2026, 1, 5): Menu(("Soup",))}}
    server.answers["/api/states/sensor.menus"] = {"state": "ok", "attributes": {"schools": None}}  # it is still being read
    server.answers["/api/states/sensor.school"] = {"state": "unknown", "attributes": {"friendly_name": "School"}}
    assert reader(server).read(house, MORNING) == [] and len(house.school) == 3 and len(house.menus) == 2


def test_what_starts_with_the_house_is_there_before_it_knows_anything(server: House_) -> None:
    """After a power cut: an entity that is there and says nothing was not read yet."""
    house, good, ask = House(unread=reader(server).reads()), dict(server.answers), reader(server)
    assert house.unread == {"weather", "school", "menus", "family"}
    away = {"state": "unavailable", "attributes": {"restored": True, "friendly_name": "A name"}}
    server.answers = {"/api/states": away, "/api/calendars": []}
    assert ask.read(house, MORNING) == [] and house.unread == {"weather", "school", "menus"}
    server.answers = {**good, "/api/states/sensor.menus": {"state": "ok", "attributes": {"schools": None}}}
    assert ask.read(house, MORNING) == [] and house.unread == {"menus"}
    server.answers = good
    assert ask.read(house, MORNING) == [] and house.unread == set() and house.school and house.menus


def test_a_school_with_no_days_and_a_kitchen_with_no_menus_were_read(server: House_) -> None:
    """That is the summer, and no fault."""
    server.answers["/api/states/sensor.menus"] = {"state": "ok", "attributes": {"schools": []}}
    server.answers["/api/states/sensor.school"] = {"state": "ok", "attributes": {"dates": {}, "closures": {}}}
    house = House(unread=reader(server).reads())
    assert reader(server).read(house, MORNING) == [] and house.unread == set() and house.school == {} == house.menus


def test_a_value_has_its_unit_and_an_old_one_is_no_value(server: House_) -> None:
    house, ask = House(), reader(server)
    ask.read(house, MORNING)
    assert house.values == {"Water": "71.5 °F"}
    server.answers["/api/states/sensor.water"] = {"state": "unavailable", "attributes": {}}
    assert ask.read(house, MORNING) == [] and house.values == {}
    ask.values = {"Water": "sensor.water", "Door": "sensor.door", "Nobody": "sensor.nobody"}
    server.answers |= {"/api/states/sensor.water": WATER, "/api/states/sensor.door": {"state": "closed", "attributes": {}}}
    assert ask.read(house, MORNING) == ["Nobody: HTTPError 500"] and house.values == {"Water": "71.5 °F", "Door": "closed"}


def test_a_day_that_is_open_and_closed_at_once_is_neither(server: House_) -> None:
    house = House()
    server.answers["/api/states/sensor.school"] = {"attributes": {"dates": {"2026-01-05": 1, "2026-01-06": 2}, "closures": {"2026-01-06": "No School"}}}
    reader(server).read(house, MORNING)
    assert house.school == {date(2026, 1, 5): SchoolDay(True)}


def test_without_the_hours_the_day_is_still_known(server: House_) -> None:
    house = House()
    server.answers["/api/states/weather.home"] = {"state": "sunny", "attributes": {"supported_features": 3}}
    ask = reader(server)
    forecast, asked = ask._forecast, []

    def half(kind: str, now: datetime) -> Any:
        asked.append(kind)
        return [(now, "nonsense")] if kind == "hourly" else forecast(kind, now)

    ask._forecast = half  # type: ignore[method-assign]
    assert ask.read(house, MORNING) == ["weather by the hour: AttributeError"] and asked == ["daily", "hourly"]
    assert house.weather and house.weather.today == "Snow and rain" and not house.weather.by_hour


def test_it_asks_for_the_hours_only_where_there_are_some(server: House_) -> None:
    house, hours = House(), [("16:00", "rainy"), ("18:00", "cloudy"), ("19:00", "pouring"), ("20:00", "rainy")]
    server.answers["/api/services/weather/get_forecasts"] = {"service_response": {"weather.home": {"forecast": [
        {"datetime": f"2026-01-05T{hour}:00+00:00", "condition": sky} for hour, sky in hours]}}}
    reader(server).read(house, MORNING.replace(hour=12))
    assert house.weather and house.weather.wet is None and len([path for _, path, _ in server.asked if "forecasts" in path]) == 1
    server.answers["/api/states/weather.home"] = {"state": "partlycloudy", "attributes": {"supported_features": 3}}
    reader(server).read(house, MORNING.replace(hour=12))
    assert house.weather and house.weather.wet == (MORNING.replace(hour=14), "Heavy rain")
    reader(server).read(house, MORNING.replace(hour=16))
    assert house.weather and house.weather.wet is None and not house.weather.by_hour  # nobody knows what comes until midnight
    server.answers["/api/services/weather/get_forecasts"]["service_response"]["weather.home"]["forecast"] += [
        {"datetime": "2026-01-06T00:00:00+00:00", "condition": "snowy"}, {"datetime": "2026-01-06T05:00:00+00:00", "condition": "rainy"}]
    reader(server).read(house, MORNING.replace(hour=16))
    assert house.weather and house.weather.wet == (MORNING.replace(hour=19), "Snowy")
    reader(server).read(house, MORNING.replace(hour=20))
    assert house.weather and house.weather.wet is None and house.weather.by_hour


@pytest.mark.parametrize("stamp", ["2026-01-05T00:00:00+00:00", "2026-01-05T05:00:00+00:00", "2026-01-06T03:00:00+00:00", "2026-01-05T06:00:00-05:00", "2026-01-05T00:00:00-05:00"])
def test_a_forecast_belongs_to_the_day_that_is_written_on_it(server: House_, stamp: str) -> None:
    today = datetime.fromisoformat(stamp)
    server.answers["/api/services/weather/get_forecasts"] = {"service_response": {"weather.home": {"forecast": [
        {"datetime": (today + timedelta(days=away)).isoformat(), "temperature": 70 + away, "templow": 50 + away} for away in (-1, 0, 1)]}}}
    house = House()
    reader(server).read(house, MORNING)
    assert house.weather and (house.weather.high, house.weather.low) == (70, 50)


def test_it_only_asks(server: House_) -> None:
    reader(server).read(House(), MORNING)
    assert {token for _, _, token in server.asked} == {"Bearer test-token"}
    assert [path for method, path, _ in server.asked if method != "GET"] == ["/api/services/weather/get_forecasts?return_response"]


def test_without_an_answer_the_house_keeps_what_it_knew(server: House_) -> None:
    house = House()
    ask = reader(server)
    ask.read(house, MORNING)
    server.answers = {"/api/states/weather.home": {"state": "unavailable", "attributes": {}}}
    assert ask.read(house, MORNING + timedelta(hours=3)) == ["school: HTTPError 500", "menus: HTTPError 500", "Water: HTTPError 500", "family: HTTPError 500"]
    assert house.weather and house.weather.at == MORNING
    assert len(house.calendars["family"]) == 2 and len(house.school) == 3 and len(house.menus) == 2


@pytest.mark.parametrize("raw", [
    b'HTTP/1.1 200 OK\r\nContent-Length: 500\r\n\r\n[{"sum', b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n50\r\n[{", b"hello\r\n\r\n", b"",
    b"HTTP/1.1 200 OK\r\n\r\nnull"])
def test_an_answer_that_breaks_off_takes_no_other_along(server: House_, raw: bytes) -> None:
    """So does Home Assistant while it starts again."""
    server.raw = {"/api/states": raw, "/api/calendars/calendar.broken": raw}
    house, ask = House(), reader(server)
    ask.calendars = {"broken": "calendar.broken", "family": "calendar.family"}
    missing = ask.read(house, MORNING)
    assert [line.split(":")[0] for line in missing] == ["weather", "school", "menus", "Water", "broken"] and len(house.calendars["family"]) == 2


@pytest.mark.parametrize("path, told", [
    ("/api/states/weather.home", {"state": "sunny", "attributes": None}), ("/api/states/weather.home", {"state": "sunny", "attributes": {"temperature": "inf"}}),
    ("/api/services", {"service_response": []}),
    ("/api/services", {"service_response": {"weather.home": {"forecast": None}}})])
def test_weather_that_makes_no_sense_takes_no_calendar_along(server: House_, path: str, told: Any) -> None:
    server.answers = {path: told, **{old: answer for old, answer in server.answers.items() if not old.startswith(path)}}
    house = House()
    assert len(reader(server).read(house, MORNING)) == 1 and house.weather is None and len(house.calendars["family"]) == 2


def test_a_number_that_is_written_as_a_word_is_a_number(server: House_) -> None:
    server.answers["/api/states/weather.home"] = {"state": "sunny", "attributes": {"temperature": "67.6", "wind_speed": "8.2"}}
    house = House()
    assert reader(server).read(house, MORNING) == []
    assert house.weather and (house.weather.now, house.weather.wind) == (68, 8.2)


def test_what_is_a_little_odd_about_an_event_is_put_right(server: House_) -> None:
    server.answers["/api/calendars/calendar.family"] = [
        {"summary": 5, "start": {"dateTime": "2026-01-05T16:00:00"}, "end": {"dateTime": "2026-01-05T17:00:00"}}]
    house = House()
    assert reader(server).read(house, MORNING) == []
    event, = house.calendars["family"]
    assert (event.title, event.start) == ("5", MORNING.replace(hour=16)) and Agenda(house, "family", "Family").offer(MORNING, {})


def test_an_answer_that_makes_no_sense_breaks_nothing(server: House_) -> None:
    server.answers = {"/api/states": {"unexpected": 1}, "/api/calendars": [{"summary": "x"}]}
    house = House()
    assert reader(server).read(house, MORNING) == ["weather: KeyError", "school: KeyError", "menus: KeyError", "Water: KeyError", "family: KeyError"]
    assert house.weather is None and house.calendars == {}
