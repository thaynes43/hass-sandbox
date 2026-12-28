"""The Home Assistant token must not get into a log, a state or an event, whatever goes wrong.

aiohttp keeps the whole request in the errors it raises, with its headers, and ``repr()`` shows them.
So these tests use real errors: a server on this machine that refuses everything, and a port where
nobody listens.
"""

from __future__ import annotations

import asyncio
import socket
import sys
import traceback
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest
from aiohttp import web

mock_hass = MagicMock()
mock_hass.Hass = type("_MockHass", (), {"__init__": lambda self, *a, **kw: None})
sys.modules["hassapi"] = mock_hass

_repo_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_repo_root))
sys.path.insert(0, str(_repo_root / "apps"))

import health_checks.checker_apps.proxmox_host_checker.proxmox_host_checker as proxmox  # noqa: E402
from providers.ha_provisioner import HaAdminClient, HaDirectClient, HaDirectError, HAProvisioner  # noqa: E402
from providers.prometheus import PrometheusQueryClient, PrometheusQueryError  # noqa: E402

TOKEN = "tok-123-not-a-real-one"
OUTLET = "switch.outlet"
ANSWER = web.AppKey("answer", tuple)


async def _refuses(request: web.Request) -> web.Response:
    status, kind = request.app[ANSWER]
    if kind == "json":
        return web.json_response({"message": "no"}, status=status)
    return web.Response(text="<html>no</html>", content_type="text/html", status=status)


ANSWERS = [(401, "json"), (404, "json"), (500, "json"), (502, "html"), (404, "html"), (200, "html"), None]


def with_a_bad_home_assistant(answer, scenario):
    """Runs ``scenario(url)`` against a server with this *answer*; None means that nobody listens."""

    async def run():
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        url = f"http://localhost:{port}"
        if answer is None:
            return await scenario(url)
        app = web.Application()
        app[ANSWER] = answer
        app.router.add_route("*", "/{path:.*}", _refuses)
        runner = web.AppRunner(app)
        await runner.setup()
        await web.TCPSite(runner, "127.0.0.1", port).start()
        try:
            return await scenario(url)
        finally:
            await runner.cleanup()

    return asyncio.run(run())


@pytest.fixture(autouse=True)
def _environment(monkeypatch):
    monkeypatch.setenv("TOKEN", TOKEN)


CALLS = {
    "ensure_helper": lambda url: HAProvisioner(url, "TOKEN").ensure_helper("input_text", "A Record"),
    "ensure_script": lambda url: HAProvisioner(url, "TOKEN").ensure_script("a_script", {"sequence": []}),
    "render_template": lambda url: HaAdminClient(url, "TOKEN").render_template("{{ 1 }}"),
    "reload_config_entry": lambda url: HaAdminClient(url, "TOKEN").reload_config_entry("entry-1"),
    "get_state": lambda url: HaDirectClient(url, "TOKEN").get_state(OUTLET),
    "call_service": lambda url: HaDirectClient(url, "TOKEN").call_service("switch/turn_on", entity_id=OUTLET),
}


@pytest.mark.parametrize("call", CALLS)
@pytest.mark.parametrize("answer", ANSWERS)
def test_no_error_of_a_client_shows_it(answer, call):
    """In any of the ways an app or AppDaemon itself may log it."""

    async def scenario(url: str) -> list[str]:
        try:
            await CALLS[call](url)
        except Exception as exc:
            chain, error = [], exc
            while error is not None:
                chain += [str(error), repr(error), repr(error.args)]
                error = error.__cause__ or error.__context__
            return [*chain, "".join(traceback.format_exception(exc))]
        return []

    for text in with_a_bad_home_assistant(answer, scenario):
        assert TOKEN not in text


def test_the_error_still_says_what_happened():
    """Other apps look at the status of these errors."""

    async def scenario(url: str) -> aiohttp.ClientResponseError:
        with pytest.raises(aiohttp.ClientResponseError) as caught:
            await HaAdminClient(url, "TOKEN").render_template("{{ 1 }}")
        return caught.value

    error = with_a_bad_home_assistant((401, "json"), scenario)
    assert error.status == 401
    assert "/api/template" in str(error)


@pytest.mark.parametrize("answer", [(401, "json"), (502, "html"), None])
def test_the_direct_clients_do_not_show_an_address_either(answer):
    """Their texts end up in the detail of a check. A refused connection names the resolved address."""

    async def scenario(url: str) -> list[str]:
        with pytest.raises(HaDirectError) as home_assistant:
            await HaDirectClient(url, "TOKEN").get_state(OUTLET)
        with pytest.raises(PrometheusQueryError) as prometheus:
            await PrometheusQueryClient(url).recent_samples("pve_up", 60)
        return [
            text
            for error in (home_assistant.value, prometheus.value)
            for text in (str(error), "".join(traceback.format_exception(error)))
        ]

    for text in with_a_bad_home_assistant(answer, scenario):
        assert "localhost" not in text and "127.0.0.1" not in text and "::1" not in text


@pytest.mark.parametrize("answer", ANSWERS)
def test_the_pve04_check_writes_neither_the_token_nor_the_address(answer):
    """Everything it logs and publishes when Home Assistant and Prometheus refuse every request."""

    async def scenario(url: str) -> list[str]:
        said: list[str] = []
        app = proxmox.ProxmoxHostChecker(MagicMock(), MagicMock())
        app.args = {
            "checker_id": "pve04",
            "node": "pve04",
            "other_nodes": ["twin-top"],
            "ceph_cluster": "ceph",
            "ceph_osds_on_node": ["osd.6"],
            "repair_switch": OUTLET,
            "ha_url": url,
            "ha_token_env": "TOKEN",
            "prometheus_url": url,
        }
        app.log = lambda message, level="INFO", **kw: said.append(str(message))
        app.fire_event = lambda event, **data: said.append(str(data))
        app.listen_event = app.run_in = app.run_every = MagicMock()
        app.create_task = lambda coro: asyncio.get_running_loop().create_task(coro)
        app.get_state = AsyncMock(return_value=None)
        app.call_service = AsyncMock(side_effect=ConnectionResetError(f"no connection to {url}"))
        app.initialize()
        await app._async_startup()
        await app._run_checks()
        await app._outlet.turn_on()
        await app._reload_the_integration()
        await app._start_safety()
        await app._stop_safety()
        await app._on_repair_command("", {"action": "start_repair"}, {})
        assert any("Could not" in text for text in said)
        return said

    for text in with_a_bad_home_assistant(answer, scenario):
        assert TOKEN not in text
        assert "localhost" not in text and "127.0.0.1" not in text and "::1" not in text
