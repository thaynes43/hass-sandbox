"""The one that asks the AI, against a small server on this machine. No test asks the real one."""

from __future__ import annotations

import json
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
from typing import Any

import pytest

from boardkeeper.ai import LOOKS, SPARE, WRITES, NoAnswer, Question, Refused
from boardkeeper.ai.openai import OpenAI

ASK = Question("The task", "The topic", {"type": "object"})
FINE = {"choices": [{"message": {"content": '{"messages": []}'}}], "usage": {"prompt_tokens": 1000, "completion_tokens": 2000}}


class Server(HTTPServer):
    asked: list[tuple[str, str | None, Any]]
    status: int
    #: What it answers, as bytes or as something that becomes JSON.
    answer: Any


@pytest.fixture
def server() -> Iterator[Server]:
    class Answer(BaseHTTPRequestHandler):
        server: Server

        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self.server.asked.append((self.path, self.headers["Authorization"], body))
            self.send_response(self.server.status)
            self.end_headers()
            self.wfile.write(self.server.answer if isinstance(self.server.answer, bytes) else json.dumps(self.server.answer).encode())

        def log_message(self, format: str, *args: Any) -> None:
            pass

    server = Server(("127.0.0.1", 0), Answer)
    server.asked, server.status, server.answer = [], 200, FINE
    Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def ai(server: Server) -> OpenAI:
    return OpenAI(f"http://127.0.0.1:{server.server_port}/", "test-key")


def test_a_question_goes_out_with_its_form_and_comes_back_with_its_price(server: Server) -> None:
    answer = ai(server).ask(WRITES, ASK, 1500, 5)
    assert answer.told == {"messages": []} and answer.dollars == pytest.approx(1000 * 2e-6 + 2000 * 1e-5)
    path, key, body = server.asked[0]
    assert (path, key) == ("/v1/chat/completions", "Bearer test-key")
    assert body["model"] == WRITES.name and body["max_completion_tokens"] == 1500 and body["reasoning_effort"] == "low"
    assert body["response_format"]["json_schema"] == {"name": "answer", "strict": True, "schema": {"type": "object"}}
    assert [message["role"] for message in body["messages"]] == ["system", "user"] and body["messages"][0]["content"] == "The task"
    assert body["messages"][1]["content"] == [{"type": "text", "text": "The topic"}]


def test_a_model_without_forms_reads_it_in_the_task(server: Server) -> None:
    ai(server).ask(SPARE, ASK, 1500, 5)
    body = server.asked[0][2]
    assert body["response_format"] == {"type": "json_object"} and '{"type": "object"}' in body["messages"][0]["content"] and "reasoning_effort" not in body


def test_a_picture_goes_along(server: Server) -> None:
    ai(server).ask(LOOKS, Question("Look", "a duck", {}, b"PNG"), 100, 5)
    assert server.asked[0][2]["messages"][1]["content"][1]["image_url"] == {"url": "data:image/png;base64,UE5H", "detail": "high"}


@pytest.mark.parametrize("usage", [None, {}, {"prompt_tokens": 5}, {"prompt_tokens": -1, "completion_tokens": 1}, {"prompt_tokens": "1", "completion_tokens": 1}])
def test_a_price_that_nobody_said_is_no_price(server: Server, usage: Any) -> None:
    server.answer = {**FINE, "usage": usage}
    assert ai(server).ask(WRITES, ASK, 100, 5).dollars is None


@pytest.mark.parametrize("status, another", [(400, True), (403, True), (404, True), (401, False), (429, False)])
def test_a_refusal_says_whether_another_model_may_take_it(server: Server, status: int, another: bool) -> None:
    server.status = status
    with pytest.raises(Refused) as refused:
        ai(server).ask(WRITES, ASK, 100, 5)
    assert refused.value.another is another and "test-key" not in str(refused.value)


@pytest.mark.parametrize("answer", [b"", b"half of {", b"[]", b"[" * 100_000, {}, {"choices": []}, {"choices": [{"message": {"content": None}}]},
                                    {"choices": [{"message": {"content": "no JSON"}}]}, {"choices": [{"message": {"content": "[1]"}}]}, {"choices": [{"message": {"content": "[" * 100_000}}]}])  # fmt: skip
def test_an_answer_that_nobody_can_read_is_none(server: Server, answer: Any) -> None:
    server.answer = answer
    with pytest.raises(NoAnswer):
        ai(server).ask(WRITES, ASK, 100, 5)


@pytest.mark.parametrize("status", [500, 502, 503, 504])
def test_one_that_broke_down_may_have_begun(server: Server, status: int) -> None:
    server.status = status
    with pytest.raises(NoAnswer):
        ai(server).ask(WRITES, ASK, 100, 5)


def test_nobody_there(server: Server) -> None:
    with pytest.raises(NoAnswer):
        OpenAI("http://127.0.0.1:1", "test-key").ask(WRITES, ASK, 100, 1)


def test_whether_a_text_is_fit(server: Server) -> None:
    server.answer = {"results": [{"flagged": False}, {"flagged": True}]}
    assert ai(server).unfit(["good", "bad"], 5) == [False, True]
    assert server.asked[0][0] == "/v1/moderations" and server.asked[0][2]["input"] == ["good", "bad"]


@pytest.mark.parametrize("answer", [{}, {"results": None}, {"results": []}, {"results": [{"flagged": "no"}]}, {"results": [{}]}])
def test_if_it_is_not_said_clearly_that_it_is_fit_it_is_not_known(server: Server, answer: Any) -> None:
    server.answer = answer
    with pytest.raises(NoAnswer):
        ai(server).unfit(["good"], 5)
