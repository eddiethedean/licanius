---
tags:
  - Archive
search:
  boost: 0.25
---

# Architecture decision log

Accepted here means an initial design direction, not a claim of implemented behavior. Record changes as new dated ADR entries containing context, options, decision, consequences, owner and test evidence.

| ID | State | Decision / required decision |
|---|---|---|
| ADR-001 | accepted (direction) | Clean start; prior prototype is evidence only; no implementation copied or published. |
| ADR-002 | accepted (direction) | Rust core separate from thin PyO3 adapter, maturin build; Python declarative interface. |
| ADR-003 | accepted (direction), refined by ADR-015 | Strict exact physical types and validation without implicit coercion or reconstruction. |
| ADR-004 | accepted (direction) | Use Arrow C Data/Stream PyCapsules for compatible CPU inputs; zero-copy only as supported, explicit producer trust boundary. |
| ADR-005 | accepted (direction) | Exact counts, deterministic bounded prefix, managed workspace vs RSS separation. |
| ADR-006 | accepted by delegated maintainer decision (ADR-022) | MIT for Licanius-authored code; copyright attribution in `LICENSE`. Publishing permissions remain ADR-012. |
| ADR-007 | accepted baseline; release evidence pending | Toolchain and Arrow dependencies selected; 67-package lock graph and license/notice bundle recorded; Windows ARM64 producer claim narrowed by ADR-023. |
| ADR-008 | implemented baseline; release evidence pending (ADR-019) | Public API, error codes/defaults, schema/value semantics and managed memory are implemented; tag-triggered release artifact checks remain. |
| ADR-009 | 0.3 plan refined; implementation pending (ADR-027) | Choose parallel/SIMD dispatch/pool policy by scalar parity and measured threshold; fallback required. |
| ADR-010 | implemented in 0.4.0 | Explicit encoded Arrow metadata, logical reports and checked call-wide quotas. |
| ADR-011 | implemented in 0.5.0 | Flat variable-width types, canonical membership and bounded compiled scalar rules. |
| ADR-012 | release configuration verified; 0.2.0 published (ADR-026) | Project-scoped PyPI API token (`PYPI_API_TOKEN`), approved candidate manifest, release matrix and protected tag/maintainer approval setup. |
| ADR-013 | accepted (direction) | Normalize familiar Python annotations to deterministic canonical Licanius types at schema compilation, phased by type availability. |
| ADR-014 | accepted (direction) | Phased usability helpers for explanations, estimates, reports, individual rows, external names, schema comparison and typed FastAPI declarations (timing refined by ADR-017). |
| ADR-015 | accepted (direction) | Strict default with explicit, memory-aware optional coercion and phased native text ingestion (timing refined by ADR-017). |
| ADR-016 | accepted (direction) | Familiar declarative numeric, length, content, format and reusable type constraints with explicit semantics and phased gates (timing refined by ADR-017). |
| ADR-017 | accepted, extended by ADR-028 | Original 0.1–0.15 release sequence, including the early coercion and FastAPI milestones and the redistributed gates. |
| ADR-018 | accepted (direction) | Reusable nested model declarations and nested parity gates in 0.7–0.9; typed nested references in 0.12; later advanced shapes scoped separately. |
| ADR-019 | accepted (implementation baseline) | 0.1 work packages, API/defaults, strict Arrow metadata and ownership, bounded diagnostics and release evidence; tag-based publishing and one-time PyPI setup remain. |
| ADR-020 | accepted (direction) | Match Skarmory's eight release wheel targets and use CPython 3.11 stable ABI; verify exact artifacts and actual runtimes. |
| ADR-021 | implemented on main | Initial strict Arrow validation, bounded report/workspace API, installed-wheel suite, cross-platform CI and advisory PyArrow/Polars benchmarks; remaining release gates are documented. |
| ADR-022 | accepted | MIT license for Licanius-authored code; third-party licenses remain separate and are bundled from the locked dependency graph. |
| ADR-023 | accepted for 0.1 | Windows ARM64 is a package/API target; Arrow ingestion is outside the 0.1 support claim until a producer is verified there. |
| ADR-024 | accepted (planning) | Explicit prototype optimization inventory and earlier typed serial/row foundations in 0.2, followed by measured kernel/parallel, encoded/report, text and HTTP improvements. |
| ADR-025 | released in 0.2.0 | Phase 0.2 API, row/error contract, strict dyadic divisibility, bounded coercion and portable serial execution. See the release record for evidence. |
| ADR-026 | accepted | Shared non-publishing candidate CI/release rehearsal, protected owner-only release tag creation, and separate isolated benchmark job. |
| ADR-027 | implemented, acceptance open | Explicit Arrow workers, call-owned lifecycle, measured SIMD/fallback, opt-in exact summaries, and published-artifact regression plan. |
| ADR-028 | refined by ADR-029 | Assign the first TypeScript npm releases to phases 0.16 and 0.17. |
| ADR-029 | superseded in schedule and initial scope by ADR-032 | Target broad shared feature coverage in the first npm release, close parity gaps in 0.17, and add TypeScript and JavaScript-specific APIs in 0.18. |
| ADR-030 | coverage requirement retained, schedule revised by ADR-032 | Require full Arrow type coverage and a final pre-1.0 qualification milestone. |
| ADR-031 | scope and schedule revised by ADR-032 | Plan ordered and grouped rules, portable contracts and validation follow-ups. |
| ADR-032 | planning scope refined by ADR-033 | Narrow numbered releases and track optional features in GitHub enhancement issues. |
| ADR-033 | accepted (planning) | Ship each feature set with its supported routes, APIs and acceptance evidence in one release. |
| ADR-034 | accepted (planning) | Assign matching GitHub enhancements and their acceptance criteria to existing phases. |
| ADR-035 | accepted (planning) | Specify runnable phase workflows, fixture handoffs, transport evidence and primary benchmarks. |
| ADR-036 | accepted; implementation in PR, release evidence pending | Flat JSON APIs, exact input boundary, parser limits, duplicate-key handling and benchmark target. |
| ADR-037 | accepted; implementation in PR, release evidence pending | Nested Python, Arrow and JSON routes, typed paths, schema bounds and installed evidence. |
| ADR-038 | implemented in 0.8.0 | Keep Arrow temporal and decimal parameters exact across native validation and Python declarations. |
| ADR-039 | implemented in candidate; release evidence pending | Explicit Arrow text source layouts, bounded typed table output and exact rich text domains for 0.9. |
| ADR-040 | implemented in development | Bind Phase 0.10 predicates to explicit row and item scopes with exact scalar operands. |
| ADR-041 | implemented in candidate | Validate ordered Arrow datasets with fixed-capacity adjacent and grouped state and exact totals. |

| ADR-042 | accepted planning principle | Require a concrete design or portability benefit for each proposed 0.12 compatibility break. |
| ADR-043 | superseded by ADR-044 for the schedule after 0.12 | Dedicate 0.12 to the architecture redesign and move portable contracts, Node.js and Arrow coverage to 0.13–0.18. |
| ADR-044 | accepted for planning | Reserve 0.13 for the breaking reader-first Python API and move subsequent phases to 0.14–0.19. |
| ADR-045 | accepted for planning | Set the 0.13 package graph, protocol, report invariants, resource defaults and evidence rules. |
| ADR-046 | accepted for planning | Narrow 0.13 to the reader API, move ordered rules on records and JSON and exact summaries to follow-ups, and adopt exact-key aliases with Python-name output. |
| ADR-047 | accepted for planning | Ship the columns reader as a required native adapter in 0.14. |
| ADR-048 | schedule revised by ADR-059 | Keep the 0.14 columns and 0.20 CSV slots and qualify Parquet Variant separately in 0.21. |
| ADR-049 | planning | Resolve column aliases once per field and budget normalization by output shape. |
| ADR-050 | accepted for planning | Adopt dotted Python distribution names and standalone imports from 0.14. |
| ADR-051 | implemented in candidate; release evidence pending | Define portable contract version 1 and the scalar runtime compiler. |
| ADR-052 | implemented in candidate, release evidence pending | Ship synchronous Node validation for Arrow IPC streams and supported Arrow JS tables in one prebuilt npm package. |
| ADR-053 | superseded by ADR-055 | Initial Node declaration API. |
| ADR-054 | superseded by ADR-055 | TypeScript class syntax. |
| ADR-055 | implemented in candidate, release evidence pending | Use immutable fluent builders for both Node languages. |
| ADR-056 | implemented in candidate, release evidence pending | Release Python, Rust and npm packages together at 0.15.0. |
| ADR-057 | planning revision | Keep Python and Node.js portable features and release evidence aligned from 0.16, including CSV. |
| ADR-058 | proposed integrations | Prioritize Standard Schema, worker threads and streams, then framework and database examples. |
| ADR-059 | schedule revised by ADR-064 | Dedicate 0.16 to portable parity and move the subsequent phases to 0.17–0.22. |
| ADR-060 | planned for 0.16 | Preserve ordered declarations and distinguish artifact identity from equivalent authoring. |
| ADR-061 | schedule revised by ADR-064 | Share streaming validation between CSV and SQLAlchemy, then verify the same contract on Spark. |
| ADR-062 | schedule revised by ADR-064 | Schedule the Parquet file reader in 0.22 alongside independent Arrow Variant qualification. |
| ADR-063 | planning direction | Check filtered reads separately and require exact Parquet projection. |
| ADR-064 | planning direction | Give NDJSON its own phase after CSV and move Parquet, SQLAlchemy and Spark to 0.23–0.25. |
| ADR-065 | planning direction | Count logical records across byte chunks and define NDJSON error precedence. |
| ADR-066 | implemented in 0.21 | Keep original CSV bytes and quote information through the row decision. |
| ADR-067 | accepted | Separate CSV discovery from validation and expose both row outcomes through one ordered iterator. |

The project license and 0.1 Windows ARM64 support boundary are decided. The PyPI publishing secret and protected tag creation settings have been verified under ADR-026; the `v0.2.0` tag workflow published successfully and exact artifacts were independently verified. Deferred decisions remain gates only at their target phase.

### ADR-067 — 2026-12-31 — CSV import and rejected records

An upload may be readable only once. Two independent filters would require a second pass or a queue that grows when one consumer stalls. A capped error sample also cannot identify every rejected record.

Use [one ordered CSV event iterator](phases/csv-reader.md#importing-and-routing-csv) for Python and Node. Let the caller choose the destination after each complete row decision. Keep standalone rejection streams for consumers needing only failures. Make raw input an explicit output and keep it out of diagnostics. Fatal document errors still terminate the pass.

Allow bounded dialect suggestions from an explicit sample. Keep preview, positional parsing and checked scans separate so a partial read never certifies the whole input. Conversion still requires an explicit target and opt-in. Preserve the original source spans under ADR-066.

The CSV maintainers own the [additional V1–V7 evidence](phases/csv-reader.md#qualification-for-the-planned-additions). Local development builds implement both bindings. Release measurements and qualification remain open.

### ADR-066 — 2026-12-31 — CSV field and record boundaries

A decoded string alone cannot distinguish an empty cell from a quoted empty string. Rewriting a parsed record can also change its quotes and terminator. The [Node parser control](phases/csv-reader.md#node-parser-control) lost a byte of CRLF when using the parser’s raw text.

For [0.21](phases/csv-reader.md#parsing-rules), retain the original logical record and each cell’s quoted state within checked workspace. Count every source byte including the terminator toward the record limit. Match null tokens only on unquoted data cells. Use the [same host conversion domain](phases/csv-reader.md#types-and-conversion) for all three operations. Forward original bytes only after deciding the complete row. Release input spans once consumed or copied into bounded pending output.

Verify the distinction at every split under V1, V3 and V7. Keep header binding separate from data checks. The [CSV implementation](guide/CSV_RECORDS.md) leaves the existing records and Arrow conversion rules unchanged. See the [qualification record](releases/0.21.0.md#qualification).

### ADR-065 — 2026-12-30 — Limits on chunked records

The iterator limit in the streaming contract assumes one item per pull. An input chunk may be empty or already contain the start of another record. Use [one logical probe](READERS.md#row-limits-on-byte-streams) at the row ceiling for CSV and NDJSON. Inspect buffered input first. Stop as soon as a byte proves excess. Empty chunks cannot establish exhaustion.

For a permitted NDJSON line, resolve the [framing, encoding and parser outcomes](phases/ndjson-reader.md#error-precedence) before committing model findings. Keep JSON array semantics unchanged. Verify both bindings with mixed failures and instrumented sources under V4/V7 and J1/J2/J4/J7.

### ADR-064 — 2026-12-30 — NDJSON after CSV

Schedule [NDJSON](phases/ndjson-reader.md) in 0.22. Like CSV, a JSON Lines feed needs one report across chunks, atomic typed output and a stream of original accepted bytes. Line boundaries allow recovery after malformed JSON. Preserve the existing JSON array framing and error behavior.

Reuse the JSON adapter and npm package, the [streaming state from 0.21](phases/csv-reader.md#shared-streaming-validation) and [filtered read checks](READERS.md#filtered-read-preflight). Verify both bindings under J1–J7. CSV keeps its own V1–V7 gates and performance targets.

This revises the schedule in ADR-059, ADR-061 and ADR-062. Move Parquet and Variant together to 0.23 (23A–E), SQLAlchemy to 0.24 (24A–C) and Spark to 0.25 (25A–C). Retain the existing acceptance criteria. Arrow qualification can start after 0.23. Implementation and release approval remain pending.

### ADR-063 — 2026-12-29 — Filtered reads and exact projection

Removing a rejected row can change the result of an adjacent comparison. A filtered pass also needs extra buffers. Use [filtered read preflight](READERS.md#filtered-read-preflight) to reject all dataset rules and plan those buffers before acquiring CSV, Parquet or SQL input. Keep the existing validation report format.

Parquet names can describe both literal and nested fields. Require an exact physical selection after footer binding. Reject ambiguity before decoding pages. The package maintainer will review the shared preflight cases and [P1 and P3 regressions](phases/parquet-reader.md#23c--footer-and-batch-input) in their scheduled phases. Implementation and qualification remain pending.

### ADR-062 — 2026-12-29 — Parquet file reading in 0.22

The original 0.22 scope checked the Arrow Variant extension. A file consumer also needs footer validation, column pruning and a stream of accepted Arrow batches with a report over the full selection.

Schedule the [Parquet reader](phases/parquet-reader.md) in 0.22 using the [shared streaming state](phases/csv-reader.md#shared-streaming-validation). Keep the reader in the Arrow adapter and preserve the 22A–B Variant gates independently of file producer support. This expands the release scope in ADR-059 while retaining the SQL and Spark schedule in ADR-061.

The package maintainer will review P1–P5 under 22C–E and the separate Variant evidence before release. Implementation and qualification remain pending.

### ADR-061 — 2026-12-29 — Share streaming validation across readers

CSV consumers need original bytes and SQLAlchemy consumers need original rows. Both need an exact report over the entire input. Filtering from retained errors would admit invalid rows once the sample fills. Separate per-batch reports would also require reconstructing global positions and diagnostic order.

Use one internal Rust validation state per pass. Each adapter provides field access and emits the original record only after the engine accepts it. Keep parsing, driver access and consumer interfaces in the adapters. Preserve atomic normalization as a separate operation.

The package maintainer will review the [CSV reuse checks](phases/csv-reader.md#shared-streaming-validation) under V2 and V7. Schedule [SQLAlchemy](phases/sql-reader.md) for 0.23 and [Spark](phases/spark-reader.md) for 0.24 after Variant. Spark shares the contract and acceptance fixtures, with native distributed expressions in place of a driver-side row loop. Arrow qualification can still start after 0.22. Implementation and release evidence are pending.

### ADR-060 — 2026-12-24 — Ordered declarations and portable equivalence

- **Context.** A JavaScript object enumerates `"2"` before `"10"` even when a contract declares the reverse order. Python aliases such as `int` can add annotation metadata to a v1 scalar declaration.
- **Decision.** Preserve the existing fluent object builder and add an [ordered-entry builder](phases/node-parity.md#field-order). Expose ordered output names for consumers. Require byte equality for canonical round trips. Use [separate comparisons](phases/node-parity.md#contract-comparisons) for independently authored declarations with verified language aliases.
- **Consequences.** Keep the v1 format unchanged. Pair numeric inputs by declared domain and verify raw JSON token rules separately. Match workspace claims to the guarantee each estimate provides. Use explicit limits for large successful outputs.
- **Owner and evidence.** Package maintainer. Verify [16A–E](phases/0.16.md#delivery-order) on installed candidates. The proposed API spelling and release evidence remain pending.

### ADR-059 — 2026-12-24 — Dedicate 0.16 to portable parity

- **Context.** The 0.15 packages share Rust validation but differ on authoring, readers and output. Even on JSON, Node supports summaries while Python handles nullable binary declarations.
- **Options.** Close inherited gaps alongside future Arrow releases or qualify the complete existing portable surface first.
- **Decision.** The maintainer chose a [dedicated 0.16 release](phases/0.16.md). Require the union of both packages’ portable behavior, including Python opt-in JSON summaries. Keep genuinely host-specific APIs local. Require matching portable changes in every subsequent phase under ADR-057.
- **Consequences.** Revise the remaining schedule in ADR-048. Move scalar layouts to 0.17, collections to 0.18, encodings to 0.19, extensions to 0.20, CSV to 0.21 and Variant to 0.22. Retain V1–V7 and the approved CSV targets. Shift optional integration reviews by one phase. Final Arrow qualification remains unversioned.
- **Owner and evidence.** Package maintainer. Schedule approved. Require the [0.15 matrix](phases/node-parity.md#015-capability-matrix), 16A–E, N1–N4 and U1–U9. Implementation, evidence and release approval remain pending.

### ADR-058 — 2026-12-24 — Node.js integration priorities

- **Context.** The 0.15 API validates records, JSON and Arrow synchronously. Applications still need to connect those calls to typed procedures, request handlers and producers with limited buffering.
- **Options.** Maintain a package per framework, document each integration independently or share interfaces and verify them in real consumers.
- **Planning decision.** Prioritize [Standard Schema, workers and streaming](phases/node-integrations.md). Start Fastify, Express and PostgreSQL with opt-in examples. Require a demonstrated gap in the shared approach before creating a separate package.
- **Consequences.** Keep integrations optional and preserve the shared Rust validation rules. Reuse bounded input and cancellation behavior. ADR-057 continues to govern portable changes. The proposed phase windows do not expand approved release gates.
- **Owner and evidence.** Package maintainer. Require installed consumer fixtures and end-to-end measurements before claiming support. Scheduling, implementation and release evidence are pending.

### ADR-057 — 2026-12-24 — Python and Node.js feature parity

- **Context.** The first npm release exposes a subset of Python authoring and reader operations. The Arrow gates required strict ingestion in both languages, but CSV was scheduled for Python alone.
- **Options.** Continue independent adapter schedules or plan equivalent portable operations in the same release and track inherited gaps explicitly.
- **Decision.** From 0.16, apply the [Node parity plan](phases/node-parity.md) to each new phase. Verify the 0.15 baseline before implementation. Include Node CSV alongside Python and extend the coordinated release model of ADR-056. Keep immutable builders and share Rust behavior across idiomatic host APIs.
- **Consequences.** Each phase must cover authoring, contract exchange, execution, documentation and installed-package evidence. Retain Python-specific and Node-specific integration tests. An exception for a runtime boundary must identify its rationale, portable equivalent and evidence. Moving portable scope requires an explicit roadmap revision.
- **Owner and evidence.** Package maintainer. Use [0.15.0](releases/0.15.0.md) as the baseline. The phase assignments are planning decisions. Implementation, N1–N4 results and release approval remain pending.

### ADR-056 — 2026-12-23 — Coordinated 0.15.0 release

- **Context.** Phase 0.15 was planned as an npm release with Python and Rust staying at 0.14.0. The candidate now also changes the shared Rust engine and the Python records and JSON readers.
- **Options.** Publish npm alone and hold the Python and Rust changes for a later version, or release every package together.
- **Decision.** Release the six Python distributions, three Rust crates and the npm package at 0.15.0 from the same approved commit. Keep portable contract version 1 and the public Python reader API unchanged.
- **Consequences.** Both the [coordinated Python and Rust gates](RELEASING.md#dotted-python-packages-from-014) and the [npm gates](RELEASING.md#planned-npm-release-gates) apply. Python and Rust use the coordinated publishing workflow. The first npm release uses its own maintainer procedure. Python users upgrade the facade and installed adapters together.
- **Owner and evidence.** Package maintainer. The published 0.14.0 wheels and original 14B archive remain the compatibility baseline for 15D. Verify upgrades from 0.14.0 and the complete distribution bundle before release approval.

### ADR-055 — 2026-12-22 — Immutable JavaScript and TypeScript schemas

- **Context.** Both languages need one schema syntax with reusable constrained types, nested models and exact physical widths. Earlier unreleased class and descriptor APIs required duplicated declarations or separate authoring conventions.
- **Options.** Use configuration objects, compose standalone functions or expose immutable chains with methods specific to each physical type.
- **Decision.** Use `lc.object`, `lc.list` and scalar builders with `lc.Infer` for TypeScript. Snapshot mutable inputs at declaration time. Lower to version 1 on compilation. Cache each root's default native plan and compile explicit options independently.
- **Consequences.** This replaces the unreleased APIs from ADR-053 and ADR-054. No class metadata, runtime global changes or per-row callbacks are required. Loading the full portable catalog remains available. Node normalization and export stay outside 0.15.
- **Owner and evidence.** Package maintainer. [Gate 15F](phases/0.15.md#work-packages-and-acceptance) covers logical inference from [#100](https://github.com/eddiethedean/licanius/issues/100), installed ESM and CommonJS consumers, immutable reuse and the published order fixtures.

### ADR-052 — 2026-12-22 — Node Arrow routes and npm package

- **Context.** The first Node release needs to validate the published 14B artifact and accept an existing Arrow JS table. Table producers and IPC decoders expose different layout and parameter domains.
- **Options.** Use direct table-buffer interop or serialize through Arrow JS. Ship one tarball with all prebuilds or separate platform packages.
- **Decision.** Ship synchronous strict IPC stream validation and a checked Arrow JS table-to-IPC path. Require exact IPC coverage for every shipped Python strict Arrow layout. Use BigInt for Node report totals and row positions. Bundle the four native targets in one npm tarball with an optional Arrow JS peer.
- **Consequences.** Record encoder and decoder allocation and input copies separately from managed scratch. Qualify the exact tarball on the declared Node and platform matrix. A single publish covers all binaries, and IPC callers can install without Arrow JS. Record package size before approving the bundle.
- **Review and evidence.** The published 14B artifact is the compatibility baseline. Verify the npm identity, support matrix and [15A–15E evidence](phases/0.15.md#work-packages-and-acceptance) before release approval.

### ADR-051 — 2026-12-21 — Portable contract format and runtime compiler

- **Context.** Gate 15D must consume a 14B export unchanged in Python and JavaScript. A single adapter-specific plan omits information needed to bind other readers. For example, `CompiledSchema` carries projection and family information alongside several lowered representations.
- **Options.** Serialize a private adapter representation, design a binary format or define a versioned UTF-8 JSON document with ordered declarations and typed literals. For runtime compilation, consider raw mappings or typed field descriptors.
- **Decision.** Adopt the [version 1 artifact](phases/0.14.md#portable-artifact-version-1) and [Python interface](phases/0.14.md#python-interface). Export resolved declarations before per-reader lowering. Rebuild immutable bindings and validate their semantics at load time. Preserve the compiled model name as artifact metadata and use `RuntimeSchema` for ordered scalar descriptors. Encode repeated child definitions by value and enforce the same expanded compiler limits before export and during load.
- **Consequences.** Tagged values and explicit layout parameters preserve precision across language boundaries. JSON parsing needs independent resource limits and duplicate detection. Each provider must handle the same schema checks without an optional JSON adapter dependency. Freeze the public format and compatibility fixtures before release.
- **Owner and evidence.** Package maintainer. The 0.14 candidate implements the signatures, format and resource defaults. See the [work packages](phases/0.14.md#work-packages) for required evidence and the [release notes](releases/0.14.0.md#candidate-verification) for candidate results. The published 14B export and post-publication checks remain pending.

### ADR-050 — 2026-12-21 — Dotted Python distributions and standalone imports

- **Context.** In 0.13 the facade owns the public reader modules. Python packaging already normalizes dotted and hyphenated project names to the same identity. A direct install needs the public modules available independently of the facade.
- **Options.** Change distribution spelling alone, put public modules in each native wheel, or let the shared API supply the public modules with lazy provider loading.
- **Decision.** Adopt dotted distribution names and matching standalone imports in [14E](phases/0.14.md#14e--dotted-distributions-and-standalone-imports). The shared API owns the public subpackages. The facade owns the root exports and extends the package path with `pkgutil.extend_path` before importing readers so both installation directories are visible. Preserve the required columns dependency from ADR-047 and existing `licanius_api` imports.
- **Consequences.** Keep the 43-artifact inventory. Test upgrades across the ownership change and exercise remaining adapters after facade removal. Apply the convention to later Python releases, including `licanius.csv` and its `read()` factory in 0.20.
- **Owner and evidence.** The maintainer requested the naming and import change for 0.14 onward. The proposed layout and migration require installed evidence before release. Implementation and publication approvals are pending.

### ADR-049 — 2026-12-21 — Columns diagnostics and output limits

- **Context.** Records counts one conflict per field in a row. Arrow can report multiple duplicate spellings for a field in a schema. Transposing equivalent values also changes the output containers.
- **Options.** Count conflicts per field or per additional spelling. Compare normalized values at a shared byte ceiling or with enough budget for each shape.
- **Decision.** Apply records precedence once per active column field at schema scope. Select diagnostic spellings in declaration order so insertion order cannot change the report. Charge the containers each reader actually builds and test their limits independently.
- **Consequences.** [C2–C4](phases/columns-reader.md#release-gates) require stable capped findings and semantic parity when both outputs fit. Existing records and Arrow behavior stays unchanged.
- **Owner and evidence.** The maintainer requested resolution of both review findings. The [acceptance cases](phases/columns-reader.md#alias-acceptance-cases) are planning requirements. Installed columns evidence is pending.

### ADR-048 — 2026-12-21 — Separate Parquet Variant qualification

[ADR-059](#adr-059--2026-12-24--dedicate-016-to-portable-parity) revises the release numbers below. The original schedule is preserved here for context.

- **Context.** The seven other canonical extensions share metadata dispatch and storage checks. Variant also requires a recursive binary decoder, reconciliation with typed fields and independent fixtures for three storage forms. CSV has an approved 0.20 slot and no dependency on Variant.
- **Options.** Keep all eight extensions in 0.19, move CSV, or give Variant the next open slot after CSV.
- **Decision.** Keep [0.19](https://github.com/eddiethedean/licanius/blob/cefa547970d68c3ab673776b04a67e32000631ec/ROADMAP.md#0190--canonical-arrow-extensions) for the seven other canonical extensions. Keep [0.20](https://github.com/eddiethedean/licanius/blob/cefa547970d68c3ab673776b04a67e32000631ec/ROADMAP.md#0200--native-csv-ingestion) and its V6 targets unchanged. Assign the complete Variant feature to [0.21](https://github.com/eddiethedean/licanius/blob/cefa547970d68c3ab673776b04a67e32000631ec/ROADMAP.md#0210--parquet-variant). This revises the grouping in ADR-033 and the extension schedule in ADR-044. Preserve ADR-047 and the [0.14 gates](phases/0.14.md).
- **Consequences.** Move 19C and 19D to 21A and 21B. Apply the common extension correctness and distribution checks to Variant as well. Verify the full extension set in 0.21 and again during unversioned final qualification. Parquet file ingestion remains independent.
- **Owner and evidence.** The maintainer requested clearer phase boundaries and delegated phase splits. This planning revision authorizes no implementation or publication. All affected gates remain pending.

### ADR-047 — 2026-12-19 — Ship the columns reader in 0.14

- **Context.** Python callers often hold one mapping of column names to equal-length sequences. Without a reader they transpose it into row dicts or build an Arrow table first. The [columns reader plan](phases/columns-reader.md) proposes `lc.columns.read()` as a new native adapter that the facade requires.
- **Options.** Leave it as an unversioned follow-up, add it to 0.13, or ship it in 0.14 beside portable contracts.
- **Decision.** The owner chose 0.14. Add `licanius-columns` as a required dependency of `licanius` beside `licanius-api` and `licanius-records`. Unequal column lengths raise `ColumnLengthError` before any cell is read. Column name findings are schema scope. Row indices match records on the transposed rows.
- **Consequences.** 0.14 gains gate 14D, a new PyPI distribution, eight more native wheels and one more source distribution. Contract loading is checked in a columns-only installation. 0.13 scope is unchanged. Phases 0.15–0.19 keep their numbers.
- **Evidence.** Planning only. All 0.14 gates remain pending.

### ADR-046 — 2026-12-18 — Narrow phase 0.13 to the reader API

- **Context.** The 0.13 plan made two large engine projects release blockers: ordered dataset rules on records and JSON, and exact summaries on every route with new checkpoint and counter machinery. Neither is needed to ship the reader API. A review also found that `names="auto"` returned mixed key styles and that `Alias` silently widened the keys `Column` accepted.
- **Options.** Keep the full scope, renumber phases to add a new 0.14, fold the work into portable contracts, or move it to unversioned follow-ups.
- **Decision.** The owner chose to keep 0.13 focused and allowed breaking changes from 0.12 where they make sense. Move the work to [ordered dataset rules on records and JSON](phases/record-dataset-rules.md) and [exact summaries on every reader](phases/exact-summaries.md) as unversioned follow-ups. In 0.13, keep 0.12.2 ordered-rule and summary support on Arrow and records, return unsupported before acquisition elsewhere and keep `summarize=False`. `lc.Alias` accepts only declared spellings unless `allow_name=True`. `normalize()` takes `names="python"` (default) or `"alias"`. A configured Arrow `text_sources` no longer blocks strict calls. A constrained direct `BaseSettings` subclass binds the first installed adapter helper.
- **Consequences.** P02 becomes a support-boundary package and P08 drops the counter, checkpoint and SIMD dispatch evidence. Phases 0.14–0.19 keep their numbers. Ordered rules and summaries differ by reader until the follow-ups ship.
- **Evidence.** Planning only. All 0.13 gates remain pending.

### ADR-045 — 2026-12-18 — Phase 0.13 implementation baseline

- **Context.** ADR-044 selected a breaking reader API. Compatible readers need one model and report identity, a checked adapter contract and bounded behavior on one-pass input.
- **Options.** Compare separate report wrappers with three checked construction paths, manually synchronized payloads with generated definitions, and shared Python classes in the facade with an independent API package.
- **Decision.** Adopt the [implementation decisions](phases/0.13.md#implementation-decisions) and [reader contract](READERS.md). Use the pure `licanius-api` package for shared identities. Generate public enums, permitted outcomes, payload types and structural checks from two private specifications. Protocol 2 uses string-tagged native tuples and Python dictionaries. Keep one immutable report and derive its public state from a checked count or reason.
- **Consequences.** Keep a common strict baseline, document known representation limits and require explicit conversion. Bound normalization input and output independently of managed scratch. Keep summaries opt-in as narrowed by ADR-046. An incompatible adapter fails before acquisition. Update packaging and migration tests together.
- **Owner.** The maintainer selected tagged tuples and delegated the remaining 0.13 design decisions. These choices apply to planning. Implementation and publication need separate approval.
- **Evidence.** [Completion evidence](phases/0.13.md#completion-evidence) remains pending. Design examples and isolated experiments do not establish installed-package behavior.

### ADR-044 — 2026-12-18 — Reader-first Python API

- **Context.** The 0.12 adapter split leaves callers choosing among schema methods, accessors and format-specific conversion routes. Resource owners need a clear lifetime for repeated operations.
- **Options.** Keep the parallel interfaces, add compatibility delegates, or make readers the sole public execution surface in a breaking release.
- **Decision.** The owner chose [phase 0.13](../ROADMAP.md#0130--reader-first-python-api) for a breaking redesign. Use a single context-managed source hook, reusable and reopenable flags, shared formats, portable base models and opt-in adapter declarations. The [reader design](READERS.md) details the interface to verify. ADR-042 remains scoped to 0.12.
- **Scope.** Keep strict base rules across readers, immutable scalar reader settings, existing adapter capabilities and embedded JSON in Python records. Track application configuration, additional format combinations, standalone codecs, custom decoders, collection builders and new adapter constraints in [separate future phases](../ROADMAP.md#reader-api-follow-ups).
- **Consequences.** Supersede the future schedule in ADR-043. Portable contracts move from 13A–13C to 14A–14C, Node.js from 14A–14E to 15A–15E and Arrow coverage from phases 15–18 to 16–19 with letter suffixes preserved. Gate 15D consumes the unchanged 14B export. Final qualification remains unversioned.
- **Evidence.** The [plan](phases/0.13.md) defines new gates 13A–13E. Implementation approval, gate evidence and release approval are pending.

### ADR-043 — 2026-12-17 — Architecture before portable contracts

- **Context.** Finalizing the portable file format while changing schema compilation, native package boundaries and adapter capabilities would couple the file format to an evolving implementation.
- **Options.** Ship the redesign and portable contracts together or stabilize the internal schema and adapter protocol in a dedicated release first.
- **Decision.** The project owner approved the [architecture-first sequence](../ROADMAP.md#0120--validation-engine-and-python-adapters). Phase 0.12 covers the shared engine, typed adapter interfaces, capability checks, uniform reporting, distribution and migration. Apply ADR-042 to compatibility changes.
- **Consequences.** This supersedes the affected schedules in ADR-032 through ADR-035. Former gates 12A–12C become 13A–13C. Node gates 13A–13E become 14A–14E. Arrow coverage gates 14–17 move to 15–18 with their letter suffixes preserved. Retain the installed 0.13 export for gate 14D and the unversioned final qualification before 1.0.
- **Evidence.** The [0.12 plan](ADAPTERS.md) defines new gates 12A–12D. Implementation approval, installed-artifact evidence and release approval are pending.

### ADR-042 — 2026-12-17 — Compatibility decisions for 0.12

- **Context.** Moving format handling into separate packages affects installations, adapter selection and the meaning of a completed report.
- **Options.** Preserve every 0.11 behavior, redesign without compatibility constraints, or evaluate changes individually against the closest compatible design.
- **Decision.** The project owner chose the third approach. Plan a break when the improvement in design, portability or adherence to SOLID principles justifies the migration cost. Preserve public behavior when a compatible approach achieves the same outcome.
- **Consequences.** For each proposed break, record the affected callers, alternative, benefit, migration and verification in the [adapter plan](ADAPTERS.md#compatibility-decisions). Retain strict validation, explicit conversion, bounded diagnostics, resource and ownership guarantees.
- **Review and evidence.** The principle guides planning. Individual changes and their installed-artifact evidence remain subject to phase review.

### ADR-041 — 2026-12-17 — Ordered Arrow datasets and exact group totals

- **Context.** Sequence checks and group reconciliation need stable findings across Arrow batches with workspace bounded independently of dataset size.
- **Options.** Verify producer order during a serial scan, sort or collect per-key groups, or combine parallel partition summaries. Group findings can use the first row, closing row or end of input.
- **Proposal.** Bind dataset rules to a compiled root for strict Arrow validation. Use a serial scan with one open group per declared key tuple. Verify the key order, reserve full-domain exact accumulators and close each verified group at its final logical row. A bad key invalidates that tuple's open group and prevents later group results.
- **Consequences.** Write findings in global row order with bounded state. Callers supply ordered input. Preserve the requested worker ceiling and report one effective worker for a nonempty dataset scan or zero for empty input.
- **Implementation and evidence.** Reuse the existing Arrow import and inherited rule scans. Scan the same borrowed batch for dataset operands, then merge the two reserved finding prefixes by logical row. The [Phase 0.11 gates](phases/0.11.md#5-acceptance-gates) require installed correctness, ownership, workspace and benchmark evidence.

### ADR-040 — 2026-12-16 — Phase 0.10 predicate compilation and findings

- **Context.** Cross-field validation needs the same typed meaning and capped report order on strict and explicitly coercing routes. A reusable product schema can occur at several paths in the same order.
- **Options.** Attach predicates to reusable models or declare them at the compiled root. Compare identical canonical descriptors or introduce promotion rules across scalar types. Attribute failures to one operand or to the scope that owns the rule.
- **Proposal.** Use immutable declarations supplied to compilation, external-name path segments and a single explicit list scope per item rule. Bind operands with matching canonical descriptors. Use three-valued compound evaluation for nullable operands and suppress rules after an operand representation failure. Emit each failed rule at its scope, ahead of descendants, with a stable ID and the existing summary grouping. [Phase 0.10 plan](phases/0.10.md)
- **Consequences.** Runtime state is bounded by the compiled plan, active traversal, workers and diagnostic cap. Reused item definitions bind to the declared use site. Explicit output calls require predicate validity before returning normalized results.
- **Review and evidence.** The phase implementation uses the existing nested traversal and a bounded merge with the inherited flat Arrow kernels. The installed macOS candidate and primary workload have local evidence. The release matrix, wider performance review and U1–U9 acceptance remain open. [Candidate evidence](phases/0.10.md#7-local-candidate-evidence)

### ADR-039 — 2026-12-15 — Phase 0.9 Arrow text conversion contract

- **Context.** A caller may need a complete coercibility report or an owned typed result. The source's physical text layout and the target schema must both be explicit. Arrow and Python outputs have different exact timestamp domains.
- **Options.** Carry source layout in the target schema or supply it with each explicit call. Return a typed stream or a single table after validation finishes.
- **Decision.** Select mapped UTF-8 layouts per call by external name. Provide separate report-only and typed-table calls. Use batch and converted-buffer limits on materialization, share validated unmapped buffers with retained ownership, and apply the exact normalized output domain when checking coercibility. Keep temporal and decimal text to the documented grammar and target subset. [Phase 0.9 plan](phases/0.9.md)
- **Consequences.** Explicit JSON coercion admits the supported rich text subset. Strict JSON retains its schema preflight. Both Arrow calls require the same representable field layouts. Shared buffers require stable backing through the lifetime of the last output view. The output charge covers converted buffers, while a shared column can retain a larger source allocation.
- **Review and evidence.** See the [candidate verification record](releases/0.9.0.md) for local installed-wheel evidence. Release matrix verification and maintainer approval are pending.

### ADR-038 — 2026-12-14 — Exact temporal and decimal domains

- **Context.** Host datetime precision and the pinned Rust Arrow reader's decimal scale representation are narrower than the metadata and values that Arrow producers can supply.
- **Options.** Limit schemas to a shared host subset, convert during import, or preserve the declared layout and validate in its storage units.
- **Decision.** Preserve the native domain. Use tagged integer rule literals, exact timezone labels, independent calendar components and signed decimal coefficients. Check host representability separately on Python rows. Keep text conversion in 0.9.
- **Consequences.** Compare the original C format with the compiled logical descriptor before constructing a borrowed fixed-width byte view. Preflight checks the exact layout, stride and alignment. The view preserves the producer's values, bitmap, offsets and owner. Retain temporal and decimal rules in exact signed integer representations. Calendar component tags occupy one reserved byte in retained flat Arrow samples and a fixed field in nested and Python samples. Workspace includes fixed arithmetic and schema preflight allowances. The [0.8 plan](phases/0.8.md) records the producer probe and boundary fixtures.
- **Evidence.** The [0.8.0 release record](releases/0.8.0.md#acceptance-status) documents conformance and performance on the installed candidates. The [release procedure](RELEASING.md) governs approval and publication of the exact tagged build.

### ADR-036 — 2026-12-06 — Flat JSON API and parser boundaries

- **Context.** Pipeline callers need to validate raw records without first constructing Python dictionaries, while keeping the released scalar rules and explicit output semantics.
- **Decision.** Add `validate_json` and `coerce_json` to compiled Python schemas for one top-level array of flat records. Accept only exact built-in immutable UTF-8 bytes. Preserve raw numeric token kinds, strict-by-default behavior, explicit coercion, exact bounded diagnostics and immutable input. Reject decoded duplicate keys in every object, including ignored values. Reserve checked workspace from schema, cap, mode and fixed parser limits. Expose stable document error codes and byte offsets, and use `LimitExceededError` for parser ceilings and optional `max_rows`.
- **Consequences.** Report-only calls create no Python row dictionaries or field values. Explicit normalization returns new schema-ordered rows only after the full document passes. Keep nested JSON for Phase 0.7 and separate managed parser memory from output allocations and process RSS.
- **Acceptance target.** Retain the 1.25 primary benchmark ratio on the designated release-evidence host. Record the installed-artifact evidence for gates 6A, 6B and U1–U9.
- **Release host.** On December 6, 2026, the maintainer approved a fresh GitHub-hosted Ubuntu 24.04 x86-64 VM for the 0.6.0 performance gate. The job runs the installed CI wheel alone on that VM. The underlying CPU may be shared. The 1.25 threshold and the remaining performance checks still apply. This exception applies to 0.6.0.
- **Evidence.** [Phase 0.6 plan](phases/0.6.md), the installed conformance suite, and the pinned benchmark generator and results.

### ADR-037 — 2026-12-07 — Nested Python, Arrow and JSON routes

- **Context.** The three input routes need one order model and predictable findings. Arrow schema metadata, JSON syntax and Python object identity impose different checks at their input boundaries.
- **Decision.** Extend the existing compiled-schema entry points with nested required-key TypedDict annotations, reusable models and acyclic forward references. Use fixed-schema struct nodes and homogeneous standard 32-bit-offset Arrow lists; list item wrapper names are producer metadata. Keep nested Arrow layouts unencoded in this phase. Use typed tuple paths of external string names and integer list indices. Count all findings while retaining a bounded ordered prefix. Reject an unpaired surrogate in a JSON object key before lookup or duplicate comparison, including ignored subtrees.
- **Limits.** Cap compiled schema nodes at 4,096 and logical container depth at 16 (the top-level record is depth one). Preserve the 0.6 JSON document parser's depth limit of 32 for all values, including ignored subtrees. A schema usable through every route must satisfy both the compiled schema limits and the JSON framing limit.
- **Consequences.** Reuse the released scalar rules and keep strict/report-only identity, explicit copy-on-write normalization, checked managed workspace, Arrow ownership, and atomic error behavior. The [Phase 0.7 plan](phases/0.7.md) records the public boundaries and installed evidence. No release gate is passed by this decision.
- **Evidence.** The targeted installed macOS ARM64 wheel checks are recorded with this PR. Release acceptance gates 7A–7F and inherited U1–U9 remain pending.

### ADR-035 — 2026-12-06 — Phase workflows and evidence handoffs

- **Decision.** Define one installed workflow, an explicit support table, independent fixture expectations, and a primary performance case for each remaining phase. Carry conformance fixtures and original versioned artifacts to later phases. Track route probes and installed conformance in the Arrow coverage inventory. [Planning and evidence](../ROADMAP.md#planning-and-evidence-for-remaining-phases)
- **Initial plan.** Phase 0.6 validates one top-level JSON array against a flat record schema. Strict numeric checks distinguish integer tokens from fraction and exponent tokens. Valid non-object elements count as row findings. Both APIs accept a caller-set row ceiling, including when returning normalized rows. Its primary benchmark compares 1M caller-owned orders from raw bytes to report. [Phase 0.6 plan](phases/0.6.md)
- **Release review.** Review temporal and decimal families, Node routes and packaging, and extension families in work packages within their existing phases. Keep all phase and universal gates and retain installed evidence per artifact. The workflow examples and benchmark plans specify evidence to collect.

### ADR-034 — 2026-12-06 — Assign matching enhancements to existing phases

- **Decision.** Track already planned sortedness and sequence continuity in 0.11, strict Arrow views in 0.14, direct ListView validation in 0.15, and dictionary-encoded text in 0.16 through their existing issues. Carry the acceptance details into the phase gates.
- **Supporting scope.** Add exact temporal and decimal text grammars to 0.9, nested field and explicit list-item predicates to 0.10, the runtime descriptor compiler to 0.12, and explicit `Utf8View` conversion to 0.14. These use the conversion, predicate, schema compiler and borrowed view work already required in those phases.
- **Evidence.** The [phase gates](../ROADMAP.md#090--explicit-arrow-text-conversion) define the supported scope and required release evidence. Independent features and optional optimizations keep their open release assignments. Implementation and gate results remain pending.

### ADR-033 — 2026-12-06 — Ship complete feature sets

- **Context.** The maintainer wants each remaining version to deliver a distinct feature set with the supporting functionality required to use it. Related work can be implemented in packages under one release plan.
- **Decision.** Keep 0.6 as the native JSON foundation for released flat schemas. Ship native nested JSON with the 0.7 nested-model API and explicit typed output with 0.9 Arrow text conversion. Keep the issues open as implementation tracking. [Nested JSON](https://github.com/eddiethedean/licanius/issues/88) · [Typed Arrow output](https://github.com/eddiethedean/licanius/issues/91)
- **Release grouping.** Complete the temporal and decimal Arrow families in 0.8. Ship Arrow IPC and Arrow JS tables with the initial Node binding in 0.13. Keep the Python-exported portable artifact in 0.12 so Node verifies compatibility with an artifact from a prior installed release. Group Parquet Variant with the canonical Arrow extensions in 0.17 and keep its specialized conformance gates. Renumber the remaining unpublished Arrow coverage phases to 0.14–0.17.
- **Evidence.** Verify pre-Node layouts on the installed Python wheels and carry their fixtures into installed Node conformance in 13E. Verify layouts introduced after the Node launch in both bindings at each phase. Preserve U1–U9 and the unversioned 1.0 qualification milestone. Independent integration, CLI, cache, and runtime convenience proposals retain open release assignments. No phase evidence has been certified by this decision.

### ADR-032 — 2026-12-06 — Narrow the feature release roadmap

- **Context.** The maintainer approved moving optional integrations, output modes and research out of numbered release commitments. Several later gates depended on milestones that supplied no required capability.
- **Options.** Keep the original version assignments with gaps, or renumber unpublished phases around their actual dependencies and track proposals independently. Use contiguous planned feature versions. Released versions keep their existing assignments.
- **Decision.** Make flat native JSON the 0.6 deliverable and retain nested Arrow/Python models in 0.7. Schedule strict temporal/decimal, Arrow text coercibility, top-level predicates, ordered dataset rules, portable contracts, Node Arrow IPC and Arrow JS interoperability in 0.8–0.14. Move the optional CSV, cache, nested JSON, FastAPI, additional conversion and rule modes, CLI, diff, failure stream, broad peer study, and JavaScript-specific features to [GitHub enhancement issues](https://github.com/eddiethedean/licanius/issues?q=is%3Aissue+is%3Aopen+label%3Aenhancement). This supersedes their assignments in ADR-014, ADR-015, ADR-017, ADR-018 and ADR-028 through ADR-031 where applicable.
- **Dependencies.** Export and hash the installed 0.12 contract fixture and use the same artifact in both bindings in gate 13D. Apply hardening where each affected path ships and perform final qualification after all strict Arrow coverage phases in 0.15–0.20. Preserve ADR-030's full-coverage requirement, including canonical extensions and Parquet Variant on verified public routes in both bindings.
- **Evidence.** Revised phase gates and U1–U9 remain pending. Each phase requires its own approval and evidence. The [previous roadmap](https://github.com/eddiethedean/licanius/blob/2f445978d7fc3bd07f6d320f86adb751c712d993/ROADMAP.md#060--optimized-coercion-and-native-jsoncsv-ingestion) records former version assignments and gate IDs.

### ADR-031 — 2026-12-06 — Dataset rules and portable contracts

- Context: Cross-batch checks and reusable contract artifacts make Licanius usable in data pipelines and CI. Advisory rollouts, nested failure streams and fixture generation build on those capabilities.
- Options: Scope all five as one phase, or extend the existing dataset and operations phases and schedule the other features independently.
- Decision (owner-approved planning scope): Add ordered and grouped rules to 0.13 and portable contracts and a validation CLI to 0.14. Verify Python and Node contract parity in 0.16. Record the remaining capabilities under [planned validation follow-ups](../ROADMAP.md#planned-validation-follow-ups), with release assignments pending.
- Consequences: Preserve strict defaults, exact deterministic diagnostics and checked memory accounting. Keep the follow-up schedule independent of the full Arrow type coverage gate.
- Evidence: Pending gates 13D, 14F, 16D and the acceptance criteria of the approved follow-up phases.

### ADR-030 — 2026-12-06 — Full Arrow coverage before stability

- Context: The owner requires full Arrow type support before considering a stable release. The Python and Node bindings can encounter different producer and transport capabilities.
- Options: A single comprehensive type release, or sequential feature releases with installed-artifact acceptance for each family.
- Decision (owner-approved planning scope): Use [0.19–0.24 in the previous roadmap](https://github.com/eddiethedean/licanius/blob/2f445978d7fc3bd07f6d320f86adb751c712d993/ROADMAP.md#0190--remaining-scalars-and-byte-layouts) for scalar layouts, temporal and decimal coverage, collections and variants, encoding composition, canonical extensions and Parquet Variant. Start the coverage matrix in 0.16, verify fallback ingestion routes in 0.17, and make final qualification a separate milestone after 0.24.
- Consequences: Strict native schema, layout and value validation must cover the stable Arrow baseline and canonical extensions through public routes in both bindings. Track producer, transport and validator coverage separately from host-value mappings, coercion and normalization. Each later implementation phase requires its own approval and evidence.
- Evidence: Pending the applicable phase gates, U1–U9, and [final qualification](../ROADMAP.md#full-arrow-type-coverage-before-10).

### ADR-029 — 2026-12-02 — Shared coverage and language-specific APIs

The first npm release targets the broadest set of features it can verify against the completed 0.15 release. The phase 0.16 plan will inventory coverage by input, layout, rule, and output mode, including Arrow JS table input, and record the reasons for any gaps. Phase 0.17 uses that inventory to extend coverage and verify more Arrow JS layouts and producers. [Roadmap](../ROADMAP.md)

Phase 0.18 adds TypeScript inference from runtime schema declarations and asynchronous JavaScript stream validation with backpressure and cancellation. The shared Rust engine supplies the validation semantics, and the binding has separate acceptance tests for inferred types, runtime behavior, and stream resource limits. Each phase requires its own installed npm artifact evidence.

### ADR-028 — 2026-12-02 — TypeScript package release phases

The Node.js prototype validates native-prepared Arrow buffers, existing IPC bytes, and Arrow JS tables through the same Rust core. IPC and prepared input share one ingestion contract. Table integration adds a JavaScript producer boundary with its own compatibility, ownership, and end-to-end performance checks. [Prototype benchmark protocol](../benchmarks/README.md#native-nodejs-prototype)

The roadmap assigns the first npm release to 0.16.0, after 0.15.0, and adds table input in 0.17.0. Each release has its own installed-artifact evidence and maintainer approval. The phase plans will specify the package name, supported runtimes and platforms, benchmark targets, and npm release procedure. [Roadmap](../ROADMAP.md)

### ADR-027 — 2026-12-01: phase 0.3 execution and report baseline

- Context: validated 0.2.0 is published; prototype research and published-wheel mixed-invalid Python benchmarks show the importance of bounded details, full counts, and workload-specific claims.
- Decision (planning): default serial Arrow execution with explicit requested workers 1–64; call-owned batch-local row partitions, deterministic reduction, checked pre-export reservation, measured SIMD dispatch with portable fallback, and explicit exact field/code summaries. Python dictionaries stay serial; full invalid-row selection and persistent pools are not implicit parts of the phase.
- Implementation: reserve partition samples, optional counter vectors and thread handles before export. Start a call-owned Rayon pool on demand and reuse it across batches. Use a 4 MiB minimum per partition, based on startup versus scan cost. Native code checks Python signals after joining batch work and before another producer pull. See the execution choices in the phase plan.
- Evidence gate: preserve the preregistered 3C target and verify the installed artifact across supported platforms before advancing release metadata.
- Detailed plan: [Phase 0.3](phases/0.3.md), [performance protocol](PERFORMANCE.md#phase-03-performance-target), and [published row baseline](releases/0.2.0-published-invalid-rows.json).

### ADR-026 — 2026-12-01: candidate rehearsal and protected release tags

- Context: ordinary CI previously built/tested all wheel targets but did not assemble a full distribution bundle or build/test the source archive until the release tag. The maintainer requested a complete 0.2 release readiness audit and evidence collection.
- Decision: run source-archive rebuild, exact wheel/sdist root-README and version checks, and immutable bundle assembly in reusable PR CI and tag CI. On tags, publish the verified bundle from the same successful workflow run only after matching-version, main ancestry, and authorized tagger checks. No secret is exposed to PR jobs. Trigger the isolated 0.2 performance job on demand with the `release-benchmarks` PR label; preserve raw measurements, environment and exact wheel hashes.
- Consequences: PR checks now produce the same nine-file manifest as release checks; a pre-tag manifest represents the tested PR merge commit, not the future tag. The GitHub-hosted benchmark VM is isolated from other repository jobs but its underlying physical CPU is not guaranteed exclusive. Cancel superseded PR CI runs to avoid duplicate runner queues. The active repository ruleset restricts `v*` tag creation to the owner (the workflow's default maintainer); update the ruleset and `RELEASE_MAINTAINERS` together when extending authorization.
- Evidence: [candidate CI and release record](releases/0.2.0.md), [published artifact configuration](RELEASING.md), and [active GitHub ruleset](https://github.com/eddiethedean/licanius/rules/28511381). Maintainer tag/publishing and post-PyPI verification are separate from pre-tag gates; all completed for 0.2.0 as recorded in the release record.

### ADR-025 — 2026-12-01: phase 0.2 implementation baseline

- Context: 0.1.0 has a successful tag build and publish job. Phase 0.2 adds eleven fixed-width types, Python rows and optional coercion while addressing the measured scalar bottleneck. Ambiguous row counting, float divisibility, parser limits and caching would otherwise cause incompatible implementations.
- Decision: adopt the [phase 0.2 plan](phases/0.2.md) and [benchmark protocol](PERFORMANCE.md#phase-02-performance-and-memory-gates). Use exact represented-value float divisibility, 128-character ASCII text tokens, immutable per-class schema caching with explicit invalidation, schema-order declared diagnostics followed by insertion-order unexpected keys, explicit output-only copy-on-write and mode-specific managed workspace. Bound Arrow sample ordering with a compact cap-sized accumulator; retain independent oracle and existing 0.1 semantics. Keep dependency-free row tests on every wheel platform. Preserve later phase boundaries and all 2A–2H/U1–U9 gates.
- Consequences: common decimal-looking float multiples can reject; output allocation is separate from managed scratch; row shape diagnostics add optional field identity; strict mode and Arrow behavior remain compatible. No global buffer/result cache, no raw parser, SIMD or parallelism in this release. Reconsider only with documented contract and evidence.
- Evidence: planning only. Prior 0.1/prototype measurements inform priorities; no 0.2 speed, capacity, implementation, or release gate claim yet.

### ADR-024 — 2026-11-30: explicit prototype performance and memory optimization plan

- Context: a matched local benchmark found the v0.6 prototype substantially faster than the 0.1 serial implementation. Source inspection and cap-zero, empty-table and explicit-SIMD ablations point primarily to the architecture of the scan; 0.1 also reserves more schema diagnostic workspace under a richer contract. Several prototype mechanisms were described only broadly or omitted from the roadmap. The maintainer requested a complete optimization audit and plan update.
- Decision: retain 0.1 as a scalar baseline and introduce portable typed column scans, pre-loop dispatch, count/sample separation, one-pass exact dictionary lookup and bounded compiled schema reuse in 0.2 (2H). Keep specialized kernels, adaptive validity, tiled prefix sampling, worker/pool tuning and optional build experiments in 0.3 (3G); encoded caches/run weighting and global quotas in 0.4 (4E); native parser, cache and output construction in 0.6 (6D); batch-level HTTP validation in 0.8 (8I). Maintain the approved fifteen phases, existing 3C target, and strict memory/ownership/error contracts. Record measured and unmeasured techniques separately in [OPTIMIZATIONS.md](OPTIMIZATIONS.md).
- Consequence: each optimization has an explicit clean-project gate. Do not port the prototype wholesale, replace the reference oracle, weaken diagnostic precision or release evidence, or adopt experimental tuning constants as public guarantees. Preserve bounded scratch and compare like memory categories; optional tuning needs measured benefit and platform evidence.
- Evidence: local matched benchmark and controlled ablations (raw records under `docs/releases/optimization-research/`). All new release gates remain pending.

### ADR-021 — 2026-11-30: initial 0.1 implementation and evidence

- Context: the 0.1 plan had been refined but the repository still contained only build scaffolding. The owner asked to implement the first phase using the clean project and earlier research as design input.
- Decision: implement strict `UInt8`, `UInt64` and `Float64` Arrow validation through Rust/PyO3, Python declarative schemas, nullability and numeric bounds, exact counts, capped ordered diagnostics, schema-only checks, workspace estimates, stream-first C Data/Stream imports and a scalar single-worker scan. Keep the project at `0.0.0.dev0`; do not tag or publish until every phase gate and owner release decision is complete.
- Consequences: Python-object validation, coercion, additional types, nested/encoded Arrow, workers and SIMD remain deferred. The native memory budget covers only Licanius-controlled per-call capacity; Arrow values, producer/runtime overhead, Python report objects and process RSS are reported separately. Windows ARM64 has package/API smoke coverage, but no PyArrow integration coverage with the pinned PyPI producer.
- Evidence: `cargo fmt --all -- --check`, `cargo test --workspace --locked`, release-profile installed-wheel and sdist integration suites (144 tests each), an independent seeded Python oracle, buffer-address/ownership checks, and CI run [46567984414](https://github.com/eddiethedean/licanius/actions/runs/46567984414) are recorded in the phase and testing documents. The advisory benchmark does not show a speed advantage for the serial implementation. Dedicated-host evidence, final callback/lifetime review, candidate manifest verification and publishing setup remain open.

### ADR-022 — 2026-11-30: Licanius project license

- Context: the 0.1 implementation and release workflow need an explicit project license and distributable license metadata. The maintainer delegated this choice.
- Decision: license Licanius-authored source under the MIT License, with copyright attribution `Odos Matthews` and year 2026. Set the PEP 639 SPDX expression and Cargo workspace license to `MIT`. Preserve upstream dependency terms separately: choose MIT where an upstream SPDX expression offers it; retain mandatory `AND` terms and licenses without an MIT option. Copy upstream license/notice files from all locked Cargo registry packages into the source tree and package them in both wheel and sdist.
- Consequence: users may reuse Licanius-authored code under MIT terms; the MIT grant does not replace, simplify or relicense bundled third-party components. Regenerate the third-party file inventory after changing `Cargo.lock` and review any new license expression before release.
- Evidence: `LICENSE`, Python and Cargo package metadata, the 67-package inventory in `LICENSES/THIRD-PARTY-NOTICES.md`, and the SPDX identifier `MIT`. The MIT License is OSI-approved and `MIT` is its SPDX identifier ([OSI](https://opensource.org/license/mit), [SPDX](https://spdx.org/licenses/MIT.html)).

### ADR-023 — 2026-11-30: Windows ARM64 0.1 support boundary

- Context: PyArrow 23.0.1 has no Windows ARM64 wheel, so the configured CI cannot exercise Arrow C Data/Stream interoperability on that target.
- Decision: continue building the CPython 3.11 stable-ABI wheel and smoke-test it natively under CPython 3.14, including import and schema compilation. Exclude Arrow producer validation on Windows ARM64 from the 0.1 supported-platform claim. Reopen the claim only after a conforming producer is available and the installed wheel passes the producer, ownership and validity suite on native Windows ARM64.
- Consequence: the eight-wheel package matrix remains; users on Windows ARM64 can import the package and compile schemas, but 0.1 does not promise `validate_many()` Arrow ingestion there. The restriction does not change Arrow support on the other tested targets.
- Evidence: CI run [46567984414](https://github.com/eddiethedean/licanius/actions/runs/46567984414), 20/20 jobs green, including the Windows ARM64 API smoke job; pinned [PyArrow 23.0.1 files](https://pypi.org/project/pyarrow/23.0.1/#files).

### ADR-013 — 2026-11-30: Python annotation aliases

- Context: users should be able to write ordinary Python annotations in declarative validation schemas while retaining precise physical descriptors where required.
- Decision: use fixed canonical defaults rather than producer-dependent inference or coercing input; `float` maps to Float64, `int` to signed Int64, `bool` to Bool, and string/binary/collection/date annotations follow their respective introduction phases. See [the mapping table](CONTRACT.md#python-annotation-mappings) for exact defaults and explicit representation requirements.
- Consequence: regular annotations are convenient but remain strict; unsupported aliases, representations and ambiguous parameterized types raise schema errors. Explicit descriptors still control physical width/storage.
- Evidence: pending; each alias requires canonical-schema and validation parity, invalid-input and boundary tests in its release phase. Owner preference: support Python types as schema annotations.

### ADR-014 — 2026-11-30: validation usability helpers

- Context: users need to diagnose schema failures, estimate workspace before large calls, inspect errors, debug individual records, match source field names, compare schemas across releases and retain type hints in HTTP handlers.
- Decision: plan metadata-only explanations, workspace estimates and report helpers in 0.1; single-row validation and explicit external names in 0.2; worker-aware estimates and opt-in exact grouped error counts in 0.3; typed FastAPI declarations in 0.8 and schema diffs in 0.14 (as revised by ADR-017). See the [proposed contract](CONTRACT.md#user-facing-validation-helpers) and phase acceptance gates.
- Consequence: these features reuse the canonical compiled schema, reservation planner and native validation semantics. Extra output/counters have bounded costs. Schema comparisons expose uncertainty and the TypedDict adapter must maintain a single source of field declarations.
- Evidence: pending phase-specific correctness, memory, interoperability, static typing and benchmark gates.

### ADR-015 — 2026-11-30: optional coercion and text ingestion

- Context: user input and JSON/CSV fields commonly arrive as strings. The v0.5/v0.6 experiments showed that coercibility checks can avoid rebuilding data, and direct native text ingestion can reduce intermediate allocations. The owner wants basic coercion available early.
- Decision: opt-in fixed-width Python row coercion and explicit normalized output at 0.2, measured parser/cache/copy optimizations and native JSON/CSV at 0.6, FastAPI integration at 0.8 and direct/fused routes at 0.9, Arrow text adapters at 0.10, and temporal/decimal parsing at 0.11 (as revised by ADR-017). Strict validation remains the default and source data stays immutable. Cache is opt-in pending evidence. See [coercion contract](CONTRACT.md#optional-coercion).
- Consequence: conversion semantics, native managed scratch, materialized output memory, parser limits and source-specific grammar must be explicit. The validation report and normalized output are separate public results. Evidence must compare equivalent accepted values and output representations and disclose losses or unsupported conversions.
- Evidence: pending clean-project phase gates; the [prototype research](RESEARCH.md) informs design but does not certify a release.

### ADR-016 — 2026-11-30: basic validation constraints

- Context: the public schema API should cover familiar Python/Pydantic-style field constraints as well as bulk validation.
- Decision: make inclusive/exclusive bounds and Float64 aliases explicit at 0.1; add equality/divisibility and signed integer aliases at 0.2; length, text contents, nonempty/nonblank, bounded regex, membership/enum and offline common format checks at 0.5; list length constraints at 0.7 (as revised by ADR-017). See the [constraint catalog](CONTRACT.md#basic-constraints-and-reusable-types). Compound constraints compile together where compatible.
- Consequence: exact target values and defined Unicode units, regex semantics, format variants and numeric divisibility rules are part of the contract. Aliases expand into canonical types and constraints; unsupported rules and contradictory bounds fail explicitly. No implicit normalization or network lookups.
- Evidence: pending phase-specific oracle, edge-case, memory and performance tests in gates 1F, 2G, 5E, 5F and 7A (as revised by ADR-017).


### ADR-010 — encoded Arrow and large reports (0.4.0)

- Declare Arrow storage as field metadata over the existing scalar schema. This keeps widths explicit and lets Python record calls use the same logical rules. Malformed storage raises an existing structural exception; referenced values and clipped runs contribute ordinary logical cell errors.
- Use a single call-wide native sample capacity above cap 1,024, with exact counts followed by deterministic batch-local quotas. Preserve the pre-export cell reservation even for short sources. Size structural details from the observed mismatch count under the same caller budget, so matching calls with large caps avoid reserving schema issues they never produce. Reserve bounded dictionary cache capacity separately.
- The [0.4 implementation plan](phases/0.4.md) specifies the supported layouts, accounting and 4A–4E gates.


### ADR-011 — variable-width scalars and bounded rules

- Add flat Arrow UTF-8 and binary with exact offset widths and borrowed buffers. Both widths share Python scalar types. Invalid Arrow UTF-8 is structural and Python surrogate code points are cell failures.
- Compile membership over exact canonical values, including explicit enum snapshots. The extended predicates compose with existing fixed-width coercion and null rules. Keep representation and constraint precedence fixed across count and sample passes.
- Use the locked Rust regex compiler to prepare Thompson states. Reserve one fallible search arena for each reserved partition and reuse the total accumulator's arena for ordered fill. The Python row path reserves a single staging buffer for regex or bounded offline format input and scans exact Unicode via the stable ABI.
- See the [0.5 implementation plan](phases/0.5.md) for semantics and evidence requirements.

### ADR-017 — 2026-11-30: split the roadmap into fifteen releases

- Context: the original nine-phase roadmap grew after prototype experiments, feature requests and the owner's review. The 0.5 and 0.8 phases in particular contained several separately releasable capabilities. No production release or gate certification has occurred.
- Alternatives: keep the original nine larger phases, or split later releases along independently testable feature boundaries.
- Decision (owner approved): adopt fifteen sequential feature releases, 0.1.0 through 0.15.0. Preserve 0.2 basic optional coercion and 0.8 optional FastAPI integration. Separate numeric optimization from text optimization, strings from nesting, initial HTTP integration from fused routes, raw text from Arrow conversion, and cross-field rules from dataset rules. The updated [roadmap](../ROADMAP.md) is authoritative. 1.0 requires its own stability approval.
- Consequences: retain strict default semantics, memory/ownership/error requirements and all nine universal gates at every phase. Previously specified evidence is allocated to the phase introducing the behavior. Each new release requires its own tests and measurements; no prototype results or prior planned gate status carry forward. Earlier live API and compatibility commitments remain subject to inherited gate checks. The release workflow accepts multi-digit minor versions without changes.
- Gate crosswalk from the nine-phase plan (all still pending):

| Previous gates | Current gates | Scope |
|---|---|---|
| 1A–1F, 2A–2G, 3A–3E, 4A–4D | unchanged | Initial validation, coercion, numeric performance, encoded Arrow |
| 3F | 6A | Text coercion optimization |
| 5A–5C | 5A–5C, 7A–7C | Variable width and nested types |
| 5D | 6B–6C, 10A–10B | Raw JSON/CSV and Arrow text evidence |
| 5E | 5E, 7A–7B | Scalar text constraints and list length |
| 6A–6B | 11A–11B, 5F, 5B | Temporal/decimal and scalar membership |
| 6C–6D | 11D, 11C | Temporal/decimal release and conversion |
| 6E | 5F, 11A–11B | Membership, formats and temporal/decimal constraints |
| 7A–7C | 12A–12C, 13A–13C | Cross-field and dataset rules |
| 8A–8C | 14A–14B, 14D; 8G | Ecosystem, competitor matrix and release scope |
| 8D | 8D | Initial FastAPI actual HTTP evidence |
| 8E | 8E, 14C | TypedDict and schema diffs |
| 8F | 9E–9F, 8D | Fused/raw HTTP routes and initial coercion |
| 9A–9D | 15A–15D | Compatibility and hardening |

Gate identifiers applicable after this planning revision are those in the current roadmap. Historical prototype versions and measurement results are unchanged.


### ADR-018 — 2026-11-30: ergonomic nested model support

- Context: Pydantic supports nested, recursive and generic models, typed mappings, and tagged unions. Licanius should make common nested records equally natural to declare while retaining strict validation of existing data and its Arrow/managed-workspace design.
- Decision (owner approved): support reusable nested ValidationModel and required-key TypedDict declarations, acyclic forward annotations, multidimensional lists, local aliases, per-element constraints and nullable containers/items in 0.7; add nested OpenAPI, typed request/response models and actual HTTP evidence in 0.8, native nested JSON and fused response output in 0.9, and explicit typed nested cross-field paths in 0.12. The [nested contract](CONTRACT.md#nested-models-07) includes the Order/Address/Product acceptance example. Prioritize discriminated unions, then scope typed mappings, recursive schemas and statically parameterized generics in later dedicated phases. Retain the approved 15-phase schedule; later features receive version assignments and gates via a future roadmap decision.
- Consequences: compile reusable fixed schemas once; preserve strict/report-only identity, deterministic bounded typed error paths, active-path cycle detection, parent/child validation semantics, and bounded traversal workspace. Opt-in normalization must reuse unchanged subtrees and return no partial output. Advanced types and arbitrary model construction/default insertion are outside the current commitment.
- Evidence: pending gates 7D–7E, 8H, 9G and 12D, alongside inherited universal and phase gates. Compare nested workloads to Pydantic BaseModel, Pydantic TypedDict and msgspec with matched semantics and explicit allocation/output differences; no nested speedup is yet measured.


### ADR-019 — 2026-11-30: implementable 0.1 release baseline

- Context: the first phase already had a bounded strict Arrow scope and six release gates but needed a work sequence, public contract defaults, fixed mismatch/report semantics, precise protocol selection and an explicit baseline benchmark.
- Decision: adopt the [0.1 implementation plan](phases/0.1.md) as the work breakdown and implementation baseline. Use compile(), validate_many(), check_schema(), estimate_workspace() and report.raise_for_errors(); default cap 100 and managed budget 64 MiB. Exact declared types/ordered names; source nullable metadata flags do not override required value rules. Single-worker scalar checks, no requested conversion or fallback, finite CPU streams to exhaustion, stable primary errors and row-major cap. Schema-only metadata checks use separate export; exact counts and bounded error rendering. Keep producer/lifetime and allocation distinctions explicit.
- Consequences: phase 0.1 retains its original scope and 1A–1F/U1–U9 gates. P01–P07 are reviewable internal increments. Dependency versions, stable exception mapping, concrete managed layout size and support evidence are finalized during implementation. Owner license/ownership and protected release/token decisions remain required before publication; no implementation or approval is claimed. Later phases and their gates remain unchanged.
- Evidence: pending. The implementation plan defines the required proof including independent oracle, ownership, installed wheels (expanded to eight by ADR-020), source archive, benchmark/RSS evidence and approved release artifact hashes.


### ADR-020 — 2026-11-30: portable release wheel matrix and stable ABI

- Context: the owner requested the same platform coverage and Python 3.11+ wheel strategy as [Skarmory's release workflow](https://github.com/eddiethedean/skarmory/blob/main/.github/workflows/release.yml).
- Decision: build eight platform-specific cp311-abi3 wheels, one each for glibc Linux and musl Linux x86_64/aarch64, macOS x86_64/arm64 and Windows x86_64/ARM64. Use the same portable libc floors and native Intel macOS runner. Enable pyo3/abi3-py311 for source and wheel builds. Verify each target by exact wheel tag and actual installation on matching hardware or Alpine on matching hardware, using Python 3.11/3.14 where available and Windows ARM64 3.14. Regular CI also covers CPython 3.11–3.14. Keep the approved candidate manifest and tag release workflow.
- Consequence: 1D and subsequent universal packaging gates require all eight wheel files plus one tested sdist, with an exact target manifest; ABI3 compatibility does not substitute for runtime evidence. PyO3 APIs must work under the stable ABI and future optimization decisions must measure the effects of any limited-API tradeoffs. No additional version or producer support is claimed without execution.
- Evidence: pending clean-project gate 1D and cross-platform CI; record successful runs and installed artifact hashes.
