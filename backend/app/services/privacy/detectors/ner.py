"""Layer L3, English part: person names from Presidio with a local spaCy model."""

import logging
import re
from pathlib import Path
from typing import Final

from presidio_analyzer import AnalyzerEngine, RecognizerRegistry
from presidio_analyzer.nlp_engine import NerModelConfiguration, SpacyNlpEngine
from presidio_analyzer.predefined_recognizers import SpacyRecognizer

from app.services.privacy.detectors.base import Detection, SpanClass
from app.services.privacy.normalize import NormalizedText

_LANGUAGE: Final = "en"
_QUIET_LOGGERS: Final = ("presidio-analyzer", "presidio_analyzer", "spacy", "tldextract")
_LATIN: Final = re.compile(r"[A-Za-z]")
# A name is one line of capitalized Latin words; the English model guesses on the rest.
_GLUE: Final = frozenset("_=/+@#$%&(0123456789")
_NAME: Final = re.compile(
    r"(?<![\w=/+@#$%&-])(?=[A-Z'. -]*[a-z\u00c0-\u024f])"
    r"[A-Z][A-Za-z\u00c0-\u024f'-]*\.?(?: (?:(?:van|von|de|der|da|del|la|bin|al) )*"
    r"[A-Z][A-Za-z\u00c0-\u024f'-]*\.?){0,3}"
)


class NerDetector:
    """Find person names; the model must exist locally and is never downloaded."""

    def __init__(self, model_path: Path) -> None:
        for name in _QUIET_LOGGERS:
            logging.getLogger(name).setLevel(logging.WARNING)
        if not (model_path / "config.cfg").is_file():
            message = "the language model is not installed"
            raise FileNotFoundError(message)
        nlp = SpacyNlpEngine(
            models=[{"lang_code": _LANGUAGE, "model_name": str(model_path)}],
            ner_model_configuration=NerModelConfiguration(
                model_to_presidio_entity_mapping={"PERSON": "PERSON"},
                labels_to_ignore=[
                    "CARDINAL", "DATE", "EVENT", "FAC", "GPE", "LANGUAGE", "LAW", "LOC", "MONEY",
                    "NORP", "ORDINAL", "ORG", "PERCENT", "PRODUCT", "QUANTITY", "TIME",
                    "WORK_OF_ART",
                ],
            ),
        )  # fmt: skip
        nlp.load()
        registry = RecognizerRegistry(
            recognizers=[SpacyRecognizer(supported_entities=["PERSON"])],
            supported_languages=[_LANGUAGE],
        )
        self._analyzer = AnalyzerEngine(
            registry=registry, nlp_engine=nlp, supported_languages=[_LANGUAGE]
        )

    def detect(self, view: NormalizedText) -> list[Detection]:
        """Return the person names of the Latin parts of a text."""
        text = view.skeleton
        if not _LATIN.search(text):
            return []
        results = self._analyzer.analyze(text=text, language=_LANGUAGE, entities=["PERSON"])
        return [
            Detection(
                start=match.start(),
                end=match.end(),
                kind="PERSON",
                span_class=SpanClass.P,
                detector="ner",
                value=match.group(),
            )
            for result in results
            for match in _NAME.finditer(text, result.start, result.end)
            if text[match.end() : match.end() + 1] not in _GLUE
        ]
