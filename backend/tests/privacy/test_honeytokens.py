"""Decoys look real, are invalid and are caught by the engine."""

from app.services.privacy.engine import PrivacyEngine
from app.services.privacy.honeytokens import github_checksum, lexical_decoys, semantic_decoys
from app.services.privacy.ruleset import default_ruleset


def test_lexical_decoys_are_detected_as_their_own_kind() -> None:
    engine = PrivacyEngine(default_ruleset())
    for decoy in lexical_decoys():
        spans = engine.analyze(f"x {decoy.value} y")
        assert [(span.kind, span.value) for span in spans] == [(decoy.name, decoy.value)]


def test_github_decoy_has_a_broken_checksum() -> None:
    for _ in range(50):
        token = next(item.value for item in lexical_decoys() if item.name == "github_token")
        assert len(token) == 40
        assert github_checksum(token[4:34]) != token[34:]


def test_checksum_is_six_base62_characters() -> None:
    assert github_checksum("") == "000000"
    assert len(github_checksum("abc")) == 6


def test_semantic_decoys_are_unique() -> None:
    facts = semantic_decoys(40)
    assert len({item.value for item in facts}) == 40
    assert {item.family for item in facts} == {"semantic"}
    assert semantic_decoys(0) == ()


def test_generation_follows_the_injected_source() -> None:
    def zero(_limit: int) -> int:
        return 0

    assert lexical_decoys(zero) == lexical_decoys(zero)
    assert semantic_decoys(1, zero) == semantic_decoys(1, zero)
