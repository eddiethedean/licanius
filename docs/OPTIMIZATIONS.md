---
tags:
  - Archive
search:
  boost: 0.25
---

# Prototype optimization inventory and implementation plan

The early phases describe shipped optimizations. Later sections cover scheduled work and proposal evidence. This is the detailed crosswalk from the experimental Native Validator v0.1–v0.3 and Licanius v0.4–v0.6 source, their optimization studies and measured package builds to the release roadmap. The [roadmap](../ROADMAP.md) is authoritative; these items refine its gates, rather than importing prototype code or marking gates complete. Thresholds and struct sizes below are experimental reference points, not production constants or API guarantees.

## Why this matters

The matched 2026-11-30 local run compared a newly built phase 0.1 wheel (`main` at `dbfe3bd`, version `0.0.0.dev0`) and the v0.6 portable release wheel on the same macOS ARM64 host, CPython 3.11.14, PyArrow 23.0.1, three fresh processes/configuration, two warmups and five measured calls, cap 100. Each call checked the exact count and ordered failing row/field positions; the prototype's generic `range` label differs from the production `lower_bound` label.

| Workload | 0.1 serial ms | POC 1 worker ms | POC 4 requested ms |
|---|---:|---:|---:|
| 10K valid | 0.106 | 0.00850 | 0.00863 |
| 1M all invalid | 11.216 | 0.375 | 0.217 |
| 1M sparse nullable | 10.748 | 0.392 | 0.201 |
| 5M valid | 54.544 | 1.784 | 0.729 |

Additional local controlled runs found that cap 0 left the 5M gap essentially unchanged (54.869 ms vs 1.786 ms), and forcing the prototype's portable UInt64 fallback instead of explicit NEON measured 1.808 ms at one worker. Empty-table medians were 2.791 and 2.438 microseconds. These observations support prioritizing typed contiguous scanning and eliminating per-cell dispatch, rather than attributing the entire gap to report construction, the Python boundary, hardware-specific intrinsics or parallelism. The fallback can still be compiler-vectorized; these are not isolated CPU-instruction measurements. Managed capacities (different accounting contracts) were 56,224 B vs 5,152 B at cap 100, and 624 B vs 352 B at cap 0; sampled RSS deltas were similar. Phase 0.1's separate bounded schema-report scratch accounts for 54,264 B at cap 100. Omitting that functionality would not be a comparable optimization. No release gate is certified by these runs. Raw original and ablation records are under `docs/releases/optimization-research/`.

### Phase 0.2 optimization follow-up (2026-12-01)

The optimized build implements range-only native-width count kernels, count-first tile sampling, offset-aware valid-span traversal, bit-packed Bool counts, and single-pass Python value validation with compact code slots and separate bounded extra-name storage. Strict/coercing/report/output routes dispatch once; successful numeric parses avoid a second lexical scan, while failures/nonfinite results preserve grammar checks. The [local before/after comparison](PERFORMANCE.md#first-optimization-beforeafter-and-v06-prototype-comparison-historical) measures the 5M serial Arrow workload at 43.783 ms before and 1.741 ms after, versus the POC at 1.758 ms; row memory decreases from 56,160 to 32,356 bytes at four fields and cap 100. Python row latency gains were modest, and the prototype remains ahead. These are measured combined changes; do not infer standalone optimization contributions. Arrow schema mismatch scratch remains reserved for its richer report/pre-export budget guarantee. Full bitmap-density tuning, explicit SIMD, parallel scheduling, and optional parser caches remain later work.

### Same-ABI follow-up

Prepared range-only Python scalar rules now use native widths and precomputed bounds; exact schema-owned key identity bypasses decoding on ordered and reordered narrow dictionaries, and wide fallback uses a schema-owned hash map. Dense canonical output is built once after complete row validation using original keys; sparse output still uses copy/update. Adaptive bitmap processing chooses clustered valid spans or fragmented valid-bit words, and skips unconstrained integral payloads. No user values are retained or interned. In the [same-ABI comparison](PERFORMANCE.md#same-abi-prototype-comparison-before-gap-follow-up), the optimized build was faster in 15 of 21 local serial POC workloads and within about 12% in the remaining six. The POC’s original CPython-specific build is separately shown and remains faster for some row workloads. Keep the stable ABI release target unchanged; parallelism, explicit SIMD and optional token caching remain later gate work.

### Remaining-gap follow-up

Implemented tuple transport for native validation samples (public frozen issues unchanged), an exact successful matching-schema fast path with unchanged mismatch fallback and reservation, per-call adaptive schema-key identity lookup for wide reordered input, and safe valid-only mixed-word counting with strided alternating masks. The [staged evidence](PERFORMANCE.md#remaining-gap-investigation-and-production-follow-up) measures the wide empty Arrow case ~73% lower latency, shared reversed wide keys ~40% lower, fragmented 50%-null Arrow ~20% lower, and dense-invalid Arrow ~5% lower relative to the previous production build. Runtime-created keys and clustered masks were effectively unchanged; small Arrow public-call overhead remains. Keep the portable 1024 tile; explicit SIMD and parallelism remain later work.

## 0.1 — already-present foundations

| Technique | Status / invariant to retain |
|---|---|
| Portable `opt-level=3`, fat LTO, one codegen unit, stripped debug symbols; Rust/PyO3 native execution | Present; keep as build baseline. |
| Immutable compiled schemas and combined numeric bounds; no model reconstruction or implicit cast | Present; use as basis for typed execution plans. |
| Borrowed CPU Arrow array/stream buffers, physical representation and alignment preflight, address/offset identity, per-batch release | Present in 0.1 design/implementation; ownership evidence remains a release gate. Retain zero-copy checks on all new layouts and avoid copying non-byte-aligned bitmaps. |
| Fallible bounded reservations with checked counts, exact report prefix, cap zero, no N-sized masks, one-pass consumption | Present; never remove budget or error semantics to gain speed. |

The released 0.1 reference stays serial and row-wise. The following phase adds a production optimized serial path while keeping a separate straightforward reference for all later parity tests.

## 0.2 — portable serial and Python row foundations

Gate **2H**, in addition to 2A–2G. The [0.2 phase plan](phases/0.2.md#6-portable-execution-ownership-and-memory) fixes the initial algorithms, cache lifecycle and accounting modes; the [benchmark matrix](PERFORMANCE.md#phase-02-performance-and-memory-gates) specifies evidence:

| Prototype implementation | Production plan |
|---|---|
| v0.2+ typed contiguous scans (`process`, `Column`, `scan_numeric`); one downcast per field/batch, direct typed slices | Move type dispatch, bound extraction, null policy and compatible constraint preparation out of the cell loop. Read each column sequentially; operate on borrowed typed slices and select monomorphized kernels. Support exact lower/upper/nonfinite/null codes absent in the prototype's coarser diagnostics. No unchecked narrowing or unsafe indexing shortcut. |
| Count reduction separate from detail construction; direct count-only path, bounded prefix | Use a typed count loop and a single cap-sized ordered accumulator initially; later-column candidates can displace later-row samples, without a dataset-sized mask. Avoid constructing any detail for cap zero. Count every failing cell even after cap fills. 0.3 refines this with adaptive tiled sampling. |
| Row counts and capacity preflight before native traversal | Prove total rows/cells and index arithmetic with checked batch/partition bounds; keep overflow rejection and fallible reservations. Avoid per-cell dynamic allocation or metadata checking. Exact report generation remains bounded. |
| v0.3+ one traversal of exact dict entries, reusable per-field code/presence slots, direct ordered report writes | No separate full key pass followed by a field lookup pass; use exact key type tests and schema-position fast path with verified string content, then linear lookup for small schemas and immutable compiled field-to-index mapping for wider schemas (prototype threshold >8). No private dict layout, arbitrary equality callbacks or interning user keys. Reuse one schema-width scratch array, initialized to missing each row, and emit only once in schema order. |
| v0.6 compile-time separate strict/coerce and report/output paths | Use specialized execution paths (generic constants or equivalent) so strict input avoids parser work, report-only never boxes or constructs rows, and already exact values stay on strict fast path. Retain prototype's lazy copy-on-write: no output/list copy until first conversion, preserve unchanged row and value identities, drop partial normalized output on failure while continuing exact validation. Use released construction behavior as the regression baseline. |
| v0.6 bounded compiled-schema cache (128 in experimental Python LRU), prebuilt field keys | Cache one immutable compiled schema and lookup metadata per concrete model class, with explicit `clear_schema_cache()` and no user-data retention. Measure repeated/cold compilation and narrow/wide schemas; choose a measured threshold. |
| New gap: 0.1 separate schema compatibility scratch dominates cap-100 managed bytes | Investigate compact mismatch records, reuse or lazy allocation without changing exact metadata reports, text/name bounds, memory-budget preflight, or producer behavior on insufficient budgets. If budget must conservatively reserve even when no mismatch occurs, report reserved vs actually used separately; do not compare unlike accounting as RAM saved. |

Measure single-worker full public calls against the installed 0.1 baseline and independent oracle on valid, all-invalid, sparse, null and mixed data; use 0/1/100 caps and empty/10K/1M/5M rows, 1/3/11+ fields, slice/chunk tests, reordered/hostile keys, small/wide row shapes, and budget exact/short. Record the first portable improvement as an independently benchmarked milestone. Use the complete prototype diagnostic contract only for research comparison, not as production semantic reference.

## 0.3 — specialized kernels, parallelism and build tuning

Gates **3A–3G**. Carry the published 0.2 foundation forward and keep the scalar reference available. The [detailed 0.3 plan](phases/0.3.md) fixes call-owned worker lifetime, pre-export reservation, cap policy, runtime dispatch metadata and summary semantics before implementation.

| Prototype implementation / study | Production plan |
|---|---|
| Full-domain integer and bit-packed Bool validity-only shortcut, one-sided and two-sided range specialization | Select kernel once by rule shape. Use native-width reductions and wrapping subtraction for equivalent ordered inclusive integer intervals (including signed extrema); normalize exclusive bounds only when representably equivalent. Full-domain finite float still scans; ordered comparisons reject NaN/inf and keep primary diagnostics. Eq/Ne/MultipleOf may require different kernels; skip only when the rule is provably vacuous. |
| No-null branchless typed reductions; LLVM-generated vectorization plus explicit runtime UInt64 NEON/AVX2/AVX-512 count kernels | Use safe typed contiguous iteration and inspect compiler output; dispatch once per kernel/partition, keep portable fallback and scalar tail, no fast-math. Explicit intrinsics only after native hardware parity and measured benefit over portable auto-vectorization; test alignment/offsets and every tail, report actual selected `simd_backends` in evidence. |
| Adaptive validity words, offset-aware `bit_chunks`, full word reductions, all-null popcount/skip, sparse set-bit walk and dense predicate mask | Use existing Arrow word iteration (no allocating bit slice) and mask partial words. Prototype 64-bit words and sparse threshold ≤16 valid bits; tune rather than hardcode. Suppress numeric errors for null payloads, require initialized buffer invariants before mixed-word numeric reads or use valid-only traversal. |
| Tile count/sample (prototype 1024 elements) | Count each tile first, inspect only failing tiles that may improve global prefix, count remainder without sample checks once cap saturated. Probe 256/1024/4096 and alternative small register/stack masks, popcount/trailing zeros or bounded narrow-lane counters only if measured and overflow-safe. Keep count-only direct path; include late single failure and interleaved failures in later columns. |
| Small report bounded max-heap per partition with preallocated storage; ordered in-place heap sort and prefix merge | Reuse buffers across batches and avoid duplicate staging/weighting. Preserve global row/field order, exact count and cap; account all worker-local capacities. Use measured alternatives if faster. |
| Work-aware scheduling (`work_bytes`, `process`), disjoint contiguous row partitions, lazy Rayon and GIL detach | Estimate actual scanned bytes, validity and rules, not just rows/fields. Prototype used <4096 rows serial and ~256 KiB per worker; measure crossover and bandwidth plateau on 1/2/4/6/8/12 workers. Lazy pool per call reused across stream batches; avoid unnecessary pool launches on tiny/metadata-only batches. Detach only owned native work, not Python object access. Report requested/effective workers and configuration. |
| Optional single-config persistent pool and explicit release | Research-only in 0.3 unless separately reviewed after measuring call-owned execution. If promoted later, bound to at most one configuration, retain independent ownership for in-flight calls, support safe replacement and explicit release; document spawn/fork and stacks/runtime outside managed budget. |
| Portable release, host-native tuning and trained PGO experiments from v0.2 | Keep portable release profile; profile whole installed extension, inspect LLVM vectorization/assembly; compare staged optimizations and equivalent streaming memory read bandwidth. Local host-native or compiler-matched PGO builds are separate research artifacts with representative independent training/measurement datasets, nonempty profiles and hashes. Never publish host-native generic-tag wheels. Do not make PGO a release default without reproducible wins across workloads/targets. |

Test all steps individually against the independently downloaded 0.2.0 baseline as well as the combined build, including diagnostic caps and null density, varied bit offsets, field widths/constraint shapes, short streams of tiny chunks, cold/warm pools, and 100M rows where practical. Keep 3C's preregistered comparator and target; measure worker plateau separately. Research-only candidates: manual prefetch, cache-line padding, ELF BOLT on profiled Linux, and ISA-specific failure masks for other widths; promote only with an ADR and evidence, not as presumed wins.

The [candidate's isolated comparisons](releases/phase-0.3-candidate.md#isolated-kernel-comparisons) cover the 256/1024/4096 tile sizes, alternative bitmap traversal, full-domain scanning, split integer bounds and linear prefix search. They support retaining the 1024-element tile, adaptive validity handling and binary prefix search. Explicit NEON and portable timings overlapped on the ARM64 host. The [installed-wheel AVX2 tests](releases/phase-0.3-candidate.md#acceptance-and-verification) establish x86-64 correctness and backend selection while the throughput comparison remains open.

## 0.4 — encoded layouts and large reports

See the [0.4 plan](phases/0.4.md) and [benchmark protocol](phases/0.4.md#6-benchmark-protocol) for gates **4A–4E**.

- Run-end: preflight exact physical types, alignment/offset identity and run structure; locate the first touched run once, clip to logical slices/partition edges and weight count by clipped run length. Sample at most the remaining prefix quota without logical expansion. Estimate work by physical run count; repeated value checks across partition boundaries are permitted when bounded/correct.
- Dictionaries: check the key validity and bounds before lookup. Fill dense or direct-mapped outcome entries only for referenced keys. Verify the full key on a hit and use the scalar predicate on collisions. Reuse fixed worker cache capacity across fields and batches with entries reset at each scope boundary. Compare the prototype's 64-entry capacities with an uncached control and measure the effect of key validity and cardinality.
- Adaptive large-report quota: the prototype switches at K≥4096. Start from one capacity `K` for the whole call. For each batch let `R` be the remaining prefix quota. Compute exact partition counts, then assign each partition `min(count[i], max(0, R - sum(count[j] for j<i)))` with checked arithmetic. Fill only contributing partitions into disjoint slices, including for mixed storage. Keep compact samples, reuse reserved storage and measure the crossover. For short sources, distinguish reserved capacity from populated details and sampled RSS.
- The [catch-up run](releases/0.4.0.md#prototype-performance-catch-up) measures typed key scans, bounded live-span preflight, and the narrow dense flat fill. Arrow issue rendering reuses schema-owned bounded field names and call-local diagnostic labels. The Python bridge initializes frozen issue slots directly from checked native tuples. Larger dictionaries with non-null Float64 values use prepared range endpoints on cache misses. The [final path comparison](releases/0.4.0.md#prepared-float64-and-issue-materialization) measures both changes. Python object allocation remains separate from managed workspace.
- Test all primitive types, index widths, sliced runs, cache capacity ±1, collisions/repeated/unreferenced keys, malformed safe fixtures, null precedence, different partitions, caps 0/1/100/4096/100K/1M and small/big input. Demonstrate no expansion and exact ordered code parity. Measure encoded vs flat on matching logical values, including slower cases.

## 0.6 — native flat JSON

Gates 6A–6B build on shipped scalar conversion. Evaluate bounded, schema-aware token parsing and borrowing unescaped strings where practical. Preserve exact raw numeric lexemes and bounded temporary unescaping. Verify full-token error precedence and exact float bits with the independent oracle. Keep report-only calls free of Python row materialization. Separate token parsing, field dispatch, report construction and returned output costs in measurements. Evaluate alternative parsers, SIMD or PGO when a measured bottleneck warrants it.

## 0.9 — explicit Arrow text conversion

Gates 9A–9C apply the shared scalar grammars to borrowed Arrow offsets, values and validity buffers. Verify worker and budget parity. Measure report-only checks and explicit typed output separately on prepared inputs. Record input or output copies and attribute normalization buffers separately from managed scratch. [Phase 0.9 benchmark protocol](phases/0.9.md#6-primary-benchmark-and-controls)

## Research beyond the prototype

For native CSV in 0.21, see [validation and filtering measurements](BENCHMARKS.md#csv-validation-and-filtering). The [coercion cache](https://github.com/eddiethedean/licanius/issues/87), [FastAPI adapter](https://github.com/eddiethedean/licanius/issues/89) and [fused HTTP JSON routes](https://github.com/eddiethedean/licanius/issues/90) are tracked as issues. The [research ledger](RESEARCH.md) preserves the prototype measurements and their limits. Other research includes trusted immutable dataset/Parquet proof-based skipping, an additional NumPy/PEP 3118 adapter, free-threaded Python object parallelism, worker autotuning, prefetch, GPU and other devices.

## Source crosswalk

The local research projects contain `native-validator-v0.2/README.md` and `benchmarks/PROFILE.md` (typed reductions, PGO and pool); `native-validator-optimization-research/README.md` (bitmap/tiles/kernel study); `native-validator-v0.3/README.md` and `benchmarks/MEASUREMENTS.md` (adaptive kernels, encoded, global quotas and row lookup); `licanius-v0.4/python/licanius/fastapi.py` (bulk adapter); `licanius-coercion-optimization-research/RESEARCH.md` (parser and allocation studies); `licanius-v0.6/src/lib.rs`, `src/simd.rs`, `src/text_io.rs`, `python/licanius/__init__.py`, `python/licanius/fastapi.py` and `scripts/build_pgo.sh` (latest implementation and build strategy). Historical timings and caveats are in [the research ledger](RESEARCH.md). Each planned technique needs a clean-project implementation, code review, independent oracle and installed-wheel performance evidence before claiming a benefit in a release.
