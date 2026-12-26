"""Settings of a user (C2 user_settings, Phase 15 D6): watchlist, glossary, default sensitivity,
the escrow flag and the public offline key (Phase 16).

The row is one encrypted JSON value. Whoever cannot read it must not send anything: the watchlist
says what has to be hidden, so a missing row means "no terms", but a damaged one is an error.
"""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass
from typing import Annotated, Final, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from app.core.crypto.columns import ColumnRef, EncryptedJSON, Sealed
from app.core.crypto.registry import KeyService
from app.core.errors import ApiError
from app.services.audit import Action, AuditEvent
from app.services.privacy.detectors.watchlist import WatchlistDetector, WatchTerm
from app.services.privacy.normalize import normalize
from app.services.privacy.redaction import Redactor

MAX_TERMS: Final = 200
_TABLE: Final = "user_settings"
_COLUMN: Final = "settings_enc"
#: Texts on which a careless pattern runs into its time limit.
_PROBES: Final = tuple(sign * 5_000 + "!" for sign in ("a", "0", " ", "a ", "a1-"))

Term = Annotated[str, Field(min_length=1, max_length=200, pattern=r"\S")]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class WatchItem(_Model):
    text: Term = Field(repr=False)
    #: A regular expression instead of a literal text.
    is_regex: bool = False


class UserSettings(_Model):
    #: For new chats outside of a project.
    default_sensitivity: Literal["PUBLIC", "SENSITIVE", "LOCAL_ONLY"] = "SENSITIVE"
    #: Always replaced before anything is sent.
    watchlist: tuple[WatchItem, ...] = Field(default=(), max_length=MAX_TERMS, repr=False)
    #: Technical terms that dictation should recognize.
    glossary: tuple[Term, ...] = Field(default=(), max_length=MAX_TERMS, repr=False)
    #: The owner has the backup password and the KEK on paper and on USB (Phase 16 D2).
    escrow_confirmed: bool = False

    @property
    def watch_terms(self) -> tuple[WatchTerm, ...]:
        return tuple(WatchTerm(item.text, item.is_regex) for item in self.watchlist)


class StoredSettings(UserSettings):
    """The row. What is only here can be neither read nor changed through the API."""

    #: Public minisign key that authorizes operations of class C2 (ADR-017); set by pfctl.
    offline_key: str | None = None

    @property
    def visible(self) -> UserSettings:
        return UserSettings.model_validate(self.model_dump(exclude={"offline_key"}))


class SettingsReader(Protocol):
    async def get(self, user_id: uuid.UUID) -> UserSettings: ...


class SettingsRows(Protocol):
    async def user_settings(self, user_id: uuid.UUID) -> Sealed | None: ...

    async def save_settings(self, user_id: uuid.UUID, sealed: Sealed, event: AuditEvent) -> None:
        """Store the row and the audit event in one transaction."""
        ...


def _unusable(items: tuple[WatchItem, ...]) -> int | None:
    """Index of the first term that is no pattern, or one that takes too long."""
    for index, item in enumerate(items):
        try:
            detector = WatchlistDetector([WatchTerm(item.text, item.is_regex)])
            if item.is_regex:
                for probe in _PROBES:
                    detector.detect(normalize(probe))
        except (ValueError, TimeoutError):
            return index
    return None


@dataclass(frozen=True)
class UserSettingsService:
    rows: SettingsRows
    keys: KeyService

    async def get(self, user_id: uuid.UUID) -> UserSettings:
        return (await self._stored(user_id)).visible

    async def _stored(self, user_id: uuid.UUID) -> StoredSettings:
        sealed = await self.rows.user_settings(user_id)
        if sealed is None:
            return StoredSettings()
        value = EncryptedJSON.open(
            self.keys, table=_TABLE, column=_COLUMN, row_id=user_id, sealed=sealed
        )
        return StoredSettings.model_validate(value)

    async def _store(self, user_id: uuid.UUID, settings: StoredSettings, event: AuditEvent) -> None:
        ref = ColumnRef(_TABLE, _COLUMN, user_id, self.keys.active_global())
        sealed = await EncryptedJSON.seal(self.keys, ref, settings.model_dump(mode="json"))
        await self.rows.save_settings(user_id, sealed, event)

    async def offline_key(self, user_id: uuid.UUID) -> str | None:
        return (await self._stored(user_id)).offline_key

    async def set_offline_key(self, user_id: uuid.UUID, key: str) -> None:
        """Only pfctl calls this, after the KEK was proven."""
        stored = (await self._stored(user_id)).model_copy(update={"offline_key": key})
        await self._store(user_id, stored, AuditEvent(Action.OFFLINE_KEY_SET, target=str(user_id)))

    async def forget_escrow(self, user_id: uuid.UUID) -> None:
        """The paper does not match any more, so the warning comes back."""
        stored = await self._stored(user_id)
        if stored.escrow_confirmed:
            event = AuditEvent(Action.POLICY_CHANGE, target="escrow_confirmed")
            changed = stored.model_copy(update={"escrow_confirmed": False})
            await self._store(user_id, changed, event)

    async def save(self, user_id: uuid.UUID, settings: UserSettings, redactor: Redactor) -> None:
        index = await asyncio.to_thread(_unusable, settings.watchlist)
        if index is not None:
            raise ApiError(422, "WATCHLIST_INVALID", details={"index": index})
        # A secret is never stored (C7), also not as something to look for.
        texts = [*(item.text for item in settings.watchlist), *settings.glossary]
        if (await redactor.mask_secrets("\n".join(texts))).report.secrets_masked:
            raise ApiError(422, "SETTINGS_HAVE_SECRET")
        key = await self.offline_key(user_id)
        stored = StoredSettings(**settings.model_dump(), offline_key=key)
        event = AuditEvent(Action.POLICY_CHANGE, actor=user_id, target="user_settings")
        await self._store(user_id, stored, event)
