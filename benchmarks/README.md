# Benchmarks

From the repository root, create a fresh output directory in the shell that will run these commands. The examples read versioned evidence from `docs/` and write new results and charts beneath `$benchmark_run`.

```bash
benchmark_run=$(mktemp -d "${TMPDIR:-/tmp}/licanius-bench.XXXXXXXX")
```

The 0.1 synthetic Arrow harness compares the complete Licanius call with PyArrow compute and native Polars expressions on equivalent primitive workloads. See [the protocol and measured results](../docs/PERFORMANCE.md#phase-01-baseline). Run `python benchmarks/run_phase_01.py --help` for process, repetition, and workload options. The reviewed local advisory run and historical prototype results are available in the [benchmark record](../docs/releases/0.1-local-benchmark.json) and [research ledger](../docs/RESEARCH.md).

The historical 0.1 README charts use the preserved [2026-12-01 M4 Pro Mac mini run](../docs/benchmark-graphics/0.1.0-local.json), containing 36 fresh-process timing records and 21 external RSS records. The exact wheel hash, host, environment, workload checks and per-process results are preserved with the data. Install Matplotlib to regenerate the SVG and PNG charts.

```bash
python benchmarks/plot_phase_01.py docs/benchmark-graphics/0.1.0-local.json "$benchmark_run/phase-0.1-charts"
```

The memory chart reports managed workspace separately from RSS. The external sampler measures the child process after input creation and warmups, while a separate parent process polls it every 0.5 ms. This can observe memory use during native execution that holds the Python interpreter lock; brief peaks between polls may still be missed. To rerun the latency protocol and externally sampled memory cases:

```bash
python benchmarks/run_phase_01.py --processes 3 --warmups 2 --repetitions 5 --output "$benchmark_run/phase-0.1-timing.json"
for rows in 100000 1000000 5000000; do
  for run in 1 2 3; do
    python benchmarks/sample_phase_01_rss.py --scenario P-5M-valid --rows "$rows" --competitor licanius
  done
done
for competitor in licanius pyarrow polars; do
  for run in 1 2 3; do
    python benchmarks/sample_phase_01_rss.py --scenario P-5M-valid --rows 5000000 --competitor "$competitor"
  done
done
```

Repeat the Licanius sampler for `P-1M-invalid` and `P-sparse-null` to verify the independently checked bounded diagnostic prefixes as part of memory sampling. The measurements remain local advisory evidence because desktop background work was not fully isolated; they do not close the dedicated-host release gate.

## Phase 0.2 candidate comparison

The Phase 0.2 runner compares release-profile Licanius wheels with PyArrow, Polars, Pydantic and msgspec. Pin its Python dependencies with `python -m pip install -r requirements-benchmark.txt`. The runner checks results outside timed regions and stores each process result, artifact hash, environment, configuration and separate RSS sample in JSON. It does not claim equivalent output semantics where one implementation returns a bounded report and another returns model objects.

For a fresh local reproduction on the same OS/architecture:

1. Create a worktree at the frozen 0.1.0 source commit and build that wheel. Build the Phase 0.2 candidate from the commit under test. Both wheels should use the same release toolchain and interpreter target.
2. Install the two wheels into separate target directories, without dependencies. Keep the benchmark dependencies in the active virtual environment.
3. Run the matrix with three processes, two warmups and five timed calls. The RSS cases are launched separately with zero warmups and one call, while a parent process samples RSS every 0.5 ms.

For a historical Phase 0.2 checkout, build the candidate from its source revision and pass the single wheel in each fresh build directory.

```bash
git worktree add --detach "$benchmark_run/v01-source" 4944385c137b25579567bb6c5a46fab919194107
(cd "$benchmark_run/v01-source" && maturin build --release --locked --out "$benchmark_run/v01-dist")
maturin build --release --locked --out "$benchmark_run/v02-dist"
python -m pip install --no-deps --target "$benchmark_run/v01-site" "$benchmark_run"/v01-dist/*.whl
python -m pip install --no-deps --target "$benchmark_run/v02-site" "$benchmark_run"/v02-dist/*.whl
python benchmarks/run_phase_02.py \
  --current-site "$benchmark_run/v02-site" --v01-site "$benchmark_run/v01-site" \
  --current-wheel "$benchmark_run"/v02-dist/*.whl --v01-wheel "$benchmark_run"/v01-dist/*.whl \
  --processes 3 --warmups 2 --repetitions 5 --rss-interval-ms 0.5 \
  --output "$benchmark_run/phase-0.2-local-candidate.json"
```

The runner pins Polars and PyArrow compute to one thread each. Record the host and whether other desktop work was active. The versioned release runner additionally covers 500K strict and coercion peers. Use the extended release matrix below for width, key-order, rule-combination, invalid, and fixed-workspace workloads.

Render the five Phase 0.2 candidate graphics directly from the retained JSON (Matplotlib is pinned above):

```bash
python benchmarks/plot_phase_02.py \
  docs/releases/phase-0.2-local-candidate.json \
  "$benchmark_run/phase-0.2-candidate-charts"
```

The generated assets are `phase-0.2-candidate-arrow-runtime`, `phase-0.2-candidate-arrow-memory`, `phase-0.2-candidate-python-rows`, `phase-0.2-candidate-coercion-runtime` and `phase-0.2-candidate-coercion-memory`, each in SVG and PNG. Managed workspace is reported separately from sampled RSS. RSS cases include prepared inputs and imported runtimes in their baseline; the external sampler can miss short peaks.

### Before/after and prototype comparison

`compare_prototype.py` reproduces the matched optimization study in [`phase-0.2-prototype-comparison.json`](../docs/releases/phase-0.2-prototype-comparison.json). Install the two stable-ABI Phase 0.2 wheels (before and after), the original POC 0.6 CPython 3.11 wheel, and a separate POC build with `simd::select()` forced to return `(portable, "portable-ablation")`, each in a separate target directory. Use the exact wheel hashes in the JSON. Run with Python 3.11 and the pinned benchmark dependencies:

```bash
python benchmarks/compare_prototype.py \
  --site phase02_before=/path/to/before-site --wheel phase02_before=/path/to/before.whl \
  --site phase02=/path/to/optimized-site --wheel phase02=/path/to/optimized.whl \
  --site poc=/path/to/poc-site --wheel poc=/path/to/poc.whl \
  --site portable=/path/to/portable-site --wheel portable=/path/to/portable.whl \
  --output "$benchmark_run/prototype-comparison.json"
```

The comparison runs 3 fresh timing processes per case (2 warmups, 5 calls) and one independent first-call RSS process; verification takes place after timing and the memory sampling handshake. Use `--cases` to select a workload subset. The POC has a coarser error code vocabulary and a different Python ABI, so comparisons check counts and ordered row/field positions and record both sets of codes. The `phase02_before` and `phase02` reports also match the exact expected primary code. The full peer benchmark used to regenerate the README is still run with `run_phase_02.py` and `plot_phase_02.py` above; the previous peer measurements are preserved in `docs/releases/phase-0.2-preoptimization-local.json`.

### Same-ABI comparison

The final [same-ABI run](../docs/releases/phase-0.2-same-abi-comparison.json) compares two production stable-ABI builds, the unchanged v0.6 POC rebuilt using stable ABI, and the original CPython-specific POC. Build the prototype from its frozen source with `maturin build --release --locked --features pyo3/abi3-py311 --interpreter python --out /path/to/poc-abi3-dist`. Install the resulting and original wheels into separate directories. In the `compare_prototype.py` command above, set `poc` to the stable-ABI build, add `--site poc_original=/path/to/original-site --wheel poc_original=/path/to/original.whl`, and omit `portable` if no separate SIMD ablation is needed. The harness now also includes clustered and fragmented null masks and wide reordered keys. The [interim density-only results](../docs/releases/phase-0.2-scalar-plan-interim.json) document the regression corrected by the fragmentation probe.

### Remaining-gap staged benchmark

`phase02_gap_followup.py` runs seven seeded shuffled fresh-process rounds, with three warmups and 15 timed calls per round, verifying error counts, primary codes and ordered prefixes. Supply `--site NAME=/path/to/installed-wheel --wheel NAME=/path/to/wheel` for `phase02` (prior candidate), `poc` (stable-ABI POC), `phase02_report_schema`, `phase02_adaptive_key`, and `phase02_word` (final safe mixed-word build). See the exact source revisions and wheel hashes in [`phase-0.2-gap-followup.json`](../docs/releases/phase-0.2-gap-followup.json). The previous [paired investigation](../docs/releases/phase-0.2-gap-investigation.json) and [scratch ablations](../docs/releases/phase-0.2-gap-ablation.json) are retained. The initial matching schema, tuple transport, and identity-map ablations were independent scratch builds; the unconditional map is not shipped. The production lookup adapts per call. The stage runner includes 16-field Arrow inputs and both reused and dynamically created reversed wide Python keys. Rebuild each artifact in an isolated target directory to prevent stale native artifacts during source-variant builds.

## 0.2.0 release candidate matrix

Use the actual published 0.1.0 wheel for matched baseline comparisons. Set `candidate_wheel` to the path of the local 0.2.0 candidate wheel.

```bash
python -m pip download --no-deps --only-binary=:all: --dest "$benchmark_run/published-01" licanius==0.1.0
python -m pip install --no-deps --target "$benchmark_run/published-01-site" "$benchmark_run"/published-01/*.whl
python -m pip install --no-deps --target "$benchmark_run/candidate-02-site" "$candidate_wheel"
python benchmarks/run_phase_02.py \
  --current-site "$benchmark_run/candidate-02-site" --v01-site "$benchmark_run/published-01-site" \
  --current-wheel "$candidate_wheel" --v01-wheel "$benchmark_run"/published-01/*.whl \
  --output "$benchmark_run/peers.json"
python benchmarks/phase02_release_matrix.py \
  --current-site "$benchmark_run/candidate-02-site" --v01-site "$benchmark_run/published-01-site" \
  --current-wheel "$candidate_wheel" --v01-wheel "$benchmark_run"/published-01/*.whl \
  --output "$benchmark_run/extended.json"
```

The extended runner shuffles cases deterministically (seed 20261201), starts separate child processes, checks exact-fit and one-byte-short budgets, exact counts, codes and ordered prefixes, and records external RSS and OS high-water when available. Cases use 1/3/11/16-column Arrow data (sliced, chunked, nullable), cap 0/1/100, 1/4/11/16-field dictionaries (ordered/shuffled, missing/extra), cold/warm/clear compilation, list and generator input, all numeric rule families, repeated/unique coercion, invalid late/dense cases, and fixed-size 100K/1M/5M managed-memory runs. The memory cases use prepared lists referencing shared existing source rows to keep the strategy explicit; full conversion still allocates normalized dictionaries. Invalid peers are compared separately: per-row discard counts invalid rows, Pydantic batch returns an error count, msgspec batch fails fast and only verifies rejection. None substitutes for Licanius' exact bounded prefix.

Run `--groups` with a subset of group names for focused debugging, not full gate certification. Run the complete suite on an isolated identified host. For the 0.2.0 PR, the `release-benchmarks` label starts this suite on a dedicated ephemeral Ubuntu runner VM with the exact tested manylinux x86-64 wheel. It is not a dedicated physical CPU guarantee. The source commit, package hashes, host information and results are retained as CI artifacts and indexed in the release record.

Render the new chart family without overwriting the historical candidate assets:

```bash
python benchmarks/plot_phase_02.py docs/releases/0.2.0-local-preflight.json "$benchmark_run/phase-0.2-preflight-charts" --prefix phase-0.2.0-preflight
```

The optional `release-gap-check` PR label runs only `phase02_empty_followup.py` after building the tested wheel matrix. It compares zero/10K-row public calls for caps 0/1/100 in seven seeded shuffled rounds, with three warmup and ten timed batches (256 empty calls, 64 small calls per batch). Compare paired round-level ratios as well as independent medians, and preserve spread. Linux fixed-affinity evidence uses `taskset -c CPU python benchmarks/phase02_empty_followup.py ...` sequentially on two vCPUs. The [release record](../docs/releases/0.2.0.md) identifies the actual tested wheels, CPU models and raw evidence.

### Scaling line charts and local hover explorer

The README now uses immutable **line charts** rendered from the same versioned Mac evidence. This preserves the older bar-chart series rather than overwriting its URLs. Generate the five PNG/SVG families and the self-contained interactive HTML (no browser-side dependencies or network access needed):

```bash
python benchmarks/plot_phase_02_lines.py docs/releases/0.2.0-local-preflight.json "$benchmark_run/phase-0.2-lines"
```

The Arrow line series connects valid 100K, 1M and 5M observations; the 1M all-invalid observation is shown as a separate hollow marker, not part of a valid-row curve. The strict and coercion series connect 100K and 500K observations, with a separate panel per coercion rate using common axes. Managed bytes and sampled RSS remain different measurements. Open `phase-0.2.0-lines-explorer.html` locally for hover/touch/keyboard comparisons and tables; GitHub/PyPI README uses only static PNGs. The chart-data tests verify every plotted peer observation against the retained raw JSON.

## Phase 0.2 review-hardening regression check

Compare the prior installed release-profile 0.2.0 candidate with the hardened candidate in separate target installations. Pass their exact wheel files to record SHA-256 hashes. This samples Arrow, strict rows, reused and runtime-created keys, coercion and cold/warm compilation; it does not replace the full release matrix.

```bash
python benchmarks/phase02_review_followup.py \
  --baseline-site /path/to/baseline-site --candidate-site /path/to/candidate-site \
  --baseline-wheel /path/to/baseline.whl --candidate-wheel /path/to/candidate.whl \
  --rounds 5 --repetitions 7 --output "$benchmark_run/0.2.0-review-followup.json"
```

To refresh the 0.2.0 build's complete peer charts, first run `run_phase_02.py` against the actual published 0.1 wheel and hardened 0.2 release-profile wheel (three fresh timing processes per case, two warmups, five calls, separate first-call RSS samples). Then render the original and expanded comparisons together:

```bash
python benchmarks/plot_phase_02_lines.py docs/releases/0.2.0-final-peer-matrix.json "$benchmark_run/phase-0.2-branded-lines" \
  --prefix phase-0.2.0-branded-lines --expanded docs/releases/0.2.0-expanded-peer-matrix.json
```

The README pins the two highlighted chart images to the asset commit; the documentation guide serves all nine and the interactive explorer. The older 0.1 timings remain in the raw evidence and methodology, but the active charts focus on the current version and competing implementations. Do not overwrite the earlier evidence or claim results apply to a different binary.

### Expanded comparison (separate optional environments)

Install the exact locally built release-profile Licanius 0.2.0 wheel in each environment and add the listed benchmark-only packages (Python 3.11; versions recorded in the raw evidence). Use separate environments because the data-quality stacks have different dependencies. No optional packages are required by Licanius itself.

| Suite | Additional packages |
|---|---|
| `polars` | `numpy==2.4.3 pyarrow==23.0.1 polars==1.39.3 psutil==7.2.2 pandera[polars]==0.36.0 framelaw==0.6.0` |
| `patito` | `numpy==2.4.3 pyarrow==23.0.1 polars==1.39.3 psutil==7.2.2 patito==0.8.6` |
| `gx` | `numpy==2.4.3 pyarrow==23.0.1 pandas==2.3.3 psutil==7.2.2 great-expectations==1.25.0` |
| `soda` | `numpy==2.4.3 pyarrow==23.0.1 psutil==7.2.2 duckdb==1.5.1 soda-core==4.32.0 soda-duckdb==4.32.0` |

For each suite, run serially (use the corresponding environment's interpreter):

```bash
python benchmarks/run_expanded_peers.py --suite polars --wheel /path/to/licanius-0.2.0.whl --out "$benchmark_run/polars.json"
# Repeat for patito, gx and soda with their own output files.
python - "$benchmark_run" <<'PY'
import json
import sys
from pathlib import Path

run = Path(sys.argv[1])
names = ("polars", "patito", "gx", "soda")
results = {name: json.loads((run / f"{name}.json").read_text()) for name in names}
(run / "0.2.0-expanded-peer-matrix.json").write_text(json.dumps(results, indent=2, sort_keys=True) + "\n")
PY
```

Each suite compares one or more frameworks on their supported representation with an independently timed Licanius baseline. All valid fixtures contain varied ages and salaries; the 1M invalid fixture corrupts three fields in every hundredth row. Thirteen boundary/null/nonfinite probes run before the benchmark. The default protocol is three fresh timing processes, two warmups, five calls, and a separate first-call RSS process per case (0.5 ms external sampling). Use the same hardware and report output/error-contract differences rather than pooling cross-layout ratios.

### Published 0.2.0 Python invalid/missing baseline (for phase 0.3)

Run a matched five-scenario matrix against the actual published wheel using the benchmark-only dependencies. The supplied installed site must match the exact wheel; the runner verifies packaged files and records its SHA-256.

```bash
python -m pip download --no-deps --only-binary=:all: --dest "$benchmark_run/published-02" licanius==0.2.0
python -m pip install --no-deps --target "$benchmark_run/published-02-site" "$benchmark_run"/published-02/*.whl
python benchmarks/run_invalid_rows.py --package-path "$benchmark_run/published-02-site" \
  --wheel "$benchmark_run"/published-02/*.whl --out "$benchmark_run/0.2.0-published-invalid-rows.json"
```

Run against the appropriate current wheel and a distinct output file for 0.3 evidence; never overwrite the retained 0.2 record. Same 500K prepared dictionaries, one defect per affected row, 1% range/missing/null separately and 10% mixed; full-scan variants verify exact counts and bounded diagnostic prefix. msgspec batch only verifies first-error rejection and is labeled separately. See [published baseline methodology](../docs/PERFORMANCE.md#published-020-invalid-python-records-baseline).

## Phase 0.3 release measurements

Install the candidate, the exact published 0.2.0 wheel for the test host, and optionally a forced-portable candidate into separate target directories. Build the latter with `maturin build --release --locked --features pyo3/abi3-py311,licanius-core/portable-only`. The runner verifies the installed files against each supplied wheel.

```sh
python benchmarks/run_phase_03.py \
  --candidate-wheel "$candidate_wheel" --candidate-site "$candidate_site" \
  --published-wheel "$published_wheel" --published-site "$published_site" \
  --portable-wheel "$portable_wheel" --portable-site "$portable_site" \
  --groups arrow rows row-key-layouts scheduling peers widths stress --output "$benchmark_run/0.3.0-candidate.json"
python benchmarks/plot_phase_03.py "$benchmark_run/0.3.0-candidate.json" "$benchmark_run/phase-0.3-charts"
```

Omit the two portable arguments if that artifact is unavailable. The `stress` group allocates a 1.7 GB input and runs only when selected. Each round runs fresh worker processes in a seeded shuffled order. The runner records two warmups, five timed calls, checked counts and prefixes, workspace categories, effective workers, backend selection, external RSS and process high-water memory. Cold samples are retained separately. Source setup stays outside the timer, and any native Polars export inside a call is identified in the layout field.

For the native x86-64 comparison, run `--groups simd` with both release-profile builds or apply the `phase-0.3-evidence` label to the release PR. Record the actual selected backend in each run. The [0.3.0 release record](../docs/releases/0.3.0.md) links the retained hashes and results.

The [Phase 0.3 acceptance protocol](../docs/PERFORMANCE.md#phase-03-performance-target) specifies the fixed PyArrow and published-wheel comparisons.

Run `--groups row-key-layouts` on its own to compare runtime-created keys, shuffled insertion order, and both together. The group tests 100K and 500K records in valid, mixed-invalid, coercion, and normalized-output workloads. It verifies ordered diagnostics and summary counts, and checks that normalized dictionaries retain the original key objects.

Run the isolated kernel comparisons separately from the published-wheel matrix. Use a new build directory for the nine release-profile variants.

```sh
python benchmarks/phase03_kernel_ablation.py \
  --ref 1de7e0380f71b4e6b7c2972a8dae676614af5a84 \
  --build-dir "$benchmark_run/phase-0.3-kernel-builds" \
  --output "$benchmark_run/phase-0.3-kernel-ablation.json"
```

The harness varies one implementation choice at a time in archived copies of the candidate source. It checks installed package bytes against each wheel and verifies exact counts and ordered prefixes outside the timer. The [candidate record](../docs/releases/phase-0.3-candidate.md#isolated-kernel-comparisons) links the measured results.
