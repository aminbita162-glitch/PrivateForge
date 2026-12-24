"""Canary scan helper (Phase 5 D5, gate G03/A4): local-only encrypted storage.

Run by scripts/canary_scan.sh against the compose stack, never by hand:

  insert  initialize the key registry when empty, unlock from PF_KEK_KEYFILE
          and insert synthetic canary strings through the service layer into
          messages, conversation titles, memory, user settings, projects and
          documents (title, chunk and import report; Phase 13).
  clean   remove exactly the rows this run inserted (the conversation delete
          cascades messages, chunks, pseudonyms and the conversation DEKs).
  scan    search targets (the plain-format pg_dump, collected service logs
          and the raw pg_data volume) for every canary in UTF-8, UTF-16 and
          base64 form; PASS is zero hits.

Canaries are generated at runtime with R-013: valid-format, invalid-value
synthetic strings. They are never printed, logged or committed; the token
file is written with mode 0600 under the gitignored .cache directory.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import secrets
import sys
from pathlib import Path
from typing import Any, Final
from uuid import UUID

from sqlalchemy import delete, insert, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.core.config import Settings
from app.core.crypto.columns import ColumnRef, EncryptedJSON, EncryptedText, Sealed
from app.core.crypto.keys import KekMetaError, kek_from_keyfile, read_keyfile
from app.core.crypto.registry import KeyService, NotInitializedError
from app.db.engine import create_db_engine, create_session_factory
from app.db.keystore import SqlKeyStore
from app.db.models import Conversation, MemoryItem, Message, User, UserSetting, metadata
from app.db.uuid7 import new_id

#: Files are scanned in chunks with an overlap larger than any search pattern.
CHUNK_BYTES: Final = 1024 * 1024
OVERLAP_BYTES: Final = 4096
#: The random token part of one canary value.
TOKEN_HEX_CHARS: Final = 16


def _out(line: str) -> None:
    sys.stdout.write(line + "\n")


def _canary(kind: str) -> str:
    """A synthetic marker value: valid format, invalid value (R-013)."""
    return f"pfcanary-{kind}-{secrets.token_hex(TOKEN_HEX_CHARS)}"


def _forms(canary: str) -> list[bytes]:
    """Every byte form the canary could accidentally persist in."""
    raw = canary.encode("utf-8")
    return [
        raw,
        canary.encode("utf-16-le"),
        canary.encode("utf-16-be"),
        base64.b64encode(raw),
    ]


def _write_tokens(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        json.dump(record, handle)
        handle.write("\n")


def _load_tokens(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as handle:
        record: dict[str, Any] = json.load(handle)
    return record


async def _insert_rows(service: KeyService, engine: AsyncEngine, record: dict[str, Any]) -> None:
    """Insert the canary rows through the typed encryption helpers."""
    factory = create_session_factory(engine)
    user_id = new_id()
    conversation_id = new_id()
    message_id = new_id()
    memory_id = new_id()
    canaries = {
        "title": _canary("title"),
        "message": _canary("message"),
        "memory": _canary("memory"),
        "settings": _canary("settings"),
    }
    session: AsyncSession
    async with factory() as session:
        session.add(
            User(
                id=user_id,
                email=f"canary-{user_id.hex}@test.invalid",
                password_hash="x" * 32,
                must_change_password=False,
                role="user",
            )
        )
        await session.commit()  # the user row must exist before its conversation
        session.add(Conversation(id=conversation_id, user_id=user_id, sensitivity="SENSITIVE"))
        await session.commit()  # the conversation row must exist before its DEK
    # conversation_dek writes a conversation_keys row (FK: the conversation above)
    conversation_dek = await service.conversation_dek(conversation_id)
    global_dek = service.active_global()
    title_sealed = await EncryptedText.seal(
        service,
        ColumnRef(
            table="conversations",
            column="title_enc",
            row_id=conversation_id,
            dek_id=conversation_dek,
        ),
        canaries["title"],
    )
    async with factory() as session:
        session.add(
            Message(
                id=message_id,
                conversation_id=conversation_id,
                role="user",
                content_enc=await EncryptedText.seal(
                    service,
                    ColumnRef(
                        table="messages",
                        column="content_enc",
                        row_id=message_id,
                        dek_id=conversation_dek,
                    ),
                    canaries["message"],
                ),
                key_version=service.key_version_of(conversation_dek),
                status="CREATED",
            )
        )
        session.add(
            MemoryItem(
                id=memory_id,
                user_id=user_id,
                content_enc=await EncryptedText.seal(
                    service,
                    ColumnRef(
                        table="memory_items",
                        column="content_enc",
                        row_id=memory_id,
                        dek_id=global_dek,
                    ),
                    canaries["memory"],
                ),
            )
        )
        session.add(
            UserSetting(
                user_id=user_id,
                settings_enc=await EncryptedJSON.seal(
                    service,
                    ColumnRef(
                        table="user_settings",
                        column="settings_enc",
                        row_id=user_id,
                        dek_id=global_dek,
                    ),
                    {"watchlist": [canaries["settings"]]},
                ),
            )
        )
        await session.execute(
            text("UPDATE conversations SET title_enc = :t WHERE id = :c"),
            {"t": title_sealed.blob, "c": conversation_id},
        )
        await session.commit()
    record.update(
        {
            "user_id": str(user_id),
            "conversation_id": str(conversation_id),
            "memory_id": str(memory_id),
            "canaries": canaries,
        }
    )


async def _insert_library(service: KeyService, engine: AsyncEngine, record: dict[str, Any]) -> None:
    """A project and a document of an imported repository (Phase 13)."""
    user_id, dek_id = UUID(record["user_id"]), service.active_global()
    project_id, file_id, document_id, chunk_id = (new_id() for _ in range(4))
    canaries = {
        name: _canary(name.replace("_", "-"))
        for name in ("project", "instructions", "file_name", "document", "chunk", "report")
    }

    async def sealed(table: str, column: str, row_id: UUID, name: str) -> Sealed:
        ref = ColumnRef(table, column, row_id, dek_id)
        return await EncryptedText.seal(service, ref, canaries[name])

    report_ref = ColumnRef("files", "ocr_text_enc", file_id, dek_id)
    rows: list[tuple[str, dict[str, object]]] = [
        (
            "projects",
            {
                "id": project_id,
                "user_id": user_id,
                "name_enc": await sealed("projects", "name_enc", project_id, "project"),
                "instructions_enc": await sealed(
                    "projects", "instructions_enc", project_id, "instructions"
                ),
            },
        ),
        (
            "files",
            {
                "id": file_id,
                "user_id": user_id,
                "key_scope": "user_global",
                "object_key": f"q/canary-{file_id.hex}",
                "sha256": bytes(32),
                "mime": "application/zip",
                "size": 1,
                "original_name_enc": await sealed(
                    "files", "original_name_enc", file_id, "file_name"
                ),
                "scan_status": "CLEAN",
                "scan_engine": "sandbox-only",
                "parse_status": "COMPLETED",
                "ocr_text_enc": await EncryptedJSON.seal(
                    service, report_ref, {"secret_files": [canaries["report"]]}
                ),
            },
        ),
        (
            "documents",
            {
                "id": document_id,
                "user_id": user_id,
                "file_id": file_id,
                "title_enc": await sealed("documents", "title_enc", document_id, "document"),
                "status": "READY",
            },
        ),
        ("project_files", {"project_id": project_id, "document_id": document_id}),
        (
            "doc_chunks",
            {
                "id": chunk_id,
                "document_id": document_id,
                "idx": 0,
                "text_enc": await sealed("doc_chunks", "text_enc", chunk_id, "chunk"),
                "meta": {"map": True},
            },
        ),
    ]
    async with engine.begin() as conn:
        for table, values in rows:
            await conn.execute(insert(metadata.tables[table]).values(values))
    record["project_id"], record["file_id"] = str(project_id), str(file_id)
    record["canaries"] |= canaries


async def cmd_insert(settings: Settings, tokens_path: Path) -> int:
    """Unlock the key registry (initializing it once) and insert canaries."""
    if settings.kek_keyfile is None:
        _out("canary insert: FAILED: PF_KEK_KEYFILE is not set")
        return 1
    try:
        kek = kek_from_keyfile(read_keyfile(settings.kek_keyfile))
    except (KekMetaError, OSError):
        _out("canary insert: FAILED: keyfile unreadable or wrong size")
        return 1
    engine = create_db_engine(settings)
    service = KeyService(SqlKeyStore(engine))
    record: dict[str, Any] = {}
    try:
        try:
            # unlock takes ownership of the buffer and zeroizes it on failure,
            # so the retry path reads the keyfile again (never reuse the buffer).
            await service.unlock(kek)
        except NotInitializedError:
            await service.initialize(bytes(kek_from_keyfile(read_keyfile(settings.kek_keyfile))))
            await service.unlock(kek_from_keyfile(read_keyfile(settings.kek_keyfile)))
        await _insert_rows(service, engine, record)
        await _insert_library(service, engine, record)
        await service.flush_counts(force=True)
    finally:
        service.lock()
        await engine.dispose()
    _write_tokens(tokens_path, record)
    count = len(record["canaries"])
    _out(f"canary insert: inserted {count} canary values through the service layer")
    return 0


async def cmd_clean(settings: Settings, tokens_path: Path) -> int:
    """Remove exactly the rows the insert step created."""
    record = _load_tokens(tokens_path)
    user_id = UUID(record["user_id"])
    conversation_id = UUID(record["conversation_id"])
    memory_id = UUID(record["memory_id"])
    engine = create_db_engine(settings)
    try:
        async with engine.begin() as conn:
            for table, key in (("files", "file_id"), ("projects", "project_id")):
                rows = metadata.tables[table]
                await conn.execute(delete(rows).where(rows.c.id == UUID(record[key])))
            await conn.execute(text("DELETE FROM memory_items WHERE id = :m"), {"m": memory_id})
            await conn.execute(text("DELETE FROM user_settings WHERE user_id = :u"), {"u": user_id})
            await conn.execute(
                text("DELETE FROM conversations WHERE id = :c"), {"c": conversation_id}
            )
            await conn.execute(text("DELETE FROM users WHERE id = :u"), {"u": user_id})
    finally:
        await engine.dispose()
    _out("canary clean: removed the inserted rows")
    return 0


def cmd_scan(tokens_path: Path, targets: list[Path]) -> int:
    """Grep the targets for every canary form; zero hits is a PASS."""
    forms = [
        (name, form)
        for name, value in _load_tokens(tokens_path)["canaries"].items()
        for form in _forms(str(value))
    ]
    hits: list[str] = []
    scanned = 0
    for target in targets:
        for path in sorted(target.rglob("*")) if target.is_dir() else [target]:
            if not path.is_file():
                continue
            scanned += 1
            with path.open("rb") as handle:
                previous = b""
                while True:
                    chunk = handle.read(CHUNK_BYTES)
                    if not chunk:
                        break
                    data = previous + chunk
                    for name, form in forms:
                        if form in data:
                            hits.append(f"{path} (canary {name})")
                    previous = data[-OVERLAP_BYTES:]
    if hits:
        for hit in hits:
            _out(f"canary scan: HIT {hit}")
        _out(f"canary scan: FAIL ({len(hits)} hits in {scanned} files)")
        return 1
    _out(f"canary scan: PASS (0 hits in {scanned} files, {len(forms)} patterns)")
    return 0


async def _amain(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="canary scan helper (Phase 5 D5)")
    subparsers = parser.add_subparsers(dest="command", required=True)
    insert_parser = subparsers.add_parser("insert", help="insert canary rows")
    insert_parser.add_argument("--tokens", type=Path, required=True)
    clean_parser = subparsers.add_parser("clean", help="remove inserted rows")
    clean_parser.add_argument("--tokens", type=Path, required=True)
    scan_parser = subparsers.add_parser("scan", help="search files for the canaries")
    scan_parser.add_argument("--tokens", type=Path, required=True)
    scan_parser.add_argument("targets", nargs="+", type=Path)
    args = parser.parse_args(argv)
    if args.command == "insert":
        return await cmd_insert(Settings(), args.tokens)
    if args.command == "clean":
        return await cmd_clean(Settings(), args.tokens)
    return cmd_scan(args.tokens, args.targets)


def main(argv: list[str] | None = None) -> int:
    return asyncio.run(_amain(argv if argv is not None else sys.argv[1:]))


if __name__ == "__main__":
    raise SystemExit(main())
