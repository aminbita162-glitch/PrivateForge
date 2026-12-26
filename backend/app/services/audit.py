"""Audit chain (C4, Phase 6 D2): canonical rows, hashing and verification.

row_hash = SHA256(prev_hash || canonical_json(row without row_hash)). Canonical JSON is
UTF-8 with sorted keys and no whitespace; timestamps are RFC3339 UTC with microseconds;
bytes are lowercase hex. The first row of a chain has prev_hash NULL (hashed as the empty
string). After retention (DEV-9) the chain starts at the latest audit_checkpoints row.

This module is pure; app.db.auditlog stores the rows under the advisory lock. The chain
shows modified, inserted, reordered and missing rows. It cannot show that the newest rows
were cut off: the external digest does (ADR-023, app.services.heads).
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Final, Protocol

from app.core.crypto.compare import secure_compare

#: Chain name in audit_checkpoints.
CHAIN_AUDIT_LOG: Final = "audit_log"


class Action(StrEnum):
    """Every action that may be written to audit_log."""

    LOGIN_SUCCESS = "login.success"
    LOGIN_FAILURE = "login.failure"
    LOCKOUT = "lockout"
    TOTP_ENABLED = "totp.enabled"
    TOTP_DISABLED = "totp.disabled"
    RECOVERY_USED = "recovery.used"
    SESSION_REVOKED = "session.revoked"
    REAUTH_SUCCESS = "reauth.success"
    REAUTH_FAILURE = "reauth.failure"
    CREDENTIAL_CHANGED = "credential.changed"
    POLICY_CHANGE = "policy.change"
    POLICY_VIOLATION = "policy.violation"
    KEYS_INITIALIZED = "keys.initialized"
    KEYS_UNLOCKED = "keys.unlocked"
    KEYS_KEK_ROTATED = "keys.kek_rotated"
    KEYS_DEK_ROTATED = "keys.dek_rotated"
    KEYS_REKEYED = "keys.rekeyed"
    CONVERSATION_PURGED = "conversation.purged"
    BUDGET_TRIPPED = "budget.tripped"
    BUDGET_RESET = "budget.reset"
    RETENTION_APPLIED = "retention.applied"
    ADMIN_BOOTSTRAP = "admin.bootstrap"
    ADMIN_TOTP_RESET = "admin.totp_reset"
    ADMIN_UNLOCK_ACCOUNT = "admin.unlock_account"
    #: Dual control (ADR-017); the target is the kind and the id of the operation.
    OPERATION_REQUESTED = "operation.requested"
    OPERATION_CANCELLED = "operation.cancelled"
    OPERATION_EXPIRED = "operation.expired"
    OPERATION_REJECTED = "operation.rejected"
    OPERATION_AUTHORIZED = "operation.authorized"
    OPERATION_EXECUTED = "operation.executed"
    BREAK_GLASS_USED = "break_glass.used"
    OFFLINE_KEY_SET = "offline_key.set"
    CONTENT_PURGED = "content.purged"
    CONTENT_EXPORTED = "content.exported"
    CONTENT_IMPORTED = "content.imported"


@dataclass(frozen=True)
class AuditEvent:
    """What happened; `target` is an id or a fixed word, never user content."""

    action: Action
    actor: uuid.UUID | None = None
    target: str | None = None
    ip_hash: bytes | None = None


@dataclass(frozen=True)
class AuditRow:
    """One audit_log row without row_hash."""

    id: int
    ts: datetime
    actor: uuid.UUID | None
    action: str
    target: str | None
    ip_hash: bytes | None
    prev_hash: bytes | None


@dataclass(frozen=True)
class ChainReport:
    """Result of a verification; broken_id is the first row that does not fit."""

    checked: int
    broken_id: int | None
    from_checkpoint: bool

    @property
    def ok(self) -> bool:
        return self.broken_id is None


class AuditSink(Protocol):
    """Audit service: append one event in its own transaction."""

    async def append(self, event: AuditEvent) -> None: ...


def _hex(value: bytes | None) -> str | None:
    return None if value is None else value.hex()


def rfc3339_micros(value: datetime) -> str:
    """UTC timestamp such as 2026-01-02T03:04:05.000000Z."""
    return value.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def canonical_json(row: AuditRow) -> bytes:
    """The hashed form of a row (C4)."""
    fields = {
        "id": row.id,
        "ts": rfc3339_micros(row.ts),
        "actor": None if row.actor is None else str(row.actor),
        "action": row.action,
        "target": row.target,
        "ip_hash": _hex(row.ip_hash),
        "prev_hash": _hex(row.prev_hash),
    }
    text = json.dumps(fields, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return text.encode("utf-8")


def row_hash(row: AuditRow) -> bytes:
    return hashlib.sha256((row.prev_hash or b"") + canonical_json(row)).digest()


class ChainVerifier:
    """Feed rows in id order; stops judging at the first row that breaks the chain."""

    def __init__(self, checkpoint: tuple[int, bytes] | None = None) -> None:
        self._last_id = 0 if checkpoint is None else checkpoint[0]
        self._prev: bytes | None = None if checkpoint is None else checkpoint[1]
        self._from_checkpoint = checkpoint is not None
        self._checked = 0
        self._broken: int | None = None

    def feed(self, row: AuditRow, stored_hash: bytes) -> bool:
        """True while the chain is intact."""
        if self._broken is not None:
            return False
        links = row.id > self._last_id and secure_compare(row.prev_hash or b"", self._prev or b"")
        if not links or not secure_compare(row_hash(row), stored_hash):
            self._broken = row.id
            return False
        self._checked += 1
        self._last_id = row.id
        self._prev = stored_hash
        return True

    def report(self) -> ChainReport:
        return ChainReport(self._checked, self._broken, self._from_checkpoint)
