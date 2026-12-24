"""Embedding (Phase 13 D1): vectors, the child process, the jobs and the socket for questions."""

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import AsyncIterator, Sequence
from pathlib import Path

import pytest

from app.core.clock import FrozenClock
from app.core.crypto.columns import ColumnRef, EncryptedText, JSONValue
from app.core.crypto.registry import KeyService
from app.services.files.store import JOB_EMBED, JOB_REFRESH
from app.services.rag.embedding import (
    BGE_M3,
    DIMENSION,
    FAKE,
    VECTOR_BYTES,
    EmbeddingModel,
    literal,
    pack,
    unpack,
)
from app.services.rag.questions import SocketQuestions
from app.services.rag.store import SealedText
from app.workers.embed import PER_JOB, Embedder, QuestionServer, alone
from app.workers.embedhost import EncoderBusyError, EncoderError, EncoderHost
from app.workers.encoder import FakeEncoder, load
from app.workers.queue import JobContext, RetryableJobError
from tests.core.crypto.fakes import MemoryKeyStore
from tests.files.fakes import MemoryFileStore, MemoryJobQueue
from tests.rag.fakes import MemoryVectorStore


def similarity(one: str, other: str) -> float:
    first, second = (unpack(raw) for raw in FakeEncoder().encode([one, other], question=False))
    return sum(a * b for a, b in zip(first, second, strict=True))


def test_fake_vectors_have_the_size_of_the_schema_and_compare_by_words() -> None:
    vector = FakeEncoder().encode(["the boiler valve"], question=True)[0]
    assert len(vector) == VECTOR_BYTES
    assert len(unpack(vector)) == DIMENSION
    assert literal(vector).count(",") == DIMENSION - 1
    assert similarity("boiler valve", "valve of the boiler") > 0.9
    assert similarity("boiler valve", "summer holiday") < FAKE.minimum
    assert len(FakeEncoder().encode([""], question=True)[0]) == VECTOR_BYTES


@pytest.mark.parametrize("raw", [b"", bytes(VECTOR_BYTES), pack([2.0, *[0.0] * (DIMENSION - 1)])])
def test_only_unit_vectors_of_the_right_size_are_accepted(raw: bytes) -> None:
    with pytest.raises(ValueError, match="a vector"):
        unpack(raw)


def test_a_real_model_needs_its_directory() -> None:
    with pytest.raises(ValueError, match="directory"):
        load(BGE_M3.name, None)


# -- the child process ---------------------------------------------------------


@pytest.fixture
async def host(tmp_path: Path) -> AsyncIterator[EncoderHost]:
    found = EncoderHost(FAKE.name, tmp_path)
    yield found
    await found.close()


async def test_the_child_answers_until_it_is_paused_and_starts_again(host: EncoderHost) -> None:
    texts = ["one", "two words"]
    expected = FakeEncoder().encode(texts, question=False)
    assert await host.encode(texts) == expected
    async with host.paused():
        with pytest.raises(EncoderBusyError):
            await host.encode(texts)
    assert await host.encode(texts) == expected


async def test_a_model_without_files_is_not_available_and_fails_cleanly(tmp_path: Path) -> None:
    host = EncoderHost(BGE_M3.name, tmp_path)
    assert not host.available
    with pytest.raises(EncoderError):
        await host.encode(["text"])


# -- jobs ----------------------------------------------------------------------


class StubHost(EncoderHost):
    """The same interface without a process."""

    def __init__(self, model: EmbeddingModel = FAKE) -> None:
        super().__init__(model.name, Path("/nonexistent"))
        self.present = True
        self.broken = False

    @property
    def available(self) -> bool:
        return self.present

    async def encode(self, texts: Sequence[str], *, question: bool = False) -> list[bytes]:
        if self.broken:
            raise EncoderError
        return FakeEncoder().encode(texts, question=question)


@pytest.fixture
async def keys() -> AsyncIterator[KeyService]:
    service = KeyService(MemoryKeyStore())
    kek = os.urandom(32)
    await service.initialize(kek)
    await service.unlock(bytearray(kek))
    yield service
    service.lock()


async def sealed(keys: KeyService, table: str, column: str, text: str) -> SealedText:
    row_id = uuid.uuid4()
    ref = ColumnRef(table, column, row_id, keys.active_global())
    return SealedText(row_id, await EncryptedText.seal(keys, ref, text))


class Jobs:
    def __init__(self, keys: KeyService, clock: FrozenClock) -> None:
        self.keys, self.clock = keys, clock
        self.queue = MemoryJobQueue()
        self.vectors = MemoryVectorStore()
        self.host = StubHost()
        self.embedder = Embedder(self.host, self.vectors)

    async def run(self, kind: str, payload: dict[str, JSONValue]) -> None:
        context = JobContext(
            job_id=uuid.uuid4(),
            payload=payload,
            files=MemoryFileStore(),
            queue=self.queue,
            keys=self.keys,
            clock=self.clock,
            new_id=uuid.uuid4,
        )
        await self.embedder.handlers()[kind](context)


@pytest.fixture
def jobs(keys: KeyService, clock: FrozenClock) -> Jobs:
    return Jobs(keys, clock)


async def test_a_document_is_embedded_in_parts(jobs: Jobs) -> None:
    document = uuid.uuid4()
    rows = [
        await sealed(jobs.keys, "doc_chunks", "text_enc", f"part {number}")
        for number in range(PER_JOB + 1)
    ]
    jobs.vectors.chunks[document] = rows
    await jobs.run(JOB_EMBED, {"document_id": str(document)})
    assert len(jobs.vectors.vectors) == PER_JOB
    assert [job.kind for job in jobs.queue.jobs.values()] == [JOB_EMBED]
    await jobs.run(JOB_EMBED, {"document_id": str(document)})
    assert len(jobs.vectors.vectors) == PER_JOB + 1
    expected = FakeEncoder().encode(["part 0"], question=False)[0]
    assert jobs.vectors.vectors[rows[0].id] == (FAKE.name, expected)
    assert len(jobs.queue.jobs) == 1


async def test_the_refresh_finds_rows_of_another_model(jobs: Jobs) -> None:
    current, old = uuid.uuid4(), uuid.uuid4()
    for document, model in ((current, FAKE.name), (old, "an-older-model")):
        row = await sealed(jobs.keys, "doc_chunks", "text_enc", "text")
        jobs.vectors.chunks[document] = [row]
        jobs.vectors.vectors[row.id] = (model, b"")
    item = await sealed(jobs.keys, "memory_items", "content_enc", "tea, not coffee")
    jobs.vectors.memory.append(item)
    await jobs.run(JOB_REFRESH, {})
    assert len(jobs.queue.jobs) == 2
    # Nothing is queued twice while the first round is still waiting.
    await jobs.run(JOB_REFRESH, {})
    assert len(jobs.queue.jobs) == 2
    await jobs.run(JOB_EMBED, {"document_id": str(old)})
    await jobs.run(JOB_EMBED, {})
    assert {model for model, _ in jobs.vectors.vectors.values()} == {FAKE.name}
    assert item.id in jobs.vectors.vectors


async def test_without_the_model_nothing_is_queued_and_a_failure_is_repeated(jobs: Jobs) -> None:
    jobs.vectors.memory.append(await sealed(jobs.keys, "memory_items", "content_enc", "x"))
    jobs.host.present = False
    await jobs.run(JOB_REFRESH, {})
    await jobs.run(JOB_EMBED, {})
    assert (jobs.queue.jobs, jobs.vectors.vectors) == ({}, {})
    jobs.host.present, jobs.host.broken = True, True
    with pytest.raises(RetryableJobError):
        await jobs.run(JOB_EMBED, {})


async def test_a_file_job_has_the_memory_for_itself(host: EncoderHost, jobs: Jobs) -> None:
    refused = []

    async def job(context: JobContext) -> None:
        assert context.payload == {}
        try:
            await host.encode(["text"])
        except EncoderBusyError:
            refused.append(True)

    own = JobContext(
        job_id=uuid.uuid4(),
        payload={},
        files=MemoryFileStore(),
        queue=jobs.queue,
        keys=jobs.keys,
        clock=jobs.clock,
        new_id=uuid.uuid4,
    )
    await alone(host, job)(own)
    assert refused == [True]


# -- questions -----------------------------------------------------------------


async def test_a_question_travels_over_the_socket(tmp_path: Path) -> None:
    path, host = tmp_path / "embed.sock", StubHost()
    server = QuestionServer(host, path)
    await server.start()
    try:
        assert path.stat().st_mode & 0o777 == 0o660
        questions = SocketQuestions(FAKE, path)
        text = "\u06a9\u062a\u0627\u0628 book"
        assert await questions.vector(text) == FakeEncoder().encode([text], question=True)[0]
        # Another model, a broken one, a missing one: words only, never a wrong vector.
        assert await SocketQuestions(BGE_M3, path).vector("text") is None
        host.broken = True
        assert await questions.vector("text") is None
        host.present = False
        assert await questions.vector("text") is None
        reader, writer = await asyncio.open_unix_connection(path)
        writer.write(b"[]\n")
        assert await reader.read() == b""
        writer.close()
    finally:
        await server.stop()
    assert await SocketQuestions(FAKE, path).vector("text") is None
