"""pfctl retention run and the cleanup job without a database (Phase 15 D5)."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import UTC, datetime

import pytest

from app.cli.main import build_parser
from app.cli.retention import RetentionContext, run_retention_command
from app.core.clock import FrozenClock
from app.core.crypto.aead import CryptoError
from app.core.crypto.registry import KeyService
from app.services.audit import ChainReport
from app.services.files.store import JOB_CLEANUP
from app.services.privacy.attestation import EgressReport
from app.services.usage.periods import months_before
from app.workers.purge import cleanup_handlers
from app.workers.queue import PERIODIC, JobContext
from tests.core.crypto.fakes import MemoryKeyStore
from tests.files.fakes import MemoryFileStore, MemoryJobQueue

NOW = datetime(2026, 3, 15, 12, 30, tzinfo=UTC)


class Recorder:
    """Stands for the deletion; keeps how it was called."""

    def __init__(self) -> None:
        self.calls: list[bool] = []

    async def run(self, *, dry_run: bool) -> dict[str, int]:
        self.calls.append(dry_run)
        return {"egress_audit": 3, "audit_log": 0}


async def run(
    *args: str, audit_ok: bool = True, egress_ok: bool = True, locked: bool = False
) -> tuple[int, list[bool], str]:
    recorder = Recorder()
    lines: list[str] = []

    async def audit() -> ChainReport:
        return ChainReport(9, None if audit_ok else 4, from_checkpoint=False)

    async def egress() -> EgressReport:
        if locked:
            raise CryptoError
        return EgressReport(9, 0, None if egress_ok else 7)

    context = RetentionContext(recorder, audit, egress, lines.append)
    arguments = build_parser().parse_args(["retention", "run", *args])
    code = await run_retention_command(arguments, context)
    return code, recorder.calls, " ".join(lines)


async def test_old_rows_are_deleted_and_counted() -> None:
    code, calls, out = await run()
    assert (code, calls) == (0, [False])
    assert out == "pfctl retention run: deleted 3 of egress_audit, 0 of audit_log"


async def test_a_dry_run_says_so() -> None:
    code, calls, out = await run("--dry-run")
    assert (code, calls) == (0, [True])
    assert "dry-run: would delete 3 of egress_audit" in out


@pytest.mark.parametrize(("broken", "row"), [("audit_log", "row 4"), ("egress_audit", "row 7")])
async def test_a_broken_chain_is_kept_as_evidence(broken: str, row: str) -> None:
    code, calls, out = await run(audit_ok=broken != "audit_log", egress_ok=broken != "egress_audit")
    assert (code, calls) == (1, [])
    assert broken in out
    assert row in out


async def test_nothing_is_deleted_when_the_chain_cannot_be_read() -> None:
    code, calls, _ = await run(locked=True)
    assert (code, calls) == (1, [])


@pytest.mark.parametrize(
    ("months", "expected"),
    [(0, (2026, 3)), (2, (2026, 1)), (3, (2025, 12)), (24, (2024, 3))],
)
def test_months_before(months: int, expected: tuple[int, int]) -> None:
    assert months_before(NOW, months) == datetime(*expected, 1, tzinfo=UTC)


async def test_the_worker_cleans_up_regularly() -> None:
    seen: list[datetime] = []

    class Cleaner:
        async def clean(self, now: datetime) -> Mapping[str, int]:
            seen.append(now)
            return {"message_chunks": 1}

    assert JOB_CLEANUP in PERIODIC
    handler = cleanup_handlers(Cleaner())[JOB_CLEANUP]
    await handler(context(FrozenClock(NOW)))
    assert seen == [NOW]


def context(clock: FrozenClock) -> JobContext:
    return JobContext(
        job_id=uuid.uuid4(),
        payload={},
        files=MemoryFileStore(),
        queue=MemoryJobQueue(),
        keys=KeyService(MemoryKeyStore()),
        clock=clock,
        new_id=uuid.uuid4,
    )
