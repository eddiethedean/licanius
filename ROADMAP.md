---
tags:
  - Planned work
search:
  boost: 0.25
---

# Licanius release roadmap

**Published · [0.17.0](https://github.com/eddiethedean/licanius/releases/tag/v0.17.0)** — Python and Node.js validate five additional Arrow layouts and support explicit conversion from text views. See the [Python API](docs/API.md), [Node.js API](docs/NODE_API.md) and [release history](docs/releases/index.md).

**[0.18.0 release guide](docs/releases/0.18.0.md)** — Validate overlapping list ranges, maps and unions on both bindings. [Publication status](docs/releases/0.18.0.md#publication)

## Release sequence

From 0.16 onward, ship each new portable feature in both bindings together. The [schedule revision](docs/DECISIONS.md#adr-059--2026-12-24--dedicate-016-to-portable-parity) explains the phase order. [Node integrations](#nodejs-integrations) require separate decisions.

| Release | What developers can do after the release | Cross-binding acceptance |
|---|---|---|
| [0.16 · 16A–E](#0160--full-portable-parity) | Exchange contracts, validate columns and one-pass records, convert and normalize, and use all released portable rules in both languages. | Close the [0.15 matrix](docs/phases/node-parity.md#015-capability-matrix), including JSON binary fields and opt-in summaries. |
| [0.17 · 17A–C](#0170--remaining-arrow-scalar-and-byte-layouts) | Validate Null, Float16, fixed-size binary and text or binary views. Explicitly convert text views. | Exchange the five layouts and compare with offset-based controls. |
| [0.18 · 18A–B](#0180--arrow-collections-and-unions) | Check shared list ranges, maps and unions. | Verify one diagnostic per logical occurrence on both bindings. |
| [0.19 · 19A–C](#0190--composable-dictionary-and-run-end-encoding) | Validate nested dictionary and run-end encodings without expanding them. | Compose encoding builders and compare with an expanded oracle. |
| [0.20 · 20A–B](#0200--canonical-arrow-extensions) | Validate seven canonical extensions, including tensors. | Exchange extension parameters and verify exact storage checks. |
| [0.21 · V1–V7](#0210--native-csv-ingestion) | Stream CSV to a report, typed rows or original accepted bytes. | Ship the shared scanner with backpressure, cancellation and typed output. |
| [0.22 · 22A–E](#0220--parquet-reader) | Check a Parquet footer, stream accepted Arrow batches and get one report. Validate all three Variant forms. | Compare accepted rows and reports on decoded batches and qualify Variant independently on both bindings. |
| [0.23 · 23A–C](#0230--sqlalchemy-reader) | Consume accepted SQLAlchemy rows and get one report over the entire query result. | Replay the CSV acceptance cases on ordered Python and Node cursor results. |
| [0.24 · 24A–C](#0240--spark-dataframes) | Validate a batch DataFrame in Spark and use accepted rows in a Spark pipeline. | Compare distributed findings and membership with both installed bindings on the same portable contract. |
| [0.25 · 25A–C](#0250--dataset-fundamentals) | Check unique keys, volume, completeness and required values across a full input. | Compare duplicate positions and final findings across batch boundaries. |
| [0.26 · 26A–C](#0260--unordered-groups-and-aggregates) | Check interleaved groups, dependencies and exact aggregate bounds. | Compare group attribution, integer and decimal results against an independent oracle. |
| [0.27 · 27A–C](#0270--referential-integrity) | Check foreign keys, disjoint sets and row counts against named references. | Bind matching snapshots in each runtime and compare source coordinates. |
| [0.28 · 28A–C](#0280--collection-constraints) | Check list contents, ordering and overlap within a row. | Compare logical item paths and accepted rows across supported list representations. |
| [0.29 · 29A–C](#0290--identifiers-and-network-types) | Validate native identifiers, addresses and networks. | Compare typed values and explicit text or binary conversions. |
| [0.30 · 30A–C](#0300--portable-collections-and-unions) | Describe categorical, structured and alternative values across readers. | Exchange key order, tuple positions and discriminator mappings. |
| [0.31 · 31A–C](#0310--financial-and-business-types) | Validate money, ratios, business identifiers and standard codes. | Match scaled values and pinned reference data in both runtimes. |
| [0.32 · 32A–C](#0320--temporal-and-range-types) | Check calendar periods, time zones, business days and typed intervals. | Exchange exact endpoints, inclusion flags and calendar revisions. |
| [0.33 · 33A–C](#0330--geospatial-types) | Check coordinates, bounding boxes and structured geometry. | Verify coordinate order, reference systems and nested positions. |
| [0.34 · 34A–C](#0340--scientific-and-machine-learning-types) | Validate numerical shapes, embeddings, probability distributions and units. | Compare logical shapes, sparse indices and explicit tolerances. |
| [0.35 · 35A–C](#0350--extended-adapter-types) | Require source-specific encodings and SQL dialect declarations. | Check shared logical values and reject missing source evidence. |
| [0.36 · 36A–C](#0360--reusable-constrained-types) | Define a named type once and specialize it across models. | Compare reusable and expanded declarations, diagnostics and generated types. |

**Dependencies.** The Arrow work builds from scalar layouts to collections, encodings and extensions in 0.17–0.20. Variant depends on the 0.20 extension checks. CSV establishes the streaming validation shared by the Parquet reader in 0.22 and SQL in 0.23. Spark in 0.24 reuses the same contract and test cases with distributed execution. [Arrow qualification](#full-arrow-type-coverage-before-10) can start after 0.22 independently. A 1.0 release requires a separate decision.

## Next work

Track [0.18 release qualification](docs/phases/0.18.md#18b--installed-evidence) against the [release record](docs/releases/0.18.0.md). The next proposed phase covers [composable dictionary and run-end encoding](#0190--composable-dictionary-and-run-end-encoding).

[Phase evidence](#planning-and-evidence-for-remaining-phases) · [Unscheduled readers](#reader-api-follow-ups) · [Validation proposals](#planned-validation-follow-ups) · [Earlier phase plans](#earlier-phase-plans)

## Node.js parity from 0.16

Apply [N1–N4](docs/phases/node-parity.md#required-checks-for-each-phase) alongside U1–U9. The [phase matrix](docs/phases/node-parity.md#closing-the-015-gaps) assigns every inherited portable gap to 0.16. Protect the stronger behavior wherever it already exists. Test JavaScript and TypeScript builders, contract exchange and execution independently. A feature available only by loading a Python export does not satisfy the authoring gate.

For every later proposal, identify the corresponding Node operation and tests when scheduling it. Keep host integrations such as pandas and Python decorators local to their runtime. Require the portable behavior on both bindings. Record exceptions and their evidence under [ADR-057](docs/DECISIONS.md#adr-057--2026-12-24--python-and-nodejs-feature-parity).

## Node.js integrations

Review these proposals alongside the named phases. Approve an integration only after defining the public API or example, supported versions, independent fixtures and performance controls. Deferring an integration leaves the [required Node work](docs/phases/node-parity.md#closing-the-015-gaps) in place.

| Phase review | Candidate | First decision and evidence |
|---|---|---|
| 0.17 · first | [Standard Schema v1](docs/phases/node-integrations.md#standard-schema) | Can one strict record adapter preserve types, aliases and bounded errors in both tRPC and Hono? |
| 0.17 · independent | [Worker threads](docs/phases/node-integrations.md#worker-threads) | Compare a bounded pool example with direct JSON and IPC calls. Measure queueing, copies and event-loop delay before considering a packaged helper. |
| 0.18 · first | [Streams and async iterables](docs/phases/node-integrations.md#streams-and-async-iterables) | Extend one-pass record handling to Node and Web Streams. Prove global row numbering, backpressure and cleanup on abort. |
| 0.18 · independent | [Fastify and Express](docs/phases/node-integrations.md#fastify-and-express) | Test parsed objects and raw uploads separately. Verify exact large integers on the raw route. |
| 0.19 · after async records | [PostgreSQL cursors](docs/phases/node-integrations.md#postgresql) | Validate an ordered query with bounded fetches. Prove the cursor closes on early exit and preserve exact driver values. |

Keep consumer dependencies optional. Prefer tested examples before adding framework or driver packages. The [integration plan](docs/phases/node-integrations.md) and [ADR-058](docs/DECISIONS.md#adr-058--2026-12-24--nodejs-integration-priorities) explain the priorities.

## 0.16.0 — full portable parity

[Published December 27, 2026 UTC](docs/releases/0.16.0.md#publication). See the [qualification results](docs/releases/0.16.0.md#qualification-matrix) for the criteria below.

> **User story** As a developer sharing a validation model between a Node service and a Python job, I want the same rules, exact findings and requested output regardless of where I author it.

Follow the [dedicated phase plan](docs/phases/0.16.md). Cover the union of the portable behavior in both 0.15 packages. Require independent fixtures and installed evidence for every row. Keep host-specific interfaces local and defer new layouts and optional integrations to later phases.

- **16A — authoring and inspection.** Add [ordered entries](docs/phases/node-parity.md#field-order) alongside immutable object builders. Verify TypeScript types, [v1 round trips and independent declarations](docs/phases/node-parity.md#contract-comparisons), inspection, support checks and [workspace guarantees](docs/phases/node-parity.md#workspace-estimates). Preserve the 14B artifact.
- **16B — records, columns and JSON.** Add JavaScript columns, [one-pass records](docs/phases/0.16.md#one-pass-records), explicit conversion and atomic normalization. Match Python on nullable binary JSON fields. Check [numeric inputs](docs/phases/node-parity.md#numeric-inputs) by host type and JSON token, and preserve logical output order.
- **16C — Arrow.** Match schema checks, strict execution, text conversion and typed output for all released portable layouts and supported combinations. Verify [timestamp and decimal precision](docs/phases/0.16.md#exact-temporal-and-decimal-output) across readers.
- **16D — rules and reports.** Cover predicates, ordered Arrow rules, embedded JSON in records and columns, summaries, escalation and statistics. Add Python opt-in JSON summaries and verify [late alias conflicts](docs/phases/0.16.md#alias-conflicts-and-json-summaries). Retain explicit unsupported combinations.
- **16E — release evidence.** Require zero unresolved portable differences, independent oracles, installed packages, compatibility tests and per-runtime regression measurements. Hand the verified fixtures to 0.17.

## Scope shared by the Arrow phases

In 0.17–0.20 and 0.22 each new layout needs a public native route on both installed bindings. Extend the portable declaration inventory for that phase, test exact round trips and keep the 14B fixture unchanged. Declare supported C Data, IPC and JS producer paths separately. A producer limitation needs a verified alternative route. A missing validator route blocks that layout's release.

Require strict validation and deterministic reports on both bindings. Use immutable builders for every new layout and parameter, with TypeScript declarations and inferred types where a logical host value exists. The 0.17 conversion gate covers Python and Node using the same explicit grammar. Limit later conversion and output work to the routes in the phase matrix. Each phase carries forward earlier fixtures and the [common release checks](#full-arrow-type-coverage-before-10).

## 0.17.0 — remaining Arrow scalar and byte layouts

[Published release](https://github.com/eddiethedean/licanius/releases/tag/v0.17.0) · [Installed verification](https://github.com/eddiethedean/licanius/actions/runs/52373075687)

> **User story** As an Arrow pipeline engineer, I want to validate Float16, fixed-size binary and view-backed text or bytes in the producer's declared layouts so I can work directly with those buffers and request typed output from text views when needed.

Extend the 15E route inventory for `Null`, `Float16`, `FixedSizeBinary`, `BinaryView` and `Utf8View`. Check these leaves directly and inside existing Struct and List layouts. Complete [strict validation](docs/phases/0.17.md#17a--strict-layout-checks) before [view conversion](docs/phases/0.17.md#17c--text-conversion-and-output), then qualify both under [17B](docs/phases/0.17.md#17b--installed-evidence). Collection layouts follow in 0.18.

- Validate all-null arrays against the declared null policy, reuse applicable finite-value and numeric rules for Float16, and support applicable byte and text rules over fixed-stride and view buffers. Keep byte width and layout exact in strict schemas.
- Validate `Utf8View` and `BinaryView` directly from inline and referenced buffers with the same logical rules as flat inputs. Extend the released Arrow text conversion API to explicitly declared `Utf8View` sources through the same checked view access, without repacking into an offset-based column. [Strict Arrow views](https://github.com/eddiethedean/licanius/issues/78) · [Utf8View conversion](https://github.com/eddiethedean/licanius/issues/81)
- **Node.js acceptance.** Extend builders, exports, schema checks and estimates to the five layouts. Verify explicit Arrow conversion and atomic normalized output on both installed bindings under 17C.
- **17A — correctness.** Verify Float16 extrema, signed zero, subnormals, NaN and infinities, exact binary widths, and UTF-8 rules against independent fixtures. Exercise empty and sliced inputs, inline and referenced views, multiple backing buffers, and malformed view lengths, offsets, and buffer references. Test the C Data and IPC metadata for the supported routes separately.
- **17B — release evidence.** Verify public ingestion on installed artifacts and run the matched layout benchmarks. Record producer and transport differences, bytes copied and managed scratch under the common gate.
- **17C — view parity and conversion.** Check the inline boundary, shared references, nulls and malformed view buffers. Compare strict view findings and explicit `Utf8View` conversion against paired offset-based fixtures, including invalid text, overflow, slices and late failure. Verify exactly-once input release, output atomicity and separate accounting for producer copies, scratch and retained normalized output. Benchmark from the caller's original input.

## 0.18.0 — Arrow collections and unions

> **User story** As a developer validating Arrow collections, I want rules to follow list ranges, map entries and the active union member so I can locate every failing logical item even when items share physical storage.

Follow the [0.18 phase plan](docs/phases/0.18.md) and its [declarations and exchange rules](docs/phases/0.18.md#declarations-and-exchange). Build on strict nested Arrow validation with the leaf types verified through 0.17. Add `LargeList`, `FixedSizeList`, `ListView`, `LargeListView`, `Map`, `SparseUnion`, and `DenseUnion`. Portable host mappings and discriminated unions follow in [0.30](#0300--portable-collections-and-unions).

- Extend collection-length and per-item rules, add map key and value rules, and dispatch union rules by the declared type ID. Check [explicit map uniqueness](docs/phases/0.18.md#map-uniqueness-and-limits) with separately budgeted state. Reject unsupported domains at compilation. Reuse the [nested occurrence and path contract](docs/CONTRACT.md#arrow-collections-and-planned-encodings-018019).
- Traverse `ListView` and `LargeListView` child ranges directly. Visit shared children once per logical occurrence under a [call-wide visit limit](docs/phases/0.18.md#logical-visit-limit). Check offsets and sizes and the applicable null-slot invariants before traversal. Keep child buffers borrowed. [Direct ListView validation](https://github.com/eddiethedean/licanius/issues/82)
- **Node.js acceptance.** Declare collection widths, child rules, map policies and union type IDs in JavaScript and TypeScript. Compare builder and loaded-plan paths in the occurrence example below.
- **[18A — correctness](docs/phases/0.18.md#18a--strict-validation).** Verify sliced offsets, empty and null parents, overlapping and out-of-order views, map non-null keys and sortedness metadata, and sparse and dense union tags, active children and offsets. Match the independent oracle on exact logical counts and paths when multiple occurrences share physical storage.
- **Occurrence example.** For list ranges `[0, 2)` and `[1, 3)` over child values `[2, 0, 3]` with an item rule `Gt(0)`, count two failures. At cap one retain row 0, item 1. The second failure is row 1, item 0.
- **[18B — release evidence](docs/phases/0.18.md#18b--installed-evidence).** Test each layout on installed artifacts. Stress large child arrays, repeated views, depth limits, and cap and budget boundaries. Measure logical occurrences and physical input size separately.

## 0.19.0 — composable dictionary and run-end encoding

> **User story** As a data engineer handling dictionary- and run-end-encoded Arrow data, I want to validate each logical occurrence directly from the encoded buffers so I can get exact counts and paths while keeping the data compressed.

Build on verified strict validation for the underlying value layouts. Extend dictionary and run-end validation from the released scalar subset to the available built-in value types and nesting combinations permitted by each covered Arrow transport. Phases 0.20 and 0.22 cover permitted combinations involving their respective extension types. Decoded output is outside 0.19.

- Apply underlying rules at each logical occurrence. Preserve global counts and paths through null indices, referenced nulls, null runs, clipped slices, and shared nested values. Use checked counters, bounded scratch, and borrowed buffers without expanding the input.
- **Node.js acceptance.** Compose encodings with supported child builders and retain exact index and run-end widths through export. Exercise predicates, summaries and group closure across eligible IPC batches.
- **19A — correctness.** Compare small fixtures with an independently expanded oracle. Cover front and tail slices, nested encodings, unused dictionary entries, repeated keys, dictionary changes across batches, and runs spanning many logical rows. Verify bounded failures for invalid metadata, count overflow, and late structural errors.
- **Encoding example.** A dictionary with values `[2, 0]` and indices `[0, 1, 1]` and runs ending at `[1, 3]` with values `[2, 0]` both represent `[2, 0, 0]`. With `Gt(0)` each must report rows 1 and 2 in that order. At cap zero both still count two failures.
- **19B — release evidence.** Exercise each permitted composition class through a public installed route on each binding. Record C Data and IPC restrictions separately. Stress large logical-to-physical ratios and measure managed scratch, physical input size, and logical throughput independently.
- **19C — dictionary text.** Verify strict validation of declared UTF-8 dictionaries against a flat-text oracle. Cover unreachable entries, invalid indexes, null keys and values, and dictionary replacement across batches. Benchmark low and high cardinalities with exact ordered findings, borrowed buffers and checked cache capacity where a cache is used. [Dictionary-encoded text](https://github.com/eddiethedean/licanius/issues/77)

## 0.20.0 — canonical Arrow extensions

> **User story** As an Arrow consumer, I want to catch a malformed extension declaration or a tensor whose dimensions disagree with its values before downstream processing.

Build on verified nested and encoded Arrow storage. Cover JSON, UUID, Bool8, Opaque, fixed-shape tensors, variable-shape tensors and Timestamp With Offset. Check extension identity and metadata before interpreting storage. Reject unsupported extensions explicitly, including Parquet Variant until [0.22](#0220--parquet-reader).

- **Node.js acceptance.** Declare and round-trip all seven extension identities and their storage parameters. Check missing metadata and invalid shapes independently of embedded JSON decoding.
- **20A — extension correctness.** Verify all permitted storage alternatives, encoding combinations, metadata and null policies for these seven types with independent positive and negative fixtures. Validate JSON syntax with bounded parser budgets, UUID storage, Bool8 nonzero truth semantics, Opaque external type identity and storage, UTC timestamps and minute offsets. Check tensor shapes and element counts with checked arithmetic, including overflow.
- **20B — extension release evidence.** Verify metadata survives each designated ingestion route on both installed bindings. Benchmark variable-shape tensors with valid and inconsistent shapes and record JSON parser controls. Measure parser and tensor scratch separately from producer buffers and any explicit output allocation. Retain these cases for the complete extension regression suite in 0.22.

## Reader API for 0.21 through 0.24

Use [one reader interface](docs/READERS.md#shared-reader-api-for-021-through-024) across the four phases. Construct a reader with `lc.csv.read`, `lc.parquet.read`, `lc.sql.read` or `lc.spark.read`. Use `reader.validate(model)` for diagnostics or `with reader.open_valid(model) as result` for accepted data and the same full report. Both operations take keyword-only `coerce=False` and `options=None`. Keep `result.report` and `result.rows_skipped` on the context result. Streaming readers finalize on exhaustion. Spark validates a stable snapshot before exposing the DataFrame.

Keep portable models usable across sources. Add [adapter-specific field types](docs/READERS.md#adapter-specific-field-types) for checks that need original tokens or source metadata. Test each with equal logical values in different representations.

Run [filtered read preflight](docs/READERS.md#filtered-read-preflight) with `operation="filter"` on every reader. Reject dataset rules before acquisition. Verify the [same four orders](docs/phases/csv-reader.md#reuse-checks) across all phases, including caps of zero and one and the case where two rejected rows produce three findings.

## 0.21.0 — native CSV ingestion

> **User story** As a pipeline maintainer, I want to validate a CSV as it arrives in Python or Node.js and choose between a report, typed rows and a stream of accepted records.

Ship `lc.csv.read()` through standalone `licanius.csv` and the `licanius[csv]` extra. Include CSV in the existing npm package. Keep automatic inference and general DataFrame readers out of scope. Build on the reader lifecycle and shared text conversion rules, and verify parity for portable models supported by CSV. Ship file streaming, atomic normalization and accepted-record output in both bindings. Apply [V1–V7 to the npm package](docs/phases/csv-reader.md#nodejs-acceptance) with Node streams and the shared Rust scanner. Keep the Python file-like and pandas checks. [CSV implementation milestones and acceptance gates](docs/phases/csv-reader.md#implementation-milestones) · [Enhancement #86](https://github.com/eddiethedean/licanius/issues/86)

Check [quoted and unquoted strings](docs/phases/csv-reader.md#adapter-specific-types) while the scanner still has the original field spelling.

Use CSV to prove that [streaming validation and reporting](docs/phases/csv-reader.md#shared-streaming-validation) can serve other readers. Under V2 and V7, feed the same Rust validation state from the CSV scanner and a test source of batched rows. Both must identify the same accepted rows and count every finding, even when the caller retains no error details. Hand these cases to the [0.22 Parquet reader](#0220--parquet-reader) and [0.23 SQLAlchemy reader](#0230--sqlalchemy-reader).

The revised 0.21 slot retains the V6 performance targets approved on December 21, 2026. On the matched million-row Python fixtures, require at least 2× speedups over `DictReader` plus Licanius for the primary validation and normalization cases. For pandas filtering, require at least 15% lower median peak RSS than the whole-file Arrow path at both rejection rates, with median runtime ceilings of 1.10× for sparse rejection and 0.80× at 50% rejection. [Approved workloads and baselines](docs/phases/csv-reader.md#approved-performance-targets)

<a id="0220--parquet-variant"></a>

## 0.22.0 — Parquet reader

> **User story** As a lakehouse engineer, I want to check a Parquet file against my model, consume accepted rows as Arrow batches and see every failure count across the row groups I selected.

Use [`lc.parquet.read()`](docs/phases/parquet-reader.md#first-workflow) for footer checks, validation, atomic normalization and accepted batches. Reuse the streaming state established in 0.21. Keep the canonical [`arrow.parquet.variant` extension](https://arrow.apache.org/docs/format/CanonicalExtensions.html#parquet-variant) on its own 22A–B checks so ordinary files need no Variant data.

Add an optional [Parquet decimal declaration](docs/phases/parquet-reader.md#adapter-specific-types) to verify the storage type in the footer before reading values.

- **22C — footer and batch input.** Check names and physical types before decoding data pages. Prove the decoder selects exactly the bound leaves or reject ambiguous projections before decoding. Read only selected row groups. Preserve logical row positions across batches. [P1–P2](docs/phases/parquet-reader.md#22c--footer-and-batch-input)
- **22D — accepted batches.** Stream original accepted values through `open_valid(model)` and expose the complete report and skipped count after exhaustion. Test cancellation and late errors. [P3](docs/phases/parquet-reader.md#22d--accepted-batches-and-reporting)
- **22E — installed evidence.** Verify PyArrow consumers and Node batch parity, then measure pruning, memory and end-to-end throughput. [P4–P5](docs/phases/parquet-reader.md#22e--installed-evidence)

### Parquet Variant

- **Node.js acceptance.** Build and exchange all three Variant forms and check paths and exact counts on the installed npm package. Rerun the cumulative matrix, including records, columns, JSON and CSV, before final qualification.
- **22A — Variant correctness.** Cover unshredded, shredded and mixed storage in one release. Validate extension metadata, recursive storage schema, permitted encodings for Variant metadata, encoded metadata and value bytes, and agreement between binary and typed values. Resolve fields by name. Distinguish Arrow null, a present Variant null and an absent shredded field. Compare independent fixtures for primitive mappings, nested arrays and objects, malformed offsets and payloads, and conflicting representations. Verify deterministic logical paths, exact counts, depth and budget boundaries, and distinct outcomes for extension conformance errors and user rule failures.
- **22B — Variant release evidence.** Verify preservation of metadata and public ingestion for each form on both installed bindings. Compare equivalent logical data across forms and payload sizes. Account separately for decoding scratch, producer and transport memory and any explicit output allocation. Rerun the seven 0.20 extension families alongside Variant and hand the full matrix to final qualification.

## 0.23.0 — SQLAlchemy reader

> **User story** As a pipeline maintainer, I want to consume valid rows through familiar SQLAlchemy result methods and see why other rows in my query were rejected.

Check [declared VARCHAR and NUMERIC parameters](docs/phases/sql-reader.md#adapter-specific-types) on selected expressions. Start [dialect-specific types](docs/phases/sql-reader.md#sql-dialects) with PostgreSQL CITEXT and test rejection on SQLite.

- **23A — one ordered result.** Add optional `licanius.sql`. Execute a Core statement once per pass and reuse [CSV's streaming validation](docs/phases/csv-reader.md#shared-streaming-validation) across bounded fetches. Keep the caller's connection and transaction under caller control.
- **23B — accepted rows.** Use `open_valid(model)` for original rows, mappings and partitions. Publish the full report and skipped count after exhaustion. Check late failures and early close.
- **23C — installed evidence.** Replay ordered results with a Node cursor, compare both bindings against the shared oracle and measure driver buffering separately. Retain the fixture for Spark. [SQL reader plan](docs/phases/sql-reader.md)

## 0.24.0 — Spark DataFrames

> **User story** As a Spark developer, I want to validate a batch with the same Licanius model, pass accepted rows to downstream Spark operations and get a report for the complete batch.

Check [Spark integer and Boolean field types](docs/phases/spark-reader.md#adapter-specific-types) with explicit schema nullability independent of row-level null handling.

- **24A — native expressions.** Compile supported rules to PySpark columns. Verify null handling, diagnostic precedence and explicit rejection of unsupported plans before scanning.
- **24B — DataFrame and report.** Expose `result.frame`, the full report and the skipped count together on entry to `open_valid`. Require a deterministic total order for row details. [Check ordering values on the snapshot](docs/phases/spark-reader.md#failure-stages) before publishing results. Keep source rows distributed.
- **24C — installed evidence.** Compare real Spark runs across partition layouts and retries against independent expectations and Python and Node contract results. Measure summary and ordered execution separately. [Spark reader plan](docs/phases/spark-reader.md)

## Constraint phases from 0.25 through 0.28

Use the [shared constraint contract](docs/phases/dataset-fundamentals.md#shared-constraint-contract) on both bindings. The first three phases apply to whole inputs. Keep [filtered reads](docs/READERS.md#filtered-read-preflight) restricted to row-local rules. In 0.28 a complete list can be checked before releasing its row. Keep the [ordered rules](docs/guide/DATASETS.md) and their existing diagnostics intact.

## 0.25.0 — dataset fundamentals

> **User story** As a pipeline owner, I want to catch duplicate orders and incomplete extracts even when they arrive in several batches.

- **25A — keys.** Add `Unique`, `PrimaryKey` and `NoDuplicates` for unsorted data. Verify composite keys, null policy and late duplicates. [Issue #95](https://github.com/eddiethedean/licanius/issues/95)
- **25B — coverage.** Add `RowCount`, `DistinctCount`, `NullCount`, `Completeness`, `RequiredValues` and `DuplicateRate`. Report failed bounds even on empty inputs where defined.
- **25C — installed evidence.** Check finalization, exact counts under caps, key storage and explicit budget failure. [Dataset plan](docs/phases/dataset-fundamentals.md)

## 0.26.0 — unordered groups and aggregates

> **User story** As a billing analyst, I want to reconcile invoices by customer without sorting the extract or losing its original row numbers.

- **26A — grouping.** Add unordered `GroupCount` and `GroupSum`, `Frequency`, `UniqueWithin`, `GroupDistinctCount`, `GroupUnique` and `FunctionalDependency` using the 0.25 key rules. [Issue #94](https://github.com/eddiethedean/licanius/issues/94)
- **26B — aggregates.** Check `Sum`, `Mean`, `Minimum` and `Maximum` on the full input or by key. Compare exact integer and fixed-scale decimal values.
- **26C — installed evidence.** Test interleaved groups, skew, final ordering and cancellation of positive and negative terms. [Grouping plan](docs/phases/unordered-groups.md)

## 0.27.0 — referential integrity

> **User story** As an importer, I want to identify orphaned orders, conflicting IDs and missing rows against a known reference snapshot.

- **27A — references.** Bind named reference snapshots outside the portable contract. Verify [ordered target paths, types and policies](docs/phases/referential-integrity.md#27a--build-and-bind-references) before source access. Reuse 0.25 key equality and resource accounting.
- **27B — comparisons.** Add `ForeignKey`, `Disjoint` and `RowCountMatch`. Preserve source coordinates and distinguish reference setup failures from invalid source rows. [Issue #95](https://github.com/eddiethedean/licanius/issues/95)
- **27C — installed evidence.** Test snapshot reuse, missing references, cancellation and cleanup across both bindings. [Reference plan](docs/phases/referential-integrity.md)

## 0.28.0 — collection constraints

> **User story** As an order processor, I want to check line items and required tags before forwarding each order.

- **28A — list values.** Add `UniqueItems`, `SortedItems`, `ContainsAll` and `ContainsAny` with deterministic positions inside each list.
- **28B — relationships.** Add `DisjointItems` across sibling lists and `ItemCountWhere` for bounded counts of matching items.
- **28C — installed evidence.** Verify logical paths, per-row workspace reuse and filtering on readers that support the declared lists. [Collection plan](docs/phases/collection-constraints.md)

## Type phases from 0.29 through 0.36

The [type contract](docs/CONTRACT.md#planned-type-families) applies across these eight phases. Use built-in declarations and existing constrained aliases for common values. Add source requirements only when the representation matters. In 0.36 expose reusable named definitions to application authors after exercising the same composition rules in the earlier phases.

## 0.29.0 — identifiers and network types

> **User story** As an event producer, I want the same identifier to survive a CSV import and a typed database round trip.

- **29A — Identifiers.** Add native `UUID` and `ULID` while retaining the existing `Uuid()` string check.
- **29B — Network values.** Add `IPv4`, `IPv6`, `IPAddress`, `IPNetwork`, `MACAddress`, `Hostname` and `DomainName`.
- **29C — Installed evidence.** Compare canonical values, syntax failures and key equality under explicit conversion. [Phase plan](docs/phases/identifiers-network.md)

## 0.30.0 — portable collections and unions

> **User story** As an API developer, I want to model tagged messages and dynamic fields once across records and JSON.

- **30A — Categories and containers.** Add `Literal`, `Enum`, `Map`, `Tuple` and `Set` with deterministic logical paths.
- **30B — Alternative and JSON values.** Add `Union`, `DiscriminatedUnion`, `JsonValue` and `JsonObject` with bounded traversal.
- **30C — Installed evidence.** Verify Python and TypeScript narrowing, unsupported representations and nested diagnostics. [Phase plan](docs/phases/portable-collections.md)

## 0.31.0 — financial and business types

> **User story** As an importer, I want to reject malformed business identifiers and preserve currency and decimal scale.

- **31A — Amounts.** Add `Money`, `Percentage` and `Ratio` with explicit units, scale and exact comparisons.
- **31B — Codes and identifiers.** Add `CurrencyCode`, `CountryCode`, `LanguageCode`, `IBAN`, `ISBN`, `GTIN` and `E164PhoneNumber`.
- **31C — Installed evidence.** Check reference revisions, lexical forms and independent check-digit fixtures offline. [Phase plan](docs/phases/business-types.md)

## 0.32.0 — temporal and range types

> **User story** As a reporting analyst, I want to validate reporting periods and business dates against an explicit calendar.

- **32A — Calendars.** Add `Year`, `YearMonth`, `Quarter`, `ISOWeek`, `TimeZone`, `UTCOffset` and `BusinessDate`.
- **32B — Ranges.** Add `Interval[T]`, `DateRange` and `TimestampRange`. Preserve the existing scalar `Range` constraint.
- **32C — Installed evidence.** Check calendar boundaries, open endpoints and equivalent instants across zones. [Phase plan](docs/phases/temporal-ranges.md)

## 0.33.0 — geospatial types

> **User story** As a mapping developer, I want to catch reversed or out-of-bounds coordinates before publishing locations.

- **33A — Coordinates.** Add `Latitude`, `Longitude`, `Coordinate`, `Point` and `BoundingBox`.
- **33B — Geometry.** Add `Geometry`, `GeoJSON` and `Geohash` with explicit scope and traversal limits.
- **33C — Installed evidence.** Test antimeridian crossings, geometry paths and invalid coordinate sequences. [Phase plan](docs/phases/geospatial-types.md)

## 0.34.0 — scientific and machine learning types

> **User story** As a model pipeline owner, I want to catch malformed embeddings and invalid probability outputs at ingestion.

- **34A — Shapes.** Add `Vector`, `Embedding`, `Matrix`, `Tensor` and `SparseVector` with explicit element and shape rules.
- **34B — Domains.** Add `Probability`, `ProbabilityDistribution` and `Quantity` with explicit tolerance and unit policies.
- **34C — Installed evidence.** Compare dense, sparse and supported Arrow tensor representations against independent numerical controls. [Phase plan](docs/phases/scientific-types.md)

## 0.35.0 — extended adapter types

> **User story** As an integration maintainer, I want to verify the source declaration as well as the decoded value.

- **35A — SQL dialects.** Extend PostgreSQL, MySQL and SQL Server types under their own SQL namespaces.
- **35B — Files and Spark.** Check CSV token formats, Parquet storage and Spark decimal, nested and timestamp declarations.
- **35C — Installed evidence.** Require real server and producer fixtures, wrong-dialect checks and portable controls. [Phase plan](docs/phases/extended-adapter-types.md)

## 0.36.0 — reusable constrained types

> **User story** As a library author, I want to publish one business definition that consumers can refine without changing other models.

- **36A — Definitions.** Add immutable named types over existing declarations and compatible constraints.
- **36B — Composition.** Support refinements, nested reuse, inspection and lossless portable exchange.
- **36C — Installed evidence.** Match explicit declarations in both bindings without per-value callback dispatch. [Phase plan](docs/phases/constrained-types.md)

## Planning and evidence for remaining phases

- Start each approved phase with one runnable public workflow and independent expected results. Include a successful and a failing case. For phases with explicit output, verify the output and a late failure. Use the workflow in the documentation and installed-artifact smoke tests.
- Publish a support table for the interfaces introduced or changed by the phase. Record each source representation, target type and parameters, mode, exact output or report behavior, and unsupported boundaries. Record any differences between native types and their exact host representations.
- Extend a shared conformance corpus with small independently authored fixtures. Record the schema or artifact version, input and route, expected normalized values or failure, exact count and capped order, and any reproducible seed. Reuse unchanged cases through later entry points. Keep original exported artifacts with their exporter versions and hashes. Record managed workspace for the tested path and configuration. Keep generated benchmark datasets in reproducible release evidence.
- Extend the 15E producer and transport inventory. For each risky layout, record the fixture, producer/version, transport, public route, observed layout and metadata, copies and evidence status. Probe risky routes such as overlapping ListView ranges and Parquet Variant before implementation. Route probes document representability. Release conformance requires the independent oracle on an installed artifact through each declared route. See the [Arrow qualification milestone](#full-arrow-type-coverage-before-10).
- Confirm the primary end-to-end case and a small regression set before tuning, with a matched baseline where available and the acceptance criterion recorded in the phase plan. Retain the wider workload and correctness gates. Record input, copied bytes, managed scratch, retained output and sampled RSS separately where applicable. [Benchmark selection](docs/PERFORMANCE.md#primary-workloads-for-remaining-phases)

| Phase | Installed workflow | Fixture handoff | Primary benchmark case |
|---|---|---|---|
| 0.16 | Author and exchange one order model, then validate and normalize equivalent records, columns, JSON and Arrow. | Frozen 0.15 fixtures, matched reports and typed offset-based outputs for 0.17. | Separate report-only scans, [normalization with explicit limits](docs/phases/0.16.md#benchmark-limits) and default-limit failures. Use 0.15 controls for existing routes. |
| 0.17 | Validate all five layouts and explicitly convert text views. | [Six-row order fixture](docs/phases/0.17.md#first-workflow), offset controls, scalar boundaries and malformed references. | [1M text views](docs/phases/0.17.md#measurements-and-handoff) from original input to report with 1,000 length failures. |
| 0.18 | Validate overlapping list ranges and report failures at each logical occurrence. | Shared-child and active-variant fixtures for encoded nesting. | [1M overlapping ListView rows](docs/phases/0.18.md#measurements-and-handoff) with 2M logical visits. Record physical slots and bytes separately. |
| 0.19 | Validate compressed nested data in its declared dictionary and run-end layouts. | Encoded and equivalent expanded fixtures for extension storage. | A high expansion-ratio encoded workload to report. |
| 0.20 | Check canonical extension metadata and values, including variable-shape tensors. | Valid and malformed extension metadata, shapes and encoded storage for 0.22 and qualification. | Variable-shape tensors to report, varying element counts at fixed row count. |
| 0.21 | Stream a CSV file to a report, normalized rows or accepted bytes in Python and Node.js. | Independent CSV corpus, matching reports, typed output, accepted bytes and Python pandas integration. | 1M rows from before file open through each result. For accepted bytes require drained EOF, final report and skipped count. Include a slow Node consumer and a separate Python DataFrame measurement. |
| 0.22 | Drain accepted Parquet batches and validate three Variant forms. | CSV orders split across row groups for SQL and Spark. Independent Variant paths and counts for Arrow qualification. | 1M rows from a wide file to drained output and report. Measure mixed Variant storage separately against single-form controls. |
| 0.23 | Drain a SQLAlchemy result and a Node cursor with rejected rows across fetch boundaries. | Ordered CSV cases, typed values, accepted positions and exact reports for Spark. | 1M ordered rows from query execution through exhaustion. Record first accepted row latency and driver buffering. |
| 0.24 | Validate a Spark batch and consume the accepted DataFrame. | Repartitioned results and ordered findings checked against the 0.23 corpus and both bindings. | 1M rows through a complete report and accepted output action. Measure ordering and snapshot costs separately. |
| 0.25 | Check a late duplicate and a missing required region. | Composite keys, nulls and exact rate boundaries for grouping and references. | 1M orders with varying distinct key counts, plus a constant-space row-count control. |
| 0.26 | Reconcile interleaved invoices and check one currency per customer. | Reusable keys and grouped totals with independently calculated expected results. | 1M transactions with varied skew and group counts, compared with an ordered control on sorted data. |
| 0.27 | Validate orders against customer and blocked-ID snapshots. | Missing, repeated and conflicting keys for list membership tests. | 1M probes against varied reference sizes. Measure snapshot construction and reuse separately. |
| 0.28 | Check repeated items and overlapping tags before forwarding orders. | Portable lists, repeated logical views and capped item paths for regression tests. | 1M orders with fixed total item visits and varied maximum list lengths. Measure validation and filtered output separately. |
| 0.29 | Validate native identifiers, addresses and networks. | UUID bytes, IP families and lexical boundary cases for SQL. | 1M identifiers and addresses. Separate strict native checks from text parsing and normalization. |
| 0.30 | Describe categorical, structured and alternative values across readers. | Tagged events, maps and heterogeneous tuples for domain models. | 1M messages with variable fan-out. Compare explicit models and tagged dispatch at fixed logical visits. |
| 0.31 | Validate money, ratios, business identifiers and standard codes. | Exact amounts, reference revisions and leading-zero identifiers. | 1M invoice lines. Measure prepared membership, exact amount checks and identifier parsing separately. |
| 0.32 | Check calendar periods, time zones, business days and typed intervals. | Typed range bounds, open endpoints and calendar fixtures for SQL. | 1M periods and intervals across leap years and zone transitions. Isolate calendar setup. |
| 0.33 | Check coordinates, bounding boxes and structured geometry. | Ordered pairs and nested coordinate arrays for numeric shape checks. | 1M points and a fixed total of 1M vertices with varied nesting. Track logical visits. |
| 0.34 | Validate numerical shapes, embeddings, probability distributions and units. | Shape declarations, indexing and numerical tolerances for adapter and custom type checks. | Fixed total scalar visits across variable shapes and sparsity. Time norm and distribution checks separately. |
| 0.35 | Require source-specific encodings and SQL dialect declarations. | Source-specific definitions and unsupported mappings for constrained-type composition. | 1M equivalent values per reader. Isolate metadata binding, token checks and decoding from logical validation. |
| 0.36 | Define a named type once and specialize it across models. | Named and fully expanded schemas for future compatibility and regression checks. | Compare cold compilation, contract loading and repeated 1M-row scans with equivalent explicit constraints. |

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
- Apply U1–U9 to each feature phase. From 0.16 onward, including CSV in 0.21, record separate installed Python wheel and npm artifact evidence from the same approved release commit. Apply the [distribution gates for both bindings](docs/RELEASING.md#planned-npm-release-gates). Record evidence as each phase ships. Resolve portable regressions before release and track additional Arrow layouts under the approved coverage plan.
- Carry parser and FFI fuzz, property and sanitizer coverage, portability and reproducible-build checks, API review, and stress and leak tests in the phases that introduce or change those paths. Record trust boundaries, release evidence and independent review of changed unsafe boundaries.
- For phases that change Python Arrow ingestion or execution, verify compatibility on installed wheels across the declared producer, version and OS matrix. Exercise PyArrow and Polars, and pandas on documented Arrow paths. Verify ownership and exactly-once cleanup across repeated and concurrent independent calls, producer failures, and supported cancellation or interruption paths. Repeat this matrix during final qualification.

### Final qualification milestone

After 0.22, reconcile all matrix entries with the current Arrow specification and rerun the complete portable parity checks. Record each result against the exact released artifacts. All checks remain pending.

| Review | Required evidence |
|---|---|
| Correctness | Rerun cross-type and cross-binding regressions. Verify native scalar parity and advertised SIMD hardware. Include at least 10,000 fixed-seed generated valid batches across layouts. |
| Ownership and scale | Exercise 1,000 repeated import and release cycles with exactly-once lifetime assertions and no measured monotonic managed growth. Include representative 100M-row stress cases and large reports. |
| Performance | Rerun the primary matrix on a dedicated host. Record RSS method and uncertainty, revalidate public performance claims and resolve regressions under the performance policy. |
| Release readiness | Audit compatibility, dependencies, licensing, reproducibility and security review. Rehearse the release workflow and close release-blocking defects and evidence gaps. |

Completing qualification makes 1.0 eligible for a separate maintainer decision.

## Reader API follow-ups

Track unnumbered proposals in [GitHub enhancement issues](https://github.com/eddiethedean/licanius/issues?q=is%3Aissue+is%3Aopen+label%3Aenhancement). Apply the [parity checks](#nodejs-parity-from-016) when assigning versions. For example, schedule JSON Lines, tuple input and expanded dataset rules on equivalent Node routes alongside Python. They do not expand the gates of the [scheduled phases](#release-sequence).

- **[Application settings](docs/phases/application-settings.md).** Extend typed reader settings with nested configuration, collections, custom objects, dictionary loading and export, aliases and opt-in conversion.
- **[Advanced format composition](docs/phases/format-composition.md).** Start with embedded JSON in Arrow text columns and verify ownership of decoded struct and list output.
- **[Standalone formats](docs/phases/standalone-formats.md).** Evaluate independent encoder and decoder protocols and bounded single-value operations.
- **[Custom decoders](docs/phases/custom-decoders.md).** Design the shared `DecodeContext` and evaluate the trusted `lc.decoder()` wrapper for record fields.
- **[Collection builders for custom decoders](docs/phases/decoder-builders.md).** After evaluating custom decoders and their limits, compare nested packet parsing with and without optional list and dictionary builders. Verify shared sibling limits, duplicate rejection before dispatch, snapshot ownership, typed results and failure cleanup. Measure the added cost against ordinary Python collections. This work is independent of 0.13.
- **[Ordered dataset rules on records and JSON](docs/phases/record-dataset-rules.md).** Run `Monotonic`, `SequenceStep` and group rules on records and JSON with the same findings as strict Arrow. Moved out of 0.13 by ADR-046.
- **[Exact summaries on every reader](docs/phases/exact-summaries.md).** Extend summaries to embedded JSON in records and columns, optimize counters and checkpoints, and evaluate enabling summaries by default. Python and Node.js support opt-in standalone JSON summaries as of 0.16.
- **[JSON Lines reader](docs/phases/ndjson-reader.md).** Add `lc.json.read_lines()` to the JSON wheel for newline-delimited objects from bytes or one-pass chunks. A malformed line is a row finding, and scratch is bounded by one line.
- **[Tuples reader](docs/phases/tuples-reader.md).** Add `lc.records.read_tuples(rows, header=...)` to the records wheel for positional rows such as DB-API cursors, with arity findings per row.
- **[Objects reader](docs/phases/objects-reader.md).** Add `lc.records.read_objects()` to the records wheel for dataclass, attrs and `NamedTuple` instances, reading declared fields from instance storage without running user code.
- **[DataFrame sources](docs/phases/dataframe-sources.md).** Certify Polars, pandas and DuckDB as `lc.arrow.read` producers, read immutable frames more than once and document their exported Arrow types.
- **[Adapter extensions](docs/phases/adapter-extensions.md).** Evaluate additional token, host representation and physical constraints beyond the [scheduled reader types](docs/READERS.md#adapter-specific-field-types).

## Planned validation follow-ups

These features have scoped acceptance criteria. Assign release versions when their phase plans are approved. The full Arrow type coverage gate remains the prerequisite for the 1.0 stability review.

- **Advisory rules and rollout policies.** After scoped dataset rules, allow explicitly selected rules to emit advisory findings while strict enforcement remains the default. Record separate exact advisory and blocking counts. Define precedence when both severities apply, and reserve bounded details so advisory volume cannot crowd out blocking findings. Verify an advisory-to-enforced policy change, mixed findings at caps zero and one, and parity across batching and workers.
- **Nested and scoped streaming failure output.** Extend the [proposed failure stream](https://github.com/eddiethedean/licanius/issues/98) once the relevant nested, row and dataset scopes are supported. Carry typed logical paths for nested failures and explicit scope for row and dataset findings. Define deterministic ordering, end-of-input handling for dataset findings and how a caller can identify rejected rows without an input-sized bitmap. Verify exact counts and paths, bounded buffering, slow-consumer behavior and cleanup on early exit.
- **Schema-driven test fixtures.** Build on the portable artifact and cross-binding tests to generate deterministic valid boundary cases and focused invalid cases with expected codes and paths. Start with numeric extrema, nullability, nested values and physical layout mismatches. Verify reproducibility and Python/Node parity on installed artifacts. Keep independently authored fixtures and oracles in the release gates.

## Future nested-model phases

[Phase 0.30](docs/phases/portable-collections.md) now covers literal annotations, host mappings, fixed heterogeneous tuples and discriminated unions. [Phase 0.36](docs/phases/constrained-types.md) adds application-defined constrained types.

Recursive model declarations with checked cycle and depth limits and statically parameterized generic models remain unscheduled. Apply the [future nested contract](docs/CONTRACT.md#future-nested-model-extensions) before assigning either a release.

## Explicitly deferred / research queue

Deferred readers: Avro and ORC. Revisit ORC as a thin Arrow reader after [Parquet in 0.22](docs/phases/parquet-reader.md) ships, and Avro when a native decoder or a supported Arrow route exists. Deferred topics include GPU, persistent validation attestations or trusted statistics skipping, distributed execution beyond the [0.24 Spark batch reader](#0240--spark-dataframes), implicit coercion/repair, schema inference, monitoring/dashboards, custom Python callbacks in hot native paths, and comprehensive free-threaded CPython support. New scope needs an ADR, revised phase gate and reproducible evidence.

## Earlier phase plans

These historical plans preserve the acceptance criteria and benchmark handoffs for 0.1–0.15. Consult the [release records](docs/releases/index.md) for publication status and the [Python](docs/API.md) and [Node.js](docs/NODE_API.md) references for shipped APIs.

### Scope after 0.13

The [0.12.2 release record](https://github.com/eddiethedean/licanius/blob/v0.12.2/docs/releases/0.12.2.md) and [0.12.2 API](https://github.com/eddiethedean/licanius/blob/v0.12.2/docs/API.md) provide the baseline for the breaking 0.13.0 redesign.

[ADR-032](docs/DECISIONS.md#adr-032--2026-12-06--narrow-the-feature-release-roadmap) records which proposals moved out of the release plan. [ADR-033](docs/DECISIONS.md#adr-033--2026-12-06--ship-complete-feature-sets) records how related work is grouped. [ADR-034](docs/DECISIONS.md#adr-034--2026-12-06--assign-matching-enhancements-to-existing-phases) records additions from the enhancement backlog.

The [0.13 reader API](docs/READERS.md) is the baseline for 0.14. For later phases, build on the [portable contracts and columns reader](docs/releases/0.14.0.md). [ADR-044](docs/DECISIONS.md#adr-044--2026-12-18--reader-first-python-api) recorded the earlier sequence through 0.19. [ADR-047](docs/DECISIONS.md#adr-047--2026-12-19--ship-the-columns-reader-in-014) adds columns to 0.14 and [ADR-048](docs/DECISIONS.md#adr-048--2026-12-21--separate-parquet-variant-qualification) originally placed Variant in 0.21. [ADR-059](docs/DECISIONS.md#adr-059--2026-12-24--dedicate-016-to-portable-parity) now places it in 0.22.

| Release and gates | What ships together | Depends on | Outside this release |
|---|---|---|---|
| [0.14 · 14A–E](#0140--portable-validation-contracts) | Python contract export and loading, scalar runtime compiler, required columns reader and standalone dotted Python imports | 0.13 resolved models and readers | Node, schema evolution tools, new validation rules |
| [0.15 · 15A–G](#0150--nodejs-arrow-validation) | Immutable JavaScript and TypeScript builders and strict Arrow IPC, Arrow JS table, JavaScript records and JSON validation, plus Python records and JSON reader optimizations | Original 14B artifact and existing Python fixtures | Node contract export, normalization, new Arrow layouts |

### Earlier workflows and benchmarks

| Phase | Installed workflow | Fixture handoff | Primary benchmark case |
|---|---|---|---|
| 0.6 | Validate flat JSON orders in strict mode and normalize explicitly. | Exact integer, string coercion and late failure cases for 0.7. | 1M flat orders from raw bytes to report. |
| 0.7 | Validate an order with nested products through Python, Arrow and JSON. | Equivalent sources with aliases, nulls and a capped late child failure for predicates and portable contracts. | 500K nested JSON orders from bytes to report. |
| 0.8 | Validate a typed Arrow batch containing timestamps and fixed-scale decimals. | Exact temporal and decimal domains and boundary fixtures for conversion and Node. | Full validation of a timestamp and Decimal256 workload. |
| 0.9 | Check a borrowed text column and explicitly build typed output. | Shared exact outputs and host precision limits for view conversion. | Offset-based Arrow text from caller input to report on sparse invalid data. |
| 0.10 | Apply a predicate to sibling fields of each product in an order. | Mixed item and leaf findings with exact paths and prefix for portable rules. | Nested item predicates over Arrow with sparse violations. |
| 0.11 | Detect a sequence gap and reconcile account counts and totals across Arrow batches. Repeat with a subclass (planned). | Ordered batches with group closures, wraparound, exact integer and decimal totals and an equivalent inherited schema. | 1M streamed events with sparse sequence and group-sum findings. |
| 0.12 | Compile an order model and check capabilities before validating records, Arrow and JSON. | Internal schema examples, adapter conformance cases, migration guide and installation matrix. | First and repeated reports for the same 1M orders on each route against 0.11. |
| 0.13 | Pass an order model to multiple readers and reuse a locked source for validation and normalization. | Lifecycle traces, independent cross-format reports, projected output, typed examples and migration cases. | First and repeated reports for 1M orders against 0.12.2, with reopening and normalization timed separately. |
| 0.14 | Export and reload an order contract, then validate records and equivalent columns. | Original installed export, hash, adapter matrix, Arrow IPC fixtures and independent expectations for 15D. | Artifact bytes to first report, separating load and preparation. Also measure columns against caller transposition under C6. |
| 0.15 | Validate the same orders using a Python contract, the same fluent schema in JavaScript and TypeScript. | Verified native route inventory and matched reports for later Arrow layouts. | Caller-owned Arrow JS table to report, including preparation and copies. |

### 0.1.0 — strict primitive validation

**Outcome:** a small trustworthy validator for already-loaded Arrow-compatible data.

Implementation sequence, API baseline, protocol/ownership policy and gate evidence are specified in the [0.1 implementation plan](docs/phases/0.1.md). Work packages P01–P07 are reviewable increments of this release.

Scope:
- Define declarative Python schema compilation and native model for UInt8, UInt64, Float64; required and nullable fields, inclusive and exclusive numeric bounds (`Ge`, `Gt`, `Le`, `Lt`, inclusive `Range`), finite floats, and reusable positive/negative/nonnegative/nonpositive float aliases. Combine bounds at compilation. Use the documented 0.1 API and error-code baseline; finalize deviations in ADR-008 before release; see proposed [contract](docs/CONTRACT.md#basic-constraints-and-reusable-types).
- Normalize supported Python type annotations to canonical Licanius descriptors at schema compilation (`float` → `Float64` initially). Explicit widths remain available; aliases never cast or infer input representations. Introduce other Python aliases when their canonical types ship; see [annotation mappings](docs/CONTRACT.md#python-annotation-mappings).
- Exact ordered names and Arrow physical types; nullable metadata flags do not override declared value nullability. Never request a conversion schema or coerce. Accept conforming CPU Arrow array/stream capsules for record batches, tables and finite one-pass streams, consuming each stream to observed exhaustion. Chunked tables must be correct, with global row numbers; unsupported root struct shapes, encodings, producers and types reject. Direct Polars is a supported producer only after the conformance tests pass.
- Scalar Rust checks, deterministic ordered error prefix, checked exact counts and explicit budget (default 64 MiB, cap 100; preflight before export). No parallelism yet; keep scalar reference permanently.
- Define Python/native separation, typed immutable compiled schema, fail-safe error classes. Document copying at producer boundary vs no copying within consumer.
- Make schema mismatches actionable: explain expected and actual physical types, Python alias normalization, missing/extra/order mismatches, and valid explicit descriptor alternatives. Provide a metadata-only schema check (`check_schema`) with bounded deterministic details. Add a schema workspace estimate with an itemized native reservation and required bytes on budget failure when computable before consumption. Provide readable report summaries and `raise_for_errors()`.
- Decide project license, Python/package/platform support, Rust MSRV and ownership/publication setup; publish 0.1.0 only after those decisions.

Phase gates:
- **1A:** complete scalar oracle for all three types; boundaries (integer min/max, signedness mismatch, strict float, NaN/±inf), nullability, empty data, slices, multi-batch counts, schema mismatch, unsupported type, budget exact/one-byte-short. Prove `float` alias parity with `Float64`, including ranges, nullable annotations and physical-type rejection.
- **1B:** address identity for supported primitive buffers and validity bitmap; producer release called once on successful import, rejection, early failure and exception (including midstream failure); no retention after call. Verify the stable-buffer caller/producer contract and import behavior for shared writable backing. Native FFI invariants reviewed.
- **1C:** on three-column layouts, cap 100: bounded managed workspace target ≤ 64 KiB with single worker for 100K–5M rows; 5M valid and 1M all-invalid measured with PyArrow compute and native Polars baselines, plus sparse nullable and 10K latency on the fixed 0.1 protocol. No promised speed multiplier yet; report limitations.
- **1D:** build and install all eight CPython 3.11+ stable-ABI wheels in the [release matrix](docs/RELEASING.md#python-wheel-targets): manylinux/musllinux x86_64 and aarch64, macOS x86_64 and arm64, Windows x86_64 and arm64. Execute minimum/latest tested interpreters on each target where available (Windows ARM64 on 3.14), regular CI on CPython 3.11–3.14; test sdist build, version consistency, approved candidate bundle verification and PyPI publishing dry-run. Additional platform claims require actual execution. All U gates pass.
- **1E:** metadata-only checks identify schema mismatches without scanning rows or consuming one-pass sources; verify deterministic capped explanations and alias hints, including oversized unknown names/path rendering with exact mismatch count and budget boundaries. Estimated reservations match actual reservations for supported known configurations; test unknown estimates and budget exception details. Report summary and raising helper preserve exact counts, truncation, and default value privacy.
- **1F:** verify inclusive/exclusive lower and upper bounds, equal-to-boundary cases, integer extrema, adjacent representable floats, signed zero, nonfinite values, empty/contradictory intervals and combined rules. Prove alias/explicit-rule equivalence, deterministic primary errors and no separate full-data pass per compatible bound.

### 0.2.0 — fixed-width Python rows and basic optional coercion

Depends on 0.1.0. Outcome: a reusable validator for common numeric data and streaming sources.

The [0.2 implementation plan](docs/phases/0.2.md) resolves API signatures, exact row/coercion semantics, schema cache lifecycle, bounded serial execution, platform coverage and work packages P01–P07. Its [benchmark protocol](docs/PERFORMANCE.md#phase-02-performance-and-memory-gates) specifies evidence for 2A–2H.

Scope:
- UInt8/16/32/64, Int8/16/32/64, Float32/64, Bool; exact Arrow physical types. Require exact Float32 Python representability, finite floats, and bool-vs-int distinction.
- Enable built-in `int` → `Int64` and `bool` → `Bool` annotations, with fixed default width/signedness and exact Python value types. Explicit descriptors select other widths and unsigned types.
- Extend numeric comparison constraints to every supported width, add exact `Eq`/`Ne`, `MultipleOf` for integers and exact dyadic floating-point divisibility on represented values, plus reusable `PositiveInt`, `NonNegativeInt`, `NegativeInt` and `NonPositiveInt` aliases. Compile compatible constraints into a single validation plan.
- Exact Python dictionaries and one-pass iterable input with strict validation as the default. Missing, extra, wrong types and malformed records reported using the phase plan’s exact count and order rules; no dictionary key coercion or guaranteed free-threaded execution.
- Ship basic opt-in scalar coercion early, focused on text from user input and already-decoded JSON/CSV rows. `validate_rows(..., coerce=True)` checks converted native values and returns only a report; `coerce_rows(...)` explicitly returns normalized Python dictionaries on success, preserving the original input and reusing unchanged rows. Cover decimal integer/float strings, boolean text, integral finite float-to-integer, lossless integer-to-float, and explicit boolean 0/1; enforce existing bounds, finite values, precision, nullability and shape. Use a shared native text parser with a bounded token policy; define exact grammar, source-independent error codes and a numeric conversion oracle for raw text and decoded values in [the coercion contract](docs/CONTRACT.md#optional-coercion).
- Extend 0.1 finite one-pass stream ingestion to caller-controlled consumption limits; retain chunk offsets, global report counts and graceful exception/cleanup. Unbounded calls rely on the caller providing a terminating source. Optional `max_batches` for Arrow readers and `max_rows` for Python iterables enforce consumption limits with an explicit limit-exceeded exception and no partial success; see [the contract](docs/CONTRACT.md#02-streaming-limits).
- One immutable cached schema per model with explicit `clear_schema_cache()`; Arrow and row semantics share policy, not necessarily internal loops.
- Introduce the first portable serial optimization pass: downcast each Arrow column once per batch, borrow typed contiguous value/validity slices, and select typed bound/rule kernels outside the per-value loop. Use count reductions with a direct cap-zero route and collect bounded row-major samples only when needed. Keep the independent 0.1 row-wise scalar reference. Review avoidable schema-compatibility scratch on matching inputs; preserve the pre-export budget guarantee and full mismatch diagnostics.
- For exact Python dictionaries, iterate entries once, use verified schema-position lookup with small-schema linear and wide-schema compiled index fallbacks, and reuse schema-width missing/error scratch. Emit in schema order directly into the global bounded report; use specialized strict/report-only/output paths with no unnecessary boxing or normalization work. Bound retained compiled schema/key metadata and define cache invalidation.
- Provide `validate_row(row)` for strict-by-default one-record checks and explicit `Column("external name")` metadata for mapping Python field names to existing Arrow columns or Python dictionary keys without renaming data. Extend workspace estimates and mismatch explanations to the new type set and row path.

Phase gates:
- **2A:** independent reference tests for extrema, each width, Float32 representability and nullable/bool behavior; mixed-width 11-type schemas, 16+ fields; exact Python objects and one-pass iterator ownership. Test `int`/`bool`/`float` alias parity, Int64 overflow, bool/int non-substitution, `Annotated` constraints, optional unions, and mismatched Arrow physical types.
- **2B:** all fault/early-stop stream tests, batch partitions, empty batches, chunk/slice parity and global counts. Test zero, below/exact/over-limit finite inputs and endless sources with limits, including empty batches and producer errors on the end-of-stream probe. Verify exactly-once release and no partial success on limit failure. Budgets bound library-controlled workspace, with no unbounded queue.
- **2C:** cap 100 fixed schema workspace ≤ 64 KiB single-threaded Arrow; row path bounded by schema/report not N, documented exact capacities per mode. Run 500K Python dict comparisons to Pydantic/msgspec per-row and bulk; verify strict guard differences, GC and retained output.
- **2D:** all U gates pass, with API and support matrix updated; dependency-free row tests run on every wheel target, including Windows ARM64 (Arrow support remains separately gated). Update the sole root/PyPI README, verify all examples using installed artifacts, and regenerate and review Arrow, Python-row and coercion performance/memory graphics per the [0.2 README checklist](docs/phases/0.2.md#8-readme-and-benchmark-graphics-mandatory-release-deliverable).
- **2E:** single-row validation matches a one-row batch, including invalid shape/value cases and budgets. External-name mappings reject collisions at compile time and preserve source names, exact field policies, original data identity, and deterministic diagnostic order.
- **2F:** coercion off/on acceptance and independent-oracle parity for every supported width, boolean, signs/whitespace, empty/oversized/malformed strings, overflow, fractional/lossy conversion, nonfinite/precision and nullability; no arbitrary conversion callbacks or input mutation. Verify cap/order, budget preflight, unchanged list/row identity, partial conversion copy-on-write and no normalized output on invalid batches. Benchmark report-only vs retained output for 100K/500K correctly typed, 10% converted, all-string and repeated/unique-token rows, including applicable lax Pydantic and msgspec semantics; separate native scratch from Python output/RSS.
- **2G:** every numeric width supports comparison and equality rules, and supported divisibility rules match an independent oracle, including negative values, zero, invalid divisors, extrema and floating-point representation boundaries. Document the precise floating-point multiple-of policy and test common decimal-looking values. Verify equivalent Arrow, Python row and opt-in coercion results, alias expansion, and measured combined-rule overhead.
- **2H:** implement and measure the portable serial and dictionary execution foundations in [the optimization inventory](docs/OPTIMIZATIONS.md#02--portable-serial-and-python-row-foundations). Compare the 0.1 installed wheel, scalar oracle and optimized serial route on empty/10K/1M/5M inputs, caps 0/1/100, valid/dense/sparse failures, nulls and one/three/11+ fields. Show typed dispatch is pre-loop, exact primary codes/prefix survive, and scratch does not grow with rows. Benchmark narrow/wide, ordered/reordered dictionaries and cache lifetime; preserve ownership and budget failure behavior. Record isolated changes and any regression, with no fixed speed multiplier for this gate.

### 0.3.0 — measured native parallelism and fused numeric kernels

Depends on 0.2.0. Outcome: competitive throughput without a dataset-sized mask.

The [detailed 0.3 implementation plan](docs/phases/0.3.md) specifies additive APIs, call-owned worker lifecycle, exact summaries, portable SIMD policy, seven work packages, benchmark/README deliverables and release gates. The Phase 0.3 features are implemented in the repository build. Release acceptance is open and 0.2.0 is the frozen published baseline.

Scope:
- Fused type-specialized null/range/finite checks; native parallel partitioning, adaptive work estimates and serial threshold.
- Build on the 0.2 typed column engine, which already implements portable full-domain integer/Bool shortcuts, one-sided and inclusive/exclusive two-sided bounds, finite ordered float comparisons, count reductions and bounded tile sampling. Tune specialized variants, validity-density handling, SIMD and checked worker partition totals. Full-domain floats still require finite checks.
- Offset-aware bitmap words, all-valid/all-null/sparse/mixed paths and tile-based diagnostic collection; avoid allocating expanded masks. Integer bound specialization and wrapping-safe comparisons with independently proven equivalent edge behavior.
- Count by tiles, inspect only failing tiles that can improve a bounded row/field prefix, then count the rest without detail work. Use reusable preallocated partition samples and in-place ordered merge for small caps. Consider bounded register/stack failure masks and narrow-lane counters only after parity and measured benefit.
- Portable scalar fallback; runtime-selected SIMD only on proven supported instruction sets. ARM NEON and x86 AVX2 are targets, AVX-512 optional only with hardware parity and measured benefit. Never require the developer's host CPU flags in a public wheel.
- Add `workers=1` to Arrow validation (ceiling 1–64), report effective workers and actual SIMD backends; GIL released only while safely owned native buffers are scanned. Python rows remain serial; workers are call-owned by default. Persistent reuse is research until separately evidenced and approved.
- Estimate touched bytes by predicate, physical width, validity and actual layout, not solely row count. Create workers lazily, reuse scratch within a call and join before releasing input. Measure small/chunked inputs, cold/warm execution, concurrent calls and bandwidth saturation; avoid oversubscription. Reserve an explicit bound before export; use a documented serial fallback for large detail caps.
- Extend workspace estimation to requested/effective workers and scheduling assumptions. Offer opt-in `summarize=True` exact grouped failure counts on Arrow and Python record/coercion paths, independent of the sampled detail cap. Keep sampled row indices bounded; no complete invalid-row mask/list or implicit partitioning.

Phase gates:
- **3A:** byte-for-byte diagnostic/count parity against scalar across 1/2/4/8 requested workers, repeated runs, partition changes, bitmap offsets 0–63, sparse/dense/null/NaN cases, SIMD vector boundaries and tails. Test fallback and every advertised backend on real hardware.
- **3B:** no N-proportional scratch on ordinary numeric path; cap 100 and ≤8 workers, three columns target ≤ 128 KiB managed. 100M rows stress test (or documented dedicated suitable runner) and large/small workspaces; exact budget boundaries.
- **3C:** run at least 3 fresh-process repeats for 5M valid and 1M all-invalid, plus nullable/sparse/100M and 10K latency. Target 2× lower median latency than the preregistered PyArrow compute baseline on the 5M valid UInt64/UInt8/Float64 Arrow workload (P-5M-valid, one requested Licanius worker, cap 100, exact count), and ≥1.5× lower median latency than 0.2.0 scalar on the same workload with four requested workers. Report the matching Polars comparison too, under the fixed protocol in [PERFORMANCE.md](docs/PERFORMANCE.md#phase-03-performance-target). No >15% repeatable regression on established primary workloads without documented approved tradeoff; record ceiling/memory bandwidth and overhead.
- **3D:** all U gates pass; release wheels portable, SIMD backend and effective worker count reproducible.
- **3E:** estimate bounds cover supported worker configurations and explain input-dependent uncertainty. Opt-in aggregate counts match the independent oracle at every worker count and cap, including cap zero; verify deterministic presentation, checked overflow, budget boundaries, and overhead with summaries enabled and disabled.
- **3F:** additive public options/metadata and defaults work; reject invalid options and known insufficient workspace before source access, prove call-owned partitions join and producer callbacks run outside worker scans, preserve serial Python row behavior, ownership, stream/limit and exact report semantics.
- **3G:** execute the [kernel and scheduling optimization matrix](docs/OPTIMIZATIONS.md#03--specialized-kernels-parallelism-and-build-tuning), including a portable-vs-explicit-SIMD ablation, domain skips, sparse/all-valid/all-null bitmap decisions, tile sizes and prefix merges, 1/2/4/6/8/12 requested workers where hardware permits, cold/warm pools and repeated/concurrent calls. Include a matched streaming-reduction bandwidth reference and diagnostics on/off. Retain only measured optional tuning, and preserve the fixed 3C target. Rerun the published 0.2 strict Python valid/invalid/missing/null/mixed baseline and summary-on/off comparisons; refresh README, static and interactive charts with equivalent workloads and explicit fail-fast/output differences.

### 0.4.0 — encoded Arrow and large error budgets

Depends on 0.3.0. Outcome: validate physical compression directly and collect globally bounded reports.

The [0.4 implementation plan](docs/phases/0.4.md) documents the API, supported layouts, failure and ownership rules, checked reservations, and acceptance gates. Its [benchmark protocol](docs/phases/0.4.md#6-benchmark-protocol) defines the release evidence against published 0.3.0.

Scope:
- Explicit Arrow storage markers for dictionary and run-end encoding over existing fixed-width scalars, including mixed flat and encoded columns. Preserve logical nulls, exact counts and summaries across slices, batches and workers. Reject incompatible or malformed storage explicitly.
- Count by clipped run length and check dictionary values on reference. Use bounded outcome caches and schedule encoded work using physical runs and key traffic. Borrow buffers throughout the scan.
- Reserve one call-wide native sample buffer for large `max_errors`, compute exact partition quotas and fill the ordered prefix. Keep one-pass stream consumption and account for Python report construction separately.

Phase gates:
- **4A:** independent encoded-vs-flat oracle for logical counts, summaries and prefixes across declared widths, slices and chunks. Require raw C Array and C Stream preflight, exactly-once cleanup, nullability flag parity and detection of encoded child extensions. See the [required ingestion regressions](docs/phases/0.4.md#required-4a-ingestion-regressions).
- **4B:** large-report capacity scales as O(K + W + F + bounded cache). Test exact budgets and prefix at worker requests 1/4/8 for 1M all-invalid rows with cap 100K and 100 rows with cap 1M. Prove bounded scratch without logical expansion and itemize Python report allocations.
- **4C:** measure 20M logical run-end rows with 1K runs and 5M dictionary rows against prepared flat equivalents. Record physical work and bytes, slower cases and inherited regressions against 0.3.0. Repeat on two hardware families before claiming SIMD portability or cross-family performance.
- **4D:** all U gates pass; storage descriptors remain opt-in and unsupported encodings explicit.
- **4E:** verify dense/cache/collision cases and unused dictionary values, small vs large cap crossover with exact disjoint quotas, in-place reuse, and physical-work scheduling. Compare cap 0/100/4096/100K/1M, short inputs with oversized caps, sliced runs and distributions around cache capacity; prove checked counts and complete ordered prefix without expansion. See [encoded and report optimizations](docs/OPTIMIZATIONS.md#04--encoded-layouts-and-large-reports).

### 0.5.0 — strings, binary and scalar constraints

Published on December 4, 2026 (December 5 UTC). The release record includes the tagged build, installed-wheel checks, and independently verified registry artifacts. [0.5.0 release record](docs/releases/0.5.0.md#distribution-and-compatibility)

Depends on 0.4.0. Outcome: validate common text and binary fields in Arrow and Python rows with familiar declarative rules.

The [0.5 implementation plan](docs/phases/0.5.md) specifies declarations, strict input semantics, resource limits, work packages and release evidence against published 0.4.0.

- Support flat Arrow `Utf8`, `LargeUtf8`, `Binary` and `LargeBinary` with borrowed buffers. The Python aliases `str` and `bytes` select 32-bit offsets for Arrow. Both widths use exact Python `str` or `bytes` values on record paths. Variable-width encodings and views remain outside this phase.
- Add code-point, byte and binary lengths, literal text predicates, `NonEmptyStr`, `NotBlank()` and bounded `Pattern` search and full matching.
- Add exact `OneOf` membership, including sets declared from enum values, and offline `Email()`, `Url()` and `Uuid()` syntax checks. Preserve strict defaults and the existing fixed-width coercion matrix.

Phase gates:

- **5A:** verify both offset widths, alias/type parity, malformed layouts and UTF-8, nulls, slices, chunking and exactly-once ownership for C Array and C Stream.
- **5B:** prove bounded prepared rules and checked call reservations, then execute the [benchmark protocol](docs/phases/0.5.md#7-benchmark-protocol), including installed-wheel regression controls against published 0.4.0.
- **5C:** pass all U gates on the declared release matrix and publish supported representations, grammar, precedence, limits and release evidence.
- **5E:** prove length, literal, nonblank and regex semantics against an independent oracle, including Unicode, composition, error ordering and adversarial inputs.
- **5F:** prove membership, enum and format semantics against independent fixtures, including canonical values, grammar and variant boundaries, resource limits and unchanged inputs.

### 0.5.1 — faster text validation for Python records

Published on December 5, 2026. The tag workflow and public installation and documentation smoke test passed. All nine PyPI distributions and both crate archives were independently verified. [Release record](docs/releases/0.5.1.md#distribution-and-compatibility)

Ship the measured short-string Unicode reader and bounded full-string regex matcher as a compatibility-preserving patch to Phase 0.5. On Apple M4 Pro, the candidate must beat both Pydantic and published 0.5.0 on eight Python record cases covering usernames, multibyte text and wider mixed records. The shared Arrow matcher has its own full-match speed target. The plan also gates regressions in record and Arrow validation, matcher fallback, schema compilation and workspace, with selected repeats on Linux x86-64. [0.5.1 performance gates](docs/phases/0.5.md#4-pass-the-expanded-performance-gates)

### 0.6.0 — native flat JSON validation

Published on December 7, 2026. [Release verification and artifact evidence](docs/releases/0.6.0.md#publication)

> **User story** As a pipeline engineer ingesting JSON orders, I want to validate an array of records directly and request normalized rows when I need them so I can catch bad records before loading data and preserve exact order IDs.

Build on 0.5.1 and the existing scalar coercion path. Validate a single JSON array against a flat record schema. An explicit normalization call can return canonical rows. The [0.6 phase plan](docs/phases/0.6.md) documents the candidate API contract, framing and resource limits, and records the installed workflow, work packages and 6B benchmark protocol.

- Use released text, Boolean and numeric descriptors for flat JSON objects. Preserve raw integer lexemes and follow the [numeric conversion contract](docs/CONTRACT.md#numeric-conversion-conformance-matrix). Declared external keys are required. A present JSON null requires declared nullability.
- Keep validation strict by default. Coercibility checks and normalized output require explicit requests. Report undeclared keys as ordered findings and raise document errors for duplicate keys, including inside ignored values. Bound parser depth, tokens, records and per-record duplicate tracking. Account for source bytes, managed parser scratch and normalized output separately. Return normalized rows only after the entire document passes.
- **6A — correctness.** Compare strict and coercing results with the independent scalar oracle. Cover strict numeric token mismatches, non-object array elements, missing keys and explicit nulls, unsupported descriptors and all scalar conversion boundaries. Verify ordered findings for unpaired surrogate escapes in declared text values and for undeclared keys. Confirm that later rows are examined and that unpaired surrogate escapes in keys raise a document error. Exercise paired escapes, malformed escapes, invalid UTF-8, duplicate keys and trailing input. Check exact counts and capped order, exact and one-over `max_rows` in both modes, and immutable input and output ownership, including cleanup on late validation and limit failures.
- **6B — performance and memory.** Use the [1M-order strict report-only primary case](docs/phases/0.6.md#4-primary-benchmark-and-controls). Compare 100K/500K/1M text-heavy inputs with Python JSON decoding plus installed Licanius and applicable typed JSON peers under matched semantics. Measure normalization separately. Record throughput, input bytes, parser scratch, returned output and sampled RSS. Use the published 0.5.1 wheel for inherited row and coercion regressions and run U4's workspace cases. Apply U1–U9.

### 0.7.0 — nested validation across Python, Arrow and JSON

> **User story** As an engineer processing nested orders, I want to reuse one schema across Python records, Arrow batches and JSON so I can apply the same rules and locate a failing product by its path.

Build on released scalar schemas and the 0.6 JSON reader. Validate supported nested records with one reusable schema and provide explicit normalization for Python and JSON. The [0.7 phase plan](docs/phases/0.7.md) specifies the source matrix, finding order, installed workflow, work packages and primary benchmark.

- Introduce reusable nested `ValidationModel` declarations as field annotations (`address: Address`, `products: list[Product]`), including repeated references to the same model and acyclic forward annotations. Support fixed-schema nested models and TypedDict declarations as Arrow `Struct` and exact Python dict values. Map `list[T]` to standard Arrow `List<T>` with 32-bit offsets and exact Python list values. Compile each reusable descriptor once; no per-value model construction. Support multidimensional lists, lists of nullable models, nullable lists and nullable nested structs; recursively normalize descriptors, with alternative offset widths and unsupported types explicit. See the [nested model contract](docs/CONTRACT.md#nested-models-07).
- Extend min/max/exact length to each list dimension and `Annotated` constraints to individual items and nested fields; support local external names via `Column` at every struct level. Define deterministic segment-based paths, nested value/shape/container failures, exact counts/order and bounded depth, metadata and diagnostics. Keep strict/report-only source identity; explicit nested coercion normalizes supported scalar leaves with copy-on-write ancestor containers, no partial output and unchanged subtree reuse.
- Extend the 0.6 native JSON APIs to fixed-schema nested objects and homogeneous lists. Check required keys and duplicates at every object depth, preserve raw integer lexemes and scalar token kinds, and reuse aliases, nullability, list lengths and item rules. Bound parser and traversal scratch and return normalized rows only after complete successful validation. [Nested JSON scope](https://github.com/eddiethedean/licanius/issues/88)
- Gate **7A:** independent nested oracle, empty/sliced/chunked values, 32-bit offsets and explicit rejection of other list layouts, safely allocated malformed metadata, parent/child nulls, deterministic paths, recursion depth, list length and annotation parity. Ownership and bounded diagnostics, including oversized paths.
- Gate **7B:** budgets cover depth, metadata and algorithm scratch; no expanded collection dataset or unbounded per-value allocations. Measure representative nested shapes, depths/cardinalities, valid/invalid workloads and applicable baselines in bytes/s and rows/s.
- Gate **7C:** all U gates pass; supported shapes, representations and limitations documented.
- Gate **7D:** run the [installed order workflow](docs/phases/0.7.md#3-installed-order-workflow), with model and equivalent nested TypedDict declarations, single row, many rows and Arrow parity. Test reused submodels, resolved forward references, multidimensional lists, per-element rules, aliases/collisions at each level, missing/extra fields, null containers vs null items, structural preflight, unsupported/recursive schemas and cyclic data handling, depth/budget boundaries and exact capped nested paths across workers/chunks. Verify strict/report-only identity and nested coercion copy-on-write/atomicity; no callbacks.
- Gate **7E:** run the [nested benchmark protocol](docs/PERFORMANCE.md#nested-model-benchmarks-07) against Pydantic BaseModel, Pydantic TypedDict and msgspec for equivalent Python inputs, plus applicable Arrow/Polars checks on native buffers. Measure full-call latency, logical child values/records, managed workspace invariance at fixed depth/schema/cap/workers, sampled RSS and retained normalized output. Use independent reference counts and matched semantics; no speed target assumed.
- **7F — nested JSON.** Verify the 7D order model against equivalent strict and explicitly coercing Python and raw JSON inputs. Check nested duplicates, malformed and trailing input, required keys, aliases, escapes, exact integer lexemes, depth, token and record limits, and late failures with no normalized result. Verify bounded scratch at fixed schema/depth/cap and parser limits. Run the [500K-order primary comparison](docs/phases/0.7.md#5-primary-benchmark-and-regression-controls) against matched Python decoding plus validation, with separate report-only, retained-output and RSS measurements.

### 0.8.0 — strict Arrow temporal and decimal validation

> **User story** As a financial data engineer, I want to check Arrow temporal and decimal columns against their declared units, timezones, precision and scale so I can enforce ledger rules on exact amounts and timestamps.

The [0.8 plan](docs/phases/0.8.md) pairs a timestamp and Decimal256 ledger workflow with the native and Python support tables, error policy, and acceptance gates. The [0.8.0 release record](docs/releases/0.8.0.md) tracks installed-artifact verification and release evidence.

Review date, time, timestamp and duration metadata and value domains first, then calendar intervals and their component rules, then decimal widths and exact rules. Assemble the published support table and rerun the full type family on the installed wheels in 8B.

- Cover Date32, Date64, Time32, Time64, timestamps, durations, all three calendar interval forms, and Decimal32, Decimal64, Decimal128 and Decimal256. Specify exact units, timezone metadata, precision and scale, and the acceptable parameter domains for each layout. Define calendar interval component rules independently of elapsed-time ordering.
- Apply comparison, membership and divisibility where their semantics are defined. Document exact Python representations and their supported ranges, including the Date32 mapping for `datetime.date`. Preserve the full native Arrow domains even when a Python scalar mapping covers fewer values. Reject implicit unit, timezone, precision and scale changes.
- **8A — correctness.** Verify all temporal units and widths, date and leap boundaries, whole-day Date64 values, time-of-day bounds, negative epochs, interval components and timezone metadata. Use a lossless oracle for decimal precision, scale, sign, extrema and rules through Decimal256. Cover nulls, checked overflow and deterministic primary findings. Reject unsupported rules or representations explicitly.
- **8B — release evidence.** Verify strict native ingestion and rule coverage on installed Python wheels. Run the [1M-row ledger benchmark and controls](docs/phases/0.8.md#5-primary-benchmark-and-controls). Measure full-call and rule costs by width and unit, mixed-invalid inputs, compilation, managed workspace and RSS. Apply U1–U9. Carry the same layout fixtures forward to Node acceptance in 14E.

**0.8.1 patch.** The release speeds up exact Python decimal validation for domain-only fields, standalone nonnegative bounds and steps of five coefficient units. See the [release evidence](docs/releases/0.8.1.md) and [qualification gates](docs/phases/0.8.1.md#acceptance-gates).

### 0.9.0 — explicit Arrow text conversion

> **User story** As a data engineer receiving Arrow columns as text, I want to check whether values convert exactly and request typed output when needed so I can identify invalid tokens before loading the batch.

Check which Arrow text values can convert to supported scalar targets, or request typed Arrow output using the same exact conversion rules. Build on released scalar parsers and borrowed Arrow string buffers.

The [Phase 0.9 plan](docs/phases/0.9.md) describes public routes, the installed order example and the supported conversion matrix. Its boundary fixtures and evidence requirements form part of 9A–9C.

- Provide a report-only path over supported UTF-8 and Large UTF-8 buffers. Keep strict `validate_many` on exact physical types. Separately request a typed Arrow table under documented output limits. Treat invalid tokens as validation failures and return no partial normalized result. Verify sources stay immutable and converted output owns its allocated buffers. [Typed output scope](https://github.com/eddiethedean/licanius/issues/91)
- Add locale-independent text conversion for a documented subset of dates, timestamps and fixed-scale decimals. Use the same grammars for these targets in the explicit Python, JSON string and Arrow text paths. Declare the accepted date and timestamp forms, exact unit and timezone requirements, and exact decimal precision and scale. [Temporal and decimal text conversion](https://github.com/eddiethedean/licanius/issues/92)
- **9A — correctness and ownership.** Verify both calls via C Array and C Stream against the scalar oracle and [numeric matrix](docs/CONTRACT.md#numeric-conversion-conformance-matrix). Check mixed strict and converted fields, nulls, malformed layouts and tokens, exact values and float bits, error precedence, summaries and capped order across slices, chunks and workers. Require atomic failure, checked workspace and cumulative output limits, and exactly-once release through the last shared view. [Required boundary tests](docs/phases/0.9.md#required-boundary-tests-for-9a)
- **9B — performance and memory.** Run the [primary benchmark and regression controls](docs/phases/0.9.md#6-primary-benchmark-and-controls) and 100K/1M/5M repeated and unique tokens with valid, sparse-invalid and all-invalid inputs. Compare report-only and retained output separately with applicable PyArrow or Polars baselines. Distinguish converted buffers, pinned source storage, managed scratch, producer memory and sampled RSS. Disclose failure policy and representation differences. Apply U1–U9.
- **9C — exact temporal and decimal parsing.** Use an independent oracle for [grammar and boundary fixtures](docs/phases/0.9.md#3-exact-rich-text-grammar), including leap dates, signed epochs, offsets, precision, scale and overflow. Verify strict and unsupported route preflight, nested Python and JSON behavior, and exact values across shared domains. Arrow preserves nanoseconds. Python `datetime` routes reject out-of-domain values atomically. Require report and normalization parity for each output domain and measure their costs separately.

### 0.10.0 — typed row predicates

> **User story** As an engineer validating orders, I want to compare fields within a row or within the same product item so I can flag the exact item where the shipped quantity exceeds the ordered quantity.

Build on compiled scalar and nested schemas. Express typed comparisons and compound predicates between fields of the same row, including nested struct fields and sibling fields of the same list item.

The [Phase 0.10 plan](docs/phases/0.10.md) defines the public declarations, installed order workflow, exact operand matrix, route support and release evidence.

- Resolve typed field paths and external aliases at compilation. Define compound outcomes for nullable and unavailable operands, with one bounded finding per failed declaration at the row or item path. Preserve independent leaf findings and existing explicit conversion semantics.
- Bind each list rule to a single explicitly declared list of structs. Evaluate each present item at its logical position and reject ambiguous or cross-list references at compilation. [Nested field and list-item predicates](https://github.com/eddiethedean/licanius/issues/93)
- **10A — correctness.** Verify operand compatibility, compiler limits, null and invalid-operand semantics, exact counts, overflow, summaries and mixed-scope ordering against an independent oracle. [Compilation and evaluation cases](docs/phases/0.10.md#3-evaluation-and-report-order)
- **10B — resources and release.** Verify checked workspace and ownership on the supported routes, compare fused and scalar results, and run the [primary benchmark and regression controls](docs/phases/0.10.md#6-primary-benchmark-and-regression-controls) and U1–U9.
- **10C — nested scope.** Verify aliases, null parents and items, empty and unequal-length lists, rejected scope crossings, and logical binding across slices, chunks and workers. Preserve the [mixed item and leaf prefix](docs/CONTRACT.md#list-item-predicate-findings-010) across supported input and explicit normalization routes. Account for compiled paths and bounded per-item scratch without flattening input.

### 0.11.0 — ordered dataset validation

> **User story** As a data engineer processing an ordered event stream, I want to check sequence continuity and exact group totals across Arrow batches so I can detect gaps and reconcile groups that span batch boundaries.

Carry bounded state across strict CPU Arrow batches for monotonicity, exact integer steps, and exact grouped count and sum bounds over verified ordered keys. The [Phase 0.11 plan](docs/phases/0.11.md) specifies the declarations, input routes, installed event workflow and evidence.

- Support nondecreasing and strictly increasing checks and mathematical sequence steps across batch boundaries. Attribute failures to the later logical row. Verify lexicographic key order and check sums over fixed-width integers and decimal coefficients. Attribute group bounds to the last row of a verified group. Reserve accumulator capacity for the full supported row and value domains. [Sortedness and sequence continuity](https://github.com/eddiethedean/licanius/issues/85)
- **11A — correctness.** Match an independent oracle across slices, batches, empty batches and worker settings. Cover ties, nulls, gaps, signed and unsigned wraparound, key reversals, exact sums beyond input width, cancellation and mixed-scope capped findings. [Required cases](docs/phases/0.11.md#5-acceptance-gates)
- **11B — resources and release.** Verify exact-fit and insufficient budgets, bounded state as row and group counts grow, and prompt batch release. Run the [primary workload and regression controls](docs/phases/0.11.md#6-primary-benchmark-and-regression-controls) with equivalent SQL or Polars comparisons where applicable. Apply U1–U9.

#### Model inheritance

> **User story** As a schema author, I want to subclass a shared event model, keep its aliases and constraints, and override or add fields without repeating the whole schema.

- **11C — model inheritance.** 0.11.0 supports root and nested subclasses. Follow the [verification plan](docs/phases/0.11.md#implementation-sequence-after-approval) to verify [field precedence](docs/phases/0.11.md#multiple-inheritance-fixtures), independent snapshots and equivalent validation against direct declarations. Test a [base and child together](docs/phases/0.11.md#nested-envelope) on Python, JSON and Arrow. See the [published artifact verification](docs/releases/0.11.0.md#publication).

### 0.12.0 — validation engine and Python adapters

The complete Phase 0.12 distribution set shipped in [0.12.1](docs/releases/0.12.1.md#publication) after the [partial 0.12.0 publication](docs/releases/0.12.0.md#publication). [0.12.2](docs/releases/0.12.2.md#publication) is the baseline for Phase 0.13.

> **User story** As a Python developer, I want to install only the formats I use, check whether each can run my rules and handle their reports with the same code.

The [0.12 implementation plan](docs/phases/0.12.md) breaks the [architecture redesign](docs/ADAPTERS.md) into [16 work packages](docs/phases/0.12.md#3-work-packages) with dependencies, acceptance criteria and release evidence. Define the internal schema description and adapter protocol first. Extract the format-independent Rust engine, then split the Python interface and native adapters. Keep public runtime schema compilation, contract serialization and loading in 0.14. No new input formats or Arrow layouts are required for 0.12.

- **12A — architecture and portability.** Verify the [SOLID design checks](docs/ADAPTERS.md#solid-design-checks). Build a Rust engine consumer without Arrow or Python. Compile schemas independently of format support, isolate native ownership and demonstrate that replacing one provider leaves the others unchanged.
- **12B — adapter conformance.** Exercise typed records, Arrow and JSON operations against the shared independent oracle. Verify capability checks, deterministic reports, explicit unsupported outcomes without source access, strict defaults, opt-in normalization, atomic failure and existing ownership and limit rules.
- **12C — performance and resources.** Compare first and repeated scans with installed 0.11 artifacts. Record preparation costs, managed reservations, retained plans, sampled RSS and combined installation footprint. Verify exact-fit and insufficient budgets and exactly-once Arrow cleanup.
- **12D — distribution and migration.** Verify the pure Python interface, required records adapter, optional extras and shared crates. Rehearse coordinated releases, dependency failures and upgrades. Demonstrate a benefit and tested migration for each breaking change. Apply the [migration and acceptance gates](docs/ADAPTERS.md#migration-and-acceptance-gates) and U1–U9.

### 0.13.0 — reader-first Python API

> **User story** As a Python developer, I want to pass one model to any compatible reader, wrap my own source with a context manager and request normalized output explicitly.

**Published December 21, 2026 UTC.** All 34 distribution files were independently verified against the release manifest. [Publication record](docs/releases/0.13.0.md#publication)

The [implementation baseline](docs/phases/0.13.md#implementation-decisions) defines the [breaking API](docs/READERS.md). [ADR-045](docs/DECISIONS.md#adr-045--2026-12-18--phase-013-implementation-baseline) records the design decisions. The [0.13.0 release notes](docs/releases/0.13.0.md) cover the reader API and its known limitations. The phase record tracks [gate evidence](docs/phases/0.13.md#completion-evidence). Make the reader the public adapter. Accept a model class or an optional compiled snapshot. Support base models everywhere and expose adapter-specific types in the typed reader modules. Remove the old execution entry points without a compatibility period.

- **13A — declarations and typing.** Verify mixed declarations, parameterized constraints, adapter boundaries, inheritance, exclusions and per-model extra policies against independent schema expectations and plugin-free typing examples. Check [reader settings](docs/READERS.md#reader-settings) for frozen construction, scalar constraints, inherited validation and replacement.
- **13B — lifecycle.** Prove exactly-once cleanup, lazy instance state and repeated operation semantics for all four reusable and reopenable combinations, including custom readers.
- **13C — cross-format behavior.** Verify strict base rules across records, JSON and Arrow. Keep [ordered dataset rules and summaries](docs/phases/0.13.md#p02--ordered-rule-and-summary-boundaries) where 0.12.2 supports them and reject the rest before acquisition. Check opt-in conversion, projection, atomic normalization and embedded JSON in Python records with exact bounded reports.
- **13D — ownership and cost.** Measure cold and repeated calls against installed 0.12.2 routes. Verify preflight reservations, failure cleanup, source immutability and output ownership.
- **13E — distribution and migration.** Verify custom reader settings in a base install, direct imports, extras, typed examples, clean builds, the removal of legacy routes and an upgrade guide on installed artifacts.

See the [reader API follow-ups](#reader-api-follow-ups) for work outside these gates.

### 0.14.0 — portable validation contracts

> **User story** As a pipeline maintainer, I want to export a versioned validation contract and load it in another job so I can deploy the same field definitions and rules across environments.

Save and reuse a compiled validation schema across deployments. The [portable contract guide](docs/guide/CONTRACTS.md) covers the Python API. The phase plan records the [version 1 format](docs/phases/0.14.md#portable-artifact-version-1), [limits](docs/phases/0.14.md#limits-and-failure-behavior) and [work packages](docs/phases/0.14.md#work-packages).

- Specify exactly which released rules the artifact represents. Preserve effective field order, field identities and all input and output names defined by 0.13, extra and exclusion policies, supported format declarations, nullability, nested paths, physical layouts and lossless literal parameters, including UInt64 and supported decimal parameters. Reject unsupported artifact versions, declarations and rules explicitly.
- Add an explicit runtime schema compiler for ordered scalar descriptors with source names, physical types, nullability and supported constraints. Use the same immutable validation plans as class declarations and artifact loading for equivalent schemas. [Runtime descriptors](https://github.com/eddiethedean/licanius/issues/74)
- **14A — artifact parity and loading limits.** Use installed artifacts to verify round trips of compiled declarations, model names, exact type parameters, accepted inputs, exact counts and capped findings. Exercise the library loader directly with encoded and nested schemas in scope, malformed or unsupported artifacts, byte and depth limits, and exact-fit and one-byte-short workspace budgets. Verify export rejects declarations that exceed the compiler ceilings after expansion. Verify checked allocation during parsing and compilation and failure without a partial schema. Load the same supported artifact in records-only and full installations. Distinguish unknown declarations at load time from an installed adapter lacking a capability at execution. Report loading and validation costs separately.
- **14B — shared fixture.** Export the [shared-order-model artifact](docs/CONTRACT.md#portable-contracts-014) using the installed 0.14 release. Retain the exact bytes and hash, exporter version, Arrow fixtures and independent expected results for 15D. Apply U1–U9.
- **14C — runtime compiler parity and limits.** Verify the runtime model name survives export and load. Verify equivalent class, runtime and loaded scalar declarations agree on acceptance, exact counts, capped order and managed validation reservations. Exercise checked compile-time allocation through the direct compiler with exact-fit and one-byte-short workspace budgets, as in 14A for artifact loading. Verify that budget failure returns no partial plan and that a retry with sufficient workspace succeeds. Check repeated plan reuse and rejection of duplicate names, invalid or unsupported descriptors and oversized metadata before source access.
- **14D — columns reader.** Ship `lc.columns.read()` for one mapping of column names to equal-length sequences as the native `licanius.columns` adapter, required by the `licanius` facade. Meet gates C1–C6 of the [columns reader plan](docs/phases/columns-reader.md), including transposition parity with records and a columns-only install. [ADR-047](docs/DECISIONS.md#adr-047--2026-12-19--ship-the-columns-reader-in-014)
- **14E — Python packaging.** Ship `licanius.api`, `licanius.records`, `licanius.columns`, `licanius.json` and `licanius.arrow` with matching standalone imports. Verify the [installation and migration matrix](docs/phases/0.14.md#installed-acceptance-matrix), including existing requirement spellings, shared identities and facade removal.

### 0.15.0 — Node.js Arrow validation

> **User story** As a Node.js developer, I want to define models in JavaScript or TypeScript, or reuse a Python contract, and validate Arrow IPC data, supported Arrow JS tables, JavaScript records and JSON.

Validate an Arrow pipeline on Node with the same portable schema and Rust rules as Python. Build on 0.14 portable contracts and ship the typed npm API, native Node-API addon, CPU Arrow IPC, supported Apache Arrow JS tables, plain JavaScript records and UTF-8 JSON together.

[Published December 24, 2026 UTC](docs/releases/0.15.0.md#publication). The [0.15 phase plan](docs/phases/0.15.md) records the synchronous API, ownership contract, Node support matrix and release criteria. The [public verification](docs/releases/0.15.0.md#public-verification) includes the unchanged 14B fixture and clean installs.

The six Python distributions and three Rust crates shipped at 0.15.0 with the npm package, as recorded in [ADR-056](docs/DECISIONS.md#adr-056--2026-12-23--coordinated-0150-release). The Python packages include records and JSON reader optimizations and keep the 0.14 reader API and contract format.

- Accept uncompressed Arrow IPC streams and a declared subset of Arrow JS tables. Preserve exact physical type checks and numeric parameters, checked workspace reservations, counts and ordered capped findings. Use BigInt for exact report counts and row positions.
- Extend the [Arrow coverage matrix](#full-arrow-type-coverage-before-10) from Python to Node. Require independently verified IPC coverage for every inherited strict Arrow layout. Verify declared table layouts separately and record producer, transport and validator limitations.
- **15A — correctness and ownership.** Verify the installed Node path against an independent oracle and matched Python fixtures. Cover full-width extrema, logical nulls, malformed/unsupported input, cap zero, and exact-fit and one-byte-short budgets. Verify source immutability and lifetime/cleanup.
- **15B — performance and memory.** Measure 100K/1M/5M Arrow rows with matched valid and invalid cases. Measure the IPC and Arrow JS routes from caller input to report, including any conversion, encoding, copying and decoding. Record copied bytes, managed workspace, retained input and sampled RSS separately. Use the [installed Node benchmark protocol](docs/phases/0.15.md#performance-and-resource-evidence).
- **15C — packaging and publication.** Apply U1–U6 and the [npm equivalents of U7–U9](docs/RELEASING.md#planned-npm-release-gates). Apply U1–U9 to the Python distributions and Rust crates under the [coordinated release checks](docs/RELEASING.md#dotted-python-packages-from-014), including upgrades from 0.14.0. Install the exact candidate npm tarball and verify the addon, TypeScript declarations and public examples across the declared matrix. Record hashes and dependencies, complete versioned npm documentation, and rehearse the approved tag-to-npm publication and clean-install verification.
- **15D — one model in Python and JavaScript.** Exercise the standalone `licanius.arrow` import and the facade on the Python side. Load the unchanged contract artifact exported by the installed 0.14 package through the public APIs of both installed bindings. Validate the same Arrow IPC data in Python and plain JavaScript. Match the oracle on exact type parameters, acceptance, failure counts, and ordered capped row positions, paths and codes. Verify round trips for shared schemas and rules, publish runnable examples and fixtures, and check unknown versions and unsupported declarations.
- **15E — producer and transport conformance.** For each declared Arrow JS producer version, verify exact layout, metadata, slices, batches, nulls, full-width integers and unsupported input behavior against independent fixtures and the IPC route. Check known reservations before encoding or copying and establish buffer lifetimes before claiming a copy-free route. For the previously shipped Arrow type families, verify a public Node route and matched Python results through the coverage matrix. Record fallback routes and certify the temporal/decimal domains and inherited nested layouts with installed artifacts.
- **15F — JavaScript and TypeScript model authoring.** Ship [immutable `lc` builders and `lc.Infer`](docs/phases/0.15.md#authoring-models-in-node). Compile strict schema declarations without Python. Check immutable reuse, nested type inference, exact literals, invalid schemas, independent compilation limits and both installed Arrow routes against independent 14B expectations. Cover the logical row type portion of [#100](https://github.com/eddiethedean/licanius/issues/100). Normalized output remains a follow-up.
- **15G — JavaScript records and JSON.** Validate prepared JavaScript records and raw JSON through the installed Node package using the shared scalar rules. Verify trusted access for numbers, BigInt, strings, Booleans, nested objects and lists against default checked reports. Verify strict types, exact 64-bit values, nested paths, malformed JSON and duplicates, ownership, caps, limits, and unsupported contracts. Benchmark prepared records and UTF-8 JSON independently against pinned Ajv, Typia and Zod with exact counts and matched diagnostic prefixes.
