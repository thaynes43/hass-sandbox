"""Local SQLite store for the family countdown module (OP1296).

Holds one ordered list of countdowns plus the rotation settings, and applies
the three contract edits with an optimistic revision check. Standard library
only: no network, no Home Assistant, no AppDaemon, no images.

Model (plain ``dict``)::

    {"revision": int, "active_index": int, "rotation_interval_s": int,
     "countdowns": [{"id": str, "title": str, "subtitle": str,
                     "target_datetime": str}, ...]}

A new store reads revision 0, index 0, interval 15 and no countdowns.

Edits, exactly these shapes (any extra or missing key is a ``ValueError``)::

    {"command": "save_countdown", "revision": int,
     "payload": {"id": str, "title": str, "subtitle": str, "target_datetime": str}}
    {"command": "delete_countdown", "revision": int, "payload": {"id": str}}
    {"command": "set_rotation_interval", "revision": int,
     "payload": {"seconds": int}}

Rules:

* ``revision`` must equal the stored revision, or the edit raises
  ``Conflict`` and changes nothing. The store never retries. Every accepted
  edit increments the revision by exactly one, including a save that changes no
  field.
* ``save_countdown`` with ``id == ""`` creates a row at the end of the list with a
  new UUID4 string. Any other id must be a canonical lowercase UUID string that
  is currently stored; a missing (for example deleted) id is a ``Conflict``. An
  update keeps the row's position.
* ``delete_countdown`` needs the exact stored id and the current revision; the
  confirmation prompt is the client's job. A missing id is a ``Conflict``.
* ``title`` is trimmed and must be 1..80 characters; ``subtitle`` is kept as given
  and may be empty, up to 120 characters. Lengths count UTF-16 code units, as a
  browser does, so astral characters count twice. Control characters and
  unpaired surrogates are refused.
* ``target_datetime`` is exactly ``YYYY-MM-DDTHH:mm`` (civil local time, no
  seconds, no offset) and must name a real calendar date and time.
* ``seconds`` is an integer 1..120. ``bool`` is never accepted as an integer.
* At most ``MAX_COUNTDOWNS`` rows are stored.

Each call opens its own connection and closes it before returning, so no file
handle outlives a call. Writes run in one ``BEGIN IMMEDIATE`` transaction and
roll back on any error. All SQL is constant text with bound parameters.

Limits: the store cannot tell whether a civil time falls in a daylight-saving
gap or overlap, since it carries no zone. ``active_index`` is persisted but no
edit changes it, apart from clamping to the last surviving position on delete, or 0 when empty.
"""

from __future__ import annotations

import re
import sqlite3
import unicodedata
import uuid
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Any, Final, TypedDict

SCHEMA_VERSION: Final = 1
MAX_COUNTDOWNS: Final = 100
TITLE_MAX: Final = 80
SUBTITLE_MAX: Final = 120
INTERVAL_MIN: Final = 1
INTERVAL_MAX: Final = 120
DEFAULT_INTERVAL: Final = 15
BUSY_TIMEOUT_S: Final = 5.0

_TARGET_RE: Final = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}")
_TARGET_FMT: Final = "%Y-%m-%dT%H:%M"

_SCHEMA: Final = (
    """
    CREATE TABLE settings (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        revision INTEGER NOT NULL CHECK (revision >= 0),
        active_index INTEGER NOT NULL CHECK (active_index >= 0),
        rotation_interval_s INTEGER NOT NULL
            CHECK (rotation_interval_s BETWEEN 1 AND 120)
    ) STRICT
    """,
    """
    CREATE TABLE countdowns (
        seq INTEGER PRIMARY KEY,
        id TEXT NOT NULL UNIQUE CHECK (length(id) = 36),
        title TEXT NOT NULL CHECK (length(title) BETWEEN 1 AND 80),
        subtitle TEXT NOT NULL CHECK (length(subtitle) <= 120),
        target_datetime TEXT NOT NULL CHECK (length(target_datetime) = 16)
    ) STRICT
    """,
    (
        "INSERT INTO settings (id, revision, active_index, rotation_interval_s)"
        " VALUES (1, 0, 0, 15)"
    ),
)


class Countdown(TypedDict):
    id: str
    title: str
    subtitle: str
    target_datetime: str


class Model(TypedDict):
    revision: int
    active_index: int
    rotation_interval_s: int
    countdowns: list[Countdown]


class Conflict(ValueError):
    """The edit's revision is stale, or it names an id that is not stored."""


_COMMANDS: Final = {
    "save_countdown": frozenset({"id", "title", "subtitle", "target_datetime"}),
    "delete_countdown": frozenset({"id"}),
    "set_rotation_interval": frozenset({"seconds"}),
}
_EDIT_KEYS: Final = frozenset({"command", "revision", "payload"})


def _is_int(value: object) -> bool:
    return type(value) is int


def _utf16_len(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _clean_text(value: object, field: str, *, maximum: int, trim: bool) -> str:
    if type(value) is not str:
        raise ValueError(f"{field}_type")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError(f"{field}_encoding") from None
    if any(unicodedata.category(ch) == "Cc" for ch in value):
        raise ValueError(f"{field}_control")
    text = value.strip() if trim else value
    if _utf16_len(text) > maximum:
        raise ValueError(f"{field}_length")
    return text


def _clean_target(value: object) -> str:
    if type(value) is not str or not _TARGET_RE.fullmatch(value):
        raise ValueError("target_datetime_format")
    try:
        parsed = datetime.strptime(value, _TARGET_FMT)
    except ValueError:
        raise ValueError("target_datetime_value") from None
    if parsed.isoformat(timespec="minutes") != value:
        raise ValueError("target_datetime_value")
    return value


def _clean_id(value: object, *, allow_new: bool) -> str:
    if type(value) is not str:
        raise ValueError("id_type")
    if value == "" and allow_new:
        return value
    try:
        canonical = str(uuid.UUID(value))
    except ValueError:
        raise ValueError("id_format") from None
    if canonical != value:
        raise ValueError("id_format")
    return value


def _validate(edit: object) -> tuple[str, int, dict[str, Any]]:
    if type(edit) is not dict or set(edit) != _EDIT_KEYS:
        raise ValueError("edit_shape")
    command = edit["command"]
    if type(command) is not str or command not in _COMMANDS:
        raise ValueError("command")
    revision = edit["revision"]
    if not _is_int(revision) or revision < 0:
        raise ValueError("revision")
    payload = edit["payload"]
    if type(payload) is not dict or set(payload) != _COMMANDS[command]:
        raise ValueError("payload_shape")

    clean: dict[str, Any]
    if command == "save_countdown":
        title = _clean_text(payload["title"], "title", maximum=TITLE_MAX, trim=True)
        if not title:
            raise ValueError("title_empty")
        clean = {
            "id": _clean_id(payload["id"], allow_new=True),
            "title": title,
            "subtitle": _clean_text(
                payload["subtitle"], "subtitle", maximum=SUBTITLE_MAX, trim=False
            ),
            "target_datetime": _clean_target(payload["target_datetime"]),
        }
    elif command == "delete_countdown":
        clean = {"id": _clean_id(payload["id"], allow_new=False)}
    else:
        seconds = payload["seconds"]
        if not _is_int(seconds) or not INTERVAL_MIN <= seconds <= INTERVAL_MAX:
            raise ValueError("seconds")
        clean = {"seconds": seconds}
    return command, revision, clean


class Store:
    """Countdown model persisted in one local SQLite file."""

    def __init__(self, path: Path) -> None:
        if not isinstance(path, Path):
            raise TypeError("path")
        if str(path) == ":memory:" or str(path).startswith("file:"):
            raise ValueError("path")
        if not path.parent.is_dir():
            raise ValueError("path_parent")
        self._path = path
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._path, timeout=BUSY_TIMEOUT_S, isolation_level=None)
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def _initialize(self) -> None:
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                version = conn.execute("PRAGMA user_version").fetchone()[0]
                if version == 0:
                    for statement in _SCHEMA:
                        conn.execute(statement)
                    conn.execute("PRAGMA user_version = 1")  # == SCHEMA_VERSION
                elif version != SCHEMA_VERSION:
                    raise ValueError("schema_version")
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise

    @staticmethod
    def _model(conn: sqlite3.Connection) -> Model:
        revision, active_index, interval = conn.execute(
            "SELECT revision, active_index, rotation_interval_s"
            " FROM settings WHERE id = 1"
        ).fetchone()
        rows = conn.execute(
            "SELECT id, title, subtitle, target_datetime FROM countdowns ORDER BY seq"
        ).fetchall()
        return {
            "revision": revision,
            "active_index": active_index,
            "rotation_interval_s": interval,
            "countdowns": [
                {"id": i, "title": t, "subtitle": s, "target_datetime": d}
                for i, t, s, d in rows
            ],
        }

    def read(self) -> Model:
        """Return the committed model as a fresh plain dict."""
        with closing(self._connect()) as conn:
            conn.execute("BEGIN")
            try:
                return self._model(conn)
            finally:
                conn.execute("ROLLBACK")

    def apply(self, edit: dict[str, Any]) -> Model:
        """Apply one contract edit atomically and return the committed model.

        Raises ``ValueError`` for a malformed edit and ``Conflict`` for a stale
        revision or an unknown id; neither changes the store.
        """
        command, revision, payload = _validate(edit)
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                current = conn.execute(
                    "SELECT revision FROM settings WHERE id = 1"
                ).fetchone()[0]
                if revision != current:
                    raise Conflict("stale_revision")
                conn.execute("UPDATE settings SET revision = revision + 1 WHERE id = 1")
                if command == "save_countdown":
                    self._save(conn, payload)
                elif command == "delete_countdown":
                    self._delete(conn, payload["id"])
                else:
                    conn.execute(
                        "UPDATE settings SET rotation_interval_s = ? WHERE id = 1",
                        (payload["seconds"],),
                    )
                model = self._model(conn)
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
        return model

    @staticmethod
    def _save(conn: sqlite3.Connection, payload: dict[str, Any]) -> None:
        values = (payload["title"], payload["subtitle"], payload["target_datetime"])
        if payload["id"] == "":
            count = conn.execute("SELECT count(*) FROM countdowns").fetchone()[0]
            if count >= MAX_COUNTDOWNS:
                raise ValueError("too_many_countdowns")
            conn.execute(
                "INSERT INTO countdowns (id, title, subtitle, target_datetime)"
                " VALUES (?, ?, ?, ?)",
                (str(uuid.uuid4()), *values),
            )
            return
        cursor = conn.execute(
            "UPDATE countdowns SET title = ?, subtitle = ?, target_datetime = ?"
            " WHERE id = ?",
            (*values, payload["id"]),
        )
        if cursor.rowcount != 1:
            raise Conflict("unknown_id")

    @staticmethod
    def _delete(conn: sqlite3.Connection, countdown_id: str) -> None:
        cursor = conn.execute("DELETE FROM countdowns WHERE id = ?", (countdown_id,))
        if cursor.rowcount != 1:
            raise Conflict("unknown_id")
        conn.execute(
            "UPDATE settings SET active_index = min(active_index,"
            " (SELECT max(0, count(*) - 1) FROM countdowns)) WHERE id = 1"
        )
