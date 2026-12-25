"""scripts/bench_stt.py against the scripted voice services: plumbing only (Phase 14 D5)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

import stt_server
import tts_server
from fake_stt import WORDS, FakeEngine, spoken_secret
from fake_tts import ToneEngine
from test_voice_services import WEBM, serving


def load() -> ModuleType:
    path = Path(__file__).resolve().parents[2] / "scripts/bench_stt.py"
    spec = importlib.util.spec_from_file_location("bench_stt", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["bench_stt"] = module
    spec.loader.exec_module(module)
    return module


bench = load()


def run(*arguments: str) -> int:
    address = ("127.0.0.1", 0)
    with (
        serving(stt_server.create_server(FakeEngine(), address)) as stt,
        serving(tts_server.create_server(ToneEngine(), address)) as tts,
    ):
        services = ["--stt", f"127.0.0.1:{stt}", "--tts", f"127.0.0.1:{tts}"]
        return int(bench.main([*services, *arguments]))


def lines(output: str) -> list[dict[str, float | str]]:
    return [json.loads(line) for line in output.splitlines() if line.startswith("{")]


@pytest.mark.parametrize(
    ("heard", "errors"),
    [
        ("one two three", 0),
        ("One, TWO; three!", 0),
        ("one three", 1),
        ("one two two three", 1),
        ("one to three", 1),
        ("", 3),
        ("four five six seven", 4),
    ],
)
def test_word_errors(heard: str, errors: int) -> None:
    assert bench.word_errors(bench.normal("one two three"), bench.normal(heard)) == errors


def test_spelling_variants_of_persian_are_the_same_word() -> None:
    assert bench.normal("\u0643\u064a \u0645\u06cc\u200c\u0631\u0648\u0645") == bench.normal(
        "\u06a9\u06cc \u0645\u06cc \u0631\u0648\u0645"
    )


def test_the_synthetic_run(capsys: pytest.CaptureFixture[str]) -> None:
    assert run("--max-wer", "2", "--max-rtf", "10") == 0
    speech_en, speech_fa, en, fa, everything = lines(capsys.readouterr().out)
    assert (speech_en["speech"], speech_fa["speech"]) == ("en", "fa")
    assert (en["recognition"], fa["recognition"]) == ("en", "fa")
    assert everything["samples"] == 2
    assert everything["words"] == len(bench.normal(" ".join(bench.ENGLISH + bench.PERSIAN)))


def test_a_limit_that_is_not_kept_fails() -> None:
    assert run("--max-wer", "0.01", "--max-rtf", "10") == 1


def test_own_recordings_print_numbers_only(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for name in ("fa-private-name", "other-name"):
        (tmp_path / f"{name}.webm").write_bytes(WEBM)
        (tmp_path / f"{name}.txt").write_text(f"{WORDS} {spoken_secret()} end.", encoding="utf-8")
    (tmp_path / "without-words.webm").write_bytes(WEBM)
    assert run("--owner", str(tmp_path), "--max-wer", "0", "--max-rtf", "10") == 0
    output = capsys.readouterr().out
    assert [item["samples"] for item in lines(output)] == [1, 1, 2]
    for text in ("private", "other-name", "Dictated", "ghp_"):
        assert text not in output


def test_an_empty_directory_does_not_pass(tmp_path: Path) -> None:
    assert run("--owner", str(tmp_path)) == 1


def test_the_listening_test(tmp_path: Path) -> None:
    assert run("--listen", str(tmp_path)) == 0
    assert len(list(tmp_path.glob("fa-*.wav"))) == len(bench.PERSIAN)
    assert "| fa-1.wav |" in (tmp_path / "rating.md").read_text(encoding="utf-8")
