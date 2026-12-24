"""The AI desk: what people asked the AI for, what came of it, and the ideas they saved.

The panel asks for a message or a picture, sees it, and only then sends it to the board. So a
result waits here, and nothing on this desk ever reaches the board by itself. The controller
publishes the desk as ``ai_studio``. Pure Python, no AppDaemon.

A request is one of these, with ``request_id``, ``idea``, ``status`` and ``asked_at``:

* ``working``
* ``ready``: with ``characters`` and ``title``, and for a message ``text``, ``border`` and ``from``
* ``failed``: with ``reason``, one of ``ai_maker.REASONS``
"""

from __future__ import annotations

import json
import time
from typing import Any, Callable

from vestaboard_apps._shared.ai_store import idea_id

KINDS = ("message", "picture")

#: Longer than an app takes at most (``AiMaker.BUDGET_S``). After this nobody is working on it.
WAIT_S = 80
_KEPT = 4  # results of each kind, so two displays can each wait for their own

_RESULT = ("status", "reason", "characters", "title", "text", "border", "from")


class AiDesk:
    def __init__(self, now: Callable[[], float] = time.time) -> None:
        self._now = now
        self._requests: dict[str, list[dict[str, Any]]] = {kind: [] for kind in KINDS}
        self._desks: dict[str, dict[str, Any]] = {kind: {"ideas": [], "left": None} for kind in KINDS}

    def _end_lost(self) -> None:
        for requests in self._requests.values():
            for request in requests:
                if request["status"] == "working" and self._now() - request["asked_at"] > WAIT_S:
                    request.update(status="failed", reason="down")

    def ask(self, kind: str, request_id: str, idea: str) -> bool:
        """Note a request. False when no app has to start on it.

        That is the same tap twice, or somebody else's request for what is being made already.
        The second one then waits for the same answer, called the ``job``.
        """
        self._end_lost()
        requests = self._requests[kind]
        if any(request["request_id"] == request_id for request in requests):
            return False
        same = next(
            (r for r in requests if r["status"] == "working" and idea_id(r["idea"]) == idea_id(idea)), None
        )
        requests.insert(0, {
            "request_id": request_id, "idea": idea, "status": "working",
            "asked_at": same["asked_at"] if same else self._now(), "job": same["job"] if same else request_id,
        })
        self._make_room(kind)
        return same is None

    def _make_room(self, kind: str) -> None:
        """Drop the oldest results. A request that is being worked on stays, because its answer is paid for."""
        requests = self._requests[kind]
        finished = [request for request in reversed(requests) if request["status"] != "working"]
        for request in finished[: max(0, len(requests) - _KEPT)]:
            requests.remove(request)

    def stop(self, kind: str, request_id: str) -> str:
        """Drop a request nobody waits for any more. Returns the job that this leaves without anybody."""
        requests = self._requests[kind]
        dropped = next((r for r in requests if r["request_id"] == request_id), None)
        if dropped is None:
            return ""
        requests.remove(dropped)
        alone = not any(r["job"] == dropped["job"] and r["status"] == "working" for r in requests)
        return dropped["job"] if alone and dropped["status"] == "working" else ""

    def answer(self, kind: str, job: str, result: dict[str, Any]) -> bool:
        """The end of a job. False when everybody cancelled it or it was given up before."""
        self._end_lost()
        waiting = [r for r in self._requests[kind] if r["job"] == job and r["status"] == "working"]
        for request in waiting:
            request.update({name: result[name] for name in _RESULT if name in result})
        self._make_room(kind)
        return bool(waiting)

    def set_desk(self, kind: str, ideas: Any, left: Any) -> None:
        self._desks[kind] = {
            "ideas": ideas if isinstance(ideas, list) else [],
            "left": left if type(left) is int else None,
        }

    def published(self) -> str:
        """JSON text, because Home Assistant drops zeros from nested lists in attributes."""
        self._end_lost()
        return json.dumps({
            kind: {
                **self._desks[kind],
                "requests": [{k: v for k, v in request.items() if k != "job"} for request in self._requests[kind]],
            }
            for kind in KINDS
        })
