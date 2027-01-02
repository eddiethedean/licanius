# Benchmarks

From the repository root, create a fresh output directory in the shell that will run these commands. The examples read versioned evidence from `docs/` and write new results and charts beneath `$benchmark_run`.

```bash
benchmark_run=$(mktemp -d "${TMPDIR:-/tmp}/licanius-bench.XXXXXXXX")
```

## Phase 0.21 CSV

Use matching installed Python wheels with the CSV extra and the npm package. From the checkout, set `node_project` to the directory containing the installed `node_modules`. The Python command generates files, an exported contract and a manifest. The Node command reads them.

```bash
python benchmarks/check_phase_21.py "$benchmark_run/csv"
cp benchmarks/check_phase_21.cjs "$node_project/"
node "$node_project/check_phase_21.cjs" "$benchmark_run/csv"
```

Compare accepted bytes against the [frozen hashes](../docs/phases/csv-reader.md#million-row-fixtures) and managed reservations at 100K, 1M and 5M records. These checks do not time operations or sample process RSS. See the [measurement protocol](../docs/phases/csv-reader.md#approved-performance-targets) for matched comparisons.

### Reproduce the CSV performance checks

Run the scale checks above first. Use an installed Python candidate with CPython 3.11, the five adapters, PyArrow 23.0.1, pandas 2.3.3, NumPy 2.4.3, Polars 1.39.3 and psutil 7.2.2. Use Node 26.7.0 with the same candidate tarball. Set `reference_python` to the Python executable with the verified 0.20.0 packages and `reference_node` to a separate directory with the installed 0.20.0 npm package. Match the interpreter and dependency versions across both installations.

Set `candidate_tarball` to the absolute path of the verified candidate. Use a fresh data directory. Run the suites serially on the [designated host](../docs/phases/csv-reader.md#approved-node-targets) with Python assertions enabled. The import preparation step constructs the independent expected values, hashes and byte spans.

```bash
data="$benchmark_run/data"
mkdir -p "$data"
python benchmarks/run_phase_21.py "$data" prepare
cp "$benchmark_run/csv/order.json" "$data/"
npm install --ignore-scripts --no-audit --no-fund --save-exact --prefix "$data" "$candidate_tarball" csv-parse@6.1.0
python benchmarks/run_phase_21_import.py "$data" "$benchmark_run/imports" prepare
python benchmarks/run_phase_21_shared.py "$data" "$benchmark_run/shared" "$reference_python" "$reference_node"
python benchmarks/run_phase_21.py "$data" run
python benchmarks/run_phase_21.py "$data" summary > "$benchmark_run/python.json"
python benchmarks/run_phase_21_node.py "$data" "$benchmark_run/node"
python benchmarks/run_phase_21_import.py "$data" "$benchmark_run/imports" run
```

Keep the manifests, lockfiles, host and power details, raw samples and output checks with the tested commit. For the [Python targets](../docs/phases/csv-reader.md#approved-performance-targets), use the median paired records-to-native time ratio for validation and normalization. For pandas use the stream-to-Arrow time ratio and the reduction in median sampled peak RSS. For Node use the control-to-native time ratio. Report the shared-route comparisons against 0.20.0 separately under the [regression policy](../docs/PERFORMANCE.md#regression-and-gate-policy).

## Phase 0.19 encoded Arrow validation

Run [the paired workload](run_phase_19.py) from a directory containing an installed npm package and a Python environment with the matching wheels and PyArrow. Set `repo` to the source checkout. Use separate installations for the baseline and development builds.

```bash
for round in 1 2 3; do
  for layout in dictionary runs plain listview; do
    python "$repo/benchmarks/run_phase_19.py" "$layout" >> "controls-$round.jsonl"
  done
done
```

Run the new layouts on the development build alone.

```bash
for round in 1 2 3; do
  for rows in 100000 1000000 5000000; do
    python "$repo/benchmarks/run_phase_19.py" orders --rows "$rows" >> "orders-$round.jsonl"
  done
  for cardinality in 16 100000; do
    python "$repo/benchmarks/run_phase_19.py" "$cardinality" >> "text-$round.jsonl"
  done
done
```

Each invocation checks the full retained prefix, count, stage, status and truncation for both bindings. Compare identical contract and IPC hashes. Exclude the first two calls per process and retain the five timed calls. The [local samples](../docs/benchmark-results/phase-0.19-local.json) include two warmups in each seven-element array. For the separate RSS probe, an external psutil process sampled each child approximately every millisecond from a ready signal after input and plan preparation through process exit after 100 repeated validations. Short peaks may be missed. See [the remaining qualification work](../docs/phases/0.19.md#implementation-status).

## Phase 0.15 Python records and JSON

Run [the reader comparison](run_phase_15_readers.py) from the repository root. These commands use the public 0.14.0 baseline and build the measured 0.15.0 revision locally. Use CPython 3.11.15 and Rust 1.96.0 to match the [recorded run](../docs/BENCHMARKS.md#python-0150-records-and-json). Run on an idle machine with the `benchmark_run` directory created above.

```bash
python3.11 -m venv "$benchmark_run/base"
python3.11 -m venv "$benchmark_run/new"
python3.11 -m venv "$benchmark_run/build"
base="$benchmark_run/base/bin/python"
new="$benchmark_run/new/bin/python"
build="$benchmark_run/build/bin/python"
mkdir "$benchmark_run/source"
git archive 66215f8b6e9ae4547736135d69d6bab2dfc4267f | tar -x -C "$benchmark_run/source"
"$build" -m pip install -r "$benchmark_run/source/requirements-build.txt"
"$build" "$benchmark_run/source/scripts/build_adapter_wheels.py" --out "$benchmark_run/wheels"
"$base" -m pip install --only-binary=:all: typing_extensions==4.15.0 "licanius[json]==0.14.0"
"$new" -m pip install typing_extensions==4.15.0
"$new" -m pip install --no-index --find-links "$benchmark_run/wheels" "licanius[json]==0.15.0"
python3.11 benchmarks/run_phase_15_readers.py "$base" "$new" "$benchmark_run/readers.json"
```

The runner prints the baseline and new median times in milliseconds and the percentage change in time. It saves every warmup and sample. Compare wheel hashes with the [archived run](../docs/benchmark-results/phase-0.15-python-readers-macos-arm64.json.gz) when identifying artifacts. Local rebuilds can have different hashes.

Both readers check the same 100,000 and 500,000 rows. Numeric rows contain an integer ID, an age and a floating-point salary. Every thousandth row in the sparse case and every row in the dense case has an age below 18 and a negative salary. The text cases use two fields of 1–32 code points with repeated ASCII, distinct ASCII or repeated multilingual values. The list case ends each compact JSON array with a multi-digit integer. All text and list inputs are valid.

Three pairs of fresh processes run serially with the middle pair reversed. Each process checks counts, ordered paths and codes, truncation, source integrity, exact workspace fit and rejection one byte below the budget. The timed calls use a cap of 100 without summaries. Only compare timings within the same reader and workload.

## Phase 0.14 contracts and columns

Run from the repository root with 0.14.0 installed in a virtual environment. The first three routes use the base package. The Arrow route uses the Arrow extra and the tested PyArrow pin. Each process checks the exact count and capped findings before reporting timings. Run each command three times to collect separate process samples.

```bash
python -m pip install --only-binary=:all: "licanius==0.14.0"
python -I benchmarks/run_phase_14.py records sparse
python -I benchmarks/run_phase_14.py columns sparse
python -I benchmarks/run_phase_14.py transpose sparse

python -m pip install --only-binary=:all: "licanius[arrow]==0.14.0" "pyarrow==23.0.1"
python -I benchmarks/run_phase_14.py arrow sparse
```

`records` and `columns` prepare their respective inputs before timing. `transpose` starts with columns and builds row dictionaries inside each timed call. The JSON result records separate export, load and load-through-first-report times, warm scan samples, source size and managed workspace. Choose `--rows 100000` or `--rows 5000000` to measure the reservation at a different row count. For a locally built candidate, follow the contributor wheel build and installation steps. [Contributor setup](../CONTRIBUTING.md#local-setup-and-checks) · [0.14 workload results](../docs/BENCHMARKS.md#0140-contract-and-columns-benchmarks)

For the 500-field normalization workload, run `python -I benchmarks/run_phase_14_column_output.py columns`. Use `records` for the matched records input, `--coerce` to convert integer text, or `--operation validate` to measure validation alone. The runner sets a row ceiling and an output budget sized for the fixture. Use `--width 1 --rows 5000000` for the five-million-row normalization control.

To run the complete C6 matrix, install the candidate wheels with PyArrow 23.0.1 in one environment and the published 0.13.0 wheels in another. Run the collector on the same host with `psutil` installed. It runs each workload in three fresh processes with two warmups and five timed calls per process. The five-million-row records normalization control needs enough RAM to hold the input and detached output at once.

```bash
python benchmarks/run_phase_14_c6.py \
  --candidate-python "$candidate_env/bin/python" \
  --candidate-wheels "$candidate_wheelhouse" --candidate-revision "$candidate_commit" \
  --baseline-python "$baseline_env/bin/python" --baseline-wheels "$baseline_wheelhouse" \
  --cpu "$benchmark_cpu" --conditions "$benchmark_conditions" \
  --out "$benchmark_run/phase-014-c6-complete.json"
```

The collector verifies the installed facade, API and native adapter files against the supplied wheels before measuring either build. It compares the total columns peak directly with records in each matched pair, including 500-field workloads at caps 0 and 100. Run `python -I benchmarks/run_phase_14_workspace.py` for the separate flat, nested and predicate budget checks at caps 0, 1, 10 and 100. The collector also runs the embedded JSON probe with 12-byte and 10,000-byte payloads and checks exact-fit and one-byte-short workspace budgets. The archive includes wheel and harness hashes, raw timings, import measurements, managed bytes, accounted output bytes and sampled RSS. [C6 release evidence](../docs/releases/0.14.0.md#columns-workspace-and-the-original-c6-limit)

Run the contract compiler controls with the candidate interpreter. These controls measure cold class compilation, runtime compilation, export, load and preparation at three schema widths. The late failure control measures normalization with an invalid final row after the default row ceiling would have been reached.

```bash
"$candidate_env/bin/python" benchmarks/run_phase_14_contracts.py all \
  --wheel-dir "$candidate_wheelhouse" --revision "$candidate_commit" \
  --out "$benchmark_run/phase-014-contract-performance.json"
```

The numbered workloads below retain their fixture names. Use the corresponding release revision for historical runners and charts.

## Phase 0.14 Python-list competitor benchmarks

The [Python-list study](../docs/benchmark-results/phase-0.14-columns-peers.md) starts every route with the same Python lists. Each measured call includes any DataFrame, array, Arrow table, or row dictionary construction needed by that route. Use CPython 3.11 on macOS ARM64. Run from the repository root with `benchmark_run` set as above. Build the six wheels from the recorded runtime revision in a clean worktree. Keep the generated `*.whl.provenance.json` files beside the wheels. The collector reads the source revision from the Columns provenance file.

```bash
candidate_source="$benchmark_run/columns-source"
candidate_wheelhouse="$benchmark_run/columns-wheels"
git worktree add --detach "$candidate_source" 971ab3440a63debcc662d4f26e5a40422c06609a
python3.11 -m venv "$benchmark_run/wheel-build"
build_python="$benchmark_run/wheel-build/bin/python"
"$build_python" -m pip install -r "$candidate_source/requirements-build.txt"
(cd "$candidate_source" && MACOSX_DEPLOYMENT_TARGET=11.0 "$build_python" scripts/build_adapter_wheels.py \
  --record-provenance --out "$candidate_wheelhouse")

peer_runner=docs/benchmark-results/phase-0.14-columns-peers
peer_envs="$benchmark_run/environments"

for peer in core gx pointblank soda; do
  python3.11 -m venv "$peer_envs/$peer"
  peer_python="$peer_envs/$peer/bin/python"
  "$peer_python" -m pip install -r "$peer_runner/requirements-$peer.txt"
  "$peer_python" -m pip install --no-deps "$candidate_wheelhouse"/*.whl
  "$peer_python" -m pip check
done

peer_python="$peer_envs/core/bin/python"
peer_site=$("$peer_python" -I -c 'import sysconfig; print(sysconfig.get_path("purelib"))')
cp "$peer_runner/details.py" "$peer_site/details.py"

"$peer_python" -I "$peer_runner/bench.py" collect \
  --env-root "$peer_envs" --wheels "$candidate_wheelhouse" \
  --out "$benchmark_run/peer-counts.json" --log-root "$benchmark_run/count-logs"
"$peer_python" -I "$peer_runner/bench.py" collect --report \
  --env-root "$peer_envs" --wheels "$candidate_wheelhouse" \
  --out "$benchmark_run/peer-details.json" --log-root "$benchmark_run/detail-logs"
```

For the documented comparison, keep runs with `boundary == "lists"` and `defaults == false`. Convert each process's median from nanoseconds to milliseconds, then take the median of the three process medians for the same workload and engine. The median range is the minimum and maximum of those same three medians. The archived JSON retains the raw call timings and probe results.

## Adapter competitor charts

`run_adapter_competitors.py` compares each adapter with its closest Python peers on one shared five-field workload. The records adapter runs against Pydantic, msgspec and fastjsonschema on 100,000 dictionaries. The JSON adapter runs against the same three on one 100,000-record document, with orjson decoding for fastjsonschema. The Arrow adapter runs against PyArrow compute, Polars expressions, DuckDB SQL and Pandera's Polars backend on a 1,000,000-row table. Each engine counts every failed cell in a valid scenario and in a scenario where 1% of rows break one field. Every measured count is checked against the generator's count.

Input preparation and validator compilation happen before timing. Each engine runs in its own fresh process with one thread, and the default is three processes with two warm-ups and five measured calls each. The charts in the adapter READMEs use the [published 0.12.2 wheels on Linux x86_64](../docs/benchmark-results/adapter-competitors-linux-x86_64.json). To reproduce those charts with the 0.12.2 API, use the [archived benchmark instructions](https://github.com/eddiethedean/licanius/blob/a07ac240884e11a46efb095ad0583f07618e5b4d/benchmarks/README.md#adapter-competitor-charts). For the current runner, install 0.14.0 with the Arrow and JSON extras.

```bash
python -m pip install --only-binary=:all: "licanius[arrow,json]==0.14.0" "pyarrow==23.0.1" \
  pydantic msgspec fastjsonschema orjson polars duckdb pandera matplotlib
python benchmarks/run_adapter_competitors.py --output "$benchmark_run/adapter-competitors.json"
python benchmarks/plot_adapter_competitors.py "$benchmark_run/adapter-competitors.json" "$benchmark_run/charts"
```

Use `--adapter json`, `--engine msgspec` or `--rows 10000` for a smaller run.

## JavaScript and TypeScript comparison

`run_cross_language.py` uses a release-profile Licanius wheel, Node.js 22 or newer, and the benchmark-only npm lockfile. Use the historical checkout below to build the single-wheel Python distribution and the matching benchmark harness. Run these commands from the current repository root with `benchmark_run` set as above and a CPython 3.11 virtual environment activated.

```bash
cross_source="$benchmark_run/cross-language-source"
git worktree add --detach "$cross_source" 75b2c0db877ba3850a1c0cb4f828eba1e2591637
(
  cd "$cross_source"
  python -m pip install -r requirements-dev.txt
  python -m maturin build --release --locked --out "$benchmark_run/dist"
  python -m pip install --no-deps --target "$benchmark_run/site" "$benchmark_run"/dist/licanius-*.whl
  npm --prefix benchmarks/cross_language ci --ignore-scripts
  npm --prefix benchmarks/cross_language run build
  python benchmarks/run_cross_language.py \
    --site "$benchmark_run/site" --wheel "$benchmark_run"/dist/licanius-*.whl \
    --output "$benchmark_run/cross-language.json"
)
```

| Input | Peers | Timed result |
|---|---|---|
| Prepared Python dictionaries / JavaScript objects | Ajv, Typia, Zod | Exact failed-cell count and ordered diagnostic prefix. The JavaScript adapters call one reusable validator per object. Zod also allocates its regular parse output. |
| Prepared UInt32 / Float64 / Bool Arrow data | Apache Arrow JS, Node Polars, DuckDB-Wasm | Exact failed-cell count and ordered diagnostic prefix. Polars and DuckDB use native expressions or SQL for counting, and collect the prefix when failures exist. |
| The same prepared Arrow data | Frictionless TS | Its table inspector reports a capped sample, which is validated against the oracle. The report provides no uncapped count and is marked `sample-only`. Cap-zero cases skip this peer. |
| Prepared Arrow with UInt64 IDs above the JavaScript safe-integer boundary | Apache Arrow JS, Node Polars, DuckDB-Wasm | Exact results across adjacent UInt64 values, using typed buffers or integer SQL literals through setup and validation. |

Every engine reads a byte-identical fixture for a case. Each row has an integer ID, a finite Float64 score constrained to 0–100, and a boolean. Valid, sparse, and dense scenarios exercise lower and upper bounds, two failures in the same row, and ordering across Arrow batches. The Arrow fixtures contain flat non-null data. Physical schema rejection, row shape failures, coercion, and raw parsing have different semantics across these peers and are outside this matrix. The count uses failed cells rather than failed rows. The Frictionless logical schema accepts the shared UInt32 workload and is kept out of the full-width UInt64 cases.

Fixture preparation, decoding, schema setup, and DuckDB import and ordinal construction happen before timing. Licanius includes Arrow producer handoff and public report creation. JavaScript adapters include their count and detail extraction. Typia uses a precompiled TypeScript validator. The default timings use two warm-ups and five measured calls in each of three fresh processes, with seeded order and one Licanius or Polars worker and one DuckDB thread. A separate fresh process records sampled RSS for the first call after setup. RSS includes the runtime and prepared input and may miss short peaks. Only Licanius reports managed workspace. Frictionless can dispatch multiple field checks.

The runner checks the wheel installation against the supplied artifact and every measured result against the fixture oracle. JSON evidence defaults to `benchmarks/results/cross-language.json` and contains the wheel and fixture hashes, resolved Node package versions by engine, the lockfile hash, all timings, checked results, and RSS samples. This is research evidence for synthetic validation, independent of release gates. Use `--case arrow-u64:1000000:sparse:100` or `--engine ajv` to select a smaller comparison. The case format is `LAYOUT:ROWS:DISTRIBUTION:CAP`.

### Phase 0.15 Node records and JSON

Use the same peer lockfile and compile the Typia validator before timing. Install the
verified candidate tarball into the peer project, ideally a temporary copy with a
clean dependency install. Run `benchmarks/node/compare_rows.py` from the candidate
checkout with `--project`, `--bundle` and `--output`. The project must include
`peers.mjs`, the lockfile, and `build/typia.js` from `npm run build`.

The prepared-record cases start with decoded JavaScript objects. Compare the
default and `{ trusted: true }` options as separate engines on the same stable
plain inputs. Use `--records-only` to skip JSON. The raw JSON
cases include decoding and parsing the same byte views in each call. Keep the
two groups separate. The peer pipelines use `JSON.parse`. The fixture uses unique
keys, small integral IDs and explicit fractional scores, and each result is
checked for exact counts and ordered details before it contributes to the
comparison.

For the extended prepared-record suite, include `extended.mjs` and `unicode.ts` in the peer
project and rebuild the Typia validators. Pass `--records-only` with repeated
`--case` arguments such as `--case orders:100000:sparse:100`. Layouts are
`strings`, `bigint`, `nested`, `arrays` and `orders`. Use `valid`, `sparse` and
`dense` at the same cap. The generator writes full-width integers as decimal
strings, then every engine receives prepared BigInts before warmup. Ajv uses
a custom keyword and Typia uses explicit BigInt expressions. The harness
checks endpoints and compares exact totals and ordered paths to the oracle.

By default each case runs in three fresh processes per engine with two
warmups and five measured calls each. To check sensitivity to JIT warmup,
repeat the valid and sparse string and nested object cases with
`--long-warmup` and a separate output file. This uses five processes,
ten warmups and fifteen measured calls each. Add `--warmups 50` to override
the warmup count while keeping the process and measured call counts.
Compare engines within each
protocol and keep the results separate.

For a matched Unicode comparison, pass `--records-only --long-warmup --unicode`
with repeated `--case` arguments. The `strings` layout uses short repeated
names and cities. The `unique` layout uses distinct base-36 strings, and
`mixed` uses multilingual text of varying lengths. The `nested` layout
provides a control. Repeat without `--unicode` to measure the original peer
rules. Use `--case surrogates:100000:sparse:100` only with `--unicode` to
test valid pairs and injected unpaired UTF-16 surrogates.

The Unicode run adds the same predicate to Ajv as a format, Typia as a
tag and Zod as a refinement. Licanius always checks Unicode. Each worker
probes the same compiled rules after the timed calls and before returning
results so the synthetic inputs stay out of warmup. Sampled peak RSS can
include these probes. The comparison checks failed paths and maps them to
the injected rule codes. Keep parsing outside the timer and report the
two configurations separately.

To reproduce the dense counting comparison with 50 warmups, set `project` to the prepared
peer directory and `bundle` to the package bundle built from the current
checkout. Omit `--warmups 50` for the earlier ten-warmup comparisons.
Run both commands from the repository root in Bash.

```bash
args=(--project "$project" --bundle "$bundle" --records-only --long-warmup --warmups 50)
for layout in strings unique mixed nested; do
  args+=(--case "$layout:100000:valid:100" --case "$layout:100000:sparse:100")
done
args+=(--case strings:100000:dense:100)
python3 benchmarks/node/compare_rows.py "${args[@]}" --unicode \
  --case surrogates:100000:sparse:100 --output benchmarks/results/short-unicode.json
python3 benchmarks/node/compare_rows.py "${args[@]}" --output benchmarks/results/short-original.json
```

### Native Node.js prototype

The isolated Node-API addon calls the same `licanius-core` schema, Arrow execution, and workspace planner as the Python binding. Its synchronous JavaScript wrapper accepts trusted, uncompressed Arrow IPC streams or Apache Arrow JS tables. The prototype supports strict UInt32, UInt64, Float64, and Bool columns, value nullability, and inclusive numeric bounds. Schema bounds are supplied as strings so a UInt64 bound can be declared exactly. The limit is 128 MiB of IPC per input, 4,096 record batches, 64 fields, and a cap of 1,024 diagnostics. The schema and managed scratch are distinct from IPC buffers, decoded input, and JavaScript report objects. This is an experimental benchmark interface. [Node-API addon source](https://github.com/eddiethedean/licanius/tree/75b2c0db877ba3850a1c0cb4f828eba1e2591637/benchmarks/cross_language/node_prototype)

| Engine | Input available to the caller before timing | Work in each measured call |
|---|---|---|
| `node-licanius-prepared` | A native handle returned by `prepareIpc` | Schema and batch checks, Rust scan, JavaScript report. Preparing the handle copies and decodes IPC once and holds native-owned Arrow buffers. |
| `node-licanius-ipc` | An existing IPC byte view | Copies IPC into Rust-owned storage, decodes batches, scans, and returns a JavaScript report. |
| `node-licanius-table` | An existing Apache Arrow JS table | Checks the managed budget, encodes Arrow IPC, then runs the same copying, decoding, and validation path as `node-licanius-ipc`. |

The wrapper accepts fixed, unshared JavaScript IPC backing and borrows it only for the synchronous native copy. Callers keep the source stable until the call returns. The native handle keeps owned Arrow arrays, so it remains usable after the source bytes are modified or released. Arrow decoding checks the stream and may allocate alignment copies. The encoded and copied IPC byte counts in the evidence are separate from Arrow decoder allocations, engine-managed workspace, and sampled RSS.

Build the addon in the same historical worktree after the npm and Python setup above. The following uses the macOS library name.

```bash
(
  cd "$cross_source"
  cargo build --manifest-path benchmarks/cross_language/node_prototype/Cargo.toml \
    --target-dir target/node-prototype --release --locked
  addon="$PWD/target/node-prototype/release/licanius_node_prototype.node"
  cp target/node-prototype/release/liblicanius_node_prototype.dylib "$addon"
  node benchmarks/cross_language/node_prototype/smoke.mjs "$addon"
  python benchmarks/run_cross_language.py \
    --site "$benchmark_run/site" --wheel "$benchmark_run"/dist/licanius-*.whl \
    --node-prototype "$addon" \
    --case arrow:100000:valid:100 --case arrow:1000000:sparse:100 \
    --case arrow:1000000:dense:0 --case arrow:1000000:dense:100 \
    --case arrow:5000000:valid:100 --case arrow-u64:1000000:sparse:100 \
    --output "$benchmark_run/node-prototype.json"
)
```

`--node-prototype` adds the three native Node modes to the Arrow cases and records the binary and source hashes. The Python wheel, Rust addon, Node peers, and report adapters use the same fixture and independent count/prefix oracle. The separate first-call RSS measurements include input already present at the start of the measured call.

## Phase 0.1 comparison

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

## 0.3 Arrow peer worker study

Run on Apple Silicon with CPython 3.12 in a fresh virtual environment. The harness checks the installed package against the published macOS ARM64 wheel and reads the fixture and oracle from the 0.3.0 release commit in the repository.

```bash
wheel_dir="$benchmark_run/published-03"
python -m pip download --dest "$wheel_dir" --no-deps --only-binary=:all: licanius==0.3.0
wheel="$wheel_dir/licanius-0.3.0-cp311-abi3-macosx_11_0_arm64.whl"
python -m pip install "$wheel" numpy==2.4.3 pyarrow==23.0.1 polars==1.39.3 \
  'pandera[polars]==0.36.0' proofframe==0.7.2 psutil==7.2.2
python benchmarks/phase03_arrow_peers.py --wheel "$wheel" --cpu 'Apple M4 Pro' \
  --output "$benchmark_run/licanius-arrow-peer-workers.json"
```

See the [comparison](../docs/BENCHMARKS.md#arrow-peer-benchmarks) and [retained timings](../docs/releases/0.3.0-arrow-peer-workers.json). The first figure in each bar pair is the one-worker observation. The chart uses the whole-table Pandera path for one worker and the sliced path for four workers.

## 0.3 Pydantic bulk Python records

Use the published macOS ARM64 wheel and CPython 3.12 environment described above. Install the Pydantic pin from the release matrix and the helper dependencies used to load the original strict `BaseModel` adapter.

```bash
python -m pip install "$wheel" pydantic==2.13.4 msgspec==0.21.1 psutil==7.2.2
python benchmarks/phase03_pydantic_bulk.py --wheel "$wheel" --cpu 'Apple M4 Pro' \
  --output "$benchmark_run/licanius-pydantic-bulk.json"
```

The runner uses 36 fresh processes with a matched 500K-record fixture, including the first error at index 99 or at the last index. It verifies the exact counts or fail-fast index on invalid input and the output representation on valid input. See the [benchmark results](../docs/BENCHMARKS.md#bulk-python-records-with-pydantic) and [original timing samples](../docs/releases/0.3.0-pydantic-bulk-macos-arm64.json).

## Phase 0.4 encoded Arrow and report quotas

The runner uses a release-profile 0.4 build from the checkout, a 0.3.0 comparison wheel from PyPI, and an optional 0.4 build with the dictionary outcome cache disabled. It checks the published wheel against the [0.3.0 release manifest](../docs/releases/0.3.0-release-manifest.json) and requires a distinct candidate wheel. Use separate, clean installation targets for the wheels. The `--candidate-*` options select the build under measurement. Install `requirements-benchmark.txt` and use the same Python and Arrow dependencies for each artifact. The full protocol runs three fresh processes per case, with two warmups and five measured public calls. The 10K-row latency controls group 64 calls per timed sample. The runner checks every call result after timing. Use `--groups` to select `ree`, `dictionary`, `report`, `memory`, or `regression`.

```bash
maturin build --release --locked --out "$benchmark_run/candidate"
maturin build --release --locked --features pyo3/abi3-py311,dictionary-uncached --out "$benchmark_run/uncached"
python -m pip download --no-deps --only-binary=:all: --dest "$benchmark_run/published" licanius==0.3.0
for artifact in candidate published uncached; do
  python -m pip install --no-deps --target "$benchmark_run/$artifact-site" "$benchmark_run/$artifact/"*.whl
done
python benchmarks/run_phase_04.py \
  --candidate-site "$benchmark_run/candidate-site" --candidate-wheel "$benchmark_run/candidate/"*.whl \
  --published-site "$benchmark_run/published-site" --published-wheel "$benchmark_run/published/"*.whl \
  --uncached-site "$benchmark_run/uncached-site" --uncached-wheel "$benchmark_run/uncached/"*.whl \
  --output "$benchmark_run/phase-0.4.json"
```

The matrix compares prepared encoded and flat Arrow layouts with matching rules and exact reports. Publication-baseline comparisons use flat input or prepared Python records. The export-only control times C Stream setup, one batch export through `get_next`, and release of the batch and stream through the benchmark harness. The evidence distinguishes managed bytes, producer buffers, shallow retained Python detail containers and externally sampled process RSS. [Benchmark protocol](../docs/phases/0.4.md#6-benchmark-protocol)

Regenerate the README charts from the archived 0.4.0 wheel benchmarks and published 0.3.0 peer studies using Matplotlib from `requirements-benchmark.txt`.

```bash
python benchmarks/plot_phase_04.py
```

### Phase 0.4 vs the Python proof of concept

The [prototype comparison runner](compare_phase04_prototype.py) uses the 0.4 phase fixtures and the archived Python-facing Licanius v0.6 research prototype. Use two `cp311-abi3` wheels on the same host. The [release record](../docs/releases/0.4.0.md#local-python-prototype-comparison) identifies the measured artifacts, and the [historical protocol](#same-abi-comparison) describes how the prototype wheel was built from its frozen source.

```bash
python -m pip install --no-deps --target "$benchmark_run/candidate-site" "$candidate_wheel"
python -m pip install --no-deps --target "$benchmark_run/poc-site" "$poc_wheel"
python benchmarks/compare_phase04_prototype.py \
  --candidate-site "$benchmark_run/candidate-site" --candidate-wheel "$candidate_wheel" \
  --poc-site "$benchmark_run/poc-site" --poc-wheel "$poc_wheel" \
  --output "$benchmark_run/phase-0.4-poc.json"
```

Each workload uses identical prepared inputs, comparison bounds, caps, and worker requests. The runner checks counts, report flags and the ordered detail prefix after every timed call. It checks each engine's diagnostic labels against the fixture oracle. The POC's persistent worker pool and explicit row coercion cache are disabled. The raw record retains managed-workspace reports and process RSS sampled during the repeated calls and verification.

### Prototype performance catch-up

Use `--group catch-up` with `--baseline-site` and `--baseline-wheel` to compare the earlier phase 0.4 wheel, the optimized wheel, and the archived POC in the same randomized rounds. The matrix covers count-only and capped dictionary scans, both cache boundaries and collision controls, dense and late-failure reports, and flat Arrow, run-end and Python-record controls. `--group report-catch-up` limits the run to reports and accepts a field-name-only ablation through `--names-site` and `--names-wheel` and a build with the dense fill plus name reuse through `--dense-site` and `--dense-wheel`.

```bash
python benchmarks/compare_phase04_prototype.py \
  --group catch-up \
  --baseline-site "$benchmark_run/baseline-site" --baseline-wheel "$baseline_wheel" \
  --candidate-site "$benchmark_run/candidate-site" --candidate-wheel "$candidate_wheel" \
  --poc-site "$benchmark_run/poc-site" --poc-wheel "$poc_wheel" \
  --output "$benchmark_run/phase-0.4-poc-catch-up.json"
```

The [catch-up results](../docs/releases/0.4.0.md#prototype-performance-catch-up) include wheel hashes and all timed samples. Compare managed capacities directly only within the accounting scope described for each build.

## Phase 0.5 variable-width scalars

Install the candidate and the published 0.4.0 wheel in separate environments. Use the benchmark dependencies in the candidate environment and retain both wheel files to verify the installations byte for byte. The runner checks the baseline against the 0.4.0 release manifest.

```bash
python benchmarks/run_phase_05.py \
  --candidate-site /path/to/candidate/site-packages --candidate-wheel /path/to/candidate.whl \
  --candidate-commit "$candidate_build_commit" \
  --published-site /path/to/published/site-packages --published-wheel /path/to/published.whl \
  --output phase-0.5-evidence.json
```

Use `--groups regression text rules compile` to select workloads. The defaults use three fresh process pairs for inherited comparisons, two warmups, five timed samples, and separate first-call RSS processes for the selected text, record and compile cases. Each call is checked outside timing. Every first-call worker pauses so the parent can finish sampling before verification begins. The one-million-row mixed Unicode workload includes matching single-batch cases with one and four requested workers. Check the recorded effective workers to confirm parallel execution on the benchmark host. The PyArrow comparator builds vector masks, exact counts and an ordered prefix using the same length and literal predicates. [0.5 benchmark protocol](../docs/phases/0.5.md#7-benchmark-protocol)

Set `candidate_build_commit` to the full Git commit ID used to build the candidate wheel. The runner records that supplied revision alongside its verified wheel hash. It resolves its own commit and lockfile from the checkout containing the script.

The `text` group also runs unconstrained UTF-8 columns with one and four requested workers. At 8,192 rows it compares 16-byte and 4 KiB values. At 800,000 rows it compares empty and four-byte values. These cases report payload and offset bytes, effective workers, and exact validation results at cap zero.

Run the native allocation probe independently of the wheel and RSS benchmarks.

```sh
cargo run --release --locked -p licanius-core --example phase_05_allocations
```

The probe prints JSON Lines with peak live Rust allocation bytes above the pre-call baseline, bytes still live with the compiled schema, and the difference between those measurements. The peak includes native declaration construction and the regex compiler. Peak minus retained is a lower bound on the maximum temporary live bytes, since some retained allocations may occur after the peak. The probe also checks that serial regex count and sample fill make zero allocator requests after workspace reservation. [Recorded measurements](../docs/releases/phase-0.5-candidate.md#native-allocation-follow-up)

Regenerate the [0.5 variable-width chart](../docs/BENCHMARKS.md#text-and-binary-workloads) from the retained data with `python benchmarks/plot_phase_05.py`. The chart uses Matplotlib.

Compare two installed 0.5 wheels on Python text validation with the same fixtures, report checks and workspace estimates.

```bash
python benchmarks/run_python_text.py \
  --build base BASE_COMMIT /path/to/base.whl /path/to/base/site-packages \
  --build scalar SCALAR_COMMIT /path/to/scalar.whl /path/to/scalar/site-packages \
  --output python-text.json
```

Supply a third `--build` to test all six run orders. Use `--case` to rerun selected workloads and `--seed` to change the order. The output records each process median, its timed samples and the workspace measurements. Use `run_phase_05.py --groups regression` for comparisons against the published 0.4.0 wheel.

## 0.5 text and binary peer study

In a fresh CPython 3.11 environment on macOS ARM64, download the published wheel and run the peer study.

```bash
python -m pip download --only-binary=:all: --no-deps licanius==0.5.0 -d ./wheels
python -m pip install ./wheels/licanius-0.5.0-cp311-abi3-macosx_11_0_arm64.whl \
  pyarrow==23.0.1 polars==1.39.3 numpy==2.4.3 pandas==3.1.2 \
  'pandera[polars]==0.36.0' proofframe==0.7.2 'pydantic[email]==2.13.4' msgspec==0.21.1
python benchmarks/phase05_peers.py \
  --wheel ./wheels/licanius-0.5.0-cp311-abi3-macosx_11_0_arm64.whl \
  --output phase-0.5-peers.json
```

The output records installed dependency versions, worker settings, all timed samples, verified results, and the format acceptance matrix. Use `--workloads mixed text python` to select the workloads. [Results and output contracts](../docs/releases/0.5.0-text-peers.md)

### Repeat with published 0.5.1

Keep the peer environment and the verified 0.5.0 wheel from the commands above. Install 0.5.1 in a separate directory. The runner verifies both installed packages and alternates the two Licanius versions for each workload while running each peer in the same study.

```bash
python -m pip download --only-binary=:all: --no-deps licanius==0.5.1 -d ./wheels
python -m pip install --no-deps --target ./peer-site-051 \
  ./wheels/licanius-0.5.1-cp311-abi3-macosx_11_0_arm64.whl
baseline_site=$(python -c 'import site; print(site.getsitepackages()[0])')
python benchmarks/phase05_peers.py \
  --wheel ./wheels/licanius-0.5.1-cp311-abi3-macosx_11_0_arm64.whl \
  --manifest docs/releases/0.5.1-pypi-manifest.json --site ./peer-site-051 \
  --baseline ./wheels/licanius-0.5.0-cp311-abi3-macosx_11_0_arm64.whl "$baseline_site" \
  --output phase-0.5.1-peers.json
```

Use the patch runner below with the same 0.5.1 wheel for the eight expanded Pydantic cases. Pass a `--case` for each combination of `repeated`, `distinct`, `multibyte`, and `wide` with `:valid` and `:sparse`. [Published-wheel peer results](../docs/releases/0.5.1-text-peers.md)

## 0.5.1 patch performance gates

Use CPython 3.11 with `numpy==2.4.3`, `pyarrow==23.0.1`, `psutil==7.2.2`, and `pydantic==2.13.4`. Download the published 0.5.0 wheel and retain the 0.5.1 release-profile candidate wheel. Install each into a separate directory with `python -m pip install --no-deps --target /path/to/site /path/to/wheel`.

```bash
python benchmarks/python_record_candidates.py --profile release \
  --build published /path/to/published.whl /path/to/published-site \
  --build candidate /path/to/0.5.1-candidate.whl /path/to/candidate-site \
  --candidate-commit "$candidate_build_commit" \
  --output 0.5.1-macos-arm64.json.gz
```

Set `candidate_build_commit` to the exact source commit used to build the candidate wheel. The release profile checks all eight peer fixtures, the Python and Arrow controls and the first-call RSS cases. A missed mandatory speed target or a workspace difference gives the runner a failing exit status after it saves the evidence. A regression above the investigation threshold appears in the evidence and the GitHub Actions job summary for review. Use `--profile linux` for the Linux subset or dispatch the regular CI workflow with `python_record_benchmarks=true` to run it on the tested manylinux x86-64 wheel. Use repeatable `--case CASE` flags to rerun a subset of a profile. The default historical profile keeps the original four peer cases and six controls. [Patch gate definitions](../docs/phases/0.5.md#4-pass-the-expanded-performance-gates)

Use `run_phase_05.py --baseline-version 0.5.0 --groups regression` to rerun the inherited Phase 0.5 checks with the published 0.5.0 wheel. The command without `--baseline-version` still verifies the original 0.4.0 baseline.

Run `cargo run --release --locked -p licanius-core --example phase_05_allocations -- --patch` for native compile and scan allocations. Run it separately from the installed-wheel timings. Use Matplotlib and `python benchmarks/plot_python_record_gates.py 0.5.1-macos-arm64.json.gz record-gates.png` to regenerate the peer chart.

## Phase 0.6 native flat JSON

The Phase 0.6 runner builds a deterministic flat order fixture, compares the installed native JSON path with Python JSON decoding plus installed row validation, checks an independent ordered-diagnostic oracle, and checks results after every timed call. A separate fresh worker samples RSS externally around one call, before verification and object sizing. It records wheel and fixture hashes, throughput, managed bytes, decoded Python object estimates and output object estimates. See the [Phase 0.6 protocol](../docs/phases/0.6.md#4-primary-benchmark-and-controls).

~~~bash
maturin build --release --locked --interpreter python --out "$benchmark_run/dist"
python -m pip install --no-deps --target "$benchmark_run/site" "$benchmark_run"/dist/licanius-*.whl
python benchmarks/run_phase_06.py \
  --site "$benchmark_run/site" \
  --wheel "$benchmark_run"/dist/licanius-*.whl \
  --output "$benchmark_run/phase-0.6-primary.json"
~~~

The default case is the 1M-row strict report-only primary fixture. Use --rows 100000 or --rows 500000 for size controls, --text-heavy for escaped UTF-8 values, --quantity-text-every for explicit coercion inputs, and --mode output for normalized rows. Gate 6B uses the designated Linux release-evidence job.

For the full 0.6 release suite, use the CI manylinux x86-64 wheel and a separately installed published 0.5.1 wheel. Verify the published wheel's hash against the [0.5.1 manifest](../docs/releases/0.5.1-pypi-manifest.json). Use CPython 3.11 with psutil 7.2.2, Pydantic 2.13.4 and msgspec 0.20.0.

~~~bash
python benchmarks/run_phase_06_controls.py \
  --site candidate-site --wheel candidate/*.whl \
  --baseline-site published-site --baseline-wheel published/*.whl \
  --output evidence
~~~

The JSON paths start with the same bytes. The inherited Python paths start with prepared dictionaries. Typed peers have different output and diagnostic behavior and are recorded separately. The runner checks the paired 1.25 primary ratio, constant managed bytes at 100K, 1M and 5M rows, and the 15% threshold for inherited row calls. It keeps the raw evidence if any check requires review.

### 0.6 competitor benchmarks

Use the verified macOS ARM64 0.6.0 candidate wheel and the project benchmark environment. Pin the extra peers and install the candidate separately from the benchmark dependencies.

~~~bash
python -m pip install pydantic==2.13.4 msgspec==0.20.0 orjson==3.11.8 \
  polars==1.39.3 pyarrow==23.0.1 'pandera[polars]==0.36.0' proofframe==0.7.2 \
  psutil==7.2.2 numpy==2.4.3 matplotlib==3.11.2
python -m pip install --no-deps --target candidate-site dist/licanius-0.6.0-*.whl
python benchmarks/run_phase_06_peers.py --site candidate-site --wheel dist/licanius-0.6.0-*.whl \
  --revision 144b23e11ac231a714640a51e2dfdd11315b4364 --cpu 'Apple M4 Pro' \
  --output phase-0.6-competitors.json
python benchmarks/plot_phase_06_peers.py phase-0.6-competitors.json phase-0.6-competitors.png
~~~

Use repeatable `--case` or `--engine` flags for focused runs. The raw records preserve the output contract and compatibility probes separately from timings, including msgspec fail-fast cases and the columnar routes. [Competitor results and raw evidence](../docs/benchmark-results/phase-0.6-competitors.md)

### Paired flat JSON optimization measurements

Pass `--baseline-site`, `--baseline-wheel` and `--baseline-revision` to interleave runs of the original native validator with the candidate and peer routes. Use `--case patch-primary` for 1M rows with 1,000 quantity failures and `--case output-sparse-text` for retained normalization. The optional patch cases cover reversed, alternating, randomized and escaped keys, a wide schema, and unique output strings. Use `--case patch-empty` and `--case patch-one` to measure small-call costs.

Run `python benchmarks/check_phase_06_json_parity.py` with each wheel in a separate installation directory on `PYTHONPATH`. Compare the output digests for the same document count and seed. The generated parity cases complement the independent assertions in the installed test suite.

Use `run_phase_06_controls.py --inherited-only` with the same two wheels and sites to reproduce the nine Python row controls.

[Phase 0.6 optimization benchmarks and criteria](../docs/benchmark-results/phase-0.6-json-optimization.md)

## Phase 0.7 nested competitor benchmarks

Run from the Phase 0.7 candidate checkout with CPython 3.11. Install the candidate and its Phase 0.7 predecessor in separate environments. Install the published 0.6.0 wheel in a third environment for inherited flat controls. The runner verifies each installed package against its wheel, checks the published wheel against the repository manifest, and launches workers from temporary verified copies. It records wheel and native-module hashes, source revisions, build flags, and fixture hashes.

```bash
python3.11 -m venv "$benchmark_run/candidate"
python3.11 -m venv "$benchmark_run/previous"
python3.11 -m venv "$benchmark_run/published"
candidate_python="$benchmark_run/candidate/bin/python"
previous_python="$benchmark_run/previous/bin/python"
published_python="$benchmark_run/published/bin/python"
previous_revision="<full commit for the prior Phase 0.7 build>"
"$candidate_python" -m pip install maturin==1.14.1 psutil==7.2.2 \
  pydantic==2.13.4 pydantic-core==2.46.4 typing-extensions==4.15.0 \
  msgspec==0.20.0 pyarrow==23.0.1 polars==1.39.3 numpy==2.4.3
"$previous_python" -m pip install maturin==1.14.1 psutil==7.2.2 \
  pydantic==2.13.4 pydantic-core==2.46.4 typing-extensions==4.15.0 \
  msgspec==0.20.0 pyarrow==23.0.1 polars==1.39.3 numpy==2.4.3
"$published_python" -m pip install psutil==7.2.2 pyarrow==23.0.1 numpy==2.4.3
"$candidate_python" -m maturin build --release --locked --interpreter "$candidate_python" \
  --out "$benchmark_run/candidate-wheel"
git worktree add "$benchmark_run/previous-source" "$previous_revision"
(
  cd "$benchmark_run/previous-source"
  "$previous_python" -m maturin build --release --locked --interpreter "$previous_python" \
    --out "$benchmark_run/previous-wheel"
)
"$candidate_python" -m pip download --only-binary=:all: --no-deps licanius==0.6.0 \
  --dest "$benchmark_run/published-wheel"
"$candidate_python" -m pip install --no-deps "$benchmark_run"/candidate-wheel/licanius-*.whl
"$previous_python" -m pip install --no-deps "$benchmark_run"/previous-wheel/licanius-*.whl
"$published_python" -m pip install --no-deps "$benchmark_run"/published-wheel/licanius-*.whl
"$candidate_python" benchmarks/run_phase_07.py --suite all \
  --wheel "$benchmark_run"/candidate-wheel/licanius-*.whl \
  --previous-python "$previous_python" \
  --previous-wheel "$benchmark_run"/previous-wheel/licanius-*.whl \
  --previous-revision "$previous_revision" \
  --baseline-python "$published_python" \
  --baseline-wheel "$benchmark_run"/published-wheel/licanius-*.whl \
  --output "$benchmark_run/phase-0.7-local.json"
```

Use `--suite primary` for strict JSON, `--suite peers` for nested peers and retained outputs, `--suite controls` for compact workspace and flat regression cases, or `--suite flat` for the flat comparison alone. Repeat `--case WORKLOAD:ROWS:VARIANT[:WIDTH[:DEPTH[:MAX_ERRORS]]]` and `--engine ENGINE` for focused paired runs, such as `--case arrow_predicate:500000:sparse --engine native_arrow`. The `json_siblings` cases hold total child objects at 100,000 while changing each list width among 10, 100 and 1,000. For a smoke run, add `--max-rows 10000 --rounds 1 --reps 1`. The full run stages a temporary 500K-order JSON document and can use several GiB of process memory when Python peers decode or materialize it. Run the full matrix on an idle machine with enough memory for the largest case. The [local study](../docs/benchmark-results/phase-0.7-competitors.md) describes exactly what each peer returned.

Use `--suite json` for the parser experiments, including ordered, reversed and escaped keys, coercion checks, wide declared and ignored objects, and lists with length and item failures. For a paired JSON report, add `--case json_scan:100000:sparse --engine native_json`. For the Section 5 comparison, use `--suite primary --case json_scan:500000:sparse --previous-engine native_json`. That runs Python decode plus row validation in the candidate environment and pairs the two native wheels on identical bytes. Pass `--round-offset 1` on a repeat to start with a different build or engine. [Nested JSON implementation and evidence](../docs/phases/0.7.md#9-nested-json-implementation-plan)

### Comparing results with msgspec

Use the candidate environment above. The focused suite measures Boolean acceptance, retained dictionaries, and exact reports separately. The acceptance cases include a fully valid fixture and single failures at either end. The report cases use well-formed JSON with unique keys and verify both the total and the capped prefix. The raw results describe the work done by each timed call.

```bash
for offset in 0 1; do
  "$candidate_python" benchmarks/run_phase_07.py --suite msgspec --rounds 3 --reps 5 \
    --round-offset "$offset" --wheel "$benchmark_run"/candidate-wheel/licanius-*.whl \
    --output "$benchmark_run/phase-0.7-msgspec-$offset.json"
done
"$candidate_python" benchmarks/audit_phase_07_peers.py "$benchmark_run/phase-0.7-msgspec-audit.json"
```

[Matched-result benchmarks and semantic limits](../docs/benchmark-results/phase-0.7-optimization.md#matched-result-msgspec-benchmarks)

### Work by requested output

For a same-wheel comparison of the JSON string cache sizes, pass
`--large-string-cache` to the runner and use the same installation and wheel
for the predecessor arguments. The flag enables the Python opt-in for the
candidate's native `json_output` cases. The predecessor uses the default cache.
The runner rejects the flag when the filters select no eligible cases. Each
route's evidence records whether its calls used the larger cache.

Use `--suite output-work` to pair installed wheels across report caps, Boolean decisions, retained output, and inherited controls. The JSON output runs include repeated text and floats, unique product names, unique prices, and late rejection. The `unique_all_text` and `unique_after_warmup` cases exercise colliding string fingerprints, from the start of input or after 100 repeated orders. The `unique_mixed_lengths` case uses unique ASCII and multibyte product names from 7 to 120 UTF-8 bytes. It straddles the original 64-byte lookahead, and all its unescaped names fit the 128-byte window. Use `--case json_scan:10000:all_invalid:10:1:0` to select only cap zero. Omitting the cap selects every matching cap. The runner checks exact totals and retained paths for each cap and that late rejection returns no partial rows.

```bash
for offset in 0 1; do
  "$candidate_python" benchmarks/run_phase_07.py --suite output-work --rounds 3 --reps 5 \
    --round-offset "$offset" --wheel "$benchmark_run"/candidate-wheel/licanius-*.whl \
    --previous-python "$previous_python" \
    --previous-wheel "$benchmark_run"/previous-wheel/licanius-*.whl \
    --previous-revision "$previous_revision" \
    --previous-engine native_json --previous-engine native_rows --previous-engine native_arrow \
    --output "$benchmark_run/phase-0.7-output-work-$offset.json"
done
```

Run `--suite controls --case compact:100000:valid:1 --case compact:1000000:valid:1 --case compact:5000000:valid:1 --rounds 1 --reps 1` with the same wheels to verify capacity across fixed shapes. [Results and raw evidence](../docs/benchmark-results/phase-0.7-optimization.md#work-by-requested-output)

## Phase 0.8 temporal and decimal benchmarks

Install a release-profile wheel and the pinned dependencies in `requirements-benchmark.txt`. Run on a low-load host. The runner verifies the installed package against the supplied wheel and runs every worker from a verified temporary copy. It reads the reported Licanius version from that wheel's metadata. It checks each returned count and retained coordinate against an independent integer or inherited fixture oracle.

~~~bash
python benchmarks/run_phase_08.py --wheel /path/to/licanius-wheel.whl \
  --revision "$(git rev-parse HEAD)" --output phase-0.8.json
~~~

Use `--case` to repeat one workload or select the four inherited controls on published 0.7.0. The default runs three fresh processes and five timed calls per case. Preparation and the oracle run outside the timer. First-call RSS is sampled at 1 ms and reported separately from the native reservation. The comparison using PyArrow compute reports a timestamp-only count and uses a different workload from the complete ledger.

To check exporter buffer addresses and measure retained schema and report sizes, run a separate ledger profile. The profiler requires `--wheel`, runs from the verified copy, and prints JSON with the wheel filename and SHA-256. Use `--output` to save the same JSON to a file.

~~~bash
python benchmarks/run_phase_08.py --profile-ledger 1000000 --wheel /path/to/licanius-wheel.whl \
  --revision "$(git rev-parse HEAD)" --output phase-0.8-profile.json
~~~

Run `python benchmarks/probe_phase_08_producers.py` in the candidate environment with pandas 3.0.0 and Polars 1.39.3 to reproduce the exported type and buffer-address observations. See the [candidate release record](../docs/releases/0.8.0.md#installed-wheel-measurements).

### Verify 0.8 performance

Install the candidate, the original 0.8 build, and the published 0.7.0 wheel in three separate target directories. Use a shared interpreter and the release benchmark dependencies. The replay checks the published wheel against the 0.7.0 manifest, regenerates the release fixtures, and checks the full reports and normalized output with the original benchmark worker. Both runners check installed package files against their wheels and run from temporary verified copies with fresh bytecode cache paths.

~~~bash
PYTHONPATH="$candidate_site" python benchmarks/replay_phase_07.py \
  --reference "$published_wheel" "$published_site" \
  --candidate "$candidate_wheel" "$candidate_site" \
  --revision "$(git rev-parse HEAD)" --output "$benchmark_run/phase-0.7-replay.json"
~~~

Use `--baseline "$original_wheel" "$original_site"` and repeat `--case ID` for a focused comparison with the original 0.8 build. Increase `--rounds` and `--reps` for short calls. The results include rosters of fresh processes, paired timing changes, managed reservations, and sampled RSS.

For the 1M-row ledger, install the pinned DataFusion 55.0.0 wheel in a separate target directory. Use PyArrow 23.0.1 and the shared benchmark dependencies.

~~~bash
PYTHONPATH="$candidate_site:$datafusion_site" TOKIO_WORKER_THREADS=1 \
  python benchmarks/compare_phase_08_datafusion.py \
  --licanius-wheel "$candidate_wheel" --datafusion-wheel "$datafusion_wheel" \
  --cpu-model "Apple M4 Pro" --revision "$(git rev-parse HEAD)" \
  --output "$benchmark_run/phase-0.8-datafusion.json"
~~~

Both engines return the same 2,000 errors and the same first 100 ordered diagnostics. The DataFusion full call includes Arrow import, query planning, execution, and Python report construction. The prepared query case moves binding and logical planning outside the timer. The runner samples first-call RSS separately from warm timing and records Licanius's managed reservation. If a worker stalls or memory sampling fails, the runner ends that run and cleans up the worker.

### Compare Phase 0.8 with the archived Python prototype

Use the Phase 0.8 wheel, the original CPython 3.11 prototype from the v0.6 research archive, and a stable-ABI rebuild of that prototype. For the stable-ABI build, copy the archived source to a separate directory and use Rust 1.96.0 and maturin 1.14.1.

~~~bash
maturin build --release --locked --features pyo3/abi3-py311 \
  --interpreter python --out poc-dist
~~~

Install each wheel into its own directory. The runner checks the installed package files against the supplied wheel.

~~~bash
python benchmarks/compare_phase04_prototype.py --group phase08 \
  --candidate-site "$candidate_site" --candidate-wheel "$candidate_wheel" \
  --poc-site "$poc_site" --poc-wheel "$poc_abi3_wheel" \
  --poc_original-site "$poc_original_site" --poc_original-wheel "$poc_original_wheel" \
  --processes 5 --warmups 3 --repetitions 9 \
  --output "$benchmark_run/phase-0.8-poc.json"
~~~

The group uses adjacent fresh processes for the same workload in seeded shuffled order. The fixtures cover shared flat and encoded Arrow, Python dictionaries, and flat JSON report calls. Exact summaries, the prototype’s persistent thread pool, and its explicit coercion cache are disabled. Each engine’s equivalent report codes, exact counts and ordered prefix are checked outside timing. A separate first-call process samples RSS before verification. Use `--case` with an exact scenario such as `rows:500000:valid:100` for a focused repeat. See the [Phase 0.8 prototype comparison and raw record](../docs/releases/0.8.0.md#comparison-with-the-archived-prototype).

## Phase 0.8.1 Python decimal validation

Build each variant with the locked release profile. Install each wheel in a
separate target directory under the same interpreter with the pinned benchmark
dependencies. Download the baseline wheel from the 0.8.0 PyPI release. The
runner checks its hash against the [published manifest](../docs/releases/0.8.0-pypi-manifest.json)
and verifies the installed Python and native files of every wheel before starting
workers.

~~~bash
python benchmarks/run_phase_081.py \
  --published "$published_wheel" "$published_site" \
  --candidate "$candidate_wheel" "$candidate_site" \
  --revision "$candidate_revision" --machine "$machine_description" \
  --build 'Rust 1.96.0, maturin 1.14.1 build --release --locked' \
  --output "$benchmark_run/phase-0.8.1.json"
~~~

The default suite runs the four Python ledgers, 48 single-field decimal
fixtures and the inherited controls. Use repeated `--case` selections to
qualify an individual change, for example `python-decimal256:five:valid` and
`python-ledger:wide:sparse`. Pass `--control WHEEL SITE` to compare the
candidate with a simpler experimental build in the same run. Repeat target cases
in a second session with `--offset 1` to reverse the first pair's order. The
runner records each result against the independent fixture oracle after the
timed public call, including validity, truncation, field names and summary
settings. It also compares workspace estimates, capacity breakdowns, effective
workers and managed bytes with the published wheel. Each report's capacity
categories must sum to its managed bytes. After each warmup and timed call, the
runner checks the workspace and effective worker count against the first call.
The timer stops before these checks. The runner samples RSS from the
parent process during a separate first call before warmup. Use
`--rounds 1 --reps 0` to repeat report and workspace verification without timing
samples.

For the 100K, 1M and 5M workspace checks, repeat
`--case python-ledger:wide:sparse --ledger-rows ROWS --rounds 1 --reps 0`
with a distinct output file for each size. The largest fixture materializes
five million Python dictionaries before validation. Its memory evidence
includes allocator and interpreter overhead in RSS. The estimated and reported
managed workspace, input object size samples, compiled scalar storage and
report size are recorded independently.

Render the ledger comparison from the [archived results](../docs/releases/0.8.1-macos-arm64.json.gz) with `python benchmarks/plot_phase_081.py EVIDENCE OUTPUT`.

## Phase 0.9 Arrow text conversion

Run from an environment containing the installed wheel, pinned PyArrow, NumPy and psutil. The benchmark checks the full capped prefix and compares retained Arrow data to its generator. Run the controls once with the published 0.8.1 wheel and once with the candidate wheel on the same host. [Benchmark gates](../docs/phases/0.9.md#6-primary-benchmark-and-controls)

```sh
python benchmarks/run_phase_09.py --suite qualification --output phase-0.9.json
python benchmarks/run_phase_09.py --suite controls --output phase-0.9-controls.json
```

Use `--wheel-sha256` to record the exact tested wheel and `--suite primary` to repeat the 1M-row report on the frozen baseline. The count-only PyArrow fixture uses a restricted seven-digit grammar. The retained-output peer measures the matching valid cast.

The mixed-column cases use 50% and 12.5% nulls and share a strict column sliced from a larger source allocation. The JSON results distinguish logical input bytes, buffers held by the source, backing storage pinned by a returned view, managed scratch, the complete normalized table charge, and retained converted buffers. The RSS sampler stops before the oracle compares results. The PyArrow default pool counters measure allocations observed in that pool during the call. They exclude native Licanius buffers and producer allocation outside the pool.

## Phase 0.9 Python record normalization

Provide one or more coordinated builds. The harness installs each build in a separate directory and records the SHA-256 of each distribution. The timed application-parser case includes parsing, constructing typed records, and strict validation.

```sh
python benchmarks/run_phase_09_records.py --output records.json \
  "$benchmark_run"/wheels/licanius-*.whl
```

Each build runs in three fresh processes with two checked warmups and five timed calls per case. The workload rotates build and case order and verifies capped findings, normalized values and independent nested containers. The application parser is qualified on the valid fixture. [Results and profile](../docs/releases/0.9.0.md#python-record-normalization)

## Phase 0.13 reader comparison

Use isolated installations of the baseline and candidate with the same CPython and PyArrow versions. The harness selects schema-first calls for the 0.12.2 baseline and reader calls for 0.13.0. Keep the original wheel files in separate directories so the harness can record their hashes.

```sh
python benchmarks/run_phase_12.py --baseline "$baseline_site" --candidate "$candidate_site" \
  --baseline-wheels "$baseline_wheels" --candidate-wheels "$candidate_wheels" \
  --processes 5 --warmups 7 --out "$results"
```

Use `--route records --case normalize_unchanged` or `--case normalize_mixed` with `--rows 4096` and `65536` for the additional controls. The reader output owns its dictionaries even when the input needs no conversion. [Release measurements and raw results](../docs/releases/0.13.0.md#linux-x86_64-benchmarks)

## Phase 0.11 ordered Arrow datasets

Install the wheel under test and the dependencies in `requirements-dev.txt`. Run from the repository root using the [output directory](#benchmarks) created above.

```bash
python benchmarks/run_phase_11.py > "$benchmark_run/ordered-1m.json"
python benchmarks/run_phase_11.py --variant inherited > "$benchmark_run/inherited-1m.json"
python benchmarks/run_phase_11.py --rows 100000 > "$benchmark_run/ordered-100k.json"
python benchmarks/run_phase_11.py --rows 5000000 > "$benchmark_run/ordered-5m.json"
python benchmarks/run_phase_11.py --batch 4095 > "$benchmark_run/inside-batch.json"
python benchmarks/run_phase_11.py --batch 1000000 > "$benchmark_run/single-batch.json"
python benchmarks/run_phase_11.py --variant decimal --cap 0 --workers 4 --batch 4095 > "$benchmark_run/decimal.json"
```

The default reader yields 4,096-row slices and one empty batch after the first. The harness checks for 244 sequence gaps and 15 incorrect group totals on 1M rows, plus the ordered prefix at cap 100. It times the complete validation call on a fresh reader. It records raw samples, throughput, managed bytes and externally sampled RSS after warmup.

Use `--variant valid`, `dense`, `nullable` or `decimal` to vary the data. Use `one` and `many` for the group cardinality extremes. Repeat `plain`, `nested` and `predicate` on the published 0.10.0 wheel for controls without dataset rules. The optional `duckdb` case requires DuckDB 1.5.1 and covers the integer workload's count and ordered prefix. [All measured configurations](../docs/benchmark-results/phase-0.11.0-qualification-macos-arm64.json) · [Benchmark results](../docs/releases/0.11.0.md#benchmark-evidence)

Run `python benchmarks/compile_phase_11.py` in three fresh processes on the installed candidate to measure cold compilation, warm cache hits, and rule binding for direct, inherited, and repeated diamond declarations. Run with `--baseline` in three fresh processes on the verified 0.10.0 wheel to compare the direct declaration. The compilation harness records Python allocations separately with `tracemalloc`.

## Phase 0.10 typed predicates

Run each primary workload in at least three fresh processes against the installed candidate wheel. Use the same host and the installed 0.9.0 baseline wheel for the controls. Set the Python executable to the environment that contains the wheel being measured.

```sh
python benchmarks/phase_10_arrow_predicates.py --rows 1000000
python benchmarks/phase_10_arrow_predicates.py --rows 1000000 --engine control
python benchmarks/phase_10_arrow_predicates.py --rows 1000000 --engine pyarrow-count
python benchmarks/phase_10_arrow_predicates.py --rows 100000 --engine control --route json
```

Use `--rows 100000`, `1000000`, and `5000000` for the managed workspace sweep and `--workload valid` or `dense` for error-density controls. The script records full-call samples, managed reservations, retained compiled predicate metadata and sampled process RSS. The PyArrow count workload is a component measurement and includes flattening inside the timed call. [Acceptance protocol](../docs/phases/0.10.md#6-primary-benchmark-and-regression-controls)


The supplemental runner covers nullable streams, list lengths, small Python and JSON calls, normalization, schema compilation, and a PyArrow comparison for the primary fixture. Run each case in three fresh processes.

```sh
python benchmarks/phase_10_release_controls.py nested nullable-stream
python benchmarks/phase_10_release_controls.py nested variable
python benchmarks/phase_10_release_controls.py rows strict
python benchmarks/phase_10_release_controls.py json late-invalid
python benchmarks/phase_10_release_controls.py arrow-text valid
python benchmarks/phase_10_release_controls.py compile primary
python benchmarks/phase_10_release_controls.py pyarrow primary
```

The [raw qualification record](../docs/releases/0.10.0-release-readiness.json) includes every argument set. It records elapsed time per sample, calls per sample for batched short operations, and separate RSS measurements.
