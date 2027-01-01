"""What the two AI apps share: one request from the wish to a result that can be shown.

The order is always the cheapest first: a hand-made drawing that is what was asked for,
then a result left over from an earlier answer, and only then a paid request. Every paid
answer brings several results, so "another one" is mostly free and immediate.

A result is a dict with ``characters`` (the grid) and ``title``, and for a message also
``text``, ``border`` and ``from``. When there is none, ``AiFailed`` says why in one of
``REASONS``. Nothing else ever stands in for a result.
"""

from __future__ import annotations

import asyncio
import json
import math
import random
import time
from dataclasses import replace
from datetime import date
from datetime import time as clock
from typing import Any, Callable, Optional
from weakref import WeakValueDictionary

from providers.ai_providers.multimodal_text_provider import ExternalDataGenError
from providers.file_worker import FileWorker, StorageStuck
from providers.late_start import LateStart

from vestaboard_apps._shared.ai_spending import AiSpending, Bill
from vestaboard_apps._shared.ai_store import AiStore, clean_idea, idea_id
from vestaboard_apps._shared.base import VestaboardAutomation
from vestaboard_apps._shared.template_resolver import resolve_entities

REASONS = {
    "limit": "today's limit is used up, and there is a new one at midnight",
    "unsuitable": "the topic or every result is not fit for the family",
    "unfit": "nothing the AI made fits the board",
    "down": "the AI did not answer",
    "off": "no AI is set up",
    "busy": "two others are being made",
}


_CONTROLLER = "sensor.vestaboard_controller_status"


class AiFailed(Exception):
    log_level = "WARNING"  # it was foreseen, and somebody is told why

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(f"{REASONS[reason]}{': ' if detail else ''}{detail}")
        self.reason = reason


class AiStopped(Exception):
    """Somebody cancelled the request."""


class _NoRoom(Exception):
    """What is left of the request's money does not cover another answer."""


#: Whoever asks for this wants no picture of a surprise. The AI may choose.
_SURPRISES = {idea_id(words) for words in ("a surprise", "AI surprise", "surprise", "surprise me")}


class AiMaker(VestaboardAutomation):
    #: "message" or "picture": how the controller and the panel call what this app makes.
    kind: str = ""

    #: Paid requests in a day, for people and for the automation. YAML can change both.
    DAILY_LIMIT: int = 0
    DAILY_LIMIT_BY_ITSELF: int = 0

    #: The most one request can cost, whatever happens, and what all AI apps together spend in a day.
    REQUEST_DOLLARS = 0.05
    DAILY_DOLLARS = 1.50
    #: An answer with less room than this is not worth asking for.
    _LEAST_TOKENS = 800

    #: The whole request in seconds. The panel waits a little longer than this.
    BUDGET_S = 70
    #: A round needs at least this much of it, and this much stays for what comes after the answer.
    _ROUND_S = 20
    _AFTER_S = 8
    #: The files are small, and somebody waits. A share that takes longer than this has stopped.
    _FILE_S = 10
    #: Requests at a time that somebody waits for, and with those that were cancelled.
    _AT_ONCE = 2
    _AT_ONCE_WITH_CANCELLED = 4
    _MAX_SPARE_TOPICS = 40
    #: After a drawing was shown, the same wish means "another one" for this long.
    _SAME_WISH_S = 1800

    # ------------------------------------------------------------ to override

    def instructions(self) -> str:
        raise NotImplementedError

    schema: dict[str, Any] = {}

    def read_answer(self, answer: dict[str, Any], recent: list[str]) -> tuple[list[dict], list[str]]:
        """What the answer holds that the board can show, and what is wrong with the rest."""
        raise NotImplementedError

    def ready_made(self, topic: str) -> Optional[dict]:
        """Something that needs no AI because it is just what was asked for."""
        return None

    def dollars_after(self) -> float:
        """What has to stay unspent for ``best_first``."""
        return 0.0

    async def best_first(self, topic: str, results: list[dict], left_s: float, bill: Bill) -> list[dict]:
        return results

    def words_of(self, result: dict) -> str:
        """The text of a result that has to pass moderation."""
        return ""

    def topics(self) -> list[tuple[str, list[dict]]]:
        """The topics of the app's own list, each with the entities it is about."""
        return []

    #: The topic when nobody named one and there is no list, and for "AI surprise".
    any_topic: str = ""

    # -------------------------------------------------------------- lifecycle

    def register_with_controller(self) -> None:
        # As they are in the YAML. The settings that the card and the panel change are merged into
        # ``self.args`` later, and nobody may raise a limit or change the model that way.
        self._settings = dict(self.args or {})
        self._files = FileWorker(self._FILE_S)
        self._spending = AiSpending(
            self._settings.get("ai_spending_path"), lambda text, level: self.log(text, level=level)
        )
        self._spares: dict[str, tuple[date, list[dict]]] = {}
        self._drawn: dict[str, float] = {}
        self._working: set[str] = set()
        self._stopped: set[str] = set()
        self._topics_at_work: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
        # The controller sends its settings and requests only to an app that has registered. Until then the
        # panel answers for it that there is no such app.
        self._late = LateStart(self)
        self._late.when_read(self._open_store, self._take_part)

    def _open_store(self) -> None:
        self._store = AiStore(self._settings.get("ai_state_path"), lambda text, level: self.log(text, level=level))

    def _take_part(self, _: None) -> None:
        super().register_with_controller()
        self._event_handles.append(self.listen_event(self._on_ai_event, "vb_auto_ai"))
        self.run_daily(self._on_new_day, clock(0, 0, 5))
        self.log(
            f"AI {self.kind} ready: {self._limit(False)} requests a day for people "
            f"({self._store.used(False)} used), {self._limit(True)} for the automation "
            f"({self._store.used(True)} used), ${self._spending.today():.2f} of ${self._daily_dollars():.2f} "
            f"spent by all AI apps today, {len(self._store.ideas)} saved ideas",
            level="INFO",
        )

    def _fire_register_event(self) -> None:
        super()._fire_register_event()
        self._tell_desk()

    def _limit(self, by_itself: bool) -> int:
        name, default = (
            ("daily_limit_by_itself", self.DAILY_LIMIT_BY_ITSELF) if by_itself else ("daily_limit", self.DAILY_LIMIT)
        )
        value = self._settings.get(name, default)
        return value if type(value) is int and value >= 0 else default

    def _daily_dollars(self) -> float:
        value = self._settings.get("daily_dollars", self.DAILY_DOLLARS)
        return float(value) if type(value) in (int, float) and 0 <= value < math.inf else self.DAILY_DOLLARS

    def _on_new_day(self, kwargs: dict) -> None:
        self._tell_desk()  # the panel would go on reading yesterday's limit

    # ------------------------------------------------ requests from the panel

    def _on_ai_event(self, event_name: str, data: dict, kwargs: dict) -> None:
        """``make``, ``stop``, ``keep`` or ``forget``, already checked by the controller."""
        if data.get("automation_id") != self.name:
            return
        action = data.get("action")
        idea = clean_idea(data.get("idea"))
        request = str(data.get("request_id") or "")
        self.log(f"AI {self.kind} event: {action} idea={idea!r} request={request!r}", level="INFO")
        if action == "make" and idea and request:
            self.create_task(self._answer(request, idea))
        elif action == "stop":
            if request in self._working:
                self._stopped.add(request)
        elif action == "keep" and idea:
            by_itself = data.get("by_itself")
            if not self._store.keep(idea, by_itself if type(by_itself) is bool else None):
                self.log(f"No room for another idea: {idea!r}", level="WARNING")
            self._tell_desk()
        elif action == "forget" and idea:
            self._store.forget(idea)
            self._tell_desk()

    async def _answer(self, request: str, idea: str) -> None:
        waited_for = len(self._working - self._stopped)
        if waited_for >= self._AT_ONCE or len(self._working) >= self._AT_ONCE_WITH_CANCELLED:
            self._tell_result(request, {"status": "failed", "reason": "busy"})
            return
        self._working.add(request)
        try:
            made = await self.make(idea, stopped=lambda: request in self._stopped)
            self._tell_result(request, {"status": "ready", **made})
        except AiStopped:
            self.log(f"AI {self.kind} for {idea!r} was cancelled", level="INFO")
        except AiFailed as exc:
            self.log(f"No AI {self.kind} for {idea!r}: {exc}", level="WARNING")
            self._tell_result(request, {"status": "failed", "reason": exc.reason})
        except Exception as exc:
            self.log(f"AI {self.kind} for {idea!r} failed: {exc!r}", level="ERROR")
            self._tell_result(request, {"status": "failed", "reason": "down"})
        finally:
            self._working.discard(request)
            self._stopped.discard(request)

    def _tell(self, command: str, payload: dict[str, Any]) -> None:
        self.fire_event(
            "vestaboard_controller_command", command=command, payload=json.dumps({"kind": self.kind, **payload})
        )

    def _tell_result(self, request: str, result: dict[str, Any]) -> None:
        self._tell("ai_result", {"request_id": request, **result})

    def _tell_desk(self, spent: Optional[float] = None) -> None:
        """The saved ideas, and how many requests are left for people today.

        *spent* is what all AI apps spent today. Without it the file is read here, in the app's own thread.
        """
        left = max(0, self._limit(False) - self._store.used(False))
        if (self._spending.today() if spent is None else spent) + self.REQUEST_DOLLARS > self._daily_dollars():
            left = 0
        self._tell("ai_desk", {"ideas": self._store.ideas, "left": left})

    # ------------------------------------------- files, off the event loop

    # A request runs on AppDaemon's event loop, and the files are on a network share. When that does
    # not answer, one file call on the loop would stop every app.

    async def _in_worker(self, work: Callable[..., Any], *args: Any) -> Any:
        """What *work* returns. Without its files, which hold the limits, the app makes nothing."""
        try:
            return await self._files.run(work, *args)
        except StorageStuck as exc:
            raise AiFailed("down", str(exc)) from exc

    async def _save(self, change: Callable[..., None], *args: Any) -> None:
        """The same for a change that no result has to wait for."""
        try:
            await self._files.run(change, *args)
        except StorageStuck as exc:
            self.log(f"AI {self.kind}: {change.__name__} is not saved: {exc}", level="WARNING")

    async def _spent_today(self) -> float:
        try:
            return await self._files.run(self._spending.today)
        except StorageStuck:
            return math.inf  # as when the file cannot be read

    async def _tell_desk_anew(self) -> None:
        try:
            spent = await self._files.run(self._spending.today)
        except StorageStuck:
            return  # the panel keeps the count it has. With none left it would take no more requests
        self._tell_desk(spent)

    # --------------------------------------------------- when nobody typed one

    def make_by_itself(self) -> None:
        """The timer of the automation fired. While the board sleeps nobody would see what it pays for."""
        if self.get_state(_CONTROLLER, attribute="sleeping") is True:
            self.log(f"The board sleeps, so no AI {self.kind} is made for it", level="INFO")
            return
        self.create_task(self._generate_and_push(by_itself=True))

    async def pick_topic(self) -> tuple[str, str]:
        """One of the app's topics or of the saved ideas that run by themselves, and its readings."""
        ideas = [(idea["text"], []) for idea in self._store.ideas if idea["by_itself"]]
        topics = await self._in_worker(self.topics)
        topic, entities = random.choice([*topics, *ideas] or [(self.any_topic, [])])
        if not entities:
            return topic, ""

        state_cache: dict[str, Optional[str]] = {}
        for entity in entities:
            entity_id = entity.get("entity_id", "")
            if entity_id:
                state = self.get_state(entity_id)
                if hasattr(state, "__await__"):  # a coroutine when AppDaemon is asked in one
                    state = await state
                state_cache[entity_id] = str(state) if state is not None else None
        enriched = resolve_entities(entities, state_cache.get)
        self.log(
            f"Topic {topic!r} with {[{e.get('entity_id'): e['current_value']} for e in enriched]}", level="INFO"
        )
        return topic, "\n".join(
            f"- {e.get('description', e.get('entity_id', ''))}: {e['current_value']}" for e in enriched
        )

    # ------------------------------------------------------------- one result

    async def make(
        self,
        topic: str,
        *,
        data: str = "",
        by_itself: bool = False,
        stopped: Callable[[], bool] = lambda: False,
    ) -> dict:
        """A new result for *topic*. *data* are readings from the home that it must use."""
        ends = time.monotonic() + self.BUDGET_S
        if data:
            return await self._make(topic, data, by_itself, stopped, ends)
        # Somebody who cancels and asks again waits for the first answer, which is paid for already.
        lock = self._topics_at_work.setdefault(idea_id(topic), asyncio.Lock())
        async with lock:
            if stopped():
                raise AiStopped
            return await self._make(topic, data, by_itself, stopped, ends)

    async def _make(self, topic: str, data: str, by_itself: bool, stopped: Callable[[], bool], ends: float) -> dict:
        made = self._ready_or_spare(topic, by_itself) if not data else None
        if made is None:
            try:
                results = await self._paid(topic, data, by_itself, stopped, ends)
            finally:
                await self._tell_desk_anew()  # the count has changed, also when it came to nothing
            # What was paid for is kept when somebody cancelled in the meantime.
            cancelled = stopped()
            made, spares = results[0], results if cancelled else results[1:]
            if not data:  # readings change, so their leftovers are out of date at once
                self._spares.pop(idea_id(topic), None)
                self._spares[idea_id(topic)] = (date.today(), spares)
                while len(self._spares) > self._MAX_SPARE_TOPICS:
                    del self._spares[next(iter(self._spares))]
            if cancelled:
                raise AiStopped
        await self._save(self._store.remember, topic, made["title"])
        return made

    def _ready_or_spare(self, topic: str, by_itself: bool) -> Optional[dict]:
        key = idea_id(topic)
        drawing = self.ready_made(topic)
        if drawing is not None:
            # A person who asks again soon wants another one. The automation never repeats itself.
            again = (
                drawing["title"] in self._store.recent(topic) if by_itself
                else time.monotonic() - self._drawn.get(key, -self._SAME_WISH_S) < self._SAME_WISH_S
            )
            if not again:
                self._drawn[key] = time.monotonic()
                self.log(f"{topic!r} is a drawing from the library: {drawing['title']!r}", level="INFO")
                return drawing
        day, spares = self._spares.get(key, (None, []))
        if day == date.today() and spares:
            self.log(f"{topic!r}: one of {len(spares)} results left from the last answer", level="INFO")
            return spares.pop(0)
        return None

    async def _paid(
        self, topic: str, data: str, by_itself: bool, stopped: Callable[[], bool], ends: float
    ) -> list[dict]:
        if not self._settings.get("ai_provider_conf"):
            raise AiFailed("off")
        limit = self._limit(by_itself)
        if self._store.used(by_itself) >= limit:
            raise AiFailed("limit", f"{limit} requests")
        if any(await self._flagged([topic], ends)):
            raise AiFailed("unsuitable", "topic")
        try:
            day = await self._in_worker(self._spending.hold, self.REQUEST_DOLLARS, self._daily_dollars())
        except OSError as exc:
            raise AiFailed("off", f"cannot save what is spent: {exc!r}") from exc
        if not day:
            raise AiFailed("limit", f"${await self._spent_today():.2f} of ${self._daily_dollars():.2f} spent today")
        bill = Bill(self.REQUEST_DOLLARS)
        try:
            return await self._rounds(topic, data, by_itself, stopped, ends, bill)
        except asyncio.CancelledError:
            # AppDaemon restarts or reloads the app. A paid call goes on without it, so all of it stays spent.
            bill.spent = self.REQUEST_DOLLARS
            raise
        finally:
            await self._save(self._spending.settle, day, self.REQUEST_DOLLARS, bill.spent)
            self.log(
                f"AI {self.kind} for {topic!r} cost ${bill.spent:.4f}, today all together "
                f"${await self._spent_today():.2f} of ${self._daily_dollars():.2f}",
                level="INFO",
            )

    async def _rounds(
        self, topic: str, data: str, by_itself: bool, stopped: Callable[[], bool], ends: float, bill: Bill
    ) -> list[dict]:
        limit = self._limit(by_itself)
        recent = self._store.recent(topic)
        if idea_id(topic) in _SURPRISES:
            topic = self.any_topic
        good: list[dict] = []
        problems: list[str] = []
        for number in (1, 2):
            left = ends - self._AFTER_S - time.monotonic()
            if stopped():
                raise AiStopped
            if left < self._ROUND_S:
                if number == 1:
                    raise AiFailed("down", "no time is left for an answer")
                break
            if number == 1:
                # Counted before the wait, so a second request cannot slip past the limit.
                if not await self._in_worker(self._store.take, by_itself, limit):
                    raise AiFailed("limit", f"{limit} requests")
            asked = {"topic": topic, "today": f"{date.today():%A, %d %B %Y}"}
            asked.update({name: value for name, value in (("data", data), ("recent", recent), ("problems", problems)) if value})
            try:
                answer = await self.run_in_executor(self._ask, json.dumps(asked, ensure_ascii=False), left, bill)
            except _NoRoom as exc:
                if number == 1:
                    await self._save(self._store.count, by_itself, -1)
                    raise AiFailed("off", str(exc)) from exc
                self.log(f"No second round for {topic!r}: {exc}", level="INFO")
                break
            except ExternalDataGenError as exc:
                if number == 1 and exc.status is not None:
                    await self._save(self._store.count, by_itself, -1)  # refused, so it cost nothing
                raise AiFailed("down", str(exc)[:300]) from exc
            except ValueError as exc:
                await self._save(self._store.count, by_itself, -1)
                raise AiFailed("off", str(exc)) from exc
            if answer.get("unsuitable") is True:
                raise AiFailed("unsuitable", "refused by the model")
            good, problems = self.read_answer(answer, recent)
            if problems:
                self.log(f"AI {self.kind} for {topic!r}, round {number}: {' '.join(problems)}", level="INFO")
            if good:
                bad = await self._flagged([self.words_of(result) for result in good], ends)
                good = [result for result, flagged in zip(good, bad) if not flagged]
                if not good:
                    raise AiFailed("unsuitable", "every result")
                break
        if not good:
            raise AiFailed("unfit", " ".join(problems))
        return await self.best_first(topic, good, ends - time.monotonic(), bill)

    def _ask(self, question: str, left_s: float, bill: Bill) -> dict[str, Any]:
        """One paid answer. Runs in a worker thread, because it takes seconds."""
        return self._or_the_old_way(
            lambda settings, seconds, strict: self._ask_for_results(settings, question, seconds, bill, strict),
            left_s, bill,
        )

    def _or_the_old_way(
        self, ask: Callable[[dict[str, Any], float, bool], dict[str, Any]], left_s: float, bill: Bill
    ) -> dict[str, Any]:
        """``ask(settings, seconds, strict)``, and once more with ``ai_fallback_conf`` when the AI refuses that.

        So a model or a parameter that OpenAI does not take leaves neither the schedules nor the
        family without AI. A refusal costs nothing. After it the rest of the request goes the old
        way at once. A wrong key (401) or too many requests (429) would stop the old model too.
        """
        ends = time.monotonic() + left_s
        old = self._settings.get("ai_fallback_conf")
        if not bill.refused:
            try:
                return ask(self._settings, left_s, True)
            except ExternalDataGenError as exc:
                if exc.status not in (400, 403, 404) or not old:
                    raise
                bill.refused = True
                self.log(
                    f"The AI refuses {self._settings['ai_provider_conf']}, so this {self.kind} is made with the "
                    f"fallback {old}. Every request does this until the setting is right. {str(exc)[:300]}",
                    level="ERROR",
                )
        return ask({**self._settings, "ai_provider_conf": old}, max(1.0, ends - time.monotonic()), False)

    def _ask_for_results(
        self, settings: dict[str, Any], question: str, left_s: float, bill: Bill, strict: bool
    ) -> dict[str, Any]:
        from providers.ai_providers.registry import build_simple_text_provider, simple_text_config_from_appdaemon_args

        cfg = simple_text_config_from_appdaemon_args(settings)
        instructions = self.instructions()
        # A token has about four letters, so this is on the safe side.
        tokens = (len(instructions) + len(json.dumps(self.schema)) + len(question)) // 2
        # The fallback costs more, so nothing is set aside there, and what comes after has to see what is left.
        aside = self.dollars_after() if strict else 0.0
        room = min(cfg.max_output_tokens or 8000, bill.room(str(cfg.model), tokens, aside))
        if room < self._LEAST_TOKENS:
            raise _NoRoom(f"{cfg.model} can cost more than what is left of ${bill.most:.2f}")
        provider = build_simple_text_provider(
            replace(cfg, timeout_s=min(cfg.timeout_s or 60.0, left_s), max_output_tokens=room)
        )
        return self._billed(
            bill, str(cfg.model), tokens, room,
            lambda: provider.generate_from_text(
                input_text=question, instructions=instructions, response_schema=self.schema, strict=strict
            ),
        )

    def _billed(
        self, bill: Bill, model: str, question_tokens: int, output_tokens: int, call: Callable[[], dict[str, Any]]
    ) -> dict[str, Any]:
        """Make a paid call and put it on the bill."""
        try:
            answer = call()
        except ValueError:  # not set up, so it was never sent
            raise
        except Exception as exc:
            if getattr(exc, "status", None) is None:  # no refusal, so it may have been charged
                bill.add(None, model, question_tokens, output_tokens)
            raise
        bill.add(answer, model, question_tokens, output_tokens)
        self.log_cost(answer)
        return answer

    def log_cost(self, answer: dict[str, Any]) -> None:
        meta = answer.get("_meta") or {}
        self.log(
            f"AI {self.kind}: model={meta.get('model')!r} seconds={meta.get('elapsed_s')} "
            f"tokens={(meta.get('response') or {}).get('usage')}",
            level="INFO",
        )

    async def _flagged(self, texts: list[str], ends: float) -> list[bool]:
        """Which texts moderation refuses. No answer from it means no result at all."""
        if not any(texts):
            return [False] * len(texts)
        try:
            return await self.run_in_executor(self._moderate, texts, min(10.0, max(1.0, ends - time.monotonic())))
        except ExternalDataGenError as exc:
            raise AiFailed("down", str(exc)[:300]) from exc
        except ValueError as exc:  # no key, or a provider without moderation
            raise AiFailed("off", str(exc)) from exc

    def _moderate(self, texts: list[str], timeout_s: float) -> list[bool]:
        from providers.ai_providers.registry import moderation_from_appdaemon_args

        moderation = moderation_from_appdaemon_args(self._settings, timeout_s)
        if moderation is None:
            raise ValueError("this provider has no moderation, and without one nothing is made")
        return moderation.flagged(texts)
