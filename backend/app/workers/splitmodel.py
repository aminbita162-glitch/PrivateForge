"""Splits the weights of an embedding model into a file of their own (Phase 13 D1, ADR-030).

The worker has 1 GB (C8) and holds the redactor as well. The runtime copies weights that are inside
of the model file into memory, but maps weights of a separate file, which the kernel can drop and
read again. scripts/fetch_models.sh runs this once after the check of the SHA-256.

    python -m app.workers.splitmodel SOURCE.onnx DIRECTORY
"""

from __future__ import annotations

import importlib
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final

from app.workers.encoder import MODEL_FILE, WEIGHTS_FILE

#: Smaller tensors are shapes and constants; they stay in the model file.
_MIN_BYTES: Final = "1024"
_PREFIX: Final = "session.optimized_model_external_initializers_"


def split(source: Path, directory: Path) -> None:
    """Writes MODEL_FILE and WEIGHTS_FILE; the graph itself is not changed."""
    runtime = importlib.import_module("onnxruntime")
    options = runtime.SessionOptions()
    # Optimized graphs depend on the processor; this one is optimized when it is loaded.
    options.graph_optimization_level = runtime.GraphOptimizationLevel.ORT_DISABLE_ALL
    options.optimized_model_filepath = str(directory / MODEL_FILE)
    options.add_session_config_entry(f"{_PREFIX}file_name", WEIGHTS_FILE)
    options.add_session_config_entry(f"{_PREFIX}min_size_in_bytes", _MIN_BYTES)
    runtime.InferenceSession(str(source), options, providers=["CPUExecutionProvider"])


def main(argv: Sequence[str]) -> int:
    source, directory = argv
    split(Path(source), Path(directory))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
