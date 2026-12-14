"""One outstanding invitation per single-worker gateway, independent of HA."""

from __future__ import annotations

import hmac
import re
import secrets
import time
from collections.abc import Mapping

from panel_gateway.config import ConfigError, DisplayIdentity, token_digest

SESSION_SECONDS = 365 * 86400
_TICKET = re.compile(r"p1\.([0-9a-f]{32})\.([0-9]{10})\.([0-9a-f]{64})")


class Pairing:
    def __init__(self, displays: Mapping[str, DisplayIdentity], manager: str, key: str) -> None:
        if not re.fullmatch("[0-9a-f]{64}", key):
            raise ConfigError("Pairing requires a 32-byte hexadecimal signing key")
        owners = [digest for digest, identity in displays.items() if identity.display_id == manager]
        if len(owners) != 1 or any(i.display_id.startswith("paired:") for i in displays.values()):
            raise ConfigError("Pairing requires a provisioned manager and a reserved paired: namespace")
        self._manager = owners[0]
        # Removing or rotating the manager also invalidates its delegated sessions.
        self._key = hmac.digest(bytes.fromhex(key), b"panel/display/v1/" + bytes.fromhex(self._manager), "sha256")
        self._code: str | None = None
        self._deadline = 0.0
        self._remaining = 0

    def manages(self, token: str) -> bool:
        return len(token) == 43 and hmac.compare_digest(self._manager, token_digest(token))

    def invite(self) -> str:
        self._code = f"{secrets.randbelow(1_000_000):06d}"
        self._deadline = time.monotonic() + 300
        self._remaining = 5
        return self._code

    def _sign(self, payload: str) -> str:
        return hmac.digest(self._key, payload.encode("ascii"), "sha256").hex()

    def redeem(self, code: str) -> str | None:
        # Check and consume without yielding on the ASGI event loop.
        if self._code is None or time.monotonic() >= self._deadline:
            self._code = None
            return None
        self._remaining -= 1
        valid = hmac.compare_digest(self._code, code)
        if valid or self._remaining == 0:
            self._code = None
        if not valid:
            return None
        payload = f"p1.{secrets.token_hex(16)}.{int(time.time()) + SESSION_SECONDS}"
        return f"{payload}.{self._sign(payload)}"

    def resolve(self, token: str) -> DisplayIdentity | None:
        match = _TICKET.fullmatch(token)
        if not match or not hmac.compare_digest(self._sign(token.rsplit(".", 1)[0]), match[3]):
            return None
        if int(match[2]) <= time.time():
            return None
        return DisplayIdentity("paired:" + match[1], "everyday")
