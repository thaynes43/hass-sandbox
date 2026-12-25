"""Another program writes to the real board. This one must not be able to, until its owner says so."""

from __future__ import annotations

import ast
from pathlib import Path

PROGRAM = Path(__file__).resolve().parents[1] / "boardkeeper"
ALLOWED = {"__future__", "boardkeeper", "calendar", "collections", "dataclasses", "datetime", "enum", "typing", "unicodedata", "zlib"}
#: The one that asks Home Assistant.
ASKS = {"home_assistant.py": {"http", "json", "urllib"}}


def modules() -> list[Path]:
    found = sorted(PROGRAM.rglob("*.py"))
    assert found
    return found


def test_nothing_here_speaks_to_a_network_or_starts_a_program() -> None:
    for path in modules():
        for node in ast.walk(ast.parse(path.read_text())):
            names = [alias.name for alias in node.names] if isinstance(node, ast.Import) else []
            names += [node.module or ""] if isinstance(node, ast.ImportFrom) else []
            assert {name.split(".")[0] for name in names} <= ALLOWED | ASKS.get(path.name, set()), f"{path.name}:{getattr(node, 'lineno', 0)}"
            assert not (isinstance(node, ast.Name) and node.id in {"__import__", "exec", "eval", "open"}), path.name


def test_nothing_here_knows_the_address_or_the_key_of_a_board() -> None:
    for path in modules():
        text = path.read_text().lower()
        assert not [word for word in ("local-api", ":7000", "x-vestaboard", "api_key", "http://", "https://") if word in text], path.name


def test_home_assistant_is_only_asked() -> None:
    text = (PROGRAM / "home_assistant.py").read_text()
    assert text.count("/services/") == 1 and "/api/services/weather/get_forecasts?return_response" in text
    assert text.count("urlopen(") == 1 and "method" not in text and "/events" not in text
