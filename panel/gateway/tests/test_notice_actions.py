"""Shared pause, resume and dismiss against a simulated publisher (OP1419). Synthetic notices only."""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Awaitable, Callable
from typing import Any

import pytest

from panel_gateway import notice_actions as na
from panel_gateway.card_context import Refused

NOW = 1_900_000_000.0


class Publisher:
    """``DashboardNotifyApp``'s command handling, publishing into the context the handler reads."""

    def __init__(self, *names: str, index: int = 0, paused: bool = False) -> None:
        self.items = [self.item(name) for name in names]
        self.index, self.paused = index, paused
        self.resume_after: float = 600.0
        self.resume_at: float | None = NOW + 600 if paused else None
        self.now = NOW
        self.live = True
        self.entities = frozenset({na.SENSOR})
        self.calls: list[tuple[Any, ...]] = []
        self.before_command: Callable[[], None] = lambda: None
        self.deliver = True
        self.error: str | None = None
        self.owed: list[Callable[[Publisher], Awaitable[None]]] = []
        # Home Assistant answers a question of its own, whatever a view still shows.
        self.away = False
        self.publish()

    @staticmethod
    def item(name: str, **extra: Any) -> dict[str, Any]:
        return {"id": f"id-{name}", "source_id": f"source-{name}", "text": f"Sample {name}", "class": "BasicTextImage",
                "priority": 50, "created_at": NOW - 60, "expires_at": NOW + 3600, **extra}

    @staticmethod
    def dismiss_key(item: dict[str, Any]) -> str:
        facts = json.dumps([item["id"], item["created_at"], item["text"]]).encode()
        return hashlib.sha256(facts).hexdigest()

    def publish(self) -> None:
        count = len(self.items)
        self.index = min(self.index, max(count - 1, 0))
        self.states = {na.SENSOR: f"{count} notification{'s' if count != 1 else ''}"}
        rows = [dict(item, dismiss_key=self.dismiss_key(item)) for item in self.items]
        attrs = {"notifications": rows, "active_index": self.index, "paused": self.paused,
                 "pause_auto_resume_s": self.resume_after, "pause_resume_at": self.resume_at}
        # The gateway's cache drops nulls.
        self.attributes: dict[str, dict[str, Any]] = {na.SENSOR: {k: v for k, v in attrs.items() if v is not None}}

    def valid(self) -> bool:
        return self.live

    def owe(self, give_back: Callable[[Publisher], Awaitable[None]]) -> None:
        self.owed.append(give_back)

    def afterwards(self) -> Publisher:
        return self

    async def peek(self, entities: frozenset[str]) -> dict[str, tuple[str, dict[str, Any]]]:
        assert entities == {na.SENSOR}
        if self.away:
            raise ValueError("unavailable")
        return {na.SENSOR: (self.states[na.SENSOR], self.attributes[na.SENSOR])} if self.states else {}

    def command(self, name: str, payload: str = "{}") -> None:
        if name == "toggle_pause":
            self.paused = not self.paused
            self.resume_at = self.now + self.resume_after if self.paused and self.resume_after else None
        elif name in ("next", "previous") and self.items:
            self.index = (self.index + (1 if name == "next" else -1)) % len(self.items)
        elif name in ("dismiss", "dismiss_if_current") and self.items:
            if name == "dismiss_if_current":
                current = self.items[self.index]
                if not self.paused or json.loads(payload) != {"key": self.dismiss_key(current)}:
                    return
            del self.items[self.index]
            if self.index >= len(self.items):
                self.index = 0
        self.publish()

    async def call(self, domain: str, service: str, target: str | None, data: dict[str, Any], *, response: bool = False) -> dict[str, Any]:
        self.calls.append((domain, service, target, data, response))
        if self.error:
            raise ValueError(self.error)
        self.before_command()
        if self.deliver:
            self.command(data["command"], data["payload"])
        return {"context": {"id": "synthetic"}}

    @property
    def commands(self) -> list[str]:
        return [call[3]["command"] for call in self.calls]

    @property
    def names(self) -> list[str]:
        return [item["text"].removeprefix("Sample ") for item in self.items]


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch: pytest.MonkeyPatch) -> list[Callable[[], None]]:
    """Each check runs the next queued change instead of waiting."""
    steps: list[Callable[[], None]] = []

    async def sleep(_seconds: float) -> None:
        if steps:
            steps.pop(0)()

    monkeypatch.setattr(asyncio, "sleep", sleep)
    return steps


async def request(ctx: Publisher, body: dict[str, Any]) -> dict[str, Any]:
    try:
        return await na.handle(ctx, body)
    finally:
        while ctx.owed:
            await ctx.owed.pop()(ctx)


def run(ctx: Publisher, **body: Any) -> dict[str, Any]:
    return asyncio.run(request(ctx, body))


def refused(ctx: Publisher, **body: Any) -> str:
    with pytest.raises(ValueError) as caught:
        run(ctx, **body)
    return str(caught.value)


def token(ctx: Publisher) -> str:
    value = run(ctx, op="read")["notice"]["token"]
    assert isinstance(value, str)
    return value


def test_the_declaration_is_one_targetless_relay_and_two_extra_fields() -> None:
    assert na.SERVICES == {("script", "dashboard_notify_relay")} and na.TARGETS == frozenset()
    assert na.FIELDS == {"sensor.dashboard_notify_status": {"pause_resume_at", "pause_auto_resume_s"}}


def test_read_reports_the_notice_on_display_without_any_publisher_identifier() -> None:
    ctx = Publisher("a", "b", index=1, paused=True)
    result = run(ctx, op="read")
    assert result == {"paused": True, "resumeAt": int(NOW) + 600, "count": 2, "notice": {
        "text": "Sample b", "createdAt": int(NOW) - 60, "expiresAt": int(NOW) + 3600,
        "token": result["notice"]["token"], "dismissible": True}}
    assert "id-" not in json.dumps(result) and "source-" not in json.dumps(result) and ctx.calls == []
    assert ctx.dismiss_key(ctx.items[1]) not in json.dumps(result)


@pytest.mark.parametrize("key", [None, 123, "", "a" * 63, "g" * 64, "A" * 64, "a" * 64 + "\n"])
def test_missing_or_invalid_publisher_key_disables_only_dismissal(key: Any) -> None:
    ctx = Publisher("a", paused=True)
    item = ctx.attributes[na.SENSOR]["notifications"][0]
    if key is None:
        del item["dismiss_key"]  # previous publisher
    else:
        item["dismiss_key"] = key
    result = run(ctx, op="read")
    assert result["notice"]["dismissible"] is False
    assert refused(ctx, op="dismiss", notice=result["notice"]["token"]) == "conflict" and not ctx.calls
    assert run(ctx, op="pause", paused=False)["confirmed"] is True
    assert ctx.commands == ["toggle_pause"]


def test_the_confirmed_token_cannot_be_reused_with_another_publisher_key() -> None:
    ctx = Publisher("a", paused=True)
    target = token(ctx)
    ctx.attributes[na.SENSOR]["notifications"][0]["dismiss_key"] = "0" * 64
    assert refused(ctx, op="dismiss", notice=target) == "conflict" and not ctx.calls


def test_an_empty_list_reads_as_empty() -> None:
    assert run(Publisher(), op="read") == {"paused": False, "resumeAt": None, "count": 0, "notice": None}


@pytest.mark.parametrize("body", [
    {}, {"op": None}, {"op": "read", "x": 1}, {"op": "toggle_pause"}, {"op": "next"}, {"op": "pause"},
    {"op": "pause", "paused": 1}, {"op": "pause", "paused": "true"}, {"op": "pause", "paused": True, "command": "dismiss"},
    {"op": "dismiss"}, {"op": "dismiss", "notice": 0}, {"op": "dismiss", "notice": "id-a"}, {"op": "dismiss", "notice": "A" * 32},
    {"op": "dismiss", "notice": "0" * 32 + "\n"}, {"op": "dismiss", "notice": "0" * 32, "index": 0},
    {"op": ["dismiss"], "notice": "0" * 32},
])
def test_any_other_request_is_rejected_and_sends_nothing(body: dict[str, Any]) -> None:
    ctx = Publisher("a", paused=True)
    assert refused(ctx, **body) == "rejected" and ctx.calls == []


@pytest.mark.parametrize("body", [None, [], "read", [("op", "read")]])
def test_a_body_that_is_not_an_object_is_rejected(body: Any) -> None:
    with pytest.raises(ValueError, match="^rejected$"):
        asyncio.run(na.handle(Publisher("a"), body))


def _set(**changes: Any) -> Callable[[Publisher], None]:
    def change(ctx: Publisher) -> None:
        for key, value in changes.items():
            attrs = ctx.attributes[na.SENSOR]
            attrs.pop(key) if value is None else attrs.__setitem__(key, value)
    return change


def _item(**changes: Any) -> Callable[[Publisher], None]:
    return lambda ctx: ctx.attributes[na.SENSOR]["notifications"][1].update(changes)


@pytest.mark.parametrize("damage", [
    lambda ctx: setattr(ctx, "live", False),
    lambda ctx: setattr(ctx, "entities", frozenset()),
    lambda ctx: ctx.states.clear(),
    lambda ctx: ctx.states.update({na.SENSOR: "unavailable"}),
    lambda ctx: ctx.states.update({na.SENSOR: "3 notifications"}),
    lambda ctx: ctx.attributes.clear(),
    _set(notifications=None), _set(notifications={}), _set(active_index=None), _set(active_index=True), _set(active_index=-1),
    _set(active_index=2), _set(active_index=0.0), _set(paused=None), _set(paused="true"), _set(paused=1),
    _set(pause_resume_at=None), _set(pause_resume_at="soon"), _set(pause_resume_at=float("nan")),
    _set(pause_auto_resume_s=None), _set(pause_auto_resume_s=True),
    _item(id=None), _item(id=""), _item(id="id-a"), _item(id=7), _item(expires_at=None), _item(expires_at=float("inf")),
    _item(expires_at=10**400), _item(expires_at=True),
], ids=str)
def test_an_unreadable_publisher_is_unavailable_for_every_request(damage: Callable[[Publisher], None]) -> None:
    ctx = Publisher("a", "b", paused=True)
    target = token(ctx)
    damage(ctx)
    for body in ({"op": "read"}, {"op": "pause", "paused": False}, {"op": "dismiss", "notice": target}):
        assert refused(ctx, **body) == "unavailable"
    assert ctx.calls == []


def test_pause_and_resume_send_one_toggle_and_report_the_publisher_state() -> None:
    ctx = Publisher("a", "b")
    paused = run(ctx, op="pause", paused=True)
    assert paused["confirmed"] is True and paused["paused"] is True and paused["resumeAt"] == int(NOW) + 600
    assert ctx.calls == [("script", "dashboard_notify_relay", None, {"command": "toggle_pause", "payload": "{}"}, False)]
    assert run(ctx, op="pause", paused=False)["paused"] is False
    assert ctx.commands == ["toggle_pause"] * 2


@pytest.mark.parametrize("state", [True, False])
def test_a_state_another_display_already_set_is_never_toggled_back(state: bool) -> None:
    ctx = Publisher("a", "b", paused=state)
    assert run(ctx, op="pause", paused=state)["paused"] is state and ctx.calls == []


def test_an_empty_rotation_is_not_paused_but_can_be_resumed() -> None:
    assert refused(Publisher(), op="pause", paused=True) == "conflict"
    assert run(Publisher(paused=True), op="pause", paused=False)["paused"] is False


def test_an_acknowledged_toggle_that_changes_nothing_is_unconfirmed_and_not_repeated() -> None:
    ctx = Publisher("a", "b")
    ctx.deliver = False
    assert refused(ctx, op="pause", paused=True) == "unconfirmed" and ctx.commands == ["toggle_pause"]


def test_crossed_toggles_from_two_displays_are_reported_not_fought() -> None:
    ctx = Publisher("a", "b")
    ctx.before_command = lambda: ctx.command("toggle_pause")
    assert refused(ctx, op="pause", paused=True) == "unconfirmed" and ctx.commands == ["toggle_pause"]


def test_a_late_publisher_update_still_confirms(no_waiting: list[Callable[[], None]]) -> None:
    ctx = Publisher("a", "b")
    ctx.deliver = False
    no_waiting += [lambda: None, lambda: ctx.command("toggle_pause")]
    assert run(ctx, op="pause", paused=True)["paused"] is True


@pytest.mark.parametrize("left", [3.0, -1.0])
def test_a_resume_that_is_about_to_happen_by_itself_is_awaited(left: float, no_waiting: list[Callable[[], None]]) -> None:
    ctx = Publisher("a", "b", paused=True)
    ctx.resume_at = NOW + left
    ctx.publish()
    no_waiting.append(lambda: ctx.command("toggle_pause"))  # the publisher's own timer
    assert run(ctx, op="pause", paused=False)["paused"] is False and ctx.calls == []


def test_dismiss_removes_exactly_the_confirmed_notice_once() -> None:
    ctx = Publisher("a", "b", "c", index=1, paused=True)
    key = ctx.dismiss_key(ctx.items[1])
    result = run(ctx, op="dismiss", notice=token(ctx))
    assert result["confirmed"] is True and result["count"] == 2 and result["paused"] is True
    assert ctx.names == ["a", "c"] and result["notice"]["text"] == "Sample c"
    assert ctx.calls == [("script", "dashboard_notify_relay", None,
                          {"command": "dismiss_if_current", "payload": json.dumps({"key": key})}, False)]


def test_dismissing_the_last_notice_confirms_an_empty_list() -> None:
    ctx = Publisher("a", paused=True)
    result = run(ctx, op="dismiss", notice=token(ctx))
    assert result["confirmed"] is True and result["count"] == 0 and result["notice"] is None


def test_a_dismissal_works_when_the_publisher_never_resumes_by_itself() -> None:
    ctx = Publisher("a", paused=True)
    ctx.resume_after, ctx.resume_at = 0, None
    ctx.publish()
    assert run(ctx, op="dismiss", notice=token(ctx))["count"] == 0


def _next(ctx: Publisher) -> None:
    ctx.index = (ctx.index + 1) % len(ctx.items)


def _arrive_and_follow(ctx: Publisher) -> None:
    """One arrives above and the display is turned back: the index moved, the notice did not."""
    ctx.items.insert(0, ctx.item("new"))
    _next(ctx)


def _change(**changes: Any) -> Callable[[Publisher], None]:
    return lambda ctx: ctx.items[ctx.index].update(changes)


@pytest.mark.parametrize("change", [
    _next,
    lambda ctx: ctx.items.insert(0, ctx.item("new")),  # arrives above: the same index is another notice
    lambda ctx: ctx.items.pop(0),  # an earlier one goes: the same index is another notice
    lambda ctx: ctx.command("dismiss"),
    lambda ctx: ctx.command("toggle_pause"),
    lambda ctx: setattr(ctx, "resume_at", NOW + na.QUIET),
    lambda ctx: setattr(ctx, "resume_at", NOW - 60),
    lambda ctx: ctx.items[0].update(expires_at=NOW + na.QUIET),
    _change(expires_at=NOW + na.QUIET), _change(expires_at=NOW - 1),
    _change(created_at=NOW - 1), _change(text="Sample other"), _change(id="id-z"),
    _change(private=True), _change(text="Visit https://example.test"),
], ids=str)
def test_a_change_before_the_tap_arrives_sends_nothing(change: Callable[[Publisher], None]) -> None:
    ctx = Publisher("a", "b", "c", index=1, paused=True)
    target = token(ctx)
    change(ctx)
    ctx.publish()
    assert refused(ctx, op="dismiss", notice=target) == "conflict" and ctx.calls == []


@pytest.mark.parametrize("change", [
    lambda ctx: ctx.items.append(ctx.item("new")),
    lambda ctx: ctx.items[2].update(expires_at=NOW + 1),  # a later one: the index cannot move
    _arrive_and_follow,
], ids=str)
def test_a_change_that_leaves_the_same_notice_on_display_does_not_block(change: Callable[[Publisher], None]) -> None:
    ctx = Publisher("a", "b", "c", index=1, paused=True)
    target = token(ctx)
    change(ctx)
    ctx.publish()
    assert run(ctx, op="dismiss", notice=target)["confirmed"] is True and "b" not in ctx.names


def test_two_notices_with_the_same_words_have_different_tokens() -> None:
    ctx = Publisher("a", "a2", paused=True)
    ctx.items[1]["text"] = ctx.items[0]["text"]
    ctx.publish()
    first = token(ctx)
    _next(ctx)
    ctx.publish()
    assert token(ctx) != first and refused(ctx, op="dismiss", notice=first) == "conflict"


def test_a_rotating_or_hidden_notice_is_never_offered_for_dismissal() -> None:
    assert run(Publisher("a"), op="read")["notice"]["dismissible"] is False
    ctx = Publisher("a", "b", paused=True)
    ctx.items[0]["private"] = True
    ctx.publish()
    result = run(ctx, op="read")
    assert result["notice"] is None and result["count"] == 2


@pytest.mark.parametrize("race", [
    _next, lambda ctx: ctx.items.insert(0, ctx.item("new")), lambda ctx: ctx.items.pop(0),
    lambda ctx: ctx.command("toggle_pause"), _change(created_at=NOW), _change(text="Edited"),
], ids=["next", "arrival", "expiry", "resume", "reused id", "edit"])
def test_a_race_after_the_last_check_cannot_remove_the_replacement(race: Callable[[Publisher], None]) -> None:
    ctx = Publisher("a", "b", "c", index=1, paused=True)
    target = token(ctx)
    survivors: list[str] = []

    def before() -> None:
        race(ctx)
        ctx.publish()
        survivors.extend(ctx.names)

    ctx.before_command = before
    assert refused(ctx, op="dismiss", notice=target) == "unconfirmed"
    assert ctx.names == survivors and ctx.commands == ["dismiss_if_current"]


def test_another_display_dismissing_first_confirms_the_result_and_spares_the_next_notice() -> None:
    ctx = Publisher("a", "b", "c", index=1, paused=True)
    ctx.before_command = lambda: ctx.command("dismiss")
    assert run(ctx, op="dismiss", notice=token(ctx))["confirmed"] is True
    assert ctx.names == ["a", "c"] and ctx.commands == ["dismiss_if_current"]


def test_an_acknowledged_dismissal_that_changes_nothing_is_unconfirmed_and_not_repeated() -> None:
    ctx = Publisher("a", "b", paused=True)
    ctx.deliver = False
    assert refused(ctx, op="dismiss", notice=token(ctx)) == "unconfirmed" and ctx.commands == ["dismiss_if_current"]


def test_losing_the_session_or_the_reading_after_the_call_is_unconfirmed() -> None:
    for lose in (lambda ctx: setattr(ctx, "live", False), lambda ctx: ctx.states.clear()):
        ctx = Publisher("a", "b", paused=True)
        target = token(ctx)
        ctx.deliver = False
        ctx.before_command = lambda ctx=ctx, lose=lose: lose(ctx)  # type: ignore[misc]
        assert refused(ctx, op="dismiss", notice=target) == "unconfirmed" and len(ctx.calls) == 1


@pytest.mark.parametrize(("error", "code"), [("unavailable", "unavailable"), ("unconfirmed", "unconfirmed"), ("private detail", "unconfirmed")])
def test_a_failed_call_passes_on_a_fixed_code_only(error: str, code: str) -> None:
    ctx = Publisher("a", "b", paused=True)
    ctx.error = error
    assert refused(ctx, op="dismiss", notice=token(ctx)) == code and len(ctx.calls) == 1


def named(ctx: Publisher, op: str, name: str, created: Any = int(NOW) - 60) -> dict[str, Any]:
    return run(ctx, op=op, text=f"Sample {name}", createdAt=created)


@pytest.mark.parametrize(("start", "wanted", "turns"), [
    (0, "a", []), (0, "b", ["next"]), (0, "c", ["next", "next"]), (0, "e", ["previous"]), (4, "a", ["next"]),
    (3, "b", ["previous", "previous"]),
])
def test_show_pauses_first_and_takes_the_shorter_way_to_the_named_notice(start: int, wanted: str, turns: list[str]) -> None:
    ctx = Publisher("a", "b", "c", "d", "e", index=start)
    result = named(ctx, "show", wanted)
    assert ctx.commands == ["toggle_pause", *turns]
    assert result["confirmed"] is True and result["paused"] is True and result["notice"]["text"] == f"Sample {wanted}"
    assert ctx.names[ctx.index] == wanted
    # Already paused: nothing is toggled, so a second display cannot be set turning again.
    ctx.calls.clear()
    named(ctx, "show", wanted)
    assert ctx.commands == [] and ctx.paused


def test_show_steps_past_a_withheld_notice_and_never_names_one() -> None:
    ctx = Publisher("a", "b", "c")
    ctx.items[1]["private"] = True
    ctx.items.append(ctx.item("d"))
    ctx.publish()
    assert named(ctx, "show", "c")["notice"]["text"] == "Sample c" and ctx.names[ctx.index] == "c"
    ctx.calls.clear()
    assert refused(ctx, op="show", text="Sample b", createdAt=int(NOW) - 60) == "conflict" and ctx.calls == []


@pytest.mark.parametrize("op", ["show", "clear"])
def test_a_notice_that_is_gone_or_named_twice_or_from_another_time_sends_nothing(op: str) -> None:
    ctx = Publisher("a", "b")
    for text, created in (("Sample z", int(NOW) - 60), ("Sample a", int(NOW) - 61), ("Sample a", None)):
        assert refused(ctx, op=op, text=text, createdAt=created) == "conflict"
    ctx.items.append(ctx.item("a", id="id-other"))
    ctx.publish()
    assert refused(ctx, op=op, text="Sample a", createdAt=int(NOW) - 60) == "conflict"
    assert ctx.calls == [] and len(ctx.items) == 3


def test_a_notice_that_goes_while_it_pauses_is_not_turned_to() -> None:
    ctx = Publisher("a", "b", "c")

    def leave() -> None:
        ctx.items = [item for item in ctx.items if item["text"] != "Sample b"]

    ctx.before_command = leave
    assert refused(ctx, op="show", text="Sample b", createdAt=int(NOW) - 60) == "conflict"
    assert ctx.commands == ["toggle_pause"]


@pytest.mark.parametrize("paused", [False, True])
def test_clear_dismisses_only_the_named_notice_and_gives_back_the_rotation_it_paused(paused: bool) -> None:
    ctx = Publisher("a", "b", "c", paused=paused)
    result = named(ctx, "clear", "b")
    assert result["confirmed"] is True and ctx.names == ["a", "c"] and ctx.paused is paused
    turns = ["next", "dismiss_if_current"]
    assert ctx.commands == (turns if paused else ["toggle_pause", *turns, "toggle_pause"])
    assert "dismiss" not in ctx.commands, "the legacy positional dismissal is never sent"


def test_clear_dismisses_nothing_when_another_display_turns_first() -> None:
    ctx = Publisher("a", "b", "c")

    def other_display() -> None:
        if ctx.commands[-1] == "dismiss_if_current":
            ctx.index = 2

    ctx.before_command = other_display
    assert refused(ctx, op="clear", text="Sample b", createdAt=int(NOW) - 60) == "unconfirmed"
    assert ctx.names == ["a", "b", "c"] and ctx.paused is False


def test_clear_of_a_notice_about_to_end_dismisses_nothing_and_resumes() -> None:
    ctx = Publisher("a", "b")
    ctx.items[0]["expires_at"] = NOW + 5
    ctx.publish()
    assert refused(ctx, op="clear", text="Sample a", createdAt=int(NOW) - 60) == "conflict"
    assert ctx.commands == ["toggle_pause", "toggle_pause"] and ctx.names == ["a", "b"] and ctx.paused is False


CLEAR = {"op": "clear", "text": "Sample b", "createdAt": int(NOW) - 60}


@pytest.mark.parametrize(("last", "left"), [("toggle_pause", ["a", "b", "c"]), ("next", ["a", "b", "c"]), ("dismiss_if_current", ["a", "c"])])
@pytest.mark.parametrize("paused", [False, True])
def test_a_display_that_leaves_during_a_dismissal_leaves_the_rotation_as_it_was(last: str, left: list[str], paused: bool) -> None:
    ctx = Publisher("a", "b", "c", paused=paused)

    def leave() -> None:
        ctx.live = ctx.live and ctx.commands[-1] != last

    ctx.before_command = leave
    if paused and last == "toggle_pause":
        ctx.live = False  # there is no pause to send
        assert refused(ctx, **CLEAR) == "unavailable"
        left = ["a", "b", "c"]
    else:
        assert refused(ctx, **CLEAR) == "unconfirmed"
    assert ctx.names == left and ctx.paused is paused
    assert ctx.commands.count("toggle_pause") == (0 if paused else 2)


def test_a_pause_that_had_not_shown_yet_is_given_back_once_it_does(no_waiting: list[Callable[[], None]]) -> None:
    ctx = Publisher("a", "b")
    ctx.deliver = False

    def leave() -> None:
        ctx.live = False

    ctx.before_command = leave

    def arrive() -> None:
        ctx.deliver = True
        ctx.command("toggle_pause")

    no_waiting.extend([lambda: None, lambda: None, arrive])
    assert refused(ctx, **CLEAR) == "unconfirmed"
    assert ctx.commands == ["toggle_pause", "toggle_pause"] and ctx.paused is False


@pytest.mark.parametrize("again", [False, True])
def test_a_rotation_that_somebody_set_meanwhile_stays_as_they_set_it(again: bool) -> None:
    ctx = Publisher("a", "b", "c")

    def somebody() -> None:
        if ctx.commands[-1] != "next":
            return
        ctx.live = False
        ctx.command("toggle_pause")
        if again:
            ctx.now += 2
            ctx.command("toggle_pause")

    ctx.before_command = somebody
    assert refused(ctx, **CLEAR) == "unconfirmed"
    assert ctx.commands == ["toggle_pause", "next"] and ctx.paused is again


@pytest.mark.parametrize("error", [ValueError("unavailable"), Refused("unconfirmed", "not_found")])
def test_a_pause_that_was_never_sent_gives_nothing_back(error: ValueError, no_waiting: list[Callable[[], None]]) -> None:
    ctx = Publisher("a", "b")

    def fail() -> None:
        # Somebody else pauses right after.
        no_waiting.append(lambda: ctx.command("toggle_pause"))
        raise error

    ctx.before_command = fail
    assert refused(ctx, **CLEAR) == str(error)
    if no_waiting:
        no_waiting.pop()()
    assert ctx.paused is True and ctx.commands == ["toggle_pause"]


def test_nothing_is_sent_while_nobody_knows_what_the_publisher_shows(no_waiting: list[Callable[[], None]]) -> None:
    ctx = Publisher("a", "b", "c")
    kept: dict[str, str] = {}

    def lose() -> None:
        if ctx.commands[-1] == "next":
            ctx.live, ctx.away = False, True

    ctx.before_command = lose

    def back(readable: bool) -> Callable[[], None]:
        def step() -> None:
            assert ctx.commands == ["toggle_pause", "next"]
            ctx.away = False
            if not readable:
                kept.update(ctx.states)
                ctx.states[na.SENSOR] = "unavailable"
            else:
                ctx.states.update(kept)
        return step

    no_waiting.extend([*[lambda: None] * (na.CHECKS + 5), back(False), lambda: None, back(True)])
    assert refused(ctx, **CLEAR) == "unconfirmed"
    assert ctx.commands == ["toggle_pause", "next", "toggle_pause"] and ctx.paused is False


def test_giving_back_sends_one_toggle_and_says_when_it_changed_nothing() -> None:
    ctx = Publisher("a", "b", "c")

    def deaf() -> None:
        ctx.deliver = ctx.commands.count("toggle_pause") < 2

    ctx.before_command = deaf
    with pytest.raises(ValueError, match="unconfirmed"):
        run(ctx, **CLEAR)
    assert ctx.commands == ["toggle_pause", "next", "dismiss_if_current", "toggle_pause"] and ctx.paused is True


def test_a_pause_that_shows_too_late_to_be_given_back_is_told() -> None:
    ctx = Publisher("a", "b")
    with pytest.raises(ValueError, match="unconfirmed"):
        asyncio.run(na._give_back(ctx, hold=na.Hold(asked=True)))
    assert ctx.commands == []


def test_giving_back_tries_again_only_what_never_left() -> None:
    ctx = Publisher("a", "b", "c")

    def cut() -> None:
        if ctx.commands.count("toggle_pause") == 2:
            raise ValueError("unavailable")

    ctx.before_command = cut
    assert named(ctx, "clear", "b")["confirmed"] is True
    assert ctx.commands[2:] == ["dismiss_if_current", "toggle_pause", "toggle_pause"] and ctx.paused is False


def test_a_pause_about_to_end_by_itself_is_left_to_that(no_waiting: list[Callable[[], None]]) -> None:
    ctx = Publisher("a", "b", "c")

    def late() -> None:
        if ctx.commands[-1] == "next":
            ctx.live = False
            ctx.now = NOW + 600 - na.RESUME_SOON
            no_waiting.extend([lambda: None, lambda: ctx.command("toggle_pause")])

    ctx.before_command = late
    assert refused(ctx, **CLEAR) == "unconfirmed"
    assert ctx.commands == ["toggle_pause", "next"] and ctx.paused is False


def test_an_undelivered_turn_is_never_reported_as_done() -> None:
    ctx = Publisher("a", "b", paused=True)
    ctx.deliver = False
    assert refused(ctx, op="show", text="Sample b", createdAt=int(NOW) - 60) == "unconfirmed"
    assert refused(ctx, op="clear", text="Sample b", createdAt=int(NOW) - 60) == "unconfirmed"
    assert ctx.names == ["a", "b"] and "dismiss_if_current" not in ctx.commands


def test_one_request_never_stands_for_more_than_sixteen_turns() -> None:
    ctx = Publisher(*(f"n{number}" for number in range(40)))
    assert refused(ctx, op="show", text="Sample n20", createdAt=int(NOW) - 60) == "conflict"
    assert ctx.commands == ["toggle_pause"]
    assert named(ctx, "show", "n16")["notice"]["text"] == "Sample n16" and ctx.commands.count("next") == 16


@pytest.mark.parametrize("body", [
    {"op": "show"}, {"op": "show", "text": "Sample a"}, {"op": "show", "text": "", "createdAt": None},
    {"op": "show", "text": "x" * 513, "createdAt": None}, {"op": "show", "text": 1, "createdAt": None},
    {"op": "show", "text": "Sample a", "createdAt": True}, {"op": "show", "text": "Sample a", "createdAt": 1.5},
    {"op": "clear", "text": "Sample a", "createdAt": 1, "index": 0}, {"op": "clear", "text": "Sample a"},
])
def test_show_and_clear_accept_exactly_one_shape(body: dict[str, Any]) -> None:
    ctx = Publisher("a")
    assert refused(ctx, **body) == "rejected" and ctx.calls == []
