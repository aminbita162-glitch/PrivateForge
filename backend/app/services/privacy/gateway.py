"""Privacy gateway (C7): the only way from a conversation to an external provider.

prepare() turns the selected context into the exact outgoing payload; the egress preview and
the send use this same function, so they cannot differ. release() is the second policy layer:
it reads the sensitivity again, records the send in egress_audit and only then hands out the
provider. Every failure on this way refuses the request.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field, replace
from typing import Protocol

import structlog

from app.core.errors import ApiError
from app.services.audit import Action, AuditEvent, AuditSink
from app.services.privacy.attestation import EgressRecord, EgressStatus
from app.services.privacy.pseudonyms import (
    PseudonymBook,
    PseudonymConflictError,
    PseudonymService,
)
from app.services.privacy.redaction import PrivacyError, Redactor, Report, report_of
from app.services.providers.base import Payload, Provider, Turn
from app.services.providers.registry import ProviderRegistry
from app.services.router.policy import (
    PolicyViolationError,
    RoutingDecision,
    Target,
    effective,
    level,
)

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
class Outgoing:
    """A payload that has passed the redactor."""

    conversation_id: uuid.UUID
    decision: RoutingDecision
    payload: Payload = field(repr=False)
    report: Report
    book: PseudonymBook = field(repr=False)


@dataclass(frozen=True)
class GatewayParts:
    redactor: Redactor
    pseudonyms: PseudonymService
    egress: EgressSink
    audit: AuditSink
    sensitivities: SensitivitySource
    #: The startup self-test (B7): any failed check locks the real external provider.
    external_ready: Callable[[], Awaitable[bool]]
    ruleset_hash: bytes


class PrivacyGateway:
    def __init__(self, parts: GatewayParts) -> None:
        self._parts = parts
        self.redactor = parts.redactor

    async def prepare(
        self,
        conversation_id: uuid.UUID,
        decision: RoutingDecision,
        turns: Sequence[Turn],
        build: Callable[[Sequence[Turn]], Payload],
    ) -> Outgoing:
        """Mask, pseudonymize and build the payload; new placeholders are stored first."""
        if not decision.external:
            raise PolicyViolationError
        redactor = self.redactor
        # One text at a time: the time limit of a call must not include a queue.
        spans = [await redactor.spans(turn.content) for turn in turns]

        def work(book: PseudonymBook) -> list[Turn]:
            return [
                replace(turn, content=redactor.replace(turn.content, found, book))
                for turn, found in zip(turns, spans, strict=True)
            ]

        try:
            masked, book = await self._parts.pseudonyms.apply(conversation_id, work)
        except PseudonymConflictError:
            raise PrivacyError from None
        report = sum((report_of(found) for found in spans), Report())
        sensitivity = effective(decision.sensitivity, findings=bool(report.counts))
        return Outgoing(
            conversation_id,
            replace(decision, sensitivity=sensitivity),
            build(masked),
            report,
            book,
        )

    async def release(self, outgoing: Outgoing, registry: ProviderRegistry) -> Provider:
        """Check the policy again, write the audit row, then return the provider."""
        current = await self._parts.sensitivities.sensitivity(outgoing.conversation_id)
        try:
            if current is None or level(current) > level(outgoing.decision.sensitivity):
                raise PolicyViolationError
            provider = registry.external(outgoing.decision)
        except PolicyViolationError:
            await self._deny(outgoing, current)
            raise
        real = outgoing.decision.target is Target.OPENAI
        if real and not await self._parts.external_ready():
            raise ApiError(503, "EXTERNAL_PROVIDER_LOCKED")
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
        )
