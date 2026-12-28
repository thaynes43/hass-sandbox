"""Secret resolution from environment variables.

In production, env vars are injected by Kubernetes (envFrom: secretRef).
In dev, python-dotenv loads them from appdaemon/.env (gitignored).
"""

from __future__ import annotations

import os
import re
from typing import Any, Callable
from urllib.parse import urlsplit

import aiohttp


def resolve_secret(env_var_name: str) -> str:
    """Resolve a secret from an environment variable.

    In production, env vars are injected by Kubernetes ExternalSecret.
    In dev, python-dotenv loads them from appdaemon/.env (gitignored).
    """
    value = os.environ.get(env_var_name, "")
    if not value:
        raise ValueError(
            f"Required secret env var '{env_var_name}' is not set. "
            "Set it in your .env file or environment."
        )
    return value


def resolve_arg_secret(
    args: dict[str, Any],
    key: str,
    *,
    default: Any = "",
    required: bool = False,
) -> Any:
    """Resolve a config arg directly or via a sibling ``*_env`` pointer.

    Resolution order:
    1. ``<key>_env`` -> environment variable value via ``resolve_secret()``
    2. direct ``<key>`` value from the args dict
    3. provided default
    """
    env_key = f"{key}_env"
    env_var_name = str(args.get(env_key) or "").strip()
    if env_var_name:
        return resolve_secret(env_var_name)

    value = args.get(key)
    if value not in (None, ""):
        return value

    if required:
        raise ValueError(
            f"Required config '{key}' is missing. Provide either '{key}' "
            f"or '{env_key}' in apps.yaml."
        )

    return default


def optional_health_url(args: dict[str, Any], key: str, log: Callable[..., Any]) -> str:
    """A missing probe endpoint must not disable monitoring of other services."""
    try:
        return str(resolve_arg_secret(args, key, default="") or "")
    except ValueError:
        # Never fall back to an inline target when an explicit pointer failed.
        log(f"{key}_env is unset or empty. Disabling this endpoint.", level="WARNING")
        return ""


def error_text(exc: BaseException) -> str:
    """What may be logged or shown about an error that a request may have caused.

    Of a network error only the kind and the HTTP status: its text names the address, also the
    resolved one, and ``repr()`` of an aiohttp error shows the headers of the request with the token
    in them. Any other error keeps its text.
    """
    name = type(exc).__name__
    if status := getattr(exc, "status", None):
        return f"{name}, HTTP {status}"
    if isinstance(exc, (aiohttp.ClientError, OSError, UnicodeError)) or not str(exc):
        return name
    return f"{name}: {exc}"


def redact_url(message: Any, url: str) -> str:
    """Keep error diagnostics without exposing a configured service endpoint."""
    text = str(message)
    endpoint = str(url or "").rstrip("/")
    if endpoint:
        text = re.sub(re.escape(endpoint), "[configured endpoint]", text, flags=re.I)
        try:
            host = urlsplit(str(url)).hostname
        except ValueError:
            host = None
        if host:
            text = re.sub(
                rf"(?<![\w.-]){re.escape(host)}(?![\w.-])",
                "[configured host]",
                text,
                flags=re.IGNORECASE,
            )
    return re.sub(r"https?://[^\s'\"<>]+", "[endpoint]", text, flags=re.IGNORECASE)
