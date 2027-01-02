"""One running answer (C6): provider -> events -> clients and message_chunks.

LiveStream.run() is the only writer of the message. It consumes the provider in a task of
its own, so stopping (cancel, disconnect, slow client) closes the upstream connection while
the outcome is still stored by run(). A second task writes the text in batches.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import aclosing
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Final

import structlog
from sqlalchemy.exc import SQLAlchemyError

from app.core.clock import Clock
from app.core.crypto.aead import CryptoError
from app.core.crypto.columns import JSONValue
from app.core.timing import Sleep, within
from app.services.chat.context import TokenCounter
from app.services.chat.events import (
    PING,
    REPORT_SEQ,
    Outcome,
    SseEvent,
    approval_event,
    closing_events,
    report_event,
    start_event,
    token_event,
)
from app.services.chat.states import (
    Status,
    TransitionConflictError,
    advance,
    transition,
)
from app.services.chat.store import ChatStore, MessageRecord, Release
from app.services.chat.vault import Vault
from app.services.observability.metrics import CANCELLED, OK, Answer, AppMetrics
from app.services.privacy.approvals import ApprovalService, ApprovalState, Binding
from app.services.privacy.depseudonymizer import Depseudonymizer, Lookup, restored
from app.services.privacy.redaction import Report
from app.services.providers.base import (
    DomainEvent,
    Done,
    ErrorCode,
    Payload,
    Provider,
    StreamError,
    TextDelta,
    Usage,
)
from app.services.providers.registry import ModelProfile
from app.services.providers.retry import stream_with_retry
from app.services.usage.budget import BudgetService, Reservation, UsageRow

#: Events a client may be behind before the provider has to wait.
QUEUE_SIZE: Final = 256
SLOW_CLIENT_S: Final = 15.0
HEARTBEAT_S: Final = 15.0
FLUSH_S: Final = 0.25
FLUSH_DELTAS: Final = 16

log = structlog.get_logger("app.chat")

#: Failures of the environment while an outcome is stored.
STORE_ERRORS: Final = (SQLAlchemyError, CryptoError, OSError, TransitionConflictError)


@dataclass(frozen=True)
class StreamParts:
    """Collaborators shared by all streams."""

    store: ChatStore
    vault: Vault
    budget: BudgetService
    clock: Clock
    sleep: Sleep
    jitter: Callable[[], float]
    counter: TokenCounter
    approvals: ApprovalService
    metrics: AppMetrics = field(default_factory=AppMetrics)


@dataclass(frozen=True)
class StreamJob:
    """One request, ready to be sent."""

    message: MessageRecord
    dek_id: int
    payload: Payload
    tokens_in: int
    profile: ModelProfile
    #: Local, or the external one behind the privacy gateway.
    provider: Provider
    #: Originals of the placeholders of this conversation.
    lookup: Lookup
    report: Report
    reservation: Reservation | None
    user_id: uuid.UUID
    #: Frees the conversation lock and the stream slot.
    release: Release
    #: Sanitized images of the payload; each one waits for the decision of the user.
    images: tuple[Binding, ...] = ()
    #: The sources of a complete answer (Phase 13 D3); stored as the end of its text.
    footer: str = field(default="", repr=False)
    sensitivity: str = ""
    #: Where the payload goes (router Target).
    target: str = ""
    #: Monotonic time at which the request was accepted.
    accepted_at: float = 0.0
    record_usage: Callable[[int, int], None] | None = None


class LiveStream:
    def __init__(self, job: StreamJob, parts: StreamParts) -> None:
        self.job = job
        self.parts = parts
        #: events[n].seq == n + 1
        self.events: list[SseEvent] = []
        self.finished = False
        self.done = asyncio.Event()
        self._clients: set[Subscription] = set()
        self._news = asyncio.Event()
        self._space = asyncio.Event()
        self._texts: list[str] = []
        self._usage: Usage | None = None
        self._sent = False
        self._sent_at = 0.0
        self._stop: Outcome | None = None
        self._status = Status.CREATED
        self._buffer: list[str] = []
        self._dirty = asyncio.Event()
        self._full = asyncio.Event()
        self._closing = False
        self._consumer: asyncio.Task[Outcome] | None = None
        self._writer: asyncio.Task[None] | None = None

    @property
    def text(self) -> str:
        """What was received so far."""
        return "".join(self._texts)

    # -- clients -------------------------------------------------------------

    def subscribe(self, last_event_id: int) -> Subscription:
        client = Subscription(self, min(last_event_id, len(self.events)))
        self._clients.add(client)
        return client

    def unsubscribe(self, client: Subscription) -> None:
        """A stream nobody listens to is cancelled (C6)."""
        self._clients.discard(client)
        if not self._clients:
            self.stop(Outcome(Status.CANCELLED))

    def stop(self, outcome: Outcome) -> None:
        """End the stream from outside; the first reason wins."""
        if self._stop is not None or self.finished:
            return
        self._stop = outcome
        if self._consumer is not None:
            self._consumer.cancel()

    def news(self) -> asyncio.Event:
        """Set when something is appended after this call."""
        return self._news

    def progress(self) -> None:
        """A client took an event."""
        self._space.set()
        self._space = asyncio.Event()

    def _publish(self, event: SseEvent) -> None:
        self.events.append(event)
        self._wake()

    def _wake(self) -> None:
        self._news.set()
        self._news = asyncio.Event()

    async def _room(self) -> bool:
        """Wait until the fastest client is less than QUEUE_SIZE behind; False = too slow."""
        while self._behind() >= QUEUE_SIZE:
            if not await within(SLOW_CLIENT_S, self._space, self.parts.sleep):
                return False
        return True

    def _behind(self) -> int:
        total = len(self.events)
        return total - max((client.cursor for client in self._clients), default=total)

    # -- life cycle ----------------------------------------------------------

    async def run(self) -> None:
        outcome = self._broken(ErrorCode.STREAM_INTERRUPTED)
        try:
            outcome = await self._supervise()
            outcome = await self._store_outcome(outcome)
        finally:
            await self._release()
            for event in closing_events(len(self.events), outcome):
                self._publish(event)
            self.finished = True
            self._wake()
            self.done.set()

    async def _supervise(self) -> Outcome:
        """Run consumer and writer; every failure becomes an outcome."""
        if self._stop is None:
            self._consumer = asyncio.create_task(self._consume())
            self._writer = asyncio.create_task(self._write_chunks())
            try:
                await asyncio.wait({self._consumer})
            finally:
                self._consumer.cancel()
                self._closing = True
                self._dirty.set()
                self._full.set()
            await asyncio.wait({self._writer})
            for task in (self._consumer, self._writer):
                error = None if task.cancelled() else task.exception()
                if error is not None:
                    log.error("stream.failed", error_type=type(error).__name__)
                    return self._broken(ErrorCode.STREAM_INTERRUPTED)
            if not self._consumer.cancelled():
                return self._consumer.result()
        return self._stop or self._broken(ErrorCode.STREAM_INTERRUPTED)

    def _broken(self, code: ErrorCode) -> Outcome:
        """PARTIAL once text was delivered, else FAILED."""
        return Outcome(Status.PARTIAL if self._texts else Status.FAILED, code.value)

    async def _consume(self) -> Outcome:
        parts, job = self.parts, self.job
        if job.images:
            await self._to_approval()
        else:
            await self._to_streaming()
        self._publish(start_event(job.message.id, awaiting=bool(job.images)))
        await self._publish_report()
        if job.images:
            refused = await self._decision()
            if refused is not None:
                return refused
        self._sent = True
        self._sent_at = parts.clock.monotonic()
        if not job.images:
            parts.metrics.overhead.observe(self._sent_at - job.accepted_at)
        # An approval is good for one send, so a request with images is not repeated.
        stream = (
            job.provider.stream(job.payload)
            if job.images
            else stream_with_retry(
                job.provider, job.payload, sleep=parts.sleep, jitter=parts.jitter
            )
        )
        machine = Depseudonymizer(job.lookup)
        async with aclosing(stream) as events:
            try:
                return await self._receive(restored(events, machine, parts.sleep))
            finally:
                # Cancelled while text was held: it was received, so it is kept.
                if machine.holding:
                    self._add_text(machine.flush())

    async def _to_approval(self) -> None:
        for following in (Status.PRIVACY_CHECK, Status.AWAITING_APPROVAL):
            await transition(self.parts.store, self.job.message.id, self._status, following)
            self._status = following

    async def _decision(self) -> Outcome | None:
        """Ask for every image and wait (C6); None when the answer may start."""
        parts, message_id = self.parts, self.job.message.id
        approvals = [await parts.approvals.request(image) for image in self.job.images]
        for approval in approvals:
            data: dict[str, JSONValue] = {
                "approval_id": str(approval.id),
                "preview_url": f"/api/v1/files/{approval.binding.file_id}",
            }
            seq = len(self.events) + 1
            sealed = await parts.vault.seal_report(self.job.dek_id, message_id, seq, data)
            await parts.store.insert_chunk(message_id, seq, sealed)
            self._publish(approval_event(seq, data))
        state = await parts.approvals.outcome(approvals, parts.sleep)
        if state is ApprovalState.REJECTED:
            return Outcome(Status.CANCELLED)
        if state is not ApprovalState.APPROVED:
            return Outcome(Status.FAILED, ErrorCode.APPROVAL_EXPIRED.value)
        await transition(parts.store, message_id, self._status, Status.QUEUED)
        self._status = Status.QUEUED
        await self._to_streaming()
        return None

    async def _publish_report(self) -> None:
        """privacy.report, stored like text so that a replay has the same events."""
        report, message_id = self.job.report, self.job.message.id
        if not report.counts:
            return
        data: dict[str, JSONValue] = {
            # Sorted like the stored JSON: live and replayed events are the same bytes.
            "counts": dict(sorted(report.counts.items())),
            "secrets_masked": report.secrets_masked,
        }
        sealed = await self.parts.vault.seal_report(self.job.dek_id, message_id, REPORT_SEQ, data)
        await self.parts.store.insert_chunk(message_id, REPORT_SEQ, sealed)
        self._publish(report_event(REPORT_SEQ, data))

    async def _receive(self, stream: AsyncGenerator[DomainEvent]) -> Outcome:
        async with aclosing(stream) as events:
            async for event in events:
                if isinstance(event, TextDelta):
                    if not await self._room():
                        return self._broken(ErrorCode.CLIENT_SLOW)
                    self._add_text(event.text)
                elif isinstance(event, Usage):
                    self._usage = event
                elif isinstance(event, StreamError):
                    return self._broken(event.code)
                elif isinstance(event, Done):
                    if self._texts and self.job.footer:
                        self._add_text(self.job.footer)
                    return Outcome(Status.COMPLETED)
        return self._broken(ErrorCode.PROVIDER_5XX)

    async def _to_streaming(self) -> None:
        await advance(self.parts.store, self.job.message.id, self._status)
        self._status = Status.STREAMING

    # -- text ----------------------------------------------------------------

    def _add_text(self, text: str) -> None:
        if self._writer is not None and self._writer.done():
            # Text that cannot be stored must not be shown.
            self._writer.result()
        if not self._texts:
            waited = self.parts.clock.monotonic() - self._sent_at
            self.parts.metrics.first_token.observe(waited, provider=self._provider)
        self._texts.append(text)
        self._buffer.append(text)
        self._publish(token_event(len(self.events) + 1, text))
        self._dirty.set()
        if len(self._buffer) >= FLUSH_DELTAS:
            self._full.set()

    async def _write_chunks(self) -> None:
        """Store the text every 250 ms or 16 deltas."""
        while True:
            await self._dirty.wait()
            await within(FLUSH_S, self._full, self.parts.sleep)
            deltas, self._buffer = self._buffer, []
            seq = len(self.events)
            if not self._closing:
                self._dirty.clear()
                self._full.clear()
            if deltas:
                message_id = self.job.message.id
                sealed = await self.parts.vault.seal_deltas(
                    self.job.dek_id, message_id, seq, deltas
                )
                await self.parts.store.insert_chunk(message_id, seq, sealed)
            if self._closing and not self._buffer:
                return

    # -- outcome -------------------------------------------------------------

    @property
    def _provider(self) -> str:
        return self.job.target

    def _count(self, outcome: Outcome, cost: Decimal | None) -> None:
        """Only what reached a provider: a refused picture is no answer."""
        if not self._sent:
            return
        cancelled = CANCELLED if outcome.status is Status.CANCELLED else OK
        tokens_in, tokens_out = outcome.tokens or (0, 0)
        self.parts.metrics.answer(
            Answer(
                provider=self._provider,
                outcome=outcome.error_code or cancelled,
                seconds=self.parts.clock.monotonic() - self._sent_at,
                tokens_in=tokens_in,
                tokens_out=tokens_out,
                cost_usd=float(cost or 0),
                redactions=self.job.report.counts,
            )
        )

    def _tokens(self, outcome: Outcome) -> tuple[int, int] | None:
        """Reported usage, else an estimate; None when the provider delivered nothing."""
        if self._usage is not None:
            return self._usage.tokens_in, self._usage.tokens_out
        cancelled = outcome.status is Status.CANCELLED and self._sent
        if self._texts or cancelled or outcome.status is Status.COMPLETED:
            return self.job.tokens_in, self.parts.counter.count("".join(self._texts))
        return None

    async def _store_outcome(self, outcome: Outcome) -> Outcome:
        job, parts = self.job, self.parts
        if self._status is Status.AWAITING_APPROVAL and outcome.status is Status.PARTIAL:
            outcome = Outcome(Status.FAILED, outcome.error_code)
        tokens = self._tokens(outcome)
        outcome = Outcome(outcome.status, outcome.error_code, tokens)
        cost: Decimal | None = None
        usage: UsageRow | None = None
        if tokens is not None:
            if job.record_usage is not None:
                job.record_usage(*tokens)
            cost = job.profile.cost(*tokens)
            usage = UsageRow(job.user_id, parts.clock.now(), job.profile.id, *tokens, cost)
        self._count(outcome, cost)
        await self._attempt("settle", parts.budget.settle(job.reservation, usage))
        await self._attempt("finish", self._finish(outcome, cost))
        tokens_in, tokens_out = tokens or (0, 0)
        log.info(
            "stream.finished",
            message_id=str(job.message.id),
            status=outcome.status.value,
            error_code=outcome.error_code,
            events=len(self.events),
            latency=round((parts.clock.monotonic() - job.accepted_at) * 1000, 3),
            tokens={"in": tokens_in, "out": tokens_out},
            sensitivity=job.sensitivity,
            redaction_counts=dict(job.report.counts),
        )
        return outcome

    async def _finish(self, outcome: Outcome, cost: Decimal | None) -> None:
        job, parts = self.job, self.parts
        if self._status is not Status.STREAMING:
            row = await parts.store.message(job.user_id, job.message.id)
            if row is None:
                return
            self._status = row.state
            # Without a decision the answer ends where it is; it was never sent.
            if self._status is not Status.AWAITING_APPROVAL:
                await self._to_streaming()
        content = await parts.vault.seal_content(job.dek_id, job.message.id, "".join(self._texts))
        tokens = outcome.tokens or (None, None)
        await transition(
            parts.store,
            job.message.id,
            self._status,
            outcome.status,
            {
                "content_enc": content,
                "error_code": outcome.error_code,
                "tokens_in": tokens[0],
                "tokens_out": tokens[1],
                "cost_usd": cost,
                "completed_at": parts.clock.now(),
            },
        )

    async def _release(self) -> None:
        """Before the closing events, so the next request of the client is not refused."""
        await self._attempt("release", self.job.release())

    async def _attempt(self, step: str, work: Awaitable[None]) -> None:
        """The stream ends for the client even when the database is gone.

        A message that could not be finished is settled later (ChatService.settle_orphan).
        """
        try:
            await work
        except STORE_ERRORS as exc:
            log.error("stream.store_failed", step=step, error_type=type(exc).__name__)


class Subscription:
    """One client of a live stream."""

    def __init__(self, live: LiveStream, cursor: int) -> None:
        self._live = live
        #: Number of events this client has taken.
        self.cursor = cursor

    async def frames(self) -> AsyncGenerator[bytes]:
        live = self._live
        while True:
            while self.cursor < len(live.events):
                yield live.events[self.cursor].frame()
                self.cursor += 1
                live.progress()
            if live.finished:
                return
            if not await within(HEARTBEAT_S, live.news(), live.parts.sleep):
                yield PING

    def close(self) -> None:
        self._live.unsubscribe(self)
