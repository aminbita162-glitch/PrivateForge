"""pfctl key commands (Phase 5 D2): unlock, init-keys, rekey, keys rotate-kek / rotate-dek.

All destructive or rotating commands support --dry-run (ADD-14). A completed change is
written to the audit log (Phase 6 D2). Logs and audit rows carry metadata only (counts,
ids, dry_run) - never key material, passphrases, file names or row content.

KEK source: unattended mode reads the raw 32-byte kek_keyfile (PF_KEK_KEYFILE);
attended mode prompts for the passphrase (getpass, TTY, no echo) and uses the
salt and Argon2 parameters from PF_KEK_META_FILE (C3).
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import structlog
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import Settings
from app.core.crypto.aead import KEY_BYTES, CryptoError
from app.core.crypto.compare import secure_compare
from app.core.crypto.keys import (
    KEK_ARGON2,
    TEST_ARGON2,
    KekMetaEntry,
    derive_kek,
    kek_from_keyfile,
    new_meta_entry,
    read_kek_meta,
    read_keyfile,
    write_kek_meta,
    zeroize,
)
from app.core.crypto.registry import (
    KIND_DEK_GLOBAL,
    KIND_K_AUDIT,
    KekRotationPlan,
    KeyService,
    KeyStore,
)
from app.core.crypto.unlock import kek_for_passphrase, send_passphrase
from app.core.errors import ApiError
from app.db.encrypted import PassReport, RekeyRequest, reencrypt, rekey
from app.services.audit import Action, AuditEvent, AuditSink

#: Top-level pfctl commands implemented here.
KEY_COMMANDS: Final = frozenset({"unlock", "init-keys", "rekey", "keys"})

Prompt = Callable[[str], str]
Out = Callable[[str], None]

log = structlog.get_logger("app.cli.keys")


def write_line(message: str) -> None:
    sys.stdout.write(message + "\n")


class CommandError(Exception):
    """A key command cannot proceed; the message is safe to print."""


def add_key_commands(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register the Phase 5 commands on the pfctl parser."""
    subparsers.add_parser("unlock", help="send the passphrase to the backend unlock socket")
    init = subparsers.add_parser(
        "init-keys", help="first-time key setup (KEK_CHECK, DEK_global, K_audit)"
    )
    init.add_argument("--dry-run", action="store_true")
    rekey_parser = subparsers.add_parser("rekey", help="re-encrypt a column after its AAD changed")
    rekey_parser.add_argument("--table", required=True)
    rekey_parser.add_argument("--column", required=True)
    rekey_parser.add_argument("--from-table")
    rekey_parser.add_argument("--from-column")
    rekey_parser.add_argument("--dry-run", action="store_true")
    keys = subparsers.add_parser("keys", help="key rotation")
    rotation = keys.add_subparsers(dest="keys_command", required=True)
    kek = rotation.add_parser("rotate-kek", help="re-wrap every DEK under a new KEK")
    kek.add_argument("--new-keyfile", help="unattended mode: file with the new raw 32-byte KEK")
    kek.add_argument("--operation", type=uuid.UUID, help="authorized kek_rotation (RB-05, RB-10)")
    kek.add_argument("--dry-run", action="store_true")
    rotation.add_parser("check", help="does the configured KEK open the key registry?")
    dek = rotation.add_parser("rotate-dek", help="new DEK generation and re-encryption")
    target = dek.add_mutually_exclusive_group(required=True)
    target.add_argument("--global", dest="global_dek", action="store_true")
    target.add_argument("--audit", action="store_true")
    target.add_argument("--conversation", type=uuid.UUID)
    dek.add_argument("--dry-run", action="store_true")


@dataclass
class KeyContext:
    """What a key command needs; tests inject a memory store and prompts."""

    settings: Settings
    store: KeyStore | None
    engine: AsyncEngine | None
    prompt: Prompt = getpass.getpass
    out: Out = write_line
    audit: AuditSink | None = None
    #: Spends an authorization of dual control (ADR-017) or raises ApiError.
    claim: Callable[[KeyService, uuid.UUID], Awaitable[None]] | None = None

    async def record(self, action: Action, target: str) -> None:
        """Audit a completed key change (actor NULL = host operator)."""
        if self.audit is not None:
            await self.audit.append(AuditEvent(action, target=target))


def _prompt_secret(ctx: KeyContext, label: str, *, confirm: bool) -> bytearray:
    first = bytearray(ctx.prompt(f"{label}: ").encode("utf-8"))
    if not confirm:
        return first
    second = bytearray(ctx.prompt(f"{label} (again): ").encode("utf-8"))
    try:
        if not first or not secure_compare(first, second):
            zeroize(first)
            msg = "passphrases are empty or differ"
            raise CommandError(msg)
    finally:
        zeroize(second)
    return first


async def current_kek(ctx: KeyContext, keys: KeyService) -> bytearray:
    """The active KEK from the configured source."""
    settings = ctx.settings
    if settings.unlock_mode == "unattended":
        if settings.kek_keyfile is None:
            msg = "PF_KEK_KEYFILE is not set"
            raise CommandError(msg)
        return kek_from_keyfile(read_keyfile(settings.kek_keyfile))
    if settings.kek_meta_file is None:
        msg = "PF_KEK_META_FILE is not set"
        raise CommandError(msg)
    passphrase = _prompt_secret(ctx, "Passphrase", confirm=False)
    return await kek_for_passphrase(
        keys,
        passphrase,
        meta_file=settings.kek_meta_file,
        keyfile=settings.kek_keyfile,
        allow_test_params=settings.kdf_test_params,
    )


def _store(ctx: KeyContext) -> KeyStore:
    if ctx.store is None:
        msg = "database unavailable"
        raise CommandError(msg)
    return ctx.store


async def _unlocked_service(ctx: KeyContext) -> KeyService:
    keys = KeyService(_store(ctx))
    await keys.unlock(await current_kek(ctx, keys))
    return keys


def _argon2(settings: Settings) -> KekMetaEntry:
    params = TEST_ARGON2 if settings.kdf_test_params else KEK_ARGON2
    return new_meta_entry(1, params, keyfile=settings.kek_keyfile is not None)


async def cmd_unlock(ctx: KeyContext) -> int:
    """pfctl unlock: prompt (getpass) and send over the unix socket; never logged."""
    passphrase = _prompt_secret(ctx, "Passphrase", confirm=False)
    try:
        ok = send_passphrase(ctx.settings.unlock_socket, passphrase)
    except OSError:
        ok = False
    finally:
        zeroize(passphrase)
    ctx.out("pfctl unlock: unlocked" if ok else "pfctl unlock: FAILED (backend stays locked)")
    return 0 if ok else 1


async def cmd_init_keys(ctx: KeyContext, *, dry_run: bool) -> int:
    """pfctl init-keys: salt (attended), KEK_CHECK, DEK_global, K_audit."""
    keys = KeyService(_store(ctx))
    settings = ctx.settings
    if dry_run:
        kinds = await keys.initialize(os.urandom(KEY_BYTES), dry_run=True)
        salt = " and a new salt in kek.meta" if settings.unlock_mode == "attended" else ""
        ctx.out(f"pfctl init-keys: dry-run: would create {', '.join(kinds)}{salt}")
        log.info("keys.init", dry_run=True, kinds=kinds)
        return 0
    if settings.unlock_mode == "unattended":
        kek = await current_kek(ctx, keys)
    else:
        if settings.kek_meta_file is None:
            msg = "PF_KEK_META_FILE is not set"
            raise CommandError(msg)
        if await keys.store.registry_rows():
            msg = "key_registry is not empty; nothing done"
            raise CommandError(msg)
        entry = _argon2(settings)
        passphrase = _prompt_secret(ctx, "New passphrase", confirm=True)
        keyfile = read_keyfile(settings.kek_keyfile) if settings.kek_keyfile else None
        try:
            kek = derive_kek(passphrase, salt=entry.salt, params=entry.params, keyfile=keyfile)
        finally:
            zeroize(passphrase)
        write_kek_meta(settings.kek_meta_file, [entry])
    try:
        kinds = await keys.initialize(bytes(kek))
    finally:
        zeroize(kek)
    await ctx.record(Action.KEYS_INITIALIZED, "registry")
    ctx.out(f"pfctl init-keys: created {', '.join(kinds)}")
    return 0


async def _claim(ctx: KeyContext, keys: KeyService, operation: uuid.UUID | None) -> None:
    """The rotation of the KEK is an operation of class C2; break-glass gives an id as well."""
    if operation is None or ctx.claim is None:
        msg = "--operation is required (RB-05); nothing done"
        raise CommandError(msg)
    try:
        await ctx.claim(keys, operation)
    except ApiError as exc:
        msg = f"the operation is not authorized: {exc.code}"
        raise CommandError(msg) from None


async def cmd_check_kek(ctx: KeyContext) -> int:
    """pfctl keys check: proves a KEK, for example one that comes from the escrow."""
    keys = await _unlocked_service(ctx)
    ctx.out(f"pfctl keys check: OK, the KEK opens the key registry (kek_id {keys.ring.kek_id})")
    keys.lock()
    return 0


async def cmd_rotate_kek(
    ctx: KeyContext, *, new_keyfile: str | None, operation: uuid.UUID | None, dry_run: bool
) -> int:
    """pfctl keys rotate-kek: re-wrap all DEKs; dry-run verifies with a throwaway KEK."""
    keys = await _unlocked_service(ctx)
    settings = ctx.settings
    try:
        if not dry_run:
            if settings.unlock_mode == "unattended" and new_keyfile is None:
                msg = "--new-keyfile is required in unattended mode"
                raise CommandError(msg)
            await _claim(ctx, keys, operation)
        if dry_run:
            plan = await keys.rotate_kek(os.urandom(KEY_BYTES), dry_run=True)
        elif settings.unlock_mode == "unattended":
            new_kek = kek_from_keyfile(read_keyfile(Path(str(new_keyfile))))
            try:
                plan = await keys.rotate_kek(bytes(new_kek))
            finally:
                zeroize(new_kek)
        else:
            plan = await _rotate_attended(ctx, keys)
    finally:
        keys.lock()
    if not dry_run:
        await ctx.record(Action.KEYS_KEK_ROTATED, f"kek:{plan.new_kek_id}")
    prefix = "dry-run: would re-wrap" if dry_run else "re-wrapped"
    ctx.out(
        f"pfctl keys rotate-kek: {prefix} {plan.registry_keys} global and "
        f"{plan.conversation_keys} conversation keys "
        f"(kek_id {plan.old_kek_id} -> {plan.new_kek_id})"
    )
    log.info(
        "keys.rotate_kek",
        dry_run=dry_run,
        old_kek_id=plan.old_kek_id,
        new_kek_id=plan.new_kek_id,
        registry_keys=plan.registry_keys,
        conversation_keys=plan.conversation_keys,
    )
    return 0


async def _rotate_attended(ctx: KeyContext, keys: KeyService) -> KekRotationPlan:
    """New passphrase => new salt and kek_id; kek.meta keeps both entries until commit."""
    settings = ctx.settings
    if settings.kek_meta_file is None:
        msg = "PF_KEK_META_FILE is not set"
        raise CommandError(msg)
    entries = read_kek_meta(settings.kek_meta_file, allow_test_params=settings.kdf_test_params)
    template = _argon2(settings)
    entry = new_meta_entry(keys.ring.kek_id + 1, template.params, keyfile=template.keyfile)
    passphrase = _prompt_secret(ctx, "New passphrase", confirm=True)
    keyfile = read_keyfile(settings.kek_keyfile) if settings.kek_keyfile else None
    try:
        new_kek = derive_kek(passphrase, salt=entry.salt, params=entry.params, keyfile=keyfile)
    finally:
        zeroize(passphrase)
    write_kek_meta(settings.kek_meta_file, [*entries.values(), entry])
    try:
        plan = await keys.rotate_kek(bytes(new_kek), new_kek_id=entry.kek_id)
    finally:
        zeroize(new_kek)
    write_kek_meta(settings.kek_meta_file, [entry])
    return plan


async def cmd_rotate_dek(
    ctx: KeyContext, *, kind: str | None, conversation: uuid.UUID | None, dry_run: bool
) -> int:
    """pfctl keys rotate-dek: new generation, then re-encrypt rows of the old one."""
    if ctx.engine is None:
        msg = "database engine unavailable"
        raise CommandError(msg)
    keys = await _unlocked_service(ctx)
    try:
        if conversation is not None:
            old = await keys.load_conversation(conversation)
            if old is None:
                msg = "conversation has no key"
                raise CommandError(msg)
        else:
            old = keys.active_global(kind or KIND_DEK_GLOBAL)
        if dry_run:
            report = await reencrypt(
                ctx.engine, keys, choose=lambda d: d if d == old else None, dry_run=True
            )
        else:
            if conversation is not None:
                await keys.rotate_conversation(conversation)
            else:
                await keys.rotate_global(kind or KIND_DEK_GLOBAL)
            report = await reencrypt(ctx.engine, keys)
    finally:
        await keys.flush_counts(force=True)
        keys.lock()
    if not dry_run:
        target = kind or KIND_DEK_GLOBAL if conversation is None else str(conversation)
        await ctx.record(Action.KEYS_DEK_ROTATED, target)
    _report(ctx, "keys rotate-dek", report, dry_run=dry_run)
    return 0


async def cmd_rekey(ctx: KeyContext, request: RekeyRequest) -> int:
    """pfctl rekey: re-encrypt table.column from the AAD of from_table.from_column."""
    if ctx.engine is None:
        msg = "database engine unavailable"
        raise CommandError(msg)
    keys = await _unlocked_service(ctx)
    try:
        report = await rekey(ctx.engine, keys, request)
    finally:
        keys.lock()
    if not request.dry_run:
        await ctx.record(Action.KEYS_REKEYED, f"{request.table}.{request.column}")
    _report(ctx, "rekey", report, dry_run=request.dry_run)
    return 0


def _report(ctx: KeyContext, name: str, report: PassReport, *, dry_run: bool) -> None:
    verb = "dry-run: would re-encrypt" if dry_run else "re-encrypted"
    ctx.out(f"pfctl {name}: {verb} {report.changed} of {report.scanned} values")
    log.info(
        f"keys.{name.replace(' ', '_')}",
        dry_run=dry_run,
        scanned=report.scanned,
        changed=report.changed,
    )


async def _keys_command(args: argparse.Namespace, ctx: KeyContext) -> int:
    if args.keys_command == "check":
        return await cmd_check_kek(ctx)
    if args.keys_command == "rotate-kek":
        return await cmd_rotate_kek(
            ctx,
            new_keyfile=args.new_keyfile,
            operation=args.operation,
            dry_run=args.dry_run,
        )
    kind = KIND_K_AUDIT if args.audit else KIND_DEK_GLOBAL
    return await cmd_rotate_dek(
        ctx,
        kind=None if args.conversation else kind,
        conversation=args.conversation,
        dry_run=args.dry_run,
    )


async def run_key_command(args: argparse.Namespace, ctx: KeyContext) -> int:
    """Dispatch one key command; CommandError/CryptoError => exit 1 with a safe line."""
    try:
        if args.command == "unlock":
            return await cmd_unlock(ctx)
        if args.command == "init-keys":
            return await cmd_init_keys(ctx, dry_run=args.dry_run)
        if args.command == "rekey":
            request = RekeyRequest(
                table=args.table,
                column=args.column,
                from_table=args.from_table,
                from_column=args.from_column,
                dry_run=args.dry_run,
            )
            return await cmd_rekey(ctx, request)
        return await _keys_command(args, ctx)
    except (CommandError, CryptoError, ValueError) as exc:
        ctx.out(f"pfctl {args.command}: FAILED: {_safe(exc)}")
        return 1


def _safe(exc: BaseException) -> str:
    """Only our own fixed messages are printed; anything else becomes its class name."""
    if isinstance(exc, CommandError | CryptoError | ValueError) and exc.args:
        return str(exc.args[0])
    return type(exc).__name__
