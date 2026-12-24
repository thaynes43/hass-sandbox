"""The comparison of the Vestaboard models against a stand-in for OpenAI. Free, and always on."""

from __future__ import annotations

import asyncio
import io
import json
import subprocess
import sys
import urllib.error
from pathlib import Path
from typing import Any, Callable
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import vestaboard_ai_comparison as comparison
from vestaboard_ai_comparison import CANDIDATES, INSTALLED, MESSAGES, PICTURES, compare, from_output, load_drawings, page

TEXTS = [c for c in CANDIDATES if c.model != comparison.IMAGE_MODEL]
WISHES = {"message": MESSAGES[:5], "picture": PICTURES[:5]}
DUCK = next(d["rows"] for d in load_drawings() if d["name"] == "Duck")
FROG = next(d["rows"] for d in load_drawings() if d["name"] == "Frog")
USAGE = {"prompt_tokens": 1000, "completion_tokens": 2000, "completion_tokens_details": {"reasoning_tokens": 1500}}


def refused(status: int = 400) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("u", status, "No", {}, io.BytesIO(b"no such schema for sk-proj-ab***yz and test-key"))


class OpenAI:
    """*trouble* gets the kind of call (message, picture or look), the model and the effort, and may return an exception."""

    def __init__(self, trouble: Callable[[str, str, str], Any] = lambda *asked: None) -> None:
        self.trouble = trouble
        self.asked: list[tuple[str, str, str]] = []

    def __call__(self, req, timeout=None):
        body = json.loads(req.data)
        if "/moderations" in req.full_url:
            return io.BytesIO(json.dumps({"results": [{"flagged": False}] * len(body["input"])}).encode())
        form = json.dumps(body["response_format"])
        kind = "message" if '"messages"' in form else "picture" if '"pictures"' in form else "look"
        self.asked.append((kind, body["model"], body["reasoning_effort"]))
        failure = self.trouble(*self.asked[-1])
        if failure:
            raise failure
        answer: Any = {
            "message": {"unsuitable": False, "messages": [{"source": "", "text": "Hello", "border": "red"}]},
            "picture": {"unsuitable": False, "pictures": [
                {"title": name, "plan": "", "rows": rows} for name, rows in (("duck", DUCK), ("frog", FROG))]},
            "look": {"order": [2, 1], "clear": [1, 2]},
        }[kind]
        found = {"choices": [{"message": {"content": json.dumps(answer)}}], "usage": USAGE}
        return io.BytesIO(json.dumps(found).encode())


@pytest.fixture(autouse=True)
def _setup(monkeypatch):
    monkeypatch.setenv("OPENAPI_TOKEN", "test-key")
    monkeypatch.setattr(comparison, "PAUSE_S", 0)


def run(service: OpenAI, candidates=TEXTS, **limits: float) -> tuple[dict, float]:
    with patch("urllib.request.urlopen", service):
        return asyncio.run(compare(candidates, WISHES, **{"most": 6, **limits}))


def test_every_result_is_in_the_output_and_the_page_is_made_from_it(capsys):
    results, spent = run(OpenAI(), INSTALLED)
    output = capsys.readouterr().out
    # 1,000 tokens in at $2 and 2,000 out at $10, for a million. A picture is looked at as well, by a model for half of that.
    assert spent == pytest.approx(10 * 0.022 + 5 * 0.011)
    assert len(results) == 10 and all(result.works for result in results.values())
    assert from_output(f"2026-12-24T00:00:00Z {output}") == results, "also with the time that a log puts before a line"
    half = output[: output.index("RESULT", output.index("RESULT") + 1)]
    assert len(from_output(half)) == 1, "a run that was stopped keeps what it had"
    text = page(from_output(output), WISHES)
    assert text.count("HELLO") == 5 and text.count("data:image/png") == 10 and "3.30 ct" in text
    assert "not asked" not in text and "not asked" in page(from_output(half), WISHES)


def test_it_starts_with_the_two_installed_models_and_asks_for_nothing_twice():
    ai = OpenAI()
    results, _ = run(ai)
    assert ai.asked[:3] == [("message", "gpt-6.2-sol", "low"), ("picture", "gpt-6.2-sol", "low"), ("look", "gpt-6.1-terra", "low")]
    assert len([asked for asked in ai.asked if asked[0] != "look"]) == len(results) == len(TEXTS) * 5


@pytest.mark.parametrize("bad, asked", [("message", 1), ("picture", 2), ("look", 3)])
def test_it_ends_at_once_when_an_installed_model_does_not_work(capsys, bad, asked):
    ai = OpenAI(lambda kind, model, effort: refused() if kind == bad else None)
    run(ai)
    output = capsys.readouterr().out
    assert len(ai.asked) == asked
    stop = next(line for line in output.splitlines() if line.startswith("STOP"))
    assert "400 No; no such schema for (key) and (key)" in stop and "test-key" not in output and "sk-" not in output


def test_a_refused_model_is_not_asked_again_and_the_others_go_on():
    ai = OpenAI(lambda kind, model, effort: refused(404) if model == "gpt-6-luna" else None)
    results, _ = run(ai)
    assert sum(1 for asked in ai.asked if asked[1] == "gpt-6-luna") == 1
    assert sum(1 for kind, name, wish in results if name == "gpt-6.1-terra low" and kind == "message") == 5
    text = page(results, WISHES)
    assert "404 No" in text and text.count("<td>not asked") == 4


def test_three_failures_in_a_row_end_a_model(monkeypatch):
    ai = OpenAI(lambda kind, model, effort: TimeoutError() if model == "gpt-6-luna" else None)
    results, _ = run(ai)
    assert sum(1 for asked in ai.asked if asked[1] == "gpt-6-luna") == 3

    turn = iter([1, 1, 0, 1, 1])
    ai = OpenAI(lambda kind, model, effort: refused(429) if model == "gpt-6-luna" and next(turn) else None)
    run(ai)
    assert sum(1 for asked in ai.asked if asked[1] == "gpt-6-luna") == 5, "never three in a row"


def test_the_page_counts_what_was_usable(capsys):
    """Tom's measure: how reliably pictures come out right."""
    stripes, short = ["RRROOOYYYGGGBBBVVVWWWR"] * 6, ["R" * 21] * 6

    class Sloppy(OpenAI):
        def __call__(self, req, timeout=None):
            answer = json.loads(super().__call__(req, timeout).read())
            if self.asked and "choices" in answer:
                content = json.loads(answer["choices"][0]["message"]["content"])
                if "pictures" in content:
                    content["pictures"][0]["rows"] = stripes
                    content["pictures"].append({"title": "short", "plan": "", "rows": short})
                    content["pictures"].append({"title": "frog", "plan": "", "rows": DUCK})
                if "clear" in content:
                    content["clear"] = [1]
                answer["choices"][0]["message"]["content"] = json.dumps(content)
            return io.BytesIO(json.dumps(answer).encode())

    results, _ = run(Sloppy(), INSTALLED[1:])
    assert all((r.designs, r.usable, r.known) == (4, 2, False) for r in results.values())
    assert from_output(capsys.readouterr().out) == results
    text = page(results, WISHES)
    assert "<b>5 of 5</b><td>10 of 20<td>0 of 5" in text and "5 x only stripes" in text and "5 x row 1 is not 22 letters" in text


def test_the_limits_in_money_and_time():
    ai = OpenAI()
    most = 0.16
    results, spent = run(ai, most=most)
    assert 0 < spent <= most and len(results) < len(TEXTS) * 5
    assert any("the budget of the run is used up" in result.failed for result in results.values())
    ai = OpenAI()
    results, spent = run(ai, seconds=-1)
    assert ai.asked == [] and spent == 0
    asked = {"message": len(MESSAGES), "picture": len(PICTURES)}
    assert sum(c.worst * asked[c.kind] for c in TEXTS) < 4, "the whole run fits, so nothing is left out"


def test_a_check_asks_the_installed_model_for_six_pictures(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("RUN_VESTABOARD_AI_COMPARISON", "1")
    monkeypatch.setenv("VESTABOARD_AI_CHECK", "1")
    ai = OpenAI()
    with patch("urllib.request.urlopen", ai):
        assert comparison.main([]) == 0
    assert [asked[:2] for asked in ai.asked] == [("picture", "gpt-6.2-sol"), ("look", "gpt-6.1-terra")] * 6
    (tmp_path / "run.log").write_text(capsys.readouterr().out)
    assert comparison.main(["--page", str(tmp_path / "run.log"), str(tmp_path / "page.html")]) == 0
    text = (tmp_path / "page.html").read_text()
    assert "<b>6 of 6</b>" in text and "a giraffe" in text and "not asked" not in text and "Messages" not in text


def test_it_runs_without_pytest_from_any_folder_and_only_when_asked_to(tmp_path):
    (tmp_path / "pytest.py").write_text("raise ImportError('the image of AppDaemon has none')")
    done = subprocess.run(
        [sys.executable, comparison.__file__], cwd=tmp_path, env={"PYTHONPATH": str(tmp_path)}, capture_output=True, text=True, timeout=60)
    assert done.returncode == 2 and "This is paid" in done.stdout
