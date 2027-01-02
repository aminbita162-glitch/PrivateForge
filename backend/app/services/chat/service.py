"""Message service (C6): idempotent requests, branching, cancel, resume and stream limits."""

from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Final

import structlog

from app.core.clock import Clock
from app.core.crypto.compare import secure_compare
from app.core.crypto.registry import KeyService
from app.core.errors import ApiError
from app.core.timing import Sleep
from app.services.auth.throttle import KeyedLocks
from app.services.chat.context import Context, TokenCounter, build_context, input_budget
from app.services.chat.conversations import ConversationParts, ConversationService
from app.services.chat.decisions import ImageDecisions
from app.services.chat.events import (
    START_SEQ,
    EventSource,
    Outcome,
    Replay,
    SseEvent,
    closing_events,
    start_event,
    stored_event,
    token_event,
)
from app.services.chat.jobs import MAX_SUMMARY_CHARS, JobParts, LocalFirstJobs
from app.services.chat.orchestrator import STORE_ERRORS, LiveStream, StreamJob, StreamParts
from app.services.chat.states import (
    TERMINAL,
    Status,
    TransitionConflictError,
    advance,
    transition,
)
from app.services.chat.store import (
    ChatStore,
    ConversationRecord,
    Exchange,
    IdempotencyRecord,
    MessageRecord,
    Release,
)
from app.services.chat.tree import (
    ParentChoice,
    next_branch,
    parent_of_question,
    path_to,
    question_to_regenerate,
)
from app.services.chat.vault import Vault
from app.services.files.attachments import UNTRUSTED_NOTICE, AttachmentService, ImageMode
from app.services.files.purge import ConversationPurger
from app.services.files.store import FileRecord
from app.services.files.validate import IMAGE_MIMES
from app.services.observability.metrics import AppMetrics
from app.services.privacy.approvals import Binding
from app.services.privacy.depseudonymizer import Lookup
from app.services.privacy.gateway import Origin, PrivacyGateway
from app.services.privacy.redaction import Redactor, Report
from app.services.providers.base import (
    ErrorCode,
    Payload,
    Provider,
    RawImage,
    SanitizedImage,
    Turn,
)
from app.services.providers.registry import (
    DEFAULT_PROFILE,
    ModelProfile,
    ProfileStore,
    ProviderRegistry,
)
from app.services.rag.retrieval import (
    CODING_NOTICE,
    SOURCES_NOTICE,
    Asked,
    Grounding,
    Retriever,
    Source,
    ground,
    strip_sources,
)
from app.services.router.policy import LOCAL_ONLY, RoutingDecision, Target
from app.services.usage.budget import BudgetRequest, BudgetService, Reservation

MAX_STREAMS: Final = 4
RETRY_AFTER_S: Final = 5
#: Wait for the keys, or for a database that comes back, before the recovery after a start.
RECOVERY_RETRY_S: Final = 5.0
IDEMPOTENCY_TTL: Final = timedelta(hours=24)
#: Tokens of the wrapper around one excerpt.
SOURCE_OVERHEAD: Final = 40
SUMMARY_LABEL: Final = "Summary of earlier turns of this conversation:\n"

log = structlog.get_logger("app.chat")


@dataclass
class StreamSlots:
    """Running answers of the process; temporary chats count as well (C6)."""

    used: int = 0
    limit: int = MAX_STREAMS


@dataclass(frozen=True)
class ChatParts:
    """Collaborators of the service."""

    store: ChatStore
    profiles: ProfileStore
    budget: BudgetService
    keys: KeyService
    registry: ProviderRegistry
    gateway: PrivacyGateway
    clock: Clock
    sleep: Sleep
    jitter: Callable[[], float]
    new_id: Callable[[], uuid.UUID]
    counter: TokenCounter = field(default_factory=TokenCounter)
    slots: StreamSlots = field(default_factory=StreamSlots)
    #: Titles and summaries of older turns (Phase 11 D4).
    background_jobs: bool = False
    #: Attached files and the purge (Phase 12); None without the file pipeline.
    attachments: AttachmentService | None = None
    purger: ConversationPurger | None = None
    #: Documents and memory for a question, and the search (Phase 13).
    retriever: Retriever | None = None
    metrics: AppMetrics = field(default_factory=AppMetrics)


@dataclass(frozen=True)
class SendRequest:
    """POST /conversations/{id}/messages."""

    key: str
    content: str = ""
    parent: ParentChoice = field(default_factory=ParentChoice)
    model_profile_id: uuid.UUID | None = None
    regenerate: bool = False
    attachments: tuple[uuid.UUID, ...] = ()
    #: What happens with attached pictures (D7): their text, the local model or the external one.
    image_mode: ImageMode = "ocr_text"
    #: Spends a re-authentication; set when this request may exceed the budget caps.
    authorize_override: Callable[[], Awaitable[None]] | None = None

    record_usage: Callable[[int, int], None] | None = None

    def digest(self, conversation_id: uuid.UUID) -> bytes:
        """SHA-256 of the canonical request (idempotency, C6)."""
        body = {
            "conversation_id": str(conversation_id),
            "content": self.content,
            "parent_id": str(self.parent.id) if self.parent.given else "active-leaf",
            "model_profile_id": str(self.model_profile_id),
            "regenerate": self.regenerate,
            "attachments": [str(item) for item in self.attachments],
            "image_mode": self.image_mode,
        }
        text = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(text.encode("utf-8")).digest()


@dataclass(frozen=True)
class _Plan:
    """Checked before anything is locked."""

    conversation: ConversationRecord
    request: SendRequest
    digest: bytes
    profile: ModelProfile
    #: Secrets removed from the content of this request.
    ingress: Report
    accepted_at: float = 0.0


@dataclass(frozen=True)
class _Prompt:
    """The question and what was said before it."""

    turns: list[Turn] = field(repr=False)
    #: Text of files is part of it, so the model is told that this text is data.
    files: bool = False
    #: Notes of the user and the excerpts that were found for the question.
    grounding: Grounding = field(default_factory=Grounding)
    #: The answer that the approvals of its images belong to.
    answer_id: uuid.UUID | None = None


@dataclass(frozen=True)
class _Ready:
    """A payload and the provider that may receive it."""

    decision: RoutingDecision
    payload: Payload = field(repr=False)
    tokens: int
    report: Report
    lookup: Lookup = field(repr=False)
    provider: Provider = field(repr=False)
    images: tuple[Binding, ...] = ()


@dataclass(frozen=True)
class EgressPreview:
    """What leaves for a message; without a payload the message stays local."""

    decision: RoutingDecision
    model_id: str
    payload: Payload | None = field(repr=False)
    report: Report


class ChatService:
    def __init__(self, parts: ChatParts) -> None:
        self._parts = parts
        self._store = parts.store
        self._clock = parts.clock
        self.vault = Vault(parts.keys)
        self.conversations = ConversationService(
            ConversationParts(
                store=parts.store,
                vault=self.vault,
                redactor=parts.gateway.redactor,
                profiles=parts.profiles,
                clock=parts.clock,
                new_id=parts.new_id,
                index=None if parts.retriever is None else parts.retriever.index,
                settings=parts.gateway.settings,
            )
        )
        self._stream_parts = StreamParts(
            store=parts.store,
            vault=self.vault,
            budget=parts.budget,
            clock=parts.clock,
            sleep=parts.sleep,
            jitter=parts.jitter,
            counter=parts.counter,
            approvals=parts.gateway.approvals,
            metrics=parts.metrics,
        )
        self.decisions: ImageDecisions | None = None
        if parts.attachments is not None:
            self.decisions = ImageDecisions(
                parts.store, parts.gateway.approvals, parts.attachments, self.vault
            )
        self._jobs: LocalFirstJobs | None = None
        if parts.background_jobs:
            self._jobs = LocalFirstJobs(
                JobParts(
                    profiles=parts.profiles,
                    budget=parts.budget,
                    registry=parts.registry,
                    gateway=parts.gateway,
                    clock=parts.clock,
                    sleep=parts.sleep,
                    counter=parts.counter,
                )
            )
        self._titles: set[asyncio.Task[None]] = set()
        #: Answers that the redactor reads before the next question of their conversation.
        self._ahead: dict[uuid.UUID, asyncio.Task[None]] = {}
        self._live: dict[uuid.UUID, LiveStream] = {}
        self._tasks: set[asyncio.Task[None]] = set()
        self._slots = parts.slots
        self._closing = False
        self._keyed = KeyedLocks()

    @property
    def redactor(self) -> Redactor:
        return self._parts.gateway.redactor

    @property
    def active_streams(self) -> int:
        return self._slots.used

    @property
    def busy(self) -> bool:
        """An answer of this service is running."""
        return bool(self._live)

    # -- send ----------------------------------------------------------------

    async def send(
        self, user_id: uuid.UUID, conversation_id: uuid.UUID, request: SendRequest
    ) -> EventSource:
        """Start an answer, or return the one this Idempotency-Key already started."""
        accepted_at = self._clock.monotonic()
        conversation = await self.conversations.record(user_id, conversation_id)
        # Ingress boundary: from here on nobody sees a secret, not even the request digest.
        masked = await self._parts.gateway.redactor.mask_secrets(request.content)
        request = replace(request, content=masked.text)
        digest = request.digest(conversation_id)
        # One process (DEV-5): parallel duplicates wait here until the first one is stored.
        async with self._keyed.hold(f"{user_id}:{request.key}"):
            known = await self._store.idempotency(user_id, request.key, self._clock.now())
            if known is not None:
                return await self._repeat(known, digest)
            profile = await self._profile(request.model_profile_id or conversation.model_profile_id)
            profile = await self._permitted(conversation.sensitivity, profile)
            # Refuse early; the decision that counts is made under the conversation lock.
            self._parts.registry.decide(profile, conversation.sensitivity)
            return await self._start(
                _Plan(conversation, request, digest, profile, masked.report, accepted_at)
            )

    async def _repeat(self, known: IdempotencyRecord, digest: bytes) -> EventSource:
        if not secure_compare(known.request_hash, digest):
            raise ApiError(409, "IDEMPOTENCY_CONFLICT")
        if known.response_message_id is None:
            raise ApiError(404, "NOT_FOUND")
        return await self.resume(known.user_id, known.response_message_id, 0)

    async def _default_profile(self) -> ModelProfile | None:
        profiles = await self._parts.profiles.list()
        return next((item for item in profiles if item.display_name == DEFAULT_PROFILE), None)

    async def _profile(self, profile_id: uuid.UUID | None) -> ModelProfile:
        if profile_id is None:
            profile = await self._default_profile()
        else:
            profile = await self._parts.profiles.get(profile_id)
        if profile is None:
            raise ApiError(422, "MODEL_UNKNOWN")
        if not profile.is_enabled:
            raise ApiError(503, "MODEL_DISABLED")
        return profile

    async def active_profile(self, user_id: uuid.UUID) -> ModelProfile | None:
        """The profile that answers a new conversation of this user; None when nothing can."""
        sensitivity = await self.conversations.default_sensitivity(user_id)
        profile = await self._default_profile()
        if profile is None or not profile.is_enabled:
            return None
        profile = await self._permitted(sensitivity, profile)
        return None if sensitivity == LOCAL_ONLY and profile.provider != "local" else profile

    async def _permitted(self, sensitivity: str, profile: ModelProfile) -> ModelProfile:
        """LOCAL_ONLY is answered by the enabled local profile, whatever was selected.

        Without one the selected profile stays: route() still sends it to the local provider,
        which answers with an explicit error.
        """
        if sensitivity != LOCAL_ONLY or profile.provider == "local":
            return profile
        for item in await self._parts.profiles.list():
            if item.provider == "local" and item.is_enabled:
                return item
        return profile

    async def _start(self, plan: _Plan) -> EventSource:
        if self._slots.used >= self._slots.limit:
            raise ApiError(429, "TOO_MANY_STREAMS", headers={"Retry-After": str(RETRY_AFTER_S)})
        self._slots.used += 1
        unlock: Release | None = None
        try:
            unlock = await self._store.lock_conversation(plan.conversation.id)
            if unlock is None:
                raise ApiError(409, "CONVERSATION_BUSY")
            job = await self._prepare(plan, self._releaser(unlock))
        except BaseException:
            self._slots.used -= 1
            if unlock is not None:
                await unlock()
            raise
        live = LiveStream(job, self._stream_parts)
        self._live[job.message.id] = live
        client = live.subscribe(0)
        task = asyncio.create_task(live.run())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        task.add_done_callback(lambda _: self._live.pop(job.message.id, None))
        task.add_done_callback(lambda _: self._start_title(job))
        task.add_done_callback(lambda _: self._check_ahead(job, live.text))
        return client

    def _check_ahead(self, job: StreamJob, answer: str) -> None:
        """The answer is part of the next question; the redactor needs time for a long one."""
        if self._closing or not answer or job.target == Target.LOCAL.value:
            return
        where = job.message.conversation_id
        origin = Origin(where, job.user_id)
        task = asyncio.create_task(self._parts.gateway.learn(origin, strip_sources(answer)))
        self._ahead[where] = task

        def done(_: asyncio.Task[None]) -> None:
            if self._ahead.get(where) is task:
                del self._ahead[where]

        task.add_done_callback(done)

    def _start_title(self, job: StreamJob) -> None:
        if self._jobs is None or self._closing:
            return
        task = asyncio.create_task(self._title(self._jobs, job.user_id, job.message.id))
        self._titles.add(task)
        task.add_done_callback(self._titles.discard)

    async def _title(self, jobs: LocalFirstJobs, user_id: uuid.UUID, message_id: uuid.UUID) -> None:
        """Give a conversation without a title one after a complete answer."""
        try:
            answer = await self._message(user_id, message_id)
            conversation = await self.conversations.record(user_id, answer.conversation_id)
            if answer.state is not Status.COMPLETED or conversation.title_enc is not None:
                return
            await self.vault.dek(conversation.id)
            messages = await self._store.messages(conversation.id)
            turns = [self._turn(row) for row in path_to(messages, answer)]
            title = await jobs.title(conversation, turns)
            # The user may have named or deleted it in the meantime.
            current = await self.conversations.record(user_id, conversation.id)
            if title is not None and current.title_enc is None:
                await self.conversations.update(user_id, conversation.id, {"title": title})
        except (ApiError, *STORE_ERRORS) as exc:
            log.warning("title.failed", error_type=type(exc).__name__)

    def _releaser(self, unlock: Release) -> Release:
        async def release() -> None:
            try:
                await unlock()
            finally:
                self._slots.used -= 1

        return release

    async def _prepare(self, plan: _Plan, release: Release) -> StreamJob:
        """Under the conversation lock: place the message, build the payload, reserve, store."""
        request, conversation, profile = plan.request, plan.conversation, plan.profile
        dek_id = await self.vault.dek(conversation.id)
        # Read again: the active leaf may have moved before the lock was taken.
        conversation = await self.conversations.record(conversation.user_id, conversation.id)
        messages = await self._settled_messages(conversation.id)
        leaf = conversation.active_leaf_id
        attached = await self._store.attachments(conversation.id)
        if request.regenerate:
            question = question_to_regenerate(messages, leaf, request.parent)
            before, content = path_to(messages, question)[:-1], self.vault.content(question)
            file_ids: Sequence[uuid.UUID] = attached.get(question.id, ())
        else:
            parent = parent_of_question(messages, leaf, request.parent)
            before, content, file_ids = (
                path_to(messages, parent),
                request.content,
                request.attachments,
            )
            question = await self._new_message(
                conversation, dek_id, "user", request.content, Status.COMPLETED
            )
            parent_id = None if parent is None else parent.id
            question = replace(
                question, parent_id=parent_id, branch_index=next_branch(messages, parent_id)
            )
        answer = await self._new_message(conversation, dek_id, "assistant", "", Status.CREATED)
        files = await self._usable(conversation, file_ids, request.image_mode)
        asked = await self._asked(content, files, request.image_mode)
        asked, grounding = await self._grounded(conversation, profile, content, asked)
        history, with_files = await self._history(before, attached)
        ready = await self._ready(
            conversation,
            profile,
            _Prompt([*history, asked], with_files or bool(files), grounding, answer.id),
        )
        answer = replace(
            answer,
            parent_id=question.id,
            branch_index=next_branch(messages, question.id),
            model_profile_id=profile.id,
        )
        reservation = await self._reserve(plan, ready.payload, ready.tokens)
        now = self._clock.now()
        exchange = Exchange(
            question=None if request.regenerate else question,
            answer=answer,
            idempotency=IdempotencyRecord(
                user_id=conversation.user_id,
                key=request.key,
                request_hash=plan.digest,
                response_message_id=answer.id,
                created_at=now,
                expires_at=now + IDEMPOTENCY_TTL,
            ),
            attachments=() if request.regenerate else request.attachments,
        )
        try:
            await self._store.create_exchange(exchange)
        except BaseException:
            await self._parts.budget.settle(reservation, None)
            raise
        return StreamJob(
            message=answer,
            dek_id=dek_id,
            payload=ready.payload,
            tokens_in=ready.tokens,
            profile=profile,
            provider=ready.provider,
            lookup=ready.lookup,
            report=plan.ingress + ready.report,
            reservation=reservation,
            user_id=conversation.user_id,
            release=release,
            images=ready.images,
            footer=grounding.footer,
            sensitivity=ready.decision.sensitivity,
            target=ready.decision.target.value,
            accepted_at=plan.accepted_at,
            record_usage=request.record_usage,
        )

    # -- documents and memory --------------------------------------------------

    async def _grounded(
        self, conversation: ConversationRecord, profile: ModelProfile, question: str, asked: Turn
    ) -> tuple[Turn, Grounding]:
        """The question with the excerpts that belong to it, as far as there is room."""
        retriever = self._parts.retriever
        if retriever is None:
            return asked, Grounding()
        budget = input_budget(profile.context_window or 0, profile.max_output_tokens)
        # At most a quarter of the context, and never the space that the question needs.
        room = min(budget // 4, budget // 2 - self._parts.counter.turn(asked))
        maps = await retriever.maps(conversation.project_id)
        if self._parts.counter.count(maps) > room:
            maps = ""
        room -= self._parts.counter.count(maps)
        sources: list[Source] = []
        if room > 0:
            wanted = Asked(conversation.user_id, conversation.id, conversation.project_id, question)
            for source in await retriever.find(wanted):
                room -= self._parts.counter.count(source.text) + SOURCE_OVERHEAD
                if room < 0:
                    break
                sources.append(source)
        grounding = replace(ground(sources), maps=maps)
        return replace(asked, content=asked.content + maps + grounding.documents), grounding

    # -- attached files --------------------------------------------------------

    async def _usable(
        self, conversation: ConversationRecord, file_ids: Sequence[uuid.UUID], mode: ImageMode
    ) -> list[FileRecord]:
        if not file_ids:
            return []
        if self._parts.attachments is None:
            raise ApiError(503, "SERVICE_UNAVAILABLE")
        return await self._parts.attachments.usable(
            conversation.user_id, conversation.id, file_ids, mode
        )

    async def _asked(self, content: str, files: Sequence[FileRecord], mode: ImageMode) -> Turn:
        """The question with its files; pictures go out only in this turn."""
        attachments = self._parts.attachments
        if attachments is None or not files:
            return Turn("user", content)
        text = await attachments.text(files, images=mode == "ocr_text")
        pictures = [row for row in files if row.mime in IMAGE_MIMES]
        images: list[RawImage | SanitizedImage] = []
        if mode == "sanitized":
            images += [await attachments.sanitized(row) for row in pictures]
        elif mode == "local_vlm":
            images += [await attachments.raw(row) for row in pictures]
        return Turn("user", content + text, tuple(images))

    async def _history(
        self, rows: Sequence[MessageRecord], attached: Mapping[uuid.UUID, Sequence[uuid.UUID]]
    ) -> tuple[list[Turn], bool]:
        """Earlier turns; their files come back as text, never as pictures."""
        turns: list[Turn] = []
        with_files = False
        for row in rows:
            turn, attachments = self._turn(row), self._parts.attachments
            if attachments is not None and row.id in attached:
                text = await attachments.text(await attachments.rows(attached[row.id]))
                turn = replace(turn, content=turn.content + text)
                with_files = with_files or bool(text)
            turns.append(turn)
        return turns, with_files

    @staticmethod
    def _check_images(turn: Turn, profile: ModelProfile, *, external: bool) -> None:
        """Originals only to a local model that can see, sanitized ones only to the outside."""
        for image in turn.images:
            allowed = (
                isinstance(image, SanitizedImage) and profile.supports_vision is not False
                if external
                else isinstance(image, RawImage) and profile.supports_vision is True
            )
            if not allowed:
                raise ApiError(409, "IMAGE_MODE_REFUSED")

    async def _ready(
        self, conversation: ConversationRecord, profile: ModelProfile, prompt: _Prompt
    ) -> _Ready:
        """The payload of a question. Sending and previewing both come through here."""
        registry, gateway = self._parts.registry, self._parts.gateway
        decision = registry.decide(profile, conversation.sensitivity)
        question = prompt.turns[-1]
        self._check_images(question, profile, external=decision.external)
        preamble = [self.vault.text(item) for item in await self._store.instructions(conversation)]
        if prompt.grounding.memory:
            preamble.append(prompt.grounding.memory)
        if prompt.grounding.maps:
            preamble.append(CODING_NOTICE)
        if prompt.files or prompt.grounding.documents or prompt.grounding.maps:
            preamble.append(UNTRUSTED_NOTICE)
        if prompt.grounding.documents:
            preamble.append(SOURCES_NOTICE)
        turns = [turn for turn in prompt.turns if turn.content]
        summary, turns = await self._summarized(conversation, profile, preamble, turns)
        context = self._context(profile, [*preamble, *summary], turns)

        def build(turns: Sequence[Turn]) -> Payload:
            return Payload(
                model_id=profile.model_id,
                api_flavor=profile.flavor,
                turns=tuple(turns),
                max_output_tokens=profile.max_output_tokens,
                reasoning=profile.reasoning,
            )

        if not decision.external:
            return _Ready(
                decision=decision,
                payload=build(context.turns),
                tokens=context.tokens,
                report=Report(),
                lookup=lambda _: None,
                provider=registry.local(),
            )

        def fitted(turns: Sequence[Turn]) -> Payload:
            # Placeholders change the length, so the masked text must fit as well.
            fixed = [turn.content for turn in turns if turn.role == "system"]
            rest = [turn for turn in turns if turn.role != "system"]
            return build(self._context(profile, fixed, rest).turns)

        images: tuple[Binding, ...] = ()
        if prompt.answer_id is not None:
            images = tuple(
                Binding(prompt.answer_id, image.file_id, image.digest())
                for image in question.images
            )
        ahead = self._ahead.get(conversation.id)
        if ahead is not None:
            await asyncio.wait({ahead})
        origin = Origin(conversation.id, conversation.user_id)
        outgoing = await gateway.prepare(origin, decision, context.turns, fitted, images)
        return _Ready(
            decision=outgoing.decision,
            payload=outgoing.payload,
            tokens=sum(self._parts.counter.turn(turn) for turn in outgoing.payload.turns),
            report=outgoing.report,
            lookup=outgoing.book.original,
            provider=gateway.provider(outgoing, registry),
            images=outgoing.images,
        )

    async def _summarized(
        self,
        conversation: ConversationRecord,
        profile: ModelProfile,
        preamble: Sequence[str],
        turns: list[Turn],
    ) -> tuple[list[str], list[Turn]]:
        """A summary of the turns that do not fit, and the turns it does not cover.

        No summary when all fit or when the job was skipped.
        """
        if self._jobs is None:
            return [], turns
        whole = self._context(profile, preamble, turns)
        if sum(turn.role != "system" for turn in whole.turns) == len(turns):
            return [], turns
        room = SUMMARY_LABEL + "x" * MAX_SUMMARY_CHARS
        try:
            window = self._context(profile, [*preamble, room], turns)
        except ApiError:
            # The question needs the space; it goes out without a summary.
            return [], turns
        first = len(turns) - sum(turn.role != "system" for turn in window.turns)
        text = await self._jobs.summary(conversation, turns[:first])
        return ([], turns) if text is None else ([SUMMARY_LABEL + text], turns[first:])

    def _context(
        self, profile: ModelProfile, preamble: Sequence[str], history: Sequence[Turn]
    ) -> Context:
        budget = input_budget(profile.context_window or 0, profile.max_output_tokens)
        return build_context(preamble, history, budget, self._parts.counter)

    async def preview(self, user_id: uuid.UUID, message_id: uuid.UUID) -> EgressPreview:
        """The exact payload that answers a question (or answered it, given the answer)."""
        row = await self._store.message(user_id, message_id)
        if row is None:
            raise ApiError(404, "NOT_FOUND")
        conversation = await self.conversations.record(user_id, row.conversation_id)
        await self.vault.dek(conversation.id)
        messages = await self._store.messages(conversation.id)
        question = question_to_regenerate(messages, row.id, ParentChoice())
        profile = await self._profile(row.model_profile_id or conversation.model_profile_id)
        profile = await self._permitted(conversation.sensitivity, profile)
        attached = await self._store.attachments(conversation.id)
        # An answer that needed approvals was asked with sanitized pictures.
        approvals = await self._parts.gateway.approvals.of_message(row.id)
        mode: ImageMode = "sanitized" if approvals else "ocr_text"
        files: list[FileRecord] = []
        if self._parts.attachments is not None:
            files = await self._parts.attachments.rows(attached.get(question.id, ()))
        content = self.vault.content(question)
        asked = await self._asked(content, files, mode)
        asked, grounding = await self._grounded(conversation, profile, content, asked)
        history, with_files = await self._history(path_to(messages, question)[:-1], attached)
        prompt = _Prompt([*history, asked], with_files or bool(files), grounding, row.id)
        ready = await self._ready(conversation, profile, prompt)
        payload = ready.payload if ready.decision.external else None
        return EgressPreview(ready.decision, profile.model_id, payload, ready.report)

    async def _reserve(self, plan: _Plan, payload: Payload, tokens: int) -> Reservation | None:
        authorize = plan.request.authorize_override
        if authorize is not None:
            await authorize()
        return await self._parts.budget.reserve(
            BudgetRequest(
                profile=plan.profile,
                tokens_in=tokens,
                payload_sha256=payload.sha256(),
                user_repeat=plan.request.regenerate,
                override=authorize is not None,
            )
        )

    def _turn(self, row: MessageRecord) -> Turn:
        content = self.vault.content(row)
        if row.role == "assistant":
            return Turn("assistant", strip_sources(content))
        return Turn("user", content)

    async def _new_message(
        self, conversation: ConversationRecord, dek_id: int, role: str, text: str, status: Status
    ) -> MessageRecord:
        message_id = self._parts.new_id()
        return MessageRecord(
            id=message_id,
            conversation_id=conversation.id,
            parent_id=None,
            branch_index=0,
            role=role,
            content_enc=await self.vault.seal_content(dek_id, message_id, text),
            key_version=self.vault.key_version(dek_id),
            status=status.value,
            created_at=self._clock.now(),
            completed_at=self._clock.now() if status in TERMINAL else None,
        )

    async def readable_text(self, user_id: uuid.UUID, message_id: uuid.UUID) -> str:
        """A finished message the way its reader sees it, without the list of sources."""
        row = await self._store.message(user_id, message_id)
        if row is None:
            raise ApiError(404, "NOT_FOUND")
        if row.state not in TERMINAL:
            raise ApiError(409, "MESSAGE_NOT_FINISHED")
        await self.vault.dek(row.conversation_id)
        return self._turn(row).content

    # -- cancel and resume ---------------------------------------------------

    async def _message(self, user_id: uuid.UUID, message_id: uuid.UUID) -> MessageRecord:
        row = await self._store.message(user_id, message_id)
        if row is None or row.role != "assistant":
            raise ApiError(404, "NOT_FOUND")
        return row

    async def cancel(self, user_id: uuid.UUID, message_id: uuid.UUID) -> Status:
        """Stop a running answer; returns the final status (also when it had ended before)."""
        row = await self._message(user_id, message_id)
        live = self._live.get(message_id)
        if live is not None:
            live.stop(Outcome(Status.CANCELLED))
            await live.done.wait()
        elif row.state not in TERMINAL:
            await self.settle_orphan(row)
        return (await self._message(user_id, message_id)).state

    async def resume(
        self, user_id: uuid.UUID, message_id: uuid.UUID, last_event_id: int
    ) -> EventSource:
        """Events after `last_event_id`: from the running stream or from the database."""
        row = await self._message(user_id, message_id)
        live = self._live.get(message_id)
        if live is not None:
            return live.subscribe(last_event_id)
        await self.vault.dek(row.conversation_id)
        if row.state not in TERMINAL:
            await self.settle_orphan(row)
            row = await self._message(user_id, message_id)
        events = await self._stored_events(row, last_event_id)
        return Replay([event for event in events if event.seq > last_event_id])

    async def _stored_events(self, row: MessageRecord, last_event_id: int) -> list[SseEvent]:
        events = [start_event(row.id)]
        for seq, value in await self._store.chunks(row.id):
            stored = self.vault.report(row.id, seq, value)
            if stored is not None:
                events.append(stored_event(seq, stored))
                if "approval_id" in stored:
                    events[0] = start_event(row.id, awaiting=True)
            events.extend(token_event(n, text) for n, text in self.vault.deltas(row.id, seq, value))
        content = self.vault.content(row)
        if content and len(events) == 1:
            # The chunks are gone (retention): only a complete replay is possible.
            if last_event_id > START_SEQ:
                raise ApiError(409, "RESUME_EXPIRED")
            events.append(token_event(START_SEQ + 1, content))
        tokens = None
        if row.tokens_in is not None and row.tokens_out is not None:
            tokens = (row.tokens_in, row.tokens_out)
        outcome = Outcome(row.state, row.error_code, tokens)
        return [*events, *closing_events(events[-1].seq, outcome)]

    async def _settled_messages(self, conversation_id: uuid.UUID) -> list[MessageRecord]:
        """All messages; answers without a running stream are finished first.

        The caller holds the conversation lock, so nothing else can be running.
        """
        rows = await self._store.messages(conversation_id)
        orphans = [row for row in rows if row.state not in TERMINAL]
        for row in orphans:
            await self.settle_orphan(row)
        return await self._store.messages(conversation_id) if orphans else rows

    async def settle_orphan(self, row: MessageRecord) -> None:
        """Finish an answer whose stream died with its process, from the stored chunks."""
        dek_id = await self.vault.dek(row.conversation_id)
        text = "".join(
            part
            for seq, value in await self._store.chunks(row.id)
            for _, part in self.vault.deltas(row.id, seq, value)
        )
        values = {
            "content_enc": await self.vault.seal_content(dek_id, row.id, text),
            "error_code": ErrorCode.STREAM_INTERRUPTED.value,
            "completed_at": self._clock.now(),
        }
        target = Status.PARTIAL if text else Status.FAILED
        # Nothing was sent for an answer that still waited for its approval.
        waiting = row.state is Status.AWAITING_APPROVAL
        try:
            if not waiting:
                await advance(self._store, row.id, row.state)
            start = Status.AWAITING_APPROVAL if waiting else Status.STREAMING
            await transition(self._store, row.id, start, target, values)
        except TransitionConflictError:
            # Finished by its stream or by a parallel request in the meantime.
            return
        log.warning("stream.orphan_settled", message_id=str(row.id), status=target.value)

    async def recover(self, started: datetime) -> int:
        """Finish the answers that a crash of the last process left open (CH-11).

        One process (DEV-5): what is older than the start has no stream any more.
        """
        rows = await self._store.unfinished(started)
        for row in rows:
            if row.id not in self._live:
                await self.settle_orphan(row)
        return len(rows)

    async def run_recovery(self, unlocked: Callable[[], bool], started: datetime) -> None:
        """Once per process, as soon as the keys and the database are there."""
        while True:
            if unlocked():
                try:
                    count = await self.recover(started)
                except STORE_ERRORS as exc:
                    log.warning("stream.recovery_failed", error_type=type(exc).__name__)
                else:
                    log.info("stream.recovered", count=count)
                    return
            await self._parts.sleep(RECOVERY_RETRY_S)

    # -- end of a conversation or of the process -------------------------------

    async def delete_conversation(self, user_id: uuid.UUID, conversation_id: uuid.UUID) -> None:
        await self.conversations.record(user_id, conversation_id)
        await self._stop_streams(Outcome(Status.CANCELLED), conversation_id)
        await self.conversations.delete(user_id, conversation_id)
        self._forget(conversation_id)

    def _forget(self, conversation_id: uuid.UUID) -> None:
        """Plain text of the conversation in the memory of this process."""
        ahead = self._ahead.pop(conversation_id, None)
        if ahead is not None:
            ahead.cancel()
        self._parts.gateway.forget(conversation_id)
        if self._jobs is not None:
            self._jobs.forget(conversation_id)

    async def purge_conversation(
        self, user_id: uuid.UUID, conversation_id: uuid.UUID, actor: uuid.UUID
    ) -> None:
        """Remove a conversation for good (D9), also one that was only marked as deleted."""
        if self._parts.purger is None:
            raise ApiError(503, "SERVICE_UNAVAILABLE")
        # The owner is checked first: nobody stops the streams of somebody else.
        if await self._store.conversation(user_id, conversation_id) is not None:
            await self._stop_streams(Outcome(Status.CANCELLED), conversation_id)
        await self._parts.purger.purge(conversation_id, user_id=user_id, actor=actor)
        await self.conversations.unindex(conversation_id)
        self._forget(conversation_id)

    async def purge_everything(self, purge: Callable[[], Awaitable[list[uuid.UUID]]]) -> None:
        """Global purge (ADR-017): no answer may be written while the rows go."""
        await self._stop_streams(Outcome(Status.CANCELLED))
        for conversation_id in await purge():
            await self.conversations.unindex(conversation_id)
            self._forget(conversation_id)

    async def shutdown(self) -> None:
        """Store what was received so far; clients can resume after the restart."""
        self._closing = True
        await self._stop_streams(Outcome(Status.PARTIAL, ErrorCode.STREAM_INTERRUPTED.value))
        background = [*self._titles, *self._ahead.values()]
        for task in background:
            task.cancel()
        await asyncio.gather(*background, return_exceptions=True)

    async def _stop_streams(
        self, outcome: Outcome, conversation_id: uuid.UUID | None = None
    ) -> None:
        for live in list(self._live.values()):
            if conversation_id in (None, live.job.message.conversation_id):
                live.stop(outcome)
                await live.done.wait()
