"""V11 [M]: the image pipeline on the owner's own screenshots, for a look by eye.

Usage (through scripts/ocr_owner_check.sh): ocr_owner.py IN_DIR OUT_DIR
Writes OUT_DIR/<number>.png, the picture that an approval would show, and prints one line for
each picture: verdict and numbers by kind. Neither text nor file names are printed.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Final

from app.services.files.images import assess, parse_readings, sanitized_png
from app.services.privacy.detectors.ner import NerDetector
from app.services.privacy.engine import PrivacyEngine, Span
from app.services.privacy.ruleset import default_ruleset
from app.workers.imagetask import _reading, decode, original_view, prepared_view
from app.workers.ocr import RapidOcrEngine, TesseractEngine

SUFFIXES: Final = frozenset({".png", ".jpg", ".jpeg", ".webp"})
MODEL: Final = Path("/opt/models/en_core_web_md")


async def main(source: Path, target: Path) -> int:
    pictures = sorted(path for path in source.iterdir() if path.suffix.lower() in SUFFIXES)
    if not pictures:
        sys.stderr.write("FAIL: no png, jpg or webp file in the input directory\n")
        return 1
    engines = (TesseractEngine(), RapidOcrEngine())
    privacy = PrivacyEngine(default_ruleset(), NerDetector(MODEL))

    async def find(text: str) -> list[Span]:
        return privacy.analyze(text)

    for number, path in enumerate(pictures, start=1):
        image = decode(path)
        views = (original_view(image), prepared_view(image))
        readings = parse_readings([_reading(view, engine) for view in views for engine in engines])
        found = await assess(readings, find)
        verdict = "sendable after approval" if found.reliable else "blocked: UNRELIABLE"
        sys.stdout.write(
            f"{number:3d} {verdict} {json.dumps(dict(found.counts), sort_keys=True)}\n"
        )
        if found.reliable:
            clean = sanitized_png(image.tobytes(), image.size, found.areas)
            (target / f"{number:03d}.png").write_bytes(clean)
    sys.stdout.write(f"{len(pictures)} pictures read; look at every file in the output directory\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main(Path(sys.argv[1]), Path(sys.argv[2]))))
