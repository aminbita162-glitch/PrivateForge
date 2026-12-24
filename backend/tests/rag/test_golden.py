"""Quality gate of C9 with the fake encoder: Recall@6 >= 0.8 on the 40 synthetic questions."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

from app.workers.encoder import FakeEncoder
from tests.rag.golden_run import answers

_SCRIPT = Path(__file__).resolve().parents[3] / "tests" / "corpora" / "golden.py"
GATE = 0.8


def corpus() -> ModuleType:
    spec = importlib.util.spec_from_file_location("golden", _SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["golden"] = module
    spec.loader.exec_module(module)
    return module


async def test_recall_on_the_golden_set() -> None:
    golden = corpus()
    notes, questions = golden.golden()
    assert (len(questions), len({question.note for question in questions})) == (40, 40)
    found = (await answers(FakeEncoder(), notes, [item.text for item in questions])).found
    assert all(len(ids) <= 6 for ids in found)
    assert golden.recall(found, questions) >= GATE
