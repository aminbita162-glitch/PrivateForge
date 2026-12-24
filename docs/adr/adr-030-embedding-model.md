# ADR-030: bge-m3 on ONNX Runtime as the embedding model

Status: Accepted as the default; the choice between the two models is open for the owner (OD-3)

## Context

C9 needs local vectors with 1024 dimensions for English and Persian texts. Phase 13 D1 asks for a
benchmark of the runtimes sentence-transformers, ONNX Runtime and Ollama with a model of the class of
bge-m3 or multilingual-e5-large, and wants the model in the worker only. The worker has 1 GB and
one CPU (C8), and its main process already holds the language model of the redactor.

## Runtimes

ONNX Runtime was measured. The other two were not, because they do not fit these limits whatever their
recall is: sentence-transformers loads the unquantized weights (2.3 GB), and Ollama runs in a container
of its own and only in the FULL profile. ONNX Runtime is in the worker already (OCR engine 2).

## Models

Both are int8 exports. Measured with `scripts/bench_embeddings.py` and `tests/corpora/rag_eval.py` in the
worker image with 1 CPU and 1 GB (Linux arm64, 2026-12-24); 40 questions, so one question is 2.5 points.

| | bge-m3 | multilingual-e5-large |
| --- | --- | --- |
| Recall@6, vectors alone | 0.975 | 1.000 |
| Recall@6, hybrid search with the cut-off below | 1.000 | 1.000 |
| Cut-off for the similarity | 0.45 | 0.76 |
| Excerpts sent with a question, mean | 3.3 | 4.3 |
| Longest input used, tokens | 1024 | 512 |
| Chunks per second | 1.7 | 1.6 |
| One question | 84 ms | 90 ms |
| Peak memory of the model process | 571 MB | 522 MB |

The first value of the cut-off for e5 (0.78) lost one question; 0.72 to 0.76 lose none. For bge-m3, 0.35 to
0.45 lose none.

## Decision

`bge-m3` int8. The recall of the search is the same, and it separates related from unrelated texts better,
so fewer unrelated excerpts leave with a question. `PF_EMBEDDING_MODEL=multilingual-e5-large-int8` selects
the other model after `scripts/fetch_models.sh --embedding multilingual-e5-large-int8`; the worker then
makes all vectors again.

The runtime copies weights that are inside of the model file into memory (about 800 MB), which together
with the redactor was more than the worker has: the model process was killed. `fetch_models.sh` therefore
moves the weights into a file of their own after the SHA-256 check. The runtime maps that file, and the
kernel can drop its pages. The vectors are the same.

## Consequences

Without the model files the search compares words only. The push pipeline uses a small fake model;
`scripts/rag_eval.sh` runs the real one every night, for the memory limit and Recall@6. The set is
synthetic (KG-046), so the owner's own documents (M-03) may change the comparison. The two runtimes that
were not measured can be measured with the same script on a machine with more memory.
