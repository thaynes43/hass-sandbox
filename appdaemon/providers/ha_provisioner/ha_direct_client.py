"""HaDirectClient: what Home Assistant says right now, and whether it took a service call.

An app normally reads states from AppDaemon's own copy and calls services over AppDaemon's
connection. When that connection is down the copy is old without a sign of it, and a call goes
nowhere without an error. That is fine for a card, and not for a decision to cut the power of a
server. This client asks Home Assistant itself, every time, with a time limit, and raises when there
is no answer.
"""

from __future__ import annotations

from typing import Any, Optional

import aiohttp

from providers.secrets import redact_url

from .ha_rest_client import HaRestClient


class HaDirectError(Exception):
    """Home Assistant did not answer, or refused. The text never contains the address or the token."""


class HaDirectClient:
    def __init__(self, ha_url: str, ha_token_env: str, timeout_s: float = 10) -> None:
        from providers.secrets import resolve_secret

        self._url = ha_url
        self._token = resolve_secret(ha_token_env)
        self._timeout_s = timeout_s

    async def get_state(self, entity_id: str) -> Optional[dict]:
        """The state object of *entity_id*, or None when Home Assistant has no such entity."""
        try:
            state = await self._ask("get", f"/api/states/{entity_id}")
        except aiohttp.ClientResponseError as exc:
            # A 404 that is not JSON comes from something in between, not from Home Assistant.
            if exc.status == 404 and not isinstance(exc, aiohttp.ContentTypeError):
                return None
            raise self._error(exc) from exc
        except Exception as exc:
            raise self._error(exc) from exc
        if not isinstance(state, dict) or "state" not in state:
            raise HaDirectError("unexpected answer")
        return state

    async def call_service(self, service: str, **data: Any) -> None:
        """Call *service* (``"switch/turn_on"``) and wait until Home Assistant has done it.

        Home Assistant also says yes when the entity is missing or unavailable, and then does
        nothing. A caller that must be sure reads the state afterwards.
        """
        try:
            await self._ask("post", f"/api/services/{service}", json=data)
        except Exception as exc:
            raise self._error(exc) from exc

    async def _ask(self, method: str, path: str, **kwargs: Any) -> Any:
        timeout = aiohttp.ClientTimeout(total=self._timeout_s)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            return await getattr(HaRestClient(self._url, self._token, session=session), method)(path, **kwargs)

    def _error(self, exc: Exception) -> HaDirectError:
        if isinstance(exc, aiohttp.ClientResponseError):
            return HaDirectError(f"HTTP {exc.status}")
        return HaDirectError(f"{type(exc).__name__}: {redact_url(exc, self._url)}")
