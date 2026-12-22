"""Catalogue of the encrypted columns and the re-encryption passes (D2, D3, C3).

ENCRYPTED_COLUMNS lists every *_enc column of C2 with the key columns that give
its AAD row_id (a test keeps it equal to the model metadata). Both passes use
SQLAlchemy Core on the model tables, so identifiers come from the metadata and
values are bound parameters (R-065); new values pass through SealedColumn.

- rekey (pfctl rekey): re-encrypt one column after its AAD location changed
  (column migration), keeping each row's DEK.
- reencrypt (pfctl keys rotate-dek): move rows from a retired DEK to the active
  key of the same family; reads keep working for every version meanwhile.

Phase 5 runs the passes from pfctl in one transaction per table; the jobs table
worker (Phase 12 D2) will run the same functions in batches.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Final

from sqlalchemy import Table, and_, select, update
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.crypto.aead import check_identifier
from app.core.crypto.columns import Sealed, composite_row_id
from app.core.crypto.registry import KeyService
from app.db.models import metadata


@dataclass(frozen=True)
class EncryptedColumnSpec:
    """One *_enc column: key columns (row_id) and an optional key_version column."""

    table: str
    column: str
    key_columns: tuple[str, ...]
    version_column: str | None = None

    def row_id(self, key_values: tuple[object, ...]) -> uuid.UUID:
        parent = key_values[0]
        if not isinstance(parent, uuid.UUID):
            msg = "the first key column must be a uuid"
            raise TypeError(msg)
        if len(key_values) == 1:
            return parent
        part = key_values[1]
        if not isinstance(part, int | str):
            msg = "the second key column must be int or str"
            raise TypeError(msg)
        return composite_row_id(parent, part)


ENCRYPTED_COLUMNS: Final[tuple[EncryptedColumnSpec, ...]] = (
    EncryptedColumnSpec("users", "totp_secret_enc", ("id",)),
    EncryptedColumnSpec("system_prompts", "content_enc", ("id",)),
    EncryptedColumnSpec("projects", "name_enc", ("id",)),
    EncryptedColumnSpec("projects", "instructions_enc", ("id",)),
    EncryptedColumnSpec("conversations", "title_enc", ("id",)),
    EncryptedColumnSpec("messages", "content_enc", ("id",), version_column="key_version"),
    EncryptedColumnSpec("message_chunks", "delta_enc", ("message_id", "seq")),
    EncryptedColumnSpec("files", "original_name_enc", ("id",)),
    EncryptedColumnSpec("files", "ocr_text_enc", ("id",)),
    EncryptedColumnSpec("pseudonym_map", "original_enc", ("conversation_id", "placeholder")),
    EncryptedColumnSpec("user_settings", "settings_enc", ("user_id",)),
    EncryptedColumnSpec("memory_items", "content_enc", ("id",)),
    EncryptedColumnSpec("documents", "title_enc", ("id",)),
    EncryptedColumnSpec("doc_chunks", "text_enc", ("id",)),
    EncryptedColumnSpec("jobs", "payload_enc", ("id",)),
)


def spec_for(table: str, column: str) -> EncryptedColumnSpec:
    """The catalogue entry of an encrypted column (ValueError if unknown)."""
    for spec in ENCRYPTED_COLUMNS:
        if spec.table == table and spec.column == column:
            return spec
    msg = "not an encrypted column of the schema"
    raise ValueError(msg)


@dataclass
class PassReport:
    """Rows looked at and rows (to be) rewritten, per table.column."""

    scanned: int = 0
    changed: int = 0
    per_column: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class RekeyRequest:
    """One pfctl rekey invocation (D2): the column and its previous AAD location."""

    table: str
    column: str
    from_table: str | None = None
    from_column: str | None = None
    dry_run: bool = False


@dataclass
class _PassRun:
    """Everything one re-encryption pass of a column needs besides the spec."""

    source: tuple[str, str]
    choose: Callable[[int], int | None]
    report: PassReport
    dry_run: bool = False


async def _rewrite(
    engine: AsyncEngine, keys: KeyService, spec: EncryptedColumnSpec, run: _PassRun
) -> None:
    table: Table = metadata.tables[spec.table]
    value_col = table.c[spec.column]
    key_cols = [table.c[name] for name in spec.key_columns]
    changed = 0
    async with engine.begin() as conn:
        result = await conn.execute(
            select(*key_cols, value_col).where(value_col.is_not(None)).with_for_update()
        )
        for row in result.all():
            run.report.scanned += 1
            key_values = tuple(row[: len(key_cols)])
            sealed = row[len(key_cols)]
            if not isinstance(sealed, Sealed):
                msg = "sealed column returned a non-Sealed value"
                raise TypeError(msg)
            target = run.choose(sealed.dek_id)
            if target is None:
                continue
            changed += 1
            if run.dry_run:
                continue
            row_id = spec.row_id(key_values)
            plaintext = keys.open(
                table=run.source[0], column=run.source[1], row_id=row_id, blob=sealed.blob
            )
            blob = await keys.seal(
                dek_id=target,
                table=spec.table,
                column=spec.column,
                row_id=row_id,
                plaintext=plaintext,
            )
            values: dict[str, object] = {spec.column: Sealed(blob)}
            if spec.version_column is not None:
                values[spec.version_column] = keys.key_version_of(target)
            condition = and_(
                *(col == value for col, value in zip(key_cols, key_values, strict=True))
            )
            await conn.execute(update(table).where(condition).values(values))
    run.report.changed += changed
    run.report.per_column[f"{spec.table}.{spec.column}"] = changed
    await keys.flush_counts(force=True)


async def rekey(engine: AsyncEngine, keys: KeyService, request: RekeyRequest) -> PassReport:
    """Re-encrypt table.column whose ciphertexts carry the AAD of from_table.from_column."""
    spec = spec_for(request.table, request.column)
    source = (
        check_identifier(request.from_table or request.table),
        check_identifier(request.from_column or request.column),
    )
    await keys.load_all_conversations()
    report = PassReport()
    await _rewrite(
        engine, keys, spec, _PassRun(source=source, choose=lambda dek_id: dek_id, report=report)
    )
    return report


async def reencrypt(
    engine: AsyncEngine,
    keys: KeyService,
    *,
    choose: Callable[[int], int | None] | None = None,
    dry_run: bool = False,
) -> PassReport:
    """Move every row whose DEK is retired to the active key of its family."""
    await keys.load_all_conversations()

    def to_active(dek_id: int) -> int | None:
        target = keys.reencrypt_target(dek_id)
        return None if target == dek_id else target

    report = PassReport()
    for spec in ENCRYPTED_COLUMNS:
        run = _PassRun(
            source=(spec.table, spec.column),
            choose=choose or to_active,
            report=report,
            dry_run=dry_run,
        )
        await _rewrite(engine, keys, spec, run)
    return report
