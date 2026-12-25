"""PrometheusQueryClient: only a complete, well-formed answer counts. No real HTTP."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from unittest.mock import patch

import aiohttp
import pytest

_repo_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_repo_root))

from providers.prometheus import PrometheusQueryClient, PrometheusQueryError, Series

URL = "http://prometheus.test:9090"


class _Response:
    def __init__(self, status=200, body=None, broken=None) -> None:
        self.status = status
        self._body = body
        self._broken = broken

    async def json(self, content_type="application/json"):
        if self._broken:
            raise self._broken
        return self._body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _Session:
    def __init__(self, response=None, error=None) -> None:
        self.response, self.error = response, error
        self.asked: list = []

    def get(self, url, **kwargs):
        self.asked.append((url, kwargs))
        if self.error:
            raise self.error
        return self.response

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


def ask(session: _Session, selector='pve_up{id="node/pve04"}', window_s=600):
    with patch("providers.prometheus.query_client.aiohttp.ClientSession", return_value=session) as made:
        try:
            return asyncio.run(PrometheusQueryClient(URL + "/", timeout_s=7).recent_samples(selector, window_s))
        finally:
            assert made.call_args.kwargs["timeout"].total == 7


def answer(result, **more) -> dict:
    return {"status": "success", "data": {"resultType": "matrix", "result": result}, **more}


ROW = {"metric": {"__name__": "pve_up", "id": "node/pve04"}, "values": [[1000.5, "1"], [1060.5, "0"]]}


def test_it_returns_every_sample_with_its_own_time():
    session = _Session(_Response(body=answer([ROW])))
    assert ask(session) == [Series({"__name__": "pve_up", "id": "node/pve04"}, ((1000.5, 1.0), (1060.5, 0.0)))]
    url, kwargs = session.asked[0]
    assert url == f"{URL}/api/v1/query"
    assert kwargs["params"] == {"query": 'pve_up{id="node/pve04"}[600s]'}


def test_an_empty_answer_is_an_answer():
    assert ask(_Session(_Response(body=answer([])))) == []


@pytest.mark.parametrize(
    "session",
    [
        pytest.param(_Session(error=aiohttp.ClientConnectionError("refused")), id="refused"),
        pytest.param(_Session(error=asyncio.TimeoutError()), id="timeout"),
        pytest.param(_Session(_Response(status=503, body={})), id="HTTP 503"),
        pytest.param(_Session(_Response(status=302, body=answer([ROW]))), id="redirect"),
        pytest.param(_Session(_Response(broken=ValueError("not JSON"))), id="not JSON"),
        pytest.param(_Session(_Response(body="hello")), id="not an object"),
        pytest.param(_Session(_Response(body={"status": "error", "error": "too long"})), id="error status"),
        pytest.param(_Session(_Response(body={"status": "success"})), id="no data"),
        pytest.param(_Session(_Response(body=answer([ROW], warnings=["partial"]))), id="partial answer"),
        pytest.param(_Session(_Response(body={"status": "success", "data": {"resultType": "vector", "result": []}})), id="vector"),
        pytest.param(_Session(_Response(body=answer([{"metric": {}}]))), id="no values"),
        pytest.param(_Session(_Response(body=answer([{"metric": {}, "values": [["x", "1"]]}]))), id="bad time"),
        pytest.param(_Session(_Response(body=answer([{"metric": {}, "values": [[1, "up"]]}]))), id="bad value"),
        pytest.param(_Session(_Response(body=answer([{"metric": {}, "values": [[1]]}]))), id="half a sample"),
        pytest.param(_Session(_Response(body=answer("many"))), id="no list"),
    ],
)
def test_anything_else_raises(session):
    with pytest.raises(PrometheusQueryError) as caught:
        ask(session)
    assert "prometheus.test" not in str(caught.value), "the address does not belong in a message"


def test_it_only_reads():
    assert not [name for name in vars(PrometheusQueryClient) if any(word in name for word in ("post", "write", "delete"))]
