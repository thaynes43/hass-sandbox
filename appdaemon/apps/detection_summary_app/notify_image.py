"""Per-run notification image, served by Home Assistant's local media source.

A push notification needs an image URL that names one run's picture and keeps
naming it. ``/api/camera_proxy/<camera>`` serves whatever the stable
``local_file`` camera points at *now*, so a phone that fetches late, or
retries, can get the next run's picture (OP1249).

Each run's generated image is copied to
``<media_ha_dir>/<subdir>/<run_id>.<ext>`` and published as
``<url_base>/<subdir>/<run_id>.<ext>``. Home Assistant serves its
``media_dirs.local`` directory at ``/media/local/...`` behind normal
authentication. The Companion apps send their auth header for that relative
URL, and the Nabu Casa remote URL serves it the same way. ``/config/www``
(``/local/...``) is not used because Home Assistant serves it without
authentication.
"""

from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Optional
from urllib.parse import quote

# Run ids are uuid4 strings; anything else could escape the directory.
_SAFE_RUN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")
_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp"}


@dataclass(frozen=True)
class NotifyImageConfig:
    enabled: bool
    # Home Assistant path of the media source's ``local`` directory.
    media_ha_dir: str
    # URL path Home Assistant serves ``media_ha_dir`` at.
    url_base: str
    # Folder under ``media_ha_dir`` for this bundle, e.g. ``detection-summary/garage``.
    subdir: str
    # Newest images kept in ``subdir``; older ones are deleted after each publish.
    keep: int


def _clean_rel(path: str) -> str:
    parts = [p for p in PurePosixPath(str(path or "")).parts if p not in ("", "/", ".")]
    if any(p == ".." for p in parts):
        raise ValueError(f"notify image subdir must not contain '..': {path!r}")
    return "/".join(parts)


def notify_image_ha_dir(cfg: NotifyImageConfig) -> str:
    """Home Assistant path of the folder that holds this bundle's notification images."""
    base = str(PurePosixPath(cfg.media_ha_dir))
    rel = _clean_rel(cfg.subdir)
    return f"{base}/{rel}" if rel else base


def notify_image_filename(run_id: str, suffix: str) -> Optional[str]:
    """``<run_id><suffix>``, or None when run_id is not a safe single path segment."""
    rid = str(run_id or "").strip()
    if not _SAFE_RUN_ID.match(rid):
        return None
    ext = str(suffix or "").lower()
    if ext not in _IMAGE_SUFFIXES:
        ext = ".png"
    return f"{rid}{ext}"


def notify_image_url(cfg: NotifyImageConfig, filename: str) -> str:
    """Relative, URL-encoded media-source URL for ``filename`` in this bundle's folder."""
    base = "/" + str(cfg.url_base or "").strip("/")
    rel = _clean_rel(cfg.subdir)
    path = f"{rel}/{filename}" if rel else filename
    return f"{base}/{quote(path, safe='/')}"


def publish_notify_image(*, src: Path, dest: Path) -> None:
    """Copy ``src`` to ``dest`` atomically, so Home Assistant never serves a partial file."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f".{dest.name}.tmp")
    try:
        shutil.copyfile(src, tmp)
        os.replace(tmp, dest)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def prune_notify_images(folder: Path, keep: int) -> int:
    """Delete all but the ``keep`` newest images in ``folder``. Returns the deleted count."""
    keep = max(1, int(keep))
    if not folder.is_dir():
        return 0
    images = []
    for p in folder.iterdir():
        if p.name.startswith(".") or p.suffix.lower() not in _IMAGE_SUFFIXES or not p.is_file():
            continue
        try:
            images.append((p.stat().st_mtime, p.name, p))
        except OSError:
            continue
    images.sort(reverse=True)
    deleted = 0
    for _mtime, _name, p in images[keep:]:
        try:
            p.unlink()
            deleted += 1
        except OSError:
            continue
    return deleted
