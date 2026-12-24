"""Family countdown editor. AppDaemon owns state, image generation and storage.

FIELDS needs the original scoped attributes, before compact_countdowns drops
editor fields. A relay ACK only means requested. The editor checks subsequent
read snapshots, including the publisher's own generating / artwork changes.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from panel_gateway.art_reference import art_revision, countdown_art
from panel_gateway.countdown_rows import published_target
from panel_gateway.countdown_style import SLIDERS, countdown_style, integer
from panel_gateway.photo_reference import REVISION, lasting_key, photo_revision
from panel_gateway.summaries import family_text

_SENSOR = "sensor.countdown_status"
_RELAY = ("script", "countdown_relay")
FIELDS: dict[str, frozenset[str]] = {
    _SENSOR: frozenset({"countdowns", "rotation_interval_s"}),
}
SERVICES: frozenset[tuple[str, str]] = frozenset({_RELAY})
TARGETS: frozenset[str] = frozenset()

_MAX_ROWS = 100
# UTF-16 units, matching the editor's fields. The wall's own editor has no limit, so these only bound a request.
_LINE_LIMIT = 255
_PROMPT_LIMIT = 16_384
_ID = re.compile(r"[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}")
_MINUTE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}")
_WRITE_KEYS = {
    "add": {"draft", "generate"},
    "edit": {"key", "draft"},
    "generate": {"key", "prompt"},
    "delete": {"key", "confirm"},
    "interval": {"seconds"},
}


class CardContext(Protocol):
    """Structural subset of the shared gateway context for this isolated adapter."""

    @property
    def states(self) -> Mapping[str, str]: ...
    @property
    def attributes(self) -> Mapping[str, Mapping[str, Any]]: ...
    @property
    def entities(self) -> frozenset[str]: ...
    def valid(self) -> bool: ...
    async def call(
        self, domain: str, service: str, target: str | None, data: dict[str, Any],
        *, response: bool = False,
    ) -> dict[str, Any]: ...


def _too_long(value: str, limit: int) -> bool:
    return len(value) > limit or len(value.encode("utf-16-le", "surrogatepass")) > 2 * limit


def _text(value: object, limit: int, *, required: bool = False, lines: bool = False) -> str:
    if not isinstance(value, str) or _too_long(value, limit) or (required and not value.strip()):
        raise ValueError("rejected")
    try:
        return family_text(value, lines=lines)
    except ValueError:
        raise ValueError("rejected") from None


def _minute(value: object) -> str:
    if not isinstance(value, str) or not _MINUTE.fullmatch(value):
        raise ValueError("rejected")
    try:
        datetime.fromisoformat(value)
    except ValueError:
        raise ValueError("rejected") from None
    return value


def _draft(value: object) -> dict[str, Any]:
    if not isinstance(value, Mapping) or value.keys() != {"title", "subtitle", "target", "prompt", "style"}:
        raise ValueError("rejected")
    return {
        "title": _text(value["title"], _LINE_LIMIT, required=True),
        "subtitle": _text(value["subtitle"], _LINE_LIMIT),
        "target": _minute(value["target"]),
        "prompt": _text(value["prompt"], _PROMPT_LIMIT, lines=True),
        "style": countdown_style(value["style"], published=False),
    }


def _saved(item: Mapping[str, Any]) -> tuple[dict[str, Any], str]:
    """One saved row for the editor, and why it cannot be changed here, or "".

    A row that no editor here would have saved never costs the others theirs. Without a usable date
    or style it starts empty or as a new one does, and saving repairs it. Text that is withheld
    or too long cannot be sent back whole, so its row can only be looked at and deleted.
    """
    draft: dict[str, Any] = {}
    locked = ""
    for name, field, limit in (
        ("title", "title", _LINE_LIMIT), ("subtitle", "subtitle", _LINE_LIMIT), ("prompt", "image_prompt", _PROMPT_LIMIT),
    ):
        value = item.get(field)
        try:
            draft[name] = _text("" if value is None else value, limit, lines=name == "prompt")
        except ValueError:
            draft[name] = ""
            long = isinstance(value, str) and _too_long(value, limit)
            locked = "Too long to edit here" if long else "Cannot be shown here"
    try:
        draft["target"] = published_target(item.get("target_datetime"))
    except ValueError:
        draft["target"] = ""
    try:
        draft["style"] = countdown_style(item["text_style"], published=True)
    except ValueError:
        draft["style"] = countdown_style({}, published=True)
    return draft, locked


@dataclass
class _Snapshot:
    model: dict[str, Any]
    # Only the server can turn a panel key into an AppDaemon ID.
    ids: dict[str, str]


def _snapshot(ctx: CardContext) -> _Snapshot:
    state = ctx.states.get(_SENSOR)
    if (
        not ctx.valid() or _SENSOR not in ctx.entities
        or not isinstance(state, str) or state.strip().lower() in ("", "unknown", "unavailable")
    ):
        raise ValueError("unavailable")
    attrs = ctx.attributes.get(_SENSOR, {})
    if not isinstance(attrs, Mapping) or "countdowns" not in attrs:
        raise ValueError("unavailable")
    entries = attrs.get("countdowns")
    if not isinstance(entries, list) or len(entries) > _MAX_ROWS:
        raise ValueError("unavailable")
    seconds = integer(attrs.get("rotation_interval_s"), 1, 120, published=True)
    rows: list[dict[str, Any]] = []
    ids: dict[str, str] = {}
    seen: set[str] = set()
    remaining: list[str] = []
    for item in entries:
        if not isinstance(item, Mapping) or "id" not in item:
            raise ValueError("unavailable")
        uid = item.get("id")
        if not isinstance(uid, str) or not _ID.fullmatch(uid) or uid in seen:
            raise ValueError("unavailable")
        seen.add(uid)
        if any(item.get(flag, False) is not False for flag in ("private", "hidden")):
            continue
        # A compact Home row cannot be used to overwrite missing edit fields.
        if "text_style" not in item or "image_prompt" not in item:
            raise ValueError("unavailable")
        if item.get("image_filename", "") not in ("", f"{uid}.png"):
            raise ValueError("unavailable")
        generating = item.get("generating", False)
        if generating in ("true", "false"):
            generating = generating == "true"
        if type(generating) is not bool:
            raise ValueError("unavailable")
        text = item.get("countdown_text")
        if not isinstance(text, str) or not re.fullmatch(r"(?:NOW|[0-9]{1,7}D [0-9]{1,2}H [0-9]{1,2}M)?", text):
            raise ValueError("unavailable")
        remaining.append(text)
        # A locked row stays visible. It can be deleted, which needs none of its text, and nothing else.
        draft, locked = _saved(item)
        art = art_revision(countdown_art(item)) if item.get("image_url") == f"/local/countdown/images/{uid}.png" else None
        key = lasting_key("countdown-row:" + uid)
        ids[key] = uid
        rows.append({
            **({"locked": locked} if locked else {}),
            "key": key, "draft": draft, "generating": generating, "art": art,
            "expired": item.get("countdown_text") == "",
        })
    # Rotation and minute ticks do not invalidate a draft. Editing, deleting,
    # reordering, expiration or image changes do. So does a gateway that starts again:
    # what was sent to the one before it is never carried out late.
    model: dict[str, Any] = {"seconds": seconds, "rows": rows, "canAdd": len(entries) < _MAX_ROWS}
    model["revision"] = photo_revision("countdown-edit:" + json.dumps(model, sort_keys=True))
    for row, text in zip(rows, remaining, strict=True):
        row["remaining"] = text
    return _Snapshot(model, ids)


def _command(snapshot: _Snapshot, body: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    op = body.get("op")
    if not isinstance(op, str) or op not in _WRITE_KEYS or body.keys() != _WRITE_KEYS[op] | {"op", "revision"}:
        raise ValueError("rejected")
    model = snapshot.model
    if not isinstance(body["revision"], str) or not REVISION.fullmatch(body["revision"]):
        raise ValueError("rejected")
    if body["revision"] != model["revision"]:
        raise ValueError("conflict")
    if op == "interval":
        seconds = integer(body["seconds"], 1, 120)
        if seconds == model["seconds"]:
            raise ValueError("rejected")
        return "set_rotation_interval", {"seconds": seconds}

    payload: dict[str, Any] = {}
    if op != "add":
        key = body["key"]
        if not isinstance(key, str) or key not in snapshot.ids:
            raise ValueError("rejected")
        row = next(row for row in model["rows"] if row["key"] == key)
        if row["generating"]:
            raise ValueError("busy")
        if "locked" in row and op != "delete":
            raise ValueError("rejected")
        payload["id"] = snapshot.ids[key]
        if op == "delete":
            if body["confirm"] is not True:
                raise ValueError("rejected")
            return "delete_countdown", payload
        if op == "generate":
            payload["prompt"] = _text(body["prompt"], _PROMPT_LIMIT, required=True, lines=True)
            return "generate_image", payload

    draft = _draft(body["draft"])
    if op == "add":
        if not model["canAdd"] or type(body["generate"]) is not bool:
            raise ValueError("rejected")
        if body["generate"]:
            if not draft["prompt"].strip():
                raise ValueError("rejected")
            payload["auto_generate"] = True
    elif draft == row["draft"]:
        raise ValueError("rejected")

    style = draft["style"]
    payload.update(
        title=draft["title"], subtitle=draft["subtitle"],
        target_datetime=draft["target"], image_prompt=draft["prompt"],
        text_style={
            **{field: style[name] for name, field, *_ in SLIDERS},
            "color": style["color"], "text_shadow": style["shadow"],
        },
    )
    return "save_countdown", payload


async def handle(ctx: CardContext, body: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(body, dict) or "op" not in body:
        raise ValueError("rejected")
    try:
        snapshot = _snapshot(ctx)
    except ValueError:
        raise ValueError("unavailable") from None
    if body == {"op": "read"}:
        return snapshot.model
    command, payload = _command(snapshot, body)
    if not ctx.valid():
        raise ValueError("unavailable")
    try:
        await ctx.call(*_RELAY, None, {"command": command, "payload": json.dumps(payload, separators=(",", ":"))})
    except ValueError as exc:
        code = str(exc)
        if code not in ("rejected", "unavailable", "conflict", "unconfirmed", "busy"):
            raise ValueError("unconfirmed") from None
        raise
    if not ctx.valid():
        raise ValueError("unconfirmed")
    return {"requested": True}
