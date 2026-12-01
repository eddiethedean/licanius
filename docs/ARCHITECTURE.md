# Architecture and implementation

This document describes the current 0.1 implementation and planned extensions. The current implementation remains unreleased and its cross-platform and ownership gates are not all closed.

## Layer boundaries

```text
Python API: schema declarations, compile(), public errors and immutable reports
       | PyO3 adapter: schema translation, capsule ownership, GIL/exception boundary
       v
Rust core: immutable compiled schema + validated batch views
       | planner: workspace preflight, typed kernel selection, partition scheduling
       v
Scalar reference / optimized kernels      ordered report accumulator
       | read existing Arrow values          | exact counter + bounded prefix
       +-------------------------------------+
       | report values; explicit conversion output only when requested
       v
Python report adapter
```

The current core crate is Python-independent and owns primitive descriptors, the serial scalar scan, checked counters, bounded report samples and the workspace planner. The PyO3 crate owns Arrow C Data/Stream capsule transfer and error mapping. The Python package compiles ordered declarations, aliases, nullability and numeric bounds. It has no PyArrow or Polars runtime dependency. Arrow Rust array/schema crates are pinned in `Cargo.lock` with the FFI feature enabled; Rayon is not included. Implementation details and remaining verification are tracked in the [0.1 phase plan](phases/0.1.md).

In 0.7 the compiler builds immutable fixed-schema struct/list descriptors from reusable ValidationModel and supported TypedDict declarations. Share compiled acyclic child schemas, resolve forward annotations once, and retain local alias/nullability/constraint metadata at each reference. Reject unresolved or recursive schema graphs. Use the same descriptors for Arrow and exact Python nested values; maintain bounded depth-first traversal state, typed path segments and checked counters per worker. Null/invalid parents suppress inaccessible descendants; a valid container with a failed length rule still validates accessible children. Track active ancestors only for Python object cycles and allow shared acyclic subobjects. Strict/report-only leaves and containers remain untouched; explicit Python normalization reuses unchanged subtrees and copies modified ancestor paths. Account output separately.

The Python schema compiler normalizes supported familiar Python annotations to canonical Licanius descriptors before passing them to Rust. Alias normalization happens once at compilation, preserves constraints and nullability, and is independent of the input producer. Native planning and execution use the same descriptors and kernels as explicit types, with no alias-specific hot loops or inferred casts. The phased mapping is defined in [the validation contract](CONTRACT.md#python-annotation-mappings).

## Current and planned modules

| Location | Responsibility |
|---|---|
| crates/licanius-core/src/lib.rs | current primitive schema, numeric rule compilation, Arrow batch scan, bounded report and workspace plan |
| crates/licanius-python/src/lib.rs | current PyO3 receiver/exports, Python errors, Arrow capsule ownership boundary |
| python/licanius | current declarative API, type aliases, immutable reports and estimates |
| crates/licanius-core/src/schema (future split) | expanded immutable fields, rules, type descriptors, storage metadata |
| crates/licanius-core/src/validation (future split) | reference and optimized kernels |
| crates/licanius-core/src/coercion (0.2+) | canonical scalar text/numeric conversion and checked target rules |
| crates/licanius-core/src/text (0.6+) | bounded JSON/CSV readers; Arrow string adapters in 0.10 share coercion kernels |
| crates/licanius-core/src/report | checked counts, ordered bounded samples, record layout |
| crates/licanius-core/src/workspace | capacity calculations, reservations, accounting |
| crates/licanius-core/src/arrow | approved owned Arrow batch views and physical storage adapters |
| tests | current installed-wheel integration and Rust unit tests; expanded fault/oracle gates remain in progress |
| benchmarks | current synthetic PyArrow/Polars comparison harness; larger release evidence remains pending |

The first implementation supports CPU `UInt8`, `UInt64` and `Float64` Arrow fields, single-worker validation, exact error counts, capped deterministic diagnostics and exact matching-input workspace estimates. It does not validate Python dicts, coerce or reconstruct values, support nested/encoded Arrow, or claim parallel performance.

## Ownership and FFI

For 0.1 consume CPU exports with no requested schema, prefer stream if both supported methods exist, and never retry a failed export through a different path. Metadata checks use already available schema-only exports. The implementation uses Arrow PyCapsule / C Data and C Stream imports through Arrow Rust APIs. Rust buffer identity is tested at the C Data import boundary; installed-wheel tests check source nonmutation, producer buffer release and that reports do not retain the producer. These checks do not replace the outstanding cross-platform callback/lifetime review. Never accept raw integer addresses. Arrow conforming native producers remain a trust boundary, not a security sandbox. Arbitrary malicious native pointers cannot be safely made trustworthy by Python validation; test malformed metadata only through safely allocated fixtures. No unchecked buffer arithmetic, no reading past initialized storage, no unsafe casts without documented alignment/length/offset/lifetime invariants.

The producer and caller must keep all value, validity, offset and child buffers stable for the entire import and validation call, including while native workers run without the GIL. Holding an owner alive is insufficient to exclude another writable alias. Validate protocol and supported metadata at import; arbitrary capsule exports do not prove absence of writers. A caller using shared writable backing (for example, a NumPy-backed Arrow array) must prevent writes through all aliases until the call returns, using an application lock or exclusive ownership. Reject unsupported exporters or representations explicitly; do not silently copy to make concurrent mutation safe. Test supported shared backing with synchronized access; do not deliberately race Rust reads against native writes.

No zero-copy claim for conversions performed in the producer. Compare underlying buffer identity through supported exporters, check nonmutation and explain that input is retained/owned only as long as required. Avoid `to_arrow()` / `to_pandas()` implicit fallback; explicit unsupported error rather than copying secretly. In 0.1, finite conforming streams are consumed to observed exhaustion, one batch at a time; old batches are released before pulling subsequent ones where possible. No unbounded prefetch. In phase 0.2, enforce optional streaming limits with one end-of-input probe at the configured bound, as specified in [the contract](CONTRACT.md#02-streaming-limits).

## Memory design

Track capped diagnostic descriptors and bounded rendered name/path text, worker-local counters and buffers, schema/batch metadata, cache, and rule algorithm scratch as distinct categories. Reserve fallibly using overflow-safe formulas. Separate compile-time allocations, per-call managed capacities, borrowed external buffers, producer/export overhead, allocator/task stacks and Python output objects. A budget is per call, not a process limit. Define checked maximum counts and offsets; use integer widths that cannot silently overflow.
 
For small caps, a local bounded strategy may be simpler; global report quotas for large caps must avoid K×W reservations. Retain exact counts even when no details requested. No N-sized boolean masks or materialized intermediate models. Every optimization requires equivalent output and independent benchmark evidence.

Coercion uses target-native temporary scalars and the same bounded report/workspace machinery for report-only calls. Explicit normalization is allowed to allocate requested output; reuse unchanged Python rows where possible and keep input immutable. Track cache capacities, text/record parser scratch and worker-local buffers in the managed reservation when controlled by Licanius, disclose third-party parser allocations and normalized/serialized output separately, and enforce documented output and record limits. An unsuccessful materializing call never returns a partial normalized dataset.

## Dispatch and data paths

The 0.1 row-wise scan is the straightforward reference. In 0.2 add a portable typed column engine, downcasting once per batch/field and moving bound/type selection outside the per-value loop; separate count reductions from bounded ordered sampling. Investigate compact/reusable schema mismatch scratch without weakening pre-export budget checks. In 0.3 specialize full-domain, one-sided and two-sided bounds and finite floats, adaptive bitmap words and tiles, per-partition bounded samples and lazy workers. Null bitmap handling must respect bit offsets, all valid/null/mixed chunks and suppress null payload values. Tile sample when it can improve prefix; continue count through all data. SIMD loads use complete initialized in-bounds vectors and scalar remainder; parity with scalar on every architecture; portable builds use runtime detection, never unsafe fast-math. Adaptive worker planning based on real touched bytes/chunks, threshold measured against spawn overhead. In 0.4 use physical run/key work estimates, bounded dense/direct-mapped dictionary tables and global report quotas. See [the optimization inventory](OPTIMIZATIONS.md) for the implementation detail and evidence gates.

Row model validates existing exact dicts in one traversal, with schema-width reusable presence/code scratch, verified positional lookup and compiled small/wide fallback. Specialize strict and report-only paths to avoid conversion or boxing work. Bound retained compiled schemas and key metadata; Python object path retains GIL and does not promise parallelism. No dynamic Python callbacks on hot native buffers.

From 0.2, compile optional coercion policies alongside strict schemas and route exact strings through a shared target-specific native parser. Keep the strict fast path and apply target validation immediately after scalar conversion. In 0.6, investigate verified schema-order lookup, native-width integer parsing/boxing, adaptive bounded caches and changed-row construction. In 0.6 feed bounded JSON/CSV token buffers into these same parsers; in 0.10 add borrowed Arrow UTF-8 buffers; parallelize only owned/borrowed native data whose lifetime is guaranteed. Explicit native output adapters produce typed values directly without an intermediate Python tree. In 0.8 introduce the FastAPI decoded-object adapter with nested schema references; in 0.9 reuse conversion and validation for direct raw JSON requests and fused JSON response serialization of supported nested shapes, keeping transport/serialization separate from the report contract. See [the coercion contract](CONTRACT.md#optional-coercion).

Upstream: [Arrow Columnar Format](https://arrow.apache.org/docs/format/Columnar.html), [PyO3](https://pyo3.rs/v0.29.0/), [maturin](https://www.maturin.rs/distribution.html).
