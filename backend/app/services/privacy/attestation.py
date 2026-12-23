"""Proof-of-Redaction (C7.1): attested, chained metadata of every external send.

attestation_i = HMAC-SHA256(K_audit, canonical(row fields, attestation_{i-1})). Canonical JSON
follows app.services.audit. A row holds metadata only, never text. When a conversation is
purged the database clears conversation_id (ON DELETE SET NULL); such a row can no longer be
recomputed, so it is reported as detached, while its stored attestation still links the chain.

This module is pure; app.db.egressaudit stores the rows under the advisory lock.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Final, Protocol

from app.core.crypto.compare import secure_compare
from app.services.audit import rfc3339_micros
from app.services.privacy.ruleset import POLICY_VERSION

#: Chain name in audit_checkpoints.
CHAIN_EGRESS: Final = "egress_audit"

#: attest_key_id -> K_audit generation; None when the key is unknown.
type KeyLookup = Callable[[int], bytes | None]


class EgressStatus(StrEnum):
    ALLOWED = "ALLOWED"
    DENIED = "DENIED"


@dataclass(frozen=True)
class EgressRecord:
    """What is about to leave (or was refused)."""

    conversation_id: uuid.UUID | None
    provider: str
    model_id: str
    sensitivity: str
    redaction_counts: Mapping[str, int]
    payload_sha256: bytes
    status: EgressStatus
    ruleset_hash: bytes
    policy_version: str = POLICY_VERSION
    sanitized_image_sha256: tuple[bytes, ...] = ()


@dataclass(frozen=True)
class AttestedFields:
    """The fields of a stored row that the attestation covers."""

    id: int
    ts: datetime
    conversation_id: uuid.UUID | None
    model_id: str | None
    payload_sha256: bytes | None
    sanitized_image_sha256: tuple[bytes, ...]
    policy_version: str | None
    ruleset_hash: bytes | None
    sensitivity: str | None


def canonical(row: AttestedFields, previous: bytes | None) -> bytes:
    """The signed form of a row (C7.1 field list)."""
    fields = {
        "ts": rfc3339_micros(row.ts),
        "conversation_id": None if row.conversation_id is None else str(row.conversation_id),
        "model_id": row.model_id,
        "payload_sha256": None if row.payload_sha256 is None else row.payload_sha256.hex(),
        "sanitized_image_sha256": [value.hex() for value in row.sanitized_image_sha256],
        "policy_version": row.policy_version,
        "ruleset_hash": None if row.ruleset_hash is None else row.ruleset_hash.hex(),
        "sensitivity": row.sensitivity,
        "previous": None if previous is None else previous.hex(),
    }
    text = json.dumps(fields, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return text.encode("utf-8")


def attest(key: bytes, row: AttestedFields, previous: bytes | None) -> bytes:
    return hmac.new(key, canonical(row, previous), hashlib.sha256).digest()


@dataclass(frozen=True)
class EgressReport:
    """Result of a verification; broken_id is the first row that does not fit."""

    checked: int
    detached: int
    broken_id: int | None

    @property
    def ok(self) -> bool:
        return self.broken_id is None


@dataclass(frozen=True)
class EgressEntry:
    """A stored row as the owner sees it; `verified` is its place in the chain."""

    id: int
    ts: datetime
    conversation_id: uuid.UUID | None
    provider: str | None
    model_id: str | None
    sensitivity: str | None
    redaction_counts: Mapping[str, int] | None
    payload_sha256: bytes | None
    status: str | None
    verified: bool


@dataclass(frozen=True)
class EgressPage:
    """The newest rows and the result for the whole chain."""

    entries: list[EgressEntry]
    report: EgressReport


class EgressReader(Protocol):
    async def page(self, limit: int) -> EgressPage: ...


@dataclass
class EgressVerifier:
    """Feed rows in id order; stops judging at the first row that breaks the chain."""

    keys: KeyLookup = field(repr=False)
    previous: bytes | None = None
    _checked: int = 0
    _detached: int = 0
    _broken: int | None = None

    def feed(self, row: AttestedFields, key_id: int | None, attestation: bytes | None) -> bool:
        """True while the chain is intact."""
        if self._broken is not None:
            return False
        key = None if key_id is None else self.keys(key_id)
        if key is None or attestation is None:
            self._broken = row.id
            return False
        if row.conversation_id is None:
            self._detached += 1
        elif secure_compare(attest(key, row, self.previous), attestation):
            self._checked += 1
        else:
            self._broken = row.id
            return False
        self.previous = attestation
        return True

    def report(self) -> EgressReport:
        return EgressReport(self._checked, self._detached, self._broken)
