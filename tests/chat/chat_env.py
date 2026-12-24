"""The application on a real PostgreSQL for tests/chat and tests/load (Phase 7 D5).

Uses only the scratch database PF_CHAT_TEST_DB (migrated by `pfctl migrate`); every run starts
from empty tables, truncated as pf_owner. All data is synthetic (R-069).
"""

from __future__ import annotations

import asyncio
import io
import os
import secrets
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Literal

import uvicorn
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.api.cookies import CSRF_COOKIE, SESSION_COOKIE
from app.api.deps import CSRF_HEADER
from app.core.config import Settings
from app.core.crypto.registry import KeyService
from app.core.logging import configure_logging
from app.db.engine import MIGRATION_USER, create_db_engine
from app.db.uuid7 import new_id
from app.main import create_app
from app.services.auth.service import AuthService
from app.services.auth.store import UserRecord
from app.services.auth.tokens import csrf_token
from app.services.chat.service import ChatService
from app.services.privacy.coding_profile import Profile
from app.services.privacy.detectors.watchlist import WatchTerm
from app.services.privacy.engine import PrivacyEngine, Span
from app.services.privacy.ruleset import default_ruleset
from app.services.usage.budget import BudgetService

USER_AGENT = "chat-tests"
_WIPE = (
    "TRUNCATE users, conversations, usage_ledger, budget_state, key_registry, audit_log,"
    " egress_audit, system_prompts, projects, jobs, object_purge_queue CASCADE"
)
_RESET_PROFILES = (
    "UPDATE model_profiles SET is_enabled = false, model_id = 'UNSET', params = '{}',"
    " api_flavor = NULL, context_window = NULL, price_in = NULL, price_out = NULL"
)
_ENABLE_FAST = (
    "UPDATE model_profiles SET is_enabled = true, model_id = 'synthetic-model',"
    " api_flavor = 'responses', context_window = 100000, price_in = 0.00001,"
    " price_out = 0.0001, params = '{\"max_output_tokens\": 1000}'"
    " WHERE display_name = 'Fast'"
)


@dataclass
class Env:
    settings: Settings
    app: FastAPI
    owner: AsyncEngine

    @property
    def engine(self) -> AsyncEngine:
        engine = self.app.state.db_engine
        assert isinstance(engine, AsyncEngine)
        return engine

    @property
    def chat(self) -> ChatService:
        chat = self.app.state.chat
        assert isinstance(chat, ChatService)
        return chat

    @property
    def budget(self) -> BudgetService:
        budget = self.app.state.budget
        assert isinstance(budget, BudgetService)
        return budget

    async def scalar(self, sql: str, **params: object) -> object:
        async with self.owner.connect() as conn:
            return (await conn.execute(text(sql), params)).scalar()

    async def as_owner(self, *statements: str) -> None:
        async with self.owner.begin() as conn:
            for sql in statements:
                await conn.execute(text(sql))

    async def user(self) -> UserRecord:
        user_id = new_id()
        user = UserRecord(
            id=user_id,
            email=f"u{user_id.hex}@test.invalid",
            password_hash=secrets.token_hex(16),
            must_change_password=False,
            totp_secret_enc=None,
            totp_enabled=True,
            totp_last_step=0,
            role="owner",
            is_active=True,
        )
        async with self.auth.sessions._store.begin() as tx:
            await tx.insert_user(user)
        return user

    @property
    def auth(self) -> AuthService:
        auth = self.app.state.auth
        assert isinstance(auth, AuthService)
        return auth

    async def headers(self, user: UserRecord, port: int) -> dict[str, str]:
        """Headers of a logged-in browser that talks to the loopback server."""
        client = self.auth.fingerprints.client("127.0.0.1", USER_AGENT)
        async with self.auth.sessions._store.begin() as tx:
            principal = await self.auth.sessions.create(tx, user, client)
        csrf = csrf_token(principal.session.csrf_seed, principal.session.id)
        return {
            "Cookie": f"{SESSION_COOKIE}={principal.new_token}; {CSRF_COOKIE}={csrf}",
            CSRF_HEADER: csrf,
            "Origin": f"https://127.0.0.1:{port}",
            "User-Agent": USER_AGENT,
        }


class RulesInProcess:
    """The detection rules without worker processes and language model: starts at once."""

    def __init__(self) -> None:
        self._engine = PrivacyEngine(default_ruleset())

    def start(self) -> None:
        """Nothing to start."""

    def wait_ready(self) -> None:
        """Always ready."""

    def analyze(
        self, text: str, profile: Profile | None = None, watchlist: Sequence[WatchTerm] = ()
    ) -> list[Span]:
        return self._engine.analyze(text, profile, watchlist)

    def close(self) -> None:
        """Nothing to stop."""


@asynccontextmanager
async def running_env(
    directory: Path,
    monthly_usd: int = 1000,
    *,
    worker_pool: bool = False,
    embedding: Literal["fake-1024"] | None = None,
) -> AsyncIterator[Env]:
    """Clean tables, initialized keys and an application inside its lifespan.

    `worker_pool` uses the redactor of production: two processes with the language model
    (PF_REDACTOR_MODEL); it needs several seconds to start. With `embedding` the vectors of
    questions are asked at the socket embed.sock in `directory`.
    """
    configure_logging(stream=io.StringIO())
    for name in ("pepper", "kek"):
        (directory / name).write_bytes(secrets.token_bytes(32))
    settings = Settings(
        env="test",
        db_name=os.environ["PF_CHAT_TEST_DB"],
        kdf_test_params=True,
        pepper_file=directory / "pepper",
        kek_keyfile=directory / "kek",
        monthly_budget_usd=Decimal(monthly_usd),
        embedding_model=embedding,
        embedding_socket=directory / "embed.sock",
    )
    owner = create_db_engine(settings, user=MIGRATION_USER)
    app = create_app(settings=settings, log_stream=io.StringIO())
    if not worker_pool:
        app.state.redactor_pool._pool = RulesInProcess()
    env = Env(settings, app, owner)
    await env.as_owner(_WIPE, _RESET_PROFILES, _ENABLE_FAST)
    keys = app.state.key_manager.keys
    assert isinstance(keys, KeyService)
    await keys.initialize((directory / "kek").read_bytes())
    try:
        async with app.router.lifespan_context(app):
            await asyncio.to_thread(app.state.redactor_pool.wait_ready)
            yield env
    finally:
        await env.as_owner(_WIPE, _RESET_PROFILES)
        await owner.dispose()


@asynccontextmanager
async def serving(app: FastAPI) -> AsyncIterator[int]:
    """The app behind a real uvicorn server on an ephemeral loopback port."""
    config = uvicorn.Config(app, host="127.0.0.1", port=0, lifespan="off", log_config=None)
    server = uvicorn.Server(config)
    sockets = [config.bind_socket()]
    task = asyncio.create_task(server.serve(sockets=sockets))
    try:
        while not server.started:
            await asyncio.sleep(0.01)
        yield int(sockets[0].getsockname()[1])
    finally:
        server.should_exit = True
        await task
