"""Wiring of the Phase 16 commands: a process of its own with the keys unlocked."""

from __future__ import annotations

import argparse
import sys
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import TextIO

from sqlalchemy.ext.asyncio import AsyncEngine

from app.cli.admin import AdminError
from app.cli.export import ExportContext, run_export_command
from app.cli.keys import CommandError, KeyContext, current_kek
from app.cli.operations import OperationContext, run_operation_command
from app.cli.restore import run_restore_command
from app.core.clock import Clock, SystemClock
from app.core.config import Settings
from app.core.crypto.aead import CryptoError
from app.core.crypto.registry import KeyService
from app.core.logging import configure_logging
from app.db.auditlog import SqlAuditLog
from app.db.authstore import SqlAuthStore
from app.db.chatstore import SqlChatStore
from app.db.engine import create_db_engine
from app.db.exportstore import export_parts
from app.db.filestore import SqlDocumentStore, SqlFileStore, SqlJobQueue
from app.db.keystore import SqlKeyStore
from app.db.operationstore import SqlOperationStore
from app.db.ragstore import SqlRagStore
from app.db.samplestore import SqlSampleStore
from app.db.settingsstore import SqlSettingsStore
from app.db.uuid7 import new_id
from app.services.audit import Action, AuditEvent
from app.services.auth.service import reset_totp
from app.services.export.age import Age
from app.services.export.importer import Importer
from app.services.export.service import Exporter
from app.services.files.detect import detect_mime
from app.services.files.jobs import JobSender
from app.services.files.service import FileParts, FileService
from app.services.files.vault import Vault
from app.services.operations.model import Kind, NoParams
from app.services.operations.service import DualControl
from app.services.operations.work import ContentPurger
from app.services.restorecheck import RestoreCheck
from app.services.usersettings import UserSettingsService


@dataclass(frozen=True)
class Host:
    """What the commands of the host share."""

    settings: Settings
    engine: AsyncEngine
    clock: Clock
    keys: KeyService

    @property
    def store(self) -> SqlOperationStore:
        return SqlOperationStore(self.engine, self.clock)

    @property
    def jobs(self) -> JobSender:
        return JobSender(SqlJobQueue(self.engine), self.keys, self.clock, new_id)

    @property
    def control(self) -> DualControl:
        return dual_control(self.engine, self.clock, self.keys)


def dual_control(engine: AsyncEngine, clock: Clock, keys: KeyService) -> DualControl:
    return DualControl(
        store=SqlOperationStore(engine, clock),
        settings=UserSettingsService(SqlSettingsStore(engine, clock), keys),
        audit=SqlAuditLog(engine, clock),
        clock=clock,
        new_id=new_id,
    )


async def claim_kek_rotation(
    engine: AsyncEngine, keys: KeyService, operation_id: uuid.UUID
) -> None:
    """KEK rotation is class C2: `pfctl keys rotate-kek` spends an authorization first."""
    control = dual_control(engine, SystemClock(), keys)
    await control.claim(operation_id, Kind.KEK_ROTATION, NoParams(), host=True)


@asynccontextmanager
async def unlocked_host(settings: Settings) -> AsyncIterator[Host]:
    """Raises AdminError or CryptoError when the configured KEK does not open the registry."""
    clock = SystemClock()
    configure_logging(stream=sys.stderr, clock=clock)
    engine = create_db_engine(settings)
    keys = KeyService(SqlKeyStore(engine))
    try:
        try:
            context = KeyContext(settings=settings, store=keys.store, engine=engine)
            await keys.unlock(await current_kek(context, keys))
        except CommandError as exc:
            raise AdminError(str(exc)) from None
        yield Host(settings, engine, clock, keys)
        await keys.flush_counts(force=True)
    finally:
        keys.lock()
        await engine.dispose()


async def _operations(args: argparse.Namespace, host: Host) -> int:
    store = host.store

    async def purge(user_id: uuid.UUID) -> str:
        ids = await ContentPurger(store, host.jobs, host.keys).purge(user_id, None)
        return f"{len(ids)} conversations and all other content removed; restart the backend"

    async def disable_totp(user_id: uuid.UUID) -> str:
        now = host.clock.now()
        async with SqlAuthStore(host.engine, host.clock).begin() as tx:
            await reset_totp(tx, user_id)
            await tx.void_preauth(user_id, now)
            tx.audit(AuditEvent(Action.TOTP_DISABLED, target=str(user_id)))
            for session_id in await tx.revoke_sessions(user_id, now):
                tx.audit(AuditEvent(Action.SESSION_REVOKED, target=str(session_id)))
        return "TOTP disabled and every session revoked; enroll again at once"

    work = {Kind.GLOBAL_PURGE: purge, Kind.TOTP_DISABLE: disable_totp}
    ctx = OperationContext(control=host.control, owner=await store.owner(), work=work)
    return await run_operation_command(args, ctx)


async def _export(args: argparse.Namespace, host: Host) -> int:
    parts = export_parts(host.engine, host.clock, host.keys, host.settings.files_dir)
    files = FileService(
        FileParts(
            store=SqlFileStore(host.engine),
            queue=SqlJobQueue(host.engine),
            keys=host.keys,
            vault=parts.vault,
            clock=host.clock,
            new_id=new_id,
            detector=detect_mime,
        )
    )
    documents = SqlDocumentStore(host.engine)
    ctx = ExportContext(
        control=host.control,
        owner=await host.store.owner(),
        exporter=Exporter(parts, Age()),
        importer=Importer(parts, files, documents, host.jobs, Age()),
        target=sys.stdout.buffer,
        source=sys.stdin.buffer,
    )
    return await run_export_command(args, ctx)


async def _restore_check(args: argparse.Namespace, host: Host) -> int:
    check = RestoreCheck(
        samples=SqlSampleStore(host.engine),
        chat=SqlChatStore(host.engine, host.engine),
        index=SqlRagStore(host.engine),
        keys=host.keys,
        vault=Vault(host.settings.files_dir, host.keys),
    )
    return await run_restore_command(args, check)


async def cmd_operations(args: argparse.Namespace, settings: Settings) -> int:
    return await _unlocked(args, settings, _operations, sys.stdout)


async def cmd_export(args: argparse.Namespace, settings: Settings) -> int:
    """stdout belongs to the archive."""
    return await _unlocked(args, settings, _export, sys.stderr)


async def cmd_restore_check(args: argparse.Namespace, settings: Settings) -> int:
    return await _unlocked(args, settings, _restore_check, sys.stdout)


type Command = Callable[[argparse.Namespace, Host], Awaitable[int]]


async def _unlocked(
    args: argparse.Namespace, settings: Settings, command: Command, out: TextIO
) -> int:
    try:
        async with unlocked_host(settings) as host:
            return await command(args, host)
    except AdminError as exc:
        reason = str(exc)
    except CryptoError as exc:
        reason = type(exc).__name__
    out.write(f"pfctl {args.command}: FAILED: {reason}\n")
    return 1
