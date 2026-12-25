"""The one that asks the AI of OpenAI. It knows how to ask and what an answer cost, and nothing about a board."""

from __future__ import annotations

import json
from base64 import b64encode
from collections.abc import Mapping
from http.client import HTTPException
from typing import Any
from urllib.error import HTTPError

from boardkeeper.ai import Answer, Model, NoAnswer, Question, Refused
from boardkeeper.web import ask

#: The model or the way it is asked is not to be had. A wrong key or too many requests would stop another model too.
_ANOTHER = (400, 403, 404)


class OpenAI:
    def __init__(self, address: str, key: str) -> None:
        self.address, self.key = address.rstrip("/"), key

    def ask(self, model: Model, question: Question, tokens: int, seconds: float) -> Answer:
        task, form = question.task, {"type": "json_schema", "json_schema": {"name": "answer", "strict": True, "schema": question.form}}
        if not model.form:
            task += f"\n\nAnswer with one JSON object that follows this JSON schema:\n{json.dumps(question.form)}"
            form = {"type": "json_object"}
        about: list[dict[str, Any]] = [{"type": "text", "text": question.about}]
        if question.picture:
            url = f"data:image/png;base64,{b64encode(question.picture).decode()}"
            about.append({"type": "image_url", "image_url": {"url": url, "detail": "high"}})
        told = self._post("chat/completions", {
            "model": model.name, "messages": [{"role": "system", "content": task}, {"role": "user", "content": about}],
            "response_format": form, "max_completion_tokens": tokens, **({"reasoning_effort": model.effort} if model.effort else {}),
        }, seconds)  # fmt: skip
        dollars = _dollars(told.get("usage"), model)
        try:
            answer = json.loads(told["choices"][0]["message"]["content"])
        except (LookupError, TypeError, ValueError, RecursionError) as error:
            raise NoAnswer(f"{model.name} gave no answer that one can read") from error
        if not isinstance(answer, dict):
            raise NoAnswer(f"{model.name} gave {type(answer).__name__} for an answer")
        return Answer(answer, dollars)

    def unfit(self, texts: list[str], seconds: float) -> list[bool]:
        told = self._post("moderations", {"model": "omni-moderation-latest", "input": texts}, seconds)
        try:
            found = [result["flagged"] for result in told["results"]]
        except (LookupError, TypeError) as error:
            raise NoAnswer("nobody said whether it is fit") from error
        if len(found) != len(texts) or any(type(flag) is not bool for flag in found):
            raise NoAnswer("nobody said for each text whether it is fit")
        return found

    def _post(self, what: str, question: Mapping[str, Any], seconds: float) -> dict[str, Any]:
        try:
            told = ask(f"{self.address}/v1/{what}", self.key, question, seconds)
        except HTTPError as error:
            with error:
                if error.code >= 500:  # it may have begun with it
                    raise NoAnswer(f"{error.code} {error.reason}") from error
                raise Refused(f"{error.code} {error.reason}", error.code in _ANOTHER) from error
        except (OSError, HTTPException, ValueError, RecursionError) as error:
            raise NoAnswer(type(error).__name__) from error
        if not isinstance(told, dict):
            raise NoAnswer("that was no answer")
        return told


def _dollars(usage: Any, model: Model) -> float | None:
    """What it thought is part of what came out. The discount for what it knew already is left out, so this is never too low."""
    into, out = (usage.get(name) for name in ("prompt_tokens", "completion_tokens")) if isinstance(usage, dict) else (None, None)
    if type(into) is not int or type(out) is not int or min(into, out) < 0:
        return None
    return into * model.into + out * model.out
