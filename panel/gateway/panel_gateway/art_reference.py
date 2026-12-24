"""Server-only artwork references for Home movie, countdown and notice rows (OP1327).

Three AppDaemon publishers already feed images to the Home Assistant cards. The gateway
keeps a published image path only in its upstream cache, only when it is exactly one of
these shapes, and never sends it to a browser:

* MediaDashboardApp ``categories[*][*].poster``:
  ``/local/media-dashboard/posters/(tmdb|plex)-<number>.jpg?t=<mtime>``
* CountdownApp ``countdowns[*].image_url`` with ``image_version``, joined as its card does:
  ``/local/countdown/images/<uuid4>.png`` then ``?v=<mtime>`` when the version is not 0
* DashboardNotifyApp ``notifications[*].image_url``:
  ``/local/dashboard-notify/<name>.png`` then an optional ``?v=<mtime>``
* DashboardNotifyApp ``placeholder_url``, its picture for a time without notices:
  ``/local/dashboard-notify/no_notifications_<time>.png`` then an optional ``?v=<mtime>``

A fourth shape is HA's own cover proxy for one media player, without its access token:
``/api/media_player_proxy/media_player.<name>?cache=<hash of the cover>``. HA serves it only
to a caller with a credential, so no publisher may choose what is read there: the path is
built from the player the policy binds to Home's speaker card. Of the player's attribute
only a :class:`Cover` is kept, and one that names another player is refused.

Anything else is rejected whole (never trimmed or repaired): another directory, a hidden
or nested file, a path segment over 128 characters, an encoded or non-ASCII character,
or an unknown query. A placeholder is never the picture of a notice, and is named only
while no notice is shown, as ``idleArt``. Browsers see only
``art`` (or ``idleArt``), :func:`panel_gateway.photo_reference.photo_revision` of the path: 24 lowercase
hex characters, keyed per process, which reveal no path, ID or file time.

This module imports only the policy and the photo reference, so every row module may
use it without an import cycle.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Final

from panel_gateway.photo_reference import REVISION, photo_revision
from panel_gateway.policy import Policy

ART_KEY: Final = "art"
POSTER_KEY: Final = "poster"
IMAGE_URL_KEY: Final = "image_url"
IMAGE_VERSION_KEY: Final = "image_version"
# The picture HA serves itself comes first: with it, ``entity_picture`` is on another host.
COVER_KEYS: Final = ("entity_picture_local", "entity_picture")
IDLE_KEY: Final = "idleArt"
IDLE_URL_KEY: Final = "placeholder_url"
HOME_VIEW: Final = "home"
ROW_LISTS: Final = ("movieRows", "countdowns", "notices")
MAX_PATH_SEGMENT: Final = 128  # includes the extension, excludes the query

_MAX_PATH = 255
_NUMBER = r"(?:0|[1-9][0-9]{0,11})"
_UUID4 = r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"
_POSTER = re.compile(rf"/local/media-dashboard/posters/(?:tmdb|plex)-{_NUMBER}\.jpg\?t={_NUMBER}", re.ASCII)
_COUNTDOWN_FILE = re.compile(rf"/local/countdown/images/{_UUID4}\.png", re.ASCII)
_COUNTDOWN = re.compile(rf"/local/countdown/images/{_UUID4}\.png(?:\?v=[1-9][0-9]{{0,11}})?", re.ASCII)
_NOTICE = re.compile(
    rf"/local/dashboard-notify/(?=[a-z0-9_-]{{1,{MAX_PATH_SEGMENT - len('.png')}}}\.png)"
    r"(?!no_notifications_)[a-z0-9]+(?:[_-][a-z0-9]+){0,15}\.png"
    rf"(?:\?v={_NUMBER})?",
    re.ASCII,
)
_IDLE = re.compile(rf"/local/dashboard-notify/no_notifications_{_NUMBER}\.png(?:\?v={_NUMBER})?", re.ASCII)
_PLAYER = re.compile(r"/api/media_player_proxy/media_player\.[a-z0-9_]{1,64}\?cache=[0-9a-f]{8,64}", re.ASCII)
# HA's own ``entity_picture`` for a player: an access token, then the hash of the cover.
_ENTITY_PICTURE = re.compile(
    r"/api/media_player_proxy/(media_player\.[a-z0-9_]{1,64})\?token=[A-Za-z0-9_-]{1,128}&cache=([0-9a-f]{8,64})", re.ASCII
)
_MAX_VERSION = 999_999_999_999
_MAX_LISTED = 1024  # entries read from one published list when collecting current paths


def _match(pattern: re.Pattern[str], value: object) -> str | None:
    if isinstance(value, str) and len(value) <= _MAX_PATH and pattern.fullmatch(value):
        return value
    return None


def poster_art(value: object) -> str | None:
    """A published movie poster path, exactly as MediaDashboardApp writes it, else ``None``."""
    return _match(_POSTER, value)


def notice_art(value: object) -> str | None:
    """A published notification image path, exactly as DashboardNotifyApp writes it, else ``None``."""
    return _match(_NOTICE, value)


def idle_art(value: object) -> str | None:
    """The published picture for a time without notices, exactly as DashboardNotifyApp writes it, else ``None``.

    It is kept apart from :func:`art_reference`, which goes on refusing it as any row's picture.
    """
    return _match(_IDLE, value)


def player_art(value: object) -> str | None:
    """A media player's cover on HA's proxy, with the cover's hash and no token, else ``None``."""
    return _match(_PLAYER, value)


@dataclass(frozen=True, slots=True)
class Cover:
    """What is kept of a player's ``entity_picture``: who it says it belongs to, and its hash.

    Not a tuple: code that writes out every cached attribute as JSON then fails, and tells nobody the entity.
    """

    player: str
    digest: str


def player_cover(value: object) -> Cover | None:
    """Read HA's ``entity_picture`` for a player, or ``None`` for a picture anywhere else.

    The token is dropped here, before anything is cached: it opens the picture to whoever
    reads it, and it changes when nothing about the cover did.
    """
    match = _ENTITY_PICTURE.fullmatch(value) if isinstance(value, str) and len(value) <= _MAX_PATH else None
    return Cover(*match.groups()) if match else None


def shown_cover(entity: str, attributes: Mapping[str, object]) -> str | None:
    """The path of ``entity``'s own cover, built from ``entity``; ``None`` when either attribute names another player."""
    covers = [cover for key in COVER_KEYS if isinstance(cover := attributes.get(key), Cover)]
    if not covers or any(cover.player != entity for cover in covers):
        return None
    return player_art(f"/api/media_player_proxy/{entity}?cache={covers[0].digest}")


def countdown_art(entry: object) -> str | None:
    """One countdown's image path, joined from ``image_url`` and ``image_version`` as its card does.

    The publisher writes the bare file path and the file time separately; version 0 means
    it could not read the time, and the card then requests the bare path. A missing or
    malformed version yields ``None``: nothing is guessed.
    """
    if not isinstance(entry, Mapping):
        return None
    path = _match(_COUNTDOWN_FILE, entry.get(IMAGE_URL_KEY))
    version = entry.get(IMAGE_VERSION_KEY)
    if path is None or type(version) is not int or not 0 <= version <= _MAX_VERSION:
        return None
    return f"{path}?v={version}" if version else path


def countdown_path(value: object) -> bool:
    """True for a countdown's image, with or without its version."""
    return _match(_COUNTDOWN, value) is not None


def art_reference(value: object) -> str | None:
    """The exact approved publisher path, or ``None`` for anything else (fail closed, never trimmed)."""
    for pattern in (_POSTER, _COUNTDOWN, _NOTICE, _PLAYER):
        path = _match(pattern, value)
        if path is not None:
            return path
    return None


def art_revision(path: str | None) -> str | None:
    """The opaque ``art`` value for an approved path; ``None`` for no path or an unapproved one."""
    if path is None or art_reference(path) is None:
        return None
    return photo_revision(path)


def _listed(value: object) -> Iterator[object]:
    if isinstance(value, (list, tuple)) and len(value) <= _MAX_LISTED:
        yield from value


def _cached_paths(entity: str, data: Mapping[str, object]) -> Iterator[str]:
    """Every approved path one entity's cached attributes stand for, in any of the four shapes."""
    if (cover := shown_cover(entity, data)) is not None:
        yield cover
    listing = data.get("categories")
    for path in _listed(getattr(listing, ART_KEY, None)):  # movie_rows.MovieListing.art
        if (poster := poster_art(path)) is not None:
            yield poster
    for entry in _listed(data.get("countdowns")):
        if (image := countdown_art(entry)) is not None:
            yield image
    for item in _listed(data.get("notifications")):
        if isinstance(item, Mapping) and (image := notice_art(item.get(IMAGE_URL_KEY))) is not None:
            yield image
    if (idle := idle_art(data.get(IDLE_URL_KEY))) is not None:
        yield idle


def _projected(model: Mapping[str, object]) -> set[str]:
    """Every ``art`` value on the speaker and in the rows a projected view actually carries."""
    found: set[str] = set()
    for value in model.values():
        if not isinstance(value, Mapping):
            continue
        arts = [value.get(IDLE_KEY), value.get(ART_KEY)]
        for name in ROW_LISTS:
            arts += [row.get(ART_KEY) for row in _listed(value.get(name)) if isinstance(row, Mapping)]
        found.update(art for art in arts if isinstance(art, str) and REVISION.fullmatch(art))
    return found


def current_art(
    policy: Policy,
    states: Mapping[str, str],
    attributes: Mapping[str, Mapping[str, object]],
    view_id: str = HOME_VIEW,
) -> dict[str, str]:
    """Map each ``art`` revision that Home, or another view, shows right now to its approved server-only path.

    ``states`` and ``attributes`` are the upstream cache, exactly what the gateway projects
    from. The view is projected with the same policy, so a path is returned only when its
    revision is on the speaker, is the idle picture, or is in a movie, countdown or notice row that projection carries: nothing from a
    hidden, private, invalid, deduplicated or capped row, another view, an unbound
    publisher or an unavailable source. There is no path input: a caller can only look up
    a revision in this map.
    """
    view = policy.views.get(view_id)
    if view is None:
        return {}
    projected = _projected(policy.project(view_id, states, attributes))
    if not projected:
        return {}
    current: dict[str, str] = {}
    for key in view.features:
        for entity in policy.features[key].entities:
            data = attributes.get(entity)
            if not isinstance(data, Mapping):
                continue
            for path in _cached_paths(entity, data):
                revision = photo_revision(path)
                if revision in projected:
                    current[revision] = path
    return current
