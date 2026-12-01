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
| 0.1.0 | Strict primitive Arrow validation and trustworthy ownership |
| 0.2.0 | Complete fixed-width primitives, streaming, Python rows and basic optional coercion |
| 0.3.0 | Measured parallelism, fused kernels, SIMD and text coercion optimization |
| 0.4.0 | Encoded Arrow data and globally bounded diagnostics |
| 0.5.0 | Strings, binary, nested validation, native JSON/CSV and Arrow text coercion |
| 0.6.0 | Temporal, decimal, text conversion and richer constraints |
| 0.7.0 | Cross-field and bounded dataset-level rules |
| 0.8.0 | Ecosystem integration, optional FastAPI bulk validation/coercion and fused JSON responses, and operational ergonomics |
| 0.9.0 | Compatibility, portability and release-candidate hardening |

See [ROADMAP.md](ROADMAP.md) for the exact requirements and gates. A phase is not released until its new and inherited gates pass; dates are intentionally not promised.

## Local scaffold

Requires Rust 1.96.0 and CPython 3.11+ (initial development reference: 3.11).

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
