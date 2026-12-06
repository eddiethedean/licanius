# SOLID refactor baseline

This baseline pins the Phase 0.6 implementation candidate before production refactoring.
Phase 0.6 remains an open candidate until its release gates pass; the recorded wheel is
not a released artifact. Re-pin the baseline to the merged release commit and its
verified wheel before starting the next refactor PR.

## Reproduce the installed-wheel comparison

Use the checked-in Rust toolchain, pinned Maturin, and test dependencies. Run the
following commands from the repository root. The build command archives the requested
Git revision and builds from that archive. It records the resolved commit, Cargo.lock
digest, toolchain, and wheel digest in a manifest.

```sh
run=$(mktemp -d "${TMPDIR:-/tmp}/licanius-refactor-baseline.XXXXXXXX")
python -m pip install -r requirements-build.txt -r requirements-test.txt
python benchmarks/run_refactor_compatibility.py \
  --build-wheel 01a66827134426472887161af983fbf9e0297a12 --out "$run/dist"
wheel=$(find "$run/dist" -name 'licanius-*.whl' -print -quit)
python -m pip install --no-deps --target "$run/baseline-site" "$wheel"
python -m pip install --no-deps --target "$run/candidate-site" "$wheel"
python benchmarks/run_refactor_compatibility.py \
  --baseline-wheel "$wheel" --baseline-site "$run/baseline-site" \
  --baseline-manifest "$run/dist/wheel-manifest.json" \
  --candidate-wheel "$wheel" --candidate-site "$run/candidate-site" \
  --candidate-manifest "$run/dist/wheel-manifest.json" \
  --output "$run/refactor-compatibility.json"
```

Keep each generated build manifest with its wheel. The comparison verifies the wheel
name and digest against its manifest, then checks the installed package files and
import paths in each site. The independent fixtures cover Arrow, Python records and all
JSON routes, including exact normalized types and key order. Fixture checks run with or
without Python optimization. The runner exits nonzero if a fixture fails or if the
captured behavior differs. It also records cold schema compilation, cached lookup,
workspace estimates and small calls across Arrow, Python rows and JSON. Every timing
process checks that the imported package and native extension came from files verified
against its wheel. Each measurement uses three fresh processes, two warmup batches, five
timed batches and 50 calls per batch. The runner checks every warmup and timed result.
Each timed batch includes storing the results in preallocated slots. The runner checks
and releases those results after the timer stops. These timings are advisory.

For a refactor comparison, run the build command again with the candidate commit and
a separate output directory. Pass the candidate wheel, install site, and manifest to
the corresponding `--candidate-*` options. A local rebuild captures behavior from the
same committed source and can produce a different wheel digest from the historical
artifact below.

### PR 2 parent comparison

[`pr2-parent-comparison-macos-arm64.json`](pr2-parent-comparison-macos-arm64.json)
compares merged PR 1 commit `18fbf294cdedfef25439098028a28afcbfecdff2` with PR 2 commit
`ff01b983a533e6e43b125bb85a1f694854f76cd5`. Installed-wheel behavior and reservation
snapshots matched. The timing record uses three fresh processes per wheel, two warmup
batches, five timed batches, and 50 calls per batch on one Apple M4 Pro Mac mini running
macOS 26.7.3 and CPython 3.11.14. Values below are nanoseconds per call, calculated as
the median of each process's five batch medians.

| Case | PR 1 parent | PR 2 | Change |
|---|---:|---:|---:|
| Cold compile | 13,910 | 13,748 | -1.2% |
| Cached compile | 263 | 278 | +5.4% |
| Arrow workspace estimate | 1,658 | 1,626 | -1.9% |
| Row workspace estimate | 1,552 | 1,540 | -0.8% |
| JSON workspace estimate | 1,738 | 1,740 | +0.1% |
| Schema check | 1,742 | 1,719 | -1.3% |
| Arrow validation | 4,604 | 4,717 | +2.4% |
| Single-row validation | 2,137 | 2,135 | -0.1% |
| Python rows validation | 2,192 | 2,172 | -0.9% |
| Python rows normalization | 2,290 | 2,309 | +0.8% |
| JSON validation | 2,782 | 2,742 | -1.4% |
| JSON normalization | 2,926 | 2,863 | -2.1% |

This is a local small-call comparison for one host and interpreter. It is advisory and
does not close Phase 0.6 release gates or certify other platforms.

Run the Python compatibility checks against the installed wheel and the Rust path checks
from the repository.

```sh
PYTHONPATH="$run/baseline-site" python -m pytest -q \
  tests/test_refactor_compatibility.py tests/test_refactor_compatibility_harness.py \
  tests/test_exception_serialization.py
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
