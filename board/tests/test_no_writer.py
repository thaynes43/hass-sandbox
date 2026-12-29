"""Another program writes to the real board. This one must not be able to, until its owner says so."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

PROGRAM = Path(__file__).resolve().parents[1] / "boardkeeper"
ALLOWED = {"__future__", "boardkeeper", "calendar", "collections", "dataclasses", "datetime", "enum", "re", "typing", "unicodedata", "zlib"}
#: The only way out, the two that use it, those of the AI that work while the board goes on, the one that reads the lists that come with the
#: program, and those that make a running program of all this. The API only answers. Name by name, because a module that can ask can often
#: write too.
MORE = {
    "web.py": {"json", "time.monotonic", "urllib.request.HTTPRedirectHandler", "urllib.request.Request", "urllib.request.build_opener"},
    "home_assistant.py": {"http.client.HTTPException", "urllib.parse.quote", "urllib.parse.urlencode"},
    "errors.py": {"urllib.error.HTTPError"},
    "ai/openai.py": {"base64.b64encode", "http.client.HTTPException", "json", "urllib.error.HTTPError"},
    "ai/pictures.py": {"itertools.pairwise", "json", "struct.pack"},
    "ai/studio.py": {"contextlib.suppress", "json", "logging.getLogger", "threading.Lock", "time.monotonic", "weakref.WeakValueDictionary"},
    "ai/memory.py": {"contextlib.contextmanager", "contextlib.suppress", "threading.RLock"},
    "ai/stock.py": {"contextlib.suppress", "threading.Lock"},
    "ai/desk.py": {"itertools.count", "logging.getLogger", "threading.Lock", "threading.Thread"},
    "flaps.py": {"functools.lru_cache"},
    "content/__init__.py": {"functools.cache", "importlib.resources.files"},
    "store.py": {
        "json", "math", "pathlib.Path", "sqlite3", "threading.Condition", "threading.Lock", "threading.RLock", "threading.Thread", "time.monotonic", "time.sleep"},
    "keeper.py": {"hashlib.sha256", "itertools.pairwise", "logging.INFO", "logging.WARNING", "logging.getLogger", "threading.RLock", "uuid.uuid4"},
    "api.py": {
        "contextlib.contextmanager", "hmac.compare_digest", "http.server.BaseHTTPRequestHandler", "http.server.ThreadingHTTPServer", "json", "logging.getLogger", "urllib.parse.parse_qs",
        "urllib.parse.urlsplit"},
    "old_board.py": {"json"},
    "compare.py": {"itertools.groupby", "os.environ", "pathlib.Path", "sys", "zoneinfo.ZoneInfo"},
    "plan.py": {"functools.partial", "tomllib", "zoneinfo.ZoneInfo"},
    "service.py": {"functools.partial", "logging.getLogger", "threading.Event", "threading.Thread", "time.monotonic"},
    "__main__.py": {"logging", "os.environ", "pathlib.Path", "signal"},
}  # fmt: skip
#: The only questions that go out, letter by letter. The service of the AI has an address of its own, and its answers are only read.
OUT = {
    "web.py": {"Request(address, None if body is None else json.dumps(body).encode(), headers)", "build_opener(_Stays).open(question, timeout=seconds)", "build_opener(_Stays)"},
    "home_assistant.py": {"ask(self.address + path, self.token, body, 10)"},
    "ai/openai.py": {"ask(f'{self.address}/v1/{what}', self.key, question, seconds)"},
}
#: The address and the key of a board, or of anything else.
WORDS = ("local-api", ":7000", "x-vestaboard", "api_key", "http://", "https://")


def wrong(name: str, text: str) -> list[str]:
    """What this module could do that it must not."""
    found = [word for word in WORDS if word in text.lower()]
    for node in ast.walk(ast.parse(text)):
        imported = [alias.name for alias in node.names] if isinstance(node, ast.Import) else []
        imported += [f"{node.module}.{alias.name}" for alias in node.names] if isinstance(node, ast.ImportFrom) else []
        found += [one for one in imported if one.split(".")[0] not in ALLOWED and one not in MORE.get(name, ())]
        found += [one for one in imported if one.startswith("boardkeeper.") and {"ask", "web"} & {*one.split(".")} and name not in OUT]
        found += [node.id] if isinstance(node, ast.Name) and node.id in {"__import__", "exec", "eval", "open", "getattr", "globals"} else []
        if isinstance(node, ast.Attribute) and node.attr == "_ask" and (name != "home_assistant.py" or ast.unparse(node) != "self._ask"):
            found.append(ast.unparse(node))
        if isinstance(node, ast.Call):
            asks, who = ast.unparse(node), ast.unparse(node.func)
            goes_out = (who == "ask" and name in OUT) or who in ("urlopen", "Request") or who.startswith("build_opener")
            found += [asks] if (who == "self._ask" and not _only_asks(node)) or (goes_out and asks not in OUT.get(name, ())) else []
    if name == "home_assistant.py":
        there = [path for path in ("/services/", "/events", "/webhook") for _ in range(text.count(path))]
        found += there if there != ["/services/"] or "/api/services/weather/get_forecasts?return_response" not in text else []
    return found


def _only_asks(call: ast.Call) -> bool:
    """A question with a body changes something, but for the one about the forecast. Home Assistant gives that only as the answer of an action."""
    text = ast.unparse(call)
    return (text.startswith("self._ask(f'/api/") and len(call.args) == 1 and not call.keywords) or text.startswith("self._ask(_FORECAST, ")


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
    ("home_assistant.py", 'P = "/api/events/x"'), ("home_assistant.py", "def w(a, k, b): ask(a, k, b, 5)"), ("store.py", 'open("/dev/x", "w")'),
    ("home_assistant.py", 'from http.client import HTTPConnection\ndef w(a, b): HTTPConnection(a).request("POST", "/x", b)'),
    ("home_assistant.py", "import http.client"), ("home_assistant.py", 'def w(s, b): s._ask("/api/webhook/x", b)'),
    ("home_assistant.py", 'class W(HomeAssistant):\n    def w(self, b): self._ask("/api/states/x", b)'), ("home_assistant.py", 'def w(s, b): s._ask("/api/states/x", b)'),
    ("home_assistant.py", 'class W(HomeAssistant):\n    def w(self, b): self._ask(f"/api/states/x", body=b)'), ("service.py", 'def w(s): s.reader._ask("/x", {})'),
    ("web.py", 'def w(b): build_opener().open(Request("x", b))'), ("home_assistant.py", "from urllib.request import urlopen"),
    ("ai/openai.py", 'def w(a, k, b): ask(f"{a}/v1/{k}", k, b, 5)'), ("service.py", "from boardkeeper.web import ask"), ("service.py", "from boardkeeper import web"),
    ("service.py", "from boardkeeper.home_assistant import ask"), ("__main__.py", 'os.system("curl x")\nimport os'), ("__main__.py", "from os import system"),
])  # fmt: skip
def test_each_way_to_write_is_noticed(name: str, more: str) -> None:
    assert wrong(name, f"{modules()[name]}\n{more}\n")
