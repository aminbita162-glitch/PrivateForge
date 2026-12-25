"""Key registry service (C3, D1): KEK check, global keys, conversation DEKs, counters, rotation.

Storage is behind the KeyStore protocol; app.db.keystore implements it on
key_registry / conversation_keys (pf_app, parameterized SQL). Every dek_id comes
from the conversation_keys identity sequence, so global and conversation keys
share one id space and a ciphertext header names exactly one key.

Counters (C3): DEK_global and K_audit uses are counted in memory, flushed to
key_registry.enc_count every FLUSH_EVERY uses and on shutdown, and the service
refuses further use and raises an alarm at the threshold (2^30, injectable).
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final, Protocol

import structlog

from app.core.crypto import aead
from app.core.crypto.aead import KEY_BYTES, CryptoError, DecryptionError
from app.core.crypto.compare import secure_compare
from app.core.crypto.keys import KeyRing, KeysLockedError, UnknownKeyError, zeroize

KIND_KEK_CHECK: Final = "KEK_CHECK"
KIND_DEK_GLOBAL: Final = "DEK_GLOBAL"
KIND_K_AUDIT: Final = "K_AUDIT"
GLOBAL_KINDS: Final = (KIND_DEK_GLOBAL, KIND_K_AUDIT)
#: Alarm and refusal threshold for counted keys (C3).
ENC_ALARM_THRESHOLD: Final = 2**30
#: Counter flush interval (C3).
FLUSH_EVERY: Final = 1000

log = structlog.get_logger("app.crypto")


class WrongKekError(CryptoError):
    """The KEK does not open the KEK check blob (wrong passphrase or keyfile)."""


class NotInitializedError(CryptoError):
    """key_registry holds no KEK check row: run pfctl init-keys first."""


class AlreadyInitializedError(CryptoError):
    """pfctl init-keys refuses to run on a non-empty key_registry."""


class EncryptionLimitError(CryptoError):
    """The key reached its use threshold; rotation is required."""


class StaleKekError(CryptoError):
    """The KEK in memory is no longer the active one (rotated by pfctl)."""


class RegistryInconsistentError(CryptoError):
    """Rows in the registry contradict each other (e.g. mixed kek_id)."""


@dataclass(frozen=True)
class RegistryRow:
    """One key_registry row (dek_id is None only for KEK_CHECK)."""

    kind: str
    kek_id: int
    dek_id: int | None
    wrapped: bytes
    enc_count: int = 0
    retired: bool = False


@dataclass(frozen=True)
class ConversationKeyRow:
    """One conversation_keys row."""

    conversation_id: uuid.UUID
    key_version: int
    kek_id: int
    dek_id: int
    dek_wrapped: bytes
    retired: bool = False


class KeyStore(Protocol):
    """Persistence of wrapped keys; every mutating call is one transaction."""

    async def registry_rows(self) -> list[RegistryRow]: ...

    async def next_dek_id(self) -> int: ...

    async def insert_registry(
        self, rows: Sequence[RegistryRow], *, retire_kinds: Sequence[str], active_kek_id: int | None
    ) -> None: ...

    async def set_enc_counts(self, counts: Mapping[int, int]) -> None: ...

    async def conversation_keys(self, conversation_id: uuid.UUID) -> list[ConversationKeyRow]: ...

    async def all_conversation_keys(self) -> list[ConversationKeyRow]: ...

    async def insert_conversation_key(self, row: ConversationKeyRow) -> None: ...

    async def apply_kek_rotation(
        self,
        *,
        old_kek_id: int,
        new_kek_id: int,
        new_check: bytes,
        registry_wrapped: Mapping[int, bytes],
        conversation_wrapped: Mapping[int, bytes],
    ) -> None: ...


@dataclass(frozen=True)
class KeyUse:
    """How often a counted key was used, and when it has to be rotated at the latest."""

    kind: str
    dek_id: int
    uses: int
    limit: int
    active: bool


@dataclass
class _Family:
    """Which key family a loaded dek_id belongs to (for re-encryption targets)."""

    kind: str
    conversation_id: uuid.UUID | None = None
    key_version: int | None = None


@dataclass(frozen=True)
class _RotationPair:
    """Source and target KEK of one re-wrap pass (rotate_kek)."""

    old_kek: bytes
    old_kek_id: int
    new_kek: bytes
    new_kek_id: int


@dataclass(frozen=True)
class KekRotationPlan:
    """What pfctl keys rotate-kek re-wraps (also the --dry-run report)."""

    old_kek_id: int
    new_kek_id: int
    registry_keys: int
    conversation_keys: int


@dataclass
class _Counter:
    persisted: int
    current: int = field(default=0)


class KeyService:
    """Unlock, key lookup, sealing/opening of column values, counters, rotation."""

    def __init__(
        self,
        store: KeyStore,
        ring: KeyRing | None = None,
        *,
        alarm_threshold: int = ENC_ALARM_THRESHOLD,
        flush_every: int = FLUSH_EVERY,
    ) -> None:
        if alarm_threshold < 1 or flush_every < 1:
            msg = "threshold and flush interval must be positive"
            raise ValueError(msg)
        self.store = store
        self.ring = ring or KeyRing()
        self._threshold = alarm_threshold
        self._flush_every = flush_every
        self._counters: dict[int, _Counter] = {}
        self._families: dict[int, _Family] = {}
        self._active_global: dict[str, int] = {}
        self._active_conversation: dict[uuid.UUID, int] = {}

    # -- state -------------------------------------------------------------

    @property
    def unlocked(self) -> bool:
        return self.ring.unlocked

    def lock(self) -> None:
        """Forget all keys and per-unlock state (counters must be flushed first)."""
        self.ring.lock()
        self._counters.clear()
        self._families.clear()
        self._active_global.clear()
        self._active_conversation.clear()

    def active_global(self, kind: str = KIND_DEK_GLOBAL) -> int:
        """dek_id of the active DEK_GLOBAL (or K_AUDIT)."""
        if not self.ring.unlocked:
            raise KeysLockedError
        dek_id = self._active_global.get(kind)
        if dek_id is None:
            raise UnknownKeyError
        return dek_id

    # -- unlock ------------------------------------------------------------

    @staticmethod
    def active_check_ids(rows: Sequence[RegistryRow]) -> list[int]:
        """kek_ids of the non-retired KEK check rows (normally exactly one)."""
        return sorted(r.kek_id for r in rows if r.kind == KIND_KEK_CHECK and not r.retired)

    async def unlock(self, kek: bytearray) -> int:
        """Verify the KEK against KEK_CHECK, then load the global keys. Returns kek_id.

        The service takes ownership of `kek` (it is zeroized on failure).
        """
        try:
            rows = await self.store.registry_rows()
            kek_id = self._matching_check(rows, kek)
            self.lock()
            self.ring.unlock(kek, kek_id)
        except BaseException:
            zeroize(kek)
            raise
        try:
            self._load_global(rows, kek_id)
        except BaseException:
            self.lock()
            raise
        log.info("keys.unlocked", kek_id=kek_id, keys=len(self._families))
        return kek_id

    def _matching_check(self, rows: Sequence[RegistryRow], kek: bytearray) -> int:
        checks = [r for r in rows if r.kind == KIND_KEK_CHECK and not r.retired]
        if not checks:
            raise NotInitializedError
        key = bytes(kek)
        for row in checks:
            if aead.verify_kek_check(key, kek_id=row.kek_id, blob=row.wrapped):
                return row.kek_id
        raise WrongKekError

    def _load_global(self, rows: Sequence[RegistryRow], kek_id: int) -> None:
        kek = self.ring.kek()
        for row in rows:
            if row.kind not in GLOBAL_KINDS:
                continue
            if row.dek_id is None or row.kek_id != kek_id:
                raise RegistryInconsistentError
            unwrapped = aead.unwrap_key(kek, kek_id=kek_id, dek_id=row.dek_id, wrapped=row.wrapped)
            self.ring.add(row.dek_id, unwrapped)
            self._families[row.dek_id] = _Family(kind=row.kind)
            self._counters[row.dek_id] = _Counter(persisted=row.enc_count, current=row.enc_count)
            if not row.retired:
                if row.kind in self._active_global:
                    raise RegistryInconsistentError
                self._active_global[row.kind] = row.dek_id
        for kind in GLOBAL_KINDS:
            if kind not in self._active_global:
                raise RegistryInconsistentError

    # -- initialization ----------------------------------------------------

    async def initialize(self, kek: bytes, *, kek_id: int = 1, dry_run: bool = False) -> list[str]:
        """pfctl init-keys: KEK_CHECK, DEK_global and K_audit. Returns the kinds created."""
        aead.check_kek_id(kek_id)
        if await self.store.registry_rows():
            raise AlreadyInitializedError
        kinds = [KIND_KEK_CHECK, KIND_DEK_GLOBAL, KIND_K_AUDIT]
        if dry_run:
            return kinds
        rows = [RegistryRow(KIND_KEK_CHECK, kek_id, None, aead.make_kek_check(kek, kek_id=kek_id))]
        for kind in GLOBAL_KINDS:
            dek_id = await self.store.next_dek_id()
            dek = os.urandom(KEY_BYTES)
            wrapped = aead.wrap_key(kek, kek_id=kek_id, dek_id=dek_id, key=dek)
            rows.append(RegistryRow(kind, kek_id, dek_id, wrapped))
        await self.store.insert_registry(rows, retire_kinds=(), active_kek_id=None)
        log.info("keys.initialized", kek_id=kek_id, kinds=kinds)
        return kinds

    # -- conversation keys -------------------------------------------------

    async def load_conversation(self, conversation_id: uuid.UUID) -> int | None:
        """Load every key version of a conversation; returns the active dek_id or None."""
        kek = self.ring.kek()
        kek_id = self.ring.kek_id
        active: int | None = None
        for row in await self.store.conversation_keys(conversation_id):
            if row.kek_id != kek_id:
                raise StaleKekError
            self.ring.add(
                row.dek_id,
                aead.unwrap_key(kek, kek_id=kek_id, dek_id=row.dek_id, wrapped=row.dek_wrapped),
            )
            self._families[row.dek_id] = _Family(
                kind="DEK_CONV", conversation_id=conversation_id, key_version=row.key_version
            )
            if not row.retired:
                active = row.dek_id
        if active is not None:
            self._active_conversation[conversation_id] = active
        return active

    async def load_all_conversations(self) -> int:
        """Load every conversation key (rekey and re-encryption jobs). Returns the count."""
        ids = {row.conversation_id for row in await self.store.all_conversation_keys()}
        for conversation_id in ids:
            await self.load_conversation(conversation_id)
        return len(ids)

    async def conversation_dek(self, conversation_id: uuid.UUID) -> int:
        """Active dek_id of the conversation, creating version 1 when none exists."""
        dek_id = self._active_conversation.get(conversation_id)
        if dek_id is None:
            dek_id = await self.load_conversation(conversation_id)
        if dek_id is None:
            dek_id = await self._new_conversation_version(conversation_id)
        return dek_id

    def key_version_of(self, dek_id: int) -> int:
        """key_version of a loaded conversation key (messages.key_version)."""
        family = self._families.get(dek_id)
        if family is None or family.key_version is None:
            raise UnknownKeyError
        return family.key_version

    async def _new_conversation_version(self, conversation_id: uuid.UUID) -> int:
        kek = self.ring.kek()
        kek_id = self.ring.kek_id
        existing = await self.store.conversation_keys(conversation_id)
        version = max((r.key_version for r in existing), default=0) + 1
        dek_id = await self.store.next_dek_id()
        dek = os.urandom(KEY_BYTES)
        wrapped = aead.wrap_key(kek, kek_id=kek_id, dek_id=dek_id, key=dek)
        await self.store.insert_conversation_key(
            ConversationKeyRow(conversation_id, version, kek_id, dek_id, wrapped)
        )
        self.ring.add(dek_id, dek)
        self._families[dek_id] = _Family("DEK_CONV", conversation_id, version)
        self._active_conversation[conversation_id] = dek_id
        return dek_id

    def forget_conversation(self, conversation_id: uuid.UUID) -> None:
        """Drop a purged conversation's keys from memory (crypto-shred, C3)."""
        self._active_conversation.pop(conversation_id, None)
        for dek_id, family in list(self._families.items()):
            if family.conversation_id == conversation_id:
                del self._families[dek_id]
                self.ring.forget(dek_id)

    # -- sealing -----------------------------------------------------------

    def _reserve(self, dek_id: int) -> None:
        counter = self._counters.get(dek_id)
        if counter is None:
            return
        if counter.current >= self._threshold:
            log.error("crypto.enc_count_alarm", dek_id=dek_id, threshold=self._threshold)
            raise EncryptionLimitError
        counter.current += 1

    def use_count(self, dek_id: int) -> int:
        """Current in-memory use count of a counted key."""
        counter = self._counters.get(dek_id)
        if counter is None:
            raise UnknownKeyError
        return counter.current

    def usage(self) -> list[KeyUse]:
        """Counters of the global keys; empty while locked."""
        return [
            KeyUse(
                kind=self._families[dek_id].kind,
                dek_id=dek_id,
                uses=counter.current,
                limit=self._threshold,
                active=dek_id in self._active_global.values(),
            )
            for dek_id, counter in sorted(self._counters.items())
        ]

    async def flush_counts(self, *, force: bool = False) -> None:
        """Persist counters that moved FLUSH_EVERY uses (or any movement with force)."""
        due = {
            dek_id: c.current
            for dek_id, c in self._counters.items()
            if c.current != c.persisted and (force or c.current - c.persisted >= self._flush_every)
        }
        if not due:
            return
        await self.store.set_enc_counts(due)
        for dek_id, value in due.items():
            self._counters[dek_id].persisted = value

    async def count_use(self, dek_id: int) -> None:
        """Count one use of a counted key (K_audit HMACs use this too)."""
        self.ring.key(dek_id)
        self._reserve(dek_id)
        await self.flush_counts()

    async def seal(
        self, *, dek_id: int, table: str, column: str, row_id: uuid.UUID, plaintext: bytes
    ) -> bytes:
        """Encrypt one column value with the given DEK (C3 format)."""
        key = self.ring.key(dek_id)
        self._reserve(dek_id)
        location = aead.Location(table=table, column=column, row_id=row_id)
        blob = aead.encrypt(
            key, kek_id=self.ring.kek_id, dek_id=dek_id, location=location, plaintext=plaintext
        )
        await self.flush_counts()
        return blob

    def open(self, *, table: str, column: str, row_id: uuid.UUID, blob: bytes) -> bytes:
        """Decrypt one column value; the key is chosen by the header dek_id."""
        header = aead.parse_header(blob)
        try:
            key = self.ring.key(header.dek_id)
        except UnknownKeyError:
            raise DecryptionError from None
        location = aead.Location(table=table, column=column, row_id=row_id)
        return aead.decrypt(key, location=location, blob=blob)

    def reencrypt_target(self, dek_id: int) -> int:
        """Active key of the same family as `dek_id` (DEK rotation target)."""
        family = self._families.get(dek_id)
        if family is None:
            raise UnknownKeyError
        if family.conversation_id is not None:
            return self._active_conversation[family.conversation_id]
        return self.active_global(family.kind)

    # -- rotation ----------------------------------------------------------

    async def rotate_global(
        self, kind: str = KIND_DEK_GLOBAL, *, dry_run: bool = False
    ) -> int | None:
        """New DEK_GLOBAL (or K_AUDIT) generation; the old one stays for reads."""
        if kind not in GLOBAL_KINDS:
            msg = "kind must be DEK_GLOBAL or K_AUDIT"
            raise ValueError(msg)
        kek = self.ring.kek()
        kek_id = self.ring.kek_id
        old = self.active_global(kind)
        if dry_run:
            return None
        await self.flush_counts(force=True)
        dek_id = await self.store.next_dek_id()
        dek = os.urandom(KEY_BYTES)
        wrapped = aead.wrap_key(kek, kek_id=kek_id, dek_id=dek_id, key=dek)
        row = RegistryRow(kind, kek_id, dek_id, wrapped)
        await self.store.insert_registry([row], retire_kinds=(kind,), active_kek_id=kek_id)
        self.ring.add(dek_id, dek)
        self._families[dek_id] = _Family(kind=kind)
        self._counters[dek_id] = _Counter(persisted=0)
        self._active_global[kind] = dek_id
        log.info("keys.rotated_dek", kind=kind, old_dek_id=old, new_dek_id=dek_id)
        return dek_id

    async def rotate_conversation(
        self, conversation_id: uuid.UUID, *, dry_run: bool = False
    ) -> int | None:
        """New key_version for a conversation; old versions stay for reads."""
        old = await self.load_conversation(conversation_id)
        if old is None:
            raise UnknownKeyError
        if dry_run:
            return None
        dek_id = await self._new_conversation_version(conversation_id)
        log.info("keys.rotated_dek", kind="DEK_CONV", old_dek_id=old, new_dek_id=dek_id)
        return dek_id

    async def rotate_kek(
        self, new_kek: bytes, *, new_kek_id: int | None = None, dry_run: bool = False
    ) -> KekRotationPlan:
        """Re-wrap every DEK under a new KEK in one transaction (C3).

        Every unwrap and re-wrap is verified before the store commits; the old
        KEK check row is retired in the same transaction. On success the ring
        holds the new KEK.
        """
        old_kek = self.ring.kek()
        old_kek_id = self.ring.kek_id
        target = old_kek_id + 1 if new_kek_id is None else aead.check_kek_id(new_kek_id)
        if target == old_kek_id or len(new_kek) != KEY_BYTES:
            msg = "the new KEK needs a new kek_id and 32 bytes"
            raise CryptoError(msg)
        await self.flush_counts(force=True)
        pair = _RotationPair(
            old_kek=old_kek, old_kek_id=old_kek_id, new_kek=new_kek, new_kek_id=target
        )
        registry: dict[int, bytes] = {}
        for row in await self.store.registry_rows():
            if row.kind in GLOBAL_KINDS and row.dek_id is not None:
                registry[row.dek_id] = self._rewrap(pair, row.dek_id, row.wrapped)
        conversation: dict[int, bytes] = {}
        for crow in await self.store.all_conversation_keys():
            conversation[crow.dek_id] = self._rewrap(pair, crow.dek_id, crow.dek_wrapped)
        plan = KekRotationPlan(old_kek_id, target, len(registry), len(conversation))
        if dry_run:
            return plan
        await self.store.apply_kek_rotation(
            old_kek_id=old_kek_id,
            new_kek_id=target,
            new_check=aead.make_kek_check(new_kek, kek_id=target),
            registry_wrapped=registry,
            conversation_wrapped=conversation,
        )
        await self.unlock(bytearray(new_kek))
        log.info(
            "keys.rotated_kek",
            old_kek_id=old_kek_id,
            new_kek_id=target,
            registry_keys=plan.registry_keys,
            conversation_keys=plan.conversation_keys,
        )
        return plan

    @staticmethod
    def _rewrap(pair: _RotationPair, dek_id: int, wrapped: bytes) -> bytes:
        dek = aead.unwrap_key(pair.old_kek, kek_id=pair.old_kek_id, dek_id=dek_id, wrapped=wrapped)
        rewrapped = aead.wrap_key(pair.new_kek, kek_id=pair.new_kek_id, dek_id=dek_id, key=dek)
        check = aead.unwrap_key(
            pair.new_kek, kek_id=pair.new_kek_id, dek_id=dek_id, wrapped=rewrapped
        )
        if not secure_compare(check, dek):
            raise RegistryInconsistentError
        return rewrapped
