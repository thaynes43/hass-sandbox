"""``python -m boardkeeper``. Where everything is comes from the environment, so that no secret stands in a file or a command."""

from __future__ import annotations

import logging
import signal
from os import environ
from pathlib import Path

from boardkeeper.ai.openai import OpenAI
from boardkeeper.plan import read
from boardkeeper.service import Service


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    token, home_token = environ["BOARD_TOKEN"], environ["HA_TOKEN"]
    if len(token) < 20:
        raise SystemExit("BOARD_TOKEN is too short to be a secret")
    plan, key = read(Path(environ["BOARD_PLAN"]).read_text()), environ.get("AI_KEY", "").strip()
    service = Service(plan, environ["BOARD_FILE"], home_token, ai=OpenAI(plan.ai.address, key) if plan.ai and key else None)
    for sign in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sign, lambda *_: service.stop.set())
    service.run(token, int(environ.get("BOARD_PORT", "8000")))


if __name__ == "__main__":
    main()
