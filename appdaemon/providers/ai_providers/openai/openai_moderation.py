"""OpenAI moderation: is a text fit for a family? Free, and separate from the model that writes."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass

from ..multimodal_text_provider import ExternalDataGenError
from ._chat_helpers import _safe_json

MODEL = "omni-moderation-latest"


@dataclass(frozen=True)
class OpenAIModerationConfig:
    api_key: str
    base_url: str = "https://api.openai.com"
    timeout_s: float = 10.0


class OpenAIModeration:
    def __init__(self, config: OpenAIModerationConfig):
        self._config = config

    def flagged(self, texts: list[str]) -> list[bool]:
        """Whether each text is flagged. Raises when the service gives no answer for every one."""
        if not texts:
            return []
        req = urllib.request.Request(
            url=f"{self._config.base_url.rstrip('/')}/v1/moderations",
            method="POST",
            data=_safe_json({"model": MODEL, "input": list(texts)}),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self._config.api_key}",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=float(self._config.timeout_s)) as resp:
                results = json.loads(resp.read().decode("utf-8"))["results"]
            found = [result["flagged"] for result in results]
        except urllib.error.HTTPError as e:
            raise ExternalDataGenError(f"openai moderation http error: {e.code} {e.reason}", status=e.code) from e
        except Exception as e:
            raise ExternalDataGenError(f"openai moderation failed: {e!r}") from e
        if len(found) != len(texts) or any(type(flag) is not bool for flag in found):
            raise ExternalDataGenError("openai moderation did not answer for every text")
        return found
