# Architecture plan

Design before building; all items below are proposals, not existing functionality.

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

The core crate is Python-independent. Follow the [0.1 implementation plan](phases/0.1.md) for the initial native schema, report/reservation planner, owned views and PyO3 boundary; add them in P01–P07 order. Initially implement a minimal safe scalar oracle and typed array views in Rust. Keep Python bindings isolated; the Python package should not depend on PyArrow or Polars at runtime solely for Arrow ingestion. Arrow Rust crates are introduced in the 0.1 implementation ADR; prefer narrow dependencies and pin a mutually compatible version set. Rayon only enters when parallelism is implemented; do not preload a permanent global pool.

In 0.7 the compiler builds immutable fixed-schema struct/list descriptors from reusable ValidationModel and supported TypedDict declarations. Share compiled acyclic child schemas, resolve forward annotations once, and retain local alias/nullability/constraint metadata at each reference. Reject unresolved or recursive schema graphs. Use the same descriptors for Arrow and exact Python nested values; maintain bounded depth-first traversal state, typed path segments and checked counters per worker. Null/invalid parents suppress inaccessible descendants; a valid container with a failed length rule still validates accessible children. Track active ancestors only for Python object cycles and allow shared acyclic subobjects. Strict/report-only leaves and containers remain untouched; explicit Python normalization reuses unchanged subtrees and copies modified ancestor paths. Account output separately.

The Python schema compiler normalizes supported familiar Python annotations to canonical Licanius descriptors before passing them to Rust. Alias normalization happens once at compilation, preserves constraints and nullability, and is independent of the input producer. Native planning and execution use the same descriptors and kernels as explicit types, with no alias-specific hot loops or inferred casts. The phased mapping is defined in [the validation contract](CONTRACT.md#python-annotation-mappings).

## Planned modules

| Location | Responsibility |
|---|---|
| crates/licanius-core/src/schema | compiled immutable fields, rules, type descriptors, storage metadata |
| crates/licanius-core/src/validation | planner, scalar oracle, optimized kernels |
| crates/licanius-core/src/coercion (0.2+) | canonical scalar text/numeric conversion and checked target rules |
| crates/licanius-core/src/text (0.6+) | bounded JSON/CSV readers; Arrow string adapters in 0.10 share coercion kernels |
| crates/licanius-core/src/report | checked counts, ordered bounded samples, record layout |
| crates/licanius-core/src/workspace | capacity calculations, reservations, accounting |
| crates/licanius-core/src/arrow | approved owned Arrow batch views and physical storage adapters |
| crates/licanius-python/src | PyO3 receiver/exports, Python errors, lifetime boundary |
| python/licanius | Python declarative API, types, immutable report facade |
| tests | integration, independent oracle, FFI lifecycle, package acceptance |
| benchmarks | harness, workload manifest, per-run pinned metadata and raw evidence |

The scaffold intentionally contains no fake modules or implementations: create a module when its phase starts.

## Ownership and FFI

For 0.1 consume CPU exports with no requested schema, prefer stream if both supported methods exist, and never retry a failed export through a different path. Metadata checks use already available schema-only exports. Use [Arrow PyCapsule](https://arrow.apache.org/docs/format/CDataInterface/PyCapsuleInterface.html) / C Data and C Stream interfaces with Arrow Rust ownership APIs. Verify capsule names/protocol and representation before taking ownership. Define exactly-once release/destructor behavior, including move, rejection before/after import, empty arrays, exception, stream early stop and producer lifetime. Never accept raw integer addresses. Arrow conforming native producers remain a trust boundary, not a security sandbox. Arbitrary malicious native pointers cannot be safely made trustworthy by Python validation; test malformed metadata only through safely allocated fixtures. No unchecked buffer arithmetic, no reading past initialized storage, no unsafe casts without documented alignment/length/offset/lifetime invariants.

The producer and caller must keep all value, validity, offset and child buffers stable for the entire import and validation call, including while native workers run without the GIL. Holding an owner alive is insufficient to exclude another writable alias. Validate protocol and supported metadata at import; arbitrary capsule exports do not prove absence of writers. A caller using shared writable backing (for example, a NumPy-backed Arrow array) must prevent writes through all aliases until the call returns, using an application lock or exclusive ownership. Reject unsupported exporters or representations explicitly; do not silently copy to make concurrent mutation safe. Test supported shared backing with synchronized access; do not deliberately race Rust reads against native writes.

No zero-copy claim for conversions performed in the producer. Compare underlying buffer identity through supported exporters, check nonmutation and explain that input is retained/owned only as long as required. Avoid `to_arrow()` / `to_pandas()` implicit fallback; explicit unsupported error rather than copying secretly. In 0.1, finite conforming streams are consumed to observed exhaustion, one batch at a time; old batches are released before pulling subsequent ones where possible. No unbounded prefetch. In phase 0.2, enforce optional streaming limits with one end-of-input probe at the configured bound, as specified in [the contract](CONTRACT.md#02-streaming-limits).

## Memory design

Track capped diagnostic descriptors and bounded rendered name/path text, worker-local counters and buffers, schema/batch metadata, cache, and rule algorithm scratch as distinct categories. Reserve fallibly using overflow-safe formulas. Separate compile-time allocations, per-call managed capacities, borrowed external buffers, producer/export overhead, allocator/task stacks and Python output objects. A budget is per call, not a process limit. Define checked maximum counts and offsets; use integer widths that cannot silently overflow.
 
For small caps, a local bounded strategy may be simpler; global report quotas for large caps must avoid K×W reservations. Retain exact counts even when no details requested. No N-sized boolean masks or materialized intermediate models. Every optimization requires equivalent output and independent benchmark evidence.

Coercion uses target-native temporary scalars and the same bounded report/workspace machinery for report-only calls. Explicit normalization is allowed to allocate requested output; reuse unchanged Python rows where possible and keep input immutable. Track cache capacities, text/record parser scratch and worker-local buffers in the managed reservation when controlled by Licanius, disclose third-party parser allocations and normalized/serialized output separately, and enforce documented output and record limits. An unsuccessful materializing call never returns a partial normalized dataset.

## Dispatch and data paths

Start safe serial. Later specialize full-domain, one-sided and two-sided bounds and finite floats outside hot loops. Null bitmap handling must respect bit offsets, all valid/null/mixed chunks and suppress null payload values. Tile sample when it can improve prefix; continue count through all data. SIMD loads use complete initialized in-bounds vectors and scalar remainder; parity with scalar on every architecture; portable builds use runtime detection, never unsafe fast-math. Adaptive worker planning based on real touched bytes/chunks, threshold measured against spawn overhead. For compressed runs, plan work by physical runs; dictionary uses bounded lookup cache, with no promise of faster than flat.

Row model validates existing exact dicts in one traversal when possible, with schema-width scratch only; Python object path retains GIL and does not promise parallelism. No dynamic Python callbacks on hot native buffers.

From 0.2, compile optional coercion policies alongside strict schemas and route exact strings through a shared target-specific native parser. Keep the strict fast path and apply target validation immediately after scalar conversion. In 0.6, investigate verified schema-order lookup, native-width integer parsing/boxing, adaptive bounded caches and changed-row construction. In 0.6 feed bounded JSON/CSV token buffers into these same parsers; in 0.10 add borrowed Arrow UTF-8 buffers; parallelize only owned/borrowed native data whose lifetime is guaranteed. Explicit native output adapters produce typed values directly without an intermediate Python tree. In 0.8 introduce the FastAPI decoded-object adapter with nested schema references; in 0.9 reuse conversion and validation for direct raw JSON requests and fused JSON response serialization of supported nested shapes, keeping transport/serialization separate from the report contract. See [the coercion contract](CONTRACT.md#optional-coercion).

Upstream: [Arrow Columnar Format](https://arrow.apache.org/docs/format/Columnar.html), [PyO3](https://pyo3.rs/v0.29.0/), [maturin](https://www.maturin.rs/distribution.html).
