---
tags:
  - Archive
search:
  boost: 0.4
---

# PR 7 provisional closeout evidence

PR 7 updates the architecture map and records the final local comparison for the
refactor sequence. The runtime candidate is merged PR 6 commit
`0634c3f810189be4cfa2197875923d21d75b7a4d`. The comparison remains provisional while
Phase 0.6 release gates are open. The pre-refactor baseline stays pinned for the later
comparison with the verified release wheel.

## Artifacts and environment

| | Pinned Phase 0.6 candidate | Merged PR 6 candidate |
|---|---|---|
| Commit | `01a66827134426472887161af983fbf9e0297a12` | `0634c3f810189be4cfa2197875923d21d75b7a4d` |
| Wheel | `licanius-0.5.1-cp311-abi3-macosx_11_0_arm64.whl` | `licanius-0.5.1-cp311-abi3-macosx_11_0_arm64.whl` |
| Wheel SHA-256 | `7a2093b71ae469a973bd582f741d5dba6a5d03b42c2e39603024692f8cc90560` | `61460327743899f521c4012ac5fe9d9d359a86e8ffd04092c022d08b8f9d72d4` |

Both wheels use Cargo.lock SHA-256
`914ad54e42622a233905872db2caf117ac1ba3495af2ab05fa1f62ec89d5b019`, Rust/Cargo
1.96.0, and Maturin 1.14.1. Measurements ran on macOS 26.7.3 arm64 with CPython
3.11.14. The benchmark records the machine architecture but not its exact hardware model;
these are local measurements, not designated-host certification.

The installed-wheel compatibility harness verified 63 installed files per wheel and
reported `behavior_equal: true`, including exact reports, outputs, workspace estimates,
and import paths. Public API, historical pickle paths, exception serialization, Phase 0.2
row behavior, and Phase 0.6 JSON behavior also passed against the candidate wheel. The
raw records are [compatibility](pr7-installed-compatibility-macos-arm64.json) and
[scalar batches](pr7-scalar-batches-macos-arm64.json).

## Paired Arrow runtime comparison

The Arrow runner used both pinned wheels with PyArrow 23.0.1. Each case used one million
rows, four requested workers, and three pairs of fresh processes. Each process ran two
warmups and five timed public calls. The flat fixture uses three primitive columns. The
mixed fixture uses primitive, dictionary, and run-end encoded columns. The runner checks
exact counts and ordered findings after each call. Sparse inputs yield 735 findings.

| Layout | Findings | Report cap | Effective workers | Baseline ms | PR 6 ms | Paired change |
|---|---|---:|---:|---:|---:|---:|
| Flat | Dense | 100 | 4 | 0.228 | 0.254 | +3.19% |
| Mixed | Dense | 100 | 2 | 0.456 | 0.433 | −6.86% |
| Mixed | Dense | 100,000 | 2 | 32.759 | 31.907 | −1.07% |
| Mixed | Valid | 100 | 2 | 0.297 | 0.304 | +1.43% |
| Flat | Sparse | 1,025 | 4 | 12.518 | 12.443 | −0.60% |
| Mixed | Sparse | 1,025 | 2 | 10.642 | 10.835 | +3.49% |

The latency columns show medians of process medians. The paired change is the median
of the within-pair changes. The largest paired increase was 3.49%. The full record
contains the artifact hashes, pair order, and raw timings.
[Arrow timing record](pr7-arrow-paired-macos-arm64.json)

## Paired JSON runtime and memory comparison

Each strict report-only workload used the same deterministic 0.6 order generator on both
installed wheels, with one `quantity` failure per 1,000 rows and `max_errors=100`. The
runner checked exact counts and the ordered prefix. Each round measured both wheels for
each engine, reversing wheel and engine order in the middle of three rounds. Each wheel
and engine used a fresh timing process with two warmups and five timed calls, plus a
separate process for RSS sampling at 0.5 ms intervals. The latency columns are medians
of process medians, and percentages are medians of within-round changes. RSS columns
show median sampled increases.

| Rows | Input bytes | Native ms, baseline → PR 6 (paired change) | Native managed bytes | Native RSS delta MiB, baseline / PR 6 | Python decode + rows ms, baseline → PR 6 (paired change) | Python managed bytes | Decoded Python object estimate (bytes) | Python RSS delta MiB, baseline / PR 6 |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 100K | 6,050,001 | 14.38 → 15.20 (+5.0%) | 1,496,935 | 0.156 / 0.172 | 27.15 → 26.74 (−1.5%) | 32,443 | 22,401,268 | 27.97 / 27.98 |
| 1M | 60,500,001 | 142.33 → 150.13 (+5.5%) | 1,496,935 | 0.156 / 0.141 | 276.41 → 274.06 (+0.2%) | 32,443 | 224,449,012 | 282.20 / 282.23 |
| 5M | 302,500,001 | 720.11 → 765.04 (+6.2%) | 1,496,935 | 0.156 / 0.172 | 1,382.50 → 1,407.92 (−0.2%) | 32,443 | 1,123,948,148 | 1,403.39 / 1,403.36 |

The Python decode plus validation to native JSON ratios within the PR 6 wheel were
1.759, 1.826, and 1.840 for 100K, 1M, and 5M rows. The native median paired increases
ranged from 5.0% to 6.2%, below the 15% investigation threshold. Native managed
workspace stayed at 1,496,935 bytes on both wheels. The decoded Python
object estimates in the table and the sampled RSS increases measure separate costs.
The raw records retain per-process samples and wheel order.
[100K rows](pr7-json-paired-100k-macos-arm64.json) ·
[1M rows](pr7-json-paired-1m-macos-arm64.json) ·
[5M rows](pr7-json-paired-5m-macos-arm64.json)

The 1M input has SHA-256
`12a36f0eec16397fe57958c9dc46def3006c4a247b7804c345133591d2f68a7b`. The 100K input
has SHA-256 `fe6d3e2d3b7247cc04ef99bc9fac498735b855cdd857779ac4dd6978266febb5`; the 5M
input has SHA-256 `707364f7d31ef235adbf2d513477eb5bc0a75599de7c828e85ac6329da7e7160`.

The 100K scalar batches used 100,000 rows per call and a cap of 100. These paired changes
are medians of within-round ratios across three rounds; positive values indicate the PR 6
wheel was slower.

| Case | Pinned candidate ms | PR 6 ms | Paired change |
|---|---:|---:|---:|
| Prepared Python rows | 9.40 | 8.75 | −6.9% |
| Numeric Python coercibility | 14.08 | 13.24 | −5.7% |
| Numeric Python normalization | 20.72 | 21.06 | +1.5% |
| Text Python coercibility | 10.70 | 10.83 | +0.8% |
| Numeric JSON coercibility | 18.70 | 19.78 | +5.6% |
| Text JSON coercibility | 20.30 | 21.67 | +7.6% |
| Numeric JSON normalization | 25.85 | 27.11 | +5.0% |

The largest paired increase was 7.6%. These advisory single-host measurements do not
establish a speedup or close the Phase 0.6 performance gate.

## Verification and remaining gates

- `cargo test --workspace --locked`: 46 passed, including the public Rust API and native
  binding tests. `cargo clippy --workspace --all-targets --locked -- -D warnings` passed.
- `mkdocs build --strict` passed.
- The installed candidate wheel passed 153 tests across compatibility, exception
  serialization, Phase 0.2 row behavior, and Phase 0.6 JSON.
- `maturin sdist` and `scripts/release_artifacts.py check-sdist` passed. The source archive
  rebuilt from this tree was installed into a separate target and passed the same 153 tests.
- Historical pickle and import shims remain because the compatibility suite checks those
  supported paths. No compatibility shim was removed.
- The [PR CI run](https://github.com/eddiethedean/licanius/actions/runs/47733000427)
  passed all eight wheel targets, all eight Python CI jobs, the source-distribution job,
  documentation, and the release bundle. Phase 0.6 6B, U1–U9, and designated-host release
  evidence remain open.

Build both commits with `benchmarks/run_refactor_compatibility.py --build-wheel` and
install each wheel into a separate target directory. Keep each wheel manifest with its
artifact. Set `baseline_wheel`, `baseline_site`, `candidate_wheel`, and `candidate_site`
to the corresponding paths. Run the three JSON sizes and the Arrow comparison from the
repository root. The JSON runner uses `psutil`, and the Arrow runner uses PyArrow.

```sh
for rows in 100000 1000000 5000000; do
  python benchmarks/run_phase_06.py \
    --baseline-site "$baseline_site" --baseline-wheel "$baseline_wheel" \
    --site "$candidate_site" --wheel "$candidate_wheel" --rows "$rows" \
    --output "json-paired-$rows.json"
done
python benchmarks/run_pr6_arrow_policy.py \
  --parent-site "$baseline_site" --parent-wheel "$baseline_wheel" \
  --parent-revision 01a66827134426472887161af983fbf9e0297a12 \
  --candidate-site "$candidate_site" --candidate-wheel "$candidate_wheel" \
  --candidate-revision 0634c3f810189be4cfa2197875923d21d75b7a4d \
  --output arrow-paired.json
```

Use `--scalar-batches` on the same compatibility runner to reproduce the scalar table.
