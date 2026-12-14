# Contributing to Licanius

Everyone participating in Licanius is expected to follow the [Code of Conduct](CODE_OF_CONDUCT.md). For usage and reporting routes, see [Get help with Licanius](SUPPORT.md).

## Your first pull request

1. Choose an open [issue](https://github.com/eddiethedean/licanius/issues), or file a bug report or benchmark report with a small reproduction. Include the Licanius, Python, and producer versions and your platform.
2. Check the [current API](docs/API.md) and the [architecture map](docs/ARCHITECTURE.md#current-and-planned-modules) for the code and docs that own the behavior. Use the [roadmap](ROADMAP.md) and [validation contract](docs/CONTRACT.md) to confirm scope before changing public behavior.
3. Make the smallest complete change and run its focused check below. Add a regression case for behavioral fixes and keep the reference oracle independent of the implementation.
4. In the PR, describe the behavior, link the issue, list the checks you ran, and call out support, compatibility, or ownership changes. Include the fixture, options, versions, and raw evidence for benchmark claims.

For a first contribution, reproduce an issue with a small fixture or improve an example you have run. Include the expected output alongside the change and run the documentation checks below.

Keep validation strict by default, coercion explicit, counts exact, and diagnostic order and workspace reservations bounded. Preserve input ownership. See [testing and verification](docs/TESTING.md) for the release coverage.

## Local setup and checks

Use CPython 3.11 or newer. Run commands from the repository root. Building the Python extension or changing Rust requires [rustup](https://rustup.rs/), which selects the compiler, rustfmt, and Clippy pinned in `rust-toolchain.toml`. See [host tools for source builds](docs/guide/INSTALL.md#build-from-source).

Create a virtual environment for the Python and docs commands.

```bash
python -m venv .venv
source .venv/bin/activate
```

In Windows PowerShell use `.\.venv\Scripts\Activate.ps1` or call `.\.venv\Scripts\python.exe` directly.

### Documentation only

```bash
python -m pip install -r requirements-docs.txt
python scripts/prepare_docs.py
python -m mkdocs build --strict
python scripts/check_published_docs.py --site-dir site
python -m mkdocs serve
```

Open the URL printed by MkDocs. Edit the Markdown source and rerun `python scripts/prepare_docs.py` to refresh the staged pages while the server runs. For Python example changes, also run the installed-package checks below with `tests/test_readme.py tests/test_prepare_docs.py`. [Documentation setup](docs/DOCUMENTATION.md)

### Python records and JSON

~~~bash
python -m pip install -r requirements-build.txt "pytest==9.1.1"
maturin develop --release --locked
python -m pytest -q tests/test_package_smoke.py tests/test_phase_02_rows.py tests/test_phase_06.py tests/test_prepare_docs.py::test_dependency_free_docs
~~~

This selection works without PyArrow. Success ends with passing tests for the installed extension and the documented record and JSON paths. On native Windows ARM64, use this setup and the [expanded Windows selection](docs/TESTING.md#native-windows-arm64).

### Arrow integration

~~~bash
python -m pip install -r requirements-build.txt -r requirements-test.txt
maturin develop --release --locked
python -m pytest -q tests/test_arrow_schema_matching.py tests/test_phase_04.py tests/test_phase_05.py tests/test_prepare_docs.py
~~~

Use `python -m pytest -q` for the full suite when the pinned producer is available. Select the tests closest to your change before running the full suite.

### Rust core and binding

```bash
cargo fmt --all -- --check
cargo test --workspace --locked
cargo clippy --workspace --all-targets --locked -- -D warnings
cargo run --locked -p licanius-core --example validate_batch
```

Add a matching Python integration case when a Rust change affects a public validation path. Keep borrowed Arrow buffers stable and document invariants at any unsafe boundary.

### Installed wheel and source archive

```bash
maturin build --release --locked --out dist
maturin sdist --out dist
```

In a fresh virtual environment, install the matching wheel and the pinned test requirements, then run `python -m pytest -q`. Repeat against a wheel rebuilt from the source archive when checking packaging changes. [Release matrix and artifact verification](docs/RELEASING.md)

## License and reporting

Licanius is MIT-licensed. Bundled third-party notices remain separate. [License](LICENSE) · [Third-party notices](LICENSES/THIRD-PARTY-NOTICES.md) · [Security reporting](SECURITY.md)
