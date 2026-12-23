"""The runtime image copies gateway modules by name: every one the server imports must be listed."""

from __future__ import annotations

import ast
from pathlib import Path

PANEL = Path(__file__).resolve().parents[2]
PACKAGE = PANEL / "gateway" / "panel_gateway"


def _imports(source: Path) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(source.read_text())):
        if isinstance(node, ast.ImportFrom) and node.module and node.module.partition(".")[0] == "panel_gateway":
            module = node.module.partition(".")[2]
            names |= {module} if module else {alias.name for alias in node.names}
        elif isinstance(node, ast.Import):
            names |= {alias.name.partition(".")[2] for alias in node.names if alias.name.startswith("panel_gateway.")}
    return {name for name in names if (PACKAGE / f"{name}.py").is_file()}


def test_the_image_lists_every_module_the_server_imports() -> None:
    needed: set[str] = set()
    waiting = _imports(PANEL / "runtime" / "serve.py")
    while waiting:
        name = waiting.pop()
        needed.add(name)
        waiting |= _imports(PACKAGE / f"{name}.py") - needed
    assert {"connected", "gateway", "room_facts"} <= needed
    copied = set((PANEL / "docker" / "Dockerfile").read_text().split())
    allowed = set((PANEL / "docker" / "Dockerfile.dockerignore").read_text().split())
    path = "panel/gateway/panel_gateway/{}.py"
    assert not sorted(name for name in needed if path.format(name) not in copied)
    assert not sorted(name for name in needed if "!" + path.format(name) not in allowed)
