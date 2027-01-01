"""Which model writes and draws best for the Vestaboard, at what price and how fast.

PAID. Off unless RUN_VESTABOARD_AI_COMPARISON=1. It asks every candidate for the same messages or
pictures through the real apps. Every result is one line in the output as soon as it is there, so a stop
loses nothing that was paid for. The page with all results side by side is made from that output:

    cd appdaemon
    RUN_VESTABOARD_AI_COMPARISON=1 OPENAPI_TOKEN=... \\
        python -u tests/integration-tests/vestaboard_ai_comparison.py | tee run.log
    python tests/integration-tests/vestaboard_ai_comparison.py --page run.log comparison.html

It starts with one message and one picture from the two models that are installed, and ends there when one
of them does not work. A model that OpenAI refuses, or that fails three times in a row, is not asked again.
A wish is not sent when the worst case of what it can cost would pass VESTABOARD_AI_MAX_DOLLARS (default 4),
so a run never costs more. After VESTABOARD_AI_MAX_SECONDS (default 1050) nothing new is sent.

After a change of the instructions, VESTABOARD_AI_CHECK=1 asks only the installed model for the six pictures in
CHECK, for about 5 cents.

It needs the network, that key and Pillow (only for the candidate that reduces a photo-like image; it is
left out without Pillow). It touches neither Home Assistant nor the board. It runs without pytest, because
the image of AppDaemon has none. ``test_vestaboard_ai_comparison.py`` runs the same code against a
stand-in, free and always.
"""

from __future__ import annotations

import asyncio
import base64
import html
import io
import json
import os
import re
import statistics
import sys
import tempfile
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

mock_hass = MagicMock()
mock_hass.Hass = type("_MockHass", (), {"__init__": lambda self, *a, **kw: None})
sys.modules["hassapi"] = mock_hass

_ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(_ROOT), str(_ROOT / "apps")]

from providers.ai_providers.registry import build_image_provider, provider_config_from_appdaemon_args
from providers.ai_providers.prices import price
from providers.vestaboard.render import TILE_COLORS, render_png
from vestaboard_apps._shared.ai_maker import AiMaker
from vestaboard_apps._shared.ai_pictures import problem_of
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
# What was hardest in the first run: long legs, a trunk, a person, a ladder.
CHECK = ["a horse", "an elefant", "a giraffe", "a cow", "a soccer player", "a fire truck"]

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


#: The two that are installed. They go first.
INSTALLED = [
    Candidate("message", "gpt-6.2-sol", "low", 2000),
    Candidate("picture", "gpt-6.2-sol", "low", 5000),
]
#: The slow ones first, so that the last one to end is not one that started late.
CANDIDATES = [
    Candidate("picture", "gpt-6.1-terra", "high", 8000),
    Candidate("picture", "gpt-6.2-sol", "medium", 5000),
    Candidate("picture", "gpt-6.1-terra", "medium", 8000),
    INSTALLED[1],
    Candidate("picture", "gpt-6.1-terra", "low", 8000),
    Candidate("message", "gpt-6.1-terra", "low", 2000),
    INSTALLED[0],
    Candidate("message", "gpt-6-luna", "low", 2000),
    Candidate("picture", IMAGE_MODEL),
]


@dataclass
class Result:
    seconds: float = 0.0
    dollars: float = 0.0
    tokens: list[str] = field(default_factory=list)
    failed: str = ""
    status: int = 0  # of a request that OpenAI refused
    notes: list[str] = field(default_factory=list)  # what went wrong although there is a result
    problems: list[str] = field(default_factory=list)  # what the checks found wrong with a design
    made: list[dict] = field(default_factory=list)  # best first
    designs: int = 0  # how many the model wrote or drew
    usable: int = 0  # how many of them passed the checks of the app
    known: Any = None  # whether the second look would know the first one at once; None when it did not look

    @property
    def works(self) -> bool:
        return bool(self.made) and not self.notes


@dataclass
class Budget:
    most: float
    seconds: float = 1050
    spent: float = 0.0
    held: float = 0.0
    started: float = field(default_factory=time.monotonic)

    def hold(self, dollars: float) -> str:
        """Reserve *dollars* for a wish, or say why it is not asked."""
        if self.spent + self.held + dollars > self.most:
            return "the budget of the run is used up"
        if time.monotonic() - self.started > self.seconds:
            return "the time of the run is over"
        self.held += dollars
        return ""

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


def _clean(text: str) -> str:
    """Without the key. OpenAI repeats parts of one that it does not know."""
    return re.sub(r"\bsk-[^\s\"']+", "(key)", text.replace(os.environ.get("OPENAPI_TOKEN") or "sk-", "(key)"))[:400]


def _app(candidate: Candidate, result: Result) -> Any:
    """The real app with this candidate's models. What it costs is written into *result*."""
    cls = AiMessageGeneratorApp if candidate.kind == "message" else AiArtGeneratorApp
    app = cls.__new__(cls)
    app.name, app.args = "comparison", {"ai_provider_conf": candidate.conf}
    app.log = app.fire_event = app.listen_event = MagicMock()

    def log(text: str, level: str = "INFO") -> None:
        if level != "INFO":
            result.notes.append(_clean(text))

    async def run_in_executor(func, *args):
        return await asyncio.get_running_loop().run_in_executor(None, func, *args)

    def log_cost(answer: dict[str, Any]) -> None:
        meta = answer["_meta"]
        usage = meta["response"]["usage"] or {}
        thought = (usage.get("completion_tokens_details") or {}).get("reasoning_tokens", 0)
        result.tokens.append(f"{usage.get('prompt_tokens', 0)} in, {usage.get('completion_tokens', 0)} out ({thought} thinking)")

    app.run_in_executor, app.log_cost = run_in_executor, log_cost
    app.run_daily = MagicMock()
    app.create_task = lambda start: start.close()  # it saves nothing here, so there is no file to wait for
    app.initialize()
    app._open_store()
    app.log = log
    read_answer = app.read_answer

    def counted(answer: dict[str, Any], recent: list[str]) -> tuple[list[dict], list[str]]:
        good, problems = read_answer(answer, recent)
        result.designs += len(answer.get(f"{candidate.kind}s") or [])
        result.usable += len(good)
        result.problems += problems
        return good, problems

    app.read_answer = counted
    if candidate.kind == "picture":
        judge = app._judge

        def watched(*args: Any) -> dict[str, Any]:
            verdict = judge(*args)
            result.known = (verdict.get("order") or [0])[0] in (verdict.get("clear") or [])
            return verdict

        app._judge = watched
    app._spending = Meter(result)
    return app


def _reduced(path: Path) -> list[list[int]]:
    """An image as 6x22 tiles: the most common board color of each cell."""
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
        grid = _reduced(path)
        result.designs, problem = 1, problem_of(grid)
        if problem:
            result.problems, result.failed = [problem], problem
        else:
            result.usable, result.made = 1, [{"characters": grid, "title": "reduced image"}]


async def _one(candidate: Candidate, wish: str, budget: Budget) -> Result:
    result = Result()
    why_not = budget.hold(candidate.worst)
    if why_not:
        result.failed = f"not asked: {why_not}"
        return result
    started = time.monotonic()
    try:
        if candidate.model == IMAGE_MODEL:
            await asyncio.get_running_loop().run_in_executor(None, _image_model, wish, result)
        else:
            app = _app(candidate, result)
            first = await app.make(wish)
            result.made = [first, *(made for _, spares in app._spares.values() for made in spares)]
    except Exception as exc:
        result.failed = _clean(f"{type(exc).__name__}: {exc}")
        result.status = getattr(exc.__cause__, "status", None) or 0
    result.seconds = round(time.monotonic() - started, 1)
    budget.settle(candidate.worst, result.dollars)
    print("RESULT " + json.dumps(
        {"kind": candidate.kind, "candidate": candidate.name, "wish": wish, **vars(result)}, separators=(",", ":")), flush=True)
    return result


async def _all_of(candidate: Candidate, wishes: list[str], budget: Budget, results: dict) -> None:
    """One wish after the other, until the model turns out not to work."""
    in_a_row = 0
    for wish in wishes:
        key = (candidate.kind, candidate.name, wish)
        if key not in results:
            results[key] = await _one(candidate, wish, budget)
        result = results[key]
        if result.status in (400, 401, 403, 404) or result.failed.startswith("not asked"):
            print(f"END {candidate.name}: {result.failed}", flush=True)
            return
        # A topic that nobody may write about is meant to end without a result.
        in_a_row = in_a_row + 1 if not result.made and "not fit for the family" not in result.failed else 0
        if in_a_row == 3:
            print(f"END {candidate.name}: three failures in a row", flush=True)
            return
        if result.status == 429:
            await asyncio.sleep(PAUSE_S)


PAUSE_S = 20  # after "too many requests"


async def compare(
    candidates: list[Candidate], wishes: dict[str, list[str]], most: float, seconds: float = 1050
) -> tuple[dict, float]:
    """The results by kind, candidate and wish, and the dollars that they cost."""
    budget, results = Budget(most, seconds), {}
    for candidate in INSTALLED:
        if candidate in candidates:
            wish = wishes[candidate.kind][0]
            first = results[candidate.kind, candidate.name, wish] = await _one(candidate, wish, budget)
            if not first.works:
                print(f"STOP {candidate.kind} {candidate.name}: {first.failed or first.notes}", flush=True)
                return results, budget.spent
    lanes = asyncio.Semaphore(5)

    async def lane(candidate: Candidate) -> None:
        async with lanes:
            await _all_of(candidate, wishes[candidate.kind], budget, results)

    await asyncio.gather(*(lane(candidate) for candidate in candidates))
    print(f"SPENT ${budget.spent:.4f} in {time.monotonic() - budget.started:.0f} s", flush=True)
    return results, budget.spent


def from_output(text: str) -> dict:
    """The results as ``compare`` returns them, from what it printed."""
    results = {}
    for line in text.splitlines():
        _, mark, found = line.partition("RESULT {")
        if mark:
            fields = json.loads("{" + found)
            key = fields.pop("kind"), fields.pop("candidate"), fields.pop("wish")
            results[key] = Result(**fields)
    return results


def _image(grid: list[list[int]], width: int) -> str:
    return f'<img width="{width}" src="data:image/png;base64,{base64.b64encode(render_png(grid)).decode()}">'


def _cell(kind: str, result: Result) -> str:
    out = [f'<small>{result.seconds:.0f} s &middot; {result.dollars * 100:.2f} ct</small>']
    for trouble in filter(None, [result.failed, *result.notes]):
        out.append(f"<p class=bad>{html.escape(trouble)}</p>")
    for place, made in enumerate(result.made):
        if kind == "picture":
            out.append(_image(made["characters"], 250 if place == 0 else 120))
        else:
            source = f"<br><i>{html.escape(made['from'])}</i>" if made["from"] else ""
            out.append(f"<p class='{'first' if place == 0 else 'spare'}'>{html.escape(made['text'])}{source}</p>")
    return "".join(out)


def page(results: dict, wishes: dict[str, list[str]]) -> str:
    spent = sum(result.dollars for result in results.values())
    out = ["<!doctype html><meta charset=utf-8><title>Vestaboard AI comparison</title><style>body{font:14px sans-serif;margin:16px}"
           "td,th{border:1px solid #bbb;padding:6px;vertical-align:top;text-align:left}table{border-collapse:collapse;margin:0 0 32px}"
           "p{margin:6px 0;white-space:pre-line}.first{font-weight:bold}.spare{color:#666}.bad{color:#a00}img{display:block;margin:4px 0}</style>",
           f"<h1>Vestaboard AI comparison</h1><p>{date.today()}, ${spent:.2f} in all. The first result is what a child would see. "
           "The smaller ones below it are what \"another one\" would bring, for no further cost. The checks: 6 rows of 22, only letters that are tiles, at least 4 rows used, not one color, not mere stripes. \"Known at once\" is what the second look by an AI says of the first picture. Look at the pictures yourself.</p>"]
    for kind in ("picture", "message"):
        rows = [c for c in CANDIDATES if c.kind == kind and any((kind, c.name, wish) in results for wish in wishes[kind])]
        if not rows:
            continue
        out.append(f"<h2>{kind.title()}s</h2><table><tr><th>Candidate<th>Cost of one<th>Highest<th>Usual time<th>Longest<th>Wishes with something usable<th>Designs that passed the checks<th>Known at once"
                   "<th>What was wrong<th>Tokens of one wish")
        for c in rows:
            found = [results[kind, c.name, wish] for wish in wishes[kind] if (kind, c.name, wish) in results]
            asked = [r for r in found if r.dollars] or [Result()]
            looked = [r for r in found if r.known is not None]
            wrong = Counter(problem.split(": ", 1)[-1].split(":")[0].rstrip(".") for r in found for problem in r.problems)
            out.append(
                f"<tr><td>{c.name}<td>{statistics.mean(r.dollars for r in asked) * 100:.2f} ct<td>{max(r.dollars for r in asked) * 100:.2f} ct"
                f"<td>{statistics.median(r.seconds for r in asked):.0f} s<td>{max(r.seconds for r in asked):.0f} s"
                f"<td><b>{sum(1 for r in found if r.made)} of {len(wishes[kind])}</b><td>{sum(r.usable for r in found)} of {sum(r.designs for r in found)}"
                f"<td>{f'{sum(1 for r in looked if r.known)} of {len(looked)}' if looked else '-'}"
                f"<td>{html.escape('; '.join(f'{n} x {what}' for what, n in wrong.most_common(6))) or '-'}"
                f"<td>{'; '.join(asked[0].tokens)}")
        out.append("</table><table><tr><th>Wish" + "".join(f"<th>{c.name}" for c in rows))
        for wish in wishes[kind]:
            out.append(f"<tr><th>{html.escape(wish)}" + "".join(
                f"<td>{_cell(kind, results[kind, c.name, wish])}" if (kind, c.name, wish) in results else "<td>not asked"
                for c in rows))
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


def main(args: list[str]) -> int:
    if len(args) == 3 and args[0] == "--page":
        results = from_output(Path(args[1]).read_text(encoding="utf-8"))
        wishes = {kind: list(dict.fromkeys(wish for each, _, wish in results if each == kind)) for kind in WISHES}
        Path(args[2]).write_text(page(results, wishes), encoding="utf-8")
        return 0
    if os.environ.get("RUN_VESTABOARD_AI_COMPARISON") != "1":
        print("This is paid. Set RUN_VESTABOARD_AI_COMPARISON=1 to run it.")
        return 2
    check = os.environ.get("VESTABOARD_AI_CHECK") == "1"
    candidates, wishes = (INSTALLED[1:], {"picture": CHECK}) if check else (_chosen(), WISHES)
    results, _ = asyncio.run(compare(
        candidates, wishes, float(os.environ.get("VESTABOARD_AI_MAX_DOLLARS", "4")),
        float(os.environ.get("VESTABOARD_AI_MAX_SECONDS", "1050")),
    ))
    return 0 if len(results) > len(INSTALLED) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
