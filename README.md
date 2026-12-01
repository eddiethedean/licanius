# Licanius

**Validate data, not copies.**

Licanius is a planned Rust-first Python library for strict, high-throughput, memory-efficient validation. It is designed to validate Arrow-compatible tables and streams and Python rows while preserving input data, with explicit optional coercion and native JSON/CSV text ingestion in later phases.

## Status

**Pre-0.1 development scaffold.** No validation engine has been implemented in this repository, and no version is published by this setup. The local package is `0.0.0.dev0`; it exists to verify Python/Rust build plumbing, not to validate data. The experimental Native Validator proof of concept was research, not a codebase or API commitment. Its measured findings are recorded separately in [Research evidence](docs/RESEARCH.md).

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

## Local scaffold

Requires Rust 1.96.0 and CPython 3.11+ (initial development reference: 3.11). Planned release wheels use the CPython 3.11 stable ABI across [eight Linux, macOS and Windows targets](docs/RELEASING.md#python-wheel-targets), including x86_64 and ARM64 and both glibc and musl Linux.

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
maturin develop --release --locked
python -m pytest -q
cargo test --workspace --locked
cargo fmt --all -- --check
```

The only current Python API is a development build marker. Do not use this skeleton in production.

## Planning documents

- [Roadmap and phase gates](ROADMAP.md)
- [Technical architecture](docs/ARCHITECTURE.md)
- [Validation and error contract](docs/CONTRACT.md)
- [Correctness and test strategy](docs/TESTING.md)
- [Performance and reproducible benchmarks](docs/PERFORMANCE.md)
- [What the prototype taught us](docs/RESEARCH.md)
- [Release gates and publication procedure](docs/RELEASING.md)
- [Decision log](docs/DECISIONS.md)
- [Release evidence template](docs/releases/TEMPLATE.md)
- [Contributing](CONTRIBUTING.md)

Licensing is an owner decision recorded as a 0.1 gate; no license is selected by this scaffold.
