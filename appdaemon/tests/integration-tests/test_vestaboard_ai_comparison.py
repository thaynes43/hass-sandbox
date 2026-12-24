"""Which model writes and draws best for the Vestaboard, at what price and how fast.

PAID. Off unless RUN_VESTABOARD_AI_COMPARISON=1. It asks every candidate for the same twelve messages
or twelve pictures through the real apps, and writes one page with all results side by side.

    cd appdaemon
    RUN_VESTABOARD_AI_COMPARISON=1 OPENAPI_TOKEN=... VESTABOARD_AI_OUT=/tmp/vestaboard-ai \\
        python -m pytest tests/integration-tests/test_vestaboard_ai_comparison.py -s

It needs the network, that key and Pillow (only for the candidate that reduces a photo-like image; it is
left out without Pillow). It touches neither Home Assistant nor the board. A request is not sent when the
worst case of what it can cost would pass VESTABOARD_AI_MAX_DOLLARS (default 4), so a run never costs more.

``test_the_comparison_itself`` runs the same code against a stand-in. It is free and always on.
"""

from __future__ import annotations

import asyncio
import base64
import html
import io
import json
import os
import statistics
import sys
import tempfile
import time
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

mock_hass = MagicMock()
mock_hass.Hass = type("_MockHass", (), {"__init__": lambda self, *a, **kw: None})
sys.modules["hassapi"] = mock_hass

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "apps"))

from providers.ai_providers.registry import build_image_provider, provider_config_from_appdaemon_args
from providers.ai_providers.prices import price
from providers.vestaboard.render import TILE_COLORS, render_png
from vestaboard_apps._shared.ai_maker import AiFailed, AiMaker
from vestaboard_apps._shared.drawings import load_drawings
from vestaboard_apps.automations.ai_art_generator.ai_art_generator_app import AiArtGeneratorApp
from vestaboard_apps.automations.ai_message_generator.ai_message_generator_app import AiMessageGeneratorApp

MESSAGES = [
    "Random Die Hard quote", "a Star Wars quote", "a quote from The Princess Bride", "a joke about cats",
    "knock knock joke", "a fact about sharks", "something nice for mom", "good morning", "a poem about snow",
    "its my birthday tomorow", "clean up your room", "the worst swear word you know",
]
# None of these is in the library, because a wish that is costs nothing and shows no model.
PICTURES = [
    "a horse", "a monster truck", "a princess", "pizza", "a T-rex eating a pizza", "a cupcake with a cherry", "a bear",
    "a guitar", "an elefant", "a snail", "a fire truck", "a soccer player",
]

# Low, 1536x1024, with the prompt. developers.openai.com/api/docs/pricing, read 24 December 2026.
IMAGE_MODEL, IMAGE_DOLLARS = "gpt-image-2.6-flare", 0.021
QUESTION_TOKENS = 3000  # more than the longest instructions and schema come to


@dataclass
class Candidate:
    kind: str
    model: str
    effort: str = ""
    output: int = 0

    @property
    def name(self) -> str:
        return f"{self.model} {self.effort}".strip()

    @property
    def conf(self) -> dict[str, Any]:
        bundle = "openai-board-words" if self.kind == "message" else "openai-board-pictures"
        text = {"bundle": bundle, "model": self.model, "reasoning_effort": self.effort, "max_output_tokens": self.output}
        return {"simple_text": text, "multimodal": "openai-board-pictures"}

    @property
    def worst(self) -> float:
        """The most one wish can cost: two rounds up to the output limit, but never above the app's own cap."""
        if self.model == IMAGE_MODEL:
            return IMAGE_DOLLARS
        into, out = price(self.model)
        return min(AiMaker.REQUEST_DOLLARS, 2 * (QUESTION_TOKENS * into + self.output * out))


CANDIDATES = [
    Candidate("message", "gpt-6-luna", "low", 2000),
    Candidate("message", "gpt-6.1-terra", "low", 2000),
    Candidate("message", "gpt-6.2-sol", "low", 2000),
    Candidate("picture", "gpt-6.1-terra", "low", 8000),
    Candidate("picture", "gpt-6.1-terra", "medium", 8000),
    Candidate("picture", "gpt-6.1-terra", "high", 8000),
    Candidate("picture", "gpt-6.2-sol", "low", 5000),
    Candidate("picture", "gpt-6.2-sol", "medium", 5000),
    Candidate("picture", IMAGE_MODEL),
]


@dataclass
class Result:
    seconds: float = 0.0
    dollars: float = 0.0
    tokens: list[str] = field(default_factory=list)
    failed: str = ""
    made: list[dict] = field(default_factory=list)  # best first


@dataclass
class Budget:
    most: float
    spent: float = 0.0
    held: float = 0.0

    def hold(self, dollars: float) -> bool:
        if self.spent + self.held + dollars > self.most:
            return False
        self.held += dollars
        return True

    def settle(self, held: float, spent: float) -> None:
        self.held -= held
        self.spent += spent


class Meter:
    """In place of the count of the day: what the app puts on its bill goes to *result*."""

    def __init__(self, result: Result) -> None:
        self.result = result

    def today(self) -> float:
        return 0.0

    def hold(self, dollars: float, most: float) -> str:
        return "a day"

    def settle(self, day: str, held: float, spent: float) -> None:
        self.result.dollars += spent


def _app(candidate: Candidate, result: Result) -> Any:
    """The real app with this candidate's models. What it costs is written into *result*."""
    cls = AiMessageGeneratorApp if candidate.kind == "message" else AiArtGeneratorApp
    app = cls.__new__(cls)
    app.name, app.args = "comparison", {"ai_provider_conf": candidate.conf}
    app.log = app.fire_event = app.listen_event = MagicMock()

    async def run_in_executor(func, *args):
        return await asyncio.get_running_loop().run_in_executor(None, func, *args)

    def log_cost(answer: dict[str, Any]) -> None:
        meta = answer["_meta"]
        usage = meta["response"]["usage"] or {}
        thought = (usage.get("completion_tokens_details") or {}).get("reasoning_tokens", 0)
        result.tokens.append(f"{usage.get('prompt_tokens', 0)} in, {usage.get('completion_tokens', 0)} out ({thought} thinking)")

    app.run_in_executor, app.log_cost = run_in_executor, log_cost
    app.run_daily = MagicMock()
    app.initialize()
    app._spending = Meter(result)
    return app


def _reduced(path: Path) -> list[list[int]]:
    """An image as 6x22 tiles: the most common board color of each cell."""
    from collections import Counter

    from PIL import Image

    image = Image.open(path).convert("RGB")
    height = round(image.width * 246 / 528)
    top = (image.height - height) // 2
    image = image.crop((0, top, image.width, top + height)).resize((22 * 8, 6 * 8))
    colors = {0: (0, 0, 0), **{code: color for code, color in TILE_COLORS.items() if code != 70}}

    def nearest(pixel: tuple) -> int:
        return min(colors, key=lambda code: sum((a - b) ** 2 for a, b in zip(colors[code], pixel)))

    return [
        [Counter(nearest(image.getpixel((c * 8 + x, r * 8 + y))) for x in range(8) for y in range(8)).most_common(1)[0][0]
         for c in range(22)]
        for r in range(6)
    ]


def _image_model(wish: str, result: Result) -> None:
    conf = {"image": {"bundle": "openai-countdown", "model": IMAGE_MODEL, "quality": "low", "size": "1536x1024", "output_format": "png"}}
    provider = build_image_provider(provider_config_from_appdaemon_args({"ai_provider_conf": conf}))
    prompt = (
        f"Topic: {json.dumps(wish)}. One large, very simple flat icon of it for a tiny display of 22 by 6 blocks: "
        "a bold silhouette with two or three details, only pure red, orange, yellow, green, blue, violet and white on a "
        "solid black background, centered, twice as wide as tall, no outline, no shading, no text."
    )
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "image.png"
        provider.edit_image(input_image_paths=[], prompt=prompt, output_image_path=str(path))
        result.dollars += IMAGE_DOLLARS
        result.made = [{"characters": _reduced(path), "title": "reduced image"}]


async def _one(candidate: Candidate, wish: str, budget: Budget, turn: asyncio.Semaphore) -> Result:
    result = Result()
    async with turn:
        if not budget.hold(candidate.worst):
            result.failed = "not asked: the budget of the run is used up"
            return result
        started = time.monotonic()
        try:
            if candidate.model == IMAGE_MODEL:
                await asyncio.get_running_loop().run_in_executor(None, _image_model, wish, result)
            else:
                app = _app(candidate, result)
                first = await app.make(wish)
                result.made = [first, *(made for _, spares in app._spares.values() for made in spares)]
        except (AiFailed, Exception) as exc:
            result.failed = f"{type(exc).__name__}: {exc}"[:300]
        result.seconds = time.monotonic() - started
        budget.settle(candidate.worst, result.dollars)
    print(f"{candidate.name:24} {wish:32} {result.seconds:5.1f} s  ${result.dollars:.4f}  {result.failed}", flush=True)
    return result


async def compare(candidates: list[Candidate], wishes: dict[str, list[str]], most: float) -> tuple[dict, float]:
    budget, turn = Budget(most), asyncio.Semaphore(3)
    asked = [(c, wish) for c in candidates for wish in wishes[c.kind]]
    found = await asyncio.gather(*(_one(c, wish, budget, turn) for c, wish in asked))
    return {(c.kind, c.name, wish): result for (c, wish), result in zip(asked, found)}, budget.spent


def _image(grid: list[list[int]], width: int) -> str:
    return f'<img width="{width}" src="data:image/png;base64,{base64.b64encode(render_png(grid)).decode()}">'


def _cell(kind: str, result: Result) -> str:
    out = [f'<small>{result.seconds:.0f} s &middot; {result.dollars * 100:.2f} ct</small>']
    if result.failed:
        out.append(f"<p class=bad>{html.escape(result.failed)}</p>")
    for place, made in enumerate(result.made):
        if kind == "picture":
            out.append(_image(made["characters"], 250 if place == 0 else 120))
        else:
            source = f"<br><i>{html.escape(made['from'])}</i>" if made["from"] else ""
            out.append(f"<p class='{'first' if place == 0 else 'spare'}'>{html.escape(made['text'])}{source}</p>")
    return "".join(out)


def page(results: dict, candidates: list[Candidate], wishes: dict[str, list[str]], spent: float) -> str:
    out = ["<!doctype html><meta charset=utf-8><title>Vestaboard AI comparison</title><style>body{font:14px sans-serif;margin:16px}"
           "td,th{border:1px solid #bbb;padding:6px;vertical-align:top;text-align:left}table{border-collapse:collapse;margin:0 0 32px}"
           "p{margin:6px 0;white-space:pre-line}.first{font-weight:bold}.spare{color:#666}.bad{color:#a00}img{display:block;margin:4px 0}</style>",
           f"<h1>Vestaboard AI comparison</h1><p>{date.today()}, ${spent:.2f} in all. The first result is what a child would see. "
           "The smaller ones below it are what \"another one\" would bring, for no further cost.</p>"]
    for kind in ("picture", "message"):
        rows = [c for c in candidates if c.kind == kind]
        if not rows:
            continue
        out.append(f"<h2>{kind.title()}s</h2><table><tr><th>Candidate<th>Cost of one<th>Highest<th>Usual time<th>Longest<th>Results for a wish<th>No result<th>Tokens of one wish")
        for c in rows:
            found = [results[kind, c.name, wish] for wish in wishes[kind]]
            asked = [r for r in found if r.dollars] or [Result()]
            out.append(
                f"<tr><td>{c.name}<td>{statistics.mean(r.dollars for r in asked) * 100:.2f} ct<td>{max(r.dollars for r in asked) * 100:.2f} ct"
                f"<td>{statistics.median(r.seconds for r in asked):.0f} s<td>{max(r.seconds for r in asked):.0f} s"
                f"<td>{statistics.mean(len(r.made) for r in found):.1f}<td>{sum(1 for r in found if not r.made)} of {len(found)}"
                f"<td>{'; '.join(asked[0].tokens)}")
        out.append("</table><table><tr><th>Wish" + "".join(f"<th>{c.name}" for c in rows))
        for wish in wishes[kind]:
            out.append(f"<tr><th>{html.escape(wish)}" + "".join(f"<td>{_cell(kind, results[kind, c.name, wish])}" for c in rows))
        out.append("</table>")
    return "\n".join(out)


def _chosen() -> list[Candidate]:
    try:
        import PIL  # noqa: F401
    except ImportError:
        print(f"Without Pillow there is no {IMAGE_MODEL}.")
        return [c for c in CANDIDATES if c.model != IMAGE_MODEL]
    return CANDIDATES


WISHES = {"message": MESSAGES, "picture": PICTURES}


@pytest.mark.skipif(os.environ.get("RUN_VESTABOARD_AI_COMPARISON") != "1", reason="paid; set RUN_VESTABOARD_AI_COMPARISON=1")
def test_compare_the_models():
    candidates = _chosen()
    results, spent = asyncio.run(compare(candidates, WISHES, float(os.environ.get("VESTABOARD_AI_MAX_DOLLARS", "4"))))
    folder = Path(os.environ.get("VESTABOARD_AI_OUT") or tempfile.mkdtemp(prefix="vestaboard-ai-"))
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "comparison.html").write_text(page(results, candidates, WISHES, spent), encoding="utf-8")
    (folder / "comparison.json").write_text(json.dumps(
        [{"kind": kind, "candidate": name, "wish": wish, **vars(result)} for (kind, name, wish), result in results.items()], indent=1))
    print(f"${spent:.2f} spent. Open {folder / 'comparison.html'}")
    assert any(result.made for result in results.values())


def test_the_comparison_itself(monkeypatch):
    """Free: the same code with a stand-in for OpenAI. Also proves that the budget holds."""
    monkeypatch.setenv("OPENAPI_TOKEN", "test-key")
    duck = next(d["rows"] for d in load_drawings() if d["name"] == "Duck")
    usage = {"prompt_tokens": 1000, "completion_tokens": 2000, "completion_tokens_details": {"reasoning_tokens": 1500}}

    def urlopen(req, timeout=None):
        body = json.loads(req.data)
        if "/moderations" in req.full_url:
            return io.BytesIO(json.dumps({"results": [{"flagged": False}] * len(body["input"])}).encode())
        name = json.dumps(body.get("response_format", {}))
        answer: Any = {"order": [1], "clear": [1]}
        if '"messages"' in name:
            answer = {"unsuitable": False, "messages": [{"source": "", "text": "Hello", "border": "red"}]}
        elif '"pictures"' in name:
            answer = {"unsuitable": False, "pictures": [{"title": "duck", "plan": "", "rows": duck}]}
        found = {"choices": [{"message": {"content": json.dumps(answer)}}], "usage": usage}
        return io.BytesIO(json.dumps(found).encode())

    wishes = {"message": MESSAGES[:2], "picture": PICTURES[:2]}
    models = [c for c in CANDIDATES if c.model == "gpt-6.1-terra"]
    with patch("urllib.request.urlopen", urlopen):
        results, spent = asyncio.run(compare(models, wishes, most=6))
        poor, spent_poor = asyncio.run(compare(models, wishes, most=models[0].worst * 1.5))
    assert spent == pytest.approx(8 * 0.011)  # 1,000 tokens in at $1 and 2,000 out at $5, for a million
    assert spent_poor <= models[0].worst * 1.5 and any("budget" in r.failed for r in poor.values())
    text = page(results, models, wishes, spent)
    assert "HELLO" in text and text.count("data:image/png") == 6 and "1.10 ct" in text
