"""In-memory twins of the privacy stores."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from app.core.clock import FrozenClock
from app.core.crypto.registry import KeyService
from app.services.audit import AuditEvent
from app.services.privacy.approvals import ApprovalService
from app.services.privacy.attestation import EgressPage, EgressRecord, EgressReport
from app.services.privacy.engine import PrivacyEngine, Span
from app.services.privacy.gateway import GatewayParts, PrivacyGateway, SensitivitySource
from app.services.privacy.pseudonyms import PseudonymRow, PseudonymService
from app.services.privacy.redaction import Analyzer, Redactor
from app.services.privacy.ruleset import default_ruleset
from app.services.privacy.shadow import ShadowEvaluator
from app.services.temporary.stores import RamApprovals, RamPseudonyms
from app.services.usersettings import SettingsReader, UserSettings
from tests.timing import ManualTime


class MemoryPseudonymStore(RamPseudonyms):
    """The protocol twin of app.db.pseudonymstore.SqlPseudonymStore."""

    def __init__(self) -> None:
        super().__init__()
        #: Rows another process stores just before the next insert.
        self.rivals: list[tuple[uuid.UUID, PseudonymRow]] = []
        self.always_busy = False

    async def pseudonyms(self, conversation_id: uuid.UUID) -> list[PseudonymRow]:
        await asyncio.sleep(0)
        return await super().pseudonyms(conversation_id)

    async def add_pseudonyms(
        self, conversation_id: uuid.UUID, rows: Sequence[PseudonymRow]
    ) -> bool:
        await asyncio.sleep(0)
        for owner, row in self.rivals:
            self.rows[owner, row.placeholder] = row
        self.rivals.clear()
        return not self.always_busy and await super().add_pseudonyms(conversation_id, rows)


class MemoryEgress:
    """Keeps the records; `error` makes the next append fail."""

    def __init__(self) -> None:
        self.records: list[EgressRecord] = []
        self.error: Exception | None = None

    async def append(self, record: EgressRecord) -> None:
        await asyncio.sleep(0)
        if self.error is not None:
            raise self.error
        self.records.append(record)


class MemoryAudit:
    def __init__(self) -> None:
        self.events: list[AuditEvent] = []

    async def append(self, event: AuditEvent) -> None:
        self.events.append(event)


class MemoryEgressPages:
    """GET /admin/egress-audit without a database."""

    async def page(self, limit: int) -> EgressPage:
        return EgressPage([], EgressReport(0, 0, None))


@dataclass
class FixedSettings:
    """The same settings for every user; `error` is raised instead."""

    value: UserSettings = field(default_factory=UserSettings)
    error: Exception | None = None

    async def get(self, user_id: uuid.UUID) -> UserSettings:
        if self.error is not None:
            raise self.error
        return self.value


async def ready() -> bool:
    return True


async def inline(analyze: Callable[[str], list[Span]], text: str) -> list[Span]:
    """No thread: the number of event loop turns must not depend on the machine."""
    return analyze(text)


def inline_redactor(analyzer: Analyzer) -> Redactor:
    return Redactor(analyzer, b"p" * 32, run=inline)


class MemoryApprovals(RamApprovals):
    """The protocol twin of app.db.approvalstore.SqlApprovalStore."""


@dataclass
class PrivacyWorld:
    """A real engine (without the language model) and in-memory stores."""

    sensitivities: SensitivitySource
    pseudonyms: MemoryPseudonymStore = field(default_factory=MemoryPseudonymStore)
    egress: MemoryEgress = field(default_factory=MemoryEgress)
    audit: MemoryAudit = field(default_factory=MemoryAudit)
    approvals: MemoryApprovals = field(default_factory=MemoryApprovals)
    clock: FrozenClock = field(default_factory=ManualTime)
    shadow: ShadowEvaluator | None = None
    settings: SettingsReader = field(default_factory=FixedSettings)

    def gateway(self, keys: KeyService, analyzer: Analyzer | None = None) -> PrivacyGateway:
        return PrivacyGateway(
            GatewayParts(
                redactor=inline_redactor(analyzer or PrivacyEngine(default_ruleset())),
                pseudonyms=PseudonymService(self.pseudonyms, keys),
                egress=self.egress,
                audit=self.audit,
                sensitivities=self.sensitivities,
                external_ready=ready,
                approvals=ApprovalService(self.approvals, self.clock, uuid.uuid4),
                settings=self.settings,
                shadow=self.shadow,
                ruleset_hash=bytes.fromhex(default_ruleset().ruleset_hash),
            )
        )


class FixedSensitivity:
    """The stored sensitivity, as another request may have changed it."""

    def __init__(self, value: str | None) -> None:
        self.value = value

    async def sensitivity(self, conversation_id: uuid.UUID) -> str | None:
        return self.value
