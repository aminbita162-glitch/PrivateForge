"""Findings of texts that were checked before, so that a long conversation stays fast.

Every question sends the earlier turns again, and they do not change. Without this the redactor
reads the whole conversation for each question. The engine gives the same result for the same
text, watchlist and rules, and the rules are fixed for the life of the process, so a result can
be used again. Only results are kept, never a failure: a text without one is always checked.

The values found are plain text. They stay in the memory of the process like the lexical index,
within fixed limits, and go when their conversation is deleted or purged.
"""

from __future__ import annotations

import hashlib
import uuid
from collections import OrderedDict
from collections.abc import Sequence
from typing import Final

from app.services.privacy.detectors.watchlist import WatchTerm
from app.services.privacy.engine import Span

MAX_TEXTS: Final = 1024
#: Of all texts together; a text with more findings than this is not kept.
MAX_SPANS: Final = 20_000

type _Key = tuple[uuid.UUID, bytes, tuple[WatchTerm, ...]]


class Findings:
    def __init__(self, max_texts: int = MAX_TEXTS, max_spans: int = MAX_SPANS) -> None:
        self._max_texts = max_texts
        self._max_spans = max_spans
        self._known: OrderedDict[_Key, tuple[Span, ...]] = OrderedDict()
        self._spans = 0

    def __len__(self) -> int:
        return len(self._known)

    @staticmethod
    def _key(conversation_id: uuid.UUID, text: str, watchlist: Sequence[WatchTerm]) -> _Key:
        digest = hashlib.sha256(text.encode("utf-8", "surrogatepass")).digest()
        return conversation_id, digest, tuple(watchlist)

    def get(
        self, conversation_id: uuid.UUID, text: str, watchlist: Sequence[WatchTerm]
    ) -> Sequence[Span] | None:
        """The findings of this text; None = it has to be checked."""
        key = self._key(conversation_id, text, watchlist)
        found = self._known.get(key)
        if found is not None:
            self._known.move_to_end(key)
        return found

    def keep(
        self,
        conversation_id: uuid.UUID,
        text: str,
        watchlist: Sequence[WatchTerm],
        spans: Sequence[Span],
    ) -> None:
        """Remember a result; the ones not used for the longest time make room."""
        key = self._key(conversation_id, text, watchlist)
        if key in self._known or len(spans) > self._max_spans:
            return
        self._known[key] = tuple(spans)
        self._spans += len(spans)
        while len(self._known) > self._max_texts or self._spans > self._max_spans:
            _, dropped = self._known.popitem(last=False)
            self._spans -= len(dropped)

    def forget(self, conversation_id: uuid.UUID) -> None:
        """Nothing of a deleted conversation stays."""
        for key in [key for key in self._known if key[0] == conversation_id]:
            self._spans -= len(self._known.pop(key))
