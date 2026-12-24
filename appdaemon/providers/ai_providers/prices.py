"""What the text models cost, so that an app can keep a limit in money."""

from __future__ import annotations

from typing import Any, Optional

#: Dollars for a million tokens in and out.
#: developers.openai.com/api/docs/pricing, read 24 December 2026.
DOLLARS_PER_MILLION: dict[str, tuple[float, float]] = {
    "gpt-6.3-astra": (8.0, 40.0),
    "gpt-6.2-sol": (2.0, 10.0),
    "gpt-6.1-terra": (1.0, 5.0),
    "gpt-6-luna": (0.10, 0.50),
    "gpt-5.2": (1.75, 14.0),
}


def price(model: str) -> tuple[float, float]:
    """Dollars for one token in and one out. A model that is not listed counts as the dearest."""
    into, out = DOLLARS_PER_MILLION.get(model) or max(DOLLARS_PER_MILLION.values())
    return into / 1e6, out / 1e6


def cost_of(answer: dict[str, Any]) -> Optional[float]:
    """Dollars for an answer, from the tokens that OpenAI reports in it. None when it reports none.

    Tokens spent on thinking are part of ``completion_tokens``. The discount for cached input is
    left out, so this is never too low.
    """
    meta = answer.get("_meta") or {}
    usage = (meta.get("response") or {}).get("usage") or {}
    tokens = usage.get("prompt_tokens"), usage.get("completion_tokens")
    if any(type(count) is not int or count < 0 for count in tokens):
        return None
    into, out = price(str(meta.get("model")))
    return tokens[0] * into + tokens[1] * out
