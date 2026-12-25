"""Another program writes to the real board. This one must not be able to, until its owner says so."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

PROGRAM = Path(__file__).resolve().parents[1] / "boardkeeper"
ALLOWED = {"__future__", "boardkeeper", "calendar", "collections", "dataclasses", "datetime", "enum", "re", "typing", "unicodedata", "zlib"}
#: The one that asks Home Assistant, the one that reads the lists that come with the program, and those that make a running program of all
#: this. The API only answers. Name by name, because a module that can ask can often write too.
MORE = {
    "home_assistant.py": {"http.client.HTTPException", "json", "urllib.parse.quote", "urllib.parse.urlencode", "urllib.request.Request", "urllib.request.urlopen"},
    "content/__init__.py": {"functools.cache", "importlib.resources.files"},
    "store.py": {
        "json", "math", "pathlib.Path", "sqlite3", "threading.Condition", "threading.Lock", "threading.RLock", "threading.Thread", "time.monotonic", "time.sleep"},
    "keeper.py": {"itertools.pairwise", "logging.INFO", "logging.WARNING", "logging.getLogger", "threading.RLock", "uuid.uuid4"},
    "api.py": {
        "hmac.compare_digest", "http.server.BaseHTTPRequestHandler", "http.server.ThreadingHTTPServer", "json", "logging.getLogger", "urllib.parse.parse_qs",
        "urllib.parse.urlsplit"},
    "old_board.py": {"json"},
    "plan.py": {"tomllib", "zoneinfo.ZoneInfo"},
    "service.py": {"logging.getLogger", "threading.Event", "threading.Thread", "time.monotonic"},
    "__main__.py": {"logging", "os.environ", "pathlib.Path", "signal"},
}  # fmt: skip
#: The address and the key of a board, or of anything else.
WORDS = ("local-api", ":7000", "x-vestaboard", "api_key", "http://", "https://")


def wrong(name: str, text: str) -> list[str]:
    """What this module could do that it must not."""
    found = [word for word in WORDS if word in text.lower()]
    for node in ast.walk(ast.parse(text)):
        imported = [alias.name for alias in node.names] if isinstance(node, ast.Import) else []
        imported += [f"{node.module}.{alias.name}" for alias in node.names] if isinstance(node, ast.ImportFrom) else []
        found += [one for one in imported if one.split(".")[0] not in ALLOWED and one not in MORE.get(name, ())]
        found += [node.id] if isinstance(node, ast.Name) and node.id in {"__import__", "exec", "eval", "open", "getattr", "globals"} else []
        if isinstance(node, ast.Attribute) and node.attr == "_ask" and (name != "home_assistant.py" or ast.unparse(node) != "self._ask"):
            found.append(ast.unparse(node))
        if isinstance(node, ast.Call) and ast.unparse(node.func) in ("self._ask", "urlopen", "Request"):
            found += [] if name == "home_assistant.py" and _only_asks(node) else [ast.unparse(node)]
    if name == "home_assistant.py":
        there = [path for path in ("/services/", "/events", "/webhook") for _ in range(text.count(path))]
        found += there if there != ["/services/"] or "/api/services/weather/get_forecasts?return_response" not in text else []
    return found


def _only_asks(call: ast.Call) -> bool:
    """A question with a body changes something, but for the one about the forecast. Home Assistant gives that only as the answer of an action."""
    text = ast.unparse(call)
    return (text.startswith("self._ask(f'/api/") and len(call.args) == 1 and not call.keywords) or text.startswith("self._ask(_FORECAST, ") or text in (
        "urlopen(request, timeout=10)", "Request(self.address + path, None if body is None else json.dumps(body).encode(), headers)")  # fmt: skip


def modules() -> dict[str, str]:
    found = {path.relative_to(PROGRAM).as_posix(): path.read_text() for path in sorted(PROGRAM.rglob("*.py"))}
    assert found.keys() >= MORE.keys()
    return found


def test_nothing_here_can_write_to_a_board_or_to_the_house() -> None:
    for name, text in modules().items():
        assert wrong(name, text) == [], name


@pytest.mark.parametrize("name, more", [
    ("service.py", "import socket"), ("service.py", "import subprocess"), ("service.py", "from urllib.request import urlopen"), ("service.py", "import importlib"),
    ("keeper.py", "from http.client import HTTPConnection"), ("service.py", 'A = ":7000/local-api/message"'), ("home_assistant.py", 'P = "/api/services/x/y"'),
    ("home_assistant.py", 'P = "/api/events/x"'), ("home_assistant.py", "def w(r): urlopen(r)"), ("store.py", 'open("/dev/x", "w")'),
    ("home_assistant.py", 'from http.client import HTTPConnection\ndef w(a, b): HTTPConnection(a).request("POST", "/x", b)'),
    ("home_assistant.py", "import http.client"), ("home_assistant.py", 'def w(s, b): s._ask("/api/webhook/x", b)'),
    ("home_assistant.py", 'class W(HomeAssistant):\n    def w(self, b): self._ask("/api/states/x", b)'), ("home_assistant.py", 'def w(s, b): s._ask("/api/states/x", b)'),
    ("home_assistant.py", 'class W(HomeAssistant):\n    def w(self, b): self._ask(f"/api/states/x", body=b)'), ("service.py", 'def w(s): s.reader._ask("/x", {})'),
    ("home_assistant.py", 'def w(b): urlopen(Request("x", b), timeout=10)'), ("__main__.py", 'os.system("curl x")\nimport os'), ("__main__.py", "from os import system"),
])  # fmt: skip
def test_each_way_to_write_is_noticed(name: str, more: str) -> None:
    assert wrong(name, f"{modules()[name]}\n{more}\n")
