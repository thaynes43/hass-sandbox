"""The reader against a small server on this machine that answers as Home Assistant does."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

import pytest

from boardkeeper.home_assistant import HomeAssistant
from boardkeeper.house import House
from tests.day import MORNING

STATE = {"state": "partlycloudy", "attributes": {"temperature": 67.6, "humidity": 45, "wind_speed": 8.2}}
FORECAST = {"service_response": {"weather.home": {"forecast": [
    {"datetime": "2026-01-04T17:00:00+00:00", "temperature": 1, "templow": 1},
    {"datetime": "2026-01-05T17:00:00+00:00", "temperature": 72, "templow": 55.4}]}}}
EVENTS = [
    {"summary": "Chess club", "start": {"dateTime": "2026-01-05T16:00:00-05:00"}, "end": {"dateTime": "2026-01-05T17:00:00-05:00"}},
    {"start": {"date": "2026-01-06"}, "end": {"date": "2026-01-07"}},
]


class House_(HTTPServer):
    asked: list[tuple[str, str, str | None]]
    answers: dict[str, Any]


@pytest.fixture
def server() -> Iterator[House_]:
    class Answer(BaseHTTPRequestHandler):
        server: House_

        def do_GET(self) -> None:
            self.server.asked.append((self.command, self.path, self.headers["Authorization"]))
            self.rfile.read(int(self.headers["Content-Length"] or 0))
            found = next((answer for path, answer in self.server.answers.items() if self.path.startswith(path)), None)
            self.send_response(200 if found is not None else 500)
            self.end_headers()
            self.wfile.write(json.dumps(found).encode())

        do_POST = do_GET

        def log_message(self, format: str, *args: Any) -> None:
            pass

    server = House_(("127.0.0.1", 0), Answer)
    server.asked = []
    server.answers = {"/api/states/weather.home": STATE, "/api/services/weather/get_forecasts": FORECAST, "/api/calendars/calendar.family": EVENTS}
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def reader(server: House_) -> HomeAssistant:
    return HomeAssistant(f"http://127.0.0.1:{server.server_port}/", "test-token", "weather.home", {"family": "calendar.family"})


def test_it_reads_the_weather_and_the_calendar(server: House_) -> None:
    house = House()
    assert reader(server).read(house, MORNING) == []
    weather = house.weather
    assert weather and (weather.sky, weather.now, weather.high, weather.low, weather.humidity, weather.wind) == ("Partly cloudy", 68, 72, 55, 45, 8.2)
    chess, all_day = house.calendars["family"]
    assert (chess.title, chess.start, chess.all_day) == ("Chess club", MORNING.replace(hour=16), False)
    assert (all_day.title, all_day.start, all_day.end - all_day.start, all_day.all_day) == (
        "Something", MORNING.replace(day=6, hour=0), timedelta(days=1), True)


@pytest.mark.parametrize("stamp", ["2026-01-05T00:00:00+00:00", "2026-01-05T05:00:00+00:00", "2026-01-05T06:00:00-05:00", "2026-01-05T00:00:00-05:00"])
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
    assert ask.read(house, MORNING + timedelta(hours=3)) == ["family: HTTPError"]
    assert house.weather and house.weather.at == MORNING
    assert len(house.calendars["family"]) == 2


def test_an_answer_that_makes_no_sense_breaks_nothing(server: House_) -> None:
    server.answers = {"/api/states": {"unexpected": 1}, "/api/calendars": [{"summary": "x"}]}
    house = House()
    assert reader(server).read(house, MORNING) == ["weather: KeyError", "family: KeyError"]
    assert house.weather is None and house.calendars == {}
