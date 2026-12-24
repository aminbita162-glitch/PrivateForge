"""Golden set for retrieval (Phase 13 D10): 40 questions over synthetic notes.

golden_set.json holds the texts. Every question has exactly one note that answers it. Questions
avoid the wording of the note where a person would; 14 pairs are Persian, 3 more cross the
languages. Generated notes about the same subjects with other names and numbers stand in the
way. All data is synthetic (R-069).

The owner's own set [M] is a directory with the two files of load(), see scripts/rag_eval.sh.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

_FILE: Final = Path(__file__).with_name("golden_set.json")


@dataclass(frozen=True)
class Note:
    id: str
    text: str


@dataclass(frozen=True)
class Question:
    text: str
    #: Id of the note with the answer.
    note: str


def _noise(blocks: Sequence[dict[str, list[str]]]) -> list[Note]:
    texts: list[str] = []
    for block in blocks:
        for form in block["forms"]:
            for place in block["places"]:
                step = len(texts)
                texts.append(form.format(place=place, n=2 + step * 7 % 27, m=30 + step * 97 % 870))
    return [Note(f"noise-{number:03d}", text) for number, text in enumerate(texts, start=1)]


def golden() -> tuple[list[Note], list[Question]]:
    """The notes in a mixed but fixed order, and the questions."""
    data: dict[str, Any] = json.loads(_FILE.read_text(encoding="utf-8"))
    notes: list[Note] = []
    questions: list[Question] = []
    for number, pair in enumerate(data["pairs"], start=1):
        notes.append(Note(f"note-{number:02d}", pair["note"]))
        questions.append(Question(pair["question"], f"note-{number:02d}"))
    mixed = [*notes, *_noise(data["noise"])]
    return sorted(mixed, key=lambda note: hashlib.sha256(note.id.encode()).digest()), questions


def load(directory: Path) -> tuple[list[Note], list[Question]]:
    """The owner's set: notes.jsonl {id, text} and questions.jsonl {text, note}."""

    def rows(name: str) -> list[dict[str, str]]:
        lines = (directory / name).read_text(encoding="utf-8").splitlines()
        return [json.loads(line) for line in lines if line.strip()]

    notes = [Note(row["id"], row["text"]) for row in rows("notes.jsonl")]
    questions = [Question(row["text"], row["note"]) for row in rows("questions.jsonl")]
    return notes, questions


def recall(found: Sequence[Sequence[str]], questions: Sequence[Question]) -> float:
    """Share of the questions whose note is among the found ones (Recall@k of single answers)."""
    hits = sum(question.note in ids for question, ids in zip(questions, found, strict=True))
    return hits / len(questions)
