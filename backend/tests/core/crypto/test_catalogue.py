"""The encrypted-column catalogue matches the model metadata (D3, C2).

Every *_enc column of the schema must be listed with the key columns that give
its AAD row_id, and the AAD concatenation ver||table||column must be unambiguous
for the catalogue entries.
"""

from __future__ import annotations

import uuid

import pytest

from app.core.crypto.aead import Location, build_aad
from app.core.crypto.columns import composite_row_id
from app.db.encrypted import ENCRYPTED_COLUMNS, spec_for
from app.db.models import metadata


def _encrypted_columns() -> set[tuple[str, str]]:
    found: set[tuple[str, str]] = set()
    for table in metadata.tables.values():
        for column in table.columns:
            if column.name.endswith("_enc"):
                found.add((table.name, column.name))
    return found


def test_catalogue_lists_every_enc_column_exactly() -> None:
    listed = {(spec.table, spec.column) for spec in ENCRYPTED_COLUMNS}
    assert listed == _encrypted_columns()
    assert len(listed) == len(ENCRYPTED_COLUMNS)  # no duplicates


def test_catalogue_key_columns_exist_in_metadata() -> None:
    for spec in ENCRYPTED_COLUMNS:
        table = metadata.tables[spec.table]
        for name in spec.key_columns:
            assert name in table.c
        assert spec.column in table.c
        if spec.version_column is not None:
            assert spec.version_column in table.c


def test_row_id_uses_the_primary_key_shape() -> None:
    for spec in ENCRYPTED_COLUMNS:
        table = metadata.tables[spec.table]
        primary = {column.name for column in table.primary_key}
        if len(spec.key_columns) == 1:
            assert spec.key_columns[0] in primary
            row_id = spec.row_id((uuid.uuid4(),))
            assert isinstance(row_id, uuid.UUID)
        else:
            # composite keys: parent uuid plus one int or str part
            parent = uuid.uuid4()
            row_id = spec.row_id((parent, 3))
            assert row_id == composite_row_id(parent, 3)


def test_row_id_rejects_wrong_key_shapes() -> None:
    spec = spec_for("message_chunks", "delta_enc")
    with pytest.raises(TypeError, match="uuid"):
        spec.row_id(("not-a-uuid", 1))
    with pytest.raises(TypeError, match="int or str"):
        spec.row_id((uuid.uuid4(), 1.5))


def test_aad_prefix_is_unambiguous_across_columns() -> None:
    """No two catalogue locations share the ver||table||column AAD prefix."""
    row = uuid.uuid4()
    prefixes = [
        build_aad(Location(table=spec.table, column=spec.column, row_id=row), 1)
        for spec in ENCRYPTED_COLUMNS
    ]
    assert len(set(prefixes)) == len(prefixes)


def test_spec_for_rejects_unknown_columns() -> None:
    assert spec_for("messages", "content_enc").table == "messages"
    with pytest.raises(ValueError, match="not an encrypted column"):
        spec_for("messages", "status")
    with pytest.raises(ValueError, match="not an encrypted column"):
        spec_for("no_such_table", "content_enc")
