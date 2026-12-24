"""A project service over in-memory stores; the worker is played by the test."""

from __future__ import annotations

import io
import uuid
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from app.core.clock import Clock
from app.core.crypto.registry import KeyService
from app.services.files.service import FileParts, FileService
from app.services.files.vault import Vault
from app.services.privacy.redaction import Redactor
from app.services.projects.service import ProjectParts, ProjectService
from app.services.rag.index import IndexKeeper
from tests.chat.fakes import MemoryChatStore
from tests.files.fakes import MemoryDocumentStore, MemoryFileStore, MemoryJobQueue
from tests.projects.fakes import MemoryProjectStore
from tests.rag.fakes import MemoryRagStore
from tests.usage.fakes import MemoryProfileStore


def repository() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as target:
        target.writestr("app.py", "x = 1")
    return buffer.getvalue()


@dataclass
class ProjectDesk:
    keys: KeyService
    clock: Clock
    root: Path
    chat: MemoryChatStore
    profiles: MemoryProfileStore
    redactor: Redactor
    rag: MemoryRagStore
    index: IndexKeeper
    files: MemoryFileStore = field(default_factory=MemoryFileStore)
    documents: MemoryDocumentStore = field(default_factory=MemoryDocumentStore)
    queue: MemoryJobQueue = field(default_factory=MemoryJobQueue)
    mime: str = "text/plain"

    def __post_init__(self) -> None:
        self.store = MemoryProjectStore(self.chat, self.files, self.documents)
        self.file_service = FileService(
            FileParts(
                store=self.files,
                queue=self.queue,
                keys=self.keys,
                vault=Vault(self.root, self.keys),
                clock=self.clock,
                new_id=uuid.uuid4,
                detector=lambda _: self.mime,
            )
        )
        self.service = ProjectService(
            ProjectParts(
                store=self.store,
                documents=self.documents,
                files=self.file_service,
                profiles=self.profiles,
                index=self.index,
                keys=self.keys,
                redactor=self.redactor,
                clock=self.clock,
                new_id=uuid.uuid4,
            )
        )
