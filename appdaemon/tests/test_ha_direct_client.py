"""HaDirectClient: a state from Home Assistant itself, or an error. Never a guess. No real HTTP."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import aiohttp
import pytest

_repo_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_repo_root))

from providers.ha_provisioner import HaDirectClient, HaDirectError

URL = "http://ha.test:8123"
STATE = {"entity_id": "switch.outlet", "state": "on", "last_changed": "2026-12-25T13:50:30+00:00"}


class _Response:
    def __init__(self, status=200, body=None, html=False) -> None:
        self.status, self._body, self._html = status, body, html

    async def json(self):
        if self._html:
            raise aiohttp.ContentTypeError(MagicMock(), (), status=self.status, message="text/html")
        return self._body

    async def text(self):
        return "<html>"

    def raise_for_status(self):
        if self.status >= 400:
            raise aiohttp.ClientResponseError(MagicMock(), (), status=self.status)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _Session:
    closed = False

    def __init__(self, response=None, error=None) -> None:
        self.response, self.error, self.asked = response, error, []

    def _answer(self, method, url, **kwargs):
        self.asked.append((method, url, kwargs.get("json")))
        if self.error:
            raise self.error
        return self.response

    def get(self, url, **kwargs):
        return self._answer("GET", url, **kwargs)

    def post(self, url, **kwargs):
        return self._answer("POST", url, **kwargs)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


@pytest.fixture(autouse=True)
def _token(monkeypatch):
    monkeypatch.setenv("TOKEN", "tok-123")


def ask(session, call):
    with patch("providers.ha_provisioner.ha_direct_client.aiohttp.ClientSession", return_value=session) as made:
        try:
            return asyncio.run(call(HaDirectClient(URL, "TOKEN", timeout_s=4)))
        finally:
            assert made.call_args.kwargs["timeout"].total == 4


def test_the_state_as_it_is():
    session = _Session(_Response(body=STATE))
    assert ask(session, lambda ha: ha.get_state("switch.outlet")) == STATE
    assert session.asked == [("GET", f"{URL}/api/states/switch.outlet", None)]


def test_an_entity_that_does_not_exist():
    assert ask(_Session(_Response(404, {"message": "Entity not found."})), lambda ha: ha.get_state("switch.outlet")) is None


def test_a_service_call():
    session = _Session(_Response(body=[]))
    ask(session, lambda ha: ha.call_service("switch/turn_on", entity_id="switch.outlet"))
    assert session.asked == [("POST", f"{URL}/api/services/switch/turn_on", {"entity_id": "switch.outlet"})]


@pytest.mark.parametrize(
    "session",
    [
        pytest.param(_Session(error=aiohttp.ClientConnectionError(f"cannot connect to {URL}")), id="no connection"),
        pytest.param(_Session(error=asyncio.TimeoutError()), id="timeout"),
        pytest.param(_Session(_Response(401, {"message": "no"})), id="not allowed"),
        pytest.param(_Session(_Response(500, {"message": "no"})), id="error inside"),
        pytest.param(_Session(_Response(404, html=True)), id="a 404 from something in between"),
        pytest.param(_Session(_Response(502, html=True)), id="bad gateway"),
        pytest.param(_Session(_Response(body=["what"])), id="no state in it"),
    ],
)
def test_everything_else_raises(session):
    with pytest.raises(HaDirectError) as caught:
        ask(session, lambda ha: ha.get_state("switch.outlet"))
    assert "ha.test" not in str(caught.value) and "tok-123" not in str(caught.value)


@pytest.mark.parametrize("status", [400, 401, 500])
def test_a_refused_service_call_raises(status):
    with pytest.raises(HaDirectError):
        ask(_Session(_Response(status, {})), lambda ha: ha.call_service("switch/turn_off", entity_id="switch.outlet"))
