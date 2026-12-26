"""FastAPI application factory and the single-process server configuration."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from functools import partial
from typing import Final, TextIO

import structlog
import uvicorn
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.telemetry import TelemetryConfig
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.pool import NullPool
from starlette.datastructures import State

from app.api.cookies import AuthResponseMiddleware
from app.api.metrics import router as metrics_router
from app.api.v1.admin import router as admin_router
from app.api.v1.approvals import router as approvals_router
from app.api.v1.auth import router as auth_router
from app.api.v1.chat import router as chat_router
from app.api.v1.export import router as export_router
from app.api.v1.files import router as files_router
from app.api.v1.health import router as health_router
from app.api.v1.memory import router as memory_router
from app.api.v1.operations import router as operations_router
from app.api.v1.projects import router as projects_router
from app.api.v1.settings import router as settings_router
from app.api.v1.usage import router as usage_router
from app.api.v1.voice import router as voice_router
from app.core.bodylimit import BodyLimitMiddleware
from app.core.clock import Clock, SystemClock
from app.core.config import Settings
from app.core.crypto.registry import KeyService, KeyStore
from app.core.crypto.unlock import KeyManager
from app.core.errors import install_error_handlers
from app.core.lockgate import LockGateMiddleware
from app.core.logging import configure_logging
from app.core.middleware import RequestContextMiddleware
from app.core.ratelimit import RateLimiter, RateLimitMiddleware
from app.db.approvalstore import SqlApprovalStore
from app.db.auditlog import SqlAuditLog
from app.db.authstore import SqlAuthStore
from app.db.budgetstore import SqlBudgetStore
from app.db.chatstore import SqlChatStore
from app.db.egressaudit import SqlEgressAudit
from app.db.engine import create_db_engine
from app.db.exportstore import export_parts
from app.db.filestore import SqlDocumentStore, SqlFileStore, SqlJobQueue
from app.db.keystore import SqlKeyStore
from app.db.operationstore import SqlOperationStore
from app.db.profilestore import SqlProfileStore
from app.db.projectstore import SqlProjectStore
from app.db.pseudonymstore import SqlPseudonymStore
from app.db.ragstore import SqlRagStore
from app.db.settingsstore import SqlSettingsStore
from app.db.uuid7 import new_id
from app.services.audit import Action, AuditEvent
from app.services.auth.passwords import Hasher
from app.services.auth.service import AuthParts, AuthService
from app.services.auth.store import AuthStore
from app.services.auth.tokens import Fingerprinter
from app.services.chat.service import ChatParts, ChatService
from app.services.chat.store import ChatStore
from app.services.export.age import Age
from app.services.export.service import Exporter
from app.services.files.attachments import AttachmentService
from app.services.files.detect import detect_mime
from app.services.files.jobs import JobSender
from app.services.files.purge import ConversationPurger
from app.services.files.service import FileParts, FileService
from app.services.files.store import FileStore, JobQueue
from app.services.files.vault import Vault
from app.services.observability.chainwatch import ChainWatch
from app.services.observability.metrics import AppMetrics
from app.services.operations.service import DualControl
from app.services.operations.work import ContentPurger
from app.services.privacy.approvals import ApprovalService
from app.services.privacy.attestation import EgressReader
from app.services.privacy.gateway import GatewayParts, PrivacyGateway
from app.services.privacy.pool import DeferredPool
from app.services.privacy.pseudonyms import PseudonymService
from app.services.privacy.redaction import Redactor
from app.services.privacy.ruleset import default_ruleset
from app.services.privacy.startup import build_engine
from app.services.projects.service import ProjectParts, ProjectService
from app.services.providers.openai_adapter import OPENAI_BASE_URL, OpenAIConfig, OpenAIProvider
from app.services.providers.registry import ProfileStore, ProviderRegistry
from app.services.providers.retry import random_jitter
from app.services.rag.embedding import MODELS
from app.services.rag.index import IndexKeeper
from app.services.rag.memory import MemoryService
from app.services.rag.questions import Questions, SocketQuestions
from app.services.rag.retrieval import Retriever
from app.services.rag.store import MemoryStore, SearchStore
from app.services.selftest import SelfTest, database_uses_tls, proxy_reachable
from app.services.temporary.service import TemporaryChats, TemporaryParts
from app.services.temporary.worker import SocketFileWorker
from app.services.usage.budget import BudgetService, BudgetStore
from app.services.usersettings import UserSettingsService
from app.services.voice.client import VoiceClient, build_voice_client
from app.services.voice.glossary import Glossary
from app.services.voice.service import VoiceService

log = structlog.get_logger("app.db")

ROUTERS: Final = (
    health_router,
    auth_router,
    chat_router,
    files_router,
    approvals_router,
    memory_router,
    projects_router,
    settings_router,
    usage_router,
    voice_router,
    admin_router,
    operations_router,
    export_router,
    metrics_router,
)

# DEV-5 / ADR-026: authoritative in-memory state requires exactly one process.
UVICORN_WORKERS: Final = 1
# R-014 / P4: framework telemetry is switched off explicitly (no SDK or exporter
# is installed either); validation-failure telemetry would include submitted input.
TELEMETRY_OFF: Final[TelemetryConfig] = {
    "tracing": False,
    "metrics": False,
    "logs": False,
    "operation_spans": False,
    "auto_configure": False,
}


def _create_db_engine_or_none(settings: Settings) -> AsyncEngine | None:
    """Build the database engine; None (and a log event) when secrets are absent.

    A missing secret file or CA is an environment problem, not an app bug: the
    health endpoint reports db "down" (D4) and the process stays up so the
    operator can fix the environment; pfctl migrate/db-check fail loudly with
    the same cause. No file names or values are logged (R-063, R-013).
    """
    try:
        return create_db_engine(settings)
    except (FileNotFoundError, NotADirectoryError):
        log.warning("db.engine_unavailable", reason="SECRET_FILE_MISSING")
        return None


def build_key_manager(settings: Settings, store: KeyStore | None) -> KeyManager:
    """The process key manager (C3); without a key store the keys stay locked."""
    return KeyManager(KeyService(store) if store is not None else None, settings)


def build_auth_service(
    settings: Settings, clock: Clock, store: AuthStore | None, keys: KeyService | None
) -> AuthService | None:
    """The auth service; None (auth routes answer 503) without database or pepper."""
    if store is None or keys is None:
        return None
    try:
        fingerprints = Fingerprinter(settings.pepper_file.read_bytes())
    except (OSError, ValueError):
        log.warning("auth.unavailable", reason="PEPPER_UNUSABLE")
        return None
    return AuthService(
        AuthParts(
            store=store,
            clock=clock,
            hasher=Hasher(test_params=settings.kdf_test_params),
            fingerprints=fingerprints,
            keys=keys,
            new_id=new_id,
        )
    )


@dataclass(frozen=True)
class ChatStores:
    """Storage of the chat services; tests pass in-memory twins."""

    chat: ChatStore
    profiles: ProfileStore
    budget: BudgetStore
    #: Builds the privacy gateway; without one there is no chat service at all.
    gateway: Callable[[KeyService], PrivacyGateway]
    egress: Callable[[KeyService], EgressReader]
    #: Engine without a pool for the conversation locks; disposed at shutdown.
    lock_engine: AsyncEngine | None = None
    #: Attached files and the purge (Phase 12).
    attachments: Callable[[KeyService], AttachmentService] | None = None
    purger: Callable[[KeyService], ConversationPurger] | None = None
    #: Search, retrieval and memory (Phase 13).
    search: SearchStore | None = None
    questions: Questions | None = None
    memory: MemoryStore | None = None
    jobs: Callable[[KeyService], JobSender] | None = None


def build_chat_stores(
    settings: Settings, clock: Clock, engine: AsyncEngine, app_state: Callable[[], State]
) -> ChatStores:
    lock_engine = create_db_engine(settings, poolclass=NullPool)
    chat = SqlChatStore(engine, lock_engine)
    rag = SqlRagStore(engine)
    questions: Questions | None = None
    if settings.embedding_model is not None:
        questions = SocketQuestions(MODELS[settings.embedding_model], settings.embedding_socket)

    def jobs(keys: KeyService) -> JobSender:
        return JobSender(SqlJobQueue(engine), keys, clock, new_id)

    def gateway(keys: KeyService) -> PrivacyGateway:
        state = app_state()
        return PrivacyGateway(
            GatewayParts(
                redactor=Redactor(state.redactor_pool, settings.pepper_file.read_bytes()),
                pseudonyms=PseudonymService(SqlPseudonymStore(engine), keys),
                egress=SqlEgressAudit(engine, clock, keys),
                audit=SqlAuditLog(engine, clock),
                sensitivities=chat,
                external_ready=state.selftest.external_ready,
                approvals=ApprovalService(SqlApprovalStore(engine), clock, new_id),
                settings=UserSettingsService(SqlSettingsStore(engine, clock), keys),
                ruleset_hash=bytes.fromhex(default_ruleset().ruleset_hash),
            )
        )

    return ChatStores(
        chat=chat,
        gateway=gateway,
        egress=partial(SqlEgressAudit, engine, clock),
        profiles=SqlProfileStore(engine, clock),
        budget=SqlBudgetStore(engine, clock),
        lock_engine=lock_engine,
        attachments=lambda keys: AttachmentService(
            files=SqlFileStore(engine),
            documents=SqlDocumentStore(engine),
            keys=keys,
            vault=Vault(settings.files_dir, keys),
        ),
        purger=lambda keys: ConversationPurger(
            store=chat,
            jobs=jobs(keys),
            keys=keys,
            audit=SqlAuditLog(engine, clock),
        ),
        search=rag,
        questions=questions,
        memory=rag,
        jobs=jobs,
    )


def install_chat(app: FastAPI, settings: Settings, clock: Clock, stores: ChatStores | None) -> None:
    """Put the chat services on app.state; without storage the routes answer 503."""
    app.state.chat = app.state.budget = app.state.profiles = app.state.egress = None
    app.state.index = app.state.memory = app.state.temporary = None
    app.state.user_settings = None
    keys: KeyService | None = app.state.key_manager.keys
    if stores is None or keys is None:
        return
    try:
        gateway = stores.gateway(keys)
    except (OSError, ValueError):
        log.warning("chat.unavailable", reason="PRIVACY_GATEWAY_UNUSABLE")
        return
    app.state.egress = stores.egress(keys)
    app.state.user_settings = gateway.settings
    budget = BudgetService(stores.budget, clock, settings.monthly_budget_usd)
    app.state.profiles = stores.profiles
    app.state.budget = budget
    retriever: Retriever | None = None
    if stores.search is not None:
        index = IndexKeeper(stores.search, keys, settings.lexical_max_mb << 20)
        retriever = Retriever(stores.search, index, keys, stores.questions)
        app.state.index = index
        if stores.memory is not None and stores.jobs is not None:
            app.state.memory = MemoryService(
                store=stores.memory,
                index=index,
                keys=keys,
                redactor=gateway.redactor,
                jobs=stores.jobs(keys),
                clock=clock,
                new_id=new_id,
            )
    parts = ChatParts(
        store=stores.chat,
        profiles=stores.profiles,
        budget=budget,
        keys=keys,
        registry=ProviderRegistry(settings, openai_factory=partial(build_openai, settings)),
        gateway=gateway,
        clock=clock,
        sleep=asyncio.sleep,
        jitter=random_jitter,
        new_id=new_id,
        background_jobs=settings.background_jobs,
        attachments=None if stores.attachments is None else stores.attachments(keys),
        purger=None if stores.purger is None else stores.purger(keys),
        retriever=retriever,
        metrics=app.state.metrics,
    )
    app.state.chat = ChatService(parts)
    app.state.temporary = TemporaryChats(
        TemporaryParts(
            chat=parts,
            directory=settings.temporary_dir,
            worker=SocketFileWorker(settings.temporary_socket),
            detector=detect_mime,
        )
    )


def start_background(app: FastAPI) -> list[asyncio.Task[None]]:
    """The tasks that live as long as the process."""
    # In the background: without a route the probe may need its whole timeout.
    tasks = [asyncio.create_task(app.state.selftest.boot())]
    chat: ChatService | None = app.state.chat
    if chat is not None:
        started = app.state.clock.now()
        recovery = chat.run_recovery(app.state.key_manager.is_unlocked, started)
        tasks.append(asyncio.create_task(recovery))
    index: IndexKeeper | None = app.state.index
    if index is not None:
        keeping = index.run(app.state.key_manager.is_unlocked, asyncio.sleep)
        tasks.append(asyncio.create_task(keeping))
    temporary: TemporaryChats | None = app.state.temporary
    if temporary is not None:
        tasks.append(asyncio.create_task(temporary.run(asyncio.sleep)))
    watch: ChainWatch | None = app.state.chainwatch
    if watch is not None:
        tasks.append(asyncio.create_task(watch.run(asyncio.sleep)))
    return tasks


def install_observability(app: FastAPI, clock: Clock, engine: AsyncEngine | None) -> None:
    """Numbers and checks that need the database (Phase 15)."""
    app.state.chainwatch = app.state.job_states = None
    keys: KeyService | None = app.state.key_manager.keys
    if engine is None or keys is None:
        return
    audit, egress = SqlAuditLog(engine, clock), SqlEgressAudit(engine, clock, keys)

    async def audit_intact() -> bool:
        return (await audit.verify()).ok

    async def egress_intact() -> bool:
        return (await egress.verify()).ok

    app.state.chainwatch = ChainWatch(
        {"audit_log": audit_intact, "egress_audit": egress_intact},
        app.state.key_manager.is_unlocked,
    )
    app.state.job_states = SqlJobQueue(engine).states


def install_files(
    app: FastAPI,
    settings: Settings,
    clock: Clock,
    engine: AsyncEngine | None,
    keys: KeyService | None,
) -> None:
    """Put the file and voice services on app.state; without storage the file routes answer 503."""
    app.state.voice = build_voice(settings, engine, keys)
    app.state.files = app.state.projects = None
    if engine is None or keys is None:
        return
    store: FileStore = SqlFileStore(engine)
    queue: JobQueue = SqlJobQueue(engine)
    app.state.files = FileService(
        FileParts(
            store=store,
            queue=queue,
            keys=keys,
            vault=Vault(settings.files_dir, keys),
            clock=clock,
            new_id=new_id,
            detector=detect_mime,
        )
    )
    install_projects(app, clock, engine)


def install_projects(app: FastAPI, clock: Clock, engine: AsyncEngine | None) -> None:
    """Projects and documents, on top of the chat and file services."""
    chat, files, index = app.state.chat, app.state.files, app.state.index
    keys: KeyService | None = app.state.key_manager.keys
    if engine is None or keys is None or index is None or files is None or chat is None:
        return
    app.state.projects = ProjectService(
        ProjectParts(
            store=SqlProjectStore(engine),
            documents=SqlDocumentStore(engine),
            files=files,
            profiles=app.state.profiles,
            index=index,
            keys=keys,
            redactor=chat.redactor,
            clock=clock,
            new_id=new_id,
        )
    )


def install_operations(
    app: FastAPI, settings: Settings, clock: Clock, engine: AsyncEngine | None
) -> None:
    """Dual control (ADR-017) and what it guards (Phase 16)."""
    app.state.operations = app.state.content_purger = app.state.exporter = None
    keys: KeyService | None = app.state.key_manager.keys
    if engine is None or keys is None:
        return
    store = SqlOperationStore(engine, clock)
    app.state.operations = DualControl(
        store=store,
        settings=UserSettingsService(SqlSettingsStore(engine, clock), keys),
        audit=SqlAuditLog(engine, clock),
        clock=clock,
        new_id=new_id,
    )
    jobs = JobSender(SqlJobQueue(engine), keys, clock, new_id)
    app.state.content_purger = ContentPurger(store, jobs, keys)
    app.state.exporter = Exporter(export_parts(engine, clock, keys, settings.files_dir), Age())


def build_voice(
    settings: Settings, engine: AsyncEngine | None, keys: KeyService | None
) -> VoiceService:
    """Dictation and read-aloud; without the services every call says so."""
    glossary: Glossary | None = None
    if engine is not None and keys is not None:
        glossary = Glossary(SqlSettingsStore(engine), keys)
    client = VoiceClient(build_voice_client(settings.stt_url), build_voice_client(settings.tts_url))
    return VoiceService(client, settings.persian_voice, glossary)


def build_openai(settings: Settings) -> OpenAIProvider:
    """Called by the registry on the first permitted external send, never at startup."""
    return OpenAIProvider(
        OpenAIConfig(
            base_url=OPENAI_BASE_URL,
            api_key_file=settings.openai_api_key_file,
            proxy_host=settings.egress_proxy_host,
            proxy_auth_file=settings.egress_proxy_auth_file,
        )
    )


async def release_reservations(budget: BudgetService | None) -> None:
    """Reservations of a crashed process; without the database the next start does it."""
    if budget is None:
        return
    try:
        await budget.release_orphans()
    except (SQLAlchemyError, OSError) as exc:
        log.warning("budget.release_failed", error_type=type(exc).__name__)


def _install_http(app: FastAPI, clock: Clock) -> None:
    """Error handlers, routers and middleware."""
    install_error_handlers(app)
    metrics: AppMetrics = app.state.metrics
    for router in ROUTERS:
        app.include_router(router)
        # The templates of the routes are the only values of the label "route".
        metrics.requests.allow(
            "route", (route.path for route in router.routes if isinstance(route, APIRoute))
        )
    # Added last runs first: context, cookies, lock gate, rate limit, body limit.
    app.add_middleware(BodyLimitMiddleware)
    app.add_middleware(RateLimitMiddleware, limiter=app.state.rate_limiter)
    app.add_middleware(LockGateMiddleware, is_unlocked=app.state.key_manager.is_unlocked)
    app.add_middleware(AuthResponseMiddleware)
    app.add_middleware(RequestContextMiddleware, clock=clock, count=metrics.request)


def install_process(
    app: FastAPI,
    settings: Settings,
    engine: AsyncEngine | None,
    key_manager: KeyManager,
    rate_limiter: RateLimiter,
) -> None:
    """State that every other part builds on."""
    app.state.settings = settings
    app.state.db_engine = engine
    app.state.key_manager = key_manager
    app.state.rate_limiter = rate_limiter
    app.state.metrics = AppMetrics()
    app.state.selftest = SelfTest(
        db_tls=partial(database_uses_tls, engine),
        unlocked=key_manager.is_unlocked,
        proxy=partial(proxy_reachable, settings.egress_proxy_host)
        if settings.external_provider_enabled
        else None,
    )
    app.state.redactor_pool = DeferredPool(partial(build_engine, settings.redactor_model))


def create_app(
    settings: Settings | None = None,
    clock: Clock | None = None,
    log_stream: TextIO | None = None,
    key_store: KeyStore | None = None,
    auth_store: AuthStore | None = None,
) -> FastAPI:
    """Build the application. Unsafe settings raise before anything starts.

    The backend starts LOCKED; the lifespan unlocks it (unattended keyfile) or
    opens the unlock socket (attended). `key_store` and `auth_store` replace
    the SQL stores in tests; tests call install_chat() again with their own stores.
    """
    resolved_settings = settings or Settings()
    resolved_clock = clock or SystemClock()
    configure_logging(stream=log_stream, clock=resolved_clock)
    db_engine = _create_db_engine_or_none(resolved_settings)
    store = key_store
    if store is None and db_engine is not None:
        store = SqlKeyStore(db_engine)
    key_manager = build_key_manager(resolved_settings, store)
    if db_engine is not None:
        key_manager.on_unlocked = partial(
            SqlAuditLog(db_engine, resolved_clock).append, AuditEvent(Action.KEYS_UNLOCKED)
        )
    identities = auth_store
    if identities is None and db_engine is not None:
        identities = SqlAuthStore(db_engine, resolved_clock)
    stores: ChatStores | None = None
    if db_engine is not None:
        stores = build_chat_stores(resolved_settings, resolved_clock, db_engine, lambda: app.state)
    rate_limiter = RateLimiter(resolved_clock)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        await release_reservations(app.state.budget)
        await app.state.key_manager.start()
        # The workers load their models in the background; until then sends get 503.
        await asyncio.to_thread(app.state.redactor_pool.start)
        background = start_background(app)
        try:
            yield
        finally:
            for task in background:
                task.cancel()
            if app.state.temporary is not None:
                await app.state.temporary.close()
            if app.state.chat is not None:
                await app.state.chat.shutdown()
            await app.state.voice.client.aclose()
            await asyncio.to_thread(app.state.redactor_pool.close)
            await app.state.key_manager.stop()
            if stores is not None and stores.lock_engine is not None:
                await stores.lock_engine.dispose()
            if app.state.db_engine is not None:
                await app.state.db_engine.dispose()

    app = FastAPI(
        title="PrivateForge",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        debug=False,
        telemetry=TELEMETRY_OFF,
        lifespan=lifespan,
    )
    app.state.clock = resolved_clock
    install_process(app, resolved_settings, db_engine, key_manager, rate_limiter)
    app.state.auth = build_auth_service(
        resolved_settings, resolved_clock, identities, key_manager.keys
    )
    install_chat(app, resolved_settings, resolved_clock, stores)
    install_files(
        app,
        resolved_settings,
        resolved_clock,
        db_engine,
        key_manager.keys,
    )
    install_operations(app, resolved_settings, resolved_clock, db_engine)
    install_observability(app, resolved_clock, db_engine)
    _install_http(app, resolved_clock)
    return app


def build_server_config(host: str = "127.0.0.1", port: int = 8000) -> uvicorn.Config:
    """uvicorn configuration: one worker, no access log, no server header."""
    return uvicorn.Config(
        "app.main:create_app",
        factory=True,
        host=host,
        port=port,
        workers=UVICORN_WORKERS,
        access_log=False,
        server_header=False,
        date_header=False,
        proxy_headers=False,
        log_config=None,
    )
