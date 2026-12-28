"""What the program shows that writes to the real board today. It is only read, to lay both side by side.

It tells Home Assistant what it shows, and Home Assistant tells us.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from boardkeeper.core import Why
from boardkeeper.flaps import EMPTY, cells
from boardkeeper.sources.shelf import Thing
from boardkeeper.store import Hung, Store

OLD = "old"
#: Of its saved messages those with so many stars came by themselves. The others, and all pictures, only when somebody wanted them.
STARS = 3
#: What it has saved begins like this here. As long as it goes on, these are its own.
THEIRS = "old "


def look(told: Mapping[str, Any], store: Store, now: datetime) -> None:
    """Writes down what hangs there now, if it is something else than before."""
    last, frame = store.last(OLD), told["displayed_frame"]
    if told["sleeping"]:
        one = Hung(now, "", "", "The board sleeps", "", Why.ASLEEP, last.cells if last else EMPTY)
    elif frame is None:
        one = Hung(now, "", "", "Nothing", "", Why.NOTHING, EMPTY)
    else:
        made, source = cells(json.loads(frame["characters"])), frame["source"]
        one = Hung(now, frame["frame_id"], source, frame.get("source_label") or source, "", "", made)
    if last is None or (last.card, last.why) != (one.card, one.why):
        store.wrote(OLD, one)
    elif last.cells != one.cells:
        store.turned(OLD, one.cells)


def library(told: Mapping[str, Any], store: Store, now: datetime) -> int:
    """The saved messages of the old program, as often as one likes: what is new there comes, what is gone there goes, and what was put
    here stays. The old one is not changed. One with a value of the house in it would tell an old value, so it stays there. What did not
    come by itself there does not do so here."""
    things = {
        f"{THEIRS}{one['frame_id']}": Thing(f"{THEIRS}{one['frame_id']}", str(one.get("name") or "A message"), cells(one["characters"]),
                                            one.get("category") == "message" and (one.get("rating") or 0) >= STARS)
        for one in json.loads(told["library"]) if not one.get("template")}  # fmt: skip
    here = {thing.key: thing for thing in store.shelf() if thing.key.startswith(THEIRS)}
    for key, thing in things.items():
        if here.get(key) != thing:
            store.put(thing, now)
    for key in here.keys() - things.keys():
        store.take(key)
    return len(things)
