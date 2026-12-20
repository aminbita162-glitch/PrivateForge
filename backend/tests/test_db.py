"""Unit tests for the database foundation without a live database (Phase 4)."""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from sqlalchemy import URL, ForeignKeyConstraint

from app.core.config import Settings
from app.db import tx
from app.db.engine import MIGRATION_USER, db_url_for
from app.db.models import AUDIT_INSERT_ONLY, metadata
from app.db.pgtypes import CITEXT, VECTOR
from app.db.uuid7 import new_id


def test_citext_renders_the_extension_type() -> None:
    assert CITEXT().get_col_spec() == "CITEXT"


def test_vector_renders_dimension_and_equality() -> None:
    assert VECTOR(1024).get_col_spec() == "VECTOR(1024)"
    assert VECTOR(1024) == VECTOR(1024)
    assert VECTOR(1024) != VECTOR(768)
    assert hash(VECTOR(1024)) == hash(VECTOR(1024))
    with pytest.raises(ValueError, match="positive"):
        VECTOR(0)


def test_metadata_contains_exactly_the_c2_tables() -> None:
    assert set(metadata.tables) == {
        "users",
        "recovery_codes",
        "sessions",
        "preauth_tokens",
        "auth_throttle",
        "key_registry",
        "model_profiles",
        "system_prompts",
        "projects",
        "conversations",
        "conversation_keys",
        "messages",
        "message_chunks",
        "idempotency_keys",
        "files",
        "object_purge_queue",
        "attachments",
        "image_approvals",
        "pseudonym_map",
        "user_settings",
        "memory_items",
        "documents",
        "project_files",
        "doc_chunks",
        "usage_ledger",
        "egress_audit",
        "audit_log",
        "audit_checkpoints",
        "jobs",
        "pending_operations",
        "budget_state",
    }


def test_messages_has_no_idempotency_key_column() -> None:
    assert "idempotency_key" not in metadata.tables["messages"].columns
    assert "key" in metadata.tables["idempotency_keys"].columns


def test_constraint_names_follow_the_convention() -> None:
    users = metadata.tables["users"]
    assert users.constraints is not None
    names = {constraint.name for constraint in users.constraints}
    assert "users_pkey" in names
    assert "users_email_key" in names
    assert "ck_users_role" in names
    messages = metadata.tables["messages"]
    index_names = {index.name for index in messages.indexes}
    assert "uq_messages_root_branch" in index_names
    assert "fk_active_leaf" in {
        constraint.name for constraint in metadata.tables["conversations"].constraints
    }
    conversations = metadata.tables["conversations"]
    leaf_fk = next(
        constraint
        for constraint in conversations.constraints
        if constraint.name == "fk_active_leaf"
    )
    assert isinstance(leaf_fk, ForeignKeyConstraint)
    assert leaf_fk.deferrable is True


def test_hnsw_indexes_use_vector_cosine_ops() -> None:
    for table_name in ("memory_items", "doc_chunks"):
        index = next(
            item
            for item in metadata.tables[table_name].indexes
            if item.name == "ix_" + table_name + "_embedding"
        )
        assert index.dialect_options["postgresql"]["using"] == "hnsw"
        assert index.dialect_options["postgresql"]["ops"] == {"embedding": "vector_cosine_ops"}
        assert index.dialect_options["postgresql"]["with"] == {
            "m": 16,
            "ef_construction": 64,
        }


def test_audit_tables_are_insert_only() -> None:
    assert frozenset({"audit_log", "egress_audit", "audit_checkpoints"}) == AUDIT_INSERT_ONLY


def test_uuid7_ids_are_version_7_and_unique() -> None:
    ids = [new_id() for _ in range(1000)]
    assert all(value.version == 7 for value in ids)
    assert all(value.variant == uuid.RFC_4122 for value in ids)
    assert len(set(ids)) == len(ids)


def test_db_url_carries_user_and_database(tmp_path: Path) -> None:
    password_file = tmp_path / "db_password"
    secret_value = "secret-" + "value"  # built at runtime (S105), synthetic
    password_file.write_text(secret_value + "\n", encoding="utf-8")
    settings = Settings(env="test", db_password_file=password_file)
    url = db_url_for(settings, user=MIGRATION_USER)
    assert isinstance(url, URL)
    assert str(url).startswith("postgresql+asyncpg://pf_owner:")
    assert url.database == "pf"
    assert url.host == "postgres"
    # the password lives in the URL object (str() renders it as ***), never in logs
    assert url.password == secret_value


class _FakeTransaction:
    def __init__(self, session: _FakeSession) -> None:
        self._session = session

    async def __aenter__(self) -> None:
        self._session.in_tx = True

    async def __aexit__(self, exc_type: object, exc: object, tb: object) -> None:
        self._session.in_tx = False
        if exc_type is None:
            self._session.committed += 1
        else:
            self._session.rolled_back += 1


class _FakeSession:
    def __init__(self, in_tx: bool = False) -> None:
        self.in_tx = in_tx
        self.committed = 0
        self.rolled_back = 0

    def in_transaction(self) -> bool:
        return self.in_tx

    def begin(self) -> _FakeTransaction:
        return _FakeTransaction(self)


async def test_transaction_refuses_nesting() -> None:
    session: _FakeSession = _FakeSession(in_tx=True)
    with pytest.raises(tx.NestedTransactionError):
        async with tx.transaction(session):
            pass


async def test_transaction_commits_on_success_and_rolls_back_on_error() -> None:
    session: _FakeSession = _FakeSession()
    async with tx.transaction(session):
        assert session.in_tx
    assert session.committed == 1

    failing: _FakeSession = _FakeSession()

    async def _boom() -> None:
        async with tx.transaction(failing):
            msg = "boom"
            raise RuntimeError(msg)

    with pytest.raises(RuntimeError, match="boom"):
        await _boom()
    assert failing.rolled_back == 1
