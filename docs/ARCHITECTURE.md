# Architecture and implementation

This document describes Licanius 0.5.0. See the [API reference](API.md) for public behavior, the [refactor record](REFACTORING.md) for source changes, and the [0.2.0 release record](releases/0.2.0.md) for earlier evidence.

## Layer boundaries

```text
Python API: declarations, compile/cache, public errors, immutable reports
       |
       v
PyO3 adapter: schema translation, workspace preflight, exception boundary
       |                                    |
       v                                    v
Arrow C Data/Stream ownership       Exact Python dictionary traversal
       |                                    | strict or explicit conversion
       v                                    v
Rust core: typed Arrow scans        Native scalar checks and optional output
       |                                    |
       +---------- checked counts ----------+
                         |
                         v
              Deterministic bounded prefix
                         |
                         v
              Python report / requested output
```

The core crate is Python-independent and owns scalar descriptors, compiled numeric and variable-width rules, typed flat and encoded Arrow scans, checked counters, bounded report samples and workspace planning. The PyO3 crate owns Arrow C Data/Stream capsule transfer, exact Python dictionary validation, scalar coercion, copy-on-write normalized output and error mapping. The Python package compiles ordered declarations, aliases, nullability, constraints and external names, caches immutable schemas by model class, and adapts native reports. It has no PyArrow or Polars runtime dependency. Arrow Rust array/buffer/schema crates are pinned in `Cargo.lock`. A pinned, call-owned Rayon executor handles adaptive Arrow partitioning. The [0.2 phase plan](phases/0.2.md) records implementation details.

The planned 0.7 compiler will build immutable fixed-schema struct/list descriptors from reusable ValidationModel and supported TypedDict declarations. Share compiled acyclic child schemas, resolve forward annotations once, and retain local alias/nullability/constraint metadata at each reference. Reject unresolved or recursive schema graphs. Use the same descriptors for Arrow and exact Python nested values; maintain bounded depth-first traversal state, typed path segments and checked counters per worker. Null/invalid parents suppress inaccessible descendants; a valid container with a failed length rule still validates accessible children. Track active ancestors only for Python object cycles and allow shared acyclic subobjects. Strict/report-only leaves and containers remain untouched; explicit Python normalization reuses unchanged subtrees and copies modified ancestor paths. Account output separately.

The Python schema compiler normalizes supported familiar Python annotations to canonical Licanius descriptors before passing them to Rust. Alias normalization happens once at compilation, preserves constraints and nullability, and is independent of the input producer. Native planning and execution use the same descriptors and kernels as explicit types, with no alias-specific hot loops or inferred casts. The phased mapping is defined in [the validation contract](CONTRACT.md#python-annotation-mappings).

## Current and planned modules

| Location | Responsibility |
|---|---|
| crates/licanius-core/src/lib.rs | Core crate exports |
| crates/licanius-core/src/schema.rs and numeric.rs | Immutable primitive schema, shared preparation of representable ranges, and canonical numeric checks |
| crates/licanius-core/src/scalar_rules.rs, pattern.rs and formats.rs | Compiled membership, text and binary predicates, bounded regex search, and offline format checks |
| crates/licanius-core/src/arrow_kernels.rs and execution.rs | Typed Arrow batch scans, scheduling, joined batch-local scans, and ordered partition reduction |
| crates/licanius-core/src/encoded.rs | Dictionary outcomes, weighted run traversal, and ordered large-report fill |
| crates/licanius-core/src/report.rs and summary.rs | Checked counts, ordered bounded samples and summaries, and diagnostic text |
| crates/licanius-core/src/workspace.rs | Checked workspace formulas and accounting for reserved capacities |
| crates/licanius-core/src/schema_match.rs | Arrow metadata compatibility and bounded explanations |
| crates/licanius-core/src/simd.rs | Runtime feature detection and contiguous UInt64 reducers |
| crates/licanius-python/src/lib.rs | PyO3 entry points and translation of compiled schema declarations |
| crates/licanius-python/src/arrow/ | Arrow metadata preflight, capsule ownership, and one-batch-at-a-time execution |
| crates/licanius-python/src/rows/ | Serial row traversal, strict scalar checks and coercion, bounded row diagnostics, and copy-on-write output |
| crates/licanius-python/src/protocol.rs, errors.rs, and reports.rs | Protocol discovery and translation of typed native failures and reports |
| python/licanius/__init__.py | Public schema methods, declarations, reports, and exceptions with stable source and pickle identities |
| python/licanius/_compiler.py | Ordered, strict annotation compilation |
| python/licanius/_schema_cache.py | Weak identity-based schema caching |
| python/licanius/_bridge.py | Option checks and conversion of native results and exceptions |
| python/licanius/_results.py | Restoration of saved reports |
| crates/licanius-core/src/text (0.6+) | bounded JSON/CSV readers; Arrow string adapters in 0.10 share coercion kernels |
| tests | Installed-wheel integration and Rust unit tests; independent row/coercion and Arrow oracles |
| benchmarks | Synthetic Arrow and Python peer/optimization benchmarks; measured evidence and limitations in the release record |

0.2.0 supports all eleven fixed-width numeric/Boolean descriptors, strict CPU Arrow and exact Python dictionary validation, explicit Python scalar coercion, capped deterministic diagnostics and mode-specific matching-input workspace estimates. Only the explicit normalized output operation can reconstruct changed dictionaries. Phase 0.3 adds parallel Arrow partitions and optional failure summaries on both validation paths.

## Ownership and FFI

For 0.1 consume CPU exports with no requested schema, prefer stream if both supported methods exist, and never retry a failed export through a different path. Metadata checks use already available schema-only exports. The implementation uses Arrow PyCapsule / C Data and C Stream imports through Arrow Rust APIs. Rust buffer identity is tested at the C Data import boundary; installed-wheel tests check source nonmutation, producer buffer release and that reports do not retain the producer. See the phase release record for the tested platform matrix and scope of the ownership evidence. Never accept raw integer addresses. Arrow conforming native producers remain a trust boundary, not a security sandbox. Arbitrary malicious native pointers cannot be safely made trustworthy by Python validation; test malformed metadata only through safely allocated fixtures. No unchecked buffer arithmetic, no reading past initialized storage, no unsafe casts without documented alignment/length/offset/lifetime invariants.

The producer and caller must keep all value, validity, offset and child buffers stable for the entire import and validation call, including while native workers run without the GIL. Holding an owner alive is insufficient to exclude another writable alias. Validate protocol and supported metadata at import; arbitrary capsule exports do not prove absence of writers. A caller using shared writable backing (for example, a NumPy-backed Arrow array) must prevent writes through all aliases until the call returns, using an application lock or exclusive ownership. Reject unsupported exporters or representations explicitly; do not silently copy to make concurrent mutation safe. Test supported shared backing with synchronized access; do not deliberately race Rust reads against native writes.

No zero-copy claim for conversions performed in the producer. Compare underlying buffer identity through supported exporters, check nonmutation and explain that input is retained/owned only as long as required. Avoid `to_arrow()` / `to_pandas()` implicit fallback; explicit unsupported error rather than copying secretly. In 0.1, finite conforming streams are consumed to observed exhaustion, one batch at a time; old batches are released before pulling subsequent ones where possible. No unbounded prefetch. 0.2 enforces optional streaming limits with one end-of-input probe at the configured bound, as specified in [the contract](CONTRACT.md#02-streaming-limits).

Arrow C Stream error text is read and copied within a fixed byte limit. The native exception and its Python wrapper retain at most 1,024 UTF-8 bytes of message text each.

The 0.4 array and stream adapters share a raw batch preflight that checks the structure, spans, alignment and encoded invariants required by Arrow Rust's import. Column validity goes through to the scalar rules. Raw dictionary value schemas and REE child schemas are checked for extension markers before type conversion. A limit probe releases the raw Arrow array without importing its buffers.

## Memory design

Track capped diagnostic descriptors and bounded rendered name/path text, worker-local counters and buffers, schema/batch metadata, cache, and rule algorithm scratch as distinct categories. Reserve fallibly using overflow-safe formulas. Separate compile-time allocations, per-call managed capacities, borrowed external buffers, producer/export overhead, allocator/task stacks and Python output objects. A budget is per call, not a process limit. Define checked maximum counts and offsets; use integer widths that cannot silently overflow.

Each native Arrow run borrows one compiled schema and reports its own checked workspace reservation. It checks every batch's ordered names and physical types before scanning. A failed batch ends the run and prevents a partial report.
 
The 0.4 execution path uses bounded partition-local samples at small caps. The large-cap path counts failures per contiguous partition and records the earliest potentially failing span per field. Per-field cursors skip clean spans and fill one call-wide sample buffer in row-major order. Dictionary outcome caches are bounded per worker and reused across fields. A run-end scan counts one scalar outcome per clipped run and emits only retained detail indices. Count-only calls keep the same exact totals. [Phase 0.4 plan](phases/0.4.md)

Coercion uses target-native temporary scalars and the same bounded report/workspace machinery for report-only calls. Explicit normalization is allowed to allocate requested output; reuse unchanged Python rows where possible and keep input immutable. Track cache capacities, text/record parser scratch and worker-local buffers in the managed reservation when controlled by Licanius, disclose third-party parser allocations and normalized/serialized output separately, and enforce documented output and record limits. An unsuccessful materializing call never returns a partial normalized dataset.

## Dispatch and data paths

The 0.1 row-wise scan is the straightforward reference. 0.2 implements a portable typed column engine with type/rule dispatch outside the hot loop, count reductions separated from bounded ordered sampling, and a matching-schema fast path without weakening pre-export budget checks. In 0.3 specialize full-domain, one-sided and two-sided bounds and finite floats, adaptive bitmap words and tiles, per-partition bounded samples and lazy workers. Null bitmap handling must respect bit offsets, all valid/null/mixed chunks and suppress null payload values. Tile sample when it can improve prefix; continue count through all data. SIMD loads use complete initialized in-bounds vectors and scalar remainder; parity with scalar on every architecture; portable builds use runtime detection, never unsafe fast-math. Adaptive worker planning based on real touched bytes/chunks, threshold measured against spawn overhead. Phase 0.3 workers are call-owned, partition one imported batch by contiguous row ranges, join before releasing owners, and never call Python while scanning. The [phase plan](phases/0.3.md#5-execution-planner-and-ownership) fixes pre-export reservation and optional grouped failure counters. In 0.4 use physical run/key work estimates, bounded dense/direct-mapped dictionary tables and global report quotas. See [the optimization inventory](OPTIMIZATIONS.md) for the implementation detail and evidence gates.

Row model validates existing exact dicts in one traversal, with schema-width reusable presence/code scratch, verified positional lookup and compiled small/wide fallback. Specialize strict and report-only paths to avoid conversion or boxing work. Bound retained compiled schemas and key metadata; Python object path retains GIL and does not promise parallelism. No dynamic Python callbacks on hot native buffers.

From 0.2, compile optional coercion policies alongside strict schemas and route exact strings through a shared target-specific native parser. Keep the strict fast path and apply target validation immediately after scalar conversion. 0.2 already uses verified schema-key lookup, native scalar parsing and copy-on-write changed-row construction; 0.6 will investigate further text optimizations and adaptive bounded caches. In 0.6 feed bounded JSON/CSV token buffers into these same parsers; in 0.10 add borrowed Arrow UTF-8 buffers; parallelize only owned/borrowed native data whose lifetime is guaranteed. Explicit native output adapters produce typed values directly without an intermediate Python tree. In 0.8 introduce the FastAPI decoded-object adapter with nested schema references; in 0.9 reuse conversion and validation for direct raw JSON requests and fused JSON response serialization of supported nested shapes, keeping transport/serialization separate from the report contract. See [the coercion contract](CONTRACT.md#optional-coercion).

Upstream: [Arrow Columnar Format](https://arrow.apache.org/docs/format/Columnar.html), [PyO3](https://pyo3.rs/v0.29.0/), [maturin](https://www.maturin.rs/distribution.html).
