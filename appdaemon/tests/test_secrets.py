from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import patch

import aiohttp
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from providers.secrets import error_text, redact_url, resolve_arg_secret


def test_resolve_arg_secret_prefers_env_pointer():
    with patch("providers.secrets.resolve_secret", return_value="https://ha.example.com") as mock_resolve:
        value = resolve_arg_secret(
            {"ha_url": "http://legacy", "ha_url_env": "HA_URL"},
            "ha_url",
        )

    assert value == "https://ha.example.com"
    mock_resolve.assert_called_once_with("HA_URL")


def test_resolve_arg_secret_falls_back_to_direct_value():
    assert (
        resolve_arg_secret({"media_fs_root": "/mnt/media"}, "media_fs_root")
        == "/mnt/media"
    )


def test_resolve_arg_secret_returns_default_when_missing():
    assert resolve_arg_secret({}, "media_fs_root", default="/media") == "/media"


def test_resolve_arg_secret_raises_when_required():
    with pytest.raises(ValueError, match="Required config 'ha_url' is missing"):
        resolve_arg_secret({}, "ha_url", required=True)


def test_redact_url_hides_configured_and_redirect_endpoints_but_keeps_diagnostic():
    url = "https://probe.example.test/private?token=test-token"
    message = RuntimeError(
        f"Connection refused for {url}; redirect https://redirect.example.test/hidden"
    )

    result = redact_url(message, url)

    assert "Connection refused" in result
    assert "redirect" in result
    for hidden in (url, "probe.example.test", "test-token", "redirect.example.test", "/hidden"):
        assert hidden not in result


@pytest.mark.parametrize("rendered", [
    "https://probe.example.test:8443/private?token=test-token",
    "HTTPS://PROBE.EXAMPLE.TEST:8443/private?token=test-token",
    "Cannot connect to host PROBE.EXAMPLE.TEST:8443 ssl:default",
])
def test_redact_url_handles_normalized_scheme_and_host_case(rendered):
    url = "HTTPS://Probe.Example.Test:8443/private?token=test-token"

    result = redact_url(f"Connection refused: {rendered}", url)

    assert "Connection refused" in result
    assert "probe.example.test" not in result.casefold()
    assert "test-token" not in result
    assert "/private" not in result


def test_redact_url_handles_malformed_endpoint_without_losing_diagnostic():
    url = "http://[malformed.example.test/private"

    result = redact_url(ValueError(f"Invalid IPv6 URL: {url}"), url)

    assert "Invalid IPv6 URL" in result
    assert "malformed.example.test" not in result
    assert "/private" not in result


@pytest.mark.parametrize(
    ("error", "text"),
    [
        (ConnectionRefusedError("cannot connect to 192.0.2.7:8123"), "ConnectionRefusedError"),
        (aiohttp.ClientConnectionError("cannot connect to ha.test"), "ClientConnectionError"),
        (TimeoutError(), "TimeoutError"),
        (UnicodeEncodeError("ascii", "Bearer tok-123", 7, 8, "no"), "UnicodeEncodeError"),
        (aiohttp.ClientResponseError(None, (), status=401, message="no"), "ClientResponseError, HTTP 401"),
        (RuntimeError("the helper has no name"), "RuntimeError: the helper has no name"),
    ],
)
def test_error_text_keeps_what_is_safe_to_log(error, text):
    assert error_text(error) == text
