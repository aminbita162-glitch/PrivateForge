"""Recall@6 with a real embedding model (C9 quality gate, Phase 13 D10).

    PYTHONPATH=backend:tests/corpora python tests/corpora/rag_eval.py --files DIR
    ... --owner DIR   (own set: notes.jsonl {id, text} and questions.jsonl {text, note}) [M]

Prints numbers only, never a text of a set. Use scripts/rag_eval.sh.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Final

from golden import golden, load, recall

from app.services.rag.embedding import BGE_M3, MODELS
from app.services.rag.retrieval import TOP
from app.workers.encoder import load as load_encoder
from tests.rag.golden_run import answers

GATE: Final = 0.8


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", choices=sorted(MODELS), default=BGE_M3.name)
    parser.add_argument("--files", type=Path)
    parser.add_argument("--owner", type=Path)
    args = parser.parse_args()
    notes, questions = golden() if args.owner is None else load(args.owner)
    encoder = load_encoder(args.model, args.files)
    found = asyncio.run(answers(encoder, notes, [question.text for question in questions])).found
    value = recall(found, questions)
    missed = [
        number
        for number, (question, ids) in enumerate(zip(questions, found, strict=True), start=1)
        if question.note not in ids
    ]
    report = {
        "model": args.model,
        "set": "synthetic" if args.owner is None else "owner",
        "questions": len(questions),
        f"recall_at_{TOP}": round(value, 3),
        "missed_questions": missed,
        "gate": GATE,
    }
    sys.stdout.write(json.dumps(report) + "\n")
    if value < GATE:
        sys.stdout.write("FAIL: Recall is below the gate\n")
        return 1
    sys.stdout.write("PASS: rag-eval\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
