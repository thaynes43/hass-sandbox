"""What an AI app remembers in a file: saved ideas, what it made lately, and today's count.

One JSON file for each app. Pure Python, no AppDaemon.

The count is the cost limit, so it survives a restart. People and the automation have
separate limits: what the automation makes by itself cannot use up what a child may ask for.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
from datetime import date
from typing import Any, Callable, Optional

MAX_IDEA = 120
MAX_IDEAS = 24
_MAX_RECENT = 25  # for each topic
_MAX_TOPICS = 60


def clean_idea(value: Any) -> str:
    """An idea as one line of printable text, or "" when it is none."""
    text = " ".join(value.split()) if isinstance(value, str) else ""
    return text if len(text) <= MAX_IDEA and text.isprintable() else ""


def idea_id(text: str) -> str:
    """The same for "Random Die Hard quote" and "random die hard quote"."""
    return hashlib.sha256(" ".join(text.lower().split()).encode()).hexdigest()[:16]


class AiStore:
    def __init__(self, path: Optional[str], log_fn: Callable[[str, str], None], today: Callable[[], date] = date.today) -> None:
        self._path = path
        self._log = log_fn
        self._today = today
        self._writable = True
        self._data: dict[str, Any] = {}
        # Ideas are saved from the app's own thread, the rest from the file worker.
        self._lock = threading.RLock()
        self._load()

    def _load(self) -> None:
        if not self._path:
            self._log("No ai_state_path: ideas and today's count are lost at a restart", "WARNING")
            return
        try:
            with open(self._path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if not isinstance(data, dict):
                raise ValueError("not an object")
            self._data = data
        except FileNotFoundError:
            return
        except OSError:
            raise  # the share does not answer yet, so whoever opens the store tries again
        except Exception as exc:
            # Never write over ideas that somebody can still repair.
            self._writable = False
            self._log(f"Cannot read {self._path}, so nothing is saved until it is repaired: {exc!r}", "ERROR")

    def _save(self) -> None:
        if not self._path or not self._writable:
            return
        temporary = f"{self._path}.tmp"
        try:
            os.makedirs(os.path.dirname(self._path) or ".", exist_ok=True)
            with open(temporary, "w", encoding="utf-8") as fh:
                json.dump(self._data, fh, ensure_ascii=False, indent=1)
            os.replace(temporary, self._path)
        except OSError as exc:
            self._log(f"Cannot save {self._path}: {exc!r}", "ERROR")

    # ------------------------------------------------------------------ ideas

    @property
    def ideas(self) -> list[dict[str, Any]]:
        """Newest first: ``id``, ``text`` and ``by_itself``."""
        found = self._data.get("ideas")
        return [
            {"id": idea_id(idea["text"]), "text": idea["text"], "by_itself": idea.get("by_itself") is True}
            for idea in (found if isinstance(found, list) else [])
            if isinstance(idea, dict) and clean_idea(idea.get("text"))
        ]

    def keep(self, text: str, by_itself: Optional[bool] = None) -> bool:
        """Save an idea, or change whether the automation uses it. False when there is no room."""
        with self._lock:
            ideas = self.ideas
            for idea in ideas:
                if idea["id"] == idea_id(text):
                    if by_itself is not None:
                        idea["by_itself"] = by_itself
                    break
            else:
                if len(ideas) >= MAX_IDEAS:
                    return False
                ideas.insert(0, {"text": text, "by_itself": by_itself is True})
            self._set_ideas(ideas)
            return True

    def forget(self, text: str) -> None:
        with self._lock:
            self._set_ideas([idea for idea in self.ideas if idea["id"] != idea_id(text)])

    def _set_ideas(self, ideas: list[dict[str, Any]]) -> None:
        self._data["ideas"] = [{"text": idea["text"], "by_itself": idea["by_itself"]} for idea in ideas]
        self._save()

    # ----------------------------------------------------------------- recent

    def recent(self, topic: str) -> list[str]:
        """What was made for this topic, oldest first."""
        found = self._data.get("recent")
        titles = found.get(idea_id(topic)) if isinstance(found, dict) else None
        return [str(title) for title in titles] if isinstance(titles, list) else []

    def remember(self, topic: str, title: str) -> None:
        with self._lock:
            found = self._data.get("recent")
            topics = dict(found) if isinstance(found, dict) else {}
            titles = [*self.recent(topic), title][-_MAX_RECENT:]
            topics.pop(idea_id(topic), None)
            topics[idea_id(topic)] = titles  # last, so the topics nobody asks for fall out first
            self._data["recent"] = dict(list(topics.items())[-_MAX_TOPICS:])
            self._save()

    # ------------------------------------------------------------------ count

    def used(self, by_itself: bool) -> int:
        """How many paid requests today's count holds for people, or for the automation."""
        day = self._data.get("day")
        if not isinstance(day, dict) or day.get("date") != self._today().isoformat():
            return 0
        count = day.get("by_itself" if by_itself else "asked")
        return count if type(count) is int else 0

    def take(self, by_itself: bool, limit: int) -> bool:
        """Count one more request, unless today's count has reached *limit*."""
        with self._lock:
            if self.used(by_itself) >= limit:
                return False
            self.count(by_itself)
            return True

    def count(self, by_itself: bool, step: int = 1) -> None:
        with self._lock:
            counts = {"asked": self.used(False), "by_itself": self.used(True)}
            name = "by_itself" if by_itself else "asked"
            counts[name] = max(0, counts[name] + step)
            self._data["day"] = {"date": self._today().isoformat(), **counts}
            self._save()
