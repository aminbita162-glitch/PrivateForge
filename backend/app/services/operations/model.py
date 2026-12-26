"""Operations of class C2 (ADR-017): what they are, their parameters and what gets signed."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Annotated, Final, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.services.audit import AuditEvent

#: Between the request and the first moment at which it can be authorized.
COOLDOWN: Final = timedelta(hours=24)
#: After the cooldown; an operation that nobody finished must not stay usable for ever.
VALID_FOR: Final = timedelta(days=7)
NONCE_BYTES: Final = 32


class Kind(StrEnum):
    GLOBAL_PURGE = "global_purge"
    KEK_ROTATION = "kek_rotation"
    FULL_EXPORT = "full_export"
    ESCROW_REGENERATION = "escrow_regeneration"
    BACKUP_POLICY = "backup_policy"
    TOTP_DISABLE = "totp_disable"


#: Typed by the owner, letter by letter; the same in every language.
PHRASES: Final[Mapping[Kind, str]] = {
    Kind.GLOBAL_PURGE: "PURGE EVERYTHING",
    Kind.KEK_ROTATION: "ROTATE THE KEK",
    Kind.FULL_EXPORT: "EXPORT EVERYTHING",
    Kind.ESCROW_REGENERATION: "REGENERATE THE ESCROW",
    Kind.BACKUP_POLICY: "CHANGE THE BACKUP POLICY",
    Kind.TOTP_DISABLE: "DISABLE TOTP",
}


class State(StrEnum):
    PENDING = "PENDING"
    CANCELLED = "CANCELLED"
    AUTHORIZED = "AUTHORIZED"
    EXECUTED = "EXECUTED"
    EXPIRED = "EXPIRED"


#: States in which something can still happen.
OPEN: Final = (State.PENDING, State.AUTHORIZED)


class _Params(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class NoParams(_Params):
    """The kind says everything."""


#: A public X25519 recipient of age.
Recipient = Annotated[str, Field(pattern=r"^age1[02-9ac-hj-np-z]{58}$")]


class ExportParams(_Params):
    recipient: Recipient


class BackupParams(_Params):
    """Snapshots that are kept, and where the second copy goes (empty: nowhere)."""

    keep_daily: int = Field(ge=1, le=366)
    keep_weekly: int = Field(ge=0, le=520)
    keep_monthly: int = Field(ge=0, le=240)
    offsite: str = Field(default="", max_length=300, pattern=r"^[A-Za-z0-9:/._@%+-]*$")


type Params = NoParams | ExportParams | BackupParams

_MODELS: Final[Mapping[Kind, type[NoParams | ExportParams | BackupParams]]] = {
    Kind.FULL_EXPORT: ExportParams,
    Kind.BACKUP_POLICY: BackupParams,
}


class ParamsError(ValueError):
    """The parameters do not fit the kind; never repeats them."""


def parse_params(kind: Kind, values: Mapping[str, object]) -> Params:
    try:
        return _MODELS.get(kind, NoParams).model_validate(dict(values))
    except ValidationError:
        raise ParamsError("the parameters do not fit this operation") from None


def params_hash(kind: Kind, params: Params) -> bytes:
    """The table stores only this, so whoever executes has to know the parameters again."""
    fields = {"kind": kind.value, "params": params.model_dump(mode="json")}
    text = json.dumps(fields, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).digest()


@dataclass(frozen=True)
class OperationRecord:
    """One row of pending_operations."""

    id: uuid.UUID
    kind: str
    requested_at: datetime
    executes_at: datetime
    state: str
    nonce: bytes = field(repr=False)
    signature: bytes | None = field(repr=False)
    requested_by: uuid.UUID | None
    params_hash: bytes

    @property
    def expires_at(self) -> datetime:
        return self.executes_at + VALID_FOR

    @property
    def line(self) -> str:
        """What the offline key signs, together with a line feed: one nonce, one operation."""
        return (
            f"privateforge-operation-v1 {self.id} {self.kind}"
            f" {self.params_hash.hex()} {self.nonce.hex()}"
        )

    @property
    def message(self) -> bytes:
        return f"{self.line}\n".encode("ascii")


class OperationStore(Protocol):
    """Every change is a compare-and-set, with its audit event in the same transaction."""

    async def insert(self, row: OperationRecord, event: AuditEvent) -> bool:
        """False when an open operation of this kind exists already."""
        ...

    async def operation(self, operation_id: uuid.UUID) -> OperationRecord | None: ...

    async def operations(self, limit: int) -> list[OperationRecord]:
        """Newest first."""
        ...

    async def move(
        self,
        operation_id: uuid.UUID,
        old: State,
        new: State,
        event: AuditEvent,
        signature: bytes | None = None,
    ) -> bool:
        """False when the row is not in `old` any more; then nothing is written."""
        ...
