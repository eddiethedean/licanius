# Contributing to Licanius

Licanius is a clean implementation informed by the prior prototype as research only. Start with [the roadmap](ROADMAP.md), [validation contract](docs/CONTRACT.md), and the relevant phase plan and release evidence. Make small, test-driven changes; keep a simple independent oracle and make unsafe boundaries reviewable. Do not copy experimental implementation simply because it benchmarked well.

Before implementation, read the validation contract and relevant architecture/testing/performance sections. Update the contract with a decision when behavior changes. Add negative tests before optimizing. Retain exact error ordering and count, workspace bound, ownership, strict default behavior and the documented opt-in coercion contract. Explicitly reject unsupported data. Avoid extra dependencies without benefit and review their wheel implications.

Local checks: use README instructions, `cargo fmt --all -- --check`, `cargo test --workspace --locked`, `maturin develop --release --locked`, `python -m pytest -q`. Test against an installed wheel for release. Separate benchmark results from correctness CI and label all claims with their inputs and versions. Keep raw data/generated binaries out of git. Do not tag/publish unless release evidence and maintainer approval satisfy the documented release process.

Licanius is MIT-licensed; bundled third-party notices remain separate. Never assume permission to publish or copy third-party code based on the public repository alone.


## Documentation

The root README and repository Markdown files are the canonical documentation sources. For Read the Docs or a local preview, install the documentation-only dependencies, stage the sources, and build with strict link/anchor validation:

```bash
python -m pip install -r requirements-docs.txt
python scripts/prepare_docs.py
mkdocs build --strict
```

See [documentation setup](docs/DOCUMENTATION.md) for hosting and preview details.
