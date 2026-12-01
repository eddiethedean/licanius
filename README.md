# Licanius

**Validate data, not copies.**

Licanius is a Rust-first Python library for strict, memory-bounded validation. The current unreleased implementation validates fixed-width Arrow tables and streams without reconstructing rows. Python row validation, coercion, richer types and native JSON/CSV ingestion remain roadmap work.

## Status

**Unreleased 0.1 implementation.** The repository contains a working strict Arrow validator for `UInt8`, `UInt64` and `Float64`, nullable fields, numeric bounds, schema checks, bounded reports and a managed workspace estimate. The local package remains `0.0.0.dev0`; no production release has been built or published. The 0.1 release gates, cross-platform artifact evidence and owner release setup are still open. See the [phase status](docs/phases/0.1.md). Earlier proof-of-concept results are research only; the new implementation is tested and measured independently in this repository.

## Project principles

- Strict validation by default. Explicit optional coercion checks converted values or returns requested normalized output without mutating input; reject silent casts, repair and filtering.
- Arrow-first, zero-copy ingestion where the producer and representation permit it.
- Exact counts with bounded, deterministic error detail; predictable native workspace independent of row count for supported streaming checks.
- Rust owns computation, Python owns the user-facing declaration and integration boundary.
- Measure complete public calls, verify equivalent semantics, and separate managed workspace from process-wide RSS.

## Roadmap

| Release | Scope |
|---|---|
| 0.1.0 | Strict primitive Arrow validation and trustworthy ownership ([implementation plan](docs/phases/0.1.md)) |
| 0.2.0 | Complete fixed-width primitives, streaming, Python rows and basic optional coercion |
| 0.3.0 | Measured parallelism, fused numeric kernels and SIMD |
| 0.4.0 | Encoded Arrow data and globally bounded diagnostics |
| 0.5.0 | Strings, binary, length/content/regex constraints, membership and common formats |
| 0.6.0 | Optimized coercion and native JSON/CSV ingestion |
| 0.7.0 | Reusable nested models, TypedDict, multidimensional lists and structs |
| 0.8.0 | Optional FastAPI request/response models, nested OpenAPI and bulk validation |
| 0.9.0 | Optimized native nested JSON ingestion and fused FastAPI response serialization |
| 0.10.0 | Native Arrow text coercion and normalization |
| 0.11.0 | Temporal and decimal types, including text conversion |
| 0.12.0 | Cross-field validation, nested field references and compound predicates |
| 0.13.0 | Dataset-level validation, aggregates and uniqueness |
| 0.14.0 | Schema evolution, ecosystem integration and operational tooling |
| 0.15.0 | Compatibility, portability and release-candidate hardening |

See [ROADMAP.md](ROADMAP.md) for the exact requirements and gates across all 15 planned releases. A separate stability review follows 0.15.0 before any 1.0 release. A phase is not released until its new and inherited gates pass; dates are intentionally not promised.

## Local development

Requires Rust 1.96.0 and CPython 3.11+. The configured release workflow builds CPython 3.11 stable-ABI wheels for [eight Linux, macOS and Windows targets](docs/RELEASING.md#python-wheel-targets); the full artifact/runtime matrix has not yet passed for this implementation.

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
maturin develop --release --locked
python -m pytest -q
cargo test --workspace --locked
cargo fmt --all -- --check
```

The package has no PyArrow or Polars runtime dependency. Install PyArrow to use the Arrow C Data/Stream input paths. `requirements-dev.txt` installs the full test and benchmark stack; Windows ARM64 can instead install `requirements-build.txt` plus `pytest==9.1.1` and run `python -m pytest -q tests/test_package_smoke.py`, because the pinned PyArrow test release does not publish a Windows ARM64 wheel. Do not treat this unreleased build as a production release.

## Planning documents

- [Roadmap and phase gates](ROADMAP.md)
- [Technical architecture](docs/ARCHITECTURE.md)
- [Validation and error contract](docs/CONTRACT.md)
- [Correctness and test strategy](docs/TESTING.md)
- [Performance and reproducible benchmarks](docs/PERFORMANCE.md)
- [Locked Rust dependencies and license metadata](docs/DEPENDENCIES.md)
- [What the prototype taught us](docs/RESEARCH.md)
- [Release gates and publication procedure](docs/RELEASING.md)
- [Decision log](docs/DECISIONS.md)
- [Release evidence template](docs/releases/TEMPLATE.md)
- [Contributing](CONTRIBUTING.md)

Licensing is an owner decision recorded as a 0.1 gate; no project license has been selected.
