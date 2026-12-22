"""Runtime opt-in and boot checks for Home camera video."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from panel_gateway.config import ConfigError

from panel.runtime.serve import create_app
from panel.runtime.tests.test_serve import ORIGIN

pytest_plugins = ("panel.runtime.tests.test_serve",)

DISPLAY_ADDRESS = "192.168.7.10"
LIVE_URL = "/media/cameras/cam_test/live"
VIDEO_MODULES = ("panel_gateway.camera_video", "panel_gateway.camera_video_http")


@pytest.fixture
def camera_lan(config: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bindings_file = config.parent / "bindings.json"
    bindings = json.loads(bindings_file.read_text())
    bindings["views"]["home"].append({
        "id": "cam_test", "entity": "camera.synthetic_test", "label": "Camera",
        "group": "cameras", "attributes": [],
    })
    bindings_file.write_text(json.dumps(bindings))
    (config.parent / "displays.json").write_text(json.dumps({DISPLAY_ADDRESS: "test-display"}))
    monkeypatch.setenv("PANEL_ADMISSION", "lan")
    monkeypatch.delenv("PANEL_CAMERA_STILLS", raising=False)
    monkeypatch.delenv("PANEL_CAMERA_VIDEO", raising=False)


@pytest.mark.parametrize("value", [None, "", "0"])
def test_stills_boot_without_video_modules_when_video_is_off(
    camera_lan: None, monkeypatch: pytest.MonkeyPatch, value: str | None,
) -> None:
    for module in VIDEO_MODULES:
        monkeypatch.setitem(sys.modules, module, None)
    monkeypatch.setenv("PANEL_CAMERA_STILLS", "1")
    if value is not None:
        monkeypatch.setenv("PANEL_CAMERA_VIDEO", value)

    client = TestClient(create_app(), base_url=ORIGIN)
    assert client.get(LIVE_URL).status_code == 404
    assert client.get("/media/cameras/cam_test").status_code == 403


@pytest.mark.parametrize("value", ["true", "2", " 1", "1 "])
def test_invalid_video_flag_refuses_to_start(
    camera_lan: None, monkeypatch: pytest.MonkeyPatch, value: str,
) -> None:
    monkeypatch.setenv("PANEL_CAMERA_VIDEO", value)
    with pytest.raises(ConfigError, match="PANEL_CAMERA_VIDEO must be 1 or 0"):
        create_app()


@pytest.mark.parametrize("mode,stills", [("token", "1"), ("lan", None), ("lan", "0")])
def test_video_requires_lan_and_stills(
    camera_lan: None, monkeypatch: pytest.MonkeyPatch, mode: str, stills: str | None,
) -> None:
    monkeypatch.setenv("PANEL_ADMISSION", mode)
    if stills is not None:
        monkeypatch.setenv("PANEL_CAMERA_STILLS", stills)
    monkeypatch.setenv("PANEL_CAMERA_VIDEO", "1")

    with pytest.raises(ConfigError, match="PANEL_CAMERA_VIDEO requires PANEL_ADMISSION=lan and PANEL_CAMERA_STILLS=1"):
        create_app()


@pytest.mark.parametrize("module", VIDEO_MODULES)
def test_video_opt_in_requires_both_modules(
    camera_lan: None, monkeypatch: pytest.MonkeyPatch, module: str,
) -> None:
    monkeypatch.setenv("PANEL_CAMERA_STILLS", "1")
    monkeypatch.setenv("PANEL_CAMERA_VIDEO", "1")
    monkeypatch.setitem(sys.modules, module, None)

    with pytest.raises(ConfigError, match="PANEL_CAMERA_VIDEO needs the video modules"):
        create_app()


def test_video_opt_in_mounts_without_reading_the_upstream_credential(
    camera_lan: None, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PANEL_CAMERA_STILLS", "1")
    monkeypatch.setenv("PANEL_CAMERA_VIDEO", "1")
    monkeypatch.delenv("PANEL_HA_TOKEN")

    client = TestClient(create_app(), base_url=ORIGIN)
    denied = client.get(LIVE_URL, headers={
        "X-Forwarded-For": DISPLAY_ADDRESS, "X-Panel-Epoch": "1", "Sec-Fetch-Site": "same-origin",
    })
    assert denied.status_code == 403  # The address has no active Home session and demand.
    assert denied.headers["cache-control"] == "no-store"
    assert denied.content == b""
    assert client.get("/media/cameras/cam_test").status_code == 403


def test_wall_requires_video_and_nine_bindings(camera_lan: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PANEL_CAMERA_WALL", "1")
    monkeypatch.setenv("PANEL_CAMERA_STILLS", "1")
    with pytest.raises(ConfigError, match="PANEL_CAMERA_WALL requires PANEL_CAMERA_VIDEO"):
        create_app()
    monkeypatch.setenv("PANEL_CAMERA_VIDEO", "1")
    with pytest.raises(ConfigError, match="requires nine Home cameras"):
        create_app()


def test_wall_requires_active_session(
    camera_lan: None, config: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    for flag in ("PANEL_CAMERA_VIDEO", "PANEL_CAMERA_STILLS"):
        monkeypatch.setenv(flag, "1")
    path = config.parent / "bindings.json"
    bindings = json.loads(path.read_text())
    for i in range(8):
        bindings["views"]["home"].append({
            "id": f"cam_test_{i}", "entity": f"camera.synthetic_test_{i}", "label": f"Camera {i}",
            "group": "cameras", "attributes": [],
        })
    path.write_text(json.dumps(bindings))
    route = "/media/cameras/wall/mosaic"
    assert TestClient(create_app(), base_url=ORIGIN).get(route).status_code == 404
    monkeypatch.setenv("PANEL_CAMERA_WALL", "1")
    monkeypatch.delenv("PANEL_HA_TOKEN")
    denied = TestClient(create_app(), base_url=ORIGIN).get(route, headers={
        "X-Forwarded-For": DISPLAY_ADDRESS, "X-Panel-Epoch": "1", "Sec-Fetch-Site": "same-origin",
        "X-Panel-Keys": ",".join(["cam_test", *(f"cam_test_{i}" for i in range(8))]),
    })
    assert denied.status_code == 403 and not denied.content
