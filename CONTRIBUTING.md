# Contributing to Licanius

This is the planning scaffold, not the prior prototype. Start with ROADMAP.md and the current release phase; the initial phase work packages are in docs/phases/0.1.md. Small, test-driven changes; keep a simple independent oracle and make unsafe boundaries reviewable. Do not copy experimental implementation simply because it benchmarked well.

Before implementation, read the validation contract and relevant architecture/testing/performance sections. Update the contract with a decision when behavior changes. Add negative tests before optimizing. Retain exact error ordering and count, workspace bound, ownership, strict default behavior and the documented opt-in coercion contract. Explicitly reject unsupported data. Avoid extra dependencies without benefit and review their wheel implications.

Local checks: use README instructions, `cargo fmt --all -- --check`, `cargo test --workspace --locked`, `maturin develop --release --locked`, `python -m pytest -q`. Test against an installed wheel for release. Separate benchmark results from correctness CI and label all claims with their inputs and versions. Keep raw data/generated binaries out of git. Do not tag/publish unless release evidence and maintainer approval satisfy the documented release process.

The owner will select an explicit project license before release. Never assume permission to publish or copy third-party code based on the public repository alone.
