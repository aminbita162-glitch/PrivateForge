"""pfctl redact-eval (Phase 9 D4): recall and precision of the redactor on the corpora."""

from __future__ import annotations

import argparse
from collections.abc import Callable
from pathlib import Path
from typing import Final

from app.cli.admin import _write_line
from app.services.privacy.detectors.ner import NerDetector
from app.services.privacy.engine import PrivacyEngine
from app.services.privacy.evaluation import evaluate, failures, load_baseline
from app.services.privacy.ruleset import default_ruleset

PRIVACY_COMMANDS: Final = frozenset({"redact-eval"})
#: Location of the language model in the images (backend/Dockerfile).
DEFAULT_MODEL: Final = Path("/opt/models/en_core_web_md")


def add_privacy_commands(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    """Register the redactor commands."""
    parser = subparsers.add_parser("redact-eval", help="measure the redactor on labelled corpora")
    parser.add_argument("--corpora", type=Path, required=True, help="directory of the JSONL files")
    parser.add_argument("--report", type=Path, required=True, help="JSON report to write")
    parser.add_argument("--baseline", type=Path, help="stored baseline to compare with")
    parser.add_argument("--model", type=Path, default=DEFAULT_MODEL, help="spaCy model directory")


def run_privacy_command(args: argparse.Namespace, out: Callable[[str], None] = _write_line) -> int:
    """Evaluate, write the report and return 1 when a threshold is missed."""
    ruleset = default_ruleset()
    engine = PrivacyEngine(ruleset, NerDetector(args.model))
    report = evaluate(args.corpora, engine.analyze, ruleset.ruleset_hash)
    args.report.write_text(report.model_dump_json(indent=2) + "\n", encoding="utf-8")
    for name, value in report.metrics.items():
        out(f"{name}: {value}%")
    problems = failures(report, load_baseline(args.baseline) if args.baseline else None)
    for problem in problems:
        out(f"FAIL: {problem}")
    if not problems:
        out("PASS: redact-eval")
    return 1 if problems else 0
