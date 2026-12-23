"""Recall and precision of the engine on labelled corpora (pfctl redact-eval)."""

import hashlib
import json
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import Final

from pydantic import BaseModel, ConfigDict

from app.services.privacy.coding_profile import Profile
from app.services.privacy.engine import Span

CORPORA: Final = ("secrets_500", "pii_fa_en", "code_corpus", "adversarial_unicode", "negatives")
STRUCTURED_KINDS: Final = frozenset({"NID", "CARD", "IBAN", "PHONE", "EMAIL"})
FREE_KINDS: Final = frozenset({"PERSON", "ADDR"})
MAX_DROP: Final = 1.0
THRESHOLDS: Final = {
    "secrets_recall": 99.5,
    "structured_recall": 99.0,
    "names_addresses_recall": 90.0,
    "precision": 90.0,
    "coding_recall": 99.5,
    "coding_precision": 95.0,
    "adversarial_recall": 99.0,
}

type Analyze = Callable[[str, Profile], list[Span]]


class GoldSpan(BaseModel):
    """A labelled span; kind "S" stands for any secret."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    start: int
    end: int
    kind: str
    label: str


class Sample(BaseModel):
    """One labelled text."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    profile: str
    text: str
    spans: tuple[GoldSpan, ...]


class Report(BaseModel):
    """Result of one evaluation; it never contains corpus text."""

    corpora_sha256: str
    ruleset_hash: str
    metrics: dict[str, float]
    recall_by_label: dict[str, dict[str, float]]
    precision_by_kind: dict[str, float]
    confusion: dict[str, dict[str, dict[str, int]]]
    missed: list[str]
    false_positives: list[str]


def _kind(span: Span) -> str:
    return "S" if span.span_class == "S" else span.kind


def _covered(gold: GoldSpan, spans: Iterable[Span]) -> bool:
    """A gold span counts only when every character of it is masked as its kind."""
    position = gold.start
    for span in sorted(spans, key=lambda item: item.start):
        if _kind(span) == gold.kind and span.start <= position < span.end:
            position = span.end
    return position >= gold.end


def _percent(part: int, total: int) -> float:
    return 100.0 if total == 0 else round(100.0 * part / total, 3)


class _Tally:
    """Counters over all samples."""

    def __init__(self) -> None:
        self.gold: Counter[tuple[str, str, str]] = Counter()
        self.hits: Counter[tuple[str, str, str]] = Counter()
        self.predicted: Counter[tuple[str, str]] = Counter()
        self.correct: Counter[tuple[str, str]] = Counter()
        self.confusion: dict[str, dict[str, Counter[str]]] = defaultdict(
            lambda: defaultdict(Counter)
        )
        self.missed: list[str] = []
        self.false_positives: list[str] = []

    def add(self, corpus: str, sample: Sample, spans: Sequence[Span]) -> None:
        """Count one analyzed sample."""
        group = "code" if sample.profile == "coding" else "text"
        if any("\u0600" <= char <= "\u06ff" for char in sample.text):
            group = "persian"
        for gold in sample.spans:
            key = (corpus, gold.kind, gold.label)
            self.gold[key] += 1
            touching = [item for item in spans if item.start < gold.end and gold.start < item.end]
            self.confusion[group][gold.kind].update({_kind(item) for item in touching} or {"none"})
            if _covered(gold, spans):
                self.hits[key] += 1
            else:
                self.missed.append(f"{sample.id}:{gold.label}")
        for span in spans:
            kind = _kind(span)
            self.predicted[corpus, kind] += 1
            if any(
                gold.kind == kind and span.start < gold.end and gold.start < span.end
                for gold in sample.spans
            ):
                self.correct[corpus, kind] += 1
            else:
                self.confusion[group]["none"][kind] += 1
                self.false_positives.append(f"{sample.id}:{span.kind}")

    def recall(self, corpus: str, kinds: Iterable[str] | None = None) -> float:
        """Recall of a corpus, optionally of some kinds only."""
        wanted = None if kinds is None else set(kinds)
        keys = [k for k in self.gold if k[0] == corpus and (wanted is None or k[1] in wanted)]
        return _percent(sum(self.hits[k] for k in keys), sum(self.gold[k] for k in keys))

    def precision(self, corpora: Iterable[str]) -> float:
        """Precision over some corpora."""
        wanted = set(corpora)
        keys = [key for key in self.predicted if key[0] in wanted]
        return _percent(sum(self.correct[k] for k in keys), sum(self.predicted[k] for k in keys))


def evaluate(directory: Path, analyze: Analyze, ruleset_hash: str) -> Report:
    """Analyze every corpus of a directory."""
    tally = _Tally()
    digest = hashlib.sha256()
    for corpus in CORPORA:
        content = (directory / f"{corpus}.jsonl").read_bytes()
        digest.update(content)
        for line in content.splitlines():
            sample = Sample.model_validate_json(line)
            spans = analyze(sample.text, Profile(coding=sample.profile == "coding"))
            tally.add(corpus, sample, spans)
    recall_by_label: dict[str, dict[str, float]] = defaultdict(dict)
    for corpus, kind, label in sorted(tally.gold):
        key = (corpus, kind, label)
        recall_by_label[corpus][label] = _percent(tally.hits[key], tally.gold[key])
    kinds = sorted({kind for _, kind in tally.predicted})
    return Report(
        corpora_sha256=digest.hexdigest(),
        ruleset_hash=ruleset_hash,
        metrics={
            "secrets_recall": tally.recall("secrets_500"),
            "structured_recall": tally.recall("pii_fa_en", STRUCTURED_KINDS),
            "names_addresses_recall": tally.recall("pii_fa_en", FREE_KINDS),
            "person_recall": tally.recall("pii_fa_en", {"PERSON"}),
            "precision": tally.precision(("secrets_500", "pii_fa_en", "negatives")),
            "coding_recall": tally.recall("code_corpus"),
            "coding_precision": tally.precision(("code_corpus",)),
            "adversarial_recall": tally.recall("adversarial_unicode"),
        },
        recall_by_label=dict(recall_by_label),
        precision_by_kind={
            kind: _percent(
                sum(n for key, n in tally.correct.items() if key[1] == kind),
                sum(n for key, n in tally.predicted.items() if key[1] == kind),
            )
            for kind in kinds
        },
        confusion={
            group: {gold: dict(sorted(row.items())) for gold, row in sorted(rows.items())}
            for group, rows in sorted(tally.confusion.items())
        },
        missed=tally.missed,
        false_positives=tally.false_positives,
    )


def failures(report: Report, baseline: dict[str, float] | None) -> list[str]:
    """Return every missed threshold and every drop below the baseline."""
    problems = [
        f"{name} {report.metrics[name]}% is below {limit}%"
        for name, limit in THRESHOLDS.items()
        if report.metrics[name] < limit
    ]
    for name, value in (baseline or {}).items():
        current = report.metrics.get(name)
        if current is None or value - current > MAX_DROP:
            problems.append(f"{name} dropped from {value}% to {current}%")
    return problems


def load_baseline(path: Path) -> dict[str, float]:
    """Read the metrics of the stored baseline."""
    content = json.loads(path.read_text(encoding="utf-8"))
    return {str(name): float(value) for name, value in content["metrics"].items()}
