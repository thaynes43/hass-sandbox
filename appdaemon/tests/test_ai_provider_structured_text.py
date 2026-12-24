"""Strict answers, reasoning effort and moderation, as each service is asked for them. No network."""

from __future__ import annotations

import io
import json
import urllib.error
from unittest.mock import patch

import pytest

from providers.ai_providers.model_settings import loader
from providers.ai_providers.multimodal_text_provider import ExternalDataGenError
from providers.ai_providers.prices import cost_of
from providers.ai_providers.registry import (
    build_multimodal_text_provider,
    build_simple_text_provider,
    moderation_from_appdaemon_args,
    multimodal_text_config_from_appdaemon_args,
    simple_text_config_from_appdaemon_args,
)

SCHEMA = {"type": "object", "additionalProperties": False, "required": ["a"], "properties": {"a": {"type": "string"}}}


@pytest.fixture(autouse=True)
def _keys(monkeypatch):
    monkeypatch.setenv("OPENAPI_TOKEN", "test-key")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("OLLAMA_URL", "http://ollama.test")
    loader.clear_cache()
    yield
    loader.clear_cache()


def _ask(ref: str, answer: dict, **kwargs) -> tuple[dict, dict]:
    asked = {}

    def urlopen(req, timeout=None):
        asked.update(json.loads(req.data), timeout=timeout)
        return io.BytesIO(json.dumps(answer).encode())

    provider = build_simple_text_provider(simple_text_config_from_appdaemon_args({"ai_provider_conf": {"simple_text": ref}}))
    with patch("urllib.request.urlopen", urlopen):
        result = provider.generate_from_text(input_text="typed", instructions="rules", **kwargs)
    return asked, result


OPENAI = {"choices": [{"message": {"content": '{"a": "b"}'}}], "usage": {"total_tokens": 9}}


def test_openai_gets_the_schema_the_effort_and_two_roles():
    asked, result = _ask("openai-board-words", OPENAI, response_schema=SCHEMA)
    assert asked["messages"] == [{"role": "system", "content": "rules"}, {"role": "user", "content": "typed"}]
    assert asked["response_format"] == {"type": "json_schema", "json_schema": {"name": "answer", "strict": True, "schema": SCHEMA}}
    assert (asked["model"], asked["reasoning_effort"], asked["max_completion_tokens"]) == ("gpt-6.1-terra", "low", 2000)
    assert result["a"] == "b" and result["_meta"]["response"]["usage"] == {"total_tokens": 9}


def test_an_app_that_asks_the_old_way_sends_what_it_always_sent():
    asked, _ = _ask("openai-default", OPENAI, expected_keys=["a"])
    assert asked["response_format"] == {"type": "json_object"} and "reasoning_effort" not in asked
    assert [part["text"] for part in asked["messages"][1]["content"]][1] == "\n\nINPUT:\ntyped"


def test_gemini_and_ollama_take_the_same_schema():
    asked, _ = _ask("gemini-default", {"candidates": [{"content": {"parts": [{"text": '{"a": "b"}'}]}}]}, response_schema=SCHEMA)
    assert asked["generationConfig"]["responseJsonSchema"] == SCHEMA and "responseSchema" not in asked["generationConfig"]
    assert asked["systemInstruction"]["parts"][0]["text"] == "rules" and asked["contents"] == [{"parts": [{"text": "typed"}]}]
    ollama = next(ref for ref in loader.load_provider_settings("ollama").bundles)
    asked, _ = _ask(ollama, {"message": {"content": '{"a": "b"}'}, "done": True}, response_schema=SCHEMA)
    assert asked["format"] == SCHEMA and asked["messages"][0] == {"role": "system", "content": "rules"}


def test_a_refused_request_carries_its_status_and_a_timeout_has_none():
    for failure, status in ((urllib.error.HTTPError("u", 429, "slow", {}, io.BytesIO(b"")), 429), (TimeoutError(), None)):
        provider = build_simple_text_provider(
            simple_text_config_from_appdaemon_args({"ai_provider_conf": {"simple_text": "openai-board-words"}}))
        with patch("urllib.request.urlopen", side_effect=failure), pytest.raises(ExternalDataGenError) as caught:
            provider.generate_from_text(input_text="x", instructions="y")
        assert caught.value.status == status


def test_the_bundle_for_pictures_also_looks_at_them(tmp_path):
    image = tmp_path / "p.png"
    image.write_bytes(b"png")
    asked = {}

    def urlopen(req, timeout=None):
        asked.update(json.loads(req.data))
        return io.BytesIO(json.dumps(OPENAI).encode())

    conf = {"ai_provider_conf": {"multimodal": "openai-board-pictures"}}
    with patch("urllib.request.urlopen", urlopen):
        build_multimodal_text_provider(multimodal_text_config_from_appdaemon_args(conf)).generate_from_image(
            input_image_path=str(image), instructions="look")
    assert (asked["model"], asked["reasoning_effort"]) == ("gpt-6.1-terra", "low")


def _moderation():
    return moderation_from_appdaemon_args({"ai_provider_conf": {"simple_text": "openai-board-words"}})


def test_moderation_answers_for_every_text():
    asked = {}

    def urlopen(req, timeout=None):
        asked.update(json.loads(req.data))
        return io.BytesIO(b'{"results": [{"flagged": false}, {"flagged": true}]}')

    with patch("urllib.request.urlopen", urlopen):
        assert _moderation().flagged(["a", "b"]) == [False, True]
    assert asked == {"model": "omni-moderation-latest", "input": ["a", "b"]}


@pytest.mark.parametrize("body", [b'{"results": [{"flagged": false}]}', b"{}", b"no json", b'{"results": [{"flagged": 0}, {"flagged": 0}]}'])
def test_moderation_never_passes_a_text_it_did_not_judge(body):
    with patch("urllib.request.urlopen", lambda *a, **kw: io.BytesIO(body)), pytest.raises(ExternalDataGenError):
        _moderation().flagged(["a", "b"])


def test_only_openai_has_a_moderation_here():
    assert moderation_from_appdaemon_args({"ai_provider_conf": {"simple_text": "gemini-default"}}) is None


@pytest.mark.parametrize("model, usage, dollars", [
    ("gpt-6.1-terra", {"prompt_tokens": 1000, "completion_tokens": 2000}, 0.011),
    ("gpt-9-unheard-of", {"prompt_tokens": 1000, "completion_tokens": 2000}, 0.088),
    ("gpt-6.1-terra", {"prompt_tokens": 1000}, None),
    ("gpt-6.1-terra", None, None),
])
def test_what_an_answer_cost(model, usage, dollars):
    answer = {"_meta": {"model": model, "response": {"usage": usage}}}
    assert cost_of(answer) == (dollars and pytest.approx(dollars)), "a model without a price counts as the dearest"
