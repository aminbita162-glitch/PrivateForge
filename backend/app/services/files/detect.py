"""True type detection through libmagic (C8): the system library is loaded
lazily so that unit runs without the library can import the service package;
the worker and backend images always carry it.

libmagic answers from a small prefix of the content, never from the name the
owner chose, so a renamed executable cannot pass as an image (D10).
"""

from __future__ import annotations

import importlib
from typing import Final, Protocol, runtime_checkable

#: How much of the content libmagic needs to decide (C8: detection on content).
SNIFF_BYTES: Final = 2048


@runtime_checkable
class _Libmagic(Protocol):
    def from_buffer(self, buffer: bytes, mime: bool = True) -> str: ...


def detect_mime(head: bytes) -> str:
    """The MIME type libmagic reports for the content prefix `head`.

    Raises ImportError when the system library is missing; callers translate
    that into a fail-closed refusal, never into a bypass.
    """
    # The wheel ships no stubs; the Protocol types the use.
    detector: object = importlib.import_module("magic")
    if not isinstance(detector, _Libmagic):
        msg = "unexpected libmagic binding"
        raise ImportError(msg)
    return str(detector.from_buffer(head, mime=True))
