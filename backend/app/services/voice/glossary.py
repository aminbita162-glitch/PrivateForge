"""Technical terms of the user, from the encrypted settings (C2 user_settings, Phase 14 D3)."""

from __future__ import annotations

import uuid
from typing import Final, Protocol

from app.core.crypto.columns import EncryptedJSON, Sealed
from app.core.crypto.registry import KeyService

#: The recognizer keeps about 200 tokens of its prompt, so more would only push out the first.
MAX_PROMPT_CHARS: Final = 600


class SettingsStore(Protocol):
    async def user_settings(self, user_id: uuid.UUID) -> Sealed | None: ...


def prompt_of(terms: object) -> str | None:
    """The terms as one line of text, as many as fit; None without any."""
    if not isinstance(terms, list):
        return None
    kept: list[str] = []
    length = 0
    for term in terms:
        text = " ".join(term.split()) if isinstance(term, str) else ""
        length += len(text) + 2
        if length > MAX_PROMPT_CHARS:
            break
        if text:
            kept.append(text)
    return ", ".join(kept) or None


class Glossary:
    def __init__(self, store: SettingsStore, keys: KeyService) -> None:
        self._store = store
        self._keys = keys

    async def prompt(self, user_id: uuid.UUID) -> str | None:
        sealed = await self._store.user_settings(user_id)
        if sealed is None:
            return None
        settings = EncryptedJSON.open(
            self._keys, table="user_settings", column="settings_enc", row_id=user_id, sealed=sealed
        )
        return prompt_of(settings.get("glossary")) if isinstance(settings, dict) else None
