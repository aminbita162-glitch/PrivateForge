"""Sandbox body of an image job (C8 steps 2 and 3): decode, clean, read.

The decode step writes raw RGB pixels, so the worker never has to parse an image format. The
OCR step writes every reading in coordinates of the picture. Nothing here decides what is
sensitive.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import numpy as np
from numpy.typing import NDArray
from PIL import Image, ImageOps

from app.services.files.validate import IMAGE_FORMATS, IMAGE_MAX_SIDE
from app.workers.ocr import (
    OcrEngine,
    OcrError,
    OcrWord,
    Polygon,
    TesseractEngine,
    build_second_engine,
)

PIXELS: Final = "pixels.rgb"
SIZE: Final = "size.json"
READING: Final = "reading.json"
#: The engines never see a picture with a longer side than this (time and memory).
OCR_MAX_SIDE: Final = 4000
UPSCALE: Final = 2.0
#: Skew search: +/- 20 degrees; a smaller angle than MIN_SKEW is left alone.
SKEW_LIMIT: Final = 20.0
MIN_SKEW: Final = 0.4
_SKEW_SIDE: Final = 800
_DARK: Final = 110

Array = NDArray[np.float64]


@dataclass(frozen=True)
class View:
    """A picture for the engines and the way back to the original coordinates."""

    name: str
    image: Image.Image
    restore: Callable[[float, float], tuple[float, float]]


def decode(source: Path) -> Image.Image:
    """Safe decode: allowed formats only, bounded size, upright, RGB, metadata dropped."""
    Image.MAX_IMAGE_PIXELS = IMAGE_MAX_SIDE * IMAGE_MAX_SIDE
    with Image.open(source, formats=IMAGE_FORMATS) as opened:
        if max(opened.size) > IMAGE_MAX_SIDE:
            msg = "image too large"
            raise ValueError(msg)
        opened.load()
        upright = ImageOps.exif_transpose(opened)
        if upright.mode in ("RGBA", "LA", "PA") or "transparency" in upright.info:
            layer = upright.convert("RGBA")
            white = Image.new("RGBA", layer.size, (255, 255, 255, 255))
            upright = Image.alpha_composite(white, layer)
        flat = upright.convert("RGB")
    # A new object from the pixels: EXIF, ICC and GPS cannot be carried over.
    return Image.frombytes("RGB", flat.size, flat.tobytes())


def _ink(gray: Image.Image) -> Array:
    """Distance of every pixel from the background, so dark themes need no special case."""
    pixels = np.asarray(gray, dtype=np.float64)
    return np.abs(pixels - float(np.median(pixels)))


def skew_angle(gray: Image.Image) -> float:
    """The rotation (degrees) that makes the text lines horizontal: the sharpest row profile."""
    small = gray.copy()
    small.thumbnail((_SKEW_SIDE, _SKEW_SIDE))
    ink = Image.fromarray(np.clip(_ink(small), 0, 255).astype(np.uint8))

    def sharpness(angle: float) -> float:
        turned = np.asarray(ink.rotate(angle, resample=Image.Resampling.BILINEAR), dtype=np.float64)
        profile = turned.sum(axis=1)
        return float(np.square(np.diff(profile)).sum())

    best = max(np.arange(-SKEW_LIMIT, SKEW_LIMIT + 1.0, 1.0), key=sharpness)
    fine = max(np.arange(best - 1.0, best + 1.01, 0.2), key=sharpness)
    return 0.0 if abs(fine) < MIN_SKEW else float(fine)


def scale_for(size: tuple[int, int], wanted: float) -> float:
    return min(wanted, OCR_MAX_SIDE / max(size))


def original_view(image: Image.Image) -> View:
    factor = scale_for(image.size, 1.0)
    size = (max(1, round(image.width * factor)), max(1, round(image.height * factor)))
    shown = image if factor == 1.0 else image.resize(size, Image.Resampling.LANCZOS)
    return View("original", shown, lambda x, y: (x / factor, y / factor))


def prepared_view(image: Image.Image) -> View:
    """Deskewed, dark on light, full contrast, 2x (C8 step 3)."""
    gray = image.convert("L")
    angle = skew_angle(gray)
    if float(np.median(np.asarray(gray))) < _DARK:
        gray = ImageOps.invert(gray)
    paper = int(np.median(np.asarray(gray)))
    turned = gray
    if angle:
        turned = gray.rotate(angle, resample=Image.Resampling.BICUBIC, expand=True, fillcolor=paper)
    factor = scale_for(turned.size, UPSCALE)
    size = (max(1, round(turned.width * factor)), max(1, round(turned.height * factor)))
    shown = ImageOps.autocontrast(turned.resize(size, Image.Resampling.LANCZOS), cutoff=1)
    cos, sin = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    middle = (image.width / 2, image.height / 2)
    turned_middle = (turned.width / 2, turned.height / 2)

    def restore(x: float, y: float) -> tuple[float, float]:
        dx, dy = x / factor - turned_middle[0], y / factor - turned_middle[1]
        return middle[0] + dx * cos - dy * sin, middle[1] + dx * sin + dy * cos

    return View("prepared", shown, restore)


def _restored(view: View, polygon: Polygon) -> list[list[float]]:
    return [[round(value, 1) for value in view.restore(x, y)] for x, y in polygon]


def _row(view: View, word: OcrWord) -> dict[str, object]:
    return {
        "text": word.text,
        "polygon": _restored(view, word.polygon),
        "confidence": round(word.confidence, 1),
        "line": word.line,
    }


def _reading(view: View, engine: OcrEngine) -> dict[str, object]:
    """One engine on one view; a failed run is reported, not skipped."""
    words: list[dict[str, object]] = []
    failed = False
    try:
        words = [_row(view, word) for word in engine.words(view.image)]
    except OcrError:
        failed = True
    return {"engine": engine.name, "view": view.name, "failed": failed, "words": words}


def read_page(image: Image.Image) -> list[dict[str, object]]:
    """A scanned document page: its text is used, never its picture, so one engine is enough."""
    return [_reading(original_view(image), TesseractEngine())]


def run_decode(payload: dict[str, object]) -> None:
    """Entry point of the task kind `image.decode`."""
    out = Path(str(payload["output"]))
    image = decode(Path(str(payload["input"])))
    (out / PIXELS).write_bytes(image.tobytes())
    size = {"width": image.width, "height": image.height}
    (out / SIZE).write_text(json.dumps(size), encoding="utf-8")


def run_ocr(payload: dict[str, object]) -> None:
    """Entry point of the task kind `image.ocr`; reads the pixels of the decode step."""
    out = Path(str(payload["output"]))
    size = (int(str(payload["width"])), int(str(payload["height"])))
    image = Image.frombytes("RGB", size, (out / PIXELS).read_bytes())
    engines: list[OcrEngine] = [TesseractEngine()]
    second = build_second_engine() if payload["second_engine"] is True else None
    if second is not None:
        engines.append(second)
    views = (original_view(image), prepared_view(image))
    report = {
        "engines": [engine.name for engine in engines],
        "readings": [_reading(view, engine) for view in views for engine in engines],
    }
    (out / READING).write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
