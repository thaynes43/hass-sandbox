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
from html import unescape
from typing import Any, Protocol

from panel_gateway.art_reference import art_revision, countdown_art
from panel_gateway.photo_reference import REVISION, photo_revision
from panel_gateway.summaries import _INTERNAL_NAME, _NOTICE_ID, _UNSAFE_TEXT

_SENSOR = "sensor.countdown_status"
_RELAY = ("script", "countdown_relay")
FIELDS: dict[str, frozenset[str]] = {
    _SENSOR: frozenset({"countdowns", "rotation_interval_s"}),
}
SERVICES: frozenset[tuple[str, str]] = frozenset({_RELAY})
TARGETS: frozenset[str] = frozenset()

_MAX_ROWS = 100
_PROMPT_LIMIT = 4096  # UTF-16 units, matching the editor textarea.
_ID = re.compile(r"[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}")
_MINUTE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}")
_COLOR = re.compile(r"#[a-fA-F0-9]{6}")
_SENSITIVE = re.compile(
    r"\b(?:bearer\s+|(?:token|password|api[_ -]?key|secret)\s*[:=]|[a-z0-9_-]{40,})",
    re.IGNORECASE | re.ASCII,
)
# Client field, publisher field, min, max, legacy default from the deployed editor.
_SLIDERS = (
    ("size", "font_size", 20, 80, 50),
    ("titleSize", "title_size", 10, 40, 24),
    ("position", "position_y", 0, 100, 70),
    ("titlePosition", "title_position_y", 0, 100, 8),
)
_STYLE_KEYS = {"color", "shadow", *(name for name, *_ in _SLIDERS)}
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


def _integer(value: object, low: int, high: int, *, published: bool = False) -> int:
    if published and isinstance(value, str) and re.fullmatch("[0-9]{1,3}", value):
        value = int(value)
    if type(value) is not int or not low <= value <= high:
        raise ValueError("rejected")
    return value


def _too_long(value: str, limit: int) -> bool:
    return len(value) > limit or len(value.encode("utf-16-le")) > 2 * limit


def _text(value: object, limit: int, *, required: bool = False, multiline: bool = False) -> str:
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError("rejected")
    # Use Home's plain-text checks without its shorter summary line limit.
    # Scan whole lines so links or encoded markup cannot straddle a chunk.
    plain = value.replace("\n", " ") if multiline else value
    if (
        (required and not value.strip())
        or not plain.isprintable()
        or _too_long(value, limit)
        or _UNSAFE_TEXT.search(plain)
        or unescape(plain) != plain
        or _INTERNAL_NAME.search(value)
        or _NOTICE_ID.search(value)
        or _SENSITIVE.search(value)
    ):
        raise ValueError("rejected")
    return value if multiline else value.strip()


def _minute(value: object) -> str:
    if not isinstance(value, str) or not _MINUTE.fullmatch(value):
        raise ValueError("rejected")
    try:
        datetime.fromisoformat(value)
    except ValueError:
        raise ValueError("rejected") from None
    return value


def _style(value: object, *, published: bool) -> dict[str, Any]:
    if not isinstance(value, Mapping) or (not published and value.keys() != _STYLE_KEYS):
        raise ValueError("rejected")
    color = value.get("color", "#ffd24a")
    if not isinstance(color, str) or not _COLOR.fullmatch(color):
        raise ValueError("rejected")
    shadow = value.get("text_shadow", True) if published else value["shadow"]
    if published and shadow in ("true", "false"):
        shadow = shadow == "true"
    if type(shadow) is not bool:
        raise ValueError("rejected")
    style: dict[str, Any] = {"color": color.lower(), "shadow": shadow}
    for name, field, low, high, default in _SLIDERS:
        raw = value.get(field, default) if published else value[name]
        style[name] = _integer(raw, low, high, published=published)
    return style


def _draft(value: object, *, published: bool) -> dict[str, Any]:
    if not isinstance(value, Mapping) or "title" not in value:
        raise ValueError("rejected")
    if not published and value.keys() != {"title", "subtitle", "target", "prompt", "style"}:
        raise ValueError("rejected")
    target = value.get("target_datetime" if published else "target")
    if published and isinstance(target, str) and target.endswith(":00") and len(target) == 19:
        target = target[:16]
    return {
        "title": _text(value.get("title"), 80, required=True),
        "subtitle": _text(value.get("subtitle", ""), 120),
        "target": _minute(target),
        "prompt": _text(value.get("image_prompt" if published else "prompt"), _PROMPT_LIMIT, multiline=True),
        "style": _style(value.get("text_style" if published else "style"), published=published),
    }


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
    seconds = _integer(attrs.get("rotation_interval_s"), 1, 120, published=True)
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
        # The publisher does not cap its textarea. Keep an oversized row
        # visible, but withhold its text and omit the key from all write targets.
        prompt = item["image_prompt"]
        oversized = isinstance(prompt, str) and _too_long(prompt, _PROMPT_LIMIT)
        draft = _draft({**item, "image_prompt": ""} if oversized else item, published=True)
        art = art_revision(countdown_art(item)) if item.get("image_url") == f"/local/countdown/images/{uid}.png" else None
        key = photo_revision("countdown-row:" + uid)
        if not oversized:
            ids[key] = uid
        rows.append({
            **({"promptTooLong": True} if oversized else {}),
            "key": key, "draft": draft, "generating": generating, "art": art,
            "expired": item.get("countdown_text") == "",
        })
    # Rotation and minute ticks do not invalidate a draft. Editing, deleting,
    # reordering, expiration or image changes do.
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
        seconds = _integer(body["seconds"], 1, 120)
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
        payload["id"] = snapshot.ids[key]
        if op == "delete":
            if body["confirm"] is not True:
                raise ValueError("rejected")
            return "delete_countdown", payload
        if op == "generate":
            payload["prompt"] = _text(body["prompt"], _PROMPT_LIMIT, required=True, multiline=True)
            return "generate_image", payload

    draft = _draft(body["draft"], published=False)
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
            **{field: style[name] for name, field, *_ in _SLIDERS},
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
