"""The check after a restore: everything opens, or it says what kind does not."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, replace
from pathlib import Path

import pytest

from app.cli.main import build_parser
from app.cli.restore import run_restore_command
from app.core.clock import FrozenClock
from app.services.files.store import FileRecord
from app.services.restorecheck import RestoreCheck
from tests.export.desk import Content, Desk, fill, new_desk


@dataclass
class Samples:
    desk: Desk

    async def conversations(self, limit: int) -> list[tuple[uuid.UUID, uuid.UUID]]:
        return [(row.user_id, row.id) for row in self.desk.chat.rows.values()][:limit]

    async def files(self, limit: int) -> list[FileRecord]:
        return list(self.desk.files.rows.values())[:limit]


@dataclass
class Restored:
    desk: Desk
    content: Content

    async def check(self) -> tuple[int, str]:
        desk, lines = self.desk, list[str]()
        check = RestoreCheck(Samples(desk), desk.chat, desk.rag, desk.keys, desk.vault)
        args = build_parser().parse_args(["restore-check", "--samples", "10"])
        return await run_restore_command(args, check, lines.append), lines[-1]


@pytest.fixture
async def restored(clock: FrozenClock, tmp_path: Path) -> Restored:
    desk = await new_desk(clock, tmp_path / "data")
    return Restored(desk, await fill(desk))


async def test_a_whole_installation(restored: Restored) -> None:
    code, line = await restored.check()
    result = json.loads(line)
    assert code == 0
    assert (result["conversations"], result["messages"], result["files"]) == (1, 4, 2)
    assert result["index_entries"] > 0


async def test_a_lost_file(restored: Restored) -> None:
    row = restored.desk.files.rows[restored.content.attachment]
    restored.desk.vault.remove(row.object_key)
    assert await restored.check() == (
        1,
        "pfctl restore-check: FAILED: a file is missing or cannot be decrypted",
    )


async def test_a_file_with_another_content(restored: Restored) -> None:
    rows, key = restored.desk.files.rows, restored.content.attachment
    rows[key] = replace(rows[key], sha256=b"x" * 32)
    code, line = await restored.check()
    assert (code, line.endswith("a file has another content")) == (1, True)


async def test_a_message_of_another_row(restored: Restored) -> None:
    rows, ids = restored.desk.chat.message_rows, restored.content.messages
    rows[ids[0]] = replace(rows[ids[0]], content_enc=rows[ids[1]].content_enc)
    code, line = await restored.check()
    assert (code, line.endswith("a conversation cannot be decrypted")) == (1, True)
