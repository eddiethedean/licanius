# Architecture and implementation

See the [API reference](API.md) for public behavior, the [input matrix](guide/INPUTS.md) for supported layouts, and the [refactor comparison](refactor-baseline/README.md) for historical evidence.

For [ordered Arrow datasets](guide/DATASETS.md), the binding reserves the ordinary and dataset workspaces before export. Both scans borrow the same imported batch and run serially. The Rust dataset scan carries owned predecessor values, active keys, counts and exact totals between batches. Rules with identical key tuples share key comparisons and counts. Each sum keeps its own value and availability. The binding releases the batch before requesting the next one.

Clean exhaustion closes the final groups. The report builder merges the capped ordinary and dataset samples in global row order, placing ordinary findings first on ties. It combines exact counts independently of that cap. A failed producer call or exceeded batch limit returns no partial report.

For Phase 0.8 exact fixed-width leaves, the Python compiler supplies canonical rules and the binding compares the original Arrow C format before import. The Rust core scans a borrowed byte layout with the declared stride and uses checked signed predicates for ticks, coefficients and intervals. The C Data adapter builds an explicit import schema and hands the checked batch to the core's imported-batch entry point. The import descriptor carries the exact scale and timezone independently of Arrow Rust's numeric type parameters. Flat execution reuses the native partition and prefix paths. Nested execution reuses the serial traversal.

## Layer boundaries

```text
Python API
  declarations, compiled-schema cache, public reports and exceptions
       |                                  |
       v                                  v
Python annotation compiler          PyO3 dispatch and report boundary
       |                                  |
       +--------------------> native schema translation
                                          |
                    +---------------------+--------------------+
                    |                     |                    |
                    v                     v                    v
              Arrow adapter          Python rows          Native JSON
          C Data/Stream import      exact dict walk      byte reader
          metadata preflight        strict/coerce        flat and nested scans
          call-owned scans          copy-on-write output optional output
                    |                     |                    |
                    +----------+----------+--------------------+
                               v
                  typed scalar rules and reports
                    Rust core      Python adapter
                               |
                               v
                  checked counts and bounded prefixes
                               |
                               v
                  Python report / requested output
```

The core crate is Python-independent. It owns the logical nested schema, scalar rules and conversions, native Arrow scans and checked diagnostics. The flat Arrow executor separates partition sizing and worker lifecycle, ordered merging, borrowed layouts, dictionary caches and large-cap prefix filling. All workers join before the imported batch can be released. The nested Arrow scanner borrows each imported batch and accepts an interrupt check from the caller.

The PyO3 crate owns producer discovery, Arrow capsule and stream lifetimes, GIL transitions, Python declaration decoding, and Python error and report construction. Flat and nested row validation share source checks, iteration and limit probing while traversing exact Python dictionaries inside the binding. JSON uses a Python-independent byte reader and validation drivers. The reader matches bytes without consulting schema types. JSON-specific schema preparation precomputes key and scalar fast paths. The output adapter boxes validated values and discards staged output on failure. Report-only scans keep no Python output objects.

The Python package resolves declaration scopes in `_annotations.py`, lowers ordered declarations in `_compiler.py`, and caches immutable schemas in `_schema_cache.py`. The facade and typed bridge preserve public class and exception identities, structured results and historical pickle paths. Runtime use does not require PyArrow or Polars. Arrow Rust array, buffer and schema dependencies are pinned in `Cargo.lock`.

The compiler builds immutable struct and list descriptors from reusable models and supported TypedDict declarations. It shares acyclic child definitions, resolves supported forward annotations, and retains alias, nullability, and constraint metadata at each reference. Arrow, Python records, and JSON use these descriptors with bounded traversal state, typed paths, and checked counters. Nested Arrow scans are serial. Inaccessible descendants are skipped when a parent is null or has the wrong shape. An accessible list still validates its items when the length rule fails. Python traversal checks active ancestors for cycles and validates shared acyclic containers at each occurrence. Explicit Python normalization reuses unchanged subtrees and copies modified ancestor paths. Returned Python objects are accounted for separately from managed native workspace.

The Python schema compiler normalizes supported familiar Python annotations to canonical Licanius descriptors before passing them to Rust. Alias normalization happens once at compilation, preserves constraints and nullability, and is independent of the input producer. Native planning and execution use the same descriptors and kernels as explicit types, with no alias-specific hot loops or inferred casts. The phased mapping is defined in [the validation contract](CONTRACT.md#python-annotation-mappings).

## Current modules

<a id="current-and-planned-modules"></a>

| Location | Responsibility |
|---|---|
| `crates/licanius-core/src/schema.rs`, `numeric.rs`, `scalar_rules.rs`, `pattern.rs`, `formats.rs` | Immutable schema and prepared numeric, membership, text, binary and format predicates |
| `crates/licanius-core/src/nested.rs`, `nested_arrow.rs` | Shared immutable nested descriptors and serial scans over borrowed Arrow batches |
| `crates/licanius-core/src/arrow_kernels.rs`, `encoded.rs` | Typed flat, dictionary and run-end Arrow scans |
| `crates/licanius-core/src/arrow_layout.rs` | Borrowed typed, dictionary and run-end physical views and encoded work estimates |
| `crates/licanius-core/src/execution.rs` | Public core execution entry points, workspace reservation and report assembly |
| `crates/licanius-core/src/execution/policy.rs` | Worker sizing, balanced row partitions, pool lifecycle and dispatch |
| `crates/licanius-core/src/execution/reduction.rs` | Serial/parallel report merge and large-cap detail quotas |
| `crates/licanius-core/src/dictionary_cache.rs` | Reserved dense and keyed dictionary outcomes behind lookup methods |
| `crates/licanius-core/src/report_prefix.rs` | Bounded ordered prefix reconstruction and per-partition failure tracking |
| `crates/licanius-core/src/report.rs`, `summary.rs`, `diagnostics.rs` | Checked counts, bounded issue buffers, optional summaries and diagnostic text |
| `crates/licanius-core/src/error.rs`, `workspace.rs`, `schema_match.rs` | Typed core failures, checked workspace estimates and bounded Arrow metadata comparison |
| `crates/licanius-core/src/simd.rs` | Runtime feature detection and contiguous UInt64 reducers |
| `crates/licanius-python/src/lib.rs`, `dispatch.rs`, `native_schema.rs`, `nested_schema.rs`, `scalar_declarations.rs` | PyO3 module, route dispatch, native schema translation and checked Python rule declarations |
| `crates/licanius-python/src/arrow/` | Arrow metadata preflight, C Data/C Stream ownership and one-batch-at-a-time execution |
| `crates/licanius-python/src/rows/` | Exact dictionary traversal, strict validation, explicit conversion, bounded findings and copy-on-write output |
| `crates/licanius-python/src/json/` | Flat and nested JSON reading, schema validation, bounded reporting, and optional normalized output |
| `crates/licanius-core/src/scalar_conversion.rs` | Shared native scalar conversion semantics for row and JSON adapters |
| `crates/licanius-python/src/protocol.rs`, `errors.rs`, `reports.rs` | Producer discovery and translation of typed failures and native reports |
| `python/licanius/` | Public API and stable class/exception identities, strict declaration compiler, weak schema cache, bridge and pickle restoration |
| `tests/` | Installed-wheel integration, Rust unit tests, independent scalar, JSON and Arrow oracles, ownership and compatibility checks |
| `benchmarks/`, `docs/refactor-baseline/` | Reproducible workloads, installed artifact checks and retained raw refactor evidence |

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

Since 0.2, exact Python strings use target-specific scalar parsers in explicit coercion mode. The row path already checks schema keys, parses native scalar values and builds changed rows by copy-on-write. Phase 0.6 uses the same scalar semantics with bounded flat JSON token buffers, and 0.7 adds nested traversal to that reader. Phase 0.9 checks coercibility directly from borrowed Arrow UTF-8 buffers and constructs typed output on explicit request. Parallel execution requires stable backing data for the full native scan. See the [coercion contract](CONTRACT.md#optional-coercion).

Upstream: [Arrow Columnar Format](https://arrow.apache.org/docs/format/Columnar.html), [PyO3](https://pyo3.rs/v0.29.0/), [maturin](https://www.maturin.rs/distribution.html).
