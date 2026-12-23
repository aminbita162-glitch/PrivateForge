"""Layer L2: long random tokens in base64 or hex alphabets."""

import math
import re
from collections import Counter
from typing import Final

from app.services.privacy.detectors.base import Detection, SpanClass
from app.services.privacy.normalize import NormalizedText

DEFAULT_BASE64_THRESHOLD: Final = 4.0
DEFAULT_HEX_THRESHOLD: Final = 3.0

_TOKEN: Final = re.compile(r"(?<![A-Za-z0-9+/_=-])[A-Za-z0-9+/_-]{20,}={0,2}(?![A-Za-z0-9+/_=-])")
_HEX: Final = re.compile(r"[0-9a-f]+|[0-9A-F]+")
_CLASSES: Final = (re.compile(r"[a-z]"), re.compile(r"[A-Z]"), re.compile(r"[0-9]"))


def shannon_entropy(token: str) -> float:
    """Return the entropy of a token in bits per character."""
    size = len(token)
    return -sum(n / size * math.log2(n / size) for n in Counter(token).values())


class EntropyDetector:
    """Report tokens whose entropy is above the threshold of their alphabet."""

    def __init__(
        self,
        base64_threshold: float = DEFAULT_BASE64_THRESHOLD,
        hex_threshold: float = DEFAULT_HEX_THRESHOLD,
    ) -> None:
        self._base64_threshold = base64_threshold
        self._hex_threshold = hex_threshold

    def _is_random(self, token: str) -> bool:
        if token.isdigit():
            return False
        if _HEX.fullmatch(token):
            return shannon_entropy(token) > self._hex_threshold
        if not all(pattern.search(token) for pattern in _CLASSES):
            return False
        return shannon_entropy(token) > self._base64_threshold

    def detect(self, view: NormalizedText) -> list[Detection]:
        """Return the random-looking tokens of the text."""
        return [
            Detection(
                start=match.start(),
                end=match.end(),
                kind="high_entropy",
                span_class=SpanClass.S,
                detector="entropy",
                value=view.text[match.start() : match.end()],
            )
            for match in _TOKEN.finditer(view.skeleton)
            if self._is_random(match.group())
        ]
