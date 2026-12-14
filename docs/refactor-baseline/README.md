---
tags:
  - Archive
search:
  boost: 0.4
---

# SOLID refactor baseline

This baseline pins the Phase 0.6 implementation candidate before production refactoring.
Phase 0.6 remains an open candidate until its release gates pass. PRs 4 through 7 are
explicitly authorized provisional steps
while the Phase 0.6 release gates remain open. PRs 4 through 6 compare with their merged
parent trees. PR 7 compares the original baseline with merged PR 6. Keep the pre-refactor
baseline pinned and rerun the comparison with the verified Phase 0.6 release wheel as the
candidate once it is available.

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
`b81c4be662fb9a78a765569dd2315e7ded68adb2`. Installed-wheel behavior and reservation
snapshots matched. The timing record uses three fresh processes per wheel, two warmup
batches, five timed batches, and 50 calls per batch on one Apple M4 Pro Mac mini running
macOS 26.7.3 and CPython 3.11.14 with `PYTHONOPTIMIZE=1`. Each value below is the median
of the three process medians in nanoseconds per call.

| Case | PR 1 parent | PR 2 | Change |
|---|---:|---:|---:|
| Cold compile | 13,539 | 13,595 | +0.4% |
| Cached compile | 279 | 272 | -2.7% |
| Arrow workspace estimate | 1,618 | 1,602 | -1.0% |
| Row workspace estimate | 1,476 | 1,459 | -1.1% |
| JSON workspace estimate | 1,679 | 1,664 | -0.9% |
| Schema check | 1,694 | 1,664 | -1.8% |
| Arrow validation | 4,554 | 4,637 | +1.8% |
| Single-row validation | 2,162 | 2,116 | -2.2% |
| Python rows validation | 2,204 | 2,144 | -2.7% |
| Python rows normalization | 2,303 | 2,293 | -0.4% |
| JSON validation | 2,714 | 2,721 | +0.2% |
| JSON normalization | 2,866 | 2,772 | -3.3% |

This is a local small-call comparison for one host and interpreter. It is advisory and
does not close Phase 0.6 release gates or certify other platforms.

### PR 3 parent comparison

[`pr3-parent-comparison-macos-arm64.json`](pr3-parent-comparison-macos-arm64.json)
compares merged PR 2 commit `2bed7840adf3fff7ffa018fcd7f4a3e8b799d136` with scalar
conversion extraction commit `8e8f80f31676ee8f20c1b6d1e0c2d0912ae04dd2`. The installed
wheel snapshots matched. Three fresh processes per wheel used two warmup batches, five
timed batches, and 50 calls per batch on the same Apple M4 Pro Mac mini, macOS 26.7.3,
CPython 3.11.14, Rust 1.96.0, and Maturin 1.14.1. Each value below is the median of the
three process medians in nanoseconds per call.

| Case | PR 2 parent | PR 3 | Change |
|---|---:|---:|---:|
| Prepared Python row validation | 2,180 | 2,172 | -0.4% |
| Python row coercion | 2,306 | 2,283 | -1.0% |
| JSON validation | 2,780 | 2,741 | -1.4% |
| JSON normalization | 2,878 | 2,864 | -0.5% |

These one-row measurements cover small-call latency for one host and interpreter. They are
advisory, do not claim bulk throughput improvements, and do not close Phase 0.6 release
gates. Parent wheel SHA-256: `e6b7136304ffc0f44ab2d81a03769a556b5eab51d62d79328a95751e77cd49f4`.
PR 3 wheel SHA-256: `3ab042c3cfdbe5d5c189a18093603b83f46ed7c5b4d7dd31a2e2e68c06ecafb8`.

#### Scalar batches

The [scalar batch record](pr3-scalar-batches-macos-arm64.json) compares the same wheels
on 100,000 valid records per call with a cap of 100. The inputs exercise the prepared
Python row path, integral float to UInt16, signed and unsigned integer to float, integer
to Boolean, and decoded numeric and Boolean text. Row and JSON coercibility checks
return reports, and numeric normalization also returns canonical dictionaries.

The runner starts one fresh process per wheel in each of three rounds, reversing wheel
order in the middle round. Each case uses two warmups and five timed public calls per
process. Fixture generation and schema compilation precede timing. The runner verifies
every report and checks all normalized values, exact types, and key order after timing.
The raw record contains workspace reservations, JSON input sizes and hashes, the wheel
manifests, and every measured call. Workspace reservations describe managed scratch and
exclude the input and returned Python objects.

The comparison ran on the Apple M4 Pro with CPython 3.11.14 and `PYTHONOPTIMIZE=1`.
The timing columns are medians of process medians in milliseconds per call.
The final column is the median of the three within-round percentage changes.

| Case | PR 2 parent | PR 3 | Paired change |
|---|---:|---:|---:|
| Prepared Python rows | 7.313 | 7.261 | -0.1% |
| Python numeric coercibility | 12.461 | 11.370 | -8.6% |
| Python text coercibility | 9.768 | 10.344 | +4.3% |
| Python numeric normalization | 18.967 | 18.671 | -1.5% |
| JSON numeric coercibility | 18.325 | 18.031 | -1.6% |
| JSON text coercibility | 19.582 | 18.661 | -4.7% |
| JSON numeric normalization | 24.736 | 23.826 | -3.7% |

The largest median paired increase was 4.3%, below the 15% investigation threshold.

To reproduce either comparison, build and install both wheels, then pass the two wheel
manifests to the runner. Drop `--scalar-batches` to reproduce the small-call comparison.

```sh
run=$(mktemp -d "${TMPDIR:-/tmp}/licanius-refactor-pr3.XXXXXXXX")
python benchmarks/run_refactor_compatibility.py \
  --build-wheel 2bed7840adf3fff7ffa018fcd7f4a3e8b799d136 --out "$run/parent-dist"
python benchmarks/run_refactor_compatibility.py \
  --build-wheel 8e8f80f31676ee8f20c1b6d1e0c2d0912ae04dd2 --out "$run/candidate-dist"
parent=$(find "$run/parent-dist" -name 'licanius-*.whl' -print -quit)
candidate=$(find "$run/candidate-dist" -name 'licanius-*.whl' -print -quit)
python -m pip install --no-deps --target "$run/parent-site" "$parent"
python -m pip install --no-deps --target "$run/candidate-site" "$candidate"
PYTHONOPTIMIZE=1 python benchmarks/run_refactor_compatibility.py --scalar-batches \
  --baseline-wheel "$parent" --baseline-site "$run/parent-site" \
  --baseline-manifest "$run/parent-dist/wheel-manifest.json" \
  --candidate-wheel "$candidate" --candidate-site "$run/candidate-site" \
  --candidate-manifest "$run/candidate-dist/wheel-manifest.json" \
  --output "$run/pr3-scalar-batches.json"
```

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

### PR 4 primary JSON workload

The parent wheel was built from merged PR 3 commit
`9ff422e1631744eb625df552f14a2d18bffe3ca8`. The candidate wheel was built from PR 4
commit `8fa965ef2454eb038f6a03a70e6ec5c41aae257d`.
[Parent timings](pr4-parent-primary-macos-arm64.json) ·
[Candidate timings](pr4-candidate-primary-macos-arm64.json)

Both wheels ran the same 1M-row strict report-only fixture with a cap of 100 and
1,000 `lower_bound` findings. The 60,500,001-byte input has SHA-256
`12a36f0eec16397fe57958c9dc46def3006c4a247b7804c345133591d2f68a7b`.
The runner checked the ordered prefix before timing and checked exact counts and
retention on every timed call.

| Measurement | PR 3 parent | PR 4 candidate |
|---|---:|---:|
| Native median | 139.990 ms | 147.380 ms |
| Native process medians | 139.990, 141.132, 139.291 ms | 148.164, 147.380, 147.235 ms |
| Native managed bytes | 1,496,935 | 1,496,935 |
| Sampled RSS increase, median | 180,224 bytes | 147,456 bytes |
| Python decode plus row validation median | 259.989 ms | 263.060 ms |

The candidate native median was 5.3% slower than the parent. The investigation
threshold is a repeatable 15% slowdown. The RSS results are external samples from
separate fresh workers. Both measurements ran on one Apple M4 Pro Mac mini with
macOS 26.7.3, CPython 3.11.14, Rust 1.96.0, and Maturin 1.14.1. Each of three fresh
timing processes used two warmups and five timed calls.

Parent wheel SHA-256 `f50091924585f7a2a2182ca31ab62c9b8481b726b285805d285aeadbd604ed8e`.
Candidate wheel SHA-256 `76e1781cd52f06acbb85e92817033237b8944c11ad72121f92cfacb84e7e157d`.
Phase 0.6 release gates remain open.

### PR 5 workspace alignment

[`pr5-workspace-macos-arm64.md`](pr5-workspace-macos-arm64.md) records installed-wheel
workspace estimates and realized report capacities across Python rows, native JSON, and
Arrow at caps 0, 1, 100, and 1,025. The plan matched actual managed capacities in every
case. This local check covers workspace correctness only; it does not close Phase 0.6
release gates.

To reproduce the comparison, build and install a release wheel from each commit above
and run the [Phase 0.6 primary benchmark](../phases/0.6.md#4-primary-benchmark-and-controls)
for each wheel in sequence. Use the default workload settings and a separate output file
for each wheel.

### PR 6 Arrow execution policy

[`pr6-arrow-execution-macos-arm64.md`](pr6-arrow-execution-macos-arm64.md) records
installed-wheel Arrow conformance, exactly-once C Data/C Stream release and buffer identity
checks, and a local paired timing comparison against merged PR 5. The raw timing samples
are in [`pr6-arrow-policy-macos-arm64.json`](pr6-arrow-policy-macos-arm64.json). These
checks are provisional architecture evidence and do not close the Phase 0.6 release gates.

### PR 7 refactor closeout

The [PR 7 closeout record](pr7-closeout-macos-arm64.md) compares the original pinned
candidate with merged PR 6. It includes paired bulk Arrow and JSON measurements,
scalar conversion benchmarks, and installed-wheel compatibility evidence.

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
