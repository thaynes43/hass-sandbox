"""The wall photo frame's server-only image reference (OP1310).

PhotoFrameViewerApp publishes ``image_url`` on its status sensor as exactly
``/local/photo-frame/live/<generation>/photo_<4 digits>.jpg``. The gateway keeps that
path only in its upstream cache, after this check, and never sends it to a browser.
Browsers see only :func:`photo_revision`: a keyed SHA-256 prefix that names a
frame without revealing the path, the generation or anything else. The key
is random per process, so revisions are unguessable and never outlive the process.

The photos on either side of the current one share its folder. Their names come from
the options of the publisher's own picker, as on the original dashboard card.
"""

from __future__ import annotations

import hashlib
import re
import secrets
from collections.abc import Mapping
from typing import Final

PHOTO_URL_KEY: Final = "image_url"
PHOTO_PUBLISHER: Final = "sensor.wall_display_photo_frame_status"
PHOTO_PICKER: Final = "input_select.wall_display_photo_frame_image"
PHOTO_OPTIONS_KEY: Final = "options"
_FETCHER: Final = "sensor.immich_fetcher_status"
PHOTO_REACH: Final = 3  # how far from the current photo a display may look
_MAX_ALBUM: Final = 100  # the publisher's own limit
_NAME = re.compile(r"photo_[0-9]{4}\.jpg", re.ASCII)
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


def lasting_key(name: str) -> str:
    """The same form for a row, the same in every process, so that an open form finds its row again.

    Only for a name that nobody can guess, such as a random UUID. Never for an address or a revision.
    """
    return hashlib.sha256(name.encode()).hexdigest()[:24]


def photo_names(value: object) -> tuple[str, ...] | None:
    """The picker's options when every one is a publisher file name, else ``None`` (fail closed)."""
    if not isinstance(value, list) or not 0 < len(value) <= _MAX_ALBUM:
        return None
    if any(not isinstance(name, str) or not _NAME.fullmatch(name) for name in value) or len(set(value)) != len(value):
        return None
    return tuple(value)


def photo_album(attributes: Mapping[str, Mapping[str, object]]) -> tuple[tuple[str, ...], int] | None:
    """The paths of the photos on rotation, in order, and the current one's place among them.

    A binding without the picker falls back to the publisher's numbering and the size of the
    latest fetch. Without either, the album is the current photo alone.
    """
    path = photo_reference(attributes.get(PHOTO_PUBLISHER, {}).get(PHOTO_URL_KEY))
    if path is None:
        return None
    folder, name = path.rsplit("/", 1)
    names = attributes.get(PHOTO_PICKER, {}).get(PHOTO_OPTIONS_KEY)
    if not isinstance(names, tuple) or name not in names:
        count = attributes.get(_FETCHER, {}).get("last_fetch_count")
        if not isinstance(count, int) or not int(name[6:10]) < count <= _MAX_ALBUM:
            count = None
        names = (name,) if count is None else tuple(f"photo_{n:04}.jpg" for n in range(count))
    return tuple(f"{folder}/{item}" for item in names), names.index(name)


def photo_rail(attributes: Mapping[str, Mapping[str, object]]) -> dict[str, object] | None:
    """The opaque names of the photos around the current one, for a swipe, and its place in the album."""
    if (album := photo_album(attributes)) is None:
        return None
    paths, place = album
    count = len(paths)
    if count < 2 and PHOTO_OPTIONS_KEY not in attributes.get(PHOTO_PICKER, {}):
        return None  # there may be others, but nothing here names them
    around = range(count) if count <= 2 * PHOTO_REACH else range(place - PHOTO_REACH, place + PHOTO_REACH + 1)
    return {"photos": [photo_revision(paths[index % count]) for index in around], "place": place + 1, "of": count}


def nearby_photo(album: tuple[tuple[str, ...], int], revision: str, reach: int) -> str | None:
    """The path ``revision`` names within ``reach`` places of the current photo, wrapping at the ends."""
    paths, place = album
    if not REVISION.fullmatch(revision):
        return None
    for step in range(min(reach, len(paths) // 2) + 1):
        for index in (place + step, place - step):
            path = paths[index % len(paths)]
            if photo_revision(path) == revision:
                return path
    return None
