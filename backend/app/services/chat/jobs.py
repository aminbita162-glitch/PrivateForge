"""Local-first jobs (Phase 11 D4): conversation titles and summaries of older turns.

A job uses the enabled local profile. Without one, Fast may answer for a conversation that is
not LOCAL_ONLY, through the privacy gateway like every other send; for LOCAL_ONLY the job is
skipped. A job is best effort: when it fails, the answer of the user is not affected.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from collections import OrderedDict
from collections.abc import Sequence
from contextlib import aclosing
from dataclasses import dataclass, field
from typing import Final

import structlog
from sqlalchemy.exc import SQLAlchemyError

from app.core.clock import Clock
from app.core.crypto.aead import CryptoError
from app.core.errors import ApiError
from app.core.timing import Sleep
from app.services.chat.context import CHARS_PER_TOKEN, TokenCounter, input_budget
from app.services.chat.store import ConversationRecord
from app.services.privacy.depseudonymizer import Depseudonymizer, Lookup, restored
from app.services.privacy.gateway import Origin, PrivacyGateway
from app.services.providers.base import Done, Payload, Provider, TextDelta, Turn, Usage
from app.services.providers.registry import (
    DEFAULT_PROFILE,
    ModelProfile,
    ProfileStore,
    ProviderRegistry,
)
from app.services.router.policy import LOCAL_ONLY, level
from app.services.usage.budget import BudgetRequest, BudgetService, UsageRow

JOB_TIMEOUT_S: Final = 60.0
MAX_TITLE_CHARS: Final = 80
MAX_SUMMARY_CHARS: Final = 1500
#: Summaries kept in memory, so that a preview and its send use the same text.
MAX_SUMMARIES: Final = 32

log = structlog.get_logger("app.jobs")


@dataclass(frozen=True)
class Job:
    name: str
    instruction: str
    max_tokens: int


TITLE: Final = Job(
    "title",
    "Write a title of at most eight words for this conversation, in the language of the"
    " conversation. Answer with the title only.",
    128,
)
SUMMARY: Final = Job(
    "summary",
    "Summarize this earlier part of a conversation in the language of the conversation. Keep"
    " facts, decisions and open questions. Answer with the summary only.",
    512,
)


@dataclass(frozen=True)
class JobParts:
    """Collaborators of the jobs."""

    profiles: ProfileStore
    budget: BudgetService
    registry: ProviderRegistry
    gateway: PrivacyGateway
    clock: Clock
    sleep: Sleep
    counter: TokenCounter


@dataclass(frozen=True)
class _Request:
    """A payload and the provider that may receive it."""

    profile: ModelProfile
    payload: Payload = field(repr=False)
    provider: Provider = field(repr=False)
    lookup: Lookup = field(repr=False)


def transcript(turns: Sequence[Turn]) -> str:
    return "\n\n".join(f"{turn.role}: {turn.content}" for turn in turns if turn.content)


class LocalFirstJobs:
    def __init__(self, parts: JobParts) -> None:
        self._parts = parts
        self._summaries: OrderedDict[tuple[uuid.UUID, bytes], str] = OrderedDict()

    async def profile(self, sensitivity: str) -> ModelProfile | None:
        """The profile that may run a job; None = the job is skipped."""
        enabled = [item for item in await self._parts.profiles.list() if item.is_enabled]
        for item in enabled:
            if item.provider == "local":
                return item
        if level(sensitivity) >= level(LOCAL_ONLY):
            return None
        return next((item for item in enabled if item.display_name == DEFAULT_PROFILE), None)

    async def title(self, conversation: ConversationRecord, turns: Sequence[Turn]) -> str | None:
        """One line for the conversation list."""
        lines = (await self._run(conversation, TITLE, turns)).split("\n")
        first = next((line.strip(" \t\r\"'") for line in lines if line.strip()), "")
        return first[:MAX_TITLE_CHARS].strip() or None

    async def summary(self, conversation: ConversationRecord, turns: Sequence[Turn]) -> str | None:
        """What was said in turns that no longer fit into the context."""
        body = json.dumps([[turn.role, turn.content] for turn in turns], ensure_ascii=False)
        key = (conversation.id, hashlib.sha256(body.encode("utf-8")).digest())
        known = self._summaries.get(key)
        if known is not None:
            self._summaries.move_to_end(key)
            return known
        text = (await self._run(conversation, SUMMARY, turns)).strip()[:MAX_SUMMARY_CHARS]
        if not text:
            return None
        self._summaries[key] = text
        while len(self._summaries) > MAX_SUMMARIES:
            self._summaries.popitem(last=False)
        return text

    def forget(self, conversation_id: uuid.UUID) -> None:
        for key in [key for key in self._summaries if key[0] == conversation_id]:
            del self._summaries[key]

    async def _run(self, conversation: ConversationRecord, job: Job, turns: Sequence[Turn]) -> str:
        """The complete answer, or an empty text when the job was skipped or failed."""
        try:
            async with asyncio.timeout(JOB_TIMEOUT_S):
                request = await self._request(conversation, job, turns)
                return "" if request is None else await self._answer(conversation, request)
        except (ApiError, CryptoError, SQLAlchemyError, OSError, ValueError) as exc:
            log.warning("job.failed", job=job.name, error_type=type(exc).__name__)
            return ""

    async def _request(
        self, conversation: ConversationRecord, job: Job, turns: Sequence[Turn]
    ) -> _Request | None:
        parts = self._parts
        profile = await self.profile(conversation.sensitivity)
        if profile is None:
            log.info("job.skipped", job=job.name)
            return None
        chosen = profile
        budget = input_budget(chosen.context_window or 0, chosen.max_output_tokens)
        system = Turn("system", job.instruction)
        room = budget - 2 * parts.counter.turn(system)
        if room <= 0:
            return None
        # The newest part is kept when the text is longer than the model accepts.
        prompt = (system, Turn("user", transcript(turns)[-room * CHARS_PER_TOKEN :]))

        def build(outgoing: Sequence[Turn]) -> Payload:
            return Payload(
                model_id=chosen.model_id,
                api_flavor=chosen.flavor,
                turns=tuple(outgoing),
                max_output_tokens=min(job.max_tokens, chosen.max_output_tokens),
                reasoning=chosen.reasoning,
            )

        decision = parts.registry.decide(chosen, conversation.sensitivity)
        if not decision.external:
            return _Request(chosen, build(prompt), parts.registry.local(), lambda _: None)
        origin = Origin(conversation.id, conversation.user_id)
        outgoing = await parts.gateway.prepare(origin, decision, prompt, build)
        provider = parts.gateway.provider(outgoing, parts.registry)
        return _Request(chosen, outgoing.payload, provider, outgoing.book.original)

    async def _answer(self, conversation: ConversationRecord, request: _Request) -> str:
        parts, profile = self._parts, request.profile
        tokens_in = sum(parts.counter.turn(turn) for turn in request.payload.turns)
        reservation = await parts.budget.reserve(
            BudgetRequest(
                profile=profile,
                tokens_in=tokens_in,
                payload_sha256=request.payload.sha256(),
                user_repeat=False,
                override=False,
            )
        )
        texts: list[str] = []
        used: Usage | None = None
        complete = False
        try:
            async with (
                aclosing(request.provider.stream(request.payload)) as raw,
                aclosing(restored(raw, Depseudonymizer(request.lookup), parts.sleep)) as events,
            ):
                async for event in events:
                    if isinstance(event, TextDelta):
                        texts.append(event.text)
                    elif isinstance(event, Usage):
                        used = event
                    complete = isinstance(event, Done)
        finally:
            if used is None and texts:
                used = Usage(tokens_in, parts.counter.count("".join(texts)))
            row: UsageRow | None = None
            if used is not None:
                counts = (used.tokens_in, used.tokens_out)
                cost = profile.cost(*counts)
                row = UsageRow(conversation.user_id, parts.clock.now(), profile.id, *counts, cost)
            await parts.budget.settle(reservation, row)
        return "".join(texts) if complete else ""
