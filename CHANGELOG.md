# Changelog

## [0.21.0](docs/releases/0.21.0.md) — Native CSV

- Validate UTF-8 CSV files, chunks or in-memory bytes in [Python](docs/guide/CSV_RECORDS.md) and [Node.js](docs/guide/NODE.md#csv). Cells start as text. Enable conversion explicitly for numeric, Boolean, date, timestamp and decimal targets.
- Configure quoting, escaping, initial spaces, UTF-8 BOM handling, CR endings, blank data lines and field size limits. Python `read_file` borrows an open binary handle.
- Stream accepted typed records with `open_valid_rows` or `openValidCsvRows`, including headerless data with supplied names.
- Normalize the whole input to typed rows or stream the original header and accepted records. Filtering preserves quoting and line endings. Read to EOF to get the full report and skipped count.
- [Route accepted and rejected records](docs/guide/CSV_RECORDS.md#route-accepted-and-rejected-orders) in one pass, stream original rejections, inspect positions and progress, or consume bounded batches of accepted rows.
- Inspect dialects and preview positional strings. Configure comments, preambles, header mapping, trimming, field-specific null tokens and scalar formats in either binding.
- [Add the CSV adapter](docs/guide/MIGRATIONS.md#upgrade-to-021) with `licanius[csv]` or standalone `licanius.csv`. The npm package includes CSV. Existing v1 model contracts keep their format.

## [0.20.0](docs/releases/0.20.0.md) — Canonical Arrow extensions

- Validate [seven canonical Arrow extensions](docs/guide/ARROW.md#canonical-extensions) on Python and Node.js. Check field identity and storage before scanning JSON values, Bool8 equality and variable tensor dimensions.
- Use [Node buffer inputs](docs/NODE_API.md#direct-buffers-020) to distinguish a dictionary of extension values from an extension on dictionary storage. Arrow JS tables can now retain adjacent dictionary layers.
- [Upgrade contract readers](docs/guide/MIGRATIONS.md#upgrade-to-020) before exchanging the new v1 type. Published 0.19 packages reject it.

## [0.19.0](docs/releases/0.19.0.md) — Composable Arrow encodings

- Validate dictionary text, encoded collections and encoded items in Python and Node IPC. Arrow JS tables accept compatible dictionaries.
- Declare adjacent storage layers with `EncodingChain` or `encodingChain`. Upgrade v1 contract readers before sending new declarations.
- Count repeated logical items toward the default visit limit. Check unused dictionary storage and ignored map keys. [Upgrade from 0.18](docs/guide/MIGRATIONS.md#upgrade-to-019)

## [0.18.0](docs/releases/0.18.0.md) — Arrow collections and unions

- Validate LargeList, FixedSizeList, both ListView widths, Map and both union modes in Python and Node IPC. Arrow JS tables support the five non-view layouts.
- Reject null map entries and keys even in ignored columns.
- Exchange Arrow declarations in v1 contracts. Earlier releases reject the new tags.
- Count each logical occurrence, including repeated ranges. Scans selecting these layouts default to 16,777,216 visits. [Migration notes](docs/guide/MIGRATIONS.md#upgrade-to-018) cover the limit and dense union ordering.

## 0.17.0 — Arrow scalar and byte layouts

- Validate Null, Float16, fixed-size binary, binary views and UTF-8 views in Python and Node IPC, including fields in structs and standard lists. Arrow JS tables support the first three.
- Convert UTF-8 views explicitly to supported flat targets. Validation remains strict by default. The new declarations cannot appear in normalized output.
- Exchange the five declarations in version 1 contracts. Older loaders reject the new tags. Node support and workspace checks now accept an operation.
- **Upgrade impact.** Ignored Arrow columns undergo storage checks. Malformed input can now fail a scan, and checking ignored view data adds read time.

[Release notes](docs/releases/0.17.0.md) · [Upgrade from 0.16](docs/guide/MIGRATIONS.md#upgrade-to-017) · [Publication status](docs/releases/0.17.0.md#publication)

## 0.16.0 — Portable contracts and normalization

[Published December 27, 2026 UTC](docs/releases/0.16.0.md#publication)

- Exchange version 1 contracts between Python and Node.js in either direction. Node builders support ordered entries, alternate aliases, projection, exact Arrow types and portable rules.
- Validate columns and synchronous record sources in Node. Check support, estimate workspace and request grouped counts. Use explicit conversion or normalize into fresh records, columns, IPC streams and Arrow JS tables.
- Validate nullable binary fields in Node JSON. A null follows field nullability and a non-null token produces `type_mismatch`. Malformed documents raise `invalid_json`.
- Request exact grouped counts for standalone Python JSON validation and normalization, including at zero retained details. Embedded JSON summaries remain unsupported.

[Release guide](docs/releases/0.16.0.md) · [Upgrade from 0.15](docs/guide/MIGRATIONS.md#upgrade-to-016)

### Breaking change for Node.js diagnostics

For `extra_field` findings on records, columns and JSON, read the unexpected key
from `issue.sourceName`. Code written for 0.15 that reads `issue.path.at(-1)`
will now get the containing field or list index, or `undefined` at the root.
The path identifies the containing object and `issue.field` is null.
For example, an unexpected `zip` inside `address` now has
`path: ["address"]` and `sourceName: "zip"` instead of `path: ["address", "zip"]`.

## 0.15.0 — Python, Rust and Node.js

The macOS wheels now target Apple Silicon only. The last release with Intel Mac wheels is 0.14.0. Linux and Windows targets are unchanged.

Add a typed npm package for strict Arrow IPC streams, supported
Apache Arrow JS tables, JavaScript records and UTF-8 JSON. Define models with
immutable builders or load portable contracts exported by Licanius 0.14 or 0.15.
Record validation checks descriptors by default. Opt into direct reads with
`{ trusted: true }` for stable plain JavaScript records. Specialized JavaScript
checks support numbers, BigInt, strings, Booleans, nested objects and lists.
Counts and row positions use BigInt.

The Python readers reuse prepared checks for ordered records and share JSON
number parsing with Node.js. Mixed record schemas avoid repeating text checks,
and compact arrays use the same integer scanner as JSON objects. Update the
Python facade and installed adapters together. Version 1 contracts remain compatible.

[GitHub Release](https://github.com/eddiethedean/licanius/releases/tag/v0.15.0) · [Packages and checksums](docs/releases/0.15.0.md#publication) · [Quickstart](docs/guide/NODE.md) · [Node API](docs/NODE_API.md)

## 0.14.0

Add portable validation contracts, scalar runtime compilation, native Python
columns and standalone dotted imports. The facade includes both records and columns.
[Release notes](docs/releases/0.14.0.md) · [Upgrade guide](docs/guide/MIGRATIONS.md#upgrade-to-014)

Published to PyPI and crates.io on December 23, 2026 UTC. All 43 public files matched the verified release manifest. [Publication and verified artifacts](docs/releases/0.14.0.md#publication)

## 0.13.0

Breaking release: the 0.12 validation methods are replaced by readers. [Release notes](docs/releases/0.13.0.md) · [Migration guide](docs/guide/MIGRATIONS.md#upgrade-to-013)

Published on December 21, 2026 UTC to PyPI, crates.io, and GitHub. Verification covered all 26 wheels, five Python source archives, three Rust crate archives, and the tagged documentation. [Publication and verified artifacts](docs/releases/0.13.0.md#publication)

- Replace the 0.12 validation methods with readers. `lc.records.read_one`, `lc.records.read`, `lc.json.read` and `lc.arrow.read` return readers whose `validate`, `normalize`, `check_support` and `estimate_workspace` methods share one `ValidationReport` and `ValidationIssue` shape. Arrow readers add `check_schema`.
- Add reader sessions with explicit `open()`, `close()` and context management, `ReaderStateError` and `ReaderExhaustedError`, and custom readers that supply `open_source()`.
- Add frozen reader settings under `lc.records.Settings`, `lc.json.Settings` and `lc.arrow.Settings` with the shared `BaseSettings` and `@settings_check`, including `formats` for embedded JSON.
- Make `Alias` match only its exact key by default; `accept=` adds alternatives and `allow_name=True` also accepts the Python name. A rejected Python name reports `forbidden_name`. Paths, `FieldRef`, `formats` and `text_sources` use Python names, and `normalize()` emits them unless `names="alias"` is given.
- Bound normalized output with `DEFAULT_MAX_OUTPUT_BYTES` and check the workspace budget before materializing output.
- Optimize prepared reader calls, flat alias lookup and repeated diagnostics. Record the remaining unchanged-record normalization cost in the release evidence.
- Split the pure Python interface into `licanius-api`; `licanius`, `licanius-records`, `licanius-json` and `licanius-arrow` pin it exactly. Ordered dataset rules on records and JSON and summaries on JSON return unsupported reports and move to follow-up phases. See the [migration guide](docs/guide/MIGRATIONS.md#upgrade-to-013).

## 0.12.2

Published on December 18, 2026 UTC to PyPI, crates.io, and GitHub. Verification covered all 25 wheels, four Python source archives, three Rust crates, and the tagged documentation. [Publication and verified artifacts](docs/releases/0.12.2.md#publication)

- Add package-specific READMEs for the Rust crates and the Records, JSON, and Arrow Python adapters. Registry builds use the new package descriptions.
- Document the benchmark-only Node.js prototype in its crate directory. [Release notes](docs/releases/0.12.2.md)

## 0.12.1

Published on December 18, 2026 UTC to PyPI, crates.io, and GitHub. Verification covered 25 wheels, four Python source archives, three Rust crates, clean public installs, and the tagged documentation. [Publication and verified artifacts](docs/releases/0.12.1.md#publication)

- Repair the Python adapter source archives so all license files named in their metadata exist at the declared paths.
- Validate those paths when checking the coordinated release bundle. The validation APIs are unchanged. [Recovery record](docs/releases/0.12.1.md)

## 0.12.0

Publication was partial. Use 0.12.1 for the complete adapter set. [Partial publication details](docs/releases/0.12.0.md#publication)

- Split the Python interface from the native records, JSON and Arrow adapters. The base install includes records. The `json` and `arrow` extras add their matching adapters, and the Arrow extra includes PyArrow.
- Add typed format accessors and `check_support`. Validation and normalization return an unsupported report for a capability gap before reading the source.
- Require an explicit workspace mode. Preserve the existing validation methods as delegates and support restoring trusted 0.11 reports.
- Extract reusable Rust validation and PyO3 code. See the [migration guide](docs/guide/MIGRATIONS.md#upgrade-from-0110) and [release review](docs/releases/0.12.0.md).

## 0.11.0

Published on December 17, 2026 UTC to PyPI, crates.io, and GitHub. Verification covered all nine PyPI distributions, both Rust crates, and the public installation and documentation smoke test. [Publication and verified artifacts](docs/releases/0.11.0.md#publication)

- Add `Monotonic`, `SequenceStep`, `GroupCount` and `GroupSum` to strict Arrow validation. A single call checks adjacent rows and contiguous groups across batch boundaries.
- Include the declared rule ID in dataset findings and the fixed dataset state in workspace estimates. Existing calls with no dataset rules keep their behavior.
- Support single and multiple inheritance for `ValidationModel` schemas, including nested models. Subclasses inherit aliases and constraints and can replace field declarations in place.
- See the [ordered dataset guide](docs/guide/DATASETS.md), [upgrade notes](docs/guide/MIGRATIONS.md#upgrade-from-0100) and [release notes](docs/releases/0.11.0.md).

## 0.10.0

Published on December 17, 2026 UTC to PyPI, crates.io, and GitHub. Verification covered all nine PyPI distributions, both Rust crates, and the public installation and documentation smoke test. [Publication and verified artifacts](docs/releases/0.10.0.md#publication)

- Add typed comparisons and compound predicates over fields in a row or fields of the same list item.
- Report each failed predicate at its scope with the declared rule ID and deterministic capped details across Python, JSON, and Arrow.
- See the [typed predicate guide](docs/guide/PREDICATES.md) and [release notes](docs/releases/0.10.0.md).

## 0.9.0

Published on December 16, 2026 to PyPI, crates.io, and GitHub. All eight PyPI distributions and the public installation and documentation smoke test were verified. [Publication and verified artifacts](docs/releases/0.9.0.md#publication)

- Add explicit Arrow text validation and typed table output over UTF-8 and Large UTF-8 sources.
- Add exact Date32, timestamp and fixed-scale decimal text conversion to supported Arrow, Python record and JSON paths.
- See the [release notes and distribution verification](docs/releases/0.9.0.md).

## 0.8.1

Published on December 15, 2026 (December 16 UTC) to PyPI, crates.io, and GitHub. All 25 applicable tag workflow jobs and the public installation and documentation smoke test passed. [Publication and verified artifacts](docs/releases/0.8.1.md#publication)

- Skip integer coefficient construction for eligible exact Decimal values in Python dictionaries.
- Preserve strict quantum and precision checks, exact ordered findings, and managed workspace limits.
- [Release evidence and publication status](docs/releases/0.8.1.md).

## 0.8.0

Published on December 15, 2026 to PyPI, crates.io, and GitHub. All 25 applicable tag workflow jobs and the public installation and documentation smoke test passed. [Publication and verified artifacts](docs/releases/0.8.0.md#publication)

- Validate exact dates, times, timestamps, durations, three calendar interval layouts and four decimal widths in CPU Arrow batches and streams, including nested lists and structs.
- Validate the corresponding exact Python values. Use `Ticks` and `Coefficient` for schema rules and `Component` for interval component constraints.
- Compare full-width decimal scales and opaque timezone labels before borrowing Arrow buffers. Interval component findings expose `ValidationIssue.component` and preserve report order and grouping.
- Accelerate Timestamp and Duration range checks and small-divisor Decimal256 validation while preserving exact findings and bounded workspace.
- See the [0.8.0 release notes](docs/releases/0.8.0.md) for examples, compatibility, and publication evidence.

## 0.7.0

Published on December 14, 2026 to PyPI, crates.io, and GitHub. All 25 required tag workflow jobs and the public installation and documentation smoke test passed. [Publication and verified artifacts](docs/releases/0.7.0.md#publication)

- Validate reusable nested models and required-key TypedDicts with exact Python dictionaries and lists, recursive CPU Arrow structs and standard lists, and nested raw JSON arrays.
- Reject unresolved functional TypedDict field references, including inherited fields and list items, before they can resolve to a shadowed module type.
- Add list length rules, per-level nullability, bounded typed field/index paths, active-cycle checks, and copy-on-write nested normalization.
- Preflight nested Arrow schemas and raw child layouts before typed import; reject unsupported list layouts and nested encodings explicitly.
- Preserve scalar validation, exact counts, and report prefixes while reserving schema and traversal workspace from fixed limits.
- Add an opt-in larger string cache for nested JSON normalization and account for it in workspace estimates.

[0.7.0 release notes](docs/releases/0.7.0.md)

## 0.6.0

Published on December 7, 2026 to PyPI, crates.io, and GitHub. All 25 required tag workflow jobs and the public installation and documentation smoke test passed. [Publication and verified artifacts](docs/releases/0.6.0.md#publication)

- Validate flat JSON arrays directly from UTF-8 bytes with strict token checking, bounded parser workspace, and ordered diagnostics.
- Use `validate_json(..., coerce=True)` to check conversions and `coerce_json(...)` to return new canonical rows after the entire document passes.
- Report malformed documents and duplicate decoded keys with a stable error code and byte offset. Apply explicit parser and row limits in every mode.
- Match common JSON field names directly and remember frequently encountered field orders within a fixed workspace.
- Parse common unsigned integer tokens in one pass and borrow short unescaped strings from the input.
- Reuse Python strings for repeated short text in normalized JSON rows.

[Release record and migration notes](docs/releases/0.6.0.md)

## 0.5.1

Published on December 5, 2026 to PyPI and crates.io. All 25 required tag workflow jobs passed on the first attempt. The public installation and documentation smoke test passed. [Release record and verified artifacts](docs/releases/0.5.1.md#distribution-and-compatibility)

- Read short exact Python strings in bulk for regex and format checks, reusing the reserved UTF-8 workspace.
- Accelerate eligible full-string regexes on Python records and Arrow with bounded deterministic matchers. Preserve the existing regex dialect, diagnostic ordering and workspace budget behavior.
- Compare the patch against the published 0.5.0 wheel and Pydantic on username, multibyte and mixed-record fixtures. [Release verification and benchmarks](docs/releases/0.5.1.md)

## 0.5.0

Published on December 4, 2026 (December 5 UTC) to PyPI and crates.io. All 25 required tag workflow jobs passed on the second attempt. The public installation and documentation smoke test also passed. [Release record and verified artifacts](docs/releases/0.5.0.md#distribution-and-compatibility)

- Add flat Arrow UTF-8 and binary at both offset widths and strict Python `str` and `bytes` record fields.
- Add length and literal rules, nonblank checks, bounded regex, exact scalar membership and offline email, URL and UUID syntax checks.
- Add text-rule diagnostics and reservations while preserving ordered counts and strict conversion semantics. Rust callers with exhaustive matches over `PrimitiveType`, `PreparedRule`, or `ErrorCode` must handle the new variants.
- Raise `SchemaError` for unresolved qualified annotations and preserve the original `AttributeError` as the cause.
- Make `str(ValidationReport)` a concise summary that includes the retained error count.
- The Rust `WorkspacePlan` struct adds `pattern_bytes`. Update struct literals and exhaustive destructuring. [Rust workspace plan migration](docs/releases/0.5.0.md#rust-workspace-plans)
- Show Python annotation aliases and Arrow extension markers in physical type mismatch reports. Bound duplicate column names in schema errors.
- Return typed Rust scalar membership errors for nonfinite floats and mismatched scalar kinds.
- Include the visible payload size when scheduling mandatory UTF-8 checks for unconstrained Arrow text.
- Fix links in bundled third-party notices and verify license declarations from artifact metadata headers.

## 0.4.0

Published on December 3, 2026 (December 4 UTC) to PyPI and crates.io. All 24 required tag workflow jobs passed. See the [release record](docs/releases/0.4.0.md#distribution-and-compatibility) for the verified distribution hashes and installed-wheel results.

- Add `Dictionary(index_type)` and `RunEndEncoded(run_end_type)` for strict validation of encoded CPU Arrow columns. Check raw layouts before import and apply scalar rules and nullability to logical values.
- Use a call-wide sample buffer for Arrow caps above 1,024. Preserve exact counts and ordered details across batches while allowing adaptive partitioning.
- Specialize dictionary key scans and Float64 range cache misses. Speed up dense flat report fill and frozen issue construction while preserving exact counts and the bounded ordered prefix.
- Honor declared nullability for flat and encoded fields even when the Arrow field flag differs.
- Verify the 0.3.0 benchmark baseline against its published distribution hashes and reject wheel installs with extra package files.
- Record supported layouts, measured performance, and upgrade notes in the [0.4.0 release record](docs/releases/0.4.0.md).

## 0.3.0

- Add adaptive native workers for CPU Arrow validation with deterministic partition-local samples and a pre-export workspace bound.
- Add runtime-selected UInt64 range kernels and portable fallbacks, with requested/effective worker and selected-backend metadata.
- Add opt-in exact failure summaries for Arrow and Python records, including explicit coercion, independent of the detail cap.
- Verify portable and native backends on installed wheels and record paired release-profile benchmarks against the published 0.2.0 wheel.
- Harden Arrow record-root validation, preserve declared producer failures, and budget name lookup during wide schema mismatches.
- Preserve structured exceptions across process pools, including caller-edited messages, and keep compiled schema caching keyed by model identity.
- Observe main-thread interrupts during native row scans and discard provisional normalized output.
- Require exact `Column` metadata and validate every repeated name before comparing mappings.
- Document the measured workloads, compatibility details, and distribution verification in the [0.3.0 release record](docs/releases/0.3.0.md).

## 0.2.0 — 2026-12-01

- Published [Licanius 0.2.0 on PyPI](https://pypi.org/project/licanius/0.2.0/) from [`v0.2.0`](https://github.com/eddiethedean/licanius/releases/tag/v0.2.0). All 21 required release CI jobs passed, and all nine distribution hashes and the installed macOS ARM64 wheel were independently verified. See the [release record](docs/releases/0.2.0.md).
- Expanded the benchmark guide to nine competitors, including matched varied-value, sparse-invalid workloads and interactive speed and memory comparisons.

- Harden schema compilation, Arrow ownership and producer error handling, budget preflight, exact coercion boundaries, bounded Unicode-key lookup, and synchronized immutable schema caching.

- Add all eleven fixed-width numeric and Boolean types, built-in type aliases, equality, inequality and exact divisibility constraints, nullable declarations and external column names.
- Add compiled schema caching, one-record and iterable dictionary validation, explicit row/batch limits, deterministic row-shape errors, and mode-specific workspace estimates.
- Add opt-in numeric/boolean coercion for existing Python records, report-only validation, and copy-on-write normalized output. Strict validation remains the default; source records are not mutated.
- Windows ARM64 supports Python row validation; Arrow ingestion remains unverified there.
- Add non-publishing PR release-bundle rehearsals and immutable benchmark evidence, with independent coercion and stream-limit ownership checks.

- Use compact native validation sample tuples, a matching-schema fast path, adaptive wide-key identity lookup, and safe alternating/mixed validity word reductions.

- Compile native-width scalar row rules and schema-owned key lookup, optimize dense normalized output, and select Arrow bitmap traversal by validity fragmentation; retain same-ABI prototype benchmark evidence.

- Optimize portable Arrow range scans with typed count reductions, bounded sampling, and offset-aware validity traversal.
- Validate Python dictionaries in one pass using compact code slots, mode specialization, bounded extra-key names and fast numeric token parsing.
- Refresh local release-profile benchmark evidence and charts, including matched before/after and prototype results.

- Refined the Phase 0.2 implementation plan, API/diagnostic contracts, performance work and release gates (ADR-025).

## 0.1.0 — 2026-12-01

- Implemented the 0.1 strict Arrow validator for `UInt8`, `UInt64` and `Float64`, nullable fields, numeric bounds, deterministic bounded reports, schema inspection and managed workspace estimates.
- Added Arrow C Data/Stream ingestion, schema-first rejection, single-batch scanning, ownership tests, a Python semantic oracle, and expanded bitmap/chunk/stream edge coverage.
- Added exact-once release-callback instrumentation for valid C Array/C Stream capsules on success, schema rejection and producer failure; documented each production unsafe boundary.
- Cleaned Rust Clippy warnings and removed Cargo packaging metadata warnings.
- Added a fresh-process PyArrow/Polars benchmark harness and recorded local advisory results; current serial timings do not establish a speed advantage.
- Repeated the 0.1 release-profile comparison on an identified M4 Pro Mac mini, added independent diagnostic-prefix checks and external-process RSS sampling, and confirmed fixed 56,224-byte managed workspace at 100K, 1M and 5M rows. Dedicated-host certification remains pending because desktop background work was not isolated.
- Consolidated CPython 3.12/3.13 macOS tests onto the existing architecture-specific wheel jobs after the duplicate matrix jobs waited without runners. Both macOS wheels now pass on CPython 3.11–3.14.
- Split build, integration-test and benchmark dependencies; Windows ARM64 uses package/API smoke tests because the pinned PyArrow release has no Windows ARM64 wheel.
- Reorganized the roadmap into 15 separately gated feature releases, preserving the early 0.2 coercion and 0.8 FastAPI milestones (ADR-017).
- Expanded reusable nested-model plans and acceptance/benchmark gates across 0.7, 0.8, 0.9 and 0.12; recorded later nested-model extensions (ADR-018).
- Refined 0.1 implementation work packages, API and release evidence baseline (ADR-019).
- Expanded release CI to eight portable CPython 3.11+ ABI3 wheel targets matching Skarmory, with target and manifest verification (ADR-020).
- Chose the MIT License for Licanius-authored code and added locked Rust dependency license/notice files to source and wheel metadata (ADR-022).
- Narrowed the 0.1 Windows ARM64 claim to package/API smoke support; Arrow producer validation remains unsupported there until a producer can be tested (ADR-023).
- Passed main CI on the eight wheel targets and CPython 3.11–3.14; the v0.1.0 tag workflow built and verified the distributions and reported successful PyPI publication. Independent PyPI retrieval/clean installation and dedicated-host performance evidence remain unverified.
