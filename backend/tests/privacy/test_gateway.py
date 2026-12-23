"""G04, G05, G21: the gateway is the second policy layer and records every send."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass

import pytest

from app.core.config import Settings
from app.core.crypto.registry import KeyService
from app.services.audit import Action
from app.services.privacy.attestation import EgressStatus
from app.services.privacy.engine import PrivacyEngine
from app.services.privacy.gateway import GatewayParts, Outgoing, PrivacyGateway
from app.services.privacy.pseudonyms import PseudonymService
from app.services.privacy.redaction import Analyzer, PrivacyError, Redactor
from app.services.privacy.ruleset import default_ruleset
from app.services.providers.base import Payload, Turn
from app.services.providers.registry import ProviderRegistry
from app.services.router.policy import PolicyViolationError, RoutingDecision, Target
from tests.privacy.fakes import FixedSensitivity, MemoryAudit, MemoryEgress, MemoryPseudonymStore
from tests.privacy.test_redaction import BrokenAnalyzer

ONE = uuid.UUID(int=1)
SENSITIVE = RoutingDecision(Target.MOCK, "SENSITIVE")
TURNS = (
    Turn("system", "Answer sara@example.org politely."),
    Turn("user", "Write to sara@example.org and omid@example.org"),
)


def build(turns: Sequence[Turn]) -> Payload:
    return Payload("synthetic-model", "responses", tuple(turns), 100)


@dataclass
class Gate:
    gateway: PrivacyGateway
    pseudonyms: MemoryPseudonymStore
    egress: MemoryEgress
    audit: MemoryAudit
    stored: FixedSensitivity
    registry: ProviderRegistry

    async def prepare(
        self, decision: RoutingDecision = SENSITIVE, turns: Sequence[Turn] = TURNS
    ) -> Outgoing:
        return await self.gateway.prepare(ONE, decision, turns, build)


def make_gate(keys: KeyService, analyzer: Analyzer | None = None) -> Gate:
    pseudonyms, egress, audit = MemoryPseudonymStore(), MemoryEgress(), MemoryAudit()
    stored = FixedSensitivity("SENSITIVE")
    gateway = PrivacyGateway(
        GatewayParts(
            redactor=Redactor(analyzer or PrivacyEngine(default_ruleset()), b"p" * 32),
            pseudonyms=PseudonymService(pseudonyms, keys),
            egress=egress,
            audit=audit,
            sensitivities=stored,
            ruleset_hash=b"r" * 32,
        )
    )
    registry = ProviderRegistry(Settings(env="test"))
    return Gate(gateway, pseudonyms, egress, audit, stored, registry)


@pytest.fixture
def gate(keys: KeyService) -> Gate:
    return make_gate(keys)


async def test_the_payload_holds_placeholders_only(gate: Gate) -> None:
    outgoing = await gate.prepare()
    assert [turn.content for turn in outgoing.payload.turns] == [
        "Answer <EMAIL_1> politely.",
        "Write to <EMAIL_1> and <EMAIL_2>",
    ]
    assert outgoing.report.counts == {"EMAIL": 3}
    assert outgoing.book.original("<EMAIL_2>") == "omid@example.org"
    assert "example.org" not in repr(outgoing)


async def test_history_gets_the_same_payload_every_time(gate: Gate) -> None:
    first = await gate.prepare()
    longer = (*TURNS, Turn("assistant", "Done, omid@example.org"), Turn("user", "neda@example.org"))
    second = await gate.prepare(turns=longer)
    assert second.payload.turns[:2] == first.payload.turns
    assert [turn.content for turn in second.payload.turns[2:]] == ["Done, <EMAIL_2>", "<EMAIL_3>"]
    assert (await gate.prepare()).payload.sha256() == first.payload.sha256()


async def test_a_send_is_recorded_before_the_provider_is_handed_out(gate: Gate) -> None:
    outgoing = await gate.prepare()
    assert gate.egress.records == []
    assert await gate.gateway.release(outgoing, gate.registry) is gate.registry.mock
    (record,) = gate.egress.records
    assert record.status is EgressStatus.ALLOWED
    assert record.payload_sha256 == outgoing.payload.sha256()
    assert (record.provider, record.sensitivity) == ("mock", "SENSITIVE")
    assert "example.org" not in repr(record)


async def test_without_an_audit_row_nothing_is_sent(gate: Gate) -> None:
    outgoing = await gate.prepare()
    gate.egress.error = OSError("database gone")
    with pytest.raises(OSError, match="database gone"):
        await gate.gateway.release(outgoing, gate.registry)


async def test_a_conversation_raised_after_the_decision_is_denied(gate: Gate) -> None:
    outgoing = await gate.prepare()
    gate.stored.value = "LOCAL_ONLY"
    with pytest.raises(PolicyViolationError):
        await gate.gateway.release(outgoing, gate.registry)
    assert [event.action for event in gate.audit.events] == [Action.POLICY_VIOLATION]
    (record,) = gate.egress.records
    assert (record.status, record.sensitivity) == (EgressStatus.DENIED, "LOCAL_ONLY")


async def test_a_router_bug_is_stopped_by_the_gateway(gate: Gate) -> None:
    """Forced bug: the router marks a LOCAL_ONLY conversation as external."""
    gate.stored.value = "LOCAL_ONLY"
    for decided in ("LOCAL_ONLY", "SENSITIVE"):
        outgoing = await gate.prepare(RoutingDecision(Target.MOCK, decided))
        with pytest.raises(PolicyViolationError):
            await gate.gateway.release(outgoing, gate.registry)
    assert len(gate.audit.events) == 2
    assert {record.status for record in gate.egress.records} == {EgressStatus.DENIED}


async def test_a_deleted_conversation_is_denied(gate: Gate) -> None:
    outgoing = await gate.prepare()
    gate.stored.value = None
    with pytest.raises(PolicyViolationError):
        await gate.gateway.release(outgoing, gate.registry)
    assert len(gate.audit.events) == 1


async def test_a_local_decision_has_no_payload(gate: Gate) -> None:
    with pytest.raises(PolicyViolationError):
        await gate.prepare(RoutingDecision(Target.LOCAL, "LOCAL_ONLY"))


async def test_public_text_with_findings_is_sent_as_sensitive(gate: Gate) -> None:
    public = RoutingDecision(Target.MOCK, "PUBLIC")
    assert (await gate.prepare(public)).decision.sensitivity == "SENSITIVE"
    plain = await gate.prepare(public, (Turn("user", "hello"),))
    assert plain.decision.sensitivity == "PUBLIC"


async def test_redactor_and_pseudonym_failures_refuse(gate: Gate, keys: KeyService) -> None:
    with pytest.raises(PrivacyError):
        await make_gate(keys, BrokenAnalyzer()).prepare()
    gate.pseudonyms.always_busy = True
    with pytest.raises(PrivacyError):
        await gate.prepare()
    assert gate.egress.records == []
