"""Retrieval, memory and purge on a real PostgreSQL with pgvector (Phase 13 D2 to D4, G33).

Run by `scripts/net.sh db`. The embedding model is the fake one; it runs in its real child
process and answers questions on its real socket.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import Column, func, insert, select, text, update

from app.core.clock import SystemClock
from app.core.crypto.columns import ColumnRef, EncryptedText, JSONValue
from app.core.crypto.registry import KeyService
from app.db.filestore import SqlDocumentStore, SqlFileStore, SqlJobQueue
from app.db.models import metadata
from app.db.ragstore import SqlRagStore
from app.db.uuid7 import new_id
from app.services.chat.service import SendRequest
from app.services.files.jobs import JobSender
from app.services.files.store import ChunkRecord, DocumentRecord, FileRecord
from app.services.rag.embedding import FAKE
from app.services.rag.index import IndexKeeper
from app.services.rag.lexical import Kind, Query
from app.services.rag.memory import MemoryService
from app.services.rag.retrieval import Asked
from app.services.rag.store import DenseQuery
from app.workers.embed import Embedder, QuestionServer
from app.workers.embedhost import EncoderHost
from app.workers.queue import JobContext
from chat_env import Env, running_env

BOILER = "The boiler valve in the cellar is replaced by Nordholm every four years."
TRAIN = "The night train to the coast leaves from platform nine."
CHUNKS = metadata.tables["doc_chunks"]
MEMORY = metadata.tables["memory_items"]


@dataclass
class Library:
    env: Env
    embedder: Embedder
    keys: KeyService
    user: uuid.UUID

    @property
    def store(self) -> SqlRagStore:
        return SqlRagStore(self.env.engine)

    @property
    def index(self) -> IndexKeeper:
        index = self.env.app.state.index
        assert isinstance(index, IndexKeeper)
        return index

    @property
    def memory(self) -> MemoryService:
        memory = self.env.app.state.memory
        assert isinstance(memory, MemoryService)
        return memory

    async def document(
        self,
        *texts: str,
        conversation: uuid.UUID | None = None,
        project: uuid.UUID | None = None,
    ) -> uuid.UUID:
        dek_id = self.keys.active_global()
        if conversation is not None:
            dek_id = await self.keys.conversation_dek(conversation)
        file_id, document_id = new_id(), new_id()
        await SqlFileStore(self.env.engine).insert_file(
            FileRecord(
                id=file_id,
                user_id=self.user,
                key_scope="user_global" if conversation is None else "conversation",
                conversation_id=conversation,
                object_key=f"c/{file_id}",
                sha256=bytes(32),
                mime="text/plain",
                size=1,
                original_name_enc=None,
                scan_status="CLEAN",
                scan_engine="sandbox-only",
                parse_status="COMPLETED",
                ocr_text_enc=None,
                derived_from=None,
                created_at=SystemClock().now(),
            )
        )
        title = ColumnRef("documents", "title_enc", document_id, dek_id)
        documents = SqlDocumentStore(self.env.engine)
        await documents.insert_document(
            DocumentRecord(
                document_id,
                self.user,
                file_id,
                await EncryptedText.seal(self.keys, title, "manual.txt"),
                "PAGE:0",
            )
        )
        rows = []
        for idx, part in enumerate(texts):
            key = new_id()
            ref = ColumnRef("doc_chunks", "text_enc", key, dek_id)
            sealed = await EncryptedText.seal(self.keys, ref, part)
            rows.append(ChunkRecord(key, document_id, idx, sealed, {"page": idx + 1}))
        assert await documents.add_chunks(document_id, rows, "PAGE:0", "READY")
        if project is not None:
            link = {"project_id": project, "document_id": document_id}
            async with self.env.engine.begin() as conn:
                await conn.execute(insert(metadata.tables["project_files"]).values(link))
        return document_id

    async def project(self) -> uuid.UUID:
        project_id = new_id()
        ref = ColumnRef("projects", "name_enc", project_id, self.keys.active_global())
        values = {
            "id": project_id,
            "user_id": self.user,
            "name_enc": await EncryptedText.seal(self.keys, ref, "project"),
        }
        async with self.env.engine.begin() as conn:
            await conn.execute(insert(metadata.tables["projects"]).values(values))
        return project_id

    async def embed(self, payload: dict[str, JSONValue]) -> None:
        context = JobContext(
            job_id=new_id(),
            payload=payload,
            files=SqlFileStore(self.env.engine),
            queue=SqlJobQueue(self.env.engine),
            keys=self.keys,
            clock=SystemClock(),
            new_id=new_id,
        )
        await self.embedder.embed(context)

    async def find(
        self, question: str, project: uuid.UUID | None = None, chat: uuid.UUID | None = None
    ) -> list[str]:
        retriever = self.env.chat._parts.retriever
        assert retriever is not None
        asked = Asked(self.user, chat or new_id(), project, question)
        return [source.text for source in await retriever.find(asked)]


@pytest_asyncio.fixture
async def library(tmp_path: Path) -> AsyncIterator[Library]:
    if "PF_CHAT_TEST_DB" not in os.environ:
        pytest.fail("tests/chat needs PF_CHAT_TEST_DB (run via scripts/net.sh db)")
    host = EncoderHost(FAKE.name, tmp_path)
    server = QuestionServer(host, tmp_path / "embed.sock")
    await server.start()
    async with running_env(tmp_path, embedding="fake-1024") as env:
        keys = env.app.state.key_manager.keys
        embedder = Embedder(host, SqlRagStore(env.engine))
        yield Library(env, embedder, keys, (await env.user()).id)
    await server.stop()
    await host.close()


async def count(env: Env, column: Column[object]) -> object:
    async with env.engine.connect() as conn:
        return (await conn.execute(select(func.count(column)))).scalar_one()


async def test_vectors_are_stored_with_their_model_and_found(library: Library) -> None:
    document = await library.document(TRAIN, BOILER)
    assert await library.store.stale_documents(FAKE.name, 10) == [document]
    await library.embed({"document_id": str(document)})
    assert await library.store.stale_documents(FAKE.name, 10) == []
    assert await count(library.env, CHUNKS.c.embedding) == 2
    assert await library.find("who replaces the boiler valve?") == [BOILER]
    # A row with the vector of another model is not compared, and is embedded again.
    async with library.env.engine.begin() as conn:
        await conn.execute(update(CHUNKS).values(embedding_model="older-model"))
    assert await library.store.stale_documents(FAKE.name, 10) == [document]
    await library.embed({"document_id": str(document)})
    assert await library.store.stale_documents(FAKE.name, 10) == []


async def test_the_scope_of_projects_and_conversations(library: Library) -> None:
    chats = library.env.chat.conversations
    chat = (
        await chats.create(library.user, title=None, sensitivity="PUBLIC", profile_id=None)
    ).row.id
    project = await library.project()
    free = await library.document("boiler valve free")
    inside = await library.document("boiler valve inside", project=project)
    own = await library.document(*["boiler valve own"] * 9, conversation=chat)
    for document in (free, inside, own):
        await library.embed({"document_id": str(document)})
    assert await library.find("boiler valve") == ["boiler valve free"]
    assert await library.find("boiler valve", project) == ["boiler valve inside"]
    assert set(await library.find("boiler valve", None, chat)) == {
        "boiler valve free",
        "boiler valve own",
    }


async def test_a_deleted_document_or_note_is_gone_at_once(library: Library) -> None:
    document = await library.document(BOILER)
    await library.embed({"document_id": str(document)})
    note = await library.memory.create(library.user, "The boiler valve makes a noise at night")
    await library.embed({})
    assert await count(library.env, MEMORY.c.embedding) == 1
    assert len(await library.find("boiler valve")) == 2
    file_id = await library.env.scalar("SELECT file_id FROM documents")
    assert isinstance(file_id, uuid.UUID)
    assert await SqlFileStore(library.env.engine).delete_file(file_id)
    await library.index.forget(document)
    await library.memory.delete(library.user, note.row.id)
    everything = Query("boiler valve", library.user, tuple(Kind), 10)
    assert await library.index.search(everything) == []
    assert (await count(library.env, CHUNKS.c.id), await count(library.env, MEMORY.c.id)) == (0, 0)
    assert await library.find("boiler valve") == []


async def test_a_purged_conversation_leaves_the_search(library: Library) -> None:
    """G33, step 4: the words of a purged conversation are not in the index any more."""
    chat, user = library.env.chat, library.user
    view = await chat.conversations.create(
        user, title="Zeppelin", sensitivity="PUBLIC", profile_id=None
    )
    request = SendRequest(key=f"key-{new_id()}", content="a zeppelin over the lake")
    async for _ in (await chat.send(user, view.row.id, request)).frames():
        pass
    document = await library.document("zeppelin blueprint", conversation=view.row.id)
    await library.index.refresh()
    assert {hit.message_id is None for hit in await chat.conversations.search(user, "zepp")} == {
        True,
        False,
    }
    await chat.purge_conversation(user, view.row.id, user)
    assert await chat.conversations.search(user, "zeppelin") == []
    assert document not in library.index._lexical.groups()
    assert len(library.index) == 0


async def test_the_search_uses_the_vector_index_also_with_filters(library: Library) -> None:
    """More rows of other documents are nearer than the only one in the scope."""
    noise = await library.document(*[f"boiler valve {number}" for number in range(60)])
    wanted = await library.document("boiler valve in the cellar of the old mill")
    for _ in range(2):
        await library.embed({"document_id": str(noise)})
    await library.embed({"document_id": str(wanted)})
    retriever = library.env.chat._parts.retriever
    assert retriever is not None
    assert retriever.questions is not None
    vector = await retriever.questions.vector("boiler valve")
    assert vector is not None
    query = DenseQuery(library.user, FAKE.name, vector, [wanted], 5)
    assert len(await library.store.near_chunks(query)) == 1
    async with library.env.engine.connect() as conn:
        names = (await conn.execute(text("SELECT indexname FROM pg_indexes"))).scalars().all()
    assert "ix_doc_chunks_embedding" in names


async def test_memory_jobs_wake_the_worker(library: Library) -> None:
    await library.memory.create(library.user, "I drink tea")
    queue = SqlJobQueue(library.env.engine)
    assert await queue.queue_depth(("document.embed",)) == 1
    sender = JobSender(queue, library.keys, SystemClock(), new_id)
    await sender.send("vectors.refresh", {})
    assert await queue.queue_depth(("vectors.refresh",)) == 1
