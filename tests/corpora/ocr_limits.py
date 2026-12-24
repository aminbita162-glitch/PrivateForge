"""An ordinary full-HD screenshot is readable inside the sandbox of the worker (Phase 12 D2).

ocr_eval.py calls the engines directly. This check starts the real sandbox body with the limits
of production, because a limit that is too low looks like an unreadable picture: it is blocked,
which is safe, but then no picture can ever be used.

Usage: python tests/corpora/ocr_limits.py CORPUS_DIR (in the worker image, see ocr_eval.sh)
"""

from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path
from typing import Final

from PIL import Image

from app.workers.sandbox import IMAGE_LIMIT_S, SandboxSpec, run_sandboxed

PICTURE: Final = "terminal_light_normal_good"
SIZES: Final = ((720, 480), (1920, 1200))
#: Two engines on two views.
READINGS: Final = 4


def check(source: Path, size: tuple[int, int]) -> str | None:
    """None, or why the picture could not be read."""
    with Image.open(source) as opened:
        picture = opened.convert("RGB").resize(size)
    with tempfile.TemporaryDirectory() as directory:
        out = Path(directory)
        (out / "pixels.rgb").write_bytes(picture.tobytes())
        payload = {
            "output": directory,
            "width": picture.width,
            "height": picture.height,
            "second_engine": True,
        }
        spec = SandboxSpec(timeout_s=IMAGE_LIMIT_S, cpu_seconds=int(IMAGE_LIMIT_S) + 1)
        result = run_sandboxed("image.ocr", payload, spec)
        if not result.ok:
            return f"rc={result.returncode} timeout={result.killed_by_timeout}"
        readings = json.loads((out / "reading.json").read_text(encoding="utf-8"))["readings"]
    failed = [f"{row['engine']}/{row['view']}" for row in readings if row["failed"]]
    if failed or len(readings) != READINGS:
        return f"{len(readings)} readings, failed: {failed}"
    return None


def main(argv: list[str]) -> int:
    source = Path(argv[0]) / "ocr_images" / f"{PICTURE}.png"
    failed = False
    for size in SIZES:
        start = time.monotonic()
        problem = check(source, size)
        failed = failed or problem is not None
        verdict = "PASS" if problem is None else f"FAIL ({problem})"
        name = f"{size[0]}x{size[1]}"
        sys.stdout.write(f"ocr_limits {name}: {verdict}, {time.monotonic() - start:.1f} s\n")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
