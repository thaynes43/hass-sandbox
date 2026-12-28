"""The only way out: a question over HTTP and its answer in JSON."""

from __future__ import annotations

import json
from collections.abc import Mapping
from time import monotonic
from typing import Any
from urllib.request import HTTPRedirectHandler, Request, build_opener

#: No answer is longer, in bytes.
LONGEST = 8_000_000


class _Stays(HTTPRedirectHandler):
    """The key goes to the one it is for, and to nobody that one names."""

    def redirect_request(self, *_: object) -> None:
        return None


def ask(address: str, key: str, body: Mapping[str, Any] | None, seconds: float) -> Any:
    """*seconds* are for all of it, also if the answer comes drop by drop. Without a *body* it is a plain question."""
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    question = Request(address, None if body is None else json.dumps(body).encode(), headers)
    ends, told = monotonic() + seconds, bytearray()
    with build_opener(_Stays).open(question, timeout=seconds) as answer:
        while part := answer.read1(65536):
            told += part
            if monotonic() > ends or len(told) > LONGEST:
                raise TimeoutError("the answer has no end")
    return json.loads(told)
