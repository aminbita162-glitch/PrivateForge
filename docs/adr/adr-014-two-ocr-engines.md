# ADR-014: Two OCR engines with low-confidence fail-safe

Status: Accepted

## Context

A single OCR engine can miss sensitive text in screenshots.

## Decision

Two OCR engines with low-confidence fail-safe.

## Consequences

More processing per image; low confidence blocks or blurs instead of sending.
