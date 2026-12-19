"""The wall photo frame's server-only image reference (OP1310).

PhotoFrameViewerApp publishes ``image_url`` on its status sensor as exactly
``/local/photo-frame/live/<generation>/photo_<4 digits>.jpg``. The gateway keeps that
path only in its upstream cache, after this check, and never sends it to a browser.
Browsers see only :func:`photo_revision`: a keyed SHA-256 prefix that names the
current frame without revealing the path, the generation or anything else. The key
is random per process, so revisions are unguessable and never outlive the process.
"""

from __future__ import annotations

import hashlib
import re
import secrets
from typing import Final

PHOTO_URL_KEY: Final = "image_url"
_PATH = re.compile(r"/local/photo-frame/live/(?:0|[1-9][0-9]{0,8})/photo_[0-9]{4}\.jpg", re.ASCII)
REVISION = re.compile(r"[0-9a-f]{24}", re.ASCII)
_KEY: Final = secrets.token_bytes(32)


def photo_reference(value: object) -> str | None:
    """The exact publisher path, or ``None`` for anything else (fail closed, never trimmed)."""
    if isinstance(value, str) and _PATH.fullmatch(value):
        return value
    return None


def photo_revision(path: str) -> str:
    """24 lowercase hex characters naming ``path`` for this process only."""
    return hashlib.sha256(_KEY + path.encode("ascii")).hexdigest()[:24]
