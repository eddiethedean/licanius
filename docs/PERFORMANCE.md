---
tags:
  - Archive
search:
  boost: 0.25
---

# Performance and benchmark plan

For the measured 0.2.0 comparison charts, see [Benchmark results](BENCHMARKS.md) and the [final hardened local peer matrix](releases/0.2.0-final-peer-matrix.json). This document records measurement policy, historical results and the benchmark plans for upcoming phases; later workload descriptions are targets, not claims of implemented support.

Primary objective: validate large inputs with bounded native workspace. Preserve strict validation as the default and measure explicit coercion/normalization and raw text ingestion as separate workloads. Improve throughput while preserving full counts and bounded deterministic diagnostics. Performance claims apply only to the exact measured workloads, versions and reporting contracts.

## Canonical workloads

| Group | Layout / source | Sizes and scenarios |
|---|---|---|
| Primitive | UInt64 id [1,1e9], UInt8 age [18,120], Float64 salary [0,1e9]; required, finite | 10K,100K,1M,5M,20M valid; sparse, all-invalid, mixed null, NaN/inf; 100M stress |
| Signed | Int64 id, Int16 age, Float64 salary; same rules | 100K,1M,5M valid and 100K/1M invalid; pandas/GX and DuckDB/Soda |
| Wide | UInt64 age instead of UInt8; separate group | FrameLaw compatibility; 100K/1M/5M |
| Python | Existing exact dicts with same three constraints, wider 16-field variant | 100K/500K valid and 100K all-invalid; row vs bulk |
| Python coercion (0.2) | Exact dicts with numeric/boolean strings and canonical values; independent target-value and report oracle | 1, 10K, 100K, 500K, 1M rows, 0/1/10/50/100% converted, repeated/high-cardinality, malformed/overflow/null/precision; report-only vs normalized |
| Flat JSON (0.6) and Arrow text conversion (0.9) | Equivalent logical rows in JSON bytes or existing Arrow UTF-8 buffers | Measure report-only and explicit normalized output separately at the phase sizes. Vary token length, escapes where applicable, nulls and error density. Record input and output bytes, throughput and managed scratch. |
| Expanded | 11 fixed width types; 1/4/8 workers and cap 0/100 | 1M/5M; valid/all-invalid |
| Bitmaps | UInt64 with null fractions 0.1%,12.5%,50%,90%, random/nonzero offsets | 5M; sparse 10M/last-row failure |
| [Large report (0.4)](phases/0.4.md#6-benchmark-protocol) | 1M invalid, cap 100K; 100 rows, cap 1M | ordered global count and samples, workspace cap |
| [Encoded (0.4)](phases/0.4.md#6-benchmark-protocol) | 20M run-end logical rows / 1000 runs; dictionary 5M vs flat | valid/mixed invalid and null; physical bytes |
| Nested order records (0.7) | Equivalent nested Python, Arrow and raw JSON orders with required and nullable children and typed multidimensional lists | 100/10K/100K/500K orders; fixed and variable child counts, depths, valid/sparse/all-invalid; see nested protocol below |
| Text and binary | UTF-8 and binary columns, exact Python values, literal checks, regex, membership | representative lengths/cardinalities, nulls, rules and worker count |
| Later types and rules | strict temporal/decimal (0.8), typed row predicates (0.10), ordered dataset checks (0.11) | representative lengths/cardinalities, nulls, scope-specific errors |
| Constraint composition | Single and multiple numeric bounds/equality/divisibility; string lengths, content, bounded regex, membership and common formats | 10K/100K/500K/1M as applicable, valid/boundary/invalid and repeated/unique values; compare equivalent scalar/combined predicates and record compile-time and scan costs |

Declare all shapes, range rules, data generation/seeds, input physical/logical bytes, caps and requested/effective threads. Workload IDs are stable. Correctness oracle checks results before timing and each timed call checks comparable acceptance/count, not only successful execution.

## Primary workloads for remaining phases

Use the [phase workflow table](../ROADMAP.md#planning-and-evidence-for-remaining-phases) to select the primary workload and a small regression set for each approved phase. Before tuning, record the fixture, start and end points, matching baseline, expected counts and capped findings, metric and the criterion used for the release decision. Record any baseline gaps or approved tradeoffs. The selected workload answers the phase's main performance question. Run the remaining phase and universal gates as well.

- In 0.6, compare the same JSON bytes through the native report-only API and through Python decoding plus installed row validation. Use the [flat order workload](phases/0.6.md#4-primary-benchmark-and-controls) and report normalized output separately.
- In 0.7, compare [500K nested JSON orders](phases/0.7.md#5-primary-benchmark-and-regression-controls) from caller-owned bytes to the same exact report through native JSON and Python decoding plus strict row validation. Measure prepared Python and Arrow routes and normalized output separately.
- In 0.8, use the [proposed ledger workload](phases/0.8.md#5-primary-benchmark-and-controls) from a prepared 1M-row Arrow batch to a complete capped report. Verify both timestamp bounds and Decimal256 divisibility. Use the first correct scalar build for the new workload and published 0.7.0 for inherited controls.
- In 0.9, use the [1M-row Arrow text workload](phases/0.9.md#6-primary-benchmark-and-controls) from existing Arrow input through a complete report on sparse invalid data. Measure retained typed output on its valid companion fixture.
- In 0.10, use the [1M-order Arrow workload](phases/0.10.md#6-primary-benchmark-and-regression-controls) with four products per order and 244 sparse item failures. Time a complete report and measure the incremental predicate cost and matched 0.9.0 regression controls separately.
- In 0.11, use the [1M-event Arrow stream](phases/0.11.md#6-primary-benchmark-and-regression-controls) with 244 sequence gaps and 15 group-sum findings. Measure total call latency, fixed managed reservations as group counts grow, and matched 0.10.0 controls separately.
- In 0.12, use the same 1M logical orders with sparse quantity failures in records, Arrow and raw JSON. Compare each installed adapter with its corresponding installed 0.11 route. Time import, compilation, first report and repeated validation separately. Include capability preparation in the first report. Record base and combined installation sizes, native module loading and process memory alongside managed reservations. [Adapter gates](ADAPTERS.md#migration-and-acceptance-gates)
- In 0.13, compare those orders on the same installed 0.12.2 and candidate routes. Separate first use, warm sessions, reopening, explicit compilation, projection and embedded JSON decoding in records. Follow [13D](phases/0.13.md#p08--resource-and-performance-evidence) for controls and unmatched cases.
- In 0.14, follow the [contract workload and controls](phases/0.14.md#performance-and-resource-checks). Measure from portable artifact bytes to the first verified report. Record loading, plan preparation and repeated execution separately. Check equivalent class and runtime declarations on the same inputs. Run [C6](phases/columns-reader.md#performance) separately for columns, including caller transposition and records regression controls.
- In 0.15, measure from the caller's existing Arrow JS table to a verified report. Include encoding, copying or decoding inside that boundary where the public path performs them. Measure existing IPC bytes as a separate route with equivalent findings. Benchmark prepared JavaScript records and existing UTF-8 JSON separately against pinned Node validators. Include parsing for the JSON comparison.
- From 0.16, run [N3](phases/node-parity.md#n3--installed-packages-and-performance) for each release. Measure each changed portable operation on both installed bindings. For a runtime-specific integration, document its portable counterpart and benchmark the integration on its own runtime with a matched control, such as pandas on Python or Fastify, workers and streams on Node. Retain both measurements for any changed shared behavior. Avoid cross-runtime speedup claims. Compare existing routes with the previous release on the same runtime and input representation. Measure report-only validation and normalized output separately.
- In 0.16, [measure parity](phases/0.16.md#measurements-and-handoff) on records, columns, JSON and Arrow. Use the [explicit row, batch and output limits](phases/0.16.md#benchmark-limits) for all full-scan normalization cases, including sparse, dense and late failures. Measure report-only scans and default-limit rejections separately. Compare existing public routes against 0.15 on each runtime and establish baselines for newly supported operations.
- In 0.17, time [1M text views](phases/0.17.md#measurements-and-handoff) from the original table or IPC bytes to a capped report. Compare both offset widths on the same logical rows. Time explicit conversion and typed output separately. Measure inherited operations against installed 0.16.0 on the same runtime.
- In 0.18, [validate 1M overlapping ListView rows](phases/0.18.md#measurements-and-handoff) with 2M logical visits. Vary map size independently of entry count and compare equivalent sparse and dense union selections.
- In 0.19, [validate 1M orders in 1,000 runs](phases/0.19.md#measurements-and-handoff) with two quantities each. Vary run density and dictionary text cardinality separately. Measure logical visits and physical bytes independently. Use expanded values as a correctness reference on small inputs.
- In 0.20, use the [per-size tensor limits](phases/0.20.md#tensor-benchmark-limits) for one scan across all batches. Check the serialized byte count and both list lengths before timing. Record shape validation and parser scratch separately from the Node IPC snapshot. In 0.23, measure mixed Variant storage against unshredded and shredded controls, varying payload sizes. Exercise both installed bindings.
- In 0.21, follow the [approved CSV targets](phases/csv-reader.md#approved-performance-targets) for file-to-report, file-to-rows and file-to-DataFrame measurements on Python. Verify the [million-row file hashes](phases/csv-reader.md#million-row-fixtures) on both bindings. Review the [proposed Node targets](phases/csv-reader.md#proposed-node-targets) and require the [CRLF control](phases/csv-reader.md#node-parser-control) before comparing accepted bytes. Start before file open. For accepted bytes include draining to EOF and finalizing the report and skipped count. Record first accepted data record latency separately, or mark it unavailable if none passes. Include slow-consumer controls.
- In 0.22, [measure NDJSON](phases/ndjson-reader.md#measurements) on both bindings from file open through the report, atomic output or drained accepted lines. Use the [strict records controls](phases/ndjson-reader.md#strict-records-baseline), including timed `msgspec.json.decode` on Python and token-to-BigInt conversion on Node. Measure prepared JSON arrays separately. Use the [proposed J6 ratios and scratch checks](phases/ndjson-reader.md#proposed-j6-targets). Record calibration and freeze targets before tuning.
- In 0.23, [measure Parquet file reading](phases/parquet-reader.md#23e--installed-evidence) separately from Variant. Compare projected input, accepted batches and complete reports across row groups. Record first batch latency, pruning, compaction and producer memory.
- In 0.24, [measure cursor reads](phases/sql-reader.md#24c--installed-evidence-and-handoff) through final counts. Separate driver buffering from validation scratch. In 0.25, [measure Spark](phases/spark-reader.md#25c--installed-evidence) through an output action and report snapshot, ordering and transfer costs separately.
- For all routes, keep managed validation scratch, source and producer memory, retained output and sampled RSS distinct. Use existing regression policy and an independent oracle before interpreting speed or memory differences.

## Baselines and comparability

- PyArrow compute: native expressions, exact masks and count; no ordered detail. Polars expressions: native predicates/count and schema guard; not a standalone framework.
- Pandera (Polars backend), Patito, FrameLaw: exact schema/ranges, own report modes. FrameLaw previously rejected UInt8; use separately prepared UInt64 age comparison if still unsupported. Do not substitute silently.
- Pydantic and msgspec: existing Python dicts, exact strict type guards where semantics differ, per-row discard vs bulk retaining reconstructed models; fail-fast bulk invalid case is not all-row diagnostic comparison.
- Optional coercion benchmarks also compare lax Pydantic and msgspec on matched accepted values and rules; distinguish dict/Struct/model representations and retained output. Raw ingestion compares Python stdlib decode + Licanius, streaming CSV, applicable PyArrow/Polars CSV and typed Pydantic/msgspec JSON; Arrow text comparisons use matched cast/null/failure policy. Report-only checks and normalized output are separate cases. Measure parser time, cache hit-rate, boxing and output allocation separately where useful, along with total request/call time.
- Great Expectations: ephemeral pandas, prepared expectations, fresh batch each call, default execution; Soda Core/DuckDB: local registered Arrow, schema/missing/range checks, contract parse/verification, no cloud. Signed baseline matches rules and types, not representation. Explicitly report framework differences and do not compare broad feature parity.

When competitors change, pin versions and test each invalid rule, null, NaN/inf and exact boundary. Record unsupported cases and reasons rather than dropping them. All nine peers are planned where applicable; no artificial forced conversion within the timer unless a separate end-to-end ingestion case explicitly includes it.

## Phase 0.1 baseline

Use the Primitive schema (UInt64 id [1,1e9], UInt8 age [18,120], Float64 salary [0,1e9], all required and finite). Fix seed and record exact values/array layout. Generate independently prepared CPU Arrow and Polars inputs of matching semantics. Require these cases:

| Workload ID | Rows and data | Evidence |
|---|---|---|
| P-5M-valid | 5M valid, id cycling 1 through 1e9, age 35, salary 1000.0 | Full call time and exact zero-count result, cap 100; common reference for 0.3 |
| P-1M-invalid | 1M rows, id 0, age 0, salary -1.0 | Exactly 3M invalid cells, row-major detail prefix; cap 0/100 |
| P-sparse-null | 1M rows, mixed nulls in declared nullable salary and sparse forbidden null/range/NaN/inf failures in deterministic positions, including last row | Independent exact count/prefix, null policy and sliced/chunked parity |
| P-10K-valid | 10K valid, same schema | Warmed full-call latency; compile and first call separately |
| P-memory | 100K, 1M and 5M valid; fixed cap 100 and three fields, single worker | Identical managed bytes with target ≤64 KiB; input bytes, input-ready RSS, sampled peak/HWM and delta |

Time release wheels including public validation, all required counts, reported details and export overhead. Compare PyArrow compute exact masks/count over the same prepared Arrow arrays and native Polars exact expressions/count over matching Polars frames, with schema guard, required finite/null semantics and one configured thread where supported. Record effective threading. The peers' count-only baselines do not produce the ordered error prefix; label this difference, include cap-zero native cases where useful and verify counts against the independent oracle. Do not equate zero observed RSS delta with zero allocation. Record producer-export allocations separately and direct Polars support only after conformance. Follow the general measurement repetitions and evidence rules. No fixed speed multiplier for 0.1; this is the release baseline for later regressions and 0.3 performance targets.

### Local advisory run (2026-11-30)

The current release-profile wheel was measured locally using the exact command and per-process samples in [`0.1-local-benchmark.json`](releases/0.1-local-benchmark.json). This is reproducible advisory evidence, not a dedicated-host release gate. Machine: macOS 26.7.3, arm64, 24 GiB RAM; the execution environment exposed the architecture but not the precise Apple CPU model. CPython 3.11.14, PyArrow 23.0.1, Polars 1.39.3, NumPy 2.4.3 and psutil 7.2.2. The Licanius wheel was built with Rust 1.96.0, maturin 1.14.1, `--release --locked`, CPython 3.11 stable ABI; SHA-256 `5cf865619143696c6116578cf696ddacb6ac7c7ea554cdcb6e8fce773f6eb7ee`. Each case used 2 warmups, 5 timed repetitions in each of 3 fresh processes, one configured worker, cap 100 for Licanius and an approximately 1 ms RSS sampler. The table reports the median of the three process medians; parentheses show the range of those process medians.

| Workload | Licanius | PyArrow compute | Polars expressions |
|---|---:|---:|---:|
| P-5M-valid, 5M rows | 53.072 ms (53.063–53.887) | 36.009 ms (35.231–37.111) | 19.985 ms (18.507–20.411) |
| P-1M-invalid, 1M rows / 3M failing cells | 11.048 ms (10.954–11.551) | 3.583 ms (3.531–3.586) | 2.308 ms (2.295–2.311) |
| P-sparse-null, 1M rows / 1 failing cell | 10.628 ms (10.422–11.044) | 3.682 ms (3.619–3.770) | 2.856 ms (2.819–3.855) |
| P-10K-valid, 10K rows | 0.105 ms (0.105–0.106) | 0.100 ms (0.099–0.100) | 0.134 ms (0.127–0.134) |

This serial implementation was slower than both native expression baselines on the 1M and 5M cases. At 10K rows it was close to PyArrow and faster than Polars in this run. These results do not establish a speed advantage or a general performance claim. The expression baselines count exact failures but do not retain Licanius' ordered error prefix; their invalid-workload reporting is not identical.

Licanius reported exactly **56,224 managed bytes** at three fields and cap 100 for 10K, 100K, 1M and 5M rows. The categories were report 264 B, primitive field views 96 B, error samples 1,600 B and schema compatibility scratch 54,264 B. This is the native capacity accounted by Licanius, not process memory. Median RSS sample deltas during validation were 0.031 MiB for the 5M Licanius case, 38.203 MiB for PyArrow and 38.203 MiB for Polars; all median deltas at the smaller sizes were at most 0.047 MiB. Baseline RSS differed because Polars had an independently materialized frame and the libraries have different import/runtime footprints. The RSS sampler can miss short-lived peaks; near-zero Licanius delta does not mean zero allocation. Managed bytes and RSS answer different memory questions.

The input was prepared before timing. `P-5M-valid` contains about 81 MiB of primitive value bytes, excluding Arrow metadata and validity buffers. PyArrow compute used one CPU thread; Polars used a one-thread pool. The sparse case has nullable salary with null slots and one final negative salary. Source creation, Polars conversion and schema compilation were outside timed validation; public validation/export and report work were inside the Licanius timer. The raw JSON record contains per-run timings, baseline/peak RSS, effective threads and dependency versions. Local measurements have not been repeated on a dedicated performance host and do not close gate 1C.

### Versioned 0.1.0 local preflight (2026-11-30)

After setting package metadata to 0.1.0, the full 36-case harness was rerun against a release-profile macOS ARM64 wheel built from source commit [`00e7033`](https://github.com/eddiethedean/licanius/commit/00e703303df268d7a1a2894f679f3134b99966eb). The wheel SHA-256 was `6083505b965c0fdf1bf05b184b0a311624a7d9653cc329cb0cd84cd365324a02`. Three fresh processes, two warmups and five timed calls per case were used. Median process medians were 54.378 ms (Licanius), 37.035 ms (PyArrow) and 20.294 ms (Polars) for P-5M-valid; 11.158, 3.624 and 2.399 ms for P-1M-invalid; 10.768, 3.730 and 2.879 ms for P-sparse-null; and 0.106, 0.099 and 0.126 ms for P-10K-valid. Licanius used 56,224 managed bytes for each tested case. This confirms the serial implementation does not meet a speed advantage on the larger workloads. RSS deltas are sampled process measurements, not managed memory. The execution environment did not expose the exact host model, so this is advisory preflight evidence, not the dedicated-host 1C gate. Raw per-process output and artifact metadata are in [`0.1.0-local-preflight-benchmark.json`](releases/0.1.0-local-preflight-benchmark.json), SHA-256 `68d75e0b407f97167d97aac89356b4c25787e72e1ae1d96851c80fd3cc58dd7a`.

### Fresh physical-host preflight (2026-12-01)

A new 0.1.0 release-profile wheel was built from source commit [`3009c73`](https://github.com/eddiethedean/licanius/commit/3009c73eb5d648679bdbb5b54f16f96d8de3c221) using Rust 1.96.0 and maturin 1.14.1. The exact local wheel was `licanius-0.1.0-cp311-abi3-macosx_11_0_arm64.whl`, SHA-256 `732a27019ce9bf46ff823ad9f97be6247b3b271917b200e2bed92a89185c38ba4`. It ran on a physical Apple M4 Pro Mac mini (Mac16,11, 12 cores, 24 GB RAM), macOS 26.7.3, CPython 3.11.14, PyArrow 23.0.1, Polars 1.39.3, NumPy 2.4.3 and psutil 7.2.2. The timing comparison used three fresh processes per competitor/workload, two warmups, and five timed calls per process. Values below are medians of those process medians; the raw record preserves per-process timings and ranges.

| Workload | Licanius | PyArrow compute | Polars expressions |
|---|---:|---:|---:|
| P-10K-valid | 0.111 ms | 0.115 ms | 0.130 ms |
| P-1M-invalid | 10.999 ms | 3.635 ms | 2.274 ms |
| P-sparse-null | 10.854 ms | 3.842 ms | 3.097 ms |
| P-5M-valid | 52.576 ms | 40.931 ms | 22.831 ms |

The full count matched the expected result in every measured call. Outside the timer, the Licanius 1M-invalid detail prefix (first 100 row-major cells) and sparse final-row error were checked against independent expected diagnostics. PyArrow and Polars return exact counts but do not retain that ordered prefix, so their report work is smaller. This run again shows Licanius near the baselines at 10K rows and slower than both on the larger workloads.

The managed workspace was exactly **56,224 bytes** at 100K, 1M and 5M valid rows, below the 64 KiB target and independent of row count. Its measured categories were report 264 B, primitive field views 96 B, error samples 1,600 B, and schema compatibility scratch 54,264 B.

For RSS, a separate parent process waited until each child had prepared its input and completed warmups, recorded that input-ready baseline, then sampled the child every 0.5 ms during a validation call. Across three fresh processes on P-5M-valid, the median sampled RSS increase was 192 KiB for Licanius, 38.16 MiB for PyArrow and 38.17 MiB for Polars. Median input-ready baselines were 176.17 MiB, 181.13 MiB and 211.95 MiB, respectively. This avoids the older in-process sampler's inability to run while native code holds the interpreter lock; polling can still miss shorter peaks. RSS increase, absolute RSS and Licanius-managed capacity are separate metrics.

This is new measured evidence from a named physical machine, but background desktop work was not fully isolated. It is **not** labeled dedicated-host certification and does not close gate 1C. The raw timing and external RSS runs, workload results, environment snapshot, commands, wheel hash and host details are in [`0.1.0-local.json`](benchmark-graphics/0.1.0-local.json); the external sampler is [`sample_phase_01_rss.py`](../benchmarks/sample_phase_01_rss.py). Rebuild and run the exact release artifacts on the designated isolated performance host before marking 1C complete.

## Phase 0.2 performance and memory gates

Compare installed portable release-profile 0.2 wheels against the exact installed 0.1.0 wheel on inherited workloads, an independent scalar oracle (correctness outside timing), and native PyArrow/Polars where semantics apply. Measure the production serial path with one worker. Run on an isolated identified performance host; record release artifact SHA-256, toolchain, CPU/OS/RAM, CPython and peer versions, source representation, seed, actual worker/thread configuration, cap and budget. Use at least three fresh processes, two warmups and five timed calls per process; follow the general measurement policy if it requires more. Retain raw samples and median/range of process medians; sample RSS from a separate process after inputs and warmups are ready, and record baseline, sampled peak, delta and HWM if available. Keep strict validation time and input creation/compilation separate; time the whole public call including export/iteration and report construction. No target speed multiplier in 0.2; demonstrate staged changes and report regressions. The preregistered 0.3 comparisons remain unchanged.

| Workload ID | Required dataset and variations | Purpose |
|---|---|---|
| A-primitive | Existing fixed P-10K-valid, P-1M-invalid, P-sparse-null and P-5M-valid; also 0 rows, 1M valid; cap 0/1/100 | Side-by-side 0.1 vs 0.2 serial plus PyArrow/Polars exact counts; compare full prefix when supported. |
| A-width | One, three, eleven (all supported types), and at least sixteen columns; 10K and 1M rows, valid/all-invalid/sparse, nullable, sliced and chunked; caps 0/1/100 | Typed dispatch and per-width/rule cost; later-column failure must outrank a later row in an earlier column. |
| A-memory | Existing P-memory 100K/1M/5M, fixed 3 fields and cap 100 | Identical managed capacity across row counts and ≤64 KiB, exact-fit and one-byte-short; record any changed category vs 0.1. |
| R-typed | 100K and 500K exact dictionaries with id UInt64 [1,1e9], age UInt8 [18,120], salary Float64 [0,1e9], active Bool; valid, late invalid, all-invalid; prepared exact list vs generator over same existing rows | Compare strict report-only vs per-row discard and bulk retained Pydantic/msgspec; invalid peer semantics labeled. |
| R-lookup | 1/4/11/16+ fields, ordered vs deterministic shuffled key order; 1, 10K, 100K and 500K valid rows; missing/extra and sparse errors separately | Verify compiled lookup crossover rather than assuming the prototype threshold; compile cold, warm cached and repeated cache clearing separately. |
| C-conversion | Same R-typed schema, 100K and 500K, 0%, 10%, 100% of values string-converted; repeated tokens and deterministically unique eligible numeric tokens, invalid last row and invalid-all variants; cap 0/1/100 | Strict acceptance as control, report-only coerce and explicit normalized-list output vs applicable lax Pydantic/msgspec. Check output bits/types, original/unchanged identities and late failure. |
| R-memory | 100K/1M/5M prepared rows or finite generator where feasible with input strategy fixed per comparison; same schema/cap per mode; strict, report-only coercion, and explicit output separately | Show row-mode managed memory independent of N; report input RSS, normalized output retention, GC, peak/delta and HWM. Use a suitably sized dedicated host; do not disguise generator vs list differences. |
| R-rules | All eleven target widths on equivalent Arrow and rows; compare range only, Eq/Ne, MultipleOf alone and combined compatible rules at 10K/1M | Measure combined-rule overhead, exact dyadic float divisibility and Bool bit-packed route. |

For typed cases generate deterministic valid values in each domain (R-typed id cycles 1 through 1e9, age 35, salary 1000.0, active True); explicitly record generation for the mixed-width and shuffled cases and exact expected errors. For the repeated vs unique coercion case, repeat age/active where the domain prevents unique tokens; vary id/salary within bounds and record actual cardinality. Keep source objects alive during calls; no source conversion in the timer unless a separate named end-to-end case. Verify strict, coercion and normalized output acceptance with independent oracle before timing. Compare peers using equivalent type, width, finite, null, bounds and missing/extra semantics or add guards inside timed calls; when equivalent all-error diagnostics or exact float coercion cannot be implemented idiomatically, label the semantic gap and avoid a speed ratio. Per-row discard, bulk model retention and explicit normalized dictionaries are distinct outcomes; compare output types and retained memory explicitly. Repeated identical typed lists should not be copied by Licanius's explicit output path. Report memory for compiled schemas, explicit output and RSS separately from managed workspace.

The [0.2 implementation plan](phases/0.2.md#6-portable-execution-ownership-and-memory) specifies the initial algorithm. Stage measurements of pre-loop typed dispatch, count-only vs capped prefix, schema compatibility scratch, strict dict lookup and copy-on-write conversion; record changes individually against their immediate baseline where feasible, alongside the combined release-profile build. Include tiny calls, cache admission/lifecycle and sparse/null/dense failure cases, and preserve exact codes/prefix in semantic tests. Direct Polars ingestion remains conditional on producer conformance; use native Polars expressions on equivalent prepared frames regardless. All performance claims must identify workload, version, semantics and measured evidence.

### Phase 0.2 published graphics

The [0.2 README checklist](phases/0.2.md#8-readme-and-benchmark-graphics-mandatory-release-deliverable) is a release gate. Generate four versioned chart families directly from retained raw evidence: Arrow time (A-primitive), Arrow memory (A-memory plus matched RSS), strict Python row time/RSS (R-typed), and coercion time/memory (C-conversion and R-memory). Use like-workload panels, clearly differentiate report-only from retained outputs, and disclose comparison gaps. Publish all chart families and exact tables on the versioned benchmark guide; the README highlights Arrow speed and memory and links to the full comparison. Include chart-generation commands and files, preserve existing 0.1 assets, and use immutable commit or version-specific release-tag image URLs in the root/PyPI README. No graphic may extrapolate unmeasured improvements. Check readability, exact numeric agreement with the raw data, and rendering on both GitHub and PyPI.

### Local optimized Phase 0.2 build evidence (advisory)

These are local release-profile measurements of the optimized Phase 0.2 build, not published-release certification. The wheel still has package metadata version `0.1.0`; it was built from source commit `a8c24339848149eee2696e04d088997a52452b49` and has SHA-256 `4beae5bf18219328c322354735a487053ed0faccb4c585b1e0d486511d2d6260`. The physical host was an Apple M4 Pro Mac mini with 24 GiB RAM, running macOS 26.7.3 and CPython 3.11.14. Timings use three fresh processes, two warmups and five calls per process; each RSS result is one separate first-call process with external 0.5 ms sampling. The [raw run](releases/phase-0.2-local-candidate.json) SHA-256 is `bc2559b835946d21f4f2356da81d818f1564a5f7a0153777351f77e24ea7c58f`. It contains 117 timing processes and 27 RSS processes; PyArrow 23.0.1, Polars 1.39.3, Pydantic 2.13.4, msgspec 0.20.0, Rust 1.96.0, maturin 1.14.1. Earlier [preoptimization](releases/phase-0.2-preoptimization-local.json), [first optimized](releases/phase-0.2-first-optimized-local.json), and [same-ABI build](releases/phase-0.2-before-gap-followup-local.json) raw runs remain available.

| Prepared Arrow workload | 0.1.0 | 0.2 build | PyArrow compute | Polars expressions |
|---|---:|---:|---:|---:|
| 100K valid rows | 1.197 ms | 0.042 ms | 0.442 ms | 0.680 ms |
| 1M valid rows | 11.256 ms | 0.385 ms | 3.885 ms | 3.493 ms |
| 1M invalid rows, 3M failed cells | 11.530 ms | 0.415 ms | 3.778 ms | 2.489 ms |
| 5M valid rows | 56.064 ms | 1.915 ms | 33.929 ms | 18.597 ms |

The optimized build is faster than the 0.1 wheel and both native expression baselines on these four workloads. For 5M valid rows, the measured median is **17.7× faster than PyArrow compute and 9.7× faster than Polars expressions**. Licanius retains up to 100 ordered details; PyArrow and Polars return exact counts without those samples, so diagnostic obligations differ.

For the three-column, 100-error-cap workload, the build reserved 56,224 managed bytes at 100K, 1M and 5M rows. In the separate 5M valid-row RSS sample, increase was 0.891 MiB for that build, 1.000 MiB for 0.1, 43.750 MiB for PyArrow and 44.906 MiB for Polars. RSS is not the managed-memory budget; one sample per case can vary and may miss short peaks, and peer RSS includes temporary expression results.

For 100K valid strict rows, Licanius report-only took 4.789 ms. Pydantic took 79.901 ms when returning a list of models and 66.460 ms when constructing and discarding one model at a time. msgspec took 5.210 ms when returning a Struct list and 17.150 ms when constructing and discarding per row. These outputs differ: Licanius returns a bounded report without rebuilding rows, while batch peers return model/Struct objects. The discard comparisons check acceptance but do not benchmark equivalent invalid-error reports. Single-process RSS increases were 0.062 MiB for Licanius, 49.438 MiB for Pydantic’s model list, 6.516 MiB for msgspec’s Struct list, 0.188 MiB for Pydantic discard and 0.156 MiB for msgspec discard.

At 100K rows, `report` means Licanius returns a bounded report; Pydantic and msgspec validate one row at a time and discard the returned object. `output` means normalized dictionaries, BaseModels or Structs respectively. The indicated percent of rows has all four fields represented as strings. msgspec remains faster for retained Struct output on the string-conversion cases; representations and full diagnostic obligations differ.

| String-converted rows | Licanius report | Licanius dict output | Pydantic report | Pydantic model list | msgspec report | msgspec Struct list |
|---|---:|---:|---:|---:|---:|---:|
| 0% | 5.262 ms | 5.776 ms | 67.937 ms | 79.058 ms | 16.670 ms | 5.176 ms |
| 10% | 5.765 ms | 7.025 ms | 68.157 ms | 79.402 ms | 16.949 ms | 5.567 ms |
| 100% | 9.139 ms | 15.830 ms | 72.547 ms | 86.508 ms | 19.918 ms | 8.580 ms |

Licanius managed workspace measured 32,364 bytes for report-only coercion and 32,428 bytes for output staging in all three conversion cases. That excludes Python output objects. At 100% conversion, sampled RSS increase was 0.062 MiB for report-only Licanius, 25.328 MiB for a list of canonical dictionaries, 54.562 MiB for Pydantic models, and 12.656 MiB for msgspec Structs. With 0% converted rows, `coerce_rows()` reuses the source list by identity. These are separate single-process first-call RSS samples, not allocation totals.

### First optimization before/after and v0.6 prototype comparison (historical)

The [matched prototype comparison](releases/phase-0.2-prototype-comparison.json) has 198 fresh timing processes and 66 separate first-call RSS processes. On the same host, the portable optimized build and the original stable-ABI build were compared to the CPython-specific 0.6 POC on prepared identical inputs. Counts and sampled row/field positions match; production codes are more specific. The POC also runs with four requested workers, and with explicit UInt64 SIMD disabled in a separate portable build. The build remains serial. This measures combined changes, not each individual optimization; the POC differs in ABI, diagnostics and shape semantics.

| Workload | Before (ms) | Optimized (ms) | POC 1 worker (ms) | POC 4 requested (ms) | Before/optimized |
|---|---:|---:|---:|---:|---:|
| arrow-10k | 0.089 | 0.009 | 0.008 | 0.008 | 9.72× |
| arrow-1m | 8.583 | 0.357 | 0.352 | 0.203 | 24.06× |
| arrow-5m | 43.783 | 1.741 | 1.758 | 0.738 | 25.15× |
| arrow-dense | 11.842 | 0.398 | 0.399 | 0.227 | 29.77× |
| arrow-sparse | 8.592 | 0.356 | 0.365 | 0.209 | 24.14× |
| arrow-5m-cap0 | 44.652 | 1.836 | 1.767 | 0.733 | 24.32× |
| row-typed | 8.144 | 7.848 | 4.290 | — | 1.04× |
| row-reversed | 8.448 | 8.423 | 4.957 | — | 1.00× |
| row-wide | 30.006 | 28.945 | 19.170 | — | 1.04× |
| row-late | 8.492 | 8.171 | 4.266 | — | 1.04× |
| row-coerce-10 | 8.953 | 8.620 | 5.173 | — | 1.04× |
| row-coerce-100 | 13.156 | 11.920 | 8.884 | — | 1.10× |
| row-coerce-repeat | 12.106 | 11.548 | 8.473 | — | 1.05× |
| row-output-0 | 8.453 | 8.392 | 4.912 | — | 1.01× |
| row-output-100 | 22.085 | 21.131 | 16.190 | — | 1.05× |
| row-output-repeat | 20.952 | 20.526 | 15.341 | — | 1.02× |

The five-million-row serial gap is closed in this run (43.783 → 1.741 ms, POC 1.758 ms). Before/after row report improvements were modest (roughly 4–10% on most cases) and strict reordered rows were effectively unchanged; the POC remains faster on Python objects. Row managed capacity fell from 56,160 to 32,356 bytes (four fields, cap 100), with richer production diagnostics retained. Arrow managed workspace is unchanged. The prototype token-cache variants did not demonstrate a consistent report-only win; repeated output tokens showed a modest advantage. Explicit SIMD, parallel scheduling, tuned dense/sparse bitmap kernels and optional caches are later roadmap items. The source uses safe valid-span traversal; it has not been tuned across all bitmap densities.

The [benchmark scripts](../benchmarks/README.md) document the commands and chart rendering. This run does not meet the full 500K-row, combined-rule, width and staged ablation matrix or isolated-host release gate.

### Same-ABI prototype comparison before gap follow-up

The [same-ABI comparison](releases/phase-0.2-same-abi-comparison.json) has 300 fresh timing processes and 100 separate first-call RSS processes. The original POC 0.6 was rebuilt unchanged with `pyo3/abi3-py311`, isolating an important packaging difference. The final stable-ABI build, preceding stable-ABI build, stable-ABI POC, and original CPython-specific POC were compared in fresh processes on identical data. Each call checks counts and ordered row/field samples, and production additionally checks exact primary codes. Output checks verify canonical values/types and unchanged list identity. POC cache variants and four requested Arrow workers are in the raw file, but the table uses one worker and cache disabled; the build does not implement parallelism. The artifact hashes and platform/dependencies are recorded in the JSON.

| Workload | Before (ms) | Current (ms) | POC stable ABI (ms) | POC CPython-specific (ms) | POC stable ABI / current |
|---|---:|---:|---:|---:|---:|
| arrow-10k | 0.010 | 0.009 | 0.009 | 0.008 | 0.90× |
| arrow-1m | 0.375 | 0.394 | 0.353 | 0.351 | 0.89× |
| arrow-5m | 1.796 | 1.762 | 1.858 | 1.802 | 1.05× |
| arrow-dense | 0.393 | 0.404 | 0.376 | 0.377 | 0.93× |
| arrow-sparse | 0.352 | 0.362 | 0.379 | 0.368 | 1.05× |
| arrow-null-12 | 0.367 | 0.367 | 0.427 | 0.428 | 1.16× |
| arrow-null-50 | 0.332 | 0.336 | 0.414 | 0.417 | 1.23× |
| arrow-null-50-fragmented | 2.255 | 0.482 | 0.446 | 0.454 | 0.92× |
| arrow-null-90 | 0.279 | 0.289 | 0.277 | 0.280 | 0.96× |
| arrow-5m-cap0 | 1.798 | 1.797 | 1.799 | 1.807 | 1.00× |
| row-typed | 7.804 | 4.771 | 6.579 | 4.282 | 1.38× |
| row-reversed | 8.462 | 5.003 | 7.104 | 4.873 | 1.42× |
| row-wide | 29.009 | 24.640 | 26.613 | 18.696 | 1.08× |
| row-wide-reversed | 56.431 | 38.241 | 37.194 | 30.841 | 0.97× |
| row-late | 7.936 | 4.840 | 6.562 | 4.293 | 1.36× |
| row-coerce-10 | 8.312 | 5.640 | 7.398 | 4.929 | 1.31× |
| row-coerce-100 | 11.838 | 8.839 | 11.014 | 8.741 | 1.25× |
| row-coerce-repeat | 11.760 | 8.722 | 10.923 | 8.672 | 1.25× |
| row-output-0 | 8.444 | 5.911 | 7.026 | 5.325 | 1.19× |
| row-output-100 | 21.249 | 16.231 | 18.430 | 16.201 | 1.14× |
| row-output-repeat | 20.608 | 15.478 | 18.323 | 15.399 | 1.18× |

The then-current build had lower median latency in **15 of 21** workloads versus the same-ABI serial POC; the other six were approximately 3–12% slower. The largest remaining differences against the original CPython-specific POC are wide Python dictionaries, which repeatedly decode runtime-created keys. Against the immediate production predecessor, strict Python rows dropped from 7.804 to 4.771 ms, reordered rows from 8.462 to 5.003 ms, and 100% string normalized output from 21.249 to 16.231 ms. Fragmented 50% Arrow null masks improved from 2.255 to 0.482 ms; clustered 50% remained 0.336 ms versus the POC’s 0.414 ms. The interim density-only variant regressed on clustered 50% nulls (0.501 ms), so run-fragmentation selection was added. The [interim results](releases/phase-0.2-scalar-plan-interim.json) retain that regression. Same-ABI performance is comparable or better for these workloads overall, with remaining slower cases identified explicitly. No universal performance guarantee; the stable-ABI build is the distribution target, and explicit SIMD/parallelism and optional caches remain later phases. The complete isolated-host 2H matrix remains open.

### Remaining-gap investigation and production follow-up

The [paired gap investigation](releases/phase-0.2-gap-investigation.json) repeated the six residual gaps in shuffled rounds, with cap-zero, portable SIMD and tile-size controls. It found that the earlier 1M valid and 90%-null differences did not repeat materially; small calls have about one microsecond of fixed overhead; dense-invalid overhead is mostly sample/report materialization; fragmented masks still cost more; reused wide keys can benefit from identity lookup. The [scratch ablation](releases/phase-0.2-gap-ablation.json) measured tuple transport, matching-schema fast path and unconditional pointer identity lookup independently. The unconditional map slowed runtime-created keys, so production now probes every 128 rows and enables it only when a majority of out-of-position keys match schema identities. No source references are retained; the map is schema-owned.

The [staged production follow-up](releases/phase-0.2-gap-followup.json) used 364 fresh processes and 5,460 timed calls (seven shuffled rounds, three warmups and fifteen calls). Each stage was separately release-compiled; counts, exact primary codes and ordered samples were verified. The matching-schema and tuple stage is the relevant stage for ordinary Arrow cases; the adaptive-key stage is the relevant stage for null/row cases. The final stage adds valid-only mixed-word counting, including strided alternating masks. It preserves null payload skipping. The table uses medians of process medians and the paired median percentage (negative is a latency decrease). The comparable POC is serial stable ABI; no POC parallelism or explicit caching is claimed by production.

| Workload | Prior (ms) | Relevant stage (ms) | Final (ms) | Same-ABI POC (ms) | Final paired change vs prior |
|---|---:|---:|---:|---:|---:|
| arrow-empty | 0.002958 | 0.002958 | 0.002917 | 0.001916 | -2.8% |
| arrow-wide-empty | 0.016375 | 0.004542 | 0.004458 | 0.003375 | -72.6% |
| arrow-wide-10k | 0.026916 | 0.014834 | 0.015000 | 0.013500 | -44.6% |
| arrow-10k | 0.008667 | 0.008875 | 0.008958 | 0.007792 | +3.9% |
| arrow-1m | 0.374375 | 0.373041 | 0.376584 | 0.372625 | +0.4% |
| arrow-dense | 0.423958 | 0.401792 | 0.403959 | 0.394917 | -4.8% |
| arrow-dense-cap0 | 0.372916 | 0.373708 | 0.372084 | 0.372167 | -0.1% |
| arrow-null-50-fragmented | 0.503000 | 0.501375 | 0.401291 | 0.479375 | -20.3% |
| arrow-null-50-fragmented-cap0 | 0.504250 | 0.500791 | 0.404250 | 0.480625 | -19.6% |
| arrow-null-50 | 0.348250 | 0.346416 | 0.345583 | 0.467208 | -0.8% |
| arrow-null-90 | 0.312500 | 0.309542 | 0.305083 | 0.316042 | -2.2% |
| row-wide-reversed | 40.437625 | 40.956666 | 39.820000 | 38.885500 | -1.3% |
| row-wide-reversed-shared | 37.610584 | 22.778375 | 22.672791 | 36.352959 | -39.7% |

Wide empty Arrow improved 72.6% in paired median latency and wide 10K improved 44.6%. Dense-invalid improved 4.8% with cap 100 while cap zero is essentially unchanged. Fragmented 50% nulls improved 20.3% and beat the POC by 16.5%; clustered null and 90% cases did not regress materially. Shared reversed wide keys improved 39.7%, while runtime-created keys were effectively unchanged. Small empty and 10K calls remain slower than POC by roughly one microsecond; they did not consistently improve. The full isolated-host and release artifact gates remain open; no universal speed claim.

### Versioned 0.2.0 pre-tag evidence (2026-12-01)

A release-profile 0.2.0 wheel (SHA-256 `3340f79ee62fc74d1f6d548a1f050ba6a7f4ee304f542d81147270f35dcc7deb`, source `2bc4307e82b147b06bb8e61b88d1d7158d744668`) was compared with the actual published 0.1.0 macOS ARM64 wheel (SHA-256 `7477325d71272434740a0a9e2ecdfc8fa87f47357229c4b8d60dae97a0738030`), Pydantic, msgspec, PyArrow and Polars on the M4 Pro Mac mini. The raw [0.2.0 preflight record](releases/0.2.0-local-preflight.json) contains 186 timed fresh-process records and 58 separate first-call RSS records, including all 500K strict-row and string-conversion rates. The native code and package metadata were committed before the wheel build; uncommitted additions to test files during the run did not alter the artifact. This physical-host run was not exclusively isolated from desktop activity.

| Workload | Licanius 0.2.0 | Comparison |
|---|---:|---|
| 5M valid Arrow | 1.814 ms | published 0.1.0: 55.659 ms; PyArrow: 37.652 ms; Polars: 22.544 ms |
| 1M dense invalid Arrow | 0.377 ms | 0.1.0: 12.176 ms; PyArrow: 4.042 ms; Polars: 2.633 ms |
| 500K strict Python rows | 23.942 ms | Pydantic discard/retained: 330.336 / 605.178 ms; msgspec discard/retained: 84.391 / 25.913 ms |
| 500K, 100% string coercion | 45.998 ms report; 82.164 ms dict output | Pydantic discard/retained: 353.247 / 655.892 ms; msgspec discard/retained: 99.724 / 43.949 ms |

The native Arrow estimate remains 56,224 B at 100K, 1M and 5M rows, and the four-field row modes reserve 32,364 B strict/report-only and 32,428 B output. At 5M Arrow rows, sampled RSS increases were 2.094 MiB (0.2.0), 1.797 MiB (0.1.0), 43.812 MiB (PyArrow), and 44.859 MiB (Polars). At 500K strict Python rows: 0.484 MiB for Licanius report, 0.547/246.797 MiB for Pydantic discard/retained, and 0.266/34.359 MiB for msgspec discard/retained. Per-row discard can have smaller sampled RSS than Licanius; retained model output is substantially larger in this workload. Neither RSS nor retained Python output is charged to the managed native budget. msgspec retained Struct coercion is faster than explicit normalized dict output; it is a different representation and does not provide ordered bounded diagnostics. These differences are preserved in the charts and README rather than claiming universal wins.

The [supplemental matrix](releases/0.2.0-supplemental-matrix.json) uses the tested CI macOS ARM64 wheel and records 183 timing and 27 external RSS samples. Actual generator and list workloads include late and dense failures; invalid Pydantic/msgspec comparisons separately label their reporting contracts (msgspec bulk rejection can fail fast). For shared-row prepared lists, exact managed estimates remain fixed across 100K, 1M and 5M records:

| Rows | Strict managed bytes | Coerce report bytes | Coerce output bytes | Strict RSS increase | Coerce report RSS increase | Coerce output RSS increase |
|---:|---:|---:|---:|---:|---:|---:|
| 100K | 32,364 | 32,364 | 32,428 | 0.375 MiB | 0.406 MiB | 21.750 MiB |
| 1M | 32,364 | 32,364 | 32,428 | 0.125 MiB | 0.344 MiB | 224.328 MiB |
| 5M | 32,364 | 32,364 | 32,428 | 0.328 MiB | 0.094 MiB | 1,114.469 MiB |

RSS columns are medians of three independent first-call samples, not native capacity or total memory. Shared source rows are a deliberately different input strategy from the unique-record peer matrix; the explicit output constructs separate normalized dictionaries. Every measured budget passed at exact fit and rejected one byte short. This evidence includes real output memory growth, not a claim of zero-copy normalization.

The complete [macOS extended matrix](releases/0.2.0-macos-extended-matrix.json) adds 732 timing and 21 RSS process records from the CI-built ARM64 wheel. 20 of 21 primitive/cap cases improved against the published 0.1.0 wheel; the empty cap-zero call was about 5.0% slower, below the 15% investigation threshold. For cap 100 on matching layouts, required Arrow scratch is fixed within each width: 1 field 56,160 B; 3 fields 56,224 B; 11 fields 56,480 B; 16 fields 56,640 B. All cases passed exact-fit and one-byte-short budget checks and independent expected counts and ordered prefixes. New rule combinations are more expensive than specialized bounds-only scans:

| 1M rows × 11 types | Range only | Eq/Ne | MultipleOf | Combined |
|---|---:|---:|---:|---:|
| Arrow, sliced/chunked | 1.193 ms | 8.994 ms | 12.597 ms | 17.106 ms |
| Python records | 118.329 ms | 156.844 ms | 156.129 ms | 169.627 ms |

The checks are intentionally different, so this is rule cost, not a same-semantics regression. At 500K rows, ordered/shuffled 4-field dictionaries measured 23.135/25.462 ms; 16 fields measured 78.316/105.791 ms. The cached 16-field compile was 0.75 µs vs cold 66.5 µs. The seed, layout, cap, per-process results and all wider memory categories are retained. This is additional physical-host evidence, not an exclusive-host claim.

The [isolated Ubuntu VM peer](releases/0.2.0-linux-peer-matrix.json) and [extended](releases/0.2.0-linux-extended-matrix.json) matrices from [CI run 46734346132](https://github.com/eddiethedean/licanius/actions/runs/46734346132) passed on the exact tested manylinux wheel (SHA-256 `66534dcde9297679ba413795e2d6f720d8f14f16a7a038e6f54f0ac1df33773d`). The runner had an AMD EPYC 7763, four vCPUs, 16,760,320,000 B RAM and Microsoft hypervisor, isolated from other repository jobs. The [host evidence](releases/0.2.0-linux-environment/) retains CPU, memory, dependencies, load and artifact hashes. Physical CPU exclusivity is not guaranteed.

The Linux peer run recorded 186 timing and 58 RSS processes. 5M Arrow validated in 8.204 ms versus PyArrow 193.243 ms, Polars 31.081 ms and published Licanius 0.1.0 151.437 ms. 500K strict Python records validated in 49.790 ms versus Pydantic per-row discard 811.556 ms/retained 1,218.821 ms and msgspec discard 238.322 ms/retained 65.006 ms. A separate 795 timing/48 RSS extended matrix (265 matched engine/cases × three processes) passed independent expected count/prefix/capacity checks. The 5M shared-row output workload increased sampled RSS by 1,113.145 MiB median while strict/report-only observed zero median increase (sampling does not establish zero allocation). Native workspace remained independent of N. The Linux generator-labeled cases used a list iterator; actual generators are covered by the macOS supplemental evidence.

Linux 19/21 matched primitive/cap cases improved. Empty cap 1 and 100 had noisy three-process medians of 16.150/15.950 µs vs 11.181/10.370 µs for published 0.1.0, respectively. Since these tiny intervals exceeded the 15% relative investigation threshold, we repeated using randomized paired, batched public-call measurements under low load. The same published 0.1.0 and local 0.2.0 wheels were tested on macOS and two additional identified Linux VMs (plus the newer CI build on a third VM). Seven paired rounds use 256 calls per empty batch, 64 calls per 10K batch, three warmup batches and ten timed batches; code/report verification remains outside the timer. On Linux the pinned follow-up ran seven rounds on each of two vCPUs in sequence (14 paired rounds pooled per scenario). No pair shared a process with a different package.

| Workload | macOS paired median latency change | Linux unbound paired median | Linux pinned paired median (14 rounds) |
|---|---:|---:|---:|
| Empty, cap 0 | -1.71% | -10.50% | -2.49% |
| Empty, cap 1 | +1.31% | +8.07% | -0.60% |
| Empty, cap 100 | -0.93% | -4.86% | -0.61% |
| 10K, cap 0 | -93.09% | -91.20% | -96.86% |
| 10K, cap 1 | -92.97% | -88.36% | -96.75% |
| 10K, cap 100 | -93.03% | -90.89% | -96.87% |

Negative changes indicate lower latency. These are medians of within-round ratios, not ratios of independently aggregated medians. In the pinned CPU0 cap-100 follow-up, the latter was +45.6% but the paired median was -0.66%; high spread shows why batching and pairing matter for microsecond calls. Results do not establish an empty-input speedup, nor a repeatable >15% paired regression. The repeat VMs use different EPYC CPU models to the original runner; shared host scheduling and CPU frequency remain potential sources of noise. The updated CI build was also tested on Intel Xeon Platinum 8573C (same shipped code hashes, different wheel metadata): paired empty cap 0/1/100 changes -3.90%/+5.39%/-0.41%, 10K -91.09%/-90.88%/-89.21%. Its independently aggregated cap-1 median changed +44.44%; again retain both statistics and the observed spread. The [release record](releases/0.2.0.md) links every unbound, pinned and updated-build repeats and exact artifact hashes.

### Published 0.2.0 invalid Python records baseline

A fresh local study directly uses the published macOS ARM64 0.2.0 wheel (SHA-256 `e946cc0557bb01776f69ed4e05fa29d16e59daf36ac4433379cf485390408304`, verified against the [release manifest](releases/0.2.0-release-manifest.json)). The [raw results](releases/0.2.0-published-invalid-rows.json) contain 75 fresh timing processes and 25 separate first-call RSS processes on Apple M4 Pro, 24 GiB RAM, macOS 26.7.3, CPython 3.11.14, Pydantic 2.13.4 and msgspec 0.20.0. Input and schema setup are outside the timer; three fresh process medians, two warmups, five timed calls, separate 0.5 ms external RSS sampling. This is an advisory physical-host measurement, not dedicated-host certification.

The 500K exact-dictionary employee shape uses `UInt64 id`, `UInt8 age`, `Float64 salary`, `Bool active` (public field name `employee_id`). Every hundredth row has one invalid age, one omitted required age, or one explicit `None` salary, depending on scenario; in the mixed case every tenth row has one defect, rotating the three types, for exactly 50,000 errors. Licanius verified full row counts, exact primary errors and the first 100 ordered diagnostics. Peers use identical prepared values; their output/error contracts differ. A deliberately one-defect-per-bad-row fixture allows per-row peer rejection counts to match the number of primary issues; this cannot be generalized to multiple defects in the same row.

Each cell below is median validation time / sampled RSS increase. The peer per-row paths construct and discard objects; Pydantic batch retains models on success or a full validation error collection on failure. msgspec batch retains Structs on success but **stops at the first error** on invalid input, so its approximately 0.245 ms rejection times are not comparable to full scans.

| 500K Python records | Licanius report | msgspec per-row discard | Pydantic per-row discard | Pydantic batch | msgspec batch / fail-fast |
|---|---:|---:|---:|---:|---:|
| All valid | 23.659 ms / 0.047 MiB | 93.034 ms / 0.094 MiB | 288.439 ms / 0.172 MiB | 619.880 ms / 244.562 MiB | 25.477 ms / 34.516 MiB |
| 1% out-of-range values | 23.807 ms / 0.062 MiB | 96.198 ms / 0.125 MiB | 292.265 ms / 0.172 MiB | 613.420 ms / 240.984 MiB | 0.245 ms / 3.984 MiB (fail-fast) |
| 1% missing required fields | 24.373 ms / 0.062 MiB | 94.551 ms / 0.125 MiB | 299.292 ms / 0.141 MiB | 621.506 ms / 240.859 MiB | 0.245 ms / 3.984 MiB (fail-fast) |
| 1% non-nullable nulls | 24.458 ms / 0.062 MiB | 96.644 ms / 0.125 MiB | 292.658 ms / 0.203 MiB | 632.266 ms / 240.469 MiB | 0.246 ms / 3.984 MiB (fail-fast) |
| 10% mixed | 24.861 ms / 0.047 MiB | 109.151 ms / 0.125 MiB | 303.253 ms / 0.156 MiB | 595.319 ms / 230.281 MiB | 0.244 ms / 3.969 MiB (fail-fast) |

Licanius retained constant 32,364 managed bytes at cap 100 across all cases, examining every record even when the sampled error prefix was truncated. The 10% mixed case took about 5.1% longer than the all-valid case in this study. RSS deltas are samples, not total process RAM; no full-row partition or per-row output allocation is measured. Use this exact published run as a supplemental 0.3 regression fixture, not a public claim about 0.3. Reproduce with [the invalid-row benchmark runner](../benchmarks/run_invalid_rows.py).

## Phase 0.3 performance target

The [detailed phase 0.3 plan](phases/0.3.md) defines the API and acceptance gates. The [prototype optimization inventory](OPTIMIZATIONS.md) records the matched 0.1-vs-v0.6 benchmark and additional cap-zero, empty-table and portable-kernel ablations. Gate 2H delivered a portable typed serial path before the 0.3 parallel and SIMD work; use the exact published 0.2.0 wheel as the regression baseline, the 0.1 wheel as an additional historical baseline, and retain the independent scalar oracle. Gate 3G measures individual kernel/scheduler deltas, cap-zero vs sampled reports, bitmap distributions, small/chunked input, cold/warm pools, and touched-byte throughput against a matched streaming reduction at each worker setting. Optional PGO/native tuning must have distinct artifact hashes and independent train/measurement sets; portable public wheels remain the baseline. The fixed 3C targets below are unchanged. Do not infer a speedup contribution from a combined build or compiler instruction alone.

Preregister P-5M-valid: five million rows in one CPU Arrow record batch, three required non-null columns with UInt64 id cycling 1 through 1e9, UInt8 age 35, Float64 salary 1000.0, rules as in Primitive above (finite salary). Input is prepared, touched and reused; cap 100. Compare the complete public Licanius validation call with exact count and empty detail to PyArrow compute over the same prepared Arrow arrays: inclusive comparisons, finite/null checks, and exact sum of invalid cells (no retained detail), with preflight schema guard. Set Arrow compute CPU thread count to 1; request one Licanius worker, record effective workers. The 2× target uses paired medians of this fixed comparison, without selecting another comparator after measuring. Report Polars native expression/count on an independently prepared equivalent Polars frame and Licanius on that frame, both with one requested/configured worker, as a separate comparison. For the 1.5× parallel target, run the same Arrow workload against 0.2.0 scalar, requesting four workers in 0.3.0; record machine and actual effective workers. Use the measurement repetitions below. Any change to workload, comparator, diagnostic obligations or threshold requires a documented prior plan revision or the existing explicit tradeoff process.

## Post-release Arrow peer protocol

The [Arrow peer benchmarks](BENCHMARKS.md#arrow-peer-benchmarks) reuse the 0.3.0 release fixture on an Apple M4 Pro running macOS 26.7.3 and CPython 3.12.13. The follow-up used the published macOS ARM64 wheel, SHA-256 `0efe9daeb0524bdaf23f92d4046de5931b6aebf495097ca24037376b6bf8bbe9`, with NumPy 2.4.3. Seven paths, two worker settings, two input patterns, and three shuffled fresh-process rounds produced 84 runs. Each run performs two warmups and records five calls, with an independent workload oracle checking counts and the retained row positions on report paths.

Each timed call starts with an already prepared Arrow table. Reusable Licanius and Pandera schemas and Acero expressions are built before timing. The timer includes conversion to Polars, Arrow slice or batch wrappers, per-call plans and thread pools where used, ProofFrame’s per-call contract compilation, and result materialization. CPU time divided by elapsed time estimates core use during a call. The raw record preserves both series for every measured call.

The five-million-row case verifies valid results. In the one-million-row sparse case only the ID column fails, so the oracle can also check the case counts exposed by Pandera’s first failing check. This study covers flat numeric row-local checks on prepared data. The timed runs record latency and CPU time. See the [reproduction commands](../benchmarks/README.md#03-arrow-peer-worker-study) for the pinned environment.

## Phase 0.4 encoded layouts and report quotas

The [0.4.0 benchmark results](BENCHMARKS.md#encoded-arrow-and-large-reports) compare dictionary and run-end storage with prepared flat equivalents. The [release record](releases/0.4.0.md) includes phase-specific artifact hashes, raw timings, exact report checks, and sampled RSS. The [phase protocol](phases/0.4.md#6-benchmark-protocol) defines the layouts, large-cap crossover cases, and inherited 0.3.0 comparisons.

## Nested model benchmarks (0.7)

- Use the [0.7 acceptance schema](CONTRACT.md#nested-models-07). N-ORDER-10 contains 500,000 orders, each with ten distinct products and two present addresses (6.5 million logical model records including orders). Prepare exact dictionaries and matching Arrow struct/list arrays independently; retain the source input while timing and sampling memory. Use the same field values, ranges and shape rules, with deterministic seeds. Report sizes, total child records/elements, leaf cells, depth and source physical bytes. Scale through 100, 10K, 100K and 500K orders; include variable lengths (0,1,10,100 children where rules allow), nullable parents/items, multidimensional lists and deeply nested acyclic shapes within supported limits.
- For Python dictionaries compare Licanius report-only strict validation against Pydantic BaseModel and Pydantic TypeAdapter of equivalent nested TypedDict, and msgspec nested typed Struct validation/conversion. Record per-row discard and bulk retained representations separately, comparing explicit normalization/retained output where applicable. Match required keys, nullability, strict scalar types, ranges and extra-key handling, adding guards inside timed calls if needed; label output/report semantic gaps. For Arrow compare native PyArrow/Polars nested checks where supported; no flattening or conversion within a validation-only timer unless separately labeled end-to-end.
- Include valid, sparse-invalid (especially the last child), all-invalid, malformed nested container, null and length violations, and sparse/all-string leaf coercion. Independent oracle verifies paths/counts and cap behavior; peers with different invalid-report semantics are labeled separately. Track full call latency, orders/s, logical child records/s and bytes/s, compilation, retained outputs and source identity. At fixed schema/depth/cap/workers vary row count and list cardinality to verify managed workspace bound; sample input-ready and peak RSS/HWM, using a suitable dedicated runner for the 500K target. No performance multiplier assumed.

- For 7F, run the [primary nested JSON case and controls](phases/0.7.md#5-primary-benchmark-and-regression-controls). Time unique-key, well-formed documents with equivalent report or output semantics and verify duplicate-key enforcement and other malformed cases separately. Include valid and late-invalid records, escaped strings, sparse conversions and parser limit boundaries. Measure report-only and retained normalized output separately, with payload bytes, parser scratch and sampled RSS.

## Arrow conversion fixtures

- For 9C, encode equivalent date, timestamp and fixed-scale decimal test values as Python strings, JSON strings and Arrow UTF-8. Use exact coefficients and independently authored expected representations. Include date boundaries, timezone and unit edge cases, overflow and malformed tokens. Pair an exact microsecond timestamp on all routes with a sub-microsecond case that preserves nanoseconds in Arrow and fails on routes returning `datetime`. Separate report-only costs from retained normalized output.
- For 16C, pair offset-based text and binary with view input over the same logical values. Include inline and referenced spans, shared references, unique and repeated tokens, and sparse and dense failures. Compare exact reports and typed conversion outputs where supported. Measure from caller input and account for producer copies, retained output, managed scratch and sampled RSS separately.

## Proposed FastAPI HTTP benchmark protocol

The [decoded-object adapter](https://github.com/eddiethedean/licanius/issues/89) and [optimized JSON routes](https://github.com/eddiethedean/licanius/issues/90) have separate proposals. Use the nested order workload above and a deeper struct/list variant for both routes. Benchmark the decoded-object route as a baseline for the raw route on the same machine and configuration. Compare canonical response values, OpenAPI shape, sizes, latency distributions and concurrent-request behavior.

- Start a dedicated ASGI server process and send real HTTP requests over loopback from a separate client process. Pin FastAPI, Starlette, server, client, Pydantic/core, msgspec and Licanius versions; document worker count, concurrency, timeouts, keep-alive, HTTP configuration and hardware. Do not use only direct validator calls or in-process ASGI transport to substitute for this protocol.
- POST identical pre-encoded JSON batches and return an identical small acknowledgment; GET identical prebuilt lists of dictionaries and return fully validated JSON arrays. Include 100, 10K, 100K and 500K rows, fixed-width numeric/boolean rules, and the required nested workloads above; record any peer-specific unsupported shapes or semantic differences. Test valid, sparse-invalid, all-invalid, malformed/oversized requests and responses with extra fields. Include duplicate JSON keys and chunked request bodies with no Content-Length; record decoded-object duplicate behavior and raw-route duplicate rejection and verify byte limits are enforced while receiving, before complete buffering. Compare status codes, acceptance, output values and error disclosure; ensure no invalid response data is sent.
- Compare Licanius bulk annotations with FastAPI's normal strict `list[BaseModel]` and `list[TypedDict]` request/response paths and an idiomatic msgspec endpoint using typed strict JSON decoding on input and strict validation/conversion of prebuilt data followed by JSON encoding on output. An encoder-only or already-validated shortcut is a separate non-equivalent case. Include strict guards where needed or label semantic gaps; disclose bounded vs fail-fast/all-error diagnostics, and no claim of full framework replacement.
- Repeat with opt-in text coercion, including fully string-valued, sparse conversion and already-typed inputs, comparing equivalent lax Pydantic and msgspec paths. Benchmark direct raw JSON request parsing and fused response serialization as distinct routes. Verify canonical responses and account for request parsing, output buffers, transport and concurrency separately.
- Time from HTTP request start until the entire response is received; verify semantic equivalence outside the timer. Also isolate validation and serialization stages for diagnosis. Use warmups, fresh server processes and repetitions as defined below. Report isolated latency distributions and concurrent load (throughput, p50/p95/p99, errors, worker and client counts), with payload sizes and configuration. For each concurrent load case, run at least three independent server processes, with a warm-up and at least 30 seconds of measured sustained load per process; collect at least 100 completed requests for p95 and 1,000 for p99 across identically configured runs, explicitly labeling pooled percentiles. Report success, error and timeout counts and their treatment; omit a percentile when its minimum sample count is unmet, including large-payload cases. Isolated calls follow the ordinary repetition policy and do not imply a reliable p99. No artificial network or database work; record actual socket/client overhead rather than extrapolating from validation-only timings.
- Measure server process RSS baseline/peak/high-water (and client RSS separately), native managed workspace, report limits, decoded request and response sizes, and retained output/model allocations. Report JSON parsing, serialization, transport buffering and per-request/concurrent memory outside native budget. Record cold start and limits independently. No claim of zero-copy HTTP or global process memory enforcement.

## Measurement protocol

- Release profile (portable build, opt-level 3, fat LTO or measured alternative), toolchain and wheel hash. No simultaneous benchmark processes. Report CPU, RAM, OS, Python, dependency versions, power/load and configuration. Build variants separate; no isolated optimization claims from multiple simultaneous changes.
- Initialize/commit input pages, import/setup and compile schema before timing for validation-only case. Separately measure cold start, compile, conversion/export if relevant. Timed public calls include report extraction/construction and producer export overhead inside the call. Warm-up separately recorded; at least 3 fresh processes with ≥5 timed repetitions each for release gates, report median, spread (min/max and p90 if enough samples), raw per-call timing. Tiny intervals need batching/calibration without changing semantics.
- Externally sample process RSS at ~1 ms (baseline, peak, delta, OS high-water), distinguish input footprint and total peak. Cross-platform units explicit; may miss transient allocations and count remapped input pages. Zero observed increase ≠ zero allocation. Do not use RSS as hard budget or claim exact allocation from it; include allocator instrumentation where useful.
- Track native managed bytes and category breakdown, report cap, borrowed input size and output costs separately. At fixed schema/cap/workers, managed capacity should not grow with rows for advertised bounded rules. Explicit budget-boundary tests on every release.
- Benchmark equivalent single and combined field constraints with the same accepted values and primary error semantics. Record schema compile time, predicate fusion and scan count, Unicode/text algorithm complexity, input length distributions, compiled pattern/member storage, and incremental workspace. Verify actual performance of reusable aliases against their explicit canonical declarations.
- Ratios use paired median competitor/native times; do not divide zero RSS deltas. Use work-equivalent inputs/semantics, retain exact timing and confidence caveats. State benchmark is synthetic. Record regressions, not just best cases.

## Regression and gate policy

Correctness and memory constraints outrank speed. Compare to prior phase release on the same machine/config and rehearse before claiming final evidence. For hot workloads, a repeatable >15% median regression triggers investigation; define repeats, run again under low load, and document cause or owner-approved tradeoff and affected workloads. Set targets in ROADMAP (especially 0.3); never claim an unrealized target as measured or waive a failed correctness/memory gate. No fixed RSS ceiling from noisy short sampling; use measurable workspace ceilings and review RSS trend and outliers. Performance claims for current release require fresh measurements on that release's actual artifacts; historical results are hypotheses/evidence for planning only.

Save per-case JSON/CSV, command, lockfiles, hardware metadata, exact rule semantics, reports, build hash and commit in immutable release evidence. Large artifacts may be attached to a release/CI artifact with SHA-256 and an index; never commit generated datasets. The local harness records these fields; dedicated release evidence must also identify its frozen source commit and exact artifact under test. Earlier prototype results remain separately identified in [research evidence](RESEARCH.md).
