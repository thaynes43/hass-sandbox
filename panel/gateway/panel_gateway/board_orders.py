"""What people do at the Board while the program of ``board_keeper`` keeps it (OP1513).

The requests are those of ``board_actions`` and one more: ``plan``, a key of the queue with the card it was drawn for.
What goes to the board goes to that program. The library, the live values and the AI desk stay with AppDaemon, and
``board_actions`` asks for them. While that is away the board still works.

The other program answers a change with the board as it is then. So a display gets ``said`` at once: what became of
its request, or with ``no`` why it was not done, both in words that stay true. What the answer does not show is never told
as done. A card, a setting or a queue that is another one by now is a ``conflict``. ``unconfirmed`` is a request
without an answer: nobody knows of that one, and nothing here sends it again. If the program does not answer before anything
is sent, that is said as well.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from types import ModuleType
from typing import Any, Protocol
from uuid import uuid4

from panel_gateway import board_actions, board_ideas
from panel_gateway.board_actions import CardContext as _Actions
from panel_gateway.board_actions import (
    _expect,
    _filled,
    _find,
    _frame,
    _library,
    _Live,
    _minutes,
    _published,
    _shelf,
)
from panel_gateway.board_frame import COLUMNS, cell_codes
from panel_gateway.board_keeper import QUIET, Away, Keeper, Not
from panel_gateway.board_readings import readings
from panel_gateway.board_told import (
    Board,
    Card,
    Hours,
    Kind,
    at_hour,
    hour,
    kind_token,
    of_day,
    token,
)
from panel_gateway.policy import Policy

#: The other program lets a message hang for so many minutes at most. What is to stay longer stays until the board sleeps.
_LONGEST = 720
_DAY = 24 * 60
#: A form begins with these while nobody has told any hours since the start.
_NIGHT, _HOURS = ("22:00", "06:00"), ("07:00", "20:00")
_COLORS = re.compile("[a-h]")
_HOUR = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", re.ASCII)
#: What a key can send, with the tokens of what it is for, and what is about school with its day.
_ORDER = re.compile(r"(?:show|look|remove|empty|earlier [0-9a-f]{24}|(?:no_)?school [0-9]{4}-[0-9]{2}-[0-9]{2}) [0-9a-f]{24}", re.ASCII)

_FIELDS = [
    {"key": "minutes", "label": "Time on the board (0: as long as it needs)", "min": 0, "max": _DAY, "unit": "min"},
    {"key": "rest", "label": "Rest before the next one", "min": 0, "max": _DAY, "unit": "min"},
    {"key": "only", "label": "Only at these hours"}, {"key": "from", "label": "From"}, {"key": "to", "label": "To"},
]
_KEYS = {"plan": frozenset({"do"}), **{op: board_actions._KEYS[op] for op in ("read", "send", "send_saved", "show", "toggle", "settings")}}
#: These would put something on the board without this program. No display that knows of it asks for them.
_GONE = frozenset({"message", "art", "art_clear"})


class CardContext(_Actions, Protocol):
    def goes(self) -> None: ...


def _said(text: str) -> dict[str, Any]:
    """Without a text the display says in its own words that it is done."""
    return {"status": "sent", "said": text}


def _done(there: bool, text: str) -> dict[str, Any]:
    if not there:  # somebody was faster, so this person saw another board
        raise ValueError("conflict")
    return _said(text)


# What a display reads.


def _setting(keeper: Keeper, kind: Kind) -> dict[str, Any]:
    start, end = kind.setting["hours"] or keeper.hours.get(kind.key, _HOURS)
    return {
        "minutes": round(kind.setting["minutes"] or 0), "rest": round(kind.setting["rest"]),
        "only": kind.setting["hours"] is not None, "from": start, "to": end,
    }


def _forms(keeper: Keeper, board: Board, kinds: list[Kind]) -> list[dict[str, Any]]:
    """The quiet hours and each kind of card, for the page of the automations."""
    now, (start, end) = keeper.wall(), keeper.hours.get(QUIET, _NIGHT)
    rows: list[dict[str, Any]] = [{
        "auto": QUIET, "name": "Quiet hours", "frame": None, "next": None, "on": board.quiet is not None, "rev": token(board.quiet), "show": "", "off": "Turn off?",
        "about": f"The board sleeps from {of_day(start)} to {of_day(end)}." if board.quiet else "The board never sleeps.",
        "settings": {"from": start, "to": end}, "fields": _FIELDS[-2:],
    }]
    for kind in kinds:
        hours, coming = kind.setting["hours"], [one.at for one in board.coming if one.card and one.card.source == kind.key]
        about = [f"Last on the board {hour(kind.last, now)}"] if kind.last else []
        if hours:
            about.append(f"Only from {of_day(hours[0])} to {of_day(hours[1])}")
        rows.append({
            "auto": kind.token, "name": kind.name, "frame": None, "next": int(coming[0].timestamp()) if coming else None,
            "on": kind.setting["on"], "rev": kind.rev, "show": "Show 1 min", "off": "Turn off and remove?",
            "about": " · ".join(about), "settings": _setting(keeper, kind), "fields": _FIELDS,
        })
    return rows


async def _read(ctx: CardContext, keeper: Keeper) -> dict[str, Any]:
    kinds, board = await keeper.kinds(), await keeper.look()
    card = board.shown
    try:
        shelf = _shelf(_published(ctx, True))
    except ValueError:
        shelf = {"library": None, "creators": [board_actions.GUEST], "ai": {"off": board_ideas.NO_DESK}}
    return {
        **shelf, "art": None,
        "board": {
            "rev": board.rev, "frame": board.frame, "sleeping": not board.awake, "manual": card is not None and card.person,
            "source": "" if card is None else "manual" if card.person else kind_token(card.source),
            "warn": "" if board.awake else board_ideas.ASLEEP, "waits": "", "done": "It is on the board now.",
        },
        "autos": _forms(keeper, board, kinds),
        "stay": "Until the board sleeps", "after": "After this one",
        "grants": ["send", *(["library"] if shelf["library"] is not None else []), "schedule"],
    }


# What people do.


@dataclass(frozen=True)
class _Person:
    """Somebody at a display, with the board as it is now."""

    ctx: CardContext
    keeper: Keeper
    board: Board

    async def _tell(self, path: str, **told: Any) -> Board:
        if not self.ctx.valid():
            raise ValueError("unavailable")
        self.ctx.goes()
        return await self.keeper.tell(path, **told)

    async def send(self, frame: str, title: str, body: Mapping[str, Any]) -> dict[str, Any]:
        stay, wait, minutes = body.get("stay", False), body.get("wait", False), _minutes(body["minutes"])
        if type(stay) is not bool or type(wait) is not bool:
            raise ValueError("rejected")
        _expect(body["rev"], self.board.rev)
        number = uuid4().hex
        after = await self._tell(
            "/v1/message", cells=cell_codes(frame), title=title[:80], number=number, wait=wait, minutes=None if stay or minutes > _LONGEST else minutes,
        )
        key = f"message {number}"
        there = after.shown is not None and after.shown.key == key
        if not there and all(one.card.key != key for one in after.waiting):
            raise ValueError("unconfirmed")
        if there and after.awake:
            return _said("It is on the board now.")
        at = next((one.at for one in after.coming if one.card and one.card.key == key), None)
        when = f"It shows {at_hour(at, self.keeper.wall())}." if at else "It shows later."
        return _said(when if after.awake else f"The board sleeps. {when}")

    def _seen(self, wanted: str) -> Card:
        """The card that somebody saw. It may be gone by now."""
        board = self.board
        for card in (board.shown, *(one.card for one in board.waiting), *(one.card for one in board.coming)):
            if card and card.token == wanted:
                return card
        raise ValueError("conflict")

    async def plan(self, do: object) -> dict[str, Any]:
        if not isinstance(do, str) or not _ORDER.fullmatch(do):
            raise ValueError("rejected")
        order, *names = do.split()
        if order.endswith("school"):
            _expect(names[1], self.board.message)
            after = await self._tell("/v1/no_school", **{"is": order == "no_school"}, day=names[0])
            return _done(after.no_school is (order == "no_school"), "Noted: " + ("no school today." if after.no_school else "there is school today."))
        if order == "empty":
            _expect(names[0], self.board.queue)
            after = await self._tell("/v1/empty", queue=names[0])
            gone, left = {one.card.key for one in self.board.waiting}, {one.card.key for one in after.waiting}
            return _done(gone.isdisjoint(left), "What waited is removed. Something new waits." if left else "All that waited is removed.")
        card = self._seen(names[0])
        if order == "look":
            return await self._look(card.source, card)
        if order == "show":
            self._awake()
            after = await self._tell("/v1/show", card=card.key)
            return _done(after.shown is not None and after.shown.key == card.key, "It is on the board now.")
        if order == "remove":
            after = await self._tell("/v1/remove", card=card.key)
            left = {one.card.key for one in after.waiting} | ({after.shown.key} if after.shown else set())
            # It can have another turn, or somebody has only looked at it before its time. Then it is still on the list.
            again = next((one.at for one in after.coming if one.card and (one.card.source, one.card.title) == (card.source, card.title)), None)
            said = "It is skipped." if self.board.awake and card == self.board.shown else "It is removed."
            return _done(card.key not in left, said + (f" It comes again {at_hour(again, self.keeper.wall())}." if again else ""))
        over = self._seen(names[1])
        after = await self._tell("/v1/earlier", card=card.key, over=over.key)
        line = [one.card.key for one in after.line]
        return _done({card.key, over.key} <= set(line) and line.index(card.key) < line.index(over.key), "")

    def _awake(self) -> None:
        """At night nobody would see it, and in the morning it would be over. So nothing is sent."""
        if not self.board.awake:
            raise Not(self.board.asleep)

    async def _look(self, source: str, card: Card | None = None) -> dict[str, Any]:
        """What this source has now, or just the *card* that comes later."""
        self._awake()
        after = await self._tell("/v1/look", source=source, **({"card": card.key} if card else {}))
        shown = after.shown
        there = after.awake and shown is not None and shown.source == source and (card is None or shown.title == card.title)
        # What hangs there already is not made shorter by it.
        return _done(there, "It is on the board now." if shown == self.board.shown else "It is on the board for a minute.")

    async def _kind(self, body: Mapping[str, Any]) -> Kind:
        found = [kind for kind in await self.keeper.kinds() if kind.token == body["auto"]]
        if not found:
            raise ValueError("conflict" if isinstance(body["auto"], str) else "rejected")
        _expect(body["rev"], found[0].rev)
        return found[0]

    async def show(self, body: Mapping[str, Any]) -> dict[str, Any]:
        kind = await self._kind(body)
        _expect(body["board"], self.board.rev)
        return await self._look(kind.key)

    async def change(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """On, off or other settings, of one kind of card or of the night."""
        wanted = body.get("set", {"on": body.get("on")})
        if type(wanted) is not dict or not wanted or type(wanted.get("on", True)) is not bool:
            raise ValueError("rejected")
        if body["auto"] == QUIET:
            return await self._night(body, wanted)
        kind = await self._kind(body)
        form = {"on": kind.setting["on"]} if "on" in body else _setting(self.keeper, kind)
        if wanted.keys() - form.keys() or any(type(value) is not type(form[name]) for name, value in wanted.items()):
            raise ValueError("rejected")
        if any(not 0 <= wanted.get(name, 0) <= _DAY for name in ("minutes", "rest")):
            raise ValueError("rejected")
        new = {**kind.setting, **{name: wanted[name] for name in ("on", "minutes", "rest") if name in wanted}}
        new["minutes"] = new["minutes"] or None
        hours = None
        if wanted.keys() & {"only", "from", "to"}:
            hours = _hours({**form, **wanted})
            # Who sets a time wants it to count, unless the same form says that it does not.
            new["hours"] = hours if wanted.get("only", True) else None
        await self._tell("/v1/source", source=kind.key, was=kind.setting, **{"is": new})
        if hours:
            self.keeper.hours[kind.key] = hours
        return _said("")

    async def _night(self, body: Mapping[str, Any], wanted: dict[str, Any]) -> dict[str, Any]:
        _expect(body["rev"], token(self.board.quiet))
        start, end = self.keeper.hours.get(QUIET, _NIGHT)
        if wanted.keys() - ({"on"} if "on" in body else {"from", "to"}):
            raise ValueError("rejected")
        # New hours turn it on: nobody sets them for a board that never sleeps.
        hours = _hours({"from": start, "to": end, **wanted}) if wanted.get("on", True) else None
        after = await self._tell("/v1/quiet", was=self.board.quiet, **{"is": hours})
        return _done(after.quiet == hours, "")


def _hours(form: Mapping[str, Any]) -> Hours:
    start, end = form["from"], form["to"]
    if not all(isinstance(at, str) and _HOUR.fullmatch(at) for at in (start, end)):
        raise ValueError("rejected")
    if start == end:
        raise Not("From and To are the same time.")
    return start, end


def for_home(policy: Policy, keeper: Keeper) -> ModuleType:
    """``board_actions`` for the card endpoint, with *keeper* for everything that is about the board itself."""
    house = readings(policy)
    forms: board_actions._Forms = {}

    async def answer(ctx: CardContext, body: dict[str, Any]) -> dict[str, Any]:
        op = body["op"]
        if op in _GONE:
            raise ValueError("unavailable")
        if op not in _KEYS:
            return await board_actions.handle(ctx, body, house, forms, apart=True)
        if body.keys() - ({"wait", "live"} if op == "send" else set()) != _KEYS[op] | {"op"}:
            raise ValueError("rejected")
        if op == "read":
            return await _read(ctx, keeper)
        try:
            return await order(ctx, op, body)
        except Away:
            return {"status": "refused", "said": "Not sent. The board does not answer.", "no": True}
        except Not as why:
            return {"status": "refused", "said": str(why), "no": True}

    async def order(ctx: CardContext, op: str, body: dict[str, Any]) -> dict[str, Any]:
        if op not in ("send", "send_saved"):
            person = _Person(ctx, keeper, await keeper.look())
            return await (person.plan(body["do"]) if op == "plan" else person.show(body) if op == "show" else person.change(body))
        live: _Live | None = None
        if op == "send":
            frame: str | None = _frame(body["frame"])
            title = _titled(frame or "")
            if "live" in body:
                live = await board_actions._live(ctx, house, forms, body["live"], True)
        else:
            item = _find(_library(_published(ctx, True)), body["item"])
            frame, title = item.frame, item.title
            if item.live:
                live = item.template or "", item.every
        if live:
            frame = await _filled(ctx, house, forms, frame, live)
            if frame is None:
                raise Not("A live value cannot be read right now. Try again later, or take it out.")
        return await _Person(ctx, keeper, await keeper.look()).send(_frame(frame), title, body)

    module = ModuleType(__name__)
    module.__dict__.update(
        handle=answer, SERVICES=board_actions.SERVICES, TARGETS=board_actions.TARGETS, FIELDS=board_actions.FIELDS,
        SHARED=board_actions._SHARED | {"read"},
    )
    return module


def _titled(frame: str) -> str:
    """What the queue calls a message: its words, as the board has them, without the colors around them."""
    rows = (frame[at:at + COLUMNS] for at in range(0, len(frame), COLUMNS))
    words = " ".join(_COLORS.sub(" ", " ".join(rows)).split())
    return words if sum(map(str.isalnum, words)) > 2 else "A picture"
