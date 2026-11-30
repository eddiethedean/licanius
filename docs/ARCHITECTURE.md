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
       | report values only; no data returned
       v
Python report adapter
```

The core crate is Python-independent. Initially implement a minimal safe scalar oracle and typed array views in Rust. Keep Python bindings isolated; the Python package should not depend on PyArrow or Polars at runtime solely for Arrow ingestion. Arrow Rust crates are introduced in the 0.1 implementation ADR; prefer narrow dependencies and pin a mutually compatible version set. Rayon only enters when parallelism is implemented; do not preload a permanent global pool.

The Python schema compiler normalizes supported familiar Python annotations to canonical Licanius descriptors before passing them to Rust. Alias normalization happens once at compilation, preserves constraints and nullability, and is independent of the input producer. Native planning and execution use the same descriptors and kernels as explicit types, with no alias-specific hot loops or inferred casts. The phased mapping is defined in [the validation contract](CONTRACT.md#python-annotation-mappings).

## Planned modules

| Location | Responsibility |
|---|---|
| crates/licanius-core/src/schema | compiled immutable fields, rules, type descriptors, storage metadata |
| crates/licanius-core/src/validation | planner, scalar oracle, optimized kernels |
| crates/licanius-core/src/report | checked counts, ordered bounded samples, record layout |
| crates/licanius-core/src/workspace | capacity calculations, reservations, accounting |
| crates/licanius-core/src/arrow | approved owned Arrow batch views and physical storage adapters |
| crates/licanius-python/src | PyO3 receiver/exports, Python errors, lifetime boundary |
| python/licanius | Python declarative API, types, immutable report facade |
| tests | integration, independent oracle, FFI lifecycle, package acceptance |
| benchmarks | harness, workload manifest, per-run pinned metadata and raw evidence |

The scaffold intentionally contains no fake modules or implementations: create a module when its phase starts.

## Ownership and FFI

Use [Arrow PyCapsule](https://arrow.apache.org/docs/format/CDataInterface/PyCapsuleInterface.html) / C Data and C Stream interfaces with Arrow Rust ownership APIs. Verify capsule names/protocol and representation before taking ownership. Define exactly-once release/destructor behavior, including move, rejection before/after import, empty arrays, exception, stream early stop and producer lifetime. Never accept raw integer addresses. Arrow conforming native producers remain a trust boundary, not a security sandbox. Arbitrary malicious native pointers cannot be safely made trustworthy by Python validation; test malformed metadata only through safely allocated fixtures. No unchecked buffer arithmetic, no reading past initialized storage, no unsafe casts without documented alignment/length/offset/lifetime invariants.

No zero-copy claim for conversions performed in the producer. Compare underlying buffer identity through supported exporters, check nonmutation and explain that input is retained/owned only as long as required. Avoid `to_arrow()` / `to_pandas()` implicit fallback; explicit unsupported error rather than copying secretly. Stream consumes one batch at a time; old batches are released before pulling subsequent ones where possible. No unbounded prefetch. In phase 0.2, enforce optional streaming limits with one end-of-input probe at the configured bound, as specified in [the contract](CONTRACT.md#02-streaming-limits).

## Memory design

Track report samples, worker-local counters and buffers, schema/batch metadata, cache, and rule algorithm scratch as distinct categories. Reserve fallibly using overflow-safe formulas. Separate compile-time allocations, per-call managed capacities, borrowed external buffers, producer/export overhead, allocator/task stacks and Python output objects. A budget is per call, not a process limit. Define checked maximum counts and offsets; use integer widths that cannot silently overflow.
 
For small caps, a local bounded strategy may be simpler; global report quotas for large caps must avoid K×W reservations. Retain exact counts even when no details requested. No N-sized boolean masks or materialized intermediate models. Every optimization requires equivalent output and independent benchmark evidence.

## Dispatch and data paths

Start safe serial. Later specialize full-domain, one-sided and two-sided bounds and finite floats outside hot loops. Null bitmap handling must respect bit offsets, all valid/null/mixed chunks and suppress null payload values. Tile sample when it can improve prefix; continue count through all data. SIMD loads use complete initialized in-bounds vectors and scalar remainder; parity with scalar on every architecture; portable builds use runtime detection, never unsafe fast-math. Adaptive worker planning based on real touched bytes/chunks, threshold measured against spawn overhead. For compressed runs, plan work by physical runs; dictionary uses bounded lookup cache, with no promise of faster than flat.

Row model validates existing exact dicts in one traversal when possible, with schema-width scratch only; Python object path retains GIL and does not promise parallelism. No dynamic Python callbacks on hot native buffers.

Upstream: [Arrow Columnar Format](https://arrow.apache.org/docs/format/Columnar.html), [PyO3](https://pyo3.rs/v0.29.0/), [maturin](https://www.maturin.rs/distribution.html).
