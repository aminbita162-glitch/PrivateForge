"""The honeytoken canary finds a planted leak and opens the circuit (C7.4, ADD-20)."""

from __future__ import annotations

import io
import os
from pathlib import Path

import pytest

from app.core.errors import ApiError
from app.core.logging import configure_logging
from app.services.chat.service import SendRequest
from app.services.privacy.engine import Span
from chat_env import RulesInProcess, running_env
from nightly_canary import CIRCUIT_REASON, run_canary


class BlindRules(RulesInProcess):
    """A redactor that finds nothing: the bug the canary exists for."""

    def analyze(self, text: str, *_: object, **__: object) -> list[Span]:
        return []


async def test_clean_run_and_planted_leak(tmp_path: Path) -> None:
    if "PF_CHAT_TEST_DB" not in os.environ:
        pytest.fail("tests/chat needs PF_CHAT_TEST_DB (run via scripts/net.sh db)")
    logs = io.StringIO()
    async with running_env(tmp_path) as env:
        configure_logging(stream=logs)
        assert await run_canary(env, logs) == []
        assert (await env.budget.status()).trips == []
        env.app.state.redactor_pool._pool = BlindRules()
        found = await run_canary(env, logs)
        assert "payload: lexical/github_token" in found
        assert not [line for line in found if "semantic" in line]
        assert (await env.budget.status()).trips == [CIRCUIT_REASON]
        assert "privacy.honeytoken_found" in logs.getvalue()
        user = (await env.user()).id
        view = await env.chat.conversations.create(
            user, title=None, sensitivity="SENSITIVE", profile_id=None
        )
        with pytest.raises(ApiError) as caught:
            await env.chat.send(user, view.row.id, SendRequest(key="k" * 16, content="hi"))
        assert caught.value.code == "BUDGET_CIRCUIT_OPEN"
