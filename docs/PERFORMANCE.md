# Performance and benchmark plan

Primary objective: validate large inputs with bounded native workspace. Preserve strict validation as the default and measure explicit coercion/normalization and raw text ingestion as separate workloads. Improve throughput while preserving full counts and bounded deterministic diagnostics. Performance claims apply only to the exact measured workloads, versions and reporting contracts.

## Canonical workloads

| Group | Layout / source | Sizes and scenarios |
|---|---|---|
| Primitive | UInt64 id [1,1e9], UInt8 age [18,120], Float64 salary [0,1e9]; required, finite | 10K,100K,1M,5M,20M valid; sparse, all-invalid, mixed null, NaN/inf; 100M stress |
| Signed | Int64 id, Int16 age, Float64 salary; same rules | 100K,1M,5M valid and 100K/1M invalid; pandas/GX and DuckDB/Soda |
| Wide | UInt64 age instead of UInt8; separate group | FrameLaw compatibility; 100K/1M/5M |
| Python | Existing exact dicts with same three constraints, wider 16-field variant | 100K/500K valid and 100K all-invalid; row vs bulk |
| Python coercion | Exact dicts with numeric/boolean strings and canonical values; independent target-value and report oracle | 1, 10K, 100K, 500K, 1M rows, 0/1/10/50/100% converted, repeated/high-cardinality, malformed/overflow/null/precision; report-only vs normalized |
| Raw text and Arrow strings | Identical logical rows serialized to JSON/CSV or existing UTF-8 buffers | 100K/500K/1M, report-only, streamed and normalized output; short/long tokens, escapes, null/empty, valid/sparse/all-invalid, input byte counts and bytes/s |
| Expanded | 11 fixed width types; 1/4/8 workers and cap 0/100 | 1M/5M; valid/all-invalid |
| Bitmaps | UInt64 with null fractions 0.1%,12.5%,50%,90%, random/nonzero offsets | 5M; sparse 10M/last-row failure |
| Large report | 1M invalid, cap 100K; 100 rows, cap 1M | ordered global count and samples, workspace cap |
| Encoded | 20M run-end logical rows / 1000 runs; dictionary 5M vs flat | valid/mixed invalid and null; physical bytes |
| Future | strings/binary/nested/temporal/decimal/cross-field | representative lengths/cardinalities, nulls, scope-specific errors |
| Constraint composition | Single and multiple numeric bounds/equality/divisibility; string lengths, content, bounded regex, membership and common formats | 10K/100K/500K/1M as applicable, valid/boundary/invalid and repeated/unique values; compare equivalent scalar/combined predicates and record compile-time and scan costs |

Declare all shapes, range rules, data generation/seeds, input physical/logical bytes, caps and requested/effective threads. Workload IDs are stable. Correctness oracle checks results before timing and each timed call checks comparable acceptance/count, not only successful execution.

## Baselines and comparability

- PyArrow compute: native expressions, exact masks and count; no ordered detail. Polars expressions: native predicates/count and schema guard; not a standalone framework.
- Pandera (Polars backend), Patito, FrameLaw: exact schema/ranges, own report modes. FrameLaw previously rejected UInt8; use separately prepared UInt64 age comparison if still unsupported. Do not substitute silently.
- Pydantic and msgspec: existing Python dicts, exact strict type guards where semantics differ, per-row discard vs bulk retaining reconstructed models; fail-fast bulk invalid case is not all-row diagnostic comparison.
- Optional coercion benchmarks also compare lax Pydantic and msgspec on matched accepted values and rules; distinguish dict/Struct/model representations and retained output. Raw ingestion compares Python stdlib decode + Licanius, streaming CSV, applicable PyArrow/Polars CSV and typed Pydantic/msgspec JSON; Arrow text comparisons use matched cast/null/failure policy. Report-only checks and normalized output are separate cases. Measure parser time, cache hit-rate, boxing and output allocation separately where useful, along with total request/call time.
- Great Expectations: ephemeral pandas, prepared expectations, fresh batch each call, default execution; Soda Core/DuckDB: local registered Arrow, schema/missing/range checks, contract parse/verification, no cloud. Signed baseline matches rules and types, not representation. Explicitly report framework differences and do not compare broad feature parity.

When competitors change, pin versions and test each invalid rule, null, NaN/inf and exact boundary. Record unsupported cases and reasons rather than dropping them. All nine peers are planned where applicable; no artificial forced conversion within the timer unless a separate end-to-end ingestion case explicitly includes it.

## FastAPI HTTP benchmarks (0.8)

- Start a dedicated ASGI server process and send real HTTP requests over loopback from a separate client process. Pin FastAPI, Starlette, server, client, Pydantic/core, msgspec and Licanius versions; document worker count, concurrency, timeouts, keep-alive, HTTP configuration and hardware. Do not use only direct validator calls or in-process ASGI transport to satisfy this gate.
- POST identical pre-encoded JSON batches and return an identical small acknowledgment; GET identical prebuilt lists of dictionaries and return fully validated JSON arrays. Include 100, 10K, 100K and 500K rows, fixed-width numeric/boolean rules, and a representative wider/nested workload only where all compared implementations support equivalent semantics. Test valid, sparse-invalid, all-invalid, malformed/oversized requests and responses with extra fields. Compare status codes, acceptance, output values and error disclosure; ensure no invalid response data is sent.
- Compare Licanius bulk annotations with FastAPI's normal strict `list[BaseModel]` and `list[TypedDict]` request/response paths and an idiomatic msgspec endpoint using typed strict JSON decoding on input and strict validation/conversion of prebuilt data followed by JSON encoding on output. An encoder-only or already-validated shortcut is a separate non-equivalent case. Include strict guards where needed or label semantic gaps; disclose bounded vs fail-fast/all-error diagnostics, and no claim of full framework replacement.
- Repeat with opt-in text coercion, including fully string-valued, sparse conversion and already-typed inputs, comparing equivalent lax Pydantic and msgspec paths. Benchmark direct raw JSON request parsing and fused response serialization as distinct routes, verify canonical response bytes/values, and account for request parsing, output buffers, transport and concurrency separately.
- Time from HTTP request start until the entire response is received; verify semantic equivalence outside the timer. Also isolate validation and serialization stages for diagnosis. Use warmups, fresh server processes and repetitions as defined below. Report isolated latency distributions and concurrent load (throughput, p50/p95/p99, errors, worker and client counts), with payload sizes and configuration. No artificial network or database work; record actual socket/client overhead rather than extrapolating from validation-only timings.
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

Save per-case JSON/CSV, command, lockfiles, hardware metadata, exact rule semantics, reports, build hash and commit in immutable release evidence. Large artifacts may be attached to a release/CI artifact with SHA-256 and an index; never commit generated datasets. The harness in this clean repo begins unimplemented; see [research baseline](RESEARCH.md).
