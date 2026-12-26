"""pfctl export and import: dual control, a clean stdout and safe answers."""

from __future__ import annotations

import io
import uuid
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from app.cli.export import ExportContext, run_export_command
from app.cli.main import build_parser
from app.core.clock import FrozenClock
from app.services.operations.model import ExportParams, Kind
from tests.export.desk import IDENTITY, Desk, fill, new_desk
from tests.operations import test_dual_control as dual
from tests.operations.test_dual_control import RECIPIENT, USER

desk = dual.desk


@dataclass
class Console:
    office: dual.Desk
    data: Desk
    lines: list[str] = field(default_factory=list)
    target: io.BytesIO = field(default_factory=io.BytesIO)

    async def run(self, *argv: str, identity: bytes = IDENTITY) -> int:
        ctx = ExportContext(
            control=self.office.control,
            owner=self.data.user,
            exporter=self.data.exporter,
            importer=self.data.importer,
            target=self.target,
            source=io.BytesIO(identity),
            out=self.lines.append,
        )
        return await run_export_command(build_parser().parse_args(list(argv)), ctx)


@pytest.fixture
async def console(desk: dual.Desk, clock: FrozenClock, tmp_path: Path) -> Console:
    data = await new_desk(clock, tmp_path / "data")
    data.user = USER
    await fill(data)
    return Console(desk, data)


async def test_export_needs_its_operation_and_import_reads_it(
    console: Console, tmp_path: Path
) -> None:
    argv = ("export", "--recipient", RECIPIENT, "--operation")
    assert await console.run(*argv, str(uuid.uuid4())) == 1
    assert console.lines[-1] == "pfctl export: FAILED: NOT_FOUND"
    row = await console.office.authorized(Kind.FULL_EXPORT)
    other = ("export", "--recipient", "age1" + "p" * 58, "--operation", str(row.id))
    assert await console.run(*other) == 1
    assert console.lines[-1].endswith("PARAMS_MISMATCH")
    assert console.target.getvalue() == b""
    assert await console.run(*argv, str(row.id)) == 0
    archive = tmp_path / "x.age"
    archive.write_bytes(console.target.getvalue())
    assert console.lines[-1] == f"pfctl export: {archive.stat().st_size} bytes"
    assert await console.run(*argv, str(row.id)) == 1
    assert console.lines[-1].endswith("OPERATION_STATE")

    restore = ("import", "--archive", str(archive))
    assert await console.run(*restore, "--dry-run") == 0
    assert "conversations=1" in console.lines[-1]
    assert await console.run(*restore, identity=b"wrong") == 1
    assert console.lines[-1] == "pfctl import: FAILED: wrong key or damaged file"
    key = tmp_path / "identity"
    key.write_bytes(IDENTITY)
    assert await console.run(*restore, "--identity", str(key), identity=b"") == 0
    assert "added nothing; already there" in console.lines[-2]
    archive.write_bytes(b"x")
    assert await console.run(*restore) == 1
    archive.unlink()
    assert await console.run(*restore) == 1
    assert console.lines[-1].endswith("FileNotFoundError")


async def test_a_recipient_is_never_an_option(console: Console) -> None:
    row = await console.office.authorized(Kind.FULL_EXPORT)
    argv = ("export", "--operation", str(row.id), "--recipient", "AGE-PLUGIN-x")
    assert await console.run(*argv) == 1
    assert "do not fit" in console.lines[-1]
    assert ExportParams(recipient=RECIPIENT).recipient == RECIPIENT
