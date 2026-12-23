"""Engine factory of the worker processes; importable, because spawn pickles it."""

from pathlib import Path

from app.services.privacy.detectors.ner import NerDetector
from app.services.privacy.engine import PrivacyEngine
from app.services.privacy.ruleset import default_ruleset


def build_engine(model: Path) -> PrivacyEngine:
    """All layers, including the language model."""
    return PrivacyEngine(default_ruleset(), NerDetector(model))
