"""Metrics, thresholds and the redact-eval command."""

import json
from pathlib import Path

import pytest

from app.cli import privacy
from app.cli.main import main
from app.services.privacy.coding_profile import Profile
from app.services.privacy.detectors.base import SpanClass
from app.services.privacy.engine import Span
from app.services.privacy.evaluation import CORPORA, Report, evaluate, failures, load_baseline
from tests.privacy.test_ner import MODEL


def _write(directory: Path, **samples: list[dict[str, object]]) -> None:
    for name in CORPORA:
        rows = [json.dumps(item) for item in samples.get(name, [])]
        (directory / f"{name}.jsonl").write_text("\n".join(rows), encoding="utf-8")


def _sample(text: str, *spans: tuple[int, int, str], profile: str = "default") -> dict[str, object]:
    gold = [{"start": a, "end": b, "kind": kind, "label": f"l_{kind}"} for a, b, kind in spans]
    return {"id": f"id-{text}", "profile": profile, "text": text, "spans": gold}


def _analyze(text: str, _profile: Profile) -> list[Span]:
    """Mark every S as a secret and every N as a national ID."""
    marks = {"S": ("token", SpanClass.S), "N": ("NID", SpanClass.P)}
    return [
        Span(index, index + 1, *marks[char], char)
        for index, char in enumerate(text)
        if char in marks
    ]


def _evaluate(directory: Path) -> Report:
    return evaluate(directory, _analyze, "hash")


def test_recall_needs_full_coverage_of_the_right_kind(tmp_path: Path) -> None:
    _write(
        tmp_path,
        secrets_500=[_sample("aSSa", (1, 3, "S")), _sample("aSaa", (1, 3, "S"))],
        pii_fa_en=[_sample("N", (0, 1, "NID")), _sample("S", (0, 1, "NID"))],
    )
    report = _evaluate(tmp_path)
    assert report.metrics["secrets_recall"] == 50.0
    assert report.metrics["structured_recall"] == 50.0
    assert report.missed == ["id-aSaa:l_S", "id-S:l_NID"]
    assert report.confusion["text"]["NID"] == {"NID": 1, "S": 1}
    assert report.recall_by_label["pii_fa_en"] == {"l_NID": 50.0}


def test_precision_counts_unlabelled_findings(tmp_path: Path) -> None:
    _write(
        tmp_path,
        secrets_500=[_sample("S", (0, 1, "S"))],
        code_corpus=[_sample("S", (0, 1, "S"), profile="coding")],
        negatives=[_sample("\u0633S")],
    )
    report = _evaluate(tmp_path)
    assert report.metrics["precision"] == 50.0
    assert report.metrics["coding_precision"] == 100.0
    assert report.precision_by_kind == {"S": 66.667}
    assert report.false_positives == ["id-\u0633S:token"]
    assert report.confusion["persian"]["none"] == {"S": 1}
    assert report.confusion["code"]["S"] == {"S": 1}


def test_missed_thresholds_and_drops_are_failures(tmp_path: Path) -> None:
    _write(tmp_path)
    report = _evaluate(tmp_path)
    assert failures(report, None) == []
    assert failures(report, {"precision": 100.0}) == []
    low = report.model_copy(update={"metrics": {**report.metrics, "precision": 98.9}})
    assert failures(low, None) == []
    assert failures(low, {"precision": 99.9}) == []
    assert len(failures(low, {"precision": 100.0})) == 1
    assert len(failures(low, {"removed_metric": 1.0})) == 1
    bad = report.model_copy(update={"metrics": {**report.metrics, "secrets_recall": 99.4}})
    assert failures(bad, None) == ["secrets_recall 99.4% is below 99.5%"]


def test_command_writes_a_report_and_compares_the_baseline(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write(tmp_path, secrets_500=[_sample("password: hunter22", (10, 18, "S"))])
    report, baseline = tmp_path / "report.json", tmp_path / "baseline.json"
    command = ["redact-eval", "--corpora", str(tmp_path), "--report", str(report)]
    assert main([*command, "--model", str(MODEL)]) == 0
    assert "PASS: redact-eval" in capsys.readouterr().out
    assert load_baseline(report)["secrets_recall"] == 100.0
    baseline.write_text('{"metrics": {"old_metric": 50}}', encoding="utf-8")
    assert main([*command, "--model", str(MODEL), "--baseline", str(baseline)]) == 1
    assert "FAIL: old_metric" in capsys.readouterr().out
    assert privacy.DEFAULT_MODEL.name == MODEL.name
