"""Declarative model definitions mirroring the C2 schema exactly (Phase 4 D2).

The metadata is the source of truth for the schema drift gate (G32): after
migrations 0001-0006, alembic autogenerate must produce an empty diff against
these definitions (app.db.drift). Constraint names follow the PostgreSQL
defaults (naming_convention); multi-column uniques and check constraints carry
explicit names so migrations and metadata cannot drift apart silently.
"""

from __future__ import annotations

from typing import Any, Final

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    Numeric,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.core.crypto.columns import Sealed
from app.db.pgtypes import CITEXT, VECTOR, SealedColumn

NAMING_CONVENTION: Final[dict[str, str]] = {
    "ix": "ix_%(column_0_label)s",
    "uq": "%(table_name)s_%(column_0_name)s_key",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "%(table_name)s_%(column_0_name)s_fkey",
    "pk": "%(table_name)s_pkey",
}

#: Tables where pf_app may only SELECT and INSERT (C2, grants in migration 0006).
AUDIT_INSERT_ONLY: Final[frozenset[str]] = frozenset(
    {"audit_log", "egress_audit", "audit_checkpoints"}
)

metadata = MetaData(naming_convention=NAMING_CONVENTION)


class Base(DeclarativeBase):
    """Declarative base with the C2 naming convention."""

    metadata = metadata


def _ts() -> Mapped[Any]:
    """timestamptz column helper."""
    return mapped_column(DateTime(timezone=True))


class User(Base):
    __tablename__ = "users"
    __table_args__ = (CheckConstraint("role IN ('owner','admin','user')", name="role"),)

    id: Mapped[Any] = mapped_column(UUID, primary_key=True)
    email: Mapped[CITEXT] = mapped_column(CITEXT, nullable=False, unique=True)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    must_change_password: Mapped[bool] = mapped_column(nullable=False, server_default=text("true"))
    totp_secret_enc: Mapped[Sealed | None] = mapped_column(SealedColumn())
    totp_enabled: Mapped[bool] = mapped_column(nullable=False, server_default=text("false"))
    totp_last_step: Mapped[int] = mapped_column(
        BigInteger, nullable=False, server_default=text("0")
    )
    role: Mapped[str] = mapped_column(Text, nullable=False)
    is_active: Mapped[bool] = mapped_column(nullable=False, server_default=text("true"))
    created_at: Mapped[Any] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_login_at: Mapped[Any] = mapped_column(DateTime(timezone=True), nullable=True)


class RecoveryCode(Base):
    __tablename__ = "recovery_codes"
    __table_args__ = (UniqueConstraint("user_id", "code_hash", name="uq_recovery_codes_user_code"),)

    id: Mapped[Any] = mapped_column(UUID, primary_key=True)
    user_id: Mapped[Any] = mapped_column(
        UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    code_hash: Mapped[str] = mapped_column(Text, nullable=False)
    used_at: Mapped[Any] = mapped_column(DateTime(timezone=True), nullable=True)


class Session(Base):
    __tablename__ = "sessions"

    id: Mapped[Any] = mapped_column(UUID, primary_key=True)
    user_id: Mapped[Any] = mapped_column(
        UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    token_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False, unique=True)
    csrf_seed: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    ip_hash: Mapped[bytes | None] = mapped_column(LargeBinary)
    ua_hash: Mapped[bytes | None] = mapped_column(LargeBinary)
    created_at: Mapped[Any] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_seen_at: Mapped[Any] = mapped_column(DateTime(timezone=True), nullable=False)
    idle_expires_at: Mapped[Any] = mapped_column(DateTime(timezone=True), nullable=False)
    abs_expires_at: Mapped[Any] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[Any] = mapped_column(DateTime(timezone=True), nullable=True)
    reauth_until: Mapped[Any] = mapped_column(DateTime(timezone=True), nullable=True)
    reauth_scope: Mapped[str | None] = mapped_column(Text)


class PreauthToken(Base):
    __tablename__ = "preauth_tokens"

    id: Mapped[Any] = mapped_column(UUID, primary_key=True)
    user_id: Mapped[Any] = mapped_column(
        UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    token_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False, unique=True)
    ip_hash: Mapped[bytes | None] = mapped_column(LargeBinary)
    ua_hash: Mapped[bytes | None] = mapped_column(LargeBinary)
    expires_at: Mapped[Any] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[Any] = mapped_column(DateTime(timezone=True), nullable=True)


class AuthThrottle(Base):
    __tablename__ = "auth_throttle"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    failures: Mapped[int] = mapped_column(nullable=False)
    locked_until: Mapped[Any] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[Any] = mapped_column(DateTime(timezone=True), nullable=False)


class KeyRegistry(Base):
    __tablename__ = "key_registry"
    __table_args__ = (CheckConstraint("kind IN ('KEK_CHECK','DEK_GLOBAL','K_AUDIT')", name="kind"),)

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    kek_id: Mapped[int] = mapped_column(nullable=False)
    dek_id: Mapped[int | None] = mapped_column(unique=True)
    wrapped: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    enc_count: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    created_at: Mapped[Any] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    retired_at: Mapped[Any] = mapped_column(DateTime(timezone=True), nullable=True)


class ModelProfile(Base):
    __tablename__ = "model_profiles"
    __table_args__ = (
        CheckConstraint(
            "NOT is_enabled OR (model_id <> 'UNSET' AND context_window IS NOT NULL"
            " AND (provider = 'local' OR (price_in IS NOT NULL AND price_out IS NOT NULL)))",
            name="enable",
        ),
        CheckConstraint("provider IN ('openai','local')", name="provider"),
    )

    id: Mapped[Any] = mapped_column(UUID, primary_key=True)
    display_name: Mapped[str] = mapped_column(Text, nullable=False)
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    api_flavor: Mapped[str | None] = mapped_column(Text)
    model_id: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'UNSET'"))
    params: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'")
    )
    supports_vision: Mapped[bool | None] = mapped_column()
    supports_tools: Mapped[bool | None] = mapped_column()
    context_window: Mapped[int | None] = mapped_column()
    price_in: Mapped[float | None] = mapped_column(Numeric(12, 8))
    price_out: Mapped[float | None] = mapped_column(Numeric(12, 8))
    is_enabled: Mapped[bool] = mapped_column(nullable=False, server_default=text("false"))
    sort_order: Mapped[int | None] = mapped_column()


class SystemPrompt(Base):
    __tablename__ = "system_prompts"

    id: Mapped[Any] = mapped_column(UUID, primary_key=True)
    user_id: Mapped[Any | None] = mapped_column(UUID, ForeignKey("users.id"))
    name: Mapped[str | None] = mapped_column(Text)
    content_enc: Mapped[Sealed | None] = mapped_column(SealedColumn())
    is_default: Mapped[bool] = mapped_column(nullable=False, server_default=text("false"))


class Project(Base):
    __tablename__ = "projects"
    __table_args__ = (
        CheckConstraint(
            "default_sensitivity IN ('PUBLIC','SENSITIVE','LOCAL_ONLY')",
            name="default_sensitivity",
        ),
    )

    id: Mapped[Any] = mapped_column(UUID, primary_key=True)
    user_id: Mapped[Any] = mapped_column(
        UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    name_enc: Mapped[Sealed] = mapped_column(SealedColumn(), nullable=False)
    instructions_enc: Mapped[Sealed | None] = mapped_column(SealedColumn())
    default_profile_id: Mapped[Any | None] = mapped_column(UUID, ForeignKey("model_profiles.id"))
    default_sensitivity: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'SENSITIVE'")
    )
    created_at: Mapped[Any] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class Conversation(Base):
    __tablename__ = "conversations"
    __table_args__ = (
        CheckConstraint("sensitivity IN ('PUBLIC','SENSITIVE','LOCAL_ONLY')", name="sensitivity"),
        ForeignKeyConstraint(
            ["active_leaf_id"],
            ["messages.id"],
            name="fk_active_leaf",
            deferrable=True,
            initially="DEFERRED",
            use_alter=True,
        ),
    )

    id: Mapped[Any] = mapped_column(UUID, primary_key=True)
    user_id: Mapped[Any] = mapped_column(UUID, ForeignKey("users.id"), nullable=False)
    project_id: Mapped[Any | None] = mapped_column(
        UUID, ForeignKey("projects.id", ondelete="SET NULL")
    )
    title_enc: Mapped[Sealed | None] = mapped_column(SealedColumn())
    sensitivity: Mapped[str] = mapped_column(Text, nullable=False)
    model_profile_id: Mapped[Any | None] = mapped_column(UUID, ForeignKey("model_profiles.id"))
    system_prompt_id: Mapped[Any | None] = mapped_column(UUID, ForeignKey("system_prompts.id"))
    active_leaf_id: Mapped[Any | None] = mapped_column(UUID)
    pinned: Mapped[bool] = mapped_column(nullable=False, server_default=text("false"))
    archived: Mapped[bool] = mapped_column(nullable=False, server_default=text("false"))
    created_at: Mapped[Any] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[Any] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    deleted_at: Mapped[Any] = mapped_column(DateTime(timezone=True), nullable=True)


class ConversationKey(Base):
    __tablename__ = "conversation_keys"

    conversation_id: Mapped[Any] = mapped_column(
        UUID,
        ForeignKey("conversations.id", ondelete="CASCADE"),
        primary_key=True,
    )
    key_version: Mapped[int] = mapped_column(primary_key=True)
    dek_wrapped: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    kek_id: Mapped[int] = mapped_column(nullable=False)
    dek_id: Mapped[int] = mapped_column(Integer, Identity(always=True), unique=True, nullable=False)
    retired_at: Mapped[Any] = mapped_column(DateTime(timezone=True), nullable=True)


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (
        UniqueConstraint("parent_id", "branch_index", name="uq_messages_parent_branch"),
        CheckConstraint("role IN ('user','assistant','system','tool')", name="role"),
        CheckConstraint(
            "status IN ('CREATED','PRIVACY_CHECK','AWAITING_APPROVAL','QUEUED',"
            "'STREAMING','COMPLETED','PARTIAL','CANCELLED','FAILED')",
            name="status",
        ),
        Index(
            "uq_messages_root_branch",
            "conversation_id",
            "branch_index",
            unique=True,
            postgresql_where=text("parent_id IS NULL"),
        ),
        Index("ix_messages_conversation_id_created_at", "conversation_id", "created_at"),
        Index("ix_messages_parent_id", "parent_id"),
    )

    id: Mapped[Any] = mapped_column(UUID, primary_key=True)
    conversation_id: Mapped[Any] = mapped_column(
        UUID, ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False
    )
    parent_id: Mapped[Any | None] = mapped_column(
        UUID, ForeignKey("messages.id", ondelete="CASCADE")
    )
    branch_index: Mapped[int] = mapped_column(nullable=False, server_default=text("0"))
    role: Mapped[str] = mapped_column(Text, nullable=False)
    content_enc: Mapped[Sealed] = mapped_column(SealedColumn(), nullable=False)
    key_version: Mapped[int] = mapped_column(nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    error_code: Mapped[str | None] = mapped_column(Text)
    model_profile_id: Mapped[Any | None] = mapped_column(UUID, ForeignKey("model_profiles.id"))
    tokens_in: Mapped[int | None] = mapped_column()
    tokens_out: Mapped[int | None] = mapped_column()
    cost_usd: Mapped[float | None] = mapped_column(Numeric(12, 6))
    created_at: Mapped[Any] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    completed_at: Mapped[Any] = mapped_column(DateTime(timezone=True), nullable=True)


class MessageChunk(Base):
    __tablename__ = "message_chunks"

    message_id: Mapped[Any] = mapped_column(
        UUID, ForeignKey("messages.id", ondelete="CASCADE"), primary_key=True
    )
    seq: Mapped[int] = mapped_column(primary_key=True)
    delta_enc: Mapped[Sealed] = mapped_column(SealedColumn(), nullable=False)


class IdempotencyKey(Base):
    __tablename__ = "idempotency_keys"
    __table_args__ = (
        CheckConstraint("length(key) BETWEEN 16 AND 128", name="key_length"),
        Index("ix_idempotency_keys_expires_at", "expires_at"),
    )

    user_id: Mapped[Any] = mapped_column(
        UUID, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    key: Mapped[str] = mapped_column(Text, primary_key=True)
    request_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    response_message_id: Mapped[Any | None] = mapped_column(
        UUID, ForeignKey("messages.id", ondelete="SET NULL")
    )
    created_at: Mapped[Any] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    expires_at: Mapped[Any] = mapped_column(DateTime(timezone=True), nullable=False)


class File(Base):
    __tablename__ = "files"
    __table_args__ = (
        UniqueConstraint("archive_project_id", "archive_source_id", name="uq_files_archive_source"),
        CheckConstraint(
            "(archive_project_id IS NULL AND archive_source_id IS NULL) OR "
            "(archive_project_id IS NOT NULL AND archive_source_id IS NOT NULL "
            "AND conversation_id IS NULL)",
            name="archive_scope",
        ),
        CheckConstraint("key_scope IN ('conversation','user_global')", name="key_scope"),
        CheckConstraint(
            "scan_status IN ('PENDING','CLEAN','INFECTED','ERROR')",
            name="scan_status",
        ),
        CheckConstraint("scan_engine IN ('clamav','sandbox-only')", name="scan_engine"),
        CheckConstraint(
            "(key_scope = 'conversation') = (conversation_id IS NOT NULL)",
            name="scope_conversation",
        ),
    )

    id: Mapped[Any] = mapped_column(UUID, primary_key=True)
    user_id: Mapped[Any] = mapped_column(UUID, ForeignKey("users.id"), nullable=False)
    key_scope: Mapped[str] = mapped_column(Text, nullable=False)
    conversation_id: Mapped[Any | None] = mapped_column(
        UUID, ForeignKey("conversations.id", ondelete="CASCADE")
    )
    archive_project_id: Mapped[Any | None] = mapped_column(
        UUID, ForeignKey("projects.id", ondelete="CASCADE")
    )
    archive_source_id: Mapped[Any | None] = mapped_column(UUID)
    object_key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    sha256: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    mime: Mapped[str] = mapped_column(Text, nullable=False)
    size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    original_name_enc: Mapped[Sealed | None] = mapped_column(SealedColumn())
    scan_status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'PENDING'"))
    scan_engine: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'sandbox-only'")
    )
    parse_status: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'PENDING'")
    )
    ocr_text_enc: Mapped[Sealed | None] = mapped_column(SealedColumn())
    derived_from: Mapped[Any | None] = mapped_column(UUID, ForeignKey("files.id"))
    created_at: Mapped[Any] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    deleted_at: Mapped[Any] = mapped_column(DateTime(timezone=True), nullable=True)


class ObjectPurgeQueue(Base):
    __tablename__ = "object_purge_queue"

    object_key: Mapped[str] = mapped_column(Text, primary_key=True)
    enqueued_at: Mapped[Any] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class Attachment(Base):
    __tablename__ = "attachments"

    message_id: Mapped[Any] = mapped_column(
        UUID, ForeignKey("messages.id", ondelete="CASCADE"), primary_key=True
    )
    file_id: Mapped[Any] = mapped_column(UUID, ForeignKey("files.id"), primary_key=True)


class ImageApproval(Base):
    __tablename__ = "image_approvals"
    __table_args__ = (
        CheckConstraint(
            "state IN ('PENDING','APPROVED','REJECTED','EXPIRED','CONSUMED')",
            name="state",
        ),
    )

    id: Mapped[Any] = mapped_column(UUID, primary_key=True)
    message_id: Mapped[Any] = mapped_column(
        UUID, ForeignKey("messages.id", ondelete="CASCADE"), nullable=False
    )
    file_id: Mapped[Any] = mapped_column(UUID, ForeignKey("files.id"), nullable=False)
    sanitized_sha256: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    expires_at: Mapped[Any] = mapped_column(DateTime(timezone=True), nullable=False)
    decided_at: Mapped[Any] = mapped_column(DateTime(timezone=True), nullable=True)


class PseudonymMap(Base):
    __tablename__ = "pseudonym_map"

    conversation_id: Mapped[Any] = mapped_column(
        UUID, ForeignKey("conversations.id", ondelete="CASCADE"), primary_key=True
    )
    placeholder: Mapped[str] = mapped_column(Text, primary_key=True)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    original_enc: Mapped[Sealed] = mapped_column(SealedColumn(), nullable=False)


class UserSetting(Base):
    __tablename__ = "user_settings"

    user_id: Mapped[Any] = mapped_column(
        UUID, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    settings_enc: Mapped[Sealed] = mapped_column(SealedColumn(), nullable=False)


class MemoryItem(Base):
    __tablename__ = "memory_items"
    __table_args__ = (
        Index(
            "ix_memory_items_embedding",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
            postgresql_with={"m": 16, "ef_construction": 64},
        ),
    )

    id: Mapped[Any] = mapped_column(UUID, primary_key=True)
    user_id: Mapped[Any] = mapped_column(
        UUID, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    content_enc: Mapped[Sealed] = mapped_column(SealedColumn(), nullable=False)
    embedding: Mapped[Any | None] = mapped_column(VECTOR(1024))
    embedding_model: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str | None] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(nullable=False, server_default=text("true"))
    created_at: Mapped[Any | None] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[Any] = mapped_column(UUID, primary_key=True)
    user_id: Mapped[Any | None] = mapped_column(UUID, ForeignKey("users.id"))
    file_id: Mapped[Any | None] = mapped_column(UUID, ForeignKey("files.id", ondelete="CASCADE"))
    title_enc: Mapped[Sealed | None] = mapped_column(SealedColumn())
    status: Mapped[str | None] = mapped_column(Text)


class ProjectFile(Base):
    __tablename__ = "project_files"

    project_id: Mapped[Any] = mapped_column(
        UUID, ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True
    )
    document_id: Mapped[Any] = mapped_column(
        UUID, ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True
    )


class DocChunk(Base):
    __tablename__ = "doc_chunks"
    __table_args__ = (
        UniqueConstraint("document_id", "idx", name="uq_doc_chunks_document_idx"),
        Index(
            "ix_doc_chunks_embedding",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
            postgresql_with={"m": 16, "ef_construction": 64},
        ),
    )

    id: Mapped[Any] = mapped_column(UUID, primary_key=True)
    document_id: Mapped[Any | None] = mapped_column(
        UUID, ForeignKey("documents.id", ondelete="CASCADE")
    )
    idx: Mapped[int | None] = mapped_column()
    text_enc: Mapped[Sealed] = mapped_column(SealedColumn(), nullable=False)
    embedding: Mapped[Any | None] = mapped_column(VECTOR(1024))
    embedding_model: Mapped[str | None] = mapped_column(Text)
    meta: Mapped[dict[str, Any] | None] = mapped_column(JSONB)


class UsageLedger(Base):
    __tablename__ = "usage_ledger"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[Any | None] = mapped_column(UUID)
    ts: Mapped[Any | None] = mapped_column(DateTime(timezone=True))
    model_profile_id: Mapped[Any | None] = mapped_column(UUID)
    tokens_in: Mapped[int | None] = mapped_column()
    tokens_out: Mapped[int | None] = mapped_column()
    cost_usd: Mapped[float | None] = mapped_column(Numeric(12, 6))


class EgressAudit(Base):
    __tablename__ = "egress_audit"
    __table_args__ = (Index("ix_egress_audit_ts", "ts"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    ts: Mapped[Any] = mapped_column(DateTime(timezone=True), nullable=False)
    conversation_id: Mapped[Any | None] = mapped_column(
        UUID, ForeignKey("conversations.id", ondelete="SET NULL")
    )
    provider: Mapped[str | None] = mapped_column(Text)
    model_id: Mapped[str | None] = mapped_column(Text)
    sensitivity: Mapped[str | None] = mapped_column(Text)
    redaction_counts: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    payload_sha256: Mapped[bytes | None] = mapped_column(LargeBinary)
    status: Mapped[str | None] = mapped_column(Text)
    policy_version: Mapped[str | None] = mapped_column(Text)
    ruleset_hash: Mapped[bytes | None] = mapped_column(LargeBinary)
    sanitized_image_sha256: Mapped[list[bytes] | None] = mapped_column(ARRAY(LargeBinary))
    attest_key_id: Mapped[int | None] = mapped_column()
    attestation: Mapped[bytes | None] = mapped_column(LargeBinary)


class AuditLog(Base):
    __tablename__ = "audit_log"
    __table_args__ = (Index("ix_audit_log_ts", "ts"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    ts: Mapped[Any] = mapped_column(DateTime(timezone=True), nullable=False)
    actor: Mapped[Any | None] = mapped_column(UUID)
    action: Mapped[str] = mapped_column(Text, nullable=False)
    target: Mapped[str | None] = mapped_column(Text)
    ip_hash: Mapped[bytes | None] = mapped_column(LargeBinary)
    prev_hash: Mapped[bytes | None] = mapped_column(LargeBinary)
    row_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)


class AuditCheckpoint(Base):
    __tablename__ = "audit_checkpoints"
    __table_args__ = (CheckConstraint("chain IN ('audit_log','egress_audit')", name="chain"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    chain: Mapped[str] = mapped_column(Text, nullable=False)
    last_deleted_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    chain_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    ts: Mapped[Any] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (Index("ix_jobs_state_run_at", "state", "run_at"),)

    id: Mapped[Any] = mapped_column(UUID, primary_key=True)
    kind: Mapped[str | None] = mapped_column(Text)
    payload_enc: Mapped[Sealed | None] = mapped_column(SealedColumn())
    state: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(nullable=False, server_default=text("0"))
    run_at: Mapped[Any | None] = mapped_column(DateTime(timezone=True))
    locked_by: Mapped[str | None] = mapped_column(Text)
    locked_at: Mapped[Any | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)


class PendingOperation(Base):
    __tablename__ = "pending_operations"
    __table_args__ = (
        CheckConstraint(
            "state IN ('PENDING','CANCELLED','AUTHORIZED','EXECUTED','EXPIRED')",
            name="state",
        ),
    )

    id: Mapped[Any] = mapped_column(UUID, primary_key=True)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    requested_at: Mapped[Any] = mapped_column(DateTime(timezone=True), nullable=False)
    executes_at: Mapped[Any] = mapped_column(DateTime(timezone=True), nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    nonce: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    signature: Mapped[bytes | None] = mapped_column(LargeBinary)
    requested_by: Mapped[Any | None] = mapped_column(UUID, ForeignKey("users.id"))
    params_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)


class BudgetState(Base):
    __tablename__ = "budget_state"

    window: Mapped[str] = mapped_column(Text, primary_key=True)
    window_start: Mapped[Any] = mapped_column(DateTime(timezone=True), primary_key=True)
    spent_usd: Mapped[float] = mapped_column(
        Numeric(12, 6), nullable=False, server_default=text("0")
    )
    reserved_usd: Mapped[float] = mapped_column(
        Numeric(12, 6), nullable=False, server_default=text("0")
    )
