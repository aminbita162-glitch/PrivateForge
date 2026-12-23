"""English names with the pinned local model."""

from pathlib import Path

import pytest

from app.services.privacy.detectors.ner import NerDetector
from app.services.privacy.normalize import normalize

MODEL = Path(__file__).resolve().parents[3] / ".cache" / "models" / "en_core_web_md"


@pytest.fixture(scope="module")
def detector() -> NerDetector:
    return NerDetector(MODEL)


@pytest.mark.parametrize(
    ("text", "names"),
    [
        ("Please call Jane Doe about the invoice.", ["Jane Doe"]),
        ("John Smith met Maria van der Berg on Monday.", ["John Smith", "Maria van der Berg"]),
        ("\u0633\u0644\u0627\u0645 \u062f\u0646\u06cc\u0627", []),
        ("The meeting is on Monday in London.", []),
        ("DB_HOST=Xa9/Kq2Lm7Vb4Nt8", []),
    ],
)
def test_names(detector: NerDetector, text: str, names: list[str]) -> None:
    found = detector.detect(normalize(text))
    assert [item.value for item in found] == names
    assert {item.kind for item in found} <= {"PERSON"}


def test_missing_model_is_an_error_and_never_a_download(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="language model"):
        NerDetector(tmp_path)
