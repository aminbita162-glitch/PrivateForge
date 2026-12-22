"""Real-API contract check of the OpenAI adapter (Phase 7 D6, V9 [M]).

Started by scripts/contract_openai.sh inside the backend container, so the calls take the
only allowed path: egress gateway -> api.openai.com. The key is read from the container's
secret file by the adapter and never printed. Exactly three calls are made, each limited to
MAX_OUTPUT_TOKENS, and nothing is retried.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final

from app.services.providers.base import (
    ApiFlavor,
    DomainEvent,
    Done,
    ErrorCode,
    Payload,
    StreamError,
    TextDelta,
    Turn,
    Usage,
)
from app.services.providers.openai_adapter import OpenAIConfig, OpenAIProvider

CALLS: Final = 3
#: The smallest value the Responses API accepts.
MAX_OUTPUT_TOKENS: Final = 16


def payload(model: str, flavor: ApiFlavor) -> Payload:
    turns = (Turn("user", "Reply with the word: ok"),)
    return Payload(model, flavor, turns, MAX_OUTPUT_TOKENS)


def shape(events: Sequence[DomainEvent]) -> list[str]:
    """Event types with repeated text deltas merged; error events show their code."""
    names: list[str] = []
    for event in events:
        name = event.code.value if isinstance(event, StreamError) else type(event).__name__
        if not names or names[-1] != name:
            names.append(name)
    return names


def verdict(events: Sequence[DomainEvent], expected: list[str]) -> bool:
    """Same shape as the synthetic fixtures, and plausible usage numbers."""
    usage = [event for event in events if isinstance(event, Usage)]
    plausible = all(item.tokens_in > 0 and item.tokens_out > 0 for item in usage)
    return shape(events) == expected and plausible


async def run(responses_model: str, chat_model: str) -> int:
    config = OpenAIConfig(
        base_url=os.environ["OPENAI_BASE_URL"],
        api_key_file=Path("/run/secrets/openai_api_key"),
        proxy_host=os.environ["PF_EGRESS_PROXY_HOST"],
        proxy_auth_file=Path(os.environ["PF_EGRESS_PROXY_AUTH_FILE"]),
    )
    success = [TextDelta.__name__, Usage.__name__, Done.__name__]
    cases: tuple[tuple[str, Payload, list[str]], ...] = (
        ("responses", payload(responses_model, "responses"), success),
        ("chat_completions", payload(chat_model, "chat_completions"), success),
        (
            "unknown model",
            payload("contract-test-no-such-model", "responses"),
            [ErrorCode.PROVIDER_CONTENT.value],
        ),
    )
    failed = 0
    provider = OpenAIProvider(config)
    try:
        for name, item, expected in cases[:CALLS]:
            events = [event async for event in provider.stream(item)]
            ok = verdict(events, expected)
            failed += not ok
            sys.stdout.write(f"{'PASS' if ok else 'FAIL'}: {name}: {shape(events)}\n")
    finally:
        await provider.aclose()
    sys.stdout.write(f"contract_openai: {'FAIL' if failed else 'PASS'} ({CALLS} calls)\n")
    return 1 if failed else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="OpenAI adapter contract check")
    parser.add_argument("--responses-model", required=True)
    parser.add_argument("--chat-model", required=True)
    args = parser.parse_args()
    return asyncio.run(run(args.responses_model, args.chat_model))


if __name__ == "__main__":
    sys.exit(main())
