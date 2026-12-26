"""External digest of both audit chains (ADR-023, Phase 16 D6).

A chain proves that its rows fit together. Whoever owns the schema could still cut off its newest
rows, or write all of it again with fitting hashes. scripts/worm_digest.sh therefore copies the
newest hash of each chain to an append-only file of the host every day, and
`pfctl audit verify --heads FILE` looks for every one of these hashes in the database.

A row that is missing is fine only after retention: a checkpoint covers it, and it was old
enough. So a forged checkpoint does not explain why a young row is gone.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Annotated, Final, Protocol

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError

from app.core.crypto.compare import secure_compare
from app.services.audit import CHAIN_AUDIT_LOG
from app.services.privacy.attestation import CHAIN_EGRESS

CHAINS: Final = (CHAIN_AUDIT_LOG, CHAIN_EGRESS)
#: One line a day for more than a hundred years.
MAX_BYTES: Final = 20_000_000


class HeadsError(ValueError):
    """The file is no list of heads."""


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Head(_Model):
    """The newest row of a chain."""

    id: int = Field(ge=1)
    #: row_hash or attestation of the row.
    hash: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    ts: AwareDatetime


class Heads(_Model):
    """One line of the file; a chain without rows is null."""

    at: AwareDatetime
    audit_log: Head | None
    egress_audit: Head | None

    def of(self, chain: str) -> Head | None:
        return self.audit_log if chain == CHAIN_AUDIT_LOG else self.egress_audit


@dataclass(frozen=True)
class Stored:
    """What the database has for the rows of the file."""

    hashes: Mapping[int, bytes | None]
    #: Last row that retention removed.
    removed_up_to: int


class HeadSource(Protocol):
    async def heads(self) -> Heads: ...

    async def stored(self, chain: str, ids: Sequence[int]) -> Stored: ...


def parse(text: str) -> list[Heads]:
    lines = [line for line in text.splitlines() if line.strip()]
    if not lines:
        raise HeadsError("the file has no heads")
    found: list[Heads] = []
    for number, line in enumerate(lines, start=1):
        try:
            found.append(Heads.model_validate_json(line))
        except ValidationError:
            raise HeadsError(f"line {number} is damaged") from None
    return found


def mismatch(
    chain: str, heads: Sequence[Head], stored: Stored, now: datetime, age: timedelta
) -> str | None:
    """The first head that the database cannot explain."""
    for head in heads:
        if head.id in stored.hashes:
            value = stored.hashes[head.id]
            if value is None or not secure_compare(value, bytes.fromhex(head.hash)):
                return f"{chain} row {head.id} was altered"
        elif head.id > stored.removed_up_to or now - head.ts < age:
            return f"{chain} row {head.id} is missing"
    return None


async def compare(
    source: HeadSource, lines: Sequence[Heads], now: datetime, ages: Mapping[str, timedelta]
) -> str | None:
    """None when every recorded head is still there or was removed by retention."""
    for chain in CHAINS:
        heads = [head for line in lines if (head := line.of(chain)) is not None]
        stored = await source.stored(chain, sorted({head.id for head in heads}))
        problem = mismatch(chain, heads, stored, now, ages[chain])
        if problem is not None:
            return problem
    return None
