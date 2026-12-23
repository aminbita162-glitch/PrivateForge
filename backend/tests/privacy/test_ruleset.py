"""Rules files: validation, versioning and hashing."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from app.services.privacy.ruleset import POLICY_VERSION, default_ruleset, load_ruleset

_RULE = """version: 1
rules:
  - id: {name}
    kind: demo
    class: S
    pattern: '{pattern}'
"""


def _write(directory: Path, filename: str, name: str, pattern: str = "abc") -> None:
    (directory / filename).write_text(_RULE.format(name=name, pattern=pattern), encoding="utf-8")


def test_shipped_rules_load_and_have_a_stable_hash() -> None:
    ruleset = default_ruleset()
    assert POLICY_VERSION
    assert len(ruleset.ruleset_hash) == 64
    assert load_ruleset().ruleset_hash == ruleset.ruleset_hash
    assert {item.rule.id for item in ruleset.of_class("S")} >= {"aws_access_key_id", "jwt"}


def test_hash_follows_the_content_and_not_the_formatting(tmp_path: Path) -> None:
    _write(tmp_path, "a.yaml", "first_rule")
    before = load_ruleset(tmp_path).ruleset_hash
    path = tmp_path / "a.yaml"
    path.write_text("# comment\n" + path.read_text(encoding="utf-8"), encoding="utf-8")
    assert load_ruleset(tmp_path).ruleset_hash == before
    _write(tmp_path, "a.yaml", "first_rule", "abd")
    assert load_ruleset(tmp_path).ruleset_hash != before


def test_empty_directory_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="no detection rules"):
        load_ruleset(tmp_path)


def test_duplicate_ids_are_rejected(tmp_path: Path) -> None:
    _write(tmp_path, "a.yaml", "same_rule")
    _write(tmp_path, "b.yaml", "same_rule")
    with pytest.raises(ValueError, match="duplicate rule id"):
        load_ruleset(tmp_path)


def test_unknown_fields_are_rejected(tmp_path: Path) -> None:
    _write(tmp_path, "a.yaml", "first_rule")
    path = tmp_path / "a.yaml"
    path.write_text(path.read_text(encoding="utf-8") + "    extra: 1\n", encoding="utf-8")
    with pytest.raises(ValidationError):
        load_ruleset(tmp_path)
