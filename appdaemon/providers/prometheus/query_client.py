"""A small read-only client for the Prometheus HTTP API.

It asks for the raw samples of the last seconds (a range selector in an instant query), not for "the
value now". Prometheus answers "now" with the last value for up to five minutes after the data has
stopped, and does not say how old it is. A raw sample carries the time it was collected at, so the
caller can tell a fresh value from an old one, and an unbroken row of values from one with holes.

Only a complete and well-formed answer is an answer. Everything else raises
:class:`PrometheusQueryError`, whose text never contains the address.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, List, Mapping, Tuple

import aiohttp

from providers.secrets import redact_url

logger = logging.getLogger(__name__)


class PrometheusQueryError(Exception):
    """Prometheus could not be asked, or its answer cannot be used."""


@dataclass(frozen=True)
class Series:
    """One time series: its labels, and its samples as ``(unix time, value)``, oldest first."""

    labels: Mapping[str, str]
    samples: Tuple[Tuple[float, float], ...]


class PrometheusQueryClient:
    def __init__(self, base_url: str, timeout_s: float = 10) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout_s = timeout_s

    async def recent_samples(self, selector: str, window_s: int) -> List[Series]:
        """Every sample of the last *window_s* seconds of the series that match *selector*.

        No matching series is an empty list, not an error.
        """
        try:
            answer = await self._get({"query": f"{selector}[{int(window_s)}s]"})
        except PrometheusQueryError:
            raise
        except Exception as exc:
            raise PrometheusQueryError(
                f"no answer ({type(exc).__name__}: {redact_url(exc, self._base_url)})"
            ) from exc
        found = self._series(answer)
        logger.debug("Prometheus: %d series for %s", len(found), selector)
        return found

    async def _get(self, params: dict) -> Any:
        timeout = aiohttp.ClientTimeout(total=self._timeout_s)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(
                f"{self._base_url}/api/v1/query", params=params, allow_redirects=False
            ) as response:
                if response.status != 200:
                    raise PrometheusQueryError(f"HTTP {response.status}")
                return await response.json()

    @staticmethod
    def _series(answer: Any) -> List[Series]:
        if not isinstance(answer, dict) or answer.get("status") != "success":
            raise PrometheusQueryError("the query was not successful")
        if answer.get("warnings"):
            raise PrometheusQueryError("the answer is not complete")
        try:
            data = answer["data"]
            if data["resultType"] != "matrix" or not isinstance(data["result"], list):
                raise ValueError("no list of series")
            return [
                Series(
                    labels={str(key): str(value) for key, value in row["metric"].items()},
                    samples=tuple((float(at), float(value)) for at, value in row["values"]),
                )
                for row in data["result"]
            ]
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise PrometheusQueryError(f"unexpected answer ({type(exc).__name__})") from exc
