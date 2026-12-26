"""Synthetic content for the small restore drill (Phase 16 D3), written through the services.

Runs inside pf-backend:local (tests/net/restore_test.sh): `first` before the backup, `later` after
it, so that only the WAL has the second part.
"""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Sequence
from secrets import token_hex

from sqlalchemy import insert

from app.cli.recovery import Host, unlocked_host
from app.core.config import Settings
from app.core.crypto.columns import ColumnRef, EncryptedText
from app.db.authstore import SqlAuthStore
from app.db.egressaudit import SqlEgressAudit
from app.db.exportstore import export_parts
from app.db.models import metadata
from app.db.uuid7 import new_id
from app.services.audit import Action, AuditEvent
from app.services.auth.store import UserRecord
from app.services.chat.store import ConversationRecord, MessageRecord
from app.services.chat.vault import Vault as TextVault
from app.services.privacy.attestation import EgressRecord, EgressStatus

CONVERSATIONS = 12


async def owner(host: Host) -> UserRecord:
    user = UserRecord(
        id=new_id(),
        email="owner@example.test",
        password_hash=token_hex(16),
        must_change_password=False,
        totp_secret_enc=None,
        totp_enabled=False,
        totp_last_step=0,
        role="owner",
        is_active=True,
    )
    async with SqlAuthStore(host.engine, host.clock).begin() as tx:
        await tx.insert_user(user)
        tx.audit(AuditEvent(Action.ADMIN_BOOTSTRAP, target=str(user.id)))
    return user


async def conversation(host: Host, user: UserRecord, name: str) -> ConversationRecord:
    parts, texts = (
        export_parts(host.engine, host.clock, host.keys, host.settings.files_dir),
        TextVault(host.keys),
    )
    now = host.clock.now()
    row = ConversationRecord(new_id(), user.id, "SENSITIVE", now, now)
    await parts.chat.insert_conversation(row)
    dek_id = await texts.dek(row.id)
    question, answer = new_id(), new_id()
    rows = [
        MessageRecord(
            id=message,
            conversation_id=row.id,
            parent_id=parent,
            branch_index=0,
            role=role,
            content_enc=await texts.seal_content(dek_id, message, f"{role} of {name}"),
            key_version=texts.key_version(dek_id),
            status="COMPLETED",
            created_at=now,
            completed_at=now,
        )
        for message, parent, role in ((question, None, "user"), (answer, question, "assistant"))
    ]
    title = await texts.seal_title(dek_id, row.id, name)
    named = ConversationRecord(
        row.id, user.id, "SENSITIVE", now, now, title_enc=title, active_leaf_id=answer
    )
    await parts.store.add_messages(named, rows)
    return named


async def library(host: Host, user: UserRecord) -> None:
    vault = export_parts(host.engine, host.clock, host.keys, host.settings.files_dir).vault
    file_id, dek_id = new_id(), host.keys.active_global()
    key, digest, size = vault.write(file_id, dek_id, [b"synthetic document " * 5000])
    name = await EncryptedText.seal(
        host.keys, ColumnRef("files", "original_name_enc", file_id, dek_id), "roses.txt"
    )
    values = {
        "id": file_id,
        "user_id": user.id,
        "key_scope": "user_global",
        "object_key": key,
        "sha256": digest,
        "mime": "text/plain",
        "size": size,
        "original_name_enc": name,
        "scan_status": "CLEAN",
        "scan_engine": "sandbox-only",
        "parse_status": "DONE",
    }
    document_id = new_id()
    title = await EncryptedText.seal(
        host.keys, ColumnRef("documents", "title_enc", document_id, dek_id), "Roses"
    )
    document = {
        "id": document_id,
        "user_id": user.id,
        "file_id": file_id,
        "title_enc": title,
        "status": "DONE",
    }
    async with host.engine.begin() as conn:
        await conn.execute(insert(metadata.tables["files"]).values(values))
        await conn.execute(insert(metadata.tables["documents"]).values(document))


async def seed(names: Sequence[str]) -> None:
    async with unlocked_host(Settings()) as host:
        first = await host.store.owner() is None
        if first:
            user = await owner(host)
            await library(host, user)
        else:
            async with SqlAuthStore(host.engine, host.clock).begin() as tx:
                found = await tx.user_by_email("owner@example.test")
            if found is None:
                raise SystemExit("no owner")
            user = found
        egress = SqlEgressAudit(host.engine, host.clock, host.keys)
        for name in names:
            row = await conversation(host, user, name)
            await egress.append(
                EgressRecord(
                    conversation_id=row.id,
                    provider="mock",
                    model_id="synthetic-model",
                    sensitivity="SENSITIVE",
                    redaction_counts={},
                    payload_sha256=b"d" * 32,
                    status=EgressStatus.ALLOWED,
                    ruleset_hash=b"r" * 32,
                )
            )


if __name__ == "__main__":
    later = sys.argv[1:] == ["later"]
    numbers = [CONVERSATIONS] if later else range(CONVERSATIONS)
    asyncio.run(seed([f"plan {number}" for number in numbers]))
