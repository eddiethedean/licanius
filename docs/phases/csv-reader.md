---
tags:
  - Planned work
search:
  boost: 0.25
---

# Phase 0.21 — CSV reader

**Scheduled for [0.21.0](../../ROADMAP.md#0210--native-csv-ingestion).** The [revised schedule](../DECISIONS.md#adr-059--2026-12-24--dedicate-016-to-portable-parity) retains the [V6 performance targets](#approved-performance-targets) approved on December 21, 2026. CSV uses the reader and adapter contracts introduced in 0.13 and qualifies supported portable models against the 0.14 contract artifacts. Arrow and pandas serve as comparison and integration paths. Implementation and release approval are pending. [Enhancement #86](https://github.com/eddiethedean/licanius/issues/86)

**Goal.** Use one Rust scanner for Python and Node.js. Parse and validate UTF-8 CSV in one native pass from bytes, chunks, or a file path. For validation, work directly on parsed fields. For normalization, build the final typed rows during that pass. Offer a separate file-like stream for callers that want to load only valid records into pandas.

**Release boundary.** Ship validation, atomic normalization and the accepted-record stream together in the Python adapter and the existing npm package. Apply [N1–N4](node-parity.md#required-checks-for-each-phase) to the [Node.js operations](#nodejs-acceptance). The stream preserves source bytes even when conversion determines admission. A late error can follow previously emitted records. The consumer controls DataFrame construction and types. CSV adds no general DataFrame reader, automatic type inference or dependency on [Parquet Variant](../../ROADMAP.md#0220--parquet-reader).

**0.13 baseline.** Python callers can pass a `csv.DictReader` to `lc.records.read(...)` and set `coerce=True` on validation or normalization. For pandas, callers can load the whole CSV and derive a row mask from complete Licanius findings in bounded batches. The [research ledger](../RESEARCH.md) records earlier native CSV experiments.

```python
import licanius as lc

class OrderNote(lc.ValidationModel):
    order_id: int
    note: str | None

data = b'order_id,note\r\n1,"two, three"\r\n2,\r\nx,ok\r\n'
report, rows = lc.csv.read(data, null_tokens=("",)).normalize(OrderNote, coerce=True)
assert [(e.row, e.field, e.code) for e in report.errors] == [(2, "order_id", "invalid_token")]
assert rows is None
```

## API

The following signatures follow the [shared reader API](../READERS.md#shared-reader-api-for-021-through-024). JavaScript and TypeScript use the [Node.js operations](#nodejs-acceptance) over the same scanner and settings.

| Call | Behavior |
|---|---|
| `lc.csv.read(source, *, header=True, delimiter=",", null_tokens=(), max_rows=None, max_record_bytes=DEFAULT, max_fields=DEFAULT, chunk_bytes=DEFAULT, formats=None)` | Returns an `lc.csv.Reader[lc.csv.Settings]`. Accept exact `bytes` or a path (`str` or `os.PathLike[str]`) for repeatable passes, or an iterable of exact `bytes` chunks for one pass. `header=True` reads names from the first record. A sequence of `str` supplies names and treats every record as data. |
| `validate`, `normalize`, `check_support`, `estimate_workspace` | Use the shared signatures. Successful normalization returns a fresh list of dictionaries alongside the report. No `check_schema`. |
| `reader.open_valid(model, *, coerce=False, options=None)` | Returns a context-managed, forward-only binary stream of the source header and accepted records. Requires `header=True`. |
| `licanius.csv` | New native distribution `licanius.csv`, optional through `licanius[csv]`. Exports `read`, `Reader`, `Settings` and `Model`. |

### File input and normalization

- Open a path in binary mode for each pass after checking support and reserving the known workspace. Read at most `chunk_bytes` per file read. The parser must handle UTF-8 sequences, doubled quotes, CRLF, and quoted multiline fields crossing a read boundary. Close the owned file on completion, early close, and failure. Follow the common one-pass lifecycle for chunk iterables, with caller-owned file handles remaining the caller's responsibility.
- `validate` returns the report without materializing Python rows. `normalize` constructs independently owned dictionaries in model field order using the common output naming rules. Check each row before charging its output allocation. On the first invalid finding, release all provisional rows and continue collecting the report. Return `(report, None)` if invalid, and raise on a document, I/O, or limit failure. Follow the [normalization row and output ceilings](../READERS.md#default-budgets-and-output-accounting).

### Valid-row stream for pandas

Use the [four orders](#reuse-checks) with a header. The CSV fields arrive as text, so this example explicitly checks conversion to integers.

```python
from typing import Annotated

import licanius as lc
import pandas as pd


class Order(lc.ValidationModel):
    order_id: int
    quantity: Annotated[int, lc.Ge(1)]
    price_cents: Annotated[int, lc.Ge(0)]


reader = lc.csv.read("orders.csv")
options = lc.ValidationOptions(max_errors=1, summarize=True)
with reader.open_valid(Order, coerce=True, options=options) as result:
    assert result.report is None
    frame = pd.read_csv(result)
    report = result.report
    assert result.rows_skipped == 2

assert frame["order_id"].tolist() == [1, 3]
assert (report.status, report.rows_examined, report.error_count) == ("invalid", 4, 3)
assert report.truncated and report.errors[0].row == 1
```

- Use the same parser, field checks, strict default, opt-in conversion, and diagnostics as `validate`. Emit the original header once, then emit accepted logical records byte for byte in source order. Skip a record after any row or field finding. Coercion affects admission. pandas controls dtype and missing-value interpretation. Match the parser's delimiter and quoting options in the consumer when using a custom delimiter. pandas is an optional consumer for integration testing.
- Implement bounded `read(size)` and `readinto(buffer)` for binary consumers. Accept full and `chunksize=` reads through the supported pandas C engine with matching CSV options. Read size may split records or UTF-8 sequences in the outgoing bytes. A positive read returns an empty result only after exhaustion. A zero-length read leaves the scan unchanged. An unbounded `read()` may materialize the remaining filtered bytes in caller output.
- After the scan reaches EOF, expose `report` for the entire source with operation `validate`, and `rows_skipped` as the number of rejected source records. One rejected record may contribute several findings. Report row indices continue to refer to the original CSV. Before EOF or after early close, both properties are `None`. A completed report remains available after close.
- Check the header before emitting bytes. An unusable schema header raises `SchemaMismatchError` with its metadata report. Malformed CSV, encoding errors, input limits, and I/O failures raise during the scan. On a late failure, the consumer may already have received earlier accepted bytes. `max_rows` counts examined records, including rejected records. Early close releases the pass without reading the remainder.

## Shared streaming validation

CSV is the first consumer of the internal Rust logic that the [Parquet](parquet-reader.md) and [SQLAlchemy](sql-reader.md) readers will reuse. Keep this boundary inside Licanius under [ADR-061](../DECISIONS.md#adr-061--2026-12-29--share-streaming-validation-across-readers). The CSV release requires no database or SQLAlchemy dependency.

1. **Prepare once per pass.** Use [filtered read preflight](../READERS.md#filtered-read-preflight) with `operation="filter"` for support and workspace inspection. On open, reject all dataset rules and reserve known scratch before opening a path or pulling a chunk. The adapter supplies source metadata and field access. CSV owns quoting, null tokens, record boundaries and original bytes. Parquet supplies decoded Arrow columns and a bounded batch mask. SQL supplies result keys and driver values. Each adapter keeps its native representation.
2. **Decide once per row.** For eligible models, run the same validation rules for report-only and filtered reads. Record every finding against the original logical row index. Decide acceptance from the complete row before emitting it, independently of the diagnostic cap. Count each rejected row once.
3. **Accumulate across chunks.** Keep one checked row counter, skipped count, exact issue total, ordered bounded sample and optional summary for the pass. Reuse the engine's diagnostic and summary machinery. Retain no input-sized mask or collection of batch reports. The adapter owns bounded pending output and pauses input when the consumer stops reading.
4. **Finish once.** Publish the standard validation report and skipped count only on clean exhaustion after pending output drains. Abort on failure or early close, release reservations and discard unfinished totals. A late error cannot recall records already delivered.

### Reuse checks

Under V2, drive the same state with CSV and a test source that supplies typed rows in batches without invoking the CSV parser. Under V7, check accepted positions against the same independent expectations. Use the [Order model](#valid-row-stream-for-pandas) in all four phase examples. Order by `order_id` for SQL and Spark diagnostics. Enable explicit conversion for CSV and use strict integers for the test source.

| Source index | order_id | quantity | price_cents | Expected findings |
|---|---|---|---|---|
| 0 | 1 | 2 | 100 | None |
| 1 | 2 | 0 | -1 | Two `lower_bound` findings in field order |
| 2 | 3 | 1 | 0 | None |
| 3 | 4 | 0 | 25 | One `lower_bound` on quantity |

Expect accepted positions 0 and 2 (IDs 1 and 3), four examined rows, two skipped rows and three issues. At cap one retain only `(1, "quantity", "lower_bound")`. At cap zero retain no issues. Both reports are truncated. With summaries enabled, expect one finding for `price_cents` and two for `quantity`. Repeat with one-row, uneven and single batches, varied byte splits and detail caps of 0, 1 and 3. Compare status, stage, counts, truncation, ordered details and requested summaries against each source's standalone validation. Measure source-specific workspace separately. Exercise these same cases on the Python and Node CSV streams.

## Parsing rules

- RFC 4180 records. Fields separated by `delimiter`, one byte other than CR, LF or `"`. Records end with CRLF or LF. A final terminator is optional.
- Quoted fields use `"` and doubled `""` for a literal quote. Quoted fields may contain delimiters, CR and LF. A quote inside an unquoted field, an unterminated quote and content after a closing quote raise `CsvDocumentError`, a new subclass of `LicaniusError` and `ValueError`, with no report. Like a malformed JSON document, a quoting error makes every later record boundary unreliable.
- Strict UTF-8. Reject a byte order mark and invalid UTF-8 with `CsvDocumentError`. Encoding conversion is the caller's job.
- An empty line is a record with one empty field, as RFC 4180 defines. No blank-line skipping.
- A field is text. It is null only if it exactly matches an entry in `null_tokens`, compared on the raw unquoted text. A quoted `""` is never null. The default has no null tokens.
- `row` is the zero-based data record index, excluding the header. It is not a line number, because quoted fields can span lines.

## Header and arity

- The header must be unique after the exact byte comparison. A duplicate gives `duplicate_field` at schema scope with the unbound owner. Other name findings follow the [columns reader](columns-reader.md#api) table at schema scope. Any schema finding ends the operation before the first data record.
- A short record gives `missing_field` for each required field without a cell. A long record gives one row-scope `extra_field`.
- Over `max_fields` cells or `max_record_bytes` bytes raises `LimitExceededError`.

## Types and conversion

Strict validation accepts only text-compatible targets: `str` and string constraints. Any other declared type gives `type_mismatch` without `coerce=True`. With `coerce=True`, apply the [0.9 conversion grammar](https://github.com/eddiethedean/licanius/blob/v0.12.2/docs/phases/0.9.md) shared with Arrow text, including exact integer, float and Boolean tokens. Use `invalid_token`, `out_of_range` and `precision_loss` exactly as Arrow text does. Temporal and decimal text follow enhancement [#92](https://github.com/eddiethedean/licanius/issues/92). Embedded JSON through `formats` applies to string cells.

## Adapter-specific types

Use `lc.csv.QuotedString()` and `lc.csv.UnquotedString()` when the spelling of a field matters. Both specialize `lc.String`. Keep `str` for either form. The [shared type rules](../READERS.md#adapter-specific-field-types) apply.

```python
import licanius as lc

class Shipment(lc.csv.Model):
    code = lc.csv.QuotedString().where(lc.MinLength(1))
    zone = lc.csv.UnquotedString()
```

For `code,zone`, accept `"A",B`. Reject `A,"B"` with two field findings and one skipped row. A portable pair of strings accepts both rows. Preserve each field's quote flag across chunk boundaries. A decoded string alone cannot establish how it was written.

**V1–V3 and V7.** Handle document errors, missing cells and explicit nulls first. Nullable nulls bypass the spelling check. For a present non-null cell, a wrong quote flag gives `type_mismatch` before string constraints, even with `coerce=True`. Check decoded text for length and normalize to plain strings. Filtering preserves every accepted byte. Test both bindings with escaped quotes, multiline fields, quoted empty text versus an unquoted null token, and every split of the pair above. At cap zero still reject the second row and count both findings. Use hand-authored quote flags as the oracle.

## Resources

Reserve the bounded input window, quote-decoding space, field offsets, and diagnostic scratch before the first read or pull. Include the read chunk and record-boundary lookahead in the file window. Account for one row of conversion staging during normalization and a bounded forwarding buffer during filtering. For each route, report managed scratch separately from source bytes, normalized output or consumer-held bytes, pandas memory, and process RSS. The filter's managed reservation must stay fixed as file size grows with the schema, options and chunk limits held fixed.

## Prototype evidence

The isolated research prototype and reproduction commands are in `benchmarks/csv_validation/README.md`. It established the streaming, normalization, and filtering workflows on macOS ARM64. Its CSV dialect and some header, blank-record, and arity behavior differ from this proposal. Match the release contract in qualification.

- **Streaming validation.** The million-row file runs matched the `DictReader` plus Licanius validation reports and measured 6.86–7.23× speedups. Managed workspace stayed fixed through a separate five-million-row check. Raw evidence is in `benchmarks/csv_validation/macos-arm64-cpython311-file.json`.
- **Streaming normalization.** The million-row runs matched the reports and normalized rows, including key order and exact scalar types. Both paths discarded provisional output on a final-row error. Measured speedups were 6.80–7.88×. Raw evidence is in `benchmarks/csv_validation/macos-arm64-cpython311-normalize.json`.
- **pandas filtering.** On the million-row fixtures, exact DataFrames matched the whole-file pandas paths using both Licanius Arrow and records. Streaming reduced peak process RSS by 27–30% against Arrow. Runtime tied Arrow with sparse rejections and was 1.98× faster with half the rows rejected. Raw evidence is in `benchmarks/csv_validation/macos-arm64-cpython311-pandas-filter.json`.

## Node.js acceptance

Extend the existing npm package without requiring Python, pandas or Arrow JS. Freeze the JavaScript methods, TypeScript result types, synchronous byte input and asynchronous file and stream lifecycle before implementation. Share the dialect, header, null, conversion, limit and diagnostic semantics above across the installed bindings. Test both Node-authored and loaded plans.

| Gate | Additional installed npm evidence |
|---|---|
| V1 | Run the independent fixtures with a fixed UTF-8 byte view, a file path and a one-pass byte stream. Check nonzero view offsets, every split of short documents, invalid UTF-8, quoting and the exact record and field limits. |
| V2 | Verify support checks before opening a path or consuming a chunk. Compare header binding, aliases, arity, logical row indices, counts, summaries and capped order against Python and the oracle. Preserve exact BigInt counts and positions. |
| V3 | Test strict text and explicit conversion separately. Compare owned normalized rows, names, exact scalar values and nulls. Check output limits, a bad last row and a late read failure. Never expose partial normalized rows. |
| V4 | Check workspace estimates and reservations, bounded reads, backpressure, cancellation, early return and cleanup on every exit. Account for queued bytes and retained output separately. Verify stable scratch at 100K, 1M and 5M rows with fixed settings. |
| V5 | Install the exact npm tarball across the supported matrix. Run ESM, CommonJS and TypeScript examples, including rejection tests and operation without the Arrow peer. Record hashes, API docs and upgrade evidence alongside the Python packages. |
| V6 | Start before opening the shared million-row file. Time validation through the final report and normalization through the completed result. For accepted bytes stop only once the consumer has drained to EOF and the final report and skipped-record count are available. Report latency to the first accepted data record separately, excluding the header and marking it unavailable when none passes. Compare against a pinned Node CSV parser plus the matching Licanius records operation where equivalent. Record parser versions, output work, raw samples, managed bytes and sampled RSS. Set Node targets before implementation. The approved Python and pandas thresholds remain specific to those workflows. |
| V7 | Expose accepted bytes through a Node readable stream. Check original bytes and timing with slow consumers, a long rejected tail, all rows rejected and header-only files. Verify a late malformed row or early cancellation produces neither a completed timing sample nor a final report. Only a complete scan exposes the final report and skipped-record count. Count a rejected row once even when it has multiple errors. Keep pandas conformance on Python. |

If the [Node stream integration](node-integrations.md#streams-and-async-iterables) ships first, reuse its backpressure, cancellation and cleanup tests for V4 and V7. CSV still requires its own byte-preservation and late-error checks. These gates apply even if the general stream proposal is deferred.

## Implementation milestones

Before implementation, settle the public signatures, supported formats and model rules, size defaults, and pandas version range. Record the exact temporal and decimal target types and parameters covered by V3 and the rejection behavior for combinations outside that matrix. Freeze the reference fixtures for the [approved performance targets](#approved-performance-targets). Each milestone hands off reviewable code and evidence for one phase release. All CSV gates and [U1–U9](../../ROADMAP.md#universal-gates-u1u9-every-phase) require release evidence.

### 1. Parser and input sources

Build the independent oracle first. Use Python's `csv` parser with documented settings on shared cases and hand-authored expected records and document errors for CSV-specific semantics. Implement one native scanner for exact bytes, file paths, and one-pass byte chunks.

**V1 acceptance.** All three sources agree with the oracle on records and document errors. Cover quoted delimiters and multiline fields, doubled quotes, LF and CRLF, misplaced CR, final terminators, empty lines, BOM, and invalid UTF-8. Exercise every byte split of small fixtures, including splits inside UTF-8 or quotes. Check `max_fields` and `max_record_bytes` at exact fit and one past the limit. Retain the fixtures and fixed seeds with the results.

### 2. Header binding and validation reports

Bind columns to the model once per pass and validate directly against the parsed fields. Run the [reuse checks](#reuse-checks) through both field accessors. Verify strict checking, aliases, supplied headers, and capability checks on equivalent class and supported portable declarations.

**V2 acceptance.** Match the oracle on stage, row count, exact finding count, ordered details, and requested summaries. Cover duplicate, missing, forbidden or extra header names and short and long records at the first, middle and last positions. Assert original zero-based row numbers across chunk splits, caps of 0, 1, 100 and greater than the total, and bounded diagnostics for hostile names. A bad schema header ends validation at metadata. Unsupported plans fail before source acquisition.

### 3. Explicit conversion and atomic normalization

Reuse the Arrow text scalar grammar and build final owned Python rows directly from checked values. Apply explicit null tokens, field naming, and the common output ceilings. Carry the approved embedded-format cases through the same operation contract.

**V3 acceptance.** Run the supported Arrow text conversion matrix through CSV and match the independent scalar oracle on accepted values and diagnostic codes. Include width overflow, float precision, signed zero, quoted empty text, and explicit nulls. Compare the full reports and normalized rows, including exact Python types and key order. Exercise row and output-byte limits at exact fit and one beyond. Verify owned output after close, source immutability, and atomic discard after a late finding or failure.

### 4. Valid-row stream and pandas interoperability

Add the forward-only binary wrapper over the same scanner. Keep header and accepted record bytes in source order. Verify the [shared acceptance decisions](#reuse-checks) even after the sample fills. Expose the complete source report and skipped-row count once the stream reaches EOF.

**V7 acceptance.** Match an independent accepted-record oracle for all-valid, all-rejected, sparse and dense inputs, including multiple findings on one rejected row. Check byte equality, short reads, `readinto`, zero-length reads, EOF, and early close. Exercise a malformed header and a late document error. Full and chunked reads through the declared pandas C-engine versions match the reference DataFrames exactly in values, dtypes, index and row and column order.

### 5. Workspace and lifecycle qualification

Exercise the normal validation, normalization and filter entry points with instrumented sources. Record the file window, conversion staging and filter buffer within managed workspace, and account for retained rows and bytes independently.

**V4 acceptance.** Apply the [shared preflight checks](../READERS.md#filtered-read-preflight). Verify that a supplied header sequence permits validation but fails filtered preflight, and that the filter estimate includes forwarding space. Show exact-fit and one-byte-short workspace reservations before reading, and fixed managed scratch at 100K, 1M and 5M rows at fixed settings. Use an explicit row ceiling and an early rejected record to check normalization scratch at scale after output has been discarded. Verify exactly-once release on EOF, error and early close, path reopening, and one-pass iterator exhaustion. Confirm an incomplete or failed filter pass leaves its final report unavailable. Record producer buffers, retained output, and process RSS separately.

### 6. Installed adapter and documentation

Build the optional `licanius.csv` adapter under `licanius[csv]` using the checked reader-provider protocol. Prepare the support matrix, input and output examples, release notes, and candidate artifact manifest.

**V5 acceptance.** Apply [14E](0.14.md#installed-acceptance-matrix) to `licanius.csv`. Exercise `import licanius.csv as csv_reader` with `csv_reader.read()` in a standalone install and `lc.csv.read()` through the facade. Verify missing-adapter behavior, schema and contract interoperability, and public examples on the [eight Python wheel targets](../RELEASING.md#python-wheel-targets). Verify a source rebuild and an installation without pandas or PyArrow. Run pandas conformance on the declared consumer matrix. Record exact artifact hashes and confirm the strict documentation build and rendered links. Apply U7 and U8.

### 7. End-to-end measurement and release review

Measure installed candidates on matched files. Keep validation, normalization, and pandas filtering as distinct workflows. Compare file open to report and file open to normalized rows against `csv.DictReader` plus the corresponding Licanius records operation. Compare PyArrow and Polars CSV plus `lc.arrow.read` where semantics match. For filtering, compare file open to the same final DataFrame against whole-file pandas plus Licanius Arrow and records filtering. Record parser settings, dtype and missing-value options, versions, and exact outcomes.

**V6 acceptance.** Satisfy the approved targets below using the [measurement protocol](../PERFORMANCE.md#measurement-protocol). Include valid, sparse and dense findings for validation and a late failure for normalization. Verify each workload against the oracle before reporting a ratio. Measure process RSS in fresh runs with baseline, sampled peak, and kernel high-water where available. Retain raw timings, spread, reservations, fixture and artifact hashes, and any gaps or regressions. Submit the exact candidate and evidence for maintainer review under U9.

### Approved performance targets

These approved thresholds apply to Python. Use the same one-million-row UTF-8 fixtures and prepared models on the designated reference host. Gate V6 requires measurements from the installed release candidate against the frozen contract and fixtures.

| Workflow | Primary acceptance target |
|---|---|
| File validation | At least 2× faster than `csv.DictReader` plus records validation on valid and sparse-invalid files with matched counts and capped findings. |
| File normalization | At least 2× faster than `csv.DictReader` plus records normalization on plain and quoted valid files with equal typed rows and reports. Report the late-failure cost as a separate control. |
| Filter into pandas | Against the whole-file Arrow path, reduce median peak process RSS by at least 15% on both sparse and 50%-rejected files. Median runtime is at most 1.10× the baseline for sparse rejections and at most 0.80× at 50% rejection. Record the records baseline on the same files. |

Apply the universal regression policy to shared paths. A missed target requires investigation and an explicitly approved tradeoff before the performance gate can close.
