"""Coding profile (C7.3): hashes and identifiers of code are not secrets.

The allowlist only silences the entropy layer. Signature rules and context cues
always win, so ``token=<sha>`` stays a secret.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Final

from app.services.privacy.normalize import NormalizedText

FENCE_BASE64_THRESHOLD: Final = 5.0
FENCE_HEX_THRESHOLD: Final = 3.9

_ALLOWED: Final = tuple(
    re.compile(pattern)
    for pattern in (
        r"(?<![0-9A-Za-z])[0-9a-f]{40}(?![0-9A-Za-z])",
        r"(?i)(?<![0-9a-z])[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}(?![0-9a-z])",
        r"(?i)(?:sha-?(?:1|224|256|384|512)|md5|blake2b|checksum|digest|integrity|etag|commit)"
        r"[\"']?\s{0,4}[:=@ -]\s{0,4}[\"']?[a-z0-9+/_-]{20,}={0,2}",
        r"#(?:[0-9A-Fa-f]{8}|[0-9A-Fa-f]{6}|[0-9A-Fa-f]{3,4})(?![0-9A-Za-z])",
        r"data:[a-z]{1,20}/[a-z0-9.+-]{1,60};base64,[A-Za-z0-9+/]+={0,2}",
        r"(?m)^\s{0,40}(?:import|from|use|require|include|#include|package)\b[^\n]*",
    )
)
_FENCE: Final = re.compile(r"(?ms)^[ \t]{0,3}(`{3,}|~{3,})[^\n]*\n.*?(?:^[ \t]{0,3}\1|\Z)")


@dataclass(frozen=True, slots=True)
class Profile:
    """Detection switches of a project."""

    coding: bool = False
    mask_internal_hosts: bool = True


def allowed_ranges(view: NormalizedText) -> Iterator[tuple[int, int]]:
    """Yield the ranges the entropy layer must not report."""
    for pattern in _ALLOWED:
        for match in pattern.finditer(view.skeleton):
            yield match.span()


def fenced_ranges(view: NormalizedText) -> Iterator[tuple[int, int]]:
    """Yield the ranges of fenced code blocks."""
    for match in _FENCE.finditer(view.skeleton):
        yield match.span()
