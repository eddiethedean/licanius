# Contributing to Licanius

Licanius is a clean implementation informed by the prior prototype as research only. The strict 0.1 Arrow engine is implemented locally; start with ROADMAP.md and docs/phases/0.1.md for its open release gates and the next phase. Make small, test-driven changes; keep a simple independent oracle and make unsafe boundaries reviewable. Do not copy experimental implementation simply because it benchmarked well.

Before implementation, read the validation contract and relevant architecture/testing/performance sections. Update the contract with a decision when behavior changes. Add negative tests before optimizing. Retain exact error ordering and count, workspace bound, ownership, strict default behavior and the documented opt-in coercion contract. Explicitly reject unsupported data. Avoid extra dependencies without benefit and review their wheel implications.

Local checks: use README instructions, `cargo fmt --all -- --check`, `cargo test --workspace --locked`, `maturin develop --release --locked`, `python -m pytest -q`. Test against an installed wheel for release. Separate benchmark results from correctness CI and label all claims with their inputs and versions. Keep raw data/generated binaries out of git. Do not tag/publish unless release evidence and maintainer approval satisfy the documented release process.

The owner will select an explicit project license before release. Never assume permission to publish or copy third-party code based on the public repository alone.
