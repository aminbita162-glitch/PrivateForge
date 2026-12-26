"""pfctl admin commands and audit verify (Phase 6 D2, D3).

- admin bootstrap: creates the owner offline; the one-time password is written once, only
  to an interactive terminal. No KEK is needed.
- admin totp-reset: needs the KEK (host access), see RB-06.
- admin unlock-account: clears the lockout of one account.
- audit verify: checks the audit_log hash chain and the egress_audit attestations (C7.1);
  the second one needs the KEK as soon as egress_audit has rows. With --heads both are compared
  with the external digest (ADR-023).
- audit head: the line that scripts/worm_digest.sh appends to that digest.

Email addresses are never logged and never written to the audit log (user ids are).
"""

from __future__ import annotations

import argparse
import re
import secrets
import string
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Protocol

import structlog

from app.core.clock import Clock
from app.core.config import Settings
from app.core.crypto.aead import CryptoError
from app.db.retention import AUDIT_AGE, EGRESS_AGE
from app.db.uuid7 import new_id
from app.services import heads
from app.services.audit import CHAIN_AUDIT_LOG, Action, AuditEvent, ChainReport
from app.services.auth.passwords import Hasher
from app.services.auth.service import reset_totp
from app.services.auth.store import AuthStore, UserRecord
from app.services.auth.tokens import Fingerprinter
from app.services.privacy.attestation import CHAIN_EGRESS, EgressReport

ADMIN_COMMANDS: Final = frozenset({"admin", "audit"})
#: 24 letters and digits: about 142 bits.
_ONE_TIME_LENGTH: Final = 24
_ALPHABET: Final = string.ascii_letters + string.digits
_EMAIL: Final = re.compile(
    r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]{1,63}(?:\.[A-Za-z0-9-]{1,63}){1,8}"
)

_AGES: Final = {CHAIN_AUDIT_LOG: AUDIT_AGE, CHAIN_EGRESS: EGRESS_AGE}
_STDIN: Final = Path("-")

log = structlog.get_logger("app.cli.admin")


class AdminError(Exception):
    """The command cannot proceed; the message is safe to print."""


class Verifier(Protocol):
    async def verify(self) -> ChainReport: ...


def _is_terminal() -> bool:
    return sys.stdout.isatty()


def _write_line(message: str) -> None:
    sys.stdout.write(message + "\n")


def _stdin() -> str:
    return sys.stdin.read(heads.MAX_BYTES)


@dataclass
class AdminContext:
    """What an admin command needs; tests inject stores, output and the terminal check."""

    settings: Settings
    store: AuthStore
    audit: Verifier
    egress: Callable[[], Awaitable[EgressReport]]
    heads: heads.HeadSource
    clock: Clock
    #: Raises unless the configured KEK opens the key registry.
    prove_kek: Callable[[], Awaitable[None]]
    out: Callable[[str], None] = _write_line
    is_terminal: Callable[[], bool] = _is_terminal
    read: Callable[[], str] = _stdin


def add_admin_commands(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register `admin` and `audit` on the pfctl parser."""
    admin = subparsers.add_parser("admin", help="offline account administration")
    actions = admin.add_subparsers(dest="admin_command", required=True)
    for name, text in (
        ("bootstrap", "create the owner and print a one-time password"),
        ("totp-reset", "disable TOTP of an account (RB-06)"),
        ("unlock-account", "clear the lockout of an account"),
    ):
        parser = actions.add_parser(name, help=text)
        parser.add_argument("--email", required=True)
        if name == "totp-reset":
            parser.add_argument("--dry-run", action="store_true")
    audit = subparsers.add_parser("audit", help="audit log")
    steps = audit.add_subparsers(dest="audit_command", required=True)
    verify = steps.add_parser("verify", help="verify the audit_log and egress_audit chains")
    verify.add_argument(
        "--heads", type=Path, help="external digest to compare with (- reads it from stdin)"
    )
    steps.add_parser("head", help="newest hash of both chains, for the external digest")


async def cmd_bootstrap(ctx: AdminContext, email: str) -> int:
    if not _EMAIL.fullmatch(email):
        msg = "not a valid email address"
        raise AdminError(msg)
    if not ctx.is_terminal():
        msg = "the one-time password is shown only on an interactive terminal; nothing done"
        raise AdminError(msg)
    one_time = "".join(secrets.choice(_ALPHABET) for _ in range(_ONE_TIME_LENGTH))
    user = UserRecord(
        id=new_id(),
        email=email,
        password_hash=await Hasher(test_params=ctx.settings.kdf_test_params).hash(one_time),
        must_change_password=True,
        totp_secret_enc=None,
        totp_enabled=False,
        totp_last_step=0,
        role="owner",
        is_active=True,
    )
    async with ctx.store.begin() as tx:
        if await tx.owner_exists():
            msg = "an owner already exists; nothing done"
            raise AdminError(msg)
        await tx.insert_user(user)
        tx.audit(AuditEvent(Action.ADMIN_BOOTSTRAP, target=str(user.id)))
    ctx.out("pfctl admin bootstrap: owner created. One-time password (shown once):")
    ctx.out(one_time)
    return 0


async def cmd_totp_reset(ctx: AdminContext, email: str, *, dry_run: bool) -> int:
    await ctx.prove_kek()
    now = ctx.clock.now()
    async with ctx.store.begin() as tx:
        user = await tx.user_by_email(email)
        if user is None:
            msg = "no such account"
            raise AdminError(msg)
        sessions = len(await tx.sessions_of(user.id))
        if not dry_run:
            await reset_totp(tx, user.id)
            await tx.void_preauth(user.id, now)
            tx.audit(AuditEvent(Action.ADMIN_TOTP_RESET, target=str(user.id)))
            for session_id in await tx.revoke_sessions(user.id, now):
                tx.audit(AuditEvent(Action.SESSION_REVOKED, target=str(session_id)))
    verb = "dry-run: would disable" if dry_run else "disabled"
    ctx.out(f"pfctl admin totp-reset: {verb} TOTP and revoke {sessions} sessions")
    return 0


async def cmd_unlock_account(ctx: AdminContext, email: str) -> int:
    try:
        fingerprints = Fingerprinter(ctx.settings.pepper_file.read_bytes())
    except (OSError, ValueError):
        msg = "the pepper file is missing or too short"
        raise AdminError(msg) from None
    async with ctx.store.begin() as tx:
        user = await tx.user_by_email(email)
        if user is None:
            msg = "no such account"
            raise AdminError(msg)
        await tx.clear_throttle([fingerprints.account_key(user.email)])
        tx.audit(AuditEvent(Action.ADMIN_UNLOCK_ACCOUNT, target=str(user.id)))
    ctx.out("pfctl admin unlock-account: lockout cleared")
    return 0


async def cmd_audit_head(ctx: AdminContext) -> int:
    ctx.out((await ctx.heads.heads()).model_dump_json())
    return 0


async def _compare_heads(ctx: AdminContext, path: Path) -> bool:
    try:
        text = ctx.read() if path == _STDIN else path.read_text(encoding="utf-8")
        lines = heads.parse(text)
    except (OSError, UnicodeDecodeError):
        msg = "the file with the heads cannot be read"
        raise AdminError(msg) from None
    except heads.HeadsError as exc:
        raise AdminError(str(exc)) from None
    problem = await heads.compare(ctx.heads, lines, ctx.clock.now(), _AGES)
    log.info("audit.heads_compared", ok=problem is None, lines=len(lines))
    if problem is not None:
        ctx.out(f"pfctl audit verify: external digest FAILED: {problem} (RB-12)")
        return False
    ctx.out(f"pfctl audit verify: external digest OK, {len(lines)} lines")
    return True


async def cmd_audit_verify(ctx: AdminContext, digest: Path | None = None) -> int:
    report = await ctx.audit.verify()
    start = "checkpoint" if report.from_checkpoint else "first row"
    log.info("audit.verified", ok=report.ok, checked=report.checked, broken_id=report.broken_id)
    if not report.ok:
        ctx.out(f"pfctl audit verify: FAILED at row {report.broken_id} ({report.checked} rows OK)")
        return 1
    ctx.out(f"pfctl audit verify: OK, {report.checked} rows from the {start}")
    if digest is not None and not await _compare_heads(ctx, digest):
        return 1
    egress = await ctx.egress()
    log.info("audit.egress_verified", ok=egress.ok, checked=egress.checked)
    if not egress.ok:
        ctx.out(
            f"pfctl audit verify: egress_audit FAILED at row {egress.broken_id}"
            f" ({egress.checked} rows OK)"
        )
        return 1
    ctx.out(
        f"pfctl audit verify: egress_audit OK, {egress.checked} rows,"
        f" {egress.detached} of purged conversations"
    )
    return 0


async def run_admin_command(args: argparse.Namespace, ctx: AdminContext) -> int:
    """Dispatch; expected errors => exit 1 with a safe line."""
    name = args.audit_command if args.command == "audit" else args.admin_command
    try:
        if args.command == "audit":
            if name == "head":
                return await cmd_audit_head(ctx)
            return await cmd_audit_verify(ctx, args.heads)
        if name == "bootstrap":
            return await cmd_bootstrap(ctx, args.email)
        if name == "totp-reset":
            return await cmd_totp_reset(ctx, args.email, dry_run=args.dry_run)
        return await cmd_unlock_account(ctx, args.email)
    except AdminError as exc:
        ctx.out(f"pfctl {args.command} {name}: FAILED: {exc}")
    except CryptoError as exc:
        ctx.out(f"pfctl {args.command} {name}: FAILED: {type(exc).__name__}")
    return 1
