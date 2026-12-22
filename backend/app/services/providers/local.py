"""Local model provider: interface only, implemented in Phase 11."""

from __future__ import annotations

from collections.abc import AsyncGenerator

from app.services.providers.base import DomainEvent, ErrorCode, Payload, StreamError


class LocalProvider:
    """Answers PROVIDER_UNAVAILABLE and never falls back to another provider (C12)."""

    async def stream(self, payload: Payload) -> AsyncGenerator[DomainEvent]:
        del payload
        yield StreamError(ErrorCode.PROVIDER_UNAVAILABLE)
