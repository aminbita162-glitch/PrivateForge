"""An offline key and the protocol twin of app.db.operationstore."""

from __future__ import annotations

import base64
import hashlib
import secrets
import uuid
from dataclasses import dataclass, field, replace

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.services.audit import AuditEvent
from app.services.operations.minisign import PublicKey
from app.services.operations.model import OPEN, OperationRecord, State


@dataclass
class OfflineKey:
    """Writes signatures in the format of minisign; a real one is in test_minisign.py."""

    signer: Ed25519PrivateKey = field(default_factory=Ed25519PrivateKey.generate)
    key_id: bytes = field(default_factory=lambda: secrets.token_bytes(8))

    @property
    def public(self) -> PublicKey:
        return PublicKey(self.key_id, self.signer.public_key().public_bytes_raw())

    def sign(self, message: bytes, comment: str = "synthetic") -> str:
        value = self.signer.sign(hashlib.blake2b(message).digest())
        trusted = self.signer.sign(value + comment.encode("utf-8"))
        first = base64.b64encode(b"ED" + self.key_id + value).decode()
        second = base64.b64encode(trusted).decode()
        return f"untrusted comment: x\n{first}\ntrusted comment: {comment}\n{second}\n"


class MemoryOperationStore:
    def __init__(self) -> None:
        self.rows: dict[uuid.UUID, OperationRecord] = {}
        self.events: list[AuditEvent] = []

    async def append(self, event: AuditEvent) -> None:
        """AuditSink of the service: refused attempts."""
        self.events.append(event)

    async def insert(self, row: OperationRecord, event: AuditEvent) -> bool:
        if any(old.kind == row.kind and old.state in OPEN for old in self.rows.values()):
            return False
        self.rows[row.id] = row
        self.events.append(event)
        return True

    async def operation(self, operation_id: uuid.UUID) -> OperationRecord | None:
        return self.rows.get(operation_id)

    async def operations(self, limit: int) -> list[OperationRecord]:
        return list(self.rows.values())[::-1][:limit]

    async def move(
        self,
        operation_id: uuid.UUID,
        old: State,
        new: State,
        event: AuditEvent,
        signature: bytes | None = None,
    ) -> bool:
        row = self.rows[operation_id]
        if row.state != old:
            return False
        self.rows[operation_id] = replace(
            row, state=new.value, signature=signature or row.signature
        )
        self.events.append(event)
        return True

    @property
    def actions(self) -> list[str]:
        return [event.action.value for event in self.events]
