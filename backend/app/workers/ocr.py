"""OCR engines (Phase 12 D4, ADR-014): one interface, two implementations.

An engine yields words with a corner polygon, a line number and a 0..100 confidence. Both
engines read the picture and a preprocessed copy of it (C8 step 3), which gives up to four
readings; the image pipeline runs the redactor over each of them and blacks out the union.

This module runs only inside the sandbox process (app.workers.task). Tesseract is a
subprocess with a deadline of its own and the pinned language data (TESSDATA_PREFIX). The
second engine is loaded lazily: when it cannot be loaded on an architecture, the system is
in OCR-TEXT-ONLY mode and images are never sent.
"""

from __future__ import annotations

import importlib
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Protocol

import numpy as np
from PIL import Image

#: Corner points in pixels: top left, top right, bottom right, bottom left.
Polygon = tuple[tuple[float, float], ...]

#: Deadline of one Tesseract run inside the 60 s image job (C8).
TESSERACT_TIMEOUT_S: Final = 25.0
LANGUAGES: Final = "eng+fas"
_WORD_LEVEL: Final = "5"


class OcrError(Exception):
    """An engine could not produce output; the image is UNRELIABLE (C8 step 5)."""

    def __init__(self, engine: str) -> None:
        super().__init__(f"ocr engine failed: {engine}")
        self.engine = engine


@dataclass(frozen=True)
class OcrWord:
    """A word (engine 1) or a text line (engine 2)."""

    text: str
    polygon: Polygon
    confidence: float
    line: int


class OcrEngine(Protocol):
    name: str

    def words(self, image: Image.Image) -> list[OcrWord]:
        """Words in reading order; OcrError when the engine failed."""
        ...


def rectangle(left: float, top: float, right: float, bottom: float) -> Polygon:
    return ((left, top), (right, top), (right, bottom), (left, bottom))


class TesseractEngine:
    """Engine 1 (mandatory)."""

    name = "tesseract"

    def words(self, image: Image.Image) -> list[OcrWord]:
        with tempfile.TemporaryDirectory(prefix="pf-ocr-") as tmp:
            source = Path(tmp) / "input.png"
            image.save(source, format="PNG", compress_level=1)
            # A parameter, not the "tsv" config file: that is not part of the pinned data.
            argv = ["tesseract", str(source), "stdout", "-l", LANGUAGES, "--psm", "11"]
            argv += ["-c", "tessedit_create_tsv=1"]
            try:
                completed = subprocess.run(  # noqa: S603 - constant argument list (R-065)
                    argv, capture_output=True, timeout=TESSERACT_TIMEOUT_S, check=True
                )
            except (OSError, subprocess.SubprocessError):
                raise OcrError(self.name) from None
        return parse_tsv(completed.stdout.decode("utf-8", "replace"))


def parse_tsv(tsv: str) -> list[OcrWord]:
    """Word rows of the Tesseract TSV output."""
    lines = tsv.splitlines()
    header = lines[0].split("\t") if lines else []
    words: list[OcrWord] = []
    numbers: dict[tuple[str, ...], int] = {}
    for line in lines[1:]:
        row = dict(zip(header, line.split("\t"), strict=False))
        text = row.get("text", "").strip()
        if row.get("level") != _WORD_LEVEL or not text:
            continue
        try:
            left, top = int(row["left"]), int(row["top"])
            right, bottom = left + int(row["width"]), top + int(row["height"])
            confidence = float(row["conf"])
            key = (row["block_num"], row["par_num"], row["line_num"])
        except (KeyError, ValueError):
            raise OcrError("tesseract") from None
        number = numbers.setdefault(key, len(numbers))
        polygon = rectangle(left, top, right, bottom)
        words.append(OcrWord(text, polygon, max(confidence, 0.0), number))
    return words


#: Rows of (corner points, text, score), or None for an image without text.
_Rows = list[tuple[list[list[float]], str, float]]
_Recognizer = Callable[[object], tuple[_Rows | None, object]]


class RapidOcrEngine:
    """Engine 2 (ADR-014 addendum): RapidOCR on onnxruntime, models inside the wheel."""

    name = "rapidocr"

    def __init__(self) -> None:
        # Loaded here: a missing engine means OCR-TEXT-ONLY, not a crash (D4).
        module = importlib.import_module("rapidocr_onnxruntime")
        self._engine: _Recognizer = module.RapidOCR(intra_op_num_threads=1, inter_op_num_threads=1)

    def words(self, image: Image.Image) -> list[OcrWord]:
        try:
            rows, _ = self._engine(np.asarray(image.convert("RGB")))
        except Exception:  # noqa: BLE001 - any failure inside the engine is an OCR failure
            raise OcrError(self.name) from None
        return [
            OcrWord(
                text=str(text).strip(),
                polygon=tuple((float(x), float(y)) for x, y in corners),
                confidence=max(0.0, min(100.0, float(score) * 100.0)),
                line=number,
            )
            for number, (corners, text, score) in enumerate(rows or [])
            if str(text).strip()
        ]


def build_second_engine() -> OcrEngine | None:
    """The second engine, or None when it cannot be loaded here (OCR-TEXT-ONLY)."""
    try:
        return RapidOcrEngine()
    except (ImportError, OSError, RuntimeError, ValueError, AttributeError):
        return None
