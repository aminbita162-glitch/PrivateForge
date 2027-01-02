"""pfctl entry point: migrate, db-check (Phase 4), key commands (Phase 5), admin/audit (Phase 6),
models/budget (Phase 7), redact-eval (Phase 9), purge-conversation (Phase 12),
retention and alerts (Phase 15), operations, export and import (Phase 16).

argparse only (Typer is not allowed, D3). Migrations run as pf_owner guarded
by a session-level advisory lock so only one pfctl migrate can run at a time.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import uuid
from collections.abc import Awaitable, Callable
from functools import partial
from pathlib import Path
from typing import Final

from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.cli.admin import (
    ADMIN_COMMANDS,
    AdminContext,
    AdminError,
    add_admin_commands,
    run_admin_command,
)
from app.cli.alerts import ALERT_COMMANDS, AlertContext, add_alert_commands, run_alert_command
from app.cli.export import EXPORT_COMMANDS, add_export_commands
from app.cli.keys import (
    KEY_COMMANDS,
    CommandError,
    KeyContext,
    add_key_commands,
    current_kek,
    run_key_command,
)
from app.cli.operations import OPERATION_COMMANDS, add_operation_commands
from app.cli.ops import OPS_COMMANDS, OpsContext, add_ops_commands, run_ops_command
from app.cli.privacy import PRIVACY_COMMANDS, add_privacy_commands, run_privacy_command
from app.cli.purge import PURGE_COMMANDS, PurgeContext, add_purge_commands, run_purge_command
from app.cli.recovery import claim_kek_rotation, cmd_export, cmd_operations, cmd_restore_check
from app.cli.recovery_points import add_recovery_commands, cmd_recovery_points
from app.cli.restore import RESTORE_COMMANDS, add_restore_commands
from app.cli.retention import (
    RETENTION_COMMANDS,
    RetentionContext,
    add_retention_commands,
    run_retention_command,
)
from app.core.clock import SystemClock
from app.core.config import Settings
from app.core.crypto.keys import KeysLockedError
from app.core.crypto.registry import KeyService
from app.core.logging import configure_logging
from app.db import advisory
from app.db.alertfacts import SqlAlertFacts
from app.db.auditheads import SqlHeads
from app.db.auditlog import SqlAuditLog
from app.db.authstore import SqlAuthStore
from app.db.budgetstore import SqlBudgetStore
from app.db.chatstore import SqlChatStore
from app.db.drift import schema_drift
from app.db.egressaudit import SqlEgressAudit
from app.db.engine import MIGRATION_USER, create_db_engine
from app.db.filestore import SqlJobQueue
from app.db.keystore import SqlKeyStore
from app.db.models import AUDIT_INSERT_ONLY, metadata
from app.db.profilestore import SqlProfileStore
from app.db.retention import SqlRetention
from app.db.uuid7 import new_id
from app.services.files.jobs import JobSender
from app.services.files.purge import ConversationPurger
from app.services.observability.facts import fetch_metrics
from app.services.privacy.attestation import EgressReport
from app.services.providers.local import LocalProvider
from app.services.usage.budget import BudgetService

#: Exit code when the migration lock is held by another process.
LOCK_HELD: Final = 1
#: Backend directory (holds alembic.ini).
BACKEND_DIR: Final = Path(__file__).resolve().parents[2]
#: Extensions the schema requires (C2: created by the init script).
REQUIRED_EXTENSIONS: Final = ("citext", "vector")
#: Roles the schema requires (C2).
REQUIRED_ROLES: Final = ("pf_owner", "pf_app")
#: Privileges pf_app must have on application tables (C2).
APP_TABLE_PRIVILEGES: Final = ("SELECT", "INSERT", "UPDATE", "DELETE")
#: Privileges pf_app must have on the audit tables (C2).
AUDIT_TABLE_PRIVILEGES: Final = ("SELECT", "INSERT")


def build_parser() -> argparse.ArgumentParser:
    """The pfctl argument parser."""
    parser = argparse.ArgumentParser(prog="pfctl", description="PrivateForge control CLI")
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("migrate", help="run alembic upgrade head as pf_owner")
    subparsers.add_parser("db-check", help="verify extensions, roles, grants and schema")
    add_key_commands(subparsers)
    add_admin_commands(subparsers)
    add_ops_commands(subparsers)
    add_privacy_commands(subparsers)
    add_purge_commands(subparsers)
    add_retention_commands(subparsers)
    add_alert_commands(subparsers)
    add_operation_commands(subparsers)
    add_export_commands(subparsers)
    add_restore_commands(subparsers)
    add_recovery_commands(subparsers)
    return parser


def alembic_config() -> Config:
    """Alembic configuration for this checkout (URL comes from PF_* settings)."""
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    return config


def _out(message: str) -> None:
    sys.stdout.write(message + "\n")


async def _with_lock(engine: AsyncEngine, key: str, run: Callable[[], Awaitable[None]]) -> int:
    """Run `run` while holding the session advisory lock `key` on one connection."""
    lock_conn: AsyncConnection = await engine.connect()
    try:
        if not await advisory.try_session_lock(lock_conn, key):
            _out(f"pfctl: another process holds the {key} lock; nothing done")
            return LOCK_HELD
        try:
            await run()
        finally:
            await advisory.session_unlock(lock_conn, key)
    finally:
        await lock_conn.close()
        await engine.dispose()
    return 0


async def cmd_migrate(settings: Settings) -> int:
    """pfctl migrate: alembic upgrade head as pf_owner, one at a time.

    alembic runs in a worker thread: its env.py drives its own event loop with
    asyncio.run, which cannot nest inside this coroutine's loop.
    """

    async def run() -> None:
        await asyncio.to_thread(command.upgrade, alembic_config(), "head")

    rc = await _with_lock(
        create_db_engine(settings, user=MIGRATION_USER), advisory.MIGRATION_LOCK, run
    )
    if rc == 0:
        _out("pfctl: migrations applied (head)")
    return rc


async def _acl_privileges(conn: AsyncConnection, table: str, role_oid: int) -> set[str]:
    """Privileges `role_oid` holds on `public.table` (plain ACL inspection)."""
    result = await conn.execute(
        text(
            "SELECT acl.privilege_type FROM pg_class c, aclexplode(c.relacl) AS acl"
            " WHERE c.oid = to_regclass(:table) AND acl.grantee = :role_oid"
        ),
        {"table": f"public.{table}", "role_oid": role_oid},
    )
    return {str(row[0]) for row in result}


async def collect_problems(engine: AsyncEngine) -> list[str]:
    """db-check logic: every rule violation as one line (empty = healthy)."""
    problems: list[str] = []
    expected_tables = set(metadata.tables)
    async with engine.connect() as conn:
        extensions = {
            str(row[0]) for row in await conn.execute(text("SELECT extname FROM pg_extension"))
        }
        for extension in REQUIRED_EXTENSIONS:
            if extension not in extensions:
                problems.append(f"missing extension: {extension}")
        roles = {str(row[0]) for row in await conn.execute(text("SELECT rolname FROM pg_roles"))}
        for role in REQUIRED_ROLES:
            if role not in roles:
                problems.append(f"missing role: {role}")
        live_tables = {
            str(row[0])
            for row in await conn.execute(
                text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
            )
        }
        for table in sorted(expected_tables - live_tables):
            problems.append(f"missing table: {table}")
        role_oid = (
            await conn.execute(text("SELECT oid FROM pg_roles WHERE rolname = 'pf_app'"))
        ).scalar_one()
        for table in sorted(expected_tables & live_tables):
            granted = await _acl_privileges(conn, table, int(role_oid))
            wanted = set(
                AUDIT_TABLE_PRIVILEGES if table in AUDIT_INSERT_ONLY else APP_TABLE_PRIVILEGES
            )
            missing = wanted - granted
            if missing:
                problems.append(f"pf_app missing {sorted(missing)} on {table}")
    for diff in await schema_drift(engine):
        problems.append(f"schema drift: {diff}")
    return problems


async def cmd_db_check(settings: Settings) -> int:
    """pfctl db-check: extensions, roles, grants and schema match the models."""
    engine = create_db_engine(settings, user=MIGRATION_USER)
    problems = await collect_problems(engine)
    await engine.dispose()
    for problem in problems:
        _out(f"pfctl db-check: {problem}")
    if problems:
        return 1
    _out("pfctl db-check: extensions, roles, grants and schema OK")
    return 0


async def cmd_keys(args: argparse.Namespace, settings: Settings) -> int:
    """Phase 5 key commands as pf_app; unlock needs no database."""
    configure_logging(stream=sys.stderr, clock=SystemClock())
    if args.command == "unlock":
        return await run_key_command(args, KeyContext(settings=settings, store=None, engine=None))
    engine = create_db_engine(settings)
    try:
        ctx = KeyContext(
            settings=settings,
            store=SqlKeyStore(engine),
            engine=engine,
            audit=SqlAuditLog(engine, SystemClock()),
            claim=partial(claim_kek_rotation, engine),
        )
        return await run_key_command(args, ctx)
    finally:
        await engine.dispose()


async def _prove_kek(settings: Settings, engine: AsyncEngine) -> None:
    """Raise unless the configured KEK opens the key registry."""
    keys = KeyService(SqlKeyStore(engine))
    context = KeyContext(settings=settings, store=keys.store, engine=engine)
    try:
        await keys.unlock(await current_kek(context, keys))
    except CommandError as exc:
        raise AdminError(str(exc)) from None
    finally:
        keys.lock()


async def _verify_egress(settings: Settings, engine: AsyncEngine) -> EgressReport:
    """The attestation chain; the KEK is asked for only when there are rows to check."""
    keys = KeyService(SqlKeyStore(engine))
    reader = SqlEgressAudit(engine, SystemClock(), keys)
    try:
        return await reader.verify()
    except KeysLockedError:
        context = KeyContext(settings=settings, store=keys.store, engine=engine)
        try:
            await keys.unlock(await current_kek(context, keys))
        except CommandError as exc:
            raise AdminError(str(exc)) from None
        return await reader.verify()
    finally:
        keys.lock()


async def cmd_ops(args: argparse.Namespace, settings: Settings) -> int:
    """Phase 7 models and budget commands as pf_app."""
    clock = SystemClock()
    configure_logging(stream=sys.stderr, clock=clock)
    engine = create_db_engine(settings)
    local = LocalProvider(settings.ollama_url)
    try:
        ctx = OpsContext(
            profiles=SqlProfileStore(engine, clock),
            budget=BudgetService(SqlBudgetStore(engine, clock), clock, settings.monthly_budget_usd),
            prove_kek=partial(_prove_kek, settings, engine),
            local=local,
        )
        return await run_ops_command(args, ctx)
    finally:
        await local.aclose()
        await engine.dispose()


async def cmd_admin(args: argparse.Namespace, settings: Settings) -> int:
    """Phase 6 admin and audit commands as pf_app."""
    clock = SystemClock()
    configure_logging(stream=sys.stderr, clock=clock)
    engine = create_db_engine(settings)
    try:
        ctx = AdminContext(
            settings=settings,
            store=SqlAuthStore(engine, clock),
            audit=SqlAuditLog(engine, clock),
            egress=partial(_verify_egress, settings, engine),
            heads=SqlHeads(engine, clock),
            clock=clock,
            prove_kek=partial(_prove_kek, settings, engine),
        )
        return await run_admin_command(args, ctx)
    finally:
        await engine.dispose()


async def cmd_purge(args: argparse.Namespace, settings: Settings) -> int:
    """Phase 12 purge of one conversation as pf_app."""
    clock = SystemClock()
    configure_logging(stream=sys.stderr, clock=clock)
    engine = create_db_engine(settings)
    chat = SqlChatStore(engine, engine)

    async def exists(conversation_id: uuid.UUID) -> bool:
        query = text("SELECT 1 FROM conversations WHERE id = :id")
        async with engine.connect() as conn:
            return (await conn.execute(query, {"id": conversation_id})).first() is not None

    async def purge(conversation_id: uuid.UUID) -> None:
        keys = KeyService(SqlKeyStore(engine))
        context = KeyContext(settings=settings, store=keys.store, engine=engine)
        try:
            await keys.unlock(await current_kek(context, keys))
            jobs = JobSender(SqlJobQueue(engine), keys, clock, new_id)
            purger = ConversationPurger(chat, jobs, keys, SqlAuditLog(engine, clock))
            await purger.purge(conversation_id)
        except CommandError as exc:
            raise AdminError(str(exc)) from None
        finally:
            keys.lock()

    try:
        return await run_purge_command(args, PurgeContext(exists=exists, purge=purge))
    finally:
        await engine.dispose()


async def cmd_retention(args: argparse.Namespace, settings: Settings) -> int:
    """Phase 15 retention: reads as pf_app, deletes as pf_owner."""
    clock = SystemClock()
    configure_logging(stream=sys.stderr, clock=clock)
    engine = create_db_engine(settings)
    owner = create_db_engine(settings, user=MIGRATION_USER)
    try:
        ctx = RetentionContext(
            retention=SqlRetention(owner, clock),
            audit=SqlAuditLog(engine, clock).verify,
            egress=partial(_verify_egress, settings, engine),
        )
        return await run_retention_command(args, ctx)
    finally:
        await owner.dispose()
        await engine.dispose()


async def cmd_alerts(_args: argparse.Namespace, settings: Settings) -> int:
    """Phase 15 alert rules as pf_app; stdout carries the result only."""
    clock = SystemClock()
    configure_logging(stream=sys.stderr, clock=clock)
    engine = create_db_engine(settings)
    try:
        budget = BudgetService(SqlBudgetStore(engine, clock), clock, settings.monthly_budget_usd)
        source = SqlAlertFacts(engine)
        return await run_alert_command(AlertContext(clock, source, budget.status, fetch_metrics))
    finally:
        await engine.dispose()


async def _dispatch(args: argparse.Namespace) -> int:
    settings = Settings()
    if args.command == "migrate":
        return await cmd_migrate(settings)
    if args.command == "db-check":
        return await cmd_db_check(settings)
    groups = (
        (KEY_COMMANDS, cmd_keys),
        (ADMIN_COMMANDS, cmd_admin),
        (OPS_COMMANDS, cmd_ops),
        (PURGE_COMMANDS, cmd_purge),
        (RETENTION_COMMANDS, cmd_retention),
        (ALERT_COMMANDS, cmd_alerts),
        (OPERATION_COMMANDS, cmd_operations),
        (EXPORT_COMMANDS, cmd_export),
        (RESTORE_COMMANDS, cmd_restore_check),
        (("recovery",), cmd_recovery_points),
    )
    for commands, run in groups:
        if args.command in commands:
            return await run(args, settings)
    msg = f"unknown command: {args.command}"
    raise ValueError(msg)


def main(argv: list[str] | None = None) -> int:
    """pfctl entry point; returns the process exit code."""
    args = build_parser().parse_args(argv)
    if args.command in PRIVACY_COMMANDS:
        return run_privacy_command(args)
    return asyncio.run(_dispatch(args))


if __name__ == "__main__":
    sys.exit(main())
