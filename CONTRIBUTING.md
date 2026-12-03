# Contributing to Licanius

Licanius is a clean implementation informed by the prior prototype as research only. Start with [the roadmap](ROADMAP.md), [validation contract](docs/CONTRACT.md), and the relevant phase plan and release evidence. Make small, test-driven changes; keep a simple independent oracle and make unsafe boundaries reviewable. Do not copy experimental implementation simply because it benchmarked well.

Before implementation, read the validation contract and relevant architecture/testing/performance sections. Update the contract with a decision when behavior changes. Add negative tests before optimizing. Retain exact error ordering and count, workspace bound, ownership, strict default behavior and the documented opt-in coercion contract. Explicitly reject unsupported data. Avoid extra dependencies without benefit and review their wheel implications.

## Local setup and checks

Use CPython 3.11 or newer and install Rust through [rustup](https://rustup.rs/). Run the commands from the repository root so rustup selects the pinned Rust toolchain, rustfmt and Clippy from `rust-toolchain.toml`. On Windows, run the equivalent environment activation command `.venv\Scripts\Activate.ps1` in PowerShell.

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-build.txt -r requirements-test.txt
cargo fmt --all -- --check
cargo test --workspace --locked
maturin develop --release --locked
python -m pytest -q
```

On Windows ARM64, install `requirements-build.txt` and the pinned pytest version from `requirements-test.txt`. Use the Windows ARM64 wheel job in the [CI workflow](https://github.com/eddiethedean/licanius/blob/main/.github/workflows/ci.yml) for the integration test selection and see the [installed-wheel testing guide](docs/TESTING.md#installed-wheel-stress-tests) for the row stress suite.

For release verification, run the Python suite in a clean environment that installs the wheel from `maturin build --release --locked` and the pinned test dependencies. See the [testing guide](docs/TESTING.md) and [release procedure](docs/RELEASING.md). Separate benchmark results from correctness CI and label each result with its inputs and versions. Keep generated datasets and binaries out of Git. Tag and publish only with maintainer approval and the required release evidence.

Licanius is MIT-licensed; bundled third-party notices remain separate. Never assume permission to publish or copy third-party code based on the public repository alone.


## Documentation

The root README and repository Markdown files are the canonical documentation sources. For Read the Docs or a local preview, install the documentation-only dependencies, stage the sources, and build with strict link/anchor validation:

```bash
python -m pip install -r requirements-docs.txt
python scripts/prepare_docs.py
mkdocs build --strict
```

See [documentation setup](docs/DOCUMENTATION.md) for hosting and preview details.
