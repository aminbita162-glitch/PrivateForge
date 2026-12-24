"""Secret recall of the image pipeline on the synthetic corpus (Phase 12 D4, D10, G20).

Every picture goes through the steps of the worker: decode, OCR with the engines, decision and
black boxes. A secret counts as hidden when at least 95 % of its outline is black in the
result; `black` is the mean share of the picture that was hidden. GOOD pictures must reach
99 %; in DEGRADED ones every secret must be hidden or the picture must be blocked as
unreliable, so a visible secret is a failure in both groups.

Usage: python tests/corpora/ocr_eval.py CORPUS_DIR [--engines NAMES] [--every N] [--report FILE]
Runs in the worker image (scripts/ocr_eval.sh); a report holds numbers and picture names only.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import multiprocessing
import os
import sys
import time
from collections import defaultdict
from collections.abc import Callable
from functools import cache, partial
from io import BytesIO
from pathlib import Path
from typing import Final

import numpy as np
from PIL import Image, ImageDraw

from app.services.files.images import assess, parse_readings, sanitized_png
from app.services.privacy.detectors.ner import NerDetector
from app.services.privacy.engine import PrivacyEngine, Span
from app.services.privacy.ruleset import default_ruleset
from app.workers.imagetask import _reading, decode, original_view, prepared_view
from app.workers.ocr import OcrEngine, RapidOcrEngine, TesseractEngine

ENGINES: Final[dict[str, Callable[[], OcrEngine]]] = {
    "tesseract": TesseractEngine,
    "rapidocr": RapidOcrEngine,
}
HIDDEN_SHARE: Final = 0.95
GOOD_RECALL: Final = 0.99

type Result = dict[str, object]


def hidden_share(image: Image.Image, corners: list[list[float]]) -> float:
    """How much of the outline of a secret is black."""
    mask = Image.new("1", image.size, 0)
    ImageDraw.Draw(mask).polygon([(x, y) for x, y in corners], fill=1)
    inside = np.asarray(mask)
    black = np.asarray(image.convert("L")) == 0
    return float(black[inside].mean())


@cache
def loaded(name: str) -> OcrEngine:
    return ENGINES[name]()


@cache
def analyzer(model: Path) -> PrivacyEngine:
    return PrivacyEngine(default_ruleset(), NerDetector(model))


async def evaluate(entry: Result, root: Path, engines: tuple[str, ...], model: Path) -> Result:
    built = [loaded(name) for name in engines]
    privacy = analyzer(model)
    started = time.monotonic()
    image = decode(root / "ocr_images" / f"{entry['image']}.png")
    views = (original_view(image), prepared_view(image))
    readings = parse_readings([_reading(view, engine) for view in views for engine in built])

    async def find(text: str) -> list[Span]:
        return privacy.analyze(text)

    found = await assess(readings, find)
    clean = Image.open(BytesIO(sanitized_png(image.tobytes(), image.size, found.areas)))
    secrets = entry["secrets"]
    assert isinstance(secrets, list)
    shares = {
        f"{number}:{secret['kind']}": round(hidden_share(clean, secret["corners"]), 3)
        for number, secret in enumerate(secrets)
    }
    good = entry["condition"] == "good" and entry["font"] == "normal"
    return {
        "image": entry["image"],
        "group": "GOOD" if good else "DEGRADED",
        "condition": entry["condition"],
        "reliable": found.reliable,
        "means": {f"{r.engine}/{r.view}": round(r.mean(), 1) for r in readings},
        "shares": shares,
        "black": round(float((np.asarray(clean.convert("L")) == 0).mean()), 3),
        "seconds": round(time.monotonic() - started, 1),
    }


def run_one(entry: Result, root: Path, engines: tuple[str, ...], model: Path) -> Result:
    return asyncio.run(evaluate(entry, root, engines, model))


def summary(results: list[Result]) -> dict[str, dict[str, float]]:
    totals: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for item in results:
        shares = item["shares"]
        assert isinstance(shares, dict)
        row = totals[str(item["group"])]
        hidden = sum(share >= HIDDEN_SHARE for share in shares.values())
        row["pictures"] += 1
        row["blocked"] += not item["reliable"]
        row["secrets"] += len(shares)
        row["hidden"] += hidden
        row["black"] += float(str(item["black"]))
        row["leaked"] += (len(shares) - hidden) if item["reliable"] else 0
    for row in totals.values():
        row["recall"] = round(row["hidden"] / row["secrets"], 4)
        row["black"] = round(row["black"] / row["pictures"], 3)
    return {name: dict(row) for name, row in totals.items()}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ocr_eval")
    parser.add_argument("corpus", type=Path)
    parser.add_argument("--engines", default="tesseract,rapidocr")
    parser.add_argument("--every", type=int, default=1, help="use every n-th picture")
    parser.add_argument("--jobs", type=int, default=min(4, os.cpu_count() or 1))
    parser.add_argument("--model", type=Path, default=Path("/opt/models/en_core_web_md"))
    parser.add_argument("--report", type=Path)
    args = parser.parse_args(argv)
    truth: list[Result] = json.loads((args.corpus / "ocr_truth.json").read_text(encoding="utf-8"))
    work = partial(
        run_one, root=args.corpus, engines=tuple(args.engines.split(",")), model=args.model
    )
    with multiprocessing.get_context("spawn").Pool(args.jobs) as pool:
        results = pool.map(work, truth[:: args.every], chunksize=1)
    totals = summary(results)
    if args.report is not None:
        report = {"engines": args.engines, "totals": totals, "pictures": results}
        args.report.write_text(json.dumps(report, indent=1), encoding="utf-8")
    # A sample without one of the groups would prove nothing about it.
    failed = set(totals) != {"GOOD", "DEGRADED"}
    for name, row in sorted(totals.items()):
        failed |= row["leaked"] > 0 or (name == "GOOD" and row["recall"] < GOOD_RECALL)
        sys.stdout.write(f"{name}: {json.dumps(row)}\n")
    sys.stdout.write(f"ocr_eval ({args.engines}): {'FAIL' if failed else 'PASS'}\n")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
