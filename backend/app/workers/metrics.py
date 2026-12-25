"""Numbers of the worker (Phase 15 D2).

The worker has no port. It writes its lines to the tmpfs volume that only the backend shares, and
the backend adds them to its own (app.api.metrics).
"""

from __future__ import annotations

import os
from collections.abc import Iterable
from pathlib import Path
from typing import Final

from app.core.metrics import Counter, Histogram, Registry
from app.services.files.images import Reading

_ENGINES: Final = ("tesseract", "rapidocr")
_PERCENT: Final = (10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0, 80.0, 90.0, 95.0, 100.0)


class WorkerMetrics:
    def __init__(self, path: Path) -> None:
        self._path = path
        self._registry = Registry()
        self.confidence = self._registry.add(
            Histogram(
                "pf_ocr_confidence_percent",
                "Mean confidence of an OCR engine for one view of a picture.",
                {"engine": _ENGINES},
                _PERCENT,
            )
        )
        self.pictures = self._registry.add(
            Counter(
                "pf_ocr_pictures_total",
                "Pictures by result; an unreliable one is never sent.",
                {"result": ("reliable", "unreliable")},
            )
        )

    def picture(self, readings: Iterable[Reading], *, reliable: bool) -> None:
        for reading in readings:
            self.confidence.observe(reading.mean(), engine=reading.engine)
        self.pictures.inc(result="reliable" if reliable else "unreliable")
        self.write()

    def write(self) -> None:
        """Replace the file in one step; without the volume there is nobody who would read it."""
        part = self._path.with_name(self._path.name + ".part")
        try:
            part.write_text(self._registry.render(), encoding="ascii")
            part.chmod(0o640)
            os.replace(part, self._path)
        except OSError:
            part.unlink(missing_ok=True)
