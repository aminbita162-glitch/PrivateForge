"""The format of an export: every damage is found, and nothing in an archive is trusted."""

from __future__ import annotations

import hashlib
import io
import tarfile
import uuid
from datetime import UTC, datetime

import pytest

from app.services.export import archive
from app.services.export.archive import (
    ArchiveError,
    ConversationDoc,
    EndDoc,
    FileDoc,
    ManifestDoc,
    MessageDoc,
    parse_bytes,
)

NOW = datetime(2026, 1, 1, tzinfo=UTC)
FILE = uuid.UUID(int=7)
FIRST, SECOND, OTHER = (uuid.UUID(int=number) for number in (1, 2, 3))
START = archive.document(archive.MANIFEST, ManifestDoc(created_at=NOW))
END = archive.document(archive.END, EndDoc())


def message(key: uuid.UUID, parent: uuid.UUID | None, text: str, branch: int = 0) -> MessageDoc:
    return MessageDoc.model_validate(
        {
            "id": key,
            "parent_id": parent,
            "branch_index": branch,
            "role": "user",
            "content": text,
            "status": "COMPLETED",
            "error_code": None,
            "tokens_in": None,
            "tokens_out": None,
            "cost_usd": None,
            "created_at": NOW,
            "completed_at": None,
            "attachments": [FILE] if parent is None else [],
        }
    )


def conversation(leaf: uuid.UUID | None = SECOND) -> ConversationDoc:
    digest = hashlib.sha256(b"bytes").hexdigest()
    return ConversationDoc(
        id=uuid.UUID(int=9),
        title="Falcon",
        sensitivity="SENSITIVE",
        project_id=None,
        pinned=False,
        archived=False,
        active_leaf_id=leaf,
        created_at=NOW,
        updated_at=NOW,
        messages=(
            message(FIRST, None, "one"),
            message(SECOND, FIRST, "two"),
            message(OTHER, FIRST, "three", 1),
        ),
        files=(FileDoc(id=FILE, name="plan.txt", mime="text/plain", size=5, sha256=digest),),
    )


def whole(*members: bytes, end: EndDoc | None = None) -> bytes:
    counted = end or EndDoc(conversations=1, messages=3, files=1)
    return START + b"".join(members) + archive.document(archive.END, counted) + archive.trailer()


GOOD = whole(archive.conversation(conversation()), archive.file(FILE, b"bytes"))


def test_a_whole_archive_and_what_tar_says_about_it() -> None:
    items = parse_bytes(GOOD)
    assert [type(item).__name__ for item in items] == [
        "ManifestDoc",
        "ConversationDoc",
        "FileBytes",
        "EndDoc",
    ]
    assert items[1] == conversation()
    with tarfile.open(fileobj=io.BytesIO(GOOD)) as tar:
        assert tar.getnames()[2] == f"conversations/{uuid.UUID(int=9)}.md"


def test_markdown_shows_the_active_branch() -> None:
    text = archive.markdown(conversation())
    assert text.index("one") < text.index("two")
    assert "three" not in text
    assert "1 more messages are in" in text
    assert "File: plan.txt" in text
    assert "three" in archive.markdown(conversation(leaf=None))


def test_a_lost_file_is_named_at_the_end() -> None:
    end = EndDoc(conversations=1, messages=3, missing=(FILE,))
    assert parse_bytes(whole(archive.conversation(conversation()), end=end))[-1] == end


CONVERSATION = archive.conversation(conversation())
DAMAGED = {
    "nothing": b"",
    "no tar": b"x" * 2000,
    "no end": START + CONVERSATION + archive.file(FILE, b"bytes") + archive.trailer(),
    "cut": GOOD[: len(GOOD) // 2],
    "no manifest": END + archive.trailer(),
    "two manifests": START + START + END + archive.trailer(),
    "after the end": START + END + CONVERSATION + archive.trailer(),
    "wrong count": whole(CONVERSATION, archive.file(FILE, b"bytes"), end=EndDoc()),
    "file is missing": whole(CONVERSATION, end=EndDoc(conversations=1, messages=3)),
    "other bytes": whole(CONVERSATION, archive.file(FILE, b"BYTES")),
    "unknown file": whole(archive.file(uuid.UUID(int=8), b"bytes"), end=EndDoc(files=1)),
    "path": whole(archive.member("../../etc/passwd", b"x"), end=EndDoc()),
    "not json": whole(archive.member(archive.PROJECTS, b"x"), end=EndDoc()),
    "extra field": whole(archive.member(archive.MEMORY, b'[{"id": 1}]'), end=EndDoc()),
    "two ids": whole(
        archive.member(
            f"conversations/{uuid.UUID(int=5)}.json", conversation().model_dump_json().encode()
        ),
        end=EndDoc(conversations=1, messages=3),
    ),
}


@pytest.mark.parametrize("name", DAMAGED)
def test_damage_is_found(name: str) -> None:
    with pytest.raises(ArchiveError):
        parse_bytes(DAMAGED[name])


def test_links_and_huge_members_are_refused() -> None:
    link = tarfile.TarInfo(f"files/{FILE}")
    link.type, link.linkname = tarfile.SYMTYPE, "/etc/passwd"
    huge = tarfile.TarInfo(f"files/{FILE}")
    huge.size = 26 * 1024 * 1024
    for info in (link, huge):
        with pytest.raises(ArchiveError):
            parse_bytes(START + info.tobuf(tarfile.USTAR_FORMAT) + archive.trailer())
