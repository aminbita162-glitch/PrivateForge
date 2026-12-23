"""Context builder (C6): input budget and token counting."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, Protocol

from app.core.errors import ApiError
from app.services.providers.base import Turn

CHARS_PER_TOKEN: Final = 3
#: Role and separators of one message.
TURN_OVERHEAD: Final = 4
MARGIN_PERCENT: Final = 10
#: Reserved for one picture. Providers count by size and model; this is a cautious estimate.
IMAGE_TOKENS: Final = 2000


class Tokenizer(Protocol):
    """Token counter of one model."""

    def count(self, text: str) -> int: ...


class TokenCounter:
    """Counts with the model tokenizer; without one, or when it fails, chars/3 rounded up."""

    def __init__(self, tokenizer: Tokenizer | None = None) -> None:
        self._tokenizer = tokenizer

    def count(self, text: str) -> int:
        if self._tokenizer is not None:
            try:
                return self._tokenizer.count(text)
            except (ValueError, LookupError, RuntimeError):
                pass
        return -(-len(text) // CHARS_PER_TOKEN)

    def turn(self, turn: Turn) -> int:
        return self.count(turn.content) + TURN_OVERHEAD + IMAGE_TOKENS * len(turn.images)


@dataclass(frozen=True)
class Context:
    turns: tuple[Turn, ...]
    tokens: int


def input_budget(context_window: int, max_output: int) -> int:
    """context_window - max_output - 10 % margin."""
    return context_window - max_output - context_window * MARGIN_PERCENT // 100


def build_context(
    preamble: Sequence[str], history: Sequence[Turn], budget: int, counter: TokenCounter
) -> Context:
    """Preamble (always complete) and the newest turns that fit.

    `preamble` holds, in the order of C6: system prompt, project instructions, memory and
    document hits, summary of older turns. The last turn is the question; when it does not
    fit, the request is refused (413) instead of being cut.
    """
    fixed = [Turn("system", text) for text in preamble if text]
    question = history[-1]
    used = sum(counter.turn(turn) for turn in fixed) + counter.turn(question)
    if used > budget:
        raise ApiError(413, "CONTEXT_TOO_LARGE")
    window = [question]
    for turn in reversed(history[:-1]):
        cost = counter.turn(turn)
        if used + cost > budget:
            break
        used += cost
        window.append(turn)
    # A window never starts with an answer whose question was dropped.
    while window[-1].role == "assistant":
        used -= counter.turn(window.pop())
    return Context((*fixed, *reversed(window)), used)
