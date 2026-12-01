# Changelog

## Unreleased

- Implemented the unreleased 0.1 strict Arrow validator for `UInt8`, `UInt64` and `Float64`, nullable fields, numeric bounds, deterministic bounded reports, schema inspection and managed workspace estimates.
- Added Arrow C Data/Stream ingestion, schema-first rejection, single-batch scanning, ownership tests, a Python semantic oracle, and expanded bitmap/chunk/stream edge coverage.
- Added a fresh-process PyArrow/Polars benchmark harness and recorded local advisory results; current serial timings do not establish a speed advantage.
- Split build, integration-test and benchmark dependencies; Windows ARM64 uses package/API smoke tests because the pinned PyArrow release has no Windows ARM64 wheel.
- Reorganized the roadmap into 15 separately gated feature releases, preserving the early 0.2 coercion and 0.8 FastAPI milestones (ADR-017).
- Expanded reusable nested-model plans and acceptance/benchmark gates across 0.7, 0.8, 0.9 and 0.12; recorded later nested-model extensions (ADR-018).
- Refined 0.1 implementation work packages, API and release evidence baseline (ADR-019).
- Expanded release CI to eight portable CPython 3.11+ ABI3 wheel targets matching Skarmory, with target and manifest verification (ADR-020).
- Kept all 0.1 release gates open pending the full platform matrix, dedicated performance evidence, owner license choice and protected publishing setup (ADR-021).
