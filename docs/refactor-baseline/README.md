# SOLID refactor baseline

This baseline pins the Phase 0.6 implementation candidate before production refactoring.
Phase 0.6 remains an open candidate until its release gates pass; the recorded wheel is
not a released artifact. Re-pin the baseline to the merged release commit and its
verified wheel before starting the next refactor PR.

## Reproduce the installed-wheel comparison

Use the checked-in Rust toolchain, pinned Maturin, and test dependencies. Install each
wheel into a separate target so the capture process cannot silently compare against the
checkout package.

```sh
run=$(mktemp -d "${TMPDIR:-/tmp}/licanius-refactor-baseline.XXXXXXXX")
python -m pip install -r requirements-build.txt -r requirements-test.txt
maturin build --release --locked --interpreter python --out "$run/dist"
wheel=$(find "$run/dist" -name 'licanius-*.whl' -print -quit)
python -m pip install --no-deps --target "$run/baseline-site" "$wheel"
python -m pip install --no-deps --target "$run/candidate-site" "$wheel"
python benchmarks/run_refactor_compatibility.py \
  --baseline-wheel "$wheel" --baseline-site "$run/baseline-site" \
  --baseline-commit 01a66827134426472887161af983fbf9e0297a12 \
  --baseline-lockfile Cargo.lock \
  --candidate-wheel "$wheel" --candidate-site "$run/candidate-site" \
  --candidate-commit 01a66827134426472887161af983fbf9e0297a12 \
  --candidate-lockfile Cargo.lock \
  --output "$run/refactor-compatibility.json"
```

The capture checks every installed package file against its wheel (apart from pip's
regenerated `RECORD`), checks imports against each installed site, then runs independent
fixture expectations across Arrow, Python records and all JSON routes. It records complete public
reports, output values and key order, workspace estimates and categories, required bytes,
structured JSON and budget errors, Python signatures, public exports and pickle behavior.
The comparison exits nonzero if any captured behavior differs. The same command can
compare two different installed wheels for later refactor PRs.

Run the Python and Rust path checks against the installed candidate as well:

```sh
PYTHONPATH="$run/baseline-site" python -m pytest -q \
  tests/test_refactor_compatibility.py tests/test_exception_serialization.py
cargo test --workspace --locked
```

The Rust integration test pins every public `licanius_core::` crate-root path listed in
[public-rust-api.md](public-rust-api.md). The Python suite retains the historical pickle
fixtures and adds the Phase 0.6 method and exception paths.

## Candidate evidence

[`phase-0.6-candidate-macos-arm64.json`](phase-0.6-candidate-macos-arm64.json) stores the
exact runtime and workspace snapshot from the candidate wheel. The baseline and candidate
inputs intentionally point to the same installed build for this first run, so this record
proves the harness is self-consistent; later PRs compare their candidate wheel against
this pinned baseline. Required bytes are host-specific and are captured with their exact
wheel, lockfile, toolchain, Python, and host metadata.

The snapshot was built from commit `01a66827134426472887161af983fbf9e0297a12` with
Cargo.lock SHA-256 `914ad54e42622a233905872db2caf117ac1ba3495af2ab05fa1f62ec89d5b019`.
Its installed CPython 3.11 stable-ABI wheel SHA-256 is
`084869cffe011f5d9c8a2091b13c0bcf7cc873321365c5b0fc44baf56c940352`. It was built with
Rust and Cargo 1.96.0 and Maturin 1.14.1 on a Mac16,11 Apple M4 Pro running macOS 26.7.3,
using CPython 3.11.14 and PyArrow 23.0.1. The report and output comparison passed with
identical baseline and candidate wheel hashes.

The installed-wheel compatibility and exception-pickle suites passed all 35 tests.
`cargo test --workspace --locked`, Clippy with warnings denied, and the strict MkDocs build
also passed. These are baseline checks; they do not close the Phase 0.6 release gates.

The local snapshot records these exact managed reservations for a three-field schema and
`max_errors=3`:

| Route / mode | Required bytes |
| --- | ---: |
| Arrow report | 2,092 |
| Arrow report with summary | 2,812 |
| Python rows report | 1,209 |
| Python rows coercibility report | 1,209 |
| Python normalized rows | 1,257 |
| Python rows report with summary | 2,169 |
| Python coercibility report with summary | 2,169 |
| Python normalized rows with summary | 2,217 |
| JSON strict report | 1,443,779 |
| JSON coercibility report | 1,443,779 |
| JSON normalized output | 1,443,803 |

These values are managed workspace reservations for this host. Normalized Python output
allocations and sampled RSS are recorded as separate measurements by their respective
protocols.
