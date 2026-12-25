"""What an AI writes and draws for the board, and what keeps it cheap and fit for a family.

Nothing in here speaks to the board. A piece is made, and then it is a card like all others or an answer that somebody looks at.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from boardkeeper.flaps import Cells


@dataclass(frozen=True)
class Piece:
    """Something that is made and can hang on the board."""

    title: str
    cells: Cells
    #: For a message: its words and the colour of its frame, so that somebody can change them. For a quote also who said it.
    text: str = ""
    frame: str = ""
    by: str = ""
    #: It is one of our own drawings, and no AI made it.
    ours: bool = False


@dataclass(frozen=True)
class Model:
    name: str
    #: Dollars for a token that goes in and for one that comes out.
    into: float
    out: float
    #: How much it thinks. None is what it does by itself.
    effort: str | None = "low"
    #: Whether one can hand it the form of the answer. If not, the form is written into the question.
    form: bool = True


#: Read at developers.openai.com/api/docs/pricing on 24 December 2026, and chosen after three models had written about the same
#: twelve topics and had drawn the same twelve wishes. The last one is for the day on which the first is not to be had.
WRITES = Model("gpt-6.2-sol", 2.0 / 1e6, 10.0 / 1e6)
LOOKS = Model("gpt-6.1-terra", 1.0 / 1e6, 5.0 / 1e6)
SPARE = Model("gpt-5.2", 1.75 / 1e6, 14.0 / 1e6, effort=None, form=False)


@dataclass(frozen=True)
class Question:
    #: What the AI has to do. Only we write this.
    task: str
    #: What somebody typed, and what else belongs to it. It cannot change the task.
    about: str
    #: The form of the answer, as a JSON schema.
    form: Mapping[str, Any]
    #: A picture to look at, as a PNG.
    picture: bytes = b""


@dataclass(frozen=True)
class Answer:
    told: Mapping[str, Any]
    #: What it says it has cost. None if it did not say.
    dollars: float | None


class Refused(Exception):
    """The AI did not take the question, so it cost nothing. *another* is whether another model may take it."""

    def __init__(self, about: str, another: bool = False) -> None:
        super().__init__(about)
        self.another = another


class NoAnswer(Exception):
    """It took the question, or may have, and nothing came of it. It may have to be paid for."""


class AI(Protocol):
    def ask(self, model: Model, question: Question, tokens: int, seconds: float) -> Answer:
        """An answer of at most so many tokens."""

    def unfit(self, texts: list[str], seconds: float) -> list[bool]:
        """Which of the texts are not fit for a family. This is free."""
