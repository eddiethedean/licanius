# PR 7 provisional closeout evidence

PR 7 updates the architecture map and records the final local comparison for the
refactor sequence. The runtime candidate is merged PR 6 commit
`0634c3f810189be4cfa2197875923d21d75b7a4d`; this PR changes documentation and evidence
only. The comparison remains provisional because Phase 0.6 release gates are open. It
does not re-pin the release baseline or certify other platforms.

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

## Paired JSON runtime and memory comparison

Each strict report-only workload used the same deterministic 0.6 order generator on both
installed wheels, with one `quantity` failure per 1,000 rows and `max_errors=100`. The
runner checked exact counts and the ordered prefix. Each engine used three fresh
processes, two warmups, five timed calls per process, and a separate external RSS process
for one call. RSS samples ran every 0.5 ms. Managed workspace, Python object estimates,
and sampled process RSS are separate measures.

| Rows | Input bytes | Native ms, baseline → PR 6 (change) | Native managed bytes | Native RSS delta MiB, baseline / PR 6 | Python decode + rows ms, baseline → PR 6 (change) | Python managed bytes | Decoded Python objects | Python RSS delta MiB, baseline / PR 6 |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 100K | 6,050,001 | 14.58 → 15.30 (+5.0%) | 1,496,935 | 0.156 / 0.203 | 26.71 → 27.15 (+1.6%) | 32,443 | 22,401,268 | 27.97 / 27.95 |
| 1M | 60,500,001 | 143.98 → 154.56 (+7.3%) | 1,496,935 | 0.156 / 0.188 | 274.99 → 277.36 (+0.9%) | 32,443 | 224,449,012 | 282.24 / 282.20 |
| 5M | 302,500,001 | 732.41 → 777.12 (+6.1%) | 1,496,935 | 0.172 / 0.172 | 1,421.22 → 1,447.19 (+1.8%) | 32,443 | 1,123,948,148 | 1,403.13 / 1,403.18 |

The baseline-to-native median ratios within the PR 6 wheel were 1.774, 1.795, and 1.862
for 100K, 1M, and 5M rows. The native runtime medians were 5.0% to 7.4% higher than
the pinned candidate in these local runs, below the 15% investigation threshold. The
small native RSS deltas are sampled process observations, not an allocation guarantee;
managed workspace stayed exactly 1,496,935 bytes. Python decoding and validation used
224,012, 224,449, and 1,123,948,148 bytes of decoded object storage at those sizes. The
per-process RSS deltas and timing samples are in the raw [100K baseline](pr7-baseline-100k-macos-arm64.json),
[100K candidate](pr7-candidate-100k-macos-arm64.json),
[1M baseline](pr7-baseline-primary-macos-arm64.json),
[1M candidate](pr7-candidate-primary-macos-arm64.json),
[5M baseline](pr7-baseline-5m-macos-arm64.json), and
[5M candidate](pr7-candidate-5m-macos-arm64.json) records.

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

To reproduce the three primary workload sizes, install each built wheel into its own
target directory, then run `benchmarks/run_phase_06.py` once per wheel at `--rows 100000`,
the default 1,000,000 rows, and `--rows 5000000`. The raw records above retain the exact
wheel and input hashes, process samples, report checks, workspace totals, and RSS
measurements. Rebuild each artifact with this command and keep the generated wheel
manifest with its wheel:

```sh
python benchmarks/run_refactor_compatibility.py \
  --build-wheel "$revision" --out "$run/dist"
```

Use `--scalar-batches` on the same compatibility runner to reproduce the scalar table.
