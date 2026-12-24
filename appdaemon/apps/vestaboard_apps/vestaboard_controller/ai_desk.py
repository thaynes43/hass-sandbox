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
        """Note a request. False when it is a second tap on one that is known or under way."""
        self._end_lost()
        requests = self._requests[kind]
        for request in requests:
            if request["request_id"] == request_id or (
                request["status"] == "working" and idea_id(request["idea"]) == idea_id(idea)
            ):
                return False
        requests.insert(0, {"request_id": request_id, "idea": idea, "status": "working", "asked_at": self._now()})
        del requests[_KEPT:]
        return True

    def stop(self, kind: str, request_id: str) -> bool:
        """Drop a request nobody waits for any more."""
        before = len(self._requests[kind])
        self._requests[kind] = [r for r in self._requests[kind] if r["request_id"] != request_id]
        return len(self._requests[kind]) < before

    def answer(self, kind: str, request_id: str, result: dict[str, Any]) -> bool:
        """The end of a request. False when it was cancelled or given up before."""
        for request in self._requests[kind]:
            if request["request_id"] == request_id and request["status"] == "working":
                request.update({name: result[name] for name in _RESULT if name in result})
                return True
        return False

    def set_desk(self, kind: str, ideas: Any, left: Any) -> None:
        self._desks[kind] = {
            "ideas": ideas if isinstance(ideas, list) else [],
            "left": left if type(left) is int else None,
        }

    def published(self) -> str:
        """JSON text, because Home Assistant drops zeros from nested lists in attributes."""
        self._end_lost()
        return json.dumps({kind: {**self._desks[kind], "requests": self._requests[kind]} for kind in KINDS})
