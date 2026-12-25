"""The only way out, against a small server on this machine."""

from __future__ import annotations

from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
from time import monotonic, sleep
from typing import Any
from urllib.error import HTTPError

import pytest

from boardkeeper import web


class Server(HTTPServer):
    asked: list[tuple[str, str, str | None]]


@pytest.fixture
def server() -> Iterator[Server]:
    class Answer(BaseHTTPRequestHandler):
        server: Server

        def do_GET(self) -> None:
            self.server.asked.append((self.command, self.path, self.headers["Authorization"]))
            self.rfile.read(int(self.headers["Content-Length"] or 0))
            self.send_response(302 if self.path == "/away" else 200)
            self.send_header("Location", "/somebody-else")
            self.end_headers()
            for _ in range(40 if self.path == "/drops" else 0):
                self.wfile.write(b" ")
                sleep(0.05)
            self.wfile.write(b'{"a": 1}')

        do_POST = do_GET

        def log_message(self, format: str, *args: Any) -> None:
            pass

        def handle(self) -> None:
            try:
                super().handle()
            except OSError:
                pass  # nobody waits for it any more

    server = Server(("127.0.0.1", 0), Answer)
    server.asked = []
    Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def ask(server: Server, path: str, seconds: float = 5, body: dict[str, Any] | None = None) -> Any:
    return web.ask(f"http://127.0.0.1:{server.server_port}{path}", "test-key", body, seconds)


def test_a_question_and_its_answer(server: Server) -> None:
    assert ask(server, "/") == ask(server, "/", body={}) == {"a": 1}
    assert server.asked == [("GET", "/", "Bearer test-key"), ("POST", "/", "Bearer test-key")]


def test_the_key_goes_nowhere_else(server: Server) -> None:
    for body in (None, {"a": 1}):
        with pytest.raises(HTTPError) as error:
            ask(server, "/away", body=body)
        error.value.close()
    assert [path for _, path, _ in server.asked] == ["/away"] * 2


def test_an_answer_that_comes_drop_by_drop_is_none(server: Server) -> None:
    began = monotonic()
    with pytest.raises(TimeoutError):
        ask(server, "/drops", seconds=0.2)
    assert monotonic() - began < 1.5


def test_an_answer_without_end_is_none(server: Server, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(web, "LONGEST", 5)
    with pytest.raises(TimeoutError):
        ask(server, "/")
