"""The scanner behind "no audio is stored" finds what it has to find (Phase 14 D6)."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

import audio_scan


def test_every_sample_is_found_and_removed(tmp_path: Path) -> None:
    assert audio_scan.self_test(tmp_path)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("name", sorted(audio_scan.samples()))
def test_a_file_with_sound_fails_and_only_its_path_is_printed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], name: str
) -> None:
    (tmp_path / "deep").mkdir()
    planted = tmp_path / "deep" / "file"
    planted.write_bytes(b"before" + audio_scan.samples()[name])
    assert audio_scan.main([str(tmp_path)]) == 1
    assert f"FAIL: {planted}: " in capsys.readouterr().out


def test_other_content_passes(tmp_path: Path) -> None:
    (tmp_path / "noise").write_bytes(hashlib.shake_128(b"noise").digest(8 << 20))
    (tmp_path / "text").write_text("RIFF, WAVE, webm and ftyp are only words", encoding="utf-8")
    (tmp_path / "empty").touch()
    assert audio_scan.main([str(tmp_path)]) == 0


def test_a_missing_path_is_a_failure(tmp_path: Path) -> None:
    assert audio_scan.main([str(tmp_path / "missing")]) == 1
    assert audio_scan.main([]) == 2
