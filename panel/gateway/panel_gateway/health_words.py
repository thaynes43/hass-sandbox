"""The words of the house's own health checks, without what is not for a wall (C-04 to C-06).

The Health sheet shows the names, readings and notes that the deployed card shows. A checker writes
them for its administrator, though, so they can quote an address, a link, a path, a secret or an
exception. ``words`` leaves those out and puts "…" in their place. An entity or an ID in snake case
reads as words. Nothing here is ever logged.
"""

from __future__ import annotations

import re
import unicodedata

_READ = 2000  # No published text is longer. More is not worth reading.
_LONG = re.compile(r"\S{65,}")  # No word is. It also keeps the patterns below quick on any text.
# "token=…", "password: …", "Bearer …".
_SECRET = re.compile(
    r"(?<![\w.-])[\w.-]*?(?:token|secret|passw(?:or)?d|passphrase|pwd|api[_ -]?key|credential|authorization|cookie)[\w-]*"
    r"[\"']?\s*[:=]\s*(?:(?:bearer|basic)\s+)?(?:\"[^\"]*\"|'[^']*'|\S+)|\b(?:bearer|basic)\s+\S{8,}", re.IGNORECASE,
)
_DOMAINS = (
    "binary_sensor|sensor|switch|light|lock|climate|cover|fan|camera|media_player|device_tracker|button|number"
    "|select|event|update|person|timer|script|automation|image|stt|tts|conversation|assist_satellite|input_[a-z]+"
)
# An entity: a known domain, or an object with an underscore, which no host name has.
_ENTITY = re.compile(
    rf"(?<![\w.@/-])(?:(?:{_DOMAINS})\.([a-z0-9_]+)|[a-z_]{{2,20}}\.([a-z0-9]+(?:_[a-z0-9]+)+))(?![\w-]*\.\w|[\w:/@-])"
)
_SNAKE = re.compile(r"(?<![\w-])[A-Za-z0-9]+(?:_+[A-Za-z0-9]+)+(?![\w-])")
_TIME = re.compile(r"(?:20[0-9]{2}-[0-9]{2}-[0-9]{2}T)?[0-9]{1,2}:[0-9]{2}(?::[0-9]{2})?")
_PRIVATE = re.compile(
    r"://|^www\.|\S@\S|\\|~|0x[0-9a-f]{4,}"
    r"|[0-9]{1,3}(?:\.[0-9]{1,3}){3}"  # IPv4
    r"|(?:[0-9a-f]{0,4}:){2,}|[0-9a-f]{2}(?:-[0-9a-f]{2}){5}"  # IPv6 and MAC
    r"|[a-z0-9_-]*[a-z][a-z0-9_-]*:[0-9]{2,5}(?![0-9])"  # host:port
    r"|(?<![\w.])(?:[a-z0-9_-]+\.)+[a-z]{2,24}(?![\w-])"  # a host or file name
    r"|[0-9a-f]{12,}|(?=[a-z+=]*[0-9])[a-z0-9+=]{16,}|[a-z0-9+=]{25,}",  # an ID, a key, a hash
    re.IGNORECASE,
)
# "142/180", "45s/300s" and "STT/TTS" are no paths.
_FRACTION = re.compile(r"[0-9][\w.%]{0,7}/[0-9][\w.%]{0,7}|[A-Za-z]{1,3}/[A-Za-z]{1,3}")
# "Error: " and an exception. Only its reason is for reading.
_FAILURE = re.compile(r"((?:[A-Za-z]+ ){0,4}(?:error(?: reading state)?|failed)): (.+?)( \(attempt [^()]*\))?", re.IGNORECASE)
_REASONS = (
    ("refused", "connection refused"), ("timed out|timeout", "timed out"), ("unreachable|no route", "not reachable"),
    ("name or service|resolution|getaddrinfo|resolve", "address not found"), ("reset|disconnected", "connection lost"),
    ("401|403|unauthori|forbidden", "not authorized"), ("cannot connect|connect call failed", "cannot connect"),
    ("certificate|sslerror", "certificate problem"),
)


def _word(word: str) -> str:
    """One word between two spaces, with the brackets and stops around it."""
    parts = re.fullmatch(r"([(\[{<\"']*)(.*?)([)\]}>\"',;:.!?…]*)", word)
    if parts is None:
        return "…"
    before, core, after = parts.groups()
    if not _TIME.fullmatch(core) and (_PRIVATE.search(core) or "/" in core and not _FRACTION.fullmatch(core)):
        core = "…"
    return before + _SNAKE.sub(lambda found: re.sub("_+", " ", found[0]), core) + after


def words(raw: object, limit: int) -> str | None:
    """The text a person can read in it, at most ``limit`` characters long. ``None`` if nothing is left."""
    if type(raw) is not str:
        return None
    if len(raw) > _READ:
        raw = raw[:_READ].rpartition(" ")[0]
    # A control or format character could hide or turn what follows.
    text = "".join(" " if unicodedata.category(char)[0] in "CZ" else char for char in raw).strip()
    text = _SECRET.sub("…", _LONG.sub("…", text))
    text = _ENTITY.sub(lambda found: (found[1] or found[2]).replace("_", " ").strip(), text)
    text = " ".join(map(_word, text.split()))
    if failure := _FAILURE.fullmatch(text):
        name, reason, attempt = failure.groups()
        if re.search(r"[\[\]{}<>()='\"…]", reason):
            known = next((plain for pattern, plain in _REASONS if re.search(pattern, reason, re.IGNORECASE)), "")
            text = name + (known and ": " + known) + (attempt or "")
    text = re.sub(r" ?[(\[{<\"'][\s…]*[)\]}>\"']", "", text)
    text = re.sub(r"…(?:[\s,;?&]*…)+", "…", text).strip()
    if not re.search(r"\w", text):
        return None
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"
