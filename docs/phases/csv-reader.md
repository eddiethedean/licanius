---
tags:
  - Planned work
search:
  boost: 0.25
---

# Phase 0.21 — CSV reader

**Scheduled for [0.21.0](../../ROADMAP.md#0210--native-csv-ingestion).** The [revised schedule](../DECISIONS.md#adr-059--2026-12-24--dedicate-016-to-portable-parity) retains the [V6 performance targets](#approved-performance-targets) approved on December 21, 2026. CSV uses the reader and adapter contracts introduced in 0.13 and qualifies supported portable models against the 0.14 contract artifacts. Arrow and pandas serve as comparison and integration paths. A development implementation is available for local qualification. Release approval is pending. [Enhancement #86](https://github.com/eddiethedean/licanius/issues/86)

[First workflow](#first-workflow) · [Proposed settings](#settings-and-limits) · [Conversion matrix](#types-and-conversion) · [Node operations](#nodejs-acceptance) · [V1–V7](#implementation-milestones) · [V6 files](#million-row-fixtures)

**Goal.** Use one Rust scanner for Python and Node.js. Parse and validate UTF-8 CSV in one native pass from bytes, chunks, or a file path. For validation, work directly on parsed fields. For normalization, build the final typed rows during that pass. Offer a separate file-like stream for callers that want to load only valid records into pandas.

**Release boundary.** Ship validation, atomic normalization and the accepted-record stream together in the Python adapter and the existing npm package. Apply [N1–N4](node-parity.md#required-checks-for-each-phase) to the [Node.js operations](#nodejs-acceptance). The stream preserves source bytes even when conversion determines admission. A late error can follow previously emitted records. The consumer controls DataFrame construction and types. CSV adds no general DataFrame reader, automatic type inference or dependency on [Parquet Variant](../../ROADMAP.md#0230--parquet-reader).

## First workflow

**Candidate API.** Reuse the [four orders](#reuse-checks) with a quoted quantity and a rejected final record without a terminator. Use the same bytes on both bindings. The first error fills the sample.

```python
from typing import Annotated
import licanius as lc


class Order(lc.ValidationModel):
    order_id: int
    quantity: Annotated[int, lc.Ge(1)]
    price_cents: Annotated[int, lc.Ge(0)]


header = b'order_id,quantity,price_cents\r\n'
records = [b'1,"2",100\r\n', b'2,0,-1\r\n', b'3,1,0\r\n', b'4,0,25']
data = header + b"".join(records)
accepted = header + records[0] + records[2]
reader = lc.csv.read(data)
options = lc.ValidationOptions(max_errors=1, summarize=True)
assert reader.validate(Order).error_count == 12
with reader.open_valid_csv(Order, coerce=True, options=options) as stream:
    assert stream.report is None
    assert stream.read() == accepted
    assert stream.rows_skipped == 2
    report = stream.report

assert (report.rows_examined, report.error_count, report.truncated) == (4, 3, True)
assert [(e.row, e.field, e.code) for e in report.errors] == [(1, "quantity", "lower_bound")]
assert reader.normalize(Order, coerce=True)[1] is None

report, rows = lc.csv.read(accepted).normalize(Order, coerce=True)
assert report.valid
assert [tuple(row.values()) for row in rows] == [(1, 2, 100), (3, 1, 0)]
```

Append `b'4,"unfinished'` to `accepted`. Normalization must raise a document error and release both rows. Drain a filtered pass one byte at a time with the malformed suffix in a separate chunk. Bytes already delivered remain usable. Neither final property becomes available.

### Records controls

On macOS ARM64, CPython 3.11.15 and Node 26.7.0, the installed [0.20.0 packages](../releases/0.20.0.md#publication) reproduced the strict count, converted findings, atomic failure and successful typed rows above. Repeat with `csv.DictReader` over UTF-8 text opened with `newline=""` and `strict=True` into `lc.records.read`. On Node use the [parser control](#node-parser-control) with three `lc.int64()` fields and bounds `.ge(1n)` and `.ge(0n)` on quantity and price. Pass decoded strings to `validateRecords` and `normalizeRecords`. Check summaries and prefixes at caps 0, 1, 3 and 100. Both records routes also reproduced the [Entry conversion cases](#types-and-conversion). The installed-package checks in `tests/test_phase_21.py` and `tests/node/csv.mjs` exercise the scanner and streams.

## API

The candidate signatures below describe the Python binding. JavaScript and TypeScript use the [Node.js operations](#nodejs-acceptance) over the same scanner and settings.

| Call | Behavior |
|---|---|
| `lc.csv.read(source, *, header=True, delimiter=",", null_tokens=(), max_rows=None, max_record_bytes=65536, max_fields=4096, chunk_bytes=65536, formats=None)` | Returns a `CsvReader[CsvSettings]`. Accept exact `bytes` or a path (`str` or `os.PathLike[str]`) for repeatable passes, or an iterable of exact `bytes` chunks for one pass. `header=True` reads names from the first record. A sequence of `str` supplies names and treats every record as data. |
| `validate`, `normalize`, `check_support`, `estimate_workspace` | The [common interface](../READERS.md#common-interface). `normalize` returns a fresh list of dicts. No `check_schema`. |
| `reader.open_valid_csv(model, *, coerce=False, options=None)` | Returns a context-managed, forward-only binary stream of the source header and accepted records. Requires `header=True`. |
| `licanius.csv` | New native distribution `licanius.csv`, optional through `licanius[csv]`. Exports `read`, `CsvReader`, `CsvSettings` and `Model`. |

### Settings and limits

These defaults are proposed for both bindings. Snapshot settings before opening a source. CSV settings belong to the reader and leave portable v1 model bytes unchanged.

| Setting | Proposed boundary |
|---|---|
| `header` | `True` by default. Alternatively supply a nonempty sequence of exact strings. Reject a bare string, `False` or invalid Unicode. Bind supplied names before acquiring input. |
| `delimiter` | One ASCII character except CR, LF or double quote. Default comma. |
| `null_tokens` | A sequence of exact Unicode strings in Python or an array of strings in Node, empty by default. Reject a bare string before acquisition on both bindings. Compare only unquoted data cells. |
| `max_record_bytes` | 65,536 raw bytes per logical record, including delimiters, quotes, embedded newlines and any final LF or CRLF. Apply to the source header too. |
| `max_fields` | 4,096 cells per record including empty and ignored cells. Check supplied names against this count as well. A trailing delimiter adds one cell. |
| `chunk_bytes` | 65,536 bytes per owned read or scanner window. Process larger caller chunks in bounded slices. Never copy an entire unbounded chunk into scratch. |
| `max_rows` | No default validation or filter ceiling. Normalization defaults to 1,000,000 data records. An explicit nonnegative limit replaces the fallback. |

Require positive exact integers for the byte sizes and field count. Reject booleans, out-of-domain integers, unknown options and invalid settings before acquisition. Use safe integers on Node. Apply the [shared defaults](../READERS.md#default-budgets-and-output-accounting) of 100 details, summaries off, 64 MiB scratch and 256 MiB normalized output. Check arithmetic before allocating. A larger record limit does not relax scalar token limits.

**V3/V4 null tokens.** Reject `null_tokens="NA"` and `nullTokens: "NA"` with zero opens and zero pulls. For a nullable text field, use `null_tokens=("NA",)` or `nullTokens: ["NA"]`. In `b'x\nN\nA\nNA\n"NA"\n'`, only the third data record becomes null. The other values remain `N`, `A` and `NA` in order.

### File input and normalization

- Open a path in binary mode for each pass after checking support and reserving the known workspace. Read at most `chunk_bytes` per file read. The parser must handle UTF-8 sequences, doubled quotes, CRLF, and quoted multiline fields crossing a read boundary. Close the owned file on completion, early close, and failure. Follow the common one-pass lifecycle for chunk iterables, with caller-owned file handles remaining the caller's responsibility.
- `validate` returns the report without materializing Python rows. `normalize` constructs independently owned dictionaries in model field order using the common output naming rules. Check each row before charging its output allocation. On the first invalid finding, release all provisional rows and continue collecting the report. Return `(report, None)` if invalid, and raise on a document, I/O, or limit failure. Follow the [normalization row and output ceilings](../READERS.md#default-budgets-and-output-accounting).

Apply the [shared byte-stream row limits](../READERS.md#row-limits-on-byte-streams) under V4 and V7 to every operation. Check the source header even at a zero row limit. With `max_rows=1`, `b'id,note\n1,"a\nb"\r\n'` has one data record. Appending even an opening quote starts excess input. Raise the row limit before trying to finish that extra record.

### Valid-row stream for pandas

```python
import pandas as pd

orders = lc.csv.read("orders.csv")
with orders.open_valid_csv(Order, coerce=True) as source:
    frame = pd.read_csv(source, engine="c", na_filter=False)
    skipped = source.rows_skipped
    report = source.report
```

For V5/V7, start with pandas 2.3.3 on CPython 3.11 and 3.14. Compare full reads and concatenated chunks against the same parser reading independently selected bytes. Use `skip_blank_lines=False` on blank-record fixtures. The [V6 DataFrame comparison](#million-row-fixtures) pins the dtype separately.

- Use the same parser, field checks, strict default, opt-in conversion, and diagnostics as `validate`. Emit the original header once, then emit accepted logical records byte for byte in source order. Skip a record after any row or field finding. Coercion affects admission. pandas controls dtype and missing-value interpretation. Match the parser's delimiter and quoting options in the consumer when using a custom delimiter. pandas is an optional consumer for integration testing.
- Implement bounded `read(size)` and `readinto(buffer)` for binary consumers. Accept full and `chunksize=` reads through the supported pandas C engine with matching CSV options. Read size may split records or UTF-8 sequences in the outgoing bytes. A positive read returns an empty result only after exhaustion. A zero-length read leaves the scan unchanged. An unbounded `read()` may materialize the remaining filtered bytes in caller output.
- After clean EOF and delivery of all pending bytes, expose `report` for the entire source with operation `validate`, and `rows_skipped` as the number of rejected source records. One rejected record may contribute several findings. Report row indices continue to refer to the original CSV. Before EOF or after early close, both properties are `None`. A completed report remains available after close.
- Check the header before emitting bytes. An unusable schema header raises `SchemaMismatchError` with its metadata report. Malformed CSV, encoding errors, input limits, and I/O failures raise during the scan. On a late document or row limit error, drain the accepted prefix before surfacing the error, including records completed in the same input window. `max_rows` counts examined records, including rejected records. Early close releases the pass without reading the remainder. For automatically opened Python sources, the context manager receives the scan exception on failure and `GeneratorExit` on early close. Only clean exhaustion exits normally.

## Shared streaming validation

CSV is the first consumer of the internal Rust logic that the [NDJSON](ndjson-reader.md), [Parquet](parquet-reader.md) and [SQLAlchemy](sql-reader.md) readers will reuse. Keep this boundary inside Licanius under [ADR-061](../DECISIONS.md#adr-061--2026-12-29--share-streaming-validation-across-readers). The CSV release requires no database or SQLAlchemy dependency.

1. **Prepare once per pass.** Use [filtered read preflight](../READERS.md#filtered-read-preflight) with `operation="filter"` for support and workspace inspection. On open, reject all dataset rules and reserve known scratch before opening a path or pulling a chunk. The adapter supplies source metadata and field access. CSV owns quoting, null tokens, record boundaries and original bytes. NDJSON supplies one framed JSON value and its original line bytes. Parquet supplies decoded Arrow columns and a bounded batch mask. SQL supplies result keys and driver values. Each adapter keeps its native representation.
2. **Decide once per row.** For eligible models, run the same validation rules for report-only and filtered reads. Record every finding against the original logical row index. Decide acceptance from the complete row before emitting it, independently of the diagnostic cap. Count each rejected row once.
3. **Accumulate across chunks.** Keep one checked row counter, skipped count, exact issue total, ordered bounded sample and optional summary for the pass. Reuse the engine's diagnostic and summary machinery. Retain no input-sized mask or collection of batch reports. The adapter owns bounded pending output and pauses input when the consumer stops reading.
4. **Finish once.** Publish the standard validation report and skipped count only on clean exhaustion after pending output drains. Abort on failure or early close, release reservations and discard unfinished totals. A late error cannot recall records already delivered.

### Reuse checks

Under V2, drive the same state with CSV and a test source that supplies typed rows in batches without invoking the CSV parser. Under V7, check accepted positions against the same independent expectations. Use a required integer `order_id` for ordering and required integers with `quantity >= 1` and `price_cents >= 0`. Enable explicit conversion for CSV and use strict integers for the test source.

| Source index | order_id | quantity | price_cents | Expected findings |
|---|---|---|---|---|
| 0 | 1 | 2 | 100 | None |
| 1 | 2 | 0 | -1 | Two `lower_bound` findings in field order |
| 2 | 3 | 1 | 0 | None |
| 3 | 4 | 0 | 25 | One `lower_bound` on quantity |

Expect accepted positions 0 and 2, four examined rows, two skipped rows and three issues. With summaries enabled, expect one finding for `price_cents` and two for `quantity`. Repeat with one-row, uneven and single batches, varied byte splits and detail caps of 0, 1 and 3. Compare status, stage, counts, truncation, ordered details and requested summaries against each source's standalone validation. Measure source-specific workspace separately. Exercise these same cases on the Python and Node CSV streams.

## Parsing rules

Follow the [proposed record and field boundaries](../DECISIONS.md#adr-066--2026-12-31--csv-field-and-record-boundaries). Read strict UTF-8 with LF or CRLF record endings. A final record may omit its terminator. Outside quotes reject a bare CR. Inside quotes preserve CR, LF and delimiters. Only a quote at field start opens a quoted field. A quote inside an unquoted field raises `CsvDocumentError` at that quote’s byte offset. Decode doubled quotes and require a delimiter, terminator or EOF after the closing quote. Keep whitespace. Reject a leading UTF-8 BOM. Check syntax and encoding even in ignored cells.

**V1 quote fixture.** At every byte split of `b'x\na"b\n'`, require `CsvDocumentError` at byte 3 whether the scanner retains or ignores `x`. For the filter, keep a required text field `y` alongside the ignored `x`. At every split of `b'x,y\na"b,ok\n'`, require the same error at byte 5. The filter must never emit the malformed record or publish totals. Hand-author these expectations because Python’s `csv.reader(strict=True)` accepts the embedded quote.

An empty line is one empty field. A final terminator adds no further record. Compare unquoted cells exactly with `null_tokens` **before** any scalar trimming. Quoting always protects text from null matching. For a nullable text field with tokens `("", "NA")`, the records below distinguish four cases.

| Original record | Normalized value |
|---|---|
| `b'\n'` or `b'NA\n'` | Null |
| `b'""\n'` | Empty string |
| `b'"NA"\n'` | String `NA` |
| `b' NA \n'` | Both spaces retained |

With no tokens every present cell begins as text. A matched null on a required field gives `null_not_allowed`. A missing cell has no token.

### Error precedence

1. Check capability and known workspace before acquisition. Bind a required header even at zero rows. Apply the [row limit probe](../READERS.md#row-limits-on-byte-streams) before starting each data record.
2. Within a permitted record, stop at the first decisive failure in byte order. Check the record byte ceiling before consuming each byte. At a delimiter outside quotes check the new field count. Raise `LimitExceededError` with the failing setting. A delimiter crossing both ceilings fails the byte check first.
3. Invalid UTF-8, BOM, malformed quotes, a lone CR or EOF inside quotes raises `CsvDocumentError` (Python `LicaniusError` and `ValueError`). Use the absolute zero-based byte offset of the offending sequence, or the input length for an unclosed quote at EOF. Report a pending bare CR at its own offset. Propagate a failed read while waiting for more bytes as `ProducerError`. Never read beyond a decisive error to look for another one.
4. Bind or validate only a complete record. Stop on header findings. Continue after data findings. Fatal failures discard the report and provisional output. Match error categories and offsets on Node. Omit input values from diagnostics.

**V1/V4 limit cases.** Use `b'1,"x\ny"\r\n'` and a text model matching the supplied names. Repeat the scanner cases at every byte split, including between CR and LF.

| Supplied header | `max_fields` | `max_record_bytes` | Expected outcome |
|---|---:|---:|---|
| `("a", "b")` | 2 | 9 | Exact fit. Replacing `x` with `é` requires ten bytes. Also split inside `é`. |
| `("a", "b")` | 2 | 8 | `max_record_bytes` at the final LF, byte 8. |
| `("a", "b")` | 1 | 9 | Reject the two supplied names before acquisition. Assert zero opens and zero pulls. |
| `("a",)` | 1 | 9 | `max_fields` at the comma, byte 1. |
| `("a",)` | 1 | 1 | Both limits cross at the comma. Expect `max_record_bytes` at byte 1. |

With a source header, `b'a,b\n1,"x"z\n'` gives a document error at byte 9, even if the first cell would fail its model rule. With `max_rows=0` expect a row limit at the first data byte.

## Header and arity

- Decode names as text, including quoted names. Never apply null tokens, trimming or case folding. Empty input with `header=True` raises a document error at offset zero. With valid supplied names, empty input is a completed data scan of zero rows. A valid header alone also succeeds and the filter returns exactly that header.
- In source order emit one unbound schema `duplicate_field` per repeated occurrence of an identical decoded name, including ignored columns. Then apply [columns name precedence](columns-reader.md#api) to distinct names. Check active fields in model order, then forbidden extras in Unicode order. For example, with required `id` and `qty`, the header `id,"id",z` under the default extra policy gives unbound duplicate, missing `qty`, then unbound extra. Compare full names before bounding diagnostic text.
- Any name finding gives an invalid metadata report with zero rows. Normalization returns no output. Filtering raises `SchemaMismatchError` with that report before emitting bytes. Never inspect a malformed data suffix after a bad header.
- Bind by name regardless of order. Count logical data records from zero. A short record gives `missing_field` for each absent bound cell, even if nullable. Check present cells independently. A long record adds one unbound row `extra_field` for the entire unnamed suffix. Keep [predicate order](../CONTRACT.md#typed-row-predicates-010), then model field order, then the extra finding. Ignored named cells never appear in normalized rows. Accepted records retain every original cell.

## Types and conversion

Use the same host domain for validation, filtering and normalization. For supported scalar targets strict mode accepts present text only for strings. Every other non-null text cell gives `type_mismatch` until the caller enables conversion. Reuse the [scalar token limits](../guide/COERCION.md#text-grammar) and [rich text grammar](0.9.md#3-exact-rich-text-grammar). Check the declared constraints on the resulting value.

| Proposed CSV target | Non-null value with conversion enabled | Owned Python and Node results |
|---|---|---|
| Utf8 | Decoded cell, unchanged | `str` and string |
| Int and UInt at 8, 16, 32 or 64 bits | Exact signedness and width, including values beyond 2⁵³ | `int` and Number through 32 bits or BigInt at 64 bits |
| Bool, Float32, Float64 | Released Boolean spellings, finite floats, exact Float32 narrowing and signed zero | `bool` or `float` and boolean or Number |
| Date32 | ISO dates in years 0001–9999 | `date` and frozen BigInt day value |
| Timestamp at s, ms, us or ns, naive or UTC | Exact unit and signed ticks, within host range and a whole number of microseconds | `datetime` and frozen BigInt ticks with unit and zone |
| Base Decimal with precision 1–76 and scale 0 through precision | Exact scaled coefficient without rounding | `Decimal` and frozen BigInt coefficient with scale |

Replay [Entry](0.16.md#exact-temporal-and-decimal-output) as CSV. Require day −1, −1,000 ns and coefficient 9007199254740993 at scale 2. Appending its replacement row gives `invalid_token`, `precision_loss`, `precision_loss` and no typed output. The Arrow route that preserves −1 ns has a different output domain.

**Model support.** Include aliases, projection, scalar constraints and [typed predicates](../CONTRACT.md#typed-row-predicates-010). Permit nested objects and lists only through explicit [embedded JSON](../READERS.md#normalized-embedded-values) bindings using the existing records rules. Decode after CSV unquoting and null checks. A malformed payload gives field `invalid_json` and rejects that record. A malformed CSV quote aborts the pass. Reject summaries with embedded decoders before acquisition.

**Unsupported plans.** Reject binary, other temporal types or zones, out-of-matrix scales, foreign physical layouts, unbound containers and dataset rules before reading. Apply [common support outcomes](../READERS.md#operation-support) and [filter preflight](../READERS.md#filtered-read-preflight) even on empty sources. Never infer types from a header or first row.

## Resources

Reserve the bounded input window, quote-decoding space, field offsets, and diagnostic scratch before the first read or pull. Include the read chunk and record-boundary lookahead in the file window. Account for one row of conversion staging during normalization and a bounded forwarding buffer during filtering. For each route, report managed scratch separately from source bytes, normalized output or consumer-held bytes, pandas memory, and process RSS. The filter's managed reservation must stay fixed as file size grows with the schema, options and chunk limits held fixed.

### Local qualification

Run `python benchmarks/check_phase_21.py /tmp/csv-check` with the installed wheels. Copy `benchmarks/check_phase_21.cjs` alongside the installed npm package and run `node check_phase_21.cjs /tmp/csv-check`. These checks share an exported contract, assert the two frozen accepted-byte hashes and compare managed reservations across 100K, 1M and 5M rows. The scale files start with an invalid row to suppress normalized output. The checks measure neither RSS nor relative speed. V6 still requires the separate matched comparisons below.

## Prototype evidence

The isolated research prototype and reproduction commands are in `benchmarks/csv_validation/README.md`. It established the streaming, normalization, and filtering workflows on macOS ARM64. Its CSV dialect and some header, blank-record, and arity behavior differ from this proposal. Match the release contract in qualification.

- **Streaming validation.** The million-row file runs matched the `DictReader` plus Licanius validation reports and measured 6.86–7.23× speedups. Managed workspace stayed fixed through a separate five-million-row check. Raw evidence is in `benchmarks/csv_validation/macos-arm64-cpython311-file.json`.
- **Streaming normalization.** The million-row runs matched the reports and normalized rows, including key order and exact scalar types. Both paths discarded provisional output on a final-row error. Measured speedups were 6.80–7.88×. Raw evidence is in `benchmarks/csv_validation/macos-arm64-cpython311-normalize.json`.
- **pandas filtering.** On the million-row fixtures, exact DataFrames matched the whole-file pandas paths using both Licanius Arrow and records. Streaming reduced peak process RSS by 27–30% against Arrow. Runtime tied Arrow with sparse rejections and was 1.98× faster with half the rows rejected. Raw evidence is in `benchmarks/csv_validation/macos-arm64-cpython311-pandas-filter.json`.

## Node.js acceptance

The development package exposes these methods on root builders and compiled plans, including loaded contracts. Use the existing npm package without Python, pandas or Arrow JS. Keep [record output typing](../NODE_API.md#normalize-a-batch) for declared and alias names. Use camelCase for CSV settings and the existing `memoryBudgetBytes`, `maxErrors` and `maxOutputBytes` options.

| Proposed operation | Fixed, unshared `Uint8Array` or `Buffer` | Path object `{ path: string }` or `AsyncIterable<Uint8Array>` |
|---|---|---|
| `plan.validateCsv(source, options?)` | `ValidationReport` | `Promise<ValidationReport>` |
| `plan.normalizeCsv(source, options?)` | `Normalized<T[]>` | `Promise<Normalized<T[]>>` |
| `plan.openValidCsv(source, options?)` | Binary Node `Readable` | Binary Node `Readable` |

Use `checkSupport('csv', options)` and `estimateWorkspace('csv', options)` with `operation` set to `validate`, `normalize` or `filter`. Omit it for execution. Reject bare strings, object-mode values other than byte chunks and shared or resizable backing stores. Respect the exact view range. Keep input stable until the operation settles or the stream closes. Consume one chunk before requesting the next. Record any retained backing allocation and copy volume.

**Stream lifecycle.** Reject unsupported filters and insufficient known budgets synchronously before acquisition. Surface source and header failures through the readable’s error channel before emitting offending bytes. Expose read-only `report: ValidationReport | null` and `rowsSkipped: bigint | null` together on clean `end`. Both stay null on failure, abort or early destruction, including destruction after input EOF with output still queued.

Accept an `AbortSignal` for asynchronous operations and streams. Reject a pre-aborted request before opening or pulling. Pause reads on backpressure. On abort stop scheduling pulls, discard any outstanding result and close the owned file or request iterator `return()` once on early exit. A pending producer call can delay cleanup. Check exactly-once release even when consumer destruction races a pending pull.

Run the [first workflow](#first-workflow) as an ES module with the proposed stream API. Repeat with an async source split at each byte boundary.

```js
import assert from 'node:assert/strict'
import { lc } from 'licanius'

const plan = lc.object({
  order_id: lc.int64(),
  quantity: lc.int64().ge(1n),
  price_cents: lc.int64().ge(0n),
}).compile()
const header = 'order_id,quantity,price_cents\r\n'
const data = Buffer.from(header + '1,"2",100\r\n2,0,-1\r\n3,1,0\r\n4,0,25')
const options = { coerce: true, maxErrors: 1, summarize: true }
const stream = plan.openValidCsv(data, options)
assert.equal(stream.report, null)
const parts = []
for await (const chunk of stream) parts.push(chunk)
const accepted = Buffer.concat(parts)
assert.deepEqual(accepted, Buffer.from(header + '1,"2",100\r\n3,1,0\r\n'))
assert.equal(stream.rowsSkipped, 2n)
assert.equal(stream.report.rowsExamined, 4n)
assert.equal(stream.report.errorCount, 3n)
assert.equal(stream.report.errors[0].row, 1n)
assert.equal(plan.normalizeCsv(data, options).output, null)
assert.deepEqual(plan.normalizeCsv(accepted, options).output.map(row => row.order_id), [1n, 3n])
```

### Installed npm gates

| Gate | Additional installed npm evidence |
|---|---|
| V1 | Run the independent fixtures with a fixed UTF-8 byte view, a file path and a one-pass byte stream. Check nonzero view offsets, every split of short documents, invalid UTF-8, quoting and the exact record and field limits. |
| V2 | Verify support checks before opening a path or consuming a chunk. Compare header binding, aliases, arity, logical row indices, counts, summaries and capped order against Python and the oracle. Preserve exact BigInt counts and positions. |
| V3 | Test strict text and explicit conversion separately. Compare owned normalized rows, names, exact scalar values and nulls. Check output limits, a bad last row and a late read failure. Never expose partial normalized rows. |
| V4 | Check workspace estimates and reservations, bounded reads, backpressure, cancellation, early return and cleanup on every exit. Account for queued bytes and retained output separately. Verify stable scratch at 100K, 1M and 5M rows with fixed settings. |
| V5 | Install the exact npm tarball across the supported matrix. Run ESM, CommonJS and TypeScript examples, including rejection tests and operation without the Arrow peer. Record hashes, API docs and upgrade evidence alongside the Python packages. |
| V6 | Start before opening the shared million-row file. Time validation through the final report and normalization through the completed result. For accepted bytes stop only once the consumer has drained to EOF and the final report and skipped-record count are available. Report latency to the first accepted data record separately, excluding the header and marking it unavailable when none passes. Compare against a pinned Node CSV parser plus the matching Licanius records operation where equivalent. Record parser versions, output work, raw samples, managed bytes and sampled RSS. Review the [proposed Node targets](#proposed-node-targets) before implementation. The approved Python and pandas thresholds remain specific to those workflows. |
| V7 | Expose accepted bytes through a Node readable stream. Check original bytes and timing with slow consumers, a long rejected tail, all rows rejected and header-only files. Verify a late malformed row or early cancellation produces neither a completed timing sample nor a final report. Only a complete scan exposes the final report and skipped-record count. Count a rejected row once even when it has multiple errors. Keep pandas conformance on Python. |

If the [Node stream integration](node-integrations.md#streams-and-async-iterables) ships first, reuse its backpressure, cancellation and cleanup tests for V4 and V7. CSV still requires its own byte-preservation and late-error checks. These gates apply even if the general stream proposal is deferred.

## Implementation milestones

Review the [API](#api), [target matrix](#types-and-conversion), [Node lifecycle](#nodejs-acceptance), pandas versions and [V6 controls](#million-row-fixtures) before implementation. The milestones below describe one release. V1–V7, [N1–N4](node-parity.md#required-checks-for-each-phase) and [U1–U9](../../ROADMAP.md#universal-gates-u1u9-every-phase) remain pending.

### 1. Parser and input sources

Build the independent oracle first. On the shared subset use `csv.reader` with `newline=""`, double quoting and `strict=True`. Hand-author byte spans, quote provenance, blank records, bare CR, invalid quotes and error offsets. Python’s decoded rows lose the distinction between quoted and unquoted null tokens. Implement one native scanner for exact bytes, file paths, and one-pass byte chunks.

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

**V5 acceptance.** Apply [14E](0.14.md#installed-acceptance-matrix) to `licanius.csv`. Exercise `import licanius.csv as csv_reader` with `csv_reader.read()` in a standalone install and `lc.csv.read()` through the facade. Verify missing-adapter behavior, schema and contract interoperability, and public examples on the [seven Python wheel targets](../RELEASING.md#python-wheel-targets). Reconcile the [package inventory](../RELEASING.md#python-adapter-additions) against 0.20.0 and test upgrades, including facade removal with the standalone reader still installed. Verify a source rebuild and an installation without pandas or PyArrow. Run pandas conformance on the declared consumer matrix. Record exact artifact hashes and confirm the strict documentation build and rendered links. Apply U7 and U8.

### 7. End-to-end measurement and release review

Measure installed candidates on matched files. Keep validation, normalization, and pandas filtering as distinct workflows. Compare file open to report and file open to normalized rows against `csv.DictReader` plus the corresponding Licanius records operation. Compare PyArrow and Polars CSV plus `lc.arrow.read` where semantics match. For filtering, compare file open to the same final DataFrame against whole-file pandas plus Licanius Arrow and records filtering. Record parser settings, dtype and missing-value options, versions, and exact outcomes.

**V6 acceptance.** Apply the approved Python targets and the reviewed Node targets separately using the [measurement protocol](../PERFORMANCE.md#measurement-protocol). Include valid, sparse and dense findings for validation and a late failure for normalization. Verify each workload against the oracle before reporting a ratio. Measure process RSS in fresh runs with baseline, sampled peak, and kernel high-water where available. Retain raw timings, spread, reservations, fixture and artifact hashes, and any gaps or regressions. Submit the exact candidate and evidence for maintainer review under U9.

### Million-row fixtures

Use the six-field `Order` and UTF-8 CRLF writers in [workloads.py](https://github.com/eddiethedean/licanius/blob/e18e02a2c91a0260f9ffec507d3b9d58f6a362a2/benchmarks/csv_validation/workloads.py) and [benchmark_pandas_filter.py](https://github.com/eddiethedean/licanius/blob/e18e02a2c91a0260f9ffec507d3b9d58f6a362a2/benchmarks/csv_validation/benchmark_pandas_filter.py). Retain only the model and fixture definitions from this research code. The first five rows use `write_fixture(path, case, 1_000_000)`. The last two use `write_fixtures(path, reference, 1_000_000, stride)`. Generate files outside the timer. These SHA-256 values identify the bytes regenerated with Python 3.11 for planning.

| Input | Expected outcome with conversion | Input SHA-256 |
|---|---|---|
| `plain-valid` | 1M valid | `d2350d646a59ff3cf82707e3c7db5a28fb2cf530bdfb22d7fbc970b6cae29855` |
| `quoted-sparse` | 991 quantity failures, first at row 1,008 | `895c0c3a75199c2041d87bbb9817149b5bf58596be375c924da4fe91ace5e42c` |
| `dense-invalid` | 3M findings on 1M rows | `ec4ac324ea20eafc41eff5887d81fe4f5105103593c0c0f5265483cff61f1ddd` |
| `quoted-valid` | 1M valid, including multiline text | `031aa9f44ce7debe23279b6d5190df5a5fcca5d752322612e9837e03c20b121d` |
| `late-invalid` | One quantity failure at row 999,999, no output | `38c2f17acf554636fbf79487f5fe5e2c4ee007b2a007ba29b71c1f6510c93370` |
| Filter stride 1,009 | 991 skipped, 999,009 accepted | `f0c14b55cc8c8f2712cbfdd2ebb714379018117ab0fb4971cc439e3d20ab16a0` |
| Filter stride 2 | 500,000 skipped, 500,000 accepted | `5ea6d12e3abc60033348500aa74dbddd48831f771dd34509c536bc30694d2c20` |

Check one `invalid_token` per skipped filter row. Hash the accepted bytes including the header. Expect `3bf3713c442a0f793fa5821372cc1c3d422512acce90d6606426b4c26b755c95` at stride 1,009 and `4d4a6e1fb0b10da87a367bfc3d642ccaa241367cafd660828ada0a89729c5d8b` at stride 2. The filter writer varies paid and comment values, so its sparse file differs from `quoted-sparse`.

Prepare plans before timing. Enable conversion and summaries, retain 100 details and use a 64 KiB file window. Set a 1 GiB logical output budget for million-row normalization. For the DataFrame comparison pin pandas 2.3.3, PyArrow 23.0.1, `engine="c"`, `dtype=pd.ArrowDtype(pa.string())` and `na_filter=False`. Derive the whole-file mask in 8,192-row batches with sufficient local detail capacity and assert no truncation. Compare the final frame against the accepted reference with the same options.

### Approved performance targets

These approved thresholds apply to Python. Use the same one-million-row UTF-8 fixtures and prepared models on the designated reference host. Gate V6 requires measurements from the installed release candidate against the frozen contract and fixtures.

| Workflow | Primary acceptance target |
|---|---|
| File validation | At least 2× faster than `csv.DictReader` plus records validation on valid and sparse-invalid files with matched counts and capped findings. |
| File normalization | At least 2× faster than `csv.DictReader` plus records normalization on plain and quoted valid files with equal typed rows and reports. Report the late-failure cost as a separate control. |
| Filter into pandas | Against the whole-file Arrow path, reduce median peak process RSS by at least 15% on both sparse and 50%-rejected files. Median runtime is at most 1.10× the baseline for sparse rejections and at most 0.80× at 50% rejection. Record the records baseline on the same files. |

Apply the universal regression policy to shared paths. A missed target requires investigation and an explicitly approved tradeoff before the performance gate can close.

### Proposed Node targets

Review these thresholds before implementation. No Node CSV timings or approvals are recorded. Compare with the [parser control](#node-parser-control) on each file. Require a median paired baseline time divided by candidate time of **at least 1.00** separately for validation on plain valid and quoted sparse, normalization on plain and quoted valid, and drained accepted bytes at both filter strides. Keep dense validation, late normalization failure, slow readers and cancellation as separate controls.

Start before opening the file. Include parsing, validation, report assembly and all requested output work. For filters use the same bounded sink, drain through the rejected tail and wait for final counts. Verify exact outputs outside timing. Use alternating order, at least three fresh processes and five timed calls per process. Record the first correct untuned build before optimization. Recheck affected shared routes against installed 0.20.0 under the [regression policy](../PERFORMANCE.md#measurement-protocol).

### Node parser control

Pin `csv-parse@6.1.0` for the benchmark only. Stream the UTF-8 files with `cast: false`, bind the header once and send strings to the corresponding checked records operation with conversion enabled. Include grouping and global report assembly in the measurement. For validation and normalization use batches of up to 4,096 rows. Rebase positions, merge summaries and retain the first 100 details globally. Accumulate the entire typed result on success. Verify exact values and types, including BigInt IDs.

For filtering use `info: true` and groups of up to 100 rows on the two stride files. Each row can fail once. Assert no batch truncation, reject each failing position once and forward the header and accepted byte ranges from the original chunks. Bound the retained chunks and release them as groups drain. Omit ratios for any control that cannot match the output or report.

**CRLF probe.** On Node 26.7.0, `raw: true` returned `'1,"2",100\r'` for the first data row in the [four orders](#first-workflow). The LF was missing. Instead slice from the previous cumulative `info.bytes` to the current one, starting at zero and including the header as a record. With `columns` disabled, this preserved every byte for all 64 two-chunk splits of the orders and all 35 splits of `'id,x\r\n1,"a, ""b""\r\n東京"\r\n2,ok\r\n'` encoded as UTF-8. Repeat before timing and verify both full accepted-file hashes.

**Planning check.** On the same Node installation, checked records in groups of 100 identified exactly the expected 991 and 500,000 rejected positions. Hashing accepted ranges by parser offsets matched both reference hashes. This check held a full input copy for slicing. The bounded streaming comparison and its memory and timing measurements remain pending.
