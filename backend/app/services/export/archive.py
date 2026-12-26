"""Format of an export (Phase 16 D4): a tar stream that only ever exists encrypted.

    manifest.json              format and version, always first
    projects.json, memory.json, documents.json
    conversations/<id>.json    everything about one conversation
    conversations/<id>.md      the same for reading; an import ignores it
    files/<id>                 bytes, after the document or conversation that names them
    end.json                   counts and the files that could not be read, always last

Every member is checked against these models. An archive is encrypted but not signed: anybody who
knows the public key could write one, so nothing in it is trusted.
"""

from __future__ import annotations

import hashlib
import re
import tarfile
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from io import BytesIO
from typing import IO, Final, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from app.services.chat.states import Status
from app.services.files.validate import DOCUMENT_MAX_BYTES

FORMAT: Final = "privateforge-export"
VERSION: Final = 1
MANIFEST: Final = "manifest.json"
PROJECTS: Final = "projects.json"
MEMORY: Final = "memory.json"
DOCUMENTS: Final = "documents.json"
END: Final = "end.json"
#: One conversation or one list; far above anything a person writes.
_JSON_MAX: Final = 256 * 1024 * 1024
_ID: Final = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
_CONVERSATION: Final = re.compile(rf"conversations/({_ID})\.(json|md)")
_FILE: Final = re.compile(rf"files/({_ID})")

type Level = Literal["PUBLIC", "SENSITIVE", "LOCAL_ONLY"]


class ArchiveError(ValueError):
    """The archive is damaged, incomplete or no export; never repeats its content."""


class _Doc(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ManifestDoc(_Doc):
    format: Literal["privateforge-export"] = FORMAT
    version: Literal[1] = VERSION
    created_at: AwareDatetime


class ProjectDoc(_Doc):
    id: uuid.UUID
    name: str = Field(repr=False)
    instructions: str | None = Field(repr=False)
    default_sensitivity: Level
    created_at: AwareDatetime


class MemoryDoc(_Doc):
    id: uuid.UUID
    content: str = Field(repr=False)
    enabled: bool
    created_at: AwareDatetime


class FileDoc(_Doc):
    id: uuid.UUID
    name: str = Field(repr=False)
    mime: str
    size: int = Field(ge=1, le=DOCUMENT_MAX_BYTES)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class DocumentDoc(_Doc):
    id: uuid.UUID
    title: str = Field(repr=False)
    project_id: uuid.UUID | None
    file: FileDoc


class MessageDoc(_Doc):
    id: uuid.UUID
    parent_id: uuid.UUID | None
    branch_index: int = Field(ge=0)
    role: Literal["user", "assistant", "system", "tool"]
    content: str = Field(repr=False)
    status: Status
    error_code: str | None
    tokens_in: int | None
    tokens_out: int | None
    cost_usd: Decimal | None
    created_at: AwareDatetime
    completed_at: AwareDatetime | None
    #: Ids of the files that belong to the message.
    attachments: tuple[uuid.UUID, ...] = ()


class ConversationDoc(_Doc):
    id: uuid.UUID
    title: str | None = Field(repr=False)
    sensitivity: Level
    project_id: uuid.UUID | None
    pinned: bool
    archived: bool
    active_leaf_id: uuid.UUID | None
    created_at: AwareDatetime
    updated_at: AwareDatetime
    messages: tuple[MessageDoc, ...]
    files: tuple[FileDoc, ...]


class EndDoc(_Doc):
    projects: int = 0
    memory: int = 0
    documents: int = 0
    conversations: int = 0
    messages: int = 0
    files: int = 0
    #: Files whose bytes could not be read any more.
    missing: tuple[uuid.UUID, ...] = ()


@dataclass(frozen=True)
class FileBytes:
    id: uuid.UUID
    content: bytes = field(repr=False)


type Item = (
    ManifestDoc
    | list[ProjectDoc]
    | list[MemoryDoc]
    | list[DocumentDoc]
    | ConversationDoc
    | FileBytes
    | EndDoc
)

_LISTS: Final[dict[str, TypeAdapter[list[ProjectDoc] | list[MemoryDoc] | list[DocumentDoc]]]] = {
    PROJECTS: TypeAdapter(list[ProjectDoc]),
    MEMORY: TypeAdapter(list[MemoryDoc]),
    DOCUMENTS: TypeAdapter(list[DocumentDoc]),
}


# -- writing -------------------------------------------------------------------


def member(name: str, content: bytes) -> bytes:
    """One tar member: header, content and padding."""
    info = tarfile.TarInfo(name)
    info.size, info.mode = len(content), 0o600
    padding = -len(content) % tarfile.BLOCKSIZE
    return info.tobuf(tarfile.USTAR_FORMAT) + content + b"\0" * padding


def trailer() -> bytes:
    return b"\0" * (2 * tarfile.BLOCKSIZE)


def lists(name: str, items: list[ProjectDoc] | list[MemoryDoc] | list[DocumentDoc]) -> bytes:
    return member(name, _LISTS[name].dump_json(items, indent=1))


def document(name: str, doc: ManifestDoc | EndDoc) -> bytes:
    return member(name, doc.model_dump_json(indent=1).encode("utf-8"))


def conversation(doc: ConversationDoc) -> bytes:
    name = f"conversations/{doc.id}"
    content = doc.model_dump_json(indent=1).encode("utf-8")
    return member(f"{name}.json", content) + member(f"{name}.md", markdown(doc).encode("utf-8"))


def file(file_id: uuid.UUID, content: bytes) -> bytes:
    return member(f"files/{file_id}", content)


def _branch(doc: ConversationDoc) -> list[MessageDoc]:
    """From the first message to the active one; everything when there is no active one."""
    known = {message.id: message for message in doc.messages}
    path: list[MessageDoc] = []
    at = doc.active_leaf_id
    while at in known and len(path) < len(known):
        path.append(known[at])
        at = known[at].parent_id
    return path[::-1] or list(doc.messages)


def _time(value: datetime) -> str:
    return f"{value:%Y-%m-%d %H:%M} UTC"


def markdown(doc: ConversationDoc) -> str:
    """The active branch, for people."""
    shown = _branch(doc)
    names = {item.id: item.name for item in doc.files}
    lines = [
        f"# {doc.title or doc.id}",
        "",
        f"{_time(doc.created_at)}, {doc.sensitivity}",
    ]
    if len(shown) < len(doc.messages):
        lines += ["", f"{len(doc.messages) - len(shown)} more messages are in {doc.id}.json."]
    for message in shown:
        lines += ["", f"## {message.role}, {_time(message.created_at)}", "", message.content]
        lines += [
            f"\nFile: {names[item]} ({item})" for item in message.attachments if item in names
        ]
    return "\n".join(lines) + "\n"


# -- reading -------------------------------------------------------------------


def _parse(name: str, content: bytes) -> Item | None:
    """None for what is only there for people."""
    try:
        if name == MANIFEST:
            return ManifestDoc.model_validate_json(content)
        if name == END:
            return EndDoc.model_validate_json(content)
        if name in _LISTS:
            return _LISTS[name].validate_json(content)
        if found := _FILE.fullmatch(name):
            return FileBytes(uuid.UUID(found[1]), content)
        found = _CONVERSATION.fullmatch(name)
        if found is None:
            raise ArchiveError("unknown member")
        if found[2] == "md":
            return None
        doc = ConversationDoc.model_validate_json(content)
        if str(doc.id) != found[1]:
            raise ArchiveError("a conversation has two ids")
    except ValidationError:
        raise ArchiveError("a member does not have the expected form") from None
    return doc


def _members(stream: IO[bytes]) -> Iterator[tuple[str, bytes]]:
    try:
        with tarfile.open(fileobj=stream, mode="r|") as tar:
            for info in tar:
                limit = DOCUMENT_MAX_BYTES if info.name.startswith("files/") else _JSON_MAX
                if not info.isreg() or info.size > limit:
                    raise ArchiveError("unexpected kind or size of a member")
                source = tar.extractfile(info)
                yield info.name, b"" if source is None else source.read()
    except (tarfile.TarError, EOFError, OSError):
        raise ArchiveError("damaged or incomplete") from None


def read(stream: IO[bytes]) -> Iterator[Item]:
    """Every item in its order. An item that was given out is well-formed; only the end of the
    iteration says that nothing is missing."""
    seen = EndDoc()
    listed: dict[uuid.UUID, FileDoc] = {}
    end: EndDoc | None = None
    for position, (name, content) in enumerate(_members(stream)):
        if (position == 0) != (name == MANIFEST) or end is not None:
            raise ArchiveError("a member is at the wrong place")
        item = _parse(name, content)
        if item is None:
            continue
        if isinstance(item, EndDoc):
            end = item
        elif isinstance(item, FileBytes):
            wanted = listed.pop(item.id, None)
            digest = hashlib.sha256(item.content).hexdigest()
            if wanted is None or digest != wanted.sha256:
                raise ArchiveError("a file does not fit its description")
            seen = seen.model_copy(update={"files": seen.files + 1})
        else:
            seen = _count(seen, item)
            listed |= {entry.id: entry for entry in _files(item)}
        yield item
    if end is None or end.model_copy(update={"missing": ()}) != seen:
        raise ArchiveError("incomplete")
    if set(listed) != set(end.missing):
        raise ArchiveError("a file is missing")


def _files(item: Item) -> list[FileDoc]:
    if isinstance(item, ConversationDoc):
        return list(item.files)
    if isinstance(item, list):
        return [entry.file for entry in item if isinstance(entry, DocumentDoc)]
    return []


def _count(seen: EndDoc, item: Item) -> EndDoc:
    if isinstance(item, ConversationDoc):
        counts = {
            "conversations": seen.conversations + 1,
            "messages": seen.messages + len(item.messages),
        }
        return seen.model_copy(update=counts)
    if isinstance(item, list) and item:
        kinds = {ProjectDoc: "projects", MemoryDoc: "memory", DocumentDoc: "documents"}
        name = kinds[type(item[0])]
        return seen.model_copy(update={name: getattr(seen, name) + len(item)})
    return seen


def parse_bytes(content: bytes) -> list[Item]:
    """The whole archive from memory (tests)."""
    return list(read(BytesIO(content)))
