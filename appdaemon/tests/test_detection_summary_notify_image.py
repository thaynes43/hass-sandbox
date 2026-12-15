"""Per-run notification image helpers (OP1249).

The push attachment must name one run's image under Home Assistant's local media
source (``/media/local/...``, authenticated), never the mutable camera proxy and
never ``/config/www`` (served without authentication).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

_APPS = Path(__file__).resolve().parents[1] / "apps"
if str(_APPS) not in sys.path:
    sys.path.insert(0, str(_APPS))

from detection_summary_app.notify_image import (  # noqa: E402
    NotifyImageConfig,
    notify_image_filename,
    notify_image_ha_dir,
    notify_image_url,
    prune_notify_images,
    publish_notify_image,
)


def _cfg(**overrides) -> NotifyImageConfig:
    base = dict(
        enabled=True,
        media_ha_dir="/media/local",
        url_base="/media/local",
        subdir="detection-summary/garage",
        keep=3,
    )
    base.update(overrides)
    return NotifyImageConfig(**base)


class TestPaths:
    def test_ha_dir_is_under_the_local_media_dir(self):
        assert notify_image_ha_dir(_cfg()) == "/media/local/detection-summary/garage"

    def test_url_is_the_relative_media_source_path(self):
        url = notify_image_url(_cfg(), "36b0389d-58e2-44de-bdc0-716c208a34d4.png")
        assert url == "/media/local/detection-summary/garage/36b0389d-58e2-44de-bdc0-716c208a34d4.png"

    def test_url_is_never_the_unauthenticated_www_path(self):
        url = notify_image_url(_cfg(), "r1.png")
        assert not url.startswith("/local/")
        assert "camera_proxy" not in url

    def test_url_is_percent_encoded(self):
        url = notify_image_url(_cfg(subdir="detection summary/front door"), "r1.png")
        assert url == "/media/local/detection%20summary/front%20door/r1.png"

    def test_url_base_slashes_are_normalised(self):
        assert notify_image_url(_cfg(url_base="media/local/"), "r1.png").startswith("/media/local/detection-summary/")

    def test_subdir_cannot_escape_the_media_dir(self):
        with pytest.raises(ValueError):
            notify_image_ha_dir(_cfg(subdir="../www"))
        with pytest.raises(ValueError):
            notify_image_url(_cfg(subdir="detection-summary/../../config"), "r1.png")

    @pytest.mark.parametrize("subdir", ["", ".", "/", "./", None])
    def test_subdir_must_not_be_the_media_dir_itself(self, subdir):
        """Pruning keeps only `keep` images, so the media dir itself must never be the folder."""
        with pytest.raises(ValueError):
            notify_image_ha_dir(_cfg(subdir=subdir))
        with pytest.raises(ValueError):
            notify_image_url(_cfg(subdir=subdir), "r1.png")

    @pytest.mark.parametrize("run_id", ["", "../x", "a/b", ".hidden", "x" * 200, None, "r1\nx", "r1/"])
    def test_unsafe_run_ids_get_no_filename(self, run_id):
        assert notify_image_filename(run_id, ".png") is None

    def test_filename_keeps_a_known_image_suffix(self):
        assert notify_image_filename("r-1_a", ".JPG") == "r-1_a.jpg"
        assert notify_image_filename("r1", ".exe") == "r1.png"


class TestPublishAndPrune:
    def test_publish_copies_atomically_and_leaves_no_temp_file(self, tmp_path):
        src = tmp_path / "runs" / "r1" / "generated.png"
        src.parent.mkdir(parents=True)
        src.write_bytes(b"\x89PNG\r\n\x1a\nrun-one")
        dest = tmp_path / "local" / "detection-summary" / "garage" / "r1.png"

        publish_notify_image(src=src, dest=dest)

        assert dest.read_bytes() == src.read_bytes()
        assert [p.name for p in dest.parent.iterdir()] == ["r1.png"]

    def test_republish_replaces_the_file(self, tmp_path):
        src = tmp_path / "generated.png"
        dest = tmp_path / "out" / "r1.png"
        src.write_bytes(b"first")
        publish_notify_image(src=src, dest=dest)
        src.write_bytes(b"second")
        publish_notify_image(src=src, dest=dest)
        assert dest.read_bytes() == b"second"

    def test_failed_copy_leaves_no_temp_file(self, tmp_path):
        dest = tmp_path / "out" / "r1.png"
        with pytest.raises(OSError):
            publish_notify_image(src=tmp_path / "missing.png", dest=dest)
        assert list(dest.parent.iterdir()) == []

    def test_prune_keeps_the_newest_images(self, tmp_path):
        for i in range(5):
            p = tmp_path / f"r{i}.png"
            p.write_bytes(b"x")
            os.utime(p, (1000 + i, 1000 + i))
        (tmp_path / ".r9.png.tmp").write_bytes(b"in flight")
        (tmp_path / "notes.txt").write_text("not an image")

        deleted = prune_notify_images(tmp_path, keep=3, now=os.stat(tmp_path / ".r9.png.tmp").st_mtime)

        assert deleted == 2
        assert sorted(p.name for p in tmp_path.iterdir()) == [".r9.png.tmp", "notes.txt", "r2.png", "r3.png", "r4.png"]

    def test_prune_removes_only_stale_temp_files(self, tmp_path):
        stale = tmp_path / ".r1.png.tmp"
        fresh = tmp_path / ".r2.png.tmp"
        for p in (stale, fresh):
            p.write_bytes(b"partial")
        os.utime(stale, (1000, 1000))
        os.utime(fresh, (5000, 5000))

        assert prune_notify_images(tmp_path, keep=3, now=5000 + 60) == 1
        assert sorted(p.name for p in tmp_path.iterdir()) == [".r2.png.tmp"]

    def test_prune_of_a_missing_folder_is_a_no_op(self, tmp_path):
        assert prune_notify_images(tmp_path / "nope", keep=3) == 0
