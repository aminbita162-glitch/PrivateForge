"""Privacy gateway (C7): the only way from a conversation to an external provider.

prepare() turns the selected context into the exact outgoing payload; the egress preview and
the send use this same function, so they cannot differ. release() is the second policy layer:
it reads the sensitivity again, records the send in egress_audit and only then hands out the
provider. Every failure on this way refuses the request.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncGenerator, Awaitable, Callable, Sequence
from contextlib import aclosing, suppress
from dataclasses import dataclass, field, replace
from typing import Protocol

import structlog
from sqlalchemy.exc import SQLAlchemyError

from app.core.crypto.aead import CryptoError
from app.core.errors import ApiError
from app.services.audit import Action, AuditEvent, AuditSink
from app.services.privacy.approvals import ApprovalService, Binding
from app.services.privacy.attestation import EgressRecord, EgressStatus
from app.services.privacy.detectors.watchlist import WatchTerm
from app.services.privacy.engine import Span
from app.services.privacy.findings import Findings
from app.services.privacy.pseudonyms import (
    PseudonymBook,
    PseudonymConflictError,
    PseudonymService,
)
from app.services.privacy.redaction import PrivacyError, Redactor, Report, report_of
from app.services.privacy.shadow import ShadowEvaluator
from app.services.providers.base import (
    DomainEvent,
    ErrorCode,
    Payload,
    Provider,
    StreamError,
    Turn,
    sanitized_only,
)
from app.services.providers.registry import ProviderRegistry
from app.services.router.policy import (
    NeedsApprovalError,
    PolicyViolationError,
    RoutingDecision,
    Target,
    effective,
    level,
)
from app.services.usersettings import SettingsReader

log = structlog.get_logger("app.privacy")


class EgressSink(Protocol):
    async def append(self, record: EgressRecord) -> None:
        """Attest and store one row in its own transaction."""
        ...


class SensitivitySource(Protocol):
    async def sensitivity(self, conversation_id: uuid.UUID) -> str | None:
        """The stored sensitivity right now; None when the conversation is gone."""
        ...


@dataclass(frozen=True)
class Origin:
    """Where a text comes from."""

    conversation_id: uuid.UUID
    user_id: uuid.UUID


@dataclass(frozen=True)
class Outgoing:
    """A payload that has passed the redactor."""

    conversation_id: uuid.UUID
    decision: RoutingDecision
    payload: Payload = field(repr=False)
    report: Report
    book: PseudonymBook = field(repr=False)
    #: Sanitized images of the payload (Phase 12); each one needs its approval.
    images: tuple[Binding, ...] = ()


@dataclass(frozen=True)
class GatewayParts:
    redactor: Redactor
    pseudonyms: PseudonymService
    egress: EgressSink
    audit: AuditSink
    sensitivities: SensitivitySource
    #: The startup self-test (B7): any failed check locks the real external provider.
    external_ready: Callable[[], Awaitable[bool]]
    approvals: ApprovalService
    #: Watchlist of the user whose text is sent.
    settings: SettingsReader
    ruleset_hash: bytes
    #: Metrics about a candidate ruleset; off by default.
    shadow: ShadowEvaluator | None = None


@dataclass(frozen=True)
class DetachedEgress:
    """Rows without the id of the conversation: it has no row that the database could refer to."""

    sink: EgressSink

    async def append(self, record: EgressRecord) -> None:
        await self.sink.append(replace(record, conversation_id=None))


class GatedProvider:
    """The external provider behind release(): every attempt is checked and recorded.

    A retry is a new connection through the egress gateway, so it gets a row of its own; the
    reconciliation compares exactly these numbers.
    """

    def __init__(
        self, gateway: PrivacyGateway, outgoing: Outgoing, registry: ProviderRegistry
    ) -> None:
        self._gateway = gateway
        self._outgoing = outgoing
        self._registry = registry

    async def stream(self, payload: Payload) -> AsyncGenerator[DomainEvent]:
        """Send the prepared payload; any other one is a violation."""
        try:
            if payload is not self._outgoing.payload:
                raise PolicyViolationError
            provider = await self._gateway.release(self._outgoing, self._registry)
        except (ApiError, CryptoError, SQLAlchemyError, OSError, ValueError) as exc:
            log.error("privacy.blocked", error_type=type(exc).__name__)
            yield StreamError(ErrorCode.PRIVACY_BLOCKED)
            return
        async with aclosing(provider.stream(payload)) as events:
            async for event in events:
                yield event


class PrivacyGateway:
    def __init__(self, parts: GatewayParts) -> None:
        self._parts = parts
        self.redactor = parts.redactor
        self.approvals = parts.approvals
        self.settings = parts.settings
        #: Of this gateway only: a temporary chat has its own, which ends with it.
        self._findings = Findings()

    def for_temporary_chat(
        self,
        pseudonyms: PseudonymService,
        approvals: ApprovalService,
        sensitivities: SensitivitySource,
    ) -> PrivacyGateway:
        """The same rules and the same egress log, with everything else in memory."""
        parts = replace(
            self._parts,
            pseudonyms=pseudonyms,
            approvals=approvals,
            sensitivities=sensitivities,
            egress=DetachedEgress(self._parts.egress),
        )
        return PrivacyGateway(parts)

    async def prepare(
        self,
        origin: Origin,
        decision: RoutingDecision,
        turns: Sequence[Turn],
        build: Callable[[Sequence[Turn]], Payload],
        images: tuple[Binding, ...] = (),
    ) -> Outgoing:
        """Mask, pseudonymize and build the payload; new placeholders are stored first.

        `images` names the approval that every picture of the turns needs before release().
        """
        if not decision.external:
            raise PolicyViolationError
        redactor = self.redactor
        watchlist = await self._watchlist(origin.user_id)
        spans: list[Sequence[Span]] = []
        # One text at a time: the time limit of a call must not include a queue.
        for turn in turns:
            found = self._findings.get(origin.conversation_id, turn.content, watchlist)
            if found is None:
                found = await redactor.spans(turn.content, watchlist)
            spans.append(found)

        def work(book: PseudonymBook) -> list[Turn]:
            return [
                replace(turn, content=redactor.replace(turn.content, found, book))
                for turn, found in zip(turns, spans, strict=True)
            ]

        try:
            masked, book = await self._parts.pseudonyms.apply(origin.conversation_id, work)
        except PseudonymConflictError:
            raise PrivacyError from None
        # Only now: this needed the key of the conversation, so it was not purged meanwhile.
        for turn, found in zip(turns, spans, strict=True):
            self._findings.keep(origin.conversation_id, turn.content, watchlist, found)
        if self._parts.shadow is not None:
            self._parts.shadow.submit(turns[-1].content, spans[-1])
        report = sum((report_of(found) for found in spans), Report())
        sensitivity = effective(decision.sensitivity, findings=bool(report.counts))
        return Outgoing(
            origin.conversation_id,
            replace(decision, sensitivity=sensitivity),
            build(masked),
            report,
            book,
            images,
        )

    async def learn(self, origin: Origin, text: str) -> None:
        """Check a text that the next question will send, so that it does not wait for that.

        Without a result nothing is lost: prepare() checks every text that is not known.
        """
        with suppress(PrivacyError):
            watchlist = await self._watchlist(origin.user_id)
            if self._findings.get(origin.conversation_id, text, watchlist) is None:
                found = await self.redactor.spans(text, watchlist)
                self._findings.keep(origin.conversation_id, text, watchlist, found)

    def forget(self, conversation_id: uuid.UUID) -> None:
        """Drop what is known about the texts of a deleted conversation."""
        self._findings.forget(conversation_id)

    async def _watchlist(self, user_id: uuid.UUID) -> tuple[WatchTerm, ...]:
        """Without the terms nobody knows what to hide, so nothing is sent."""
        try:
            return (await self._parts.settings.get(user_id)).watch_terms
        except (CryptoError, SQLAlchemyError, OSError, ValueError) as exc:
            log.error("privacy.settings_unreadable", error_type=type(exc).__name__)
        raise PrivacyError

    def provider(self, outgoing: Outgoing, registry: ProviderRegistry) -> Provider:
        """The provider for this payload, and only for this one."""
        return GatedProvider(self, outgoing, registry)

    async def release(self, outgoing: Outgoing, registry: ProviderRegistry) -> Provider:
        """Check the policy again, write the audit row, then return the provider."""
        current = await self._parts.sensitivities.sensitivity(outgoing.conversation_id)
        try:
            if current is None or level(current) > level(outgoing.decision.sensitivity):
                raise PolicyViolationError
            if not sanitized_only(outgoing.payload):
                raise PolicyViolationError
            provider = registry.external(outgoing.decision)
        except PolicyViolationError:
            await self._deny(outgoing, current)
            raise
        real = outgoing.decision.target is Target.OPENAI
        if real and not await self._parts.external_ready():
            raise ApiError(503, "EXTERNAL_PROVIDER_LOCKED")
        # The bytes in the payload are hashed now; one changed byte has no approval (C8).
        carried = [
            (image.file_id, image.digest())
            for turn in outgoing.payload.turns
            for image in turn.images
        ]
        if carried != [(image.file_id, image.sha256) for image in outgoing.images]:
            raise NeedsApprovalError
        await self._parts.approvals.consume(outgoing.images)
        # Without this row nothing is sent: an error here ends the request.
        await self._parts.egress.append(
            self._record(outgoing, outgoing.decision.sensitivity, EgressStatus.ALLOWED)
        )
        return provider

    async def _deny(self, outgoing: Outgoing, current: str | None) -> None:
        log.critical(
            "privacy.policy_violation",
            conversation_id=str(outgoing.conversation_id),
            decided=outgoing.decision.sensitivity,
            current=current,
        )
        event = AuditEvent(Action.POLICY_VIOLATION, target=str(outgoing.conversation_id))
        await self._parts.audit.append(event)
        if current is not None:
            await self._parts.egress.append(self._record(outgoing, current, EgressStatus.DENIED))

    def _record(self, outgoing: Outgoing, sensitivity: str, status: EgressStatus) -> EgressRecord:
        return EgressRecord(
            conversation_id=outgoing.conversation_id,
            provider=outgoing.decision.target.value,
            model_id=outgoing.payload.model_id,
            sensitivity=sensitivity,
            redaction_counts=outgoing.report.counts,
            payload_sha256=outgoing.payload.sha256(),
            status=status,
            ruleset_hash=self._parts.ruleset_hash,
            sanitized_image_sha256=tuple(image.sha256 for image in outgoing.images),
        )
