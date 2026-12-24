# ADR-014: Two OCR engines with low-confidence fail-safe

Status: Accepted

## Context

A single OCR engine can miss sensitive text in screenshots.

## Decision

Two OCR engines with low-confidence fail-safe.

## Consequences

More processing per image; low confidence blocks or blurs instead of sending.

## Addendum (Phase 12 D4, 2026-12-24): RapidOCR is the second engine

Compared on all 144 pictures of `tests/corpora/gen_ocr.py` (seed 12), each in the two views the
worker uses (original and prepared). A secret counts as read when at least 90 % of its characters
stand in the text of one view, in pieces of three or more. Tokens in the JWT format are left out,
because they run over the edge of the picture.

| Engine | GOOD (28 secrets) | DEGRADED (324 secrets) | Together with Tesseract (352) |
| --- | --- | --- | --- |
| Tesseract 5 (fas+eng) | 20 (71.4 %) | 101 (31.2 %) | - |
| RapidOCR 1.4.4 on onnxruntime | 28 (100 %) | 267 (82.4 %) | 295 (83.8 %) |
| PaddleOCR 3.8.0 on PaddlePaddle 3.3.1 (PP-OCRv6 medium, `en`) | 24 (85.7 %) | 267 (82.4 %) | 291 (82.7 %) |

PaddleOCR was better with blur (28 against 22 of 56), RapidOCR with good pictures and gamma 0.5.
Reasons for RapidOCR: the higher recall in total; its models are inside the wheel, so nothing is
downloaded at run time; about 80 MB installed (with onnxruntime) against about 1.1 GB; and
PyPI has no Linux arm64 wheel of PaddlePaddle 3.3.1. Speed was not compared: PaddleOCR ran on the
host and not in the worker image, and was paused in between.

These numbers describe reading, not hiding. What stays visible is measured by
`scripts/ocr_eval.sh`: text that no engine can read is hidden, and an unreliable picture is blocked.
If the second engine cannot be loaded, images are OCR-TEXT-ONLY and never sent
(`test_one_engine_means_text_only`).
