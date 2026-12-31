---
tags:
  - Planned work
search:
  boost: 0.25
---

# Licanius release roadmap

**Current release · [0.20.0](docs/releases/0.20.0.md)** validates seven canonical Arrow extensions in Python and Node.js. Node also supports adjacent dictionaries via direct tables and buffers. [Verified downloads](docs/releases/0.20.0.md#publication) · [Python API](docs/API.md) · [Node.js API](docs/NODE_API.md) · [Release history](docs/releases/index.md)

[Release sequence](#release-sequence) · [Shared reader example](#one-order-feed-across-five-readers) · [Evidence and benchmarks](#planning-and-evidence-for-remaining-phases) · [Path to 1.0](#full-arrow-type-coverage-before-10) · [Unscheduled proposals](#reader-api-follow-ups) · [Earlier plans](#earlier-phase-plans)

## Release sequence

The versions below describe planned scope. Implementation and publication require separate approval. Each portable operation must work on installed Python and Node.js packages under the [parity gates](#nodejs-parity-from-016). The [reader schedule](docs/DECISIONS.md#adr-064--2026-12-30--ndjson-after-csv) keeps NDJSON in its own phase after CSV.

| Release and gates | What a developer can do | Decision to resolve before implementation |
|---|---|---|
| [0.21 · V1–V7](#0210--native-csv-ingestion) | Stream CSV to a report, typed rows or original accepted bytes. | Review the [CSV contract](docs/phases/csv-reader.md#parsing-rules), [conversion matrix](docs/phases/csv-reader.md#types-and-conversion) and [Node targets](docs/phases/csv-reader.md#proposed-node-targets). |
| [0.22 · J1–J7](#0220--native-ndjson-ingestion) | Recover after a malformed JSON line and keep the original bytes of accepted lines. | Freeze [error precedence](docs/phases/ndjson-reader.md#error-precedence), byte limits and stream cancellation behavior across bindings. |
| [0.23 · 23A–E](#0230--parquet-reader) | Check a Parquet footer, consume accepted batches and validate all three Variant forms. | Establish [exact column selection](docs/phases/parquet-reader.md#23c--footer-and-batch-input) and independent fixtures for each Variant form. |
| [0.24 · 24A–C](#0240--sqlalchemy-reader) | Validate a query once and read accepted rows with a complete report. | Pin [driver types and cursor ownership](docs/phases/sql-reader.md#24c--installed-evidence-and-handoff) for SQLAlchemy and Node. |
| [0.25 · 25A–C](#0250--spark-dataframes) | Keep accepted rows distributed and collect bounded findings. | Specify [snapshot lifetime and ordering](docs/phases/spark-reader.md#25b--produce-a-consistent-dataframe-and-report) for repeatable reports. |

**Two dependencies converge in 0.23.** Variant extends the 0.20 metadata and storage checks. Parquet file reading uses the streaming state introduced by CSV. [Final Arrow qualification](#final-qualification-milestone) can start once 0.23 ships, independently of SQLAlchemy and Spark. A 1.0 release still needs a separate maintainer decision.

## Next work

Start with the [four-order CSV workflow](docs/phases/csv-reader.md#first-workflow). A sample of one shows only the second order’s quantity failure. The reader must still count three findings, skip two orders and preserve the quotes and line endings of the accepted records.

| Review before implementing 0.21 | Evidence to carry into qualification |
|---|---|
| [Dialect and limits](docs/phases/csv-reader.md#settings-and-limits) | Check exact record sizes, split CRLF, quoted null tokens and [competing errors](docs/phases/csv-reader.md#error-precedence) at every byte split. |
| [Python and Node operations](docs/phases/csv-reader.md#api) | Replay the [0.20.0 records controls](docs/phases/csv-reader.md#records-controls) on CSV, then verify header binding, atomic output and cancellation on installed packages. |
| [V6 workloads](docs/phases/csv-reader.md#million-row-fixtures) | Verify the input and accepted-byte hashes. Review the proposed Node parser and thresholds separately from the approved Python targets. |

### Earlier planning controls for 0.20

The [0.20 public replay](docs/releases/0.20.0.md#candidate-qualification) passed 490 extension cases and 16,819 inherited cases per binding on macOS ARM64. The [publication record](docs/releases/0.20.0.md#publication) confirms all 40 distribution hashes. The table below preserves the original producer controls and follow-up questions.

| Question | Evidence available | Follow-up at planning time |
|---|---|---|
| Which 0.19 compositions can be carried forward? | [C Data, IPC and JS observations](docs/phases/0.19.md#transport-observations) and [installed layout support](docs/releases/0.19.0.md#layout-support) | Reconcile adjacent runs, independent C Data fixtures and producer coverage. Attach the outstanding malformed-input, work-bound and performance evidence to [19B](docs/phases/0.19.md#19b--installed-evidence). |
| Can Node retain adjacent dictionaries? | The [JS table probe](docs/phases/0.20.md#adjacent-dictionaries-on-node) preserved both widths, offsets and nulls. Installed Python 0.19 returned both expected findings. Node rejected the plan on both routes. | Trace buffer ownership through the proposed direct native route. Require the Python fixture’s ordered findings and retain explicit IPC rejection. |
| Which metadata survives producer re-export? | [All seven names survived](docs/phases/0.20.md#extension-metadata). PyArrow rewrote JSON and Opaque payloads. The installed 0.19 Node table route rejected the tagged JSON column. | Compare decoded parameters and [dictionary placement](docs/phases/0.20.md#dictionary-and-extension-placement). IPC loses the distinction between Opaque on a dictionary and Opaque on its values. |
| Can the validator distinguish valid storage from an invalid tensor? | [All three image batches](docs/phases/0.20.md#first-workflow) passed physical producer checks. One has a short image and another has a null width. | Compare both exports with the [Frame fixture](docs/phases/0.20.md#canonical-frame-contract). Verify one finding per failing batch even at cap zero. Check incorrect declarations and exact workspace limits. |

For the shipped behavior, see [strict extension checks](docs/guide/ARROW.md#canonical-extensions) and [direct Node buffers](docs/NODE_API.md#direct-buffers-020).

## 0.20.0 — canonical Arrow extensions

> **User story** As an Arrow consumer, I want to catch a malformed extension declaration or a tensor whose dimensions disagree with its values before downstream processing.

See the [0.20.0 transport matrix](docs/releases/0.20.0.md#layout-support). Follow the [0.20 phase plan](docs/phases/0.20.md) and verify inherited nested and encoded storage on every designated route, including the [0.18 collections and unions](docs/releases/0.18.0.md#publication). Cover JSON, UUID, Bool8, Opaque, fixed-shape tensors, variable-shape tensors and Timestamp With Offset. Check extension identity and metadata before interpreting storage. Reject unsupported extensions explicitly, including Parquet Variant until [0.23](#0230--parquet-reader).

- **Node.js acceptance.** Declare and round-trip all seven extension identities and their storage parameters. Require the [native buffer input](docs/phases/0.20.md#dictionary-and-extension-placement) with `checkSchemaBuffers` and `validateBuffers` for placements that IPC and JS tables cannot distinguish. Verify [required and nullable TypeScript declarations](docs/phases/0.20.md#typescript-nullability) inside maps and unions. Apply the [metadata and value outcomes](docs/phases/0.20.md#failure-boundaries) to both bindings. Keep Arrow JSON syntax separate from embedded model decoding.
- **Adjacent dictionaries on Node.** Provide a lossless public route for the [0.19 deferral](docs/phases/0.19.md#transport-observations). Preserve both key widths, nulls, references and the original field structure. Replay the Python C Data fixtures and compare ordered findings.
- **[20A — extension correctness](docs/phases/0.20.md#20a--strict-validation).** Verify all permitted storage alternatives, encoding combinations, metadata and null policies for these seven types with independent positive and negative fixtures. Validate JSON syntax with bounded parser budgets, UUID storage, [Bool8 equality over all 256 byte patterns](docs/phases/0.20.md#bool8-equality), Opaque external type identity and storage, UTC timestamps and minute offsets. Check tensor shapes and element counts with checked arithmetic, including overflow.
- **[20B — extension release evidence](docs/phases/0.20.md#20b--installed-evidence).** Verify metadata survives each designated ingestion route on both installed bindings. Use the [tensor benchmark limits](docs/phases/0.20.md#tensor-benchmark-limits) for valid and inconsistent shapes. Count data and shape items across 50,000-row batches. At 5M rows and width 32, allow 330M visits and 1,536 MiB for the whole Node IPC stream. Keep the managed workspace budget at 64 MiB. Run the [JSON and dictionary controls](docs/phases/0.20.md#json-and-dictionary-controls). Measure parser and tensor scratch separately from producer buffers and any explicit output allocation. Retain these cases for the complete extension regression suite in 0.23.

## One order feed across five readers

The [four shared orders](docs/phases/csv-reader.md#reuse-checks) make filtering testable even at a detail cap of zero. Require quantity ≥ 1 and price in cents ≥ 0. Order 2 fails both checks and order 4 fails the quantity check. Each reader must return **IDs 1 and 3**. Expect four examined rows and three findings in the report, with a separate skipped count of two. At cap one the first detail is the quantity failure at zero-based row 1.

| Source and proposed Python entry point | Accepted output | When the report is final |
|---|---|---|
| [CSV](docs/phases/csv-reader.md#valid-row-stream-for-pandas) · `lc.csv.read()` | `open_valid_csv` forwards the header and original accepted records. Enable explicit conversion for these integer fields. | After EOF and all pending bytes drain. |
| [NDJSON](docs/phases/ndjson-reader.md#accepted-lines) · `lc.json.read_lines()` | `open_valid_lines` preserves accepted JSON lines, whitespace and terminators. | After EOF, including any rejected tail, and delivery of pending bytes. |
| [Parquet](docs/phases/parquet-reader.md#23d--accepted-batches-and-reporting) · `lc.arrow.read_parquet()` | `open_valid_batches` yields projected Arrow batches in file order. | After the selected row groups are exhausted. |
| [SQLAlchemy](docs/phases/sql-reader.md#24b--consume-accepted-rows) · `lc.sql.read()` | `open_valid_result` exposes original rows, mappings and partitions from one cursor. | After clean exhaustion of the query result. |
| [Spark](docs/phases/spark-reader.md#25b--produce-a-consistent-dataframe-and-report) · `lc.spark.read()` | `open_valid_frame` exposes an accepted DataFrame from a stable snapshot. Use unique order IDs for details. | Before the frame is exposed. Later actions cannot change the report. |

Keep rejection decisions independent of sampled errors. [Filtered preflight](docs/READERS.md#filtered-read-preflight) rejects dataset rules before source access. A failed or interrupted stream publishes no final totals. Previously delivered data stays with the caller. Atomic normalization on readers that support it returns output only if the entire pass succeeds.

## 0.21.0 — native CSV ingestion

> **User story** As a pipeline maintainer, I want to validate a CSV as it arrives in Python or Node.js and choose between a report, typed rows and a stream of accepted records.

Ship `lc.csv.read()` through standalone `licanius.csv` and the `licanius[csv]` extra. Include CSV in the existing npm package. Keep automatic inference and general DataFrame readers out of scope. Build on the reader lifecycle and shared text conversion rules, and verify parity for portable models supported by CSV. Ship file streaming, atomic normalization and accepted-record output in both bindings. Apply [V1–V7 to the npm package](docs/phases/csv-reader.md#nodejs-acceptance) with Node streams and the shared Rust scanner. Keep the Python file-like and pandas checks. [CSV implementation milestones and acceptance gates](docs/phases/csv-reader.md#implementation-milestones) · [Enhancement #86](https://github.com/eddiethedean/licanius/issues/86)

Use CSV to prove that [streaming validation and reporting](docs/phases/csv-reader.md#shared-streaming-validation) can serve other readers. Use [`operation="filter"`](docs/READERS.md#filtered-read-preflight) to check support and workspace before acquisition. All filtered reads reject dataset rules. Under V2 and V7, feed the same Rust validation state from the CSV scanner and a test source of batched rows. Both must identify the same accepted rows and count every finding, even when the caller retains no error details. Hand these cases to the [0.22 NDJSON reader](#0220--native-ndjson-ingestion), [0.23 Parquet reader](#0230--parquet-reader) and [0.24 SQLAlchemy reader](#0240--sqlalchemy-reader).

Apply the [shared byte-stream row limits](docs/READERS.md#row-limits-on-byte-streams) to CSV and NDJSON. Count rejected records, check buffered excess before pulling and stop at the first byte beyond the last permitted record. Exercise exact EOF, empty chunks and failed probes on both bindings.

The Python V6 performance targets were approved on December 21, 2026. On the matched million-row Python fixtures, require at least 2× speedups over `DictReader` plus Licanius for the primary validation and normalization cases. For pandas filtering, require at least 15% lower median peak RSS than the whole-file Arrow path at both rejection rates, with median runtime ceilings of 1.10× for sparse rejection and 0.80× at 50% rejection. [Approved workloads and baselines](docs/phases/csv-reader.md#approved-performance-targets)

## 0.22.0 — native NDJSON ingestion

> **User story** As a pipeline maintainer, I want to validate a JSON Lines file as it arrives, keep the original bytes of accepted events and see every rejected line in the totals even when I retain only one error.

Ship [NDJSON (JSON Lines)](docs/phases/ndjson-reader.md) in the existing Python JSON adapter and npm package. Use the JSON scanner for individual values and [CSV’s streaming validation](docs/phases/csv-reader.md#shared-streaming-validation) for the full pass. Keep the existing JSON array reader unchanged.

- **J1–J3 — input, reports and normalization.** Read paths, bytes and one-pass chunks. Apply the [error precedence rules](docs/phases/ndjson-reader.md#error-precedence) to distinguish recoverable lines from source and limit failures. Verify zero-based source positions, exact summaries, strict defaults, explicit conversion and atomic typed output on both bindings.
- **J4 and J7 — bounded streams.** Check support and reserve scratch before acquisition. Forward accepted lines byte for byte through a Python binary stream or Node readable. Verify pandas consumption, backpressure, cancellation and final counts after exhaustion.
- **J5–J6 — installed evidence.** Replay the shared orders and malformed lines, verify standalone and facade installs and test the npm tarball. Measure each operation independently under the [NDJSON gates](docs/phases/ndjson-reader.md#acceptance-gates). The [strict records baselines](docs/phases/ndjson-reader.md#strict-records-baseline) include timed parsing with `msgspec==0.20.0` on Python and timed conversion of original Int64 tokens to BigInt on Node. Reproduce the three expected findings before any comparison.

**Proposed J6 targets.** On each binding require a paired median baseline-to-candidate time ratio of at least 1.00 for each matched million-line workflow and fixed managed scratch across 100K, 1M and 5M rows. [Calibrate against the untuned prototype](docs/phases/ndjson-reader.md#proposed-j6-targets) and freeze the targets before optimization. No NDJSON timings or target approvals are recorded yet.

<a id="0220--parquet-variant"></a>
<a id="0220--parquet-reader"></a>

## 0.23.0 — Parquet reader

> **User story** As a lakehouse engineer, I want to check a Parquet file against my model, consume accepted rows as Arrow batches and see every failure count across the row groups I selected.

Use [`lc.arrow.read_parquet()`](docs/phases/parquet-reader.md#first-workflow) for footer checks, validation, atomic normalization and accepted batches. Reuse the streaming state established in 0.21. Keep the canonical [`arrow.parquet.variant` extension](https://arrow.apache.org/docs/format/CanonicalExtensions.html#parquet-variant) on its own 23A–B checks so ordinary files need no Variant data.

- **23C — footer and batch input.** Check names and physical types before decoding data pages. Prove the decoder selects exactly the bound leaves or reject ambiguous projections before decoding. Read only selected row groups. Preserve logical row positions across batches. [P1–P2](docs/phases/parquet-reader.md#23c--footer-and-batch-input)
- **23D — accepted batches.** Stream original accepted values through `open_valid_batches(model)` and expose the complete report and skipped count after exhaustion. Test cancellation and late errors. [P3](docs/phases/parquet-reader.md#23d--accepted-batches-and-reporting)
- **23E — installed evidence.** Verify PyArrow consumers and Node batch parity, then measure pruning, memory and end-to-end throughput. [P4–P5](docs/phases/parquet-reader.md#23e--installed-evidence)

### Parquet Variant

Qualify the two parts of 0.23 independently. An ordinary file exercises 23C–E without requiring a Variant producer. For 23A–B, use independently authored Arrow arrays for every form. Where a file producer preserves a form, [replay it through the reader](docs/phases/parquet-reader.md#variant-qualification) and compare the logical results. Record any unsupported file mapping alongside the direct Arrow result.

- **Node.js acceptance.** Build and exchange all three Variant forms and check paths and exact counts on the installed npm package. Rerun the cumulative matrix, including records, columns, JSON, CSV and NDJSON, before final qualification.
- **23A — Variant correctness.** Cover unshredded, shredded and mixed storage in one release. Validate extension metadata, recursive storage schema, permitted encodings for Variant metadata, encoded metadata and value bytes, and agreement between binary and typed values. Resolve fields by name. Distinguish Arrow null, a present Variant null and an absent shredded field. Compare independent fixtures for primitive mappings, nested arrays and objects, malformed offsets and payloads, and conflicting representations. Verify deterministic logical paths, exact counts, depth and budget boundaries, and distinct outcomes for extension conformance errors and user rule failures.
- **23B — Variant release evidence.** Verify preservation of metadata and public ingestion for each form on both installed bindings. Compare equivalent logical data across forms and payload sizes. Account separately for decoding scratch, producer and transport memory and any explicit output allocation. Rerun the seven 0.20 extension families alongside Variant and hand the full matrix to final qualification.

<a id="0230--sqlalchemy-reader"></a>

## 0.24.0 — SQLAlchemy reader

> **User story** As a pipeline maintainer, I want to consume valid rows through familiar SQLAlchemy result methods and see why other rows in my query were rejected.

- **24A — one ordered result.** Add optional `licanius.sql`. Execute a Core statement once per pass and reuse [CSV's streaming validation](docs/phases/csv-reader.md#shared-streaming-validation) across bounded fetches. Keep the caller's connection and transaction under caller control.
- **24B — accepted rows.** Use `open_valid_result(model)` for original rows, mappings and partitions. Publish the full report and skipped count after exhaustion. Check late failures and early close.
- **24C — installed evidence.** Replay ordered results with a Node cursor, compare both bindings against the shared oracle and measure driver buffering separately. Retain the fixture for Spark. [SQL reader plan](docs/phases/sql-reader.md)

<a id="0240--spark-dataframes"></a>

## 0.25.0 — Spark DataFrames

> **User story** As a Spark developer, I want to validate a batch with the same Licanius model, pass accepted rows to downstream Spark operations and get a report for the complete batch.

- **25A — native expressions.** Compile supported rules to PySpark columns. Verify null handling, diagnostic precedence and explicit rejection of unsupported plans before scanning.
- **25B — DataFrame and report.** Derive accepted rows and exact counts from the same stable input. Require a deterministic total order for row details. Keep source rows distributed.
- **25C — installed evidence.** Compare real Spark runs across partition layouts and retries against independent expectations and Python and Node contract results. Measure summary and ordered execution separately. [Spark reader plan](docs/phases/spark-reader.md)

## Node.js parity from 0.16

Apply [N1–N4](docs/phases/node-parity.md#required-checks-for-each-phase) alongside [U1–U9](#universal-gates-u1u9-every-phase). Carry the [0.16 parity cases](docs/phases/node-parity.md#closing-the-015-gaps) forward under [ADR-059](docs/DECISIONS.md#adr-059--2026-12-24--dedicate-016-to-portable-parity). Protect the stronger behavior wherever it already exists. Test JavaScript and TypeScript builders, contract exchange and execution independently. A feature available only by loading a Python export does not satisfy the authoring gate.

For every later proposal, identify the corresponding Node operation and tests when scheduling it. Keep host integrations such as pandas and Python decorators local to their runtime. Require the portable behavior on both bindings. Record exceptions and their evidence under [ADR-057](docs/DECISIONS.md#adr-057--2026-12-24--python-and-nodejs-feature-parity).

## Scope shared by the Arrow phases

In 0.17–0.20 and 0.23 each new layout needs a public native route on both installed bindings. Extend the portable declaration inventory for that phase, test exact round trips and keep the 14B fixture unchanged. Declare supported C Data, IPC and JS producer paths separately. A producer limitation needs a verified alternative route. A missing validator route blocks that layout's release.

Require strict validation and deterministic reports on both bindings. Use immutable builders for every new layout and parameter, with TypeScript declarations and inferred types where a logical host value exists. The 0.17 conversion gate covers Python and Node using the same explicit grammar. Limit later conversion and output work to the routes in the phase matrix. Each phase carries forward earlier fixtures and the [common release checks](#full-arrow-type-coverage-before-10).

## Planning and evidence for remaining phases

- Start each approved phase with one runnable public workflow and independent expected results. Include a successful and a failing case. For phases with explicit output, verify the output and a late failure. Use the workflow in the documentation and installed-artifact smoke tests.
- Publish a support table for the interfaces introduced or changed by the phase. Record each source representation, target type and parameters, mode, exact output or report behavior, and unsupported boundaries. Record any differences between native types and their exact host representations.
- Extend a shared conformance corpus with small independently authored fixtures. Record the schema or artifact version, input and route, expected normalized values or failure, exact count and capped order, and any reproducible seed. Reuse unchanged cases through later entry points. Keep original exported artifacts with their exporter versions and hashes. Record managed workspace for the tested path and configuration. Keep generated benchmark datasets in reproducible release evidence.
- Extend the 15E producer and transport inventory. For each risky layout, record the fixture, producer/version, transport, public route, observed layout and metadata, copies and evidence status. Probe risky routes such as overlapping ListView ranges and Parquet Variant before implementation. Route probes document representability. Release conformance requires the independent oracle on an installed artifact through each declared route. See the [Arrow qualification milestone](#full-arrow-type-coverage-before-10).
- Confirm the primary end-to-end case and a small regression set before tuning, with a matched baseline where available and the acceptance criterion recorded in the phase plan. Retain the wider workload and correctness gates. Record input, copied bytes, managed scratch, retained output and sampled RSS separately where applicable. [Benchmark selection](docs/PERFORMANCE.md#primary-workloads-for-remaining-phases)

| Phase | Installed workflow | Fixture handoff | Primary benchmark case |
|---|---|---|---|
| 0.20 | Check canonical extension metadata and values, including variable-shape tensors. | Valid and malformed extension metadata, shapes and encoded storage for 0.23 and qualification. | [1M rank-two tensors](docs/phases/0.20.md#tensor-benchmark-limits) at widths 2, 8 and 32, valid and 1,000 inconsistent shapes. |
| 0.21 | Stream a CSV file to a report, normalized rows or accepted bytes in Python and Node.js. | Independent CSV corpus, matching reports, typed output, accepted bytes and Python pandas integration. | 1M rows from before file open through each result. For accepted bytes require drained EOF, final report and skipped count. Include a slow Node consumer and a separate Python DataFrame measurement. |
| 0.22 | Stream NDJSON to a report, normalized rows or accepted lines in both bindings. | Shared orders, malformed lines and byte-exact outputs for reader regressions. | [1M lines](docs/phases/ndjson-reader.md#measurements) from file open to completion. Include a slow consumer and a rejected tail. |
| 0.23 | Drain accepted Parquet batches and validate three Variant forms. | CSV orders split across row groups for SQL and Spark. Independent Variant paths and counts for Arrow qualification. | 1M rows from a wide file to drained output and report. Measure mixed Variant storage separately against single-form controls. |
| 0.24 | Drain a SQLAlchemy result and a Node cursor with rejected rows across fetch boundaries. | Ordered CSV cases, typed values, accepted positions and exact reports for Spark. | 1M ordered rows from query execution through exhaustion. Record first accepted row latency and driver buffering. |
| 0.25 | Validate a Spark batch and consume the accepted DataFrame. | Repartitioned results and ordered findings checked against the 0.24 corpus and both bindings. | 1M rows through a complete report and accepted output action. Measure ordering and snapshot costs separately. |

## Universal gates U1–U9 (every phase)

- **U1 — scope:** all mandatory phase acceptance bullets satisfied; changed public contract, supported and unsupported layouts, dependency and platform support documented. No silent enlargement of scope.
- **U2 — correctness:** all inherited and new tests pass on the declared support matrix; independent reference oracle, negative cases and deterministic randomized seeds are recorded. Unsupported input fails explicitly.
- **U3 — ownership:** no input modification, implicit conversion, unexpected output reconstruction or escape of borrowed buffers. Strict/report-only validation preserves the source; explicit normalization may construct requested output and must document sharing, output allocation, failure atomicity and ownership. Lifetime/release-count tests pass; review unsafe Rust invariants when affected. Arrow export allocation is outside the engine's zero-copy promise and must be reported.
- **U4 — memory:** reserve explicitly accounted workspace before handing off input whenever possible; reject too-small budgets with a stable exception, no partial success. Show managed bytes on at least 100K/1M/5M rows at a fixed schema/cap/worker configuration, and sampled RSS plus baseline and peak. No dataset-proportional scratch for rules advertised as bounded. Document any exception and scope, never report managed workspace as RSS.
- **U5 — diagnostics:** exact failure count and deterministic capped order independent of supported batching/threading. Test cap 0, 1, typical 100 and a cap greater than errors; structural failures are distinct from cell/row failures. No input values in default diagnostics. Bound rendered diagnostic text as well as detail count, including hostile-length names and nested paths; require stable truncation and exact counts.
- **U6 — performance:** execute the phase benchmark suite using a release build and independent semantic oracle. Record distributions, pinned environments, raw outputs, and all regressions/unsupported comparisons. See [performance policy](docs/PERFORMANCE.md); target failures require correction or an explicitly documented, approved tradeoff, not silently lowering the gate.
- **U7 — packaging:** source build, actual installed wheels on the declared OS/arch/Python matrix, imports and public examples pass. Record hashes, dependency lock and toolchain. No host-specific flags in portable wheels. Unpublished functionality is not advertised.
- **U8 — documentation:** complete the release evidence record, root/PyPI README, refreshed benchmark graphics from measured evidence, changelog, API examples, migration notes when applicable, and known limitations. Build the rendered site, verify the homepage evidence and all supported onboarding paths, and check the versioned API, compatibility, and publication links. Owner approval is recorded for any accepted tradeoff.
- **U9 — publication:** authorized maintainer approves the exact release commit and artifacts; the release procedure in [RELEASING.md](docs/RELEASING.md) must be satisfied. No publication from an unreviewed development branch.

All universal gates are mandatory. A failed, missing or unknown mandatory test is not a pass. A phase may be rescheduled by explicitly revising this plan, not by marking gates passed without evidence. ADR-017 records the pre-release redistribution of earlier gate IDs; no prior gate evidence is grandfathered.

Apply [the npm equivalents of U7–U9](docs/RELEASING.md#planned-npm-release-gates) to Node distribution artifacts. From 0.16, require installed wheel and npm evidence for every phase under [N1–N4](docs/phases/node-parity.md#required-checks-for-each-phase).

From 0.14 onward, use dotted Python distribution names and matching standalone imports under [14E](docs/phases/0.14.md#14e--dotted-distributions-and-standalone-imports). Each later Python release inherits the [packaging checks](docs/RELEASING.md#dotted-python-packages-from-014), including new readers and extensions to existing adapters.

## Full Arrow type coverage before 1.0

Licanius will consider a stable 1.0 release only after it ships and verifies strict native validation for every built-in type in [Arrow Columnar Format 1.5](https://arrow.apache.org/docs/format/Columnar.html#data-types) and every [canonical extension documented in Apache Arrow 26.0.1](https://arrow.apache.org/docs/format/CanonicalExtensions.html). The 1.0 review must reconcile this baseline with the then-current stable Arrow specification. Community and custom extensions remain separately scoped.

- Maintain a coverage matrix for null, Boolean, every integer and float width, all four decimal widths, dates, times, timestamps, durations, all three calendar intervals, binary and UTF-8 layouts including views and fixed-size binary, all five list layouts, struct, map, both union layouts, dictionary, run-end encoding, and the canonical extensions. Record parameter domains, recursive child and encoding combinations allowed by the format, and applicable null semantics.
- Carry forward the 15E fixtures and verify each added matrix entry through public native Arrow ingestion on installed artifacts for both bindings. Record the producer and version, fixture, public route, transport, and exact layout and metadata observed in the validator. Where a producer cannot construct a layout, use a conforming independent fixture on a supported route. Document strict schema, layout and value checks, applicable rules and compile-time rejection of unsupported rules. Track host-value mappings, coercion and normalization separately.
- Require an independent oracle for exact schema matching, structural and value validation, nulls, slices, batches, and deterministic capped diagnostics. Verify checked managed workspace, source immutability, and Arrow ownership and release behavior. Canonical extension coverage includes extension identity, metadata, and applicable storage and value semantics.
- Apply U1–U9 to each feature phase. From 0.16 onward, including CSV in 0.21 and NDJSON in 0.22, record separate installed Python wheel and npm artifact evidence from the same approved release commit. Apply the [distribution gates for both bindings](docs/RELEASING.md#planned-npm-release-gates). Record evidence as each phase ships. Resolve portable regressions before release and track additional Arrow layouts under the approved coverage plan.
- Carry parser and FFI fuzz, property and sanitizer coverage, portability and reproducible-build checks, API review, and stress and leak tests in the phases that introduce or change those paths. Record trust boundaries, release evidence and independent review of changed unsafe boundaries.
- For phases that change Python Arrow ingestion or execution, verify compatibility on installed wheels across the declared producer, version and OS matrix. Exercise PyArrow and Polars, and pandas on documented Arrow paths. Verify ownership and exactly-once cleanup across repeated and concurrent independent calls, producer failures, and supported cancellation or interruption paths. Repeat this matrix during final qualification.

### Final qualification milestone

After 0.23, reconcile all matrix entries with the current Arrow specification and rerun the complete portable parity checks. Record each result against the exact released artifacts. All checks remain pending.

| Review | Required evidence |
|---|---|
| Correctness | Rerun cross-type and cross-binding regressions. Verify native scalar parity and advertised SIMD hardware. Include at least 10,000 fixed-seed generated valid batches across layouts. |
| Ownership and scale | Exercise 1,000 repeated import and release cycles with exactly-once lifetime assertions and no measured monotonic managed growth. Include representative 100M-row stress cases and large reports. |
| Performance | Rerun the primary matrix on a dedicated host. Record RSS method and uncertainty, revalidate public performance claims and resolve regressions under the performance policy. |
| Release readiness | Audit compatibility, dependencies, licensing, reproducibility and security review. Rehearse the release workflow and close release-blocking defects and evidence gaps. |

Completing qualification makes 1.0 eligible for a separate maintainer decision.

## Node.js integrations

The phase numbers below identify the earliest proposed reviews. Each integration needs a separate decision. The scheduled CSV and NDJSON streams and the 0.24 Node cursor still require their own tests. Approve an integration only after defining the public API or example, supported versions, independent fixtures and performance controls. Deferring an integration leaves the [required Node work](docs/phases/node-parity.md#closing-the-015-gaps) in place.

| Earliest review | Candidate | First decision and evidence |
|---|---|---|
| 0.17 · first | [Standard Schema v1](docs/phases/node-integrations.md#standard-schema) | Can one strict record adapter preserve types, aliases and bounded errors in both tRPC and Hono? |
| 0.17 · independent | [Worker threads](docs/phases/node-integrations.md#worker-threads) | Compare a bounded pool example with direct JSON and IPC calls. Measure queueing, copies and event-loop delay before considering a packaged helper. |
| 0.18 · first | [Streams and async iterables](docs/phases/node-integrations.md#streams-and-async-iterables) | Extend one-pass record handling to Node and Web Streams. Prove global row numbering, backpressure and cleanup on abort. |
| 0.18 · independent | [Fastify and Express](docs/phases/node-integrations.md#fastify-and-express) | Test parsed objects and raw uploads separately. Verify exact large integers on the raw route. |
| 0.19 · after async records | [PostgreSQL cursors](docs/phases/node-integrations.md#postgresql) | Validate an ordered query with bounded fetches. Prove the cursor closes on early exit and preserve exact driver values. |

Keep consumer dependencies optional. Prefer tested examples before adding framework or driver packages. The [integration plan](docs/phases/node-integrations.md) and [ADR-058](docs/DECISIONS.md#adr-058--2026-12-24--nodejs-integration-priorities) explain the priorities.

## Reader API follow-ups

Track unnumbered proposals in [GitHub enhancement issues](https://github.com/eddiethedean/licanius/issues?q=is%3Aissue+is%3Aopen+label%3Aenhancement). Apply the [parity checks](#nodejs-parity-from-016) when assigning versions. For example, schedule tuple input and expanded dataset rules on equivalent Node routes alongside Python. They do not expand the gates of the [scheduled phases](#release-sequence).

- **[Application settings](docs/phases/application-settings.md).** Extend typed reader settings with nested configuration, collections, custom objects, dictionary loading and export, aliases and opt-in conversion.
- **[Advanced format composition](docs/phases/format-composition.md).** Start with embedded JSON in Arrow text columns and verify ownership of decoded struct and list output.
- **[Standalone formats](docs/phases/standalone-formats.md).** Evaluate independent encoder and decoder protocols and bounded single-value operations.
- **[Custom decoders](docs/phases/custom-decoders.md).** Design the shared `DecodeContext` and evaluate the trusted `lc.decoder()` wrapper for record fields.
- **[Collection builders for custom decoders](docs/phases/decoder-builders.md).** After evaluating custom decoders and their limits, compare nested packet parsing with and without optional list and dictionary builders. Verify shared sibling limits, duplicate rejection before dispatch, snapshot ownership, typed results and failure cleanup. Measure the added cost against ordinary Python collections. This work is independent of 0.13.
- **[Ordered dataset rules on records and JSON](docs/phases/record-dataset-rules.md).** Run `Monotonic`, `SequenceStep` and group rules on records and JSON with the same findings as strict Arrow. Moved out of 0.13 by ADR-046.
- **[Exact summaries on every reader](docs/phases/exact-summaries.md).** Extend summaries to embedded JSON in records and columns, optimize counters and checkpoints, and evaluate enabling summaries by default. Python and Node.js support opt-in standalone JSON summaries as of 0.16.
- **[Tuples reader](docs/phases/tuples-reader.md).** Add `lc.records.read_tuples(rows, header=...)` to the records wheel for positional rows such as DB-API cursors, with arity findings per row.
- **[Objects reader](docs/phases/objects-reader.md).** Add `lc.records.read_objects()` to the records wheel for dataclass, attrs and `NamedTuple` instances, reading declared fields from instance storage without running user code.
- **[DataFrame sources](docs/phases/dataframe-sources.md).** Certify Polars, pandas and DuckDB as `lc.arrow.read` producers, read immutable frames more than once and document their exported Arrow types.
- **[Adapter extensions](docs/phases/adapter-extensions.md).** Evaluate additional token, host representation and physical constraints within adapter model families.

## Planned validation follow-ups

These features have scoped acceptance criteria. Assign release versions when their phase plans are approved. The full Arrow type coverage gate remains the prerequisite for the 1.0 stability review.

- **Advisory rules and rollout policies.** After scoped dataset rules, allow explicitly selected rules to emit advisory findings while strict enforcement remains the default. Record separate exact advisory and blocking counts. Define precedence when both severities apply, and reserve bounded details so advisory volume cannot crowd out blocking findings. Verify an advisory-to-enforced policy change, mixed findings at caps zero and one, and parity across batching and workers.
- **Nested and scoped streaming failure output.** Extend the [proposed failure stream](https://github.com/eddiethedean/licanius/issues/98) once the relevant nested, row and dataset scopes are supported. Carry typed logical paths for nested failures and explicit scope for row and dataset findings. Define deterministic ordering, end-of-input handling for dataset findings and how a caller can identify rejected rows without an input-sized bitmap. Verify exact counts and paths, bounded buffering, slow-consumer behavior and cleanup on early exit.
- **Schema-driven test fixtures.** Build on the portable artifact and cross-binding tests to generate deterministic valid boundary cases and focused invalid cases with expected codes and paths. Start with numeric extrema, nullability, nested values and physical layout mismatches. Verify reproducibility and Python/Node parity on installed artifacts. Keep independently authored fixtures and oracles in the release gates.

## Future nested-model phases

These candidates extend the 0.7 type foundation. Each requires a separately scoped phase, version assignment, and a decision on 1.0 compatibility.

- Evaluate string `Literal` annotations first among new scalar aliases. Compile `Literal["pending", "paid"]` to `Utf8` with the existing exact `OneOf` membership rule. Verify that Python, Arrow and raw JSON agree on accepted values and diagnostics for the equivalent explicit schema.
- Evaluate host mappings for dynamic-key records, such as an exact Python `dict[str, T]` and a JSON object. Define key traversal, duplicate-key behavior, and parity with the explicit Arrow `Map` representation introduced in 0.18.
- Consider fixed-arity heterogeneous tuples when a concrete positional schema needs them. Map `tuple[int, str, bool]` to an exact Python tuple, a fixed-arity JSON array, and an Arrow `Struct` with stable position-based child names such as `_0`, `_1`, and `_2`. Verify arity and index-based diagnostics across input modes. The 0.7 list length rule covers homogeneous fixed-length collections. The Arrow coverage gate separately requires the explicit `FixedSizeList` layout.
- Evaluate host discriminated unions with a required literal discriminator and one compiled variant dispatch. Verify missing and unknown discriminators, variant-specific diagnostics, and OpenAPI mappings where supported. Phase 0.18 covers both explicit Arrow union layouts.
- Retain recursive model declarations with checked cycle/depth limits and statically parameterized generic models as candidates.

Define source and physical representations, error paths and counts, managed workspace bounds, strict and opt-in coercion semantics, and applicable OpenAPI and raw JSON coverage before accepting each feature. Require independent-oracle checks and matched benchmarks. See the [future nested contract](docs/CONTRACT.md#future-nested-model-extensions).

## Explicitly deferred / research queue

Revisit ORC as a thin Arrow reader after [Parquet in 0.23](docs/phases/parquet-reader.md) ships. Revisit Avro when a native decoder or a supported Arrow route exists. Deferred topics include GPU, persistent validation attestations or trusted statistics skipping, distributed execution beyond the [0.25 Spark batch reader](#0250--spark-dataframes), implicit coercion/repair, schema inference, monitoring/dashboards, custom Python callbacks in hot native paths, and comprehensive free-threaded CPython support. New scope needs an ADR, revised phase gate and reproducible evidence.

## Earlier phase plans

The [roadmap archive](docs/phases/roadmap-archive.md) retains the full acceptance criteria for 0.1–0.19. See the [release records](docs/releases/index.md) for actual artifacts, limitations and verification.

<a id="scope-after-013"></a>
<a id="earlier-workflows-and-benchmarks"></a>

[Earlier scope decisions](docs/phases/roadmap-archive.md#scope-after-013) · [Workflows and benchmark handoffs](docs/phases/roadmap-archive.md#earlier-workflows-and-benchmarks)

| Phase | Archived acceptance criteria |
|---|---|
| <a id="0190--composable-dictionary-and-run-end-encoding"></a>0.19.0 | [Composable dictionary and run-end encoding](docs/phases/roadmap-archive.md#0190--composable-dictionary-and-run-end-encoding) |
| <a id="0180--arrow-collections-and-unions"></a>0.18.0 | [Arrow collections and unions](docs/phases/roadmap-archive.md#0180--arrow-collections-and-unions) |
| <a id="0170--remaining-arrow-scalar-and-byte-layouts"></a>0.17.0 | [Remaining Arrow scalar and byte layouts](docs/phases/roadmap-archive.md#0170--remaining-arrow-scalar-and-byte-layouts) |
| <a id="0160--full-portable-parity"></a>0.16.0 | [Full portable parity](docs/phases/roadmap-archive.md#0160--full-portable-parity) |
| <a id="0150--nodejs-arrow-validation"></a>0.15.0 | [Node.js Arrow validation](docs/phases/roadmap-archive.md#0150--nodejs-arrow-validation) |
| <a id="0140--portable-validation-contracts"></a>0.14.0 | [Portable validation contracts](docs/phases/roadmap-archive.md#0140--portable-validation-contracts) and `lc.columns.read()` |
| <a id="0130--reader-first-python-api"></a>0.13.0 | [Reader-first Python API](docs/phases/roadmap-archive.md#0130--reader-first-python-api) |
| <a id="0120--validation-engine-and-python-adapters"></a>0.12.0 | [Validation engine and Python adapters](docs/phases/roadmap-archive.md#0120--validation-engine-and-python-adapters) |
| <a id="0110--ordered-dataset-validation"></a>0.11.0 | [Ordered dataset validation](docs/phases/roadmap-archive.md#0110--ordered-dataset-validation) <a id="model-inheritance"></a> · [Model inheritance](docs/phases/roadmap-archive.md#model-inheritance) |
| <a id="0100--typed-row-predicates"></a>0.10.0 | [Typed row predicates](docs/phases/roadmap-archive.md#0100--typed-row-predicates) |
| <a id="090--explicit-arrow-text-conversion"></a>0.9.0 | [Explicit Arrow text conversion](docs/phases/roadmap-archive.md#090--explicit-arrow-text-conversion) |
| <a id="080--strict-arrow-temporal-and-decimal-validation"></a>0.8.0 | [Strict Arrow temporal and decimal validation](docs/phases/roadmap-archive.md#080--strict-arrow-temporal-and-decimal-validation) |
| <a id="070--nested-validation-across-python-arrow-and-json"></a>0.7.0 | [Nested validation across Python, Arrow and JSON](docs/phases/roadmap-archive.md#070--nested-validation-across-python-arrow-and-json) |
| <a id="060--native-flat-json-validation"></a>0.6.0 | [Native flat JSON validation](docs/phases/roadmap-archive.md#060--native-flat-json-validation) |
| <a id="051--faster-text-validation-for-python-records"></a>0.5.1 | [Faster text validation for Python records](docs/phases/roadmap-archive.md#051--faster-text-validation-for-python-records) |
| <a id="050--strings-binary-and-scalar-constraints"></a>0.5.0 | [Strings, binary and scalar constraints](docs/phases/roadmap-archive.md#050--strings-binary-and-scalar-constraints) |
| <a id="040--encoded-arrow-and-large-error-budgets"></a>0.4.0 | [Encoded Arrow and large error budgets](docs/phases/roadmap-archive.md#040--encoded-arrow-and-large-error-budgets) |
| <a id="030--measured-native-parallelism-and-fused-numeric-kernels"></a>0.3.0 | [Measured native parallelism and fused numeric kernels](docs/phases/roadmap-archive.md#030--measured-native-parallelism-and-fused-numeric-kernels) |
| <a id="020--fixed-width-python-rows-and-basic-optional-coercion"></a>0.2.0 | [Fixed-width Python rows and basic optional coercion](docs/phases/roadmap-archive.md#020--fixed-width-python-rows-and-basic-optional-coercion) |
| <a id="010--strict-primitive-validation"></a>0.1.0 | [Strict primitive validation](docs/phases/roadmap-archive.md#010--strict-primitive-validation) |
