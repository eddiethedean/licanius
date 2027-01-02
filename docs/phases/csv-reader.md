---
tags:
  - CSV
search:
  boost: 0.25
---

# Phase 0.21 — CSV reader

**Native CSV in [0.21.0](../releases/0.21.0.md).** See the [Python guide](../guide/CSV_RECORDS.md) and [Node API](../NODE_API.md#csv) for usage. This page records the scanner contract and qualification criteria. Check the [release record](../releases/0.21.0.md#qualification) for measured evidence and open gates. [Enhancement #86](https://github.com/eddiethedean/licanius/issues/86)

[First workflow](#first-workflow) · [Settings](#settings-and-limits) · [Conversion matrix](#types-and-conversion) · [Node operations](#nodejs-acceptance) · [CSV options and streams](#csv-options-and-streams) · [V1–V7](#implementation-milestones) · [V6 files](#million-row-fixtures) · [Local results](#local-benchmark-results)

Python and Node use the same Rust scanner for UTF-8 bytes, chunks and files. Validation returns a report. Normalization builds typed rows in one pass and releases them on failure. Filtering preserves original accepted bytes even when conversion determines admission. A late error can follow previously emitted records. The consumer controls DataFrame construction and types. CSV adds no general DataFrame reader or automatic type inference.

**Extended 0.21 interface.** The [CSV options and streams](#csv-options-and-streams) section extends the baseline signatures and defaults below. It covers dialect settings, bounded reads from open binary sources and a stream of accepted typed rows. See the [current signatures](../API.md#csv-reader) and [additional qualification cases](#additional-acceptance-cases).

**Import and routing in 0.21.** [Importing and routing CSV](#importing-and-routing-csv) covers rejected rows, source locations, import settings, preview, dialect suggestions and batches. See the [usage guide](../guide/CSV_RECORDS.md#route-accepted-and-rejected-orders). The [full rerun](#local-benchmark-results) includes separate [import and routing measurements](#import-and-routing-measurements).

## First workflow

Reuse the [four orders](#reuse-checks) with a quoted quantity and a rejected final record without a terminator. Use the same bytes on both bindings. The first error fills the sample.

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

The baseline signatures below describe the Python binding. See [CSV options and streams](#csv-options-and-streams) for the extended settings and typed iterator. JavaScript and TypeScript use the [Node.js operations](#nodejs-acceptance) over the same scanner and settings.

| Call | Behavior |
|---|---|
| `lc.csv.read(source, *, header=True, delimiter=",", null_tokens=(), max_rows=None, max_record_bytes=65536, max_fields=4096, chunk_bytes=65536, formats=None)` | Returns a `CsvReader[CsvSettings]`. Accept exact `bytes` or a path (`str` or `os.PathLike[str]`) for repeatable passes, or an iterable of exact `bytes` chunks for one pass. `header=True` reads names from the first record. A sequence of `str` supplies names and treats every record as data. |
| `validate`, `normalize`, `check_support`, `estimate_workspace` | The [common interface](../READERS.md#common-interface). `normalize` returns a fresh list of dicts. No `check_schema`. |
| `reader.open_valid_csv(model, *, coerce=False, options=None)` | Returns a context-managed, forward-only binary stream of the source header and accepted records. Requires `header=True`. |
| `licanius.csv` | Native distribution `licanius.csv`, optional through `licanius[csv]`. Exports `read`, `CsvReader`, `CsvSettings` and `Model`. |

### Settings and limits

Both bindings use the settings below. Snapshot settings before opening a source. CSV settings belong to the reader and leave portable v1 model bytes unchanged.

| Setting | Boundary |
|---|---|
| `header` | `True` by default. Alternatively supply a nonempty sequence of exact strings. Reject a bare string, `False` or invalid Unicode. Bind supplied names before acquiring input. |
| `delimiter` | One ASCII character distinct from CR, LF and the active quote, escape and comment characters. Default comma. |
| `null_tokens` | A sequence of exact Unicode strings in Python or an array of strings in Node, empty by default. Reject a bare string before acquisition on both bindings. Compare only unquoted data cells. |
| `max_record_bytes` | 65,536 raw bytes per logical record, including delimiters, quotes, embedded newlines and any final LF or CRLF. Apply to the source header too. |
| `max_fields` | 4,096 cells per record including empty and ignored cells. Check supplied names against this count as well. A trailing delimiter adds one cell. |
| `chunk_bytes` | 65,536 bytes per owned read or scanner window. Process larger caller chunks in bounded slices. Never copy an entire unbounded chunk into scratch. |
| `max_rows` | Validation and filtering default to no row ceiling in Python and `Number.MAX_SAFE_INTEGER` in Node. Normalization defaults to 1,000,000 data records. An explicit nonnegative limit replaces the fallback. |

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

Follow the [record and field boundaries](../DECISIONS.md#adr-066--2026-12-31--csv-field-and-record-boundaries). The default dialect requires strict UTF-8 with LF or CRLF record endings. A final record may omit its terminator. Outside quotes reject a bare CR. Inside quotes preserve CR, LF and delimiters. Only a quote at field start opens a quoted field. A quote inside an unquoted field raises `CsvDocumentError` at that quote’s byte offset. Decode doubled quotes and require a delimiter, terminator or EOF after the closing quote. Keep whitespace. Reject a leading UTF-8 BOM. Check syntax and encoding even in ignored cells.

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

If closing the producer also fails, keep the CSV document error and its original byte offset as the primary failure, including errors detected at EOF. Python chains the cleanup failure. A close failure alone remains a producer failure. Release the source once and leave final totals unavailable.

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

- Decode names as text, including quoted names. Preserve whitespace by default. Apply explicit `header_trim` and then `header_map` before model binding. Never apply data null tokens or case folding. Empty input with `header=True` raises a document error at offset zero. With valid supplied names, empty input is a completed data scan of zero rows. A valid header alone also succeeds and the filter returns exactly that header.
- In source order emit one unbound schema `duplicate_field` per repeated occurrence of an identical decoded name, including ignored columns. Then apply [columns name precedence](columns-reader.md#api) to distinct names. Check active fields in model order, then forbidden extras in Unicode order. For example, with required `id` and `qty`, the header `id,"id",z` under the default extra policy gives unbound duplicate, missing `qty`, then unbound extra. Compare full names before bounding diagnostic text.
- Any name finding gives an invalid metadata report with zero rows. Normalization returns no output. Filtering raises `SchemaMismatchError` with that report before emitting bytes. Never inspect a malformed data suffix after a bad header.
- Bind by name regardless of order. Count logical data records from zero. A short record gives `missing_field` for each absent bound cell, even if nullable. Check present cells independently. A long record adds one unbound row `extra_field` for the entire unnamed suffix. Keep [predicate order](../CONTRACT.md#typed-row-predicates-010), then model field order, then the extra finding. Ignored named cells never appear in normalized rows. Accepted records retain every original cell.

## Types and conversion

Use the same host domain for validation, both streams and normalization. For supported scalar targets strict mode accepts present text only for strings. Every other non-null text cell gives `type_mismatch` until the caller enables conversion. Reuse the [scalar token limits](../guide/COERCION.md#text-grammar) and [rich text grammar](0.9.md#3-exact-rich-text-grammar). Check the declared constraints on the resulting value.

| CSV target | Non-null value with conversion enabled | Owned Python and Node results |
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

The isolated research prototype and reproduction commands are in `benchmarks/csv_validation/README.md`. It established the streaming, normalization, and filtering workflows on macOS ARM64. Its CSV dialect and some header, blank-record, and arity behavior differ from the native reader. Match the release contract in qualification.

- **Streaming validation.** The million-row file runs matched the `DictReader` plus Licanius validation reports and measured 6.86–7.23× speedups. Managed workspace stayed fixed through a separate five-million-row check. Raw evidence is in `benchmarks/csv_validation/macos-arm64-cpython311-file.json`.
- **Streaming normalization.** The million-row runs matched the reports and normalized rows, including key order and exact scalar types. Both paths discarded provisional output on a final-row error. Measured speedups were 6.80–7.88×. Raw evidence is in `benchmarks/csv_validation/macos-arm64-cpython311-normalize.json`.
- **pandas filtering.** On the million-row fixtures, exact DataFrames matched the whole-file pandas paths using both Licanius Arrow and records. Streaming reduced peak process RSS by 27–30% against Arrow. Runtime tied Arrow with sparse rejections and was 1.98× faster with half the rows rejected. Raw evidence is in `benchmarks/csv_validation/macos-arm64-cpython311-pandas-filter.json`.

## Node.js acceptance

The npm package exposes these methods on root builders and compiled plans, including loaded contracts. Use the existing npm package without Python, pandas or Arrow JS. Keep [record output typing](../NODE_API.md#normalize-a-batch) for declared and alias names. Use camelCase for CSV settings and the existing `memoryBudgetBytes`, `maxErrors` and `maxOutputBytes` options.

| Operation | Fixed, unshared `Uint8Array` or `Buffer` | Path object `{ path: string }` or `AsyncIterable<Uint8Array>` |
|---|---|---|
| `plan.validateCsv(source, options?)` | `ValidationReport` | `Promise<ValidationReport>` |
| `plan.normalizeCsv(source, options?)` | `Normalized<T[]>` | `Promise<Normalized<T[]>>` |
| `plan.openValidCsv(source, options?)` | Binary Node `Readable` | Binary Node `Readable` |
| `plan.openValidCsvRows(source, options?)` | Async iterator | Async iterator |

Use `checkSupport('csv', options)` and `estimateWorkspace('csv', options)` with `operation` set to `validate`, `normalize`, `filter` or `filter_rows`. Omit it for execution. Reject bare strings, object-mode values other than byte chunks and shared or resizable backing stores. Respect the exact view range. Keep input stable until the operation settles or the stream closes. Consume one chunk before requesting the next. Record any retained backing allocation and copy volume.

**Stream lifecycle.** Reject unsupported filters and insufficient known budgets synchronously before acquisition. Surface source and header failures through the readable’s error channel before emitting offending bytes. Expose read-only `report: ValidationReport | null` and `rowsSkipped: bigint | null` together on clean `end`. Both stay null on failure, abort or early destruction, including destruction after input EOF with output still queued.

Accept an `AbortSignal` for asynchronous operations and streams. Reject a pre-aborted request before opening or pulling. Pause reads on backpressure. On abort stop scheduling pulls, discard any outstanding result and close the owned file or request iterator `return()` once on early exit. A pending producer call can delay cleanup. Check exactly-once release even when consumer destruction races a pending pull.

Run the [first workflow](#first-workflow) as an ES module with the stream API. Repeat with an async source split at each byte boundary.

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

The [general Node stream proposal](node-integrations.md#streams-and-async-iterables) remains separate. Keep CSV byte preservation, backpressure, cancellation and late errors in V4 and V7.

## CSV options and streams

The four operations use the same scanner. Typed row delivery uses the [shared streaming state](#shared-streaming-validation). The new settings preserve the original defaults and portable model bytes.

### Dialects and record boundaries

Pass these settings to Python `CsvSettings`, `lc.csv.read` or `lc.csv.read_file`, or use the corresponding Node CSV options. Snapshot settings before acquisition. Apply them to source headers, data and ignored columns on every route. Supplied names are already decoded.

| Python | Node.js | Default | Opt-in behavior |
|---|---|---|---|
| `quotechar` | `quoteChar` | `"` | Choose a different ASCII quote. With `None` / `null`, quotes are ordinary data and doubled-quote processing is inactive. |
| `escapechar` | `escapeChar` | Disabled | Escape the next character inside or outside quotes, including a delimiter, quote or escape character. |
| `doublequote` | `doubleQuote` | True | When false, a quote closes the quoted field. Use an explicit escape to include a literal quote. |
| `skipinitialspace` | `skipInitialSpace` | False | Ignore ASCII spaces at field start, including the first field, before recognizing a quote. Preserve tabs, trailing spaces and spaces inside quotes. |
| `allow_bare_cr` | `allowBareCR` | False | Accept CR outside quotes as a terminator alongside LF and CRLF. Always consume CRLF as one terminator. |
| `allow_utf8_bom` | `allowUtf8Bom` | False | Recognize one optional UTF-8 signature at byte zero. Exclude it from the first decoded name or value. |
| `skip_blank_lines` | `skipBlankLines` | False | Omit data records consisting solely of a terminator. The first source record still supplies the required header. |
| `max_field_bytes` | `maxFieldBytes` | No separate ceiling | Limit raw bytes per field within the existing record ceiling, including quotes, escapes and skipped spaces, excluding separators and record terminators. |

Require distinct single ASCII characters for the delimiter and active quote and escape. Exclude CR and LF. Allow a double-quote delimiter only when it has no other role. Reject a space delimiter, quote or escape with initial-space skipping. Reject invalid combinations and nonpositive field ceilings before opening or pulling. Keep exact Boolean and integer checks.

An escape consumes one complete UTF-8 character. Treat an escaped CRLF pair as one literal newline sequence and preserve both bytes. A dangling escape at EOF fails at the escape byte. An unescaped active quote in unquoted text still fails. After a closing quote accept only a delimiter, terminator or EOF, except for a doubled quote when enabled. Compare unquoted null tokens after dialect decoding and before scalar conversion. A quoted token stays text. Keep the [original bytes and quote state](../DECISIONS.md#adr-066--2026-12-31--csv-field-and-record-boundaries) through the row decision.

Count a permitted BOM toward the first record limit and retain absolute byte offsets. Exclude it from the field limit. Forward it once with a valid source header. A signature alone has the same header requirement as empty input. With supplied names, resolve the optional signature before probing for the first data row. Under the [row limit](../READERS.md#row-limits-on-byte-streams), retain any non-LF lookahead after a bare CR as the first byte of the next record. Check record size before field size when both limits fail on the same byte.

Blank data records still consume a source index, `max_rows` capacity and one examined row. With skipping enabled, omit them before model checks and output. Track them separately on both streams as `blank_rows_skipped` / `blankRowsSkipped`, leaving `rows_skipped` / `rowsSkipped` for validation rejections. Apply the same finalization rules to both counts. Quoted empty text, whitespace, a delimiter and newlines inside quotes never qualify as blank. A terminator beyond the row ceiling still proves excess input.

### Open binary sources

Python already accepts iterable binary handles as byte chunks. Use `lc.csv.read_file(handle, **settings)` for a caller-owned binary source with `read(size)`, including non-iterable uploads and decompression streams. Use the current position for one pass. Never seek, rewind or close the handle. Request at most `chunk_bytes` per call and one byte for a limit probe. Accept short exact-byte results, with `b""` indicating EOF. Reject text, non-byte and oversized results explicitly. Map read failures to `ProducerError`.

On Node, exercise the existing `AsyncIterable<Uint8Array>` route with binary Node readables. Preserve backpressure, abort and iterator cleanup under the [Node lifecycle](#nodejs-acceptance). A producer controls chunk size and may close on iterator return. Account for retained producer chunks separately from scanner windows. On both hosts, inspection, unsupported plans and known budget failures must make zero reads.

### Stream accepted typed rows

Use this operation when an application needs each accepted order as typed values and can act on it before EOF. It avoids collecting the whole result or parsing filtered CSV a second time.

| Call | Delivery |
|---|---|
| Python `reader.open_valid_rows(model, *, coerce=False, names="python", options=None, max_row_output_bytes=DEFAULT_MAX_OUTPUT_BYTES)` | Context-managed iterator of owned dictionaries. |
| Node `plan.openValidCsvRows(source, options?)` | Closable async iterator of owned, typed records for all CSV source kinds. Support `maxRowOutputBytes`, normalization naming options and `AbortSignal`. |

Use `operation="filter_rows"` for support and workspace inspection on both bindings. Apply [filtered preflight](../READERS.md#filtered-read-preflight) plus the output eligibility checks for normalization. Bind supplied names before acquisition and source names before first delivery. Raise a schema mismatch with its metadata report on invalid names. Keep `operation="filter"` and the original-byte stream restricted to a source header.

Validate each complete record once. Yield accepted rows in source order with the same types, aliases, projection, embedded values and explicit conversion as successful normalization. Skip rejected records even at detail cap zero. Pause between requests and retain no history of delivered rows. Reserve scanner and conversion scratch separately from owned output. Apply the [output charges](../READERS.md#default-budgets-and-output-accounting) per accepted dictionary, without an outer list. Check before allocation and reset the charge after delivery. Use the validation row ceiling, including any explicit `max_rows`.

Publish the full validation report and counts only when iteration ends cleanly, including any rejected tail. On close, iterator return, abort or late failure release the pass once and leave totals unavailable. Previously yielded rows remain usable. Keep `normalize` atomic for callers that need all rows to pass before using any output.

### Additional acceptance cases

Run these cases alongside the [baseline milestones](#implementation-milestones) on the same candidate. Use the independent Python CSV oracle only for shared behavior. Hand-author raw spans, source positions, null distinctions and expected errors for the remaining cases.

| Gate | Additional evidence required on Python and Node.js |
|---|---|
| V1 | At every byte split test alternate and disabled quotes, doubled and escaped quotes, escaped delimiters, multibyte text, CR, CRLF and a split BOM. Test dangling escapes, conflicting settings, invalid UTF-8 and exact-fit and one-byte-over limits in headers and ignored fields. Replay the default corpus unchanged. |
| V2 | With blank skipping and integer conversion, `b'x\n1\n\n0\n'` under `x >= 1` examines three rows, skips one blank and rejects row 2. Require one finding, one rejection and accepted value 1. Repeat with supplied names and no header bytes. Verify the ceiling at two rows fails before parsing the zero. |
| V3 | Under single quotes and initial-space skipping, `b"x,y\nNA, 'NA'\n"` with token `NA` gives null and literal text. Match each yielded row against independently expected types and order, including aliases, embedded JSON and exact integers. Test per-row output limits, ownership after close and atomic discard on the same invalid input. |
| V4 | Instrument short reads, failed probes, buffered lookahead, zero pulls on preflight failure, producer cleanup, early close and abort during a pending pull. Check exact reservations and one-byte shortfalls. Drain typed rows without retaining them at 100K, 1M and 5M rows and verify fixed managed scratch. |
| V5 | Exercise settings, file-like inputs and typed iteration on installed standalone and facade wheels and the npm tarball. Check TypeScript row inference and negative cases. Update both API references and guides with tested examples and consumer dialect limitations. |
| V6 | Recheck the [approved targets](#approved-performance-targets) on unchanged workloads. Separately measure an alternate dialect and typed iteration on matched million-row files, recording first accepted row, complete drain, counts, output digest, managed bytes and sampled RSS. Include a slow consumer. Compare only equivalent work. |
| V7 | Replay the [four orders](#reuse-checks) with both header modes for typed rows. Require IDs 1 and 3, four examined, two rejected and three findings at caps 0 and 1. Verify byte output separately with a BOM, alternate quotes, embedded newlines and mixed endings. Check all-rejected input, late errors, cancellation and final totals for both streams. |

## Importing and routing CSV

A pipeline can inspect a vendor export, choose explicit settings, send good orders to a database and save the original rejected records for review, even when an upload can only be read once. Follow [ADR-067](../DECISIONS.md#adr-067--2026-12-31--csv-import-and-rejected-records). The settings are opt-in on Python and Node. They preserve existing defaults, portable model bytes and strict parser behavior.

### 1. Route accepted and rejected records in one pass

Reuse the [four orders](#first-workflow) and the existing row decision. In Python use context-managed streams on the reader. In Node expose the corresponding methods on builders and compiled or loaded plans, with async iteration for rows and a binary readable for bytes.

| Python | Node.js | Output |
|---|---|---|
| `reader.open_invalid_rows(model, …)` | `plan.openInvalidCsvRows(source, options)` | One rejection per failed data record with its location, exact finding count, bounded details and truncation flag. |
| `reader.open_invalid_csv(model, …)` | `plan.openInvalidCsv(source, options)` | Original source header followed by original rejected records, preserving quoting, escapes and final terminators. Header only if all pass. |
| `reader.open_csv_events(model, …)` | `plan.openCsvEvents(source, options)` | One ordered iterator. Each event has `kind` equal to `accepted` with an owned typed row, or `rejected` with the rejection above. |

Use events to route both outcomes without reopening, retaining a backlog or coordinating two readers. Each standalone stream consumes its own pass. Both byte filters require a source header. Row and event streams accept supplied names. Events require typed output support, while rejection-only streams need validation support. Keep the final validation report identical to a full check with the same settings. Expose separate accepted and rejected counts on the new streams. Count each rejection once even at a zero report cap.

**Locations and privacy.** Give rejections and events a zero-based logical data index and a half-open byte range `[start, end)` including any terminator. Use Python integers and Node BigInt. Offer `include_source_position` / `includeSourcePosition` on accepted row iterators as a wrapper around the row, leaving model keys untouched. Exclude a leading BOM from the first data span. Count offsets from byte zero, including skipped input. Return an owned copy of the original record only with `include_raw` / `includeRaw` on rejection or event iterators. Never include raw values in standard diagnostics, exceptions or progress. Use a separate `max_row_errors` / `maxRowErrors` cap per rejection, default 1. Zero suppresses local details. Neither cap changes the other or the decision.

**Acceptance example.** With conversion enabled, event kinds follow accepted, rejected, accepted, rejected. Deliver IDs 1 and 3. The two rejections are at indices 1 and 3, byte ranges `[42, 50)` and `[57, 63)`, with two and one findings respectively. Expect exactly `header + b'2,0,-1\r\n4,0,25'` from the rejection byte stream. The global report counts three findings on four records. A malformed quoted suffix aborts the pass without final totals. Never classify syntax, encoding, header, producer, budget or cancellation failures as rejected data.

### 2. Read vendor exports with explicit settings

Apply the following reader settings in the shared scanner across validation, normalization and all model-based streams. Validate option types and conflicts and snapshot mappings before opening or pulling input. Defaults skip nothing, preserve text and retain the existing token rules.

| Python | Node.js | Behavior |
|---|---|---|
| `comment` | `comment` | One distinct ASCII marker at the very start of a record. Ignore through its physical terminator. A marker inside a quoted multiline field or after a delimiter is data. No inline comments. |
| `skip_rows` | `skipRows` | Skip exactly N non-comment logical records before the source header, or before data with supplied names. Respect quoting, encoding and size limits. Fail on a short preamble. |
| `skip_rows_after_header` | `skipRowsAfterHeader` | Skip N non-comment data records after the source header, such as a units row. Require a source header. |
| `trim` | `trim` | Choose `none`, `left`, `right` or `both` for ASCII spaces and tabs on decoded unquoted data before null matching. Preserve quoted content. Only the existing initial-space option changes where a quote can open. |
| `header_trim`, `header_map` | `headerTrim`, `headerMap` | Explicitly strip outer ASCII spaces and tabs on source names, then apply an exact one-to-one rename map before alias binding. Reject missing map keys and duplicate names before or after transformation. |
| `column_null_tokens` | `columnNullTokens` | Replace the global token set for a declared field. An empty set disables matching there. Quoted tokens always remain text at this step. |

Keep skipped input bounded. Apply the record byte limit and UTF-8 checks to comments and all syntax and field limits to skipped CSV records. Count blanks in skip quotas. Before a required header, bound the total bytes skipped by an explicit `max_preamble_bytes` / `maxPreambleBytes` budget, default 1 MiB. With supplied names the preamble ends immediately after the requested skips. Once data begins, apply the existing row-limit probe first. Count comments, post-header skips and skipped blanks toward source indices, examined rows and the ceiling. Track mutually exclusive skip counts in that order, separate from validation rejections. Neither byte stream forwards skipped material. Preserve the allowed BOM once with the original header, even after a preamble. Header mapping and cell cleanup never rewrite forwarded bytes.

**Explicit scalar spellings.** Add `column_formats` / `columnFormats` keyed, like column null tokens, by declared model field name. Support disjoint exact true/false token lists, a decimal point and optional thousands separator with validated three-digit grouping, and fixed numeric date and timestamp patterns. Start with `YYYY-MM-DD`, `DD/MM/YYYY` and `MM/DD/YYYY` plus an optional time portion for timestamp targets using `HH:mm:ss`, declared fractional precision and explicit UTC where required. Require one selected pattern per field. Reject ambiguous separators, duplicate or conflicting tokens, unknown fields, incompatible targets and conflicts with embedded decoders before acquisition.

Require `coerce=True` / `coerce: true` to use scalar formats. Match nulls first. Apply existing token length limits before removing grouping, and preserve exact decimal, width, calendar, time zone and precision checks. Never use host locale, silently round or relax shared Arrow and records conversion. Test `1.234,50` as exactly 123450 at scale 2, reject `12.34,50`, and distinguish 1 February from 2 January under explicit day-first and month-first patterns.

### 3. Inspect an unfamiliar file

Keep discovery separate from model execution. Expose these helpers from the Python facade and standalone CSV package and from the Node `lc.csv` namespace. Use the same parser, byte ceilings and cleanup rules as checked reads. No helper infers model types or changes a later pass.

| Python | Node.js | Result |
|---|---|---|
| `lc.csv.sniff(sample)` | `lc.csv.sniff(sample)` | Inspect a caller-supplied UTF-8 byte sample only. Return candidate settings, complete-record counts and an explicit inconclusive result for insufficient or tied evidence. |
| `lc.csv.preview(source, rows=N)` | `lc.csv.preview(source, { rows: N })` | Return up to N owned positional string rows with locations under a total output ceiling. Stop at N without an excess probe. Report whether EOF was observed. |
| `lc.csv.open_rows(source, …)` | `lc.csv.openRows(source, options)` | Stream owned arrays of decoded strings without a model. Preserve column order, empty cells and uneven widths. Use the same positional semantics as preview. |

Both bindings expose immutable `lc.csv.CSV` and `lc.csv.TSV` presets with the current defaults and comma or tab respectively. For sniffing, cap the sample at 64 KiB and compare comma, tab, semicolon and pipe with explicitly supported quote and escape candidates. Rank by consistent multi-field widths across at least two complete records. Treat indistinguishable quoting rules as unknown, ignore an incomplete trailing record and give no automatic header decision. Return suggestions for the caller to select explicitly. Never consume a one-pass source to sniff it.

Positional operations include the first record by default and can explicitly separate the source header. Support lexical settings only. Reject model options, null conversion and header mapping on these operations. Preview consumes its source, possibly including buffered lookahead. Document reopening or replaying the original input. A preview has no validation report. Preserve the independent hard `max_rows` limit and its excess probe on full scans. Reject a preview request larger than an explicit row ceiling.

### 4. Deliver batches and expose progress

Add `reader.open_valid_batches(model, batch_rows=N, …)` and `plan.openValidCsvBatches(source, { batchRows: N, … })`. Yield owned lists or arrays of accepted typed rows in order. Require a positive count and a separate positive batch output ceiling, `max_batch_output_bytes` / `maxBatchOutputBytes`, default 256 MiB. Flush before exceeding either bound. A single row must fit the per-row and empty-batch budgets. Account for any pending row and discard incomplete output on failure. Never emit empty batches. Flattened results, aliases and final reports must match accepted row iteration.

Expose an immutable, pollable `progress` snapshot on streams with source bytes processed through the last complete record and logical record counts. Keep provisional counts distinct from final totals. Avoid per-row callbacks and read-ahead for progress. Apply demand-driven delivery, Node backpressure and abort, Python context-manager cleanup, and exactly-once producer release to all new streams. Only clean exhaustion after pending output drains publishes final reports. Previously delivered output stays usable.

<a id="qualification-for-the-planned-additions"></a>

### Import and routing qualification

The following checks ran on local macOS ARM64 development artifacts (CPython 3.11 and Node 26). They extend the [earlier results](#local-qualification). See the [qualification record](../releases/0.21.0.md#qualification) for release evidence.

- [Python import tests](https://github.com/eddiethedean/licanius/blob/main/tests/test_csv_import.py) and [Node CSV tests](https://github.com/eddiethedean/licanius/blob/main/tests/node/csv.mjs) check every split of the four orders and a vendor file, independent caps, offsets, exact conversion, gzip, limits and early termination.
- Run `python benchmarks/check_phase_21.py DIR`, then run `check_phase_21.cjs DIR` beside the installed npm package. The latter reads the Python-exported model and manifest. Each binding drained the 100K, 1M and 5M scale files and both million-row filter strides. Reports and rejection counts matched across operations. Rejected records and the rejection byte stream reproduced the independent CSV writer's digest. The checks also drained positional rows and polled event progress every 4,096 records.

| Managed bytes per pass with fixed settings | Python | Node |
|---|---:|---:|
| Rejected bytes | 2,662,568 | 2,662,568 |
| Rejection details | 2,401,448 | 3,450,408 |
| Ordered events | 2,401,896 | 3,450,408 |
| Batches of up to 512 rows | 2,400,872 | 3,449,384 |

Reservations stayed constant across file sizes within each operation. They exclude retained output and producer buffers. See the [separate V6 runs](#import-and-routing-measurements) for sampled process RSS, first delivery and elapsed time.

| Gate | Required evidence |
|---|---|
| V1 | Replay unchanged defaults and every split of small fixtures. Include BOM, preambles, comments within multiline text, escapes, mixed terminators, ignored cells, raw offsets, incomplete samples, ambiguous delimiters and preview boundaries. |
| V2 | Compare source positions, metadata errors, exact findings, summaries and skip counts across all checked routes. Test alias collisions, short and long rows, zero limits and independent global and local caps of 0, 1, 100 and above the total. |
| V3 | Independently verify typed spellings, null precedence, exact output types, strict rejection and atomic failure. Exercise valid and invalid leap dates, conflicting formats, overflow and precision loss. Check owned rows, bytes and batches after close. |
| V4 | Extend support and workspace inspection to new model operations. Prove zero reads on preflight failure. Check exact fit and one byte short for sample, preamble, field, record, diagnostic, scratch and output bounds. Drain 100K, 1M and 5M rows with fixed settings. Separate producer buffers, managed scratch, retained output and sampled RSS. |
| V5 | Test standalone and facade wheels, npm ESM and CommonJS, TypeScript inference and negative cases, native builders and exchanged contracts. Publish the support matrix and tested gzip examples using Python binary handles and Node decompression streams. Positions refer to the decompressed UTF-8 bytes. |
| V6 | Rerun the unchanged [full suites](#local-benchmark-results) and shared regression controls. Add 1M-row runs for routing, both rejection streams at both filter strides, positional reads, batches, progress polling and custom formats. Record first delivery, drain, hashes, counts, memory and distributions. Measure preview and sniff separately on fixed prefixes. Compare equivalent work only. |
| V7 | Check both header modes where supported, byte-exact partitioning, all-valid, all-invalid, long rejected tails, independent slow sinks, batch boundaries, early close, cancellation during a pull and late failure. Check final totals are unavailable on every incomplete pass. |

### Scope boundaries

Use caller-owned decompression and transcoding streams and the [external parser recipe](../guide/CSV_RECORDS.md#use-an-external-csv-parser) for other formats. Leave automatic encoding and schema inference, arbitrary callbacks, multi-character separators, ragged-row repair, syntax resynchronization and CSV writing outside 0.21. Keep parallel scans, multi-file scheduling, native Arrow batch production and direct DataFrame construction separate until their ownership, ordering and memory behavior have independent plans. Batches contain ordinary typed rows.

## Implementation milestones

The following criteria, [additional acceptance cases](#additional-acceptance-cases) and [import and routing checks](#import-and-routing-qualification) define V1–V7. Apply [N1–N4](node-parity.md#required-checks-for-each-phase) and [U1–U9](../../ROADMAP.md#universal-gates-u1u9-every-phase) to the same candidate. Track outcomes in the [release record](../releases/0.21.0.md#qualification).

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

**V4 acceptance.** Apply the [shared preflight checks](../READERS.md#filtered-read-preflight). Verify that a supplied header sequence permits validation and typed iteration but fails byte filter preflight, and that the filter estimate includes forwarding space. Show exact-fit and one-byte-short workspace reservations before reading, and fixed managed scratch at 100K, 1M and 5M rows at fixed settings. Use an explicit row ceiling and an early rejected record to check normalization scratch at scale after output has been discarded. Verify exactly-once release on EOF, error and early close, path reopening, and one-pass iterator exhaustion. Confirm an incomplete or failed filter pass leaves its final report unavailable. Record producer buffers, retained output, and process RSS separately.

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

The [local measurements](#local-benchmark-results) use these proposed thresholds. They still need maintainer approval before qualification. Compare with the [parser control](#node-parser-control) on each file. Require a median paired baseline time divided by candidate time of **at least 1.00** separately for validation on plain valid and quoted sparse, normalization on plain and quoted valid, and drained accepted bytes at both filter strides. Keep dense validation, late normalization failure, slow readers and cancellation as separate controls.

Start before opening the file. Include parsing, validation, report assembly and all requested output work. For filters use the same bounded sink, drain through the rejected tail and wait for final counts. Verify exact outputs outside timing. Use alternating order, at least three fresh processes and five timed calls per process. Record the first correct untuned build before optimization. Recheck affected shared routes against installed 0.20.0 under the [regression policy](../PERFORMANCE.md#measurement-protocol).

### Node parser control

Pin `csv-parse@6.1.0` for the benchmark only. Stream the UTF-8 files with `cast: false`, bind the header once and send strings to the corresponding checked records operation with conversion enabled. Include grouping and global report assembly in the measurement. For validation and normalization use batches of up to 4,096 rows. Rebase positions, merge summaries and retain the first 100 details globally. Accumulate the entire typed result on success. Verify exact values and types, including BigInt IDs.

For filtering use `info: true` and groups of up to 100 rows on the two stride files. Each row can fail once. Assert no batch truncation, reject each failing position once and forward the header and accepted byte ranges from the original chunks. Bound the retained chunks and release them as groups drain. Omit ratios for any control that cannot match the output or report.

**CRLF probe.** On Node 26.7.0, `raw: true` returned `'1,"2",100\r'` for the first data row in the [four orders](#first-workflow). The LF was missing. Instead slice from the previous cumulative `info.bytes` to the current one, starting at zero and including the header as a record. With `columns` disabled, this preserved every byte for all 64 two-chunk splits of the orders and all 35 splits of `'id,x\r\n1,"a, ""b""\r\n東京"\r\n2,ok\r\n'` encoded as UTF-8. Repeat before timing and verify both full accepted-file hashes.

**Streaming check.** The initial probe held a full input copy for slicing. The [local benchmark](#local-benchmark-results) used bounded chunks, identified exactly 991 and 500,000 rejected positions and matched both accepted-file hashes. Both streams drained through EOF before the timer stopped.

## Local benchmark results

**All eight approved Python checks and all six proposed Node checks met their thresholds locally.** On one million rows with three million findings, the latest build completed validation in 69 ms on Python and 78 ms on Node. The [alternating comparison](#dense-validation-follow-up) shows how much the improvement depends on repeated invalid values.

**V6 remains open.** Repeat the CSV and shared workloads on the designated host with frozen release artifacts and obtain approval for the Node targets. The [Node slow-consumer investigation](#node-slow-consumer-investigation) reproduced large timing swings on identical binaries. Keep this control in the reference-host run. The local machine was shared and the file cache was left warm.

The [Python](../../benchmarks/run_phase_21.py) and [Node](../../benchmarks/run_phase_21_node.py) suites ran serially on 31 December 2026 local time (1 January 2027 UTC) on an Apple M4 Pro with 24 GiB of RAM, macOS 26.7.3 ARM64 and AC power. The rerun used the installed release-profile builds from the [focused validation run](../benchmark-results/phase-0.21-dense.json). Source and artifact hashes matched the working tree at the time of the run, on base `0f8f6d3f` with Rust 1.96.0. The measured packages carried 0.20.0 metadata.

**The measured build predates the 0.21.0 candidate.** Later edits changed the Python reader options and the Node binding, including `api/licanius_api/csv.py`, `crates/licanius-node/src/csv.rs` and `npm/licanius/csv.cjs`. In this section, “latest build” means the measured build. Rerun every suite on the final candidate before closing V6.

The [full rerun evidence](../benchmark-results/phase-0.21-v6.json) includes the commands, hashes, checks, warmups, individual samples, ranges and p90s for both runtimes. The [first local run](../benchmark-results/phase-0.21-local.json), [import run](../benchmark-results/phase-0.21-import.json) and [preceding full run](../benchmark-results/phase-0.21-performance.json) preserve the earlier measurements, including the paired positional read comparison.

Each primary synthetic file has one million orders. With the schema prepared, timing starts before file open and includes the final report and requested output. Each method ran once to warm up and five times under measurement in each of three fresh processes. Tables show median seconds over 15 calls. Speedups use the median of paired control times divided by native times. Peak RSS pairs show native then control in MiB, each the median of three separate fresh processes sampled externally about every millisecond. Sampling can miss short peaks. The raw record also gives baselines, deltas and OS high-water marks.

Some supplementary results came from one-off scripts that are hashed in the evidence but not in the repository: `alternate.py`, `plain_repeat.py`, `tail.cjs`, `repeat_bytes.py`, `inspect_pauses.py` and `inspect_pauses.cjs`. The committed suites cannot reproduce those repeats, tail checks and pause diagnostics.

### Dense validation follow-up

A separate comparison alternated the [preceding full-suite build](../benchmark-results/phase-0.21-performance.json) with the latest build. **Median paired validation time fell 25.3% on Python and 20.3% on Node when invalid tokens repeated.** When invalid tokens changed on every successive row, time fell 4.7% and 3.4%, respectively. These figures compare two Licanius builds. The full-suite tables below compare the latest build with other readers.

The shared scanner prepares field checks once per window for converted flat schemas with at most 32 fields and at least 256 input bytes. Each field can remember its first failing token of up to 16 bytes for that window. Reuse requires an exact match of the complete decoded value in the same field. Each occurrence still updates the count, summary and ordered details. Wider schemas, short windows, row predicates, exact types, null token rules, custom column conversions and ragged rows use the ordinary checker. The fixed workspace allowance covers the stack table, bounded at 2 KiB. Without projected values or row predicates, the scanner records failures directly in schema order. Predicates still use staged values so their diagnostics precede field findings.

The [comparison driver](../../benchmarks/run_phase_21_dense.py) alternated the two installed builds on the same M4 Pro on 1 January 2027 UTC. Each case used four fresh process pairs, one warmup and five timed calls per process. Times include file open through the completed report for one million rows. Times are medians in milliseconds. Speedups use the median of 20 paired before/after ratios. Sampled peak RSS shows the median in MiB across three separate fresh processes, before then after.

| Runtime and input | Before ms | After ms | Paired speedup | Peak RSS MiB |
|---|---:|---:|---:|---:|
| Python · Repeated failures | 90.0 | 66.9 | 1.34× | 33.8 / 33.8 |
| Node · Repeated failures | 96.9 | 77.3 | 1.25× | 56.1 / 56.2 |
| Python · Changing failures | 90.4 | 86.4 | 1.05× | 34.1 / 33.9 |
| Node · Changing failures | 96.6 | 93.2 | 1.04× | 56.2 / 56.2 |
| Python · Plain valid | 88.6 | 75.9 | 1.17× | 33.4 / 33.6 |
| Node · Plain valid | 97.9 | 80.9 | 1.21× | 56.0 / 56.1 |
| Python · Quoted sparse | 122.9 | 106.7 | 1.14× | 33.8 / 34.3 |
| Node · Quoted sparse | 128.2 | 113.1 | 1.14× | 56.5 / 56.5 |
| Python · Alternate dialect | 122.7 | 109.5 | 1.12× | 33.5 / 33.5 |
| Node · Alternate dialect | 130.3 | 112.9 | 1.15× | 56.3 / 56.3 |

The changing-token file has the same byte count and field widths as the original. Quantity, price and Boolean text change on each row. Both dense cases produced three million findings, the expected three summary groups and the same first 100 details across builds. The latest build took less time in all 20 comparisons per runtime on the original dense file. On changing values it took less time in 19 of 20 Python and 15 of 20 Node comparisons. Validation reserved 2,400,424 managed bytes on both bindings at 100K, 1M and 5M rows.

### Python checked workflows

On CPython 3.11.14 the control used strict `csv.DictReader` followed by the matching Licanius records operation. All four primary workflows exceeded 2×. Checks covered exact reports, ordered capped findings, normalized values, field order and scalar types. Dense validation kept the first 100 findings. Both runtimes discarded the entire provisional result on the last-row failure.

| Workflow | Native s | Control s | Paired speedup | Peak RSS MiB |
|---|---:|---:|---:|---:|
| Validate plain | 0.076 | 0.822 | 10.90× | 33.5 / 32.6 |
| Validate quoted, 991 errors | 0.108 | 0.894 | 8.17× | 33.9 / 33.3 |
| Normalize plain | 0.220 | 1.994 | 8.99× | 427.3 / 426.4 |
| Normalize quoted | 0.265 | 2.073 | 7.82× | 435.8 / 439.5 |
| Validate dense, 3M findings | 0.069 | 0.806 | 11.87× | 34.3 / 33.4 |
| Normalize, final row invalid | 0.263 | 2.042 | 7.77× | 425.2 / 426.4 |
| Validate alternate dialect | 0.109 | 0.891 | 8.21× | 33.1 / 32.6 |

In a separate validation run, native CSV, PyArrow 23.0.1 CSV plus Licanius Arrow, and Polars 1.39.3 CSV plus Licanius Arrow took 0.078, 0.193 and 0.129 s on plain data and 0.110, 0.203 and 0.129 s on quoted sparse data, respectively. Both peer parsers used one thread. PyArrow used 4 MiB blocks on quoted sparse data to preserve embedded CRLF. Checks compared every cell against the CSV reference.

### Filtering into pandas

All three paths produced exact matches to the reference DataFrame with the [pinned pandas 2.3.3 settings](#million-row-fixtures). Here the paired ratio is **stream time divided by whole-file Arrow time**, so lower is better. Both ratios met their limits and both reductions in median sampled peak RSS exceeded 15%.

| Rejected | Stream s | Arrow s | Records s | Ratio / limit | Stream / Arrow peak MiB | Reduction |
|---|---:|---:|---:|---:|---:|---:|
| 991 | 0.497 | 0.504 | 1.562 | 0.987 / 1.10 | 220.2 / 297.2 | 25.9% |
| 500,000 | 0.311 | 0.662 | 1.811 | 0.470 / 0.80 | 188.1 / 268.2 | 29.9% |

In the sparse case the stream used about a quarter less peak memory at similar elapsed time. At 50% rejection it took less than half the Arrow time. Loading the original and prefiltered files without checks took 0.362 and 0.361 s for sparse rejections, then 0.369 and 0.177 s at 50%. Draining accepted bytes alone took 0.136 and 0.135 s. Both byte digests matched.

### Node checked workflows

Node 26.7.0 used the [streaming control](#node-parser-control) with `csv-parse@6.1.0` and Licanius records. All six primary comparisons exceeded the proposed 1.00× threshold. The final three rows are controls. Normalization retains the typed output, which explains why its process footprint is much larger than validation's. Native normalization used 4.1 MiB less sampled peak RSS on plain input and 9.0 MiB more on quoted input than the control.

| Workflow | Native s | Control s | Paired speedup | Peak RSS MiB |
|---|---:|---:|---:|---:|
| Validate plain | 0.078 | 2.889 | 37.01× | 56.0 / 123.5 |
| Validate quoted, 991 errors | 0.110 | 2.973 | 26.88× | 56.6 / 125.3 |
| Normalize plain | 1.190 | 3.558 | 2.99× | 664.8 / 668.8 |
| Normalize quoted | 1.243 | 3.613 | 2.94× | 684.8 / 675.9 |
| Drain bytes, 991 rejected | 0.134 | 3.185 | 23.75× | 72.7 / 105.7 |
| Drain bytes, 500,000 rejected | 0.136 | 3.767 | 27.81× | 64.5 / 105.4 |
| Validate dense, 3M findings | 0.078 | 3.001 | 38.59× | 56.2 / 123.8 |
| Normalize, final row invalid | 1.190 | 3.591 | 3.02× | 664.7 / 670.0 |
| Validate alternate dialect | 0.115 | 2.991 | 26.10× | 56.3 / 122.2 |

### Typed iteration and parsing alone

The iterator converts, validates and yields accepted typed rows, then exposes final counts. Parser-only controls count untyped rows. Python used strict mode and Node used `cast: false`. The alternate file uses a pipe delimiter, single quotes, backslash escapes and multiline UTF-8 text. Independent checks verified the typed values and output digests outside timing.

| Runtime and input | Typed drain s | First typed row ms | Typed peak MiB | Reader or arrays s | DictReader or objects s |
|---|---:|---:|---:|---:|---:|
| Python plain | 0.235 | 0.247 | 33.5 | 0.240 | 0.637 |
| Python quoted | 0.279 | 0.256 | 33.5 | 0.309 | 0.704 |
| Python alternate | 0.279 | 0.248 | 33.2 | 0.301 | 0.709 |
| Python quoted, 991 skipped | 0.276 | 0.229 | 34.2 | — | — |
| Node plain | 0.639 | 0.412 | 63.3 | 0.832 | 0.878 |
| Node quoted | 0.684 | 0.411 | 63.2 | 0.876 | 0.920 |
| Node alternate | 0.680 | 0.419 | 63.4 | 0.876 | 0.923 |
| Node quoted, 991 skipped | 0.688 | 0.394 | 63.2 | — | — |

**Typed iteration had a lower median than parsing alone on all three valid files in both runtimes.** The closest comparison was plain Python at 0.235 s versus 0.240 s. A separate repeat balanced all six execution orders across 30 samples per method. The typed median was 0.229 s, against 0.244 s for strict `csv.reader` and 0.251 s for default `csv.reader`. Typed iteration took less time in 29 of 30 comparisons with strict parsing and all 30 with default parsing. The separate Node batch-normalization control took 3.409, 3.467 and 3.459 s on the three valid files in table order.

### Import and routing measurements

The [Python driver](../../benchmarks/run_phase_21_import.py) and [Node worker](../../benchmarks/run_phase_21_import.cjs) used the same installed packages, files and exported contracts. Each row below measures one million data records. These are standalone elapsed times. The outputs differ across methods.

- Events return every decision, a typed object for each acceptance and one local detail per rejection. Both events and rejection iterators include a copy of each delivered record's original bytes. Rejected CSV includes the original header. Its first delivery time runs through the first **complete rejected record**, excluding header-only delivery.
- Outside timing, the harness checked the typed values, indices, byte ranges and counts against the frozen inputs and a Python standard-library CSV oracle. Reassembling event bytes after the header reproduced each full input hash. Concatenating rejection bytes after the header matched the independent rejection writer. Both bindings produced the same hashes.
- Batch size was 512 accepted rows. Located rows add the source position to each accepted object. Positional reads separate the header and return decoded strings. The baseline typed iterator above uses a simpler consumer. Compare progress polling with its paired unpolled loop below.
- The vendor TSV has a BOM, a quoted multiline preamble, comments, a units row and a blank line. The timed import trims and renames the header, trims unquoted cells, distinguishes quoted and unquoted null tokens and converts custom Booleans, grouped decimals, day-first dates and month-first UTC timestamps. This case reads the file through the final typed row and report.

Elapsed times include the final report where applicable. First delivery is the time from opening the file through the first row, batch, event or rejection. Peak is sampled process RSS in MiB. The import workers load different dependencies from the primary workers, so compare peaks within the same harness.

| Workflow | Python s | First ms | Peak MiB | Node s | First ms | Peak MiB |
|---|---:|---:|---:|---:|---:|---:|
| Events, 991 rejected | 1.209 | 0.272 | 36.7 | 4.456 | 0.392 | 72.5 |
| Events, 500,000 rejected | 2.297 | 0.290 | 36.8 | 4.536 | 0.381 | 71.7 |
| Rejections, 991 | 0.141 | 0.356 | 36.6 | 0.141 | 0.496 | 57.5 |
| Rejections, 500,000 | 1.725 | 0.278 | 37.0 | 2.273 | 0.389 | 70.0 |
| Rejected CSV, 991 | 0.132 | 0.395 | 36.7 | 0.142 | 0.628 | 58.3 |
| Rejected CSV, 500,000 | 0.136 | 0.238 | 36.7 | 0.140 | 0.606 | 68.7 |
| Batches, plain | 1.211 | 0.871 | 37.1 | 1.888 | 1.922 | 116.8 |
| Batches, 991 rejected | 1.269 | 0.902 | 37.3 | 1.975 | 1.953 | 116.9 |
| Located rows, plain | 1.200 | 0.270 | 36.7 | 2.359 | 0.373 | 69.8 |
| Typed, plain | 0.239 | 0.247 | 36.3 | 0.641 | 0.331 | 63.0 |
| Typed, polling every 4,096 rows | 0.257 | 0.251 | 36.8 | 0.649 | 0.354 | 63.3 |
| Positional, plain | 0.169 | 0.176 | 36.0 | 0.624 | 0.317 | 61.4 |
| Positional, quoted | 0.215 | 0.201 | 36.0 | 0.666 | 0.323 | 61.3 |
| Positional, alternate | 0.214 | 0.185 | 36.0 | 0.667 | 0.319 | 61.4 |
| Vendor TSV | 0.965 | 0.353 | 36.8 | 4.541 | 1.480 | 139.0 |

Draining the rejected CSV stream for 500,000 rejected records took 0.136 s on Python and 0.140 s on Node. Iterating the same rejections with locations, diagnostics and original bytes took 1.725 and 2.273 s. Neither measurement includes writing to disk.

**Positional string reads had lower medians than the [parser-only controls](#typed-iteration-and-parsing-alone) on all three valid files.** On plain input, Python took 0.169 s against 0.240 s for strict `csv.reader`. Node took 0.624 s against 0.832 s for `csv-parse` arrays. These are separate runs. The Licanius consumer counts rows and reads final progress. It tracks byte offsets without requesting a location object for each row. The string digests matched the independent CSV reader.

The [previous comparison](../benchmark-results/phase-0.21-performance.json) measured the positional read optimization separately against the import build. Plain reads were 2.33× faster on Python and 2.38× faster on Node across 20 paired calls. Python builds lists directly from scanner fields. Node reuses a bounded buffer for one row of UTF-8 and field lengths. Both bindings construct the public location object on demand.

Polling progress increased median paired time by 7.6% on Python. On Node the change was less than 0.1%. This includes the per-row interval test and 244 extra snapshots. Both loops read final progress.

Preview and sniff ran separately on the same first 65,536 bytes of the plain file in memory. Preview requested a header and 100 rows. Each sample averaged 100 calls. The p90 describes those averages.

| Prefix operation | Python median µs | Python p90 µs | Node median µs | Node p90 µs |
|---|---:|---:|---:|---:|
| Preview | 145.8 | 146.5 | 174.8 | 178.7 |
| Sniff | 359.6 | 366.2 | 364.1 | 381.0 |

### Shared path regression checks

The [shared workload runner](../../benchmarks/run_phase_21_shared.py) compared the development builds with separate installations of the published 0.20.0 packages on the same machine. Artifact and installed-file hashes were checked. Each route used 100,000 prepared orders, with 99 invalid quantities for validation and all valid values for normalization. Python used an Arrow table and Node used Arrow IPC. Checks verified ordered findings, summaries and normalized values.

Times are medians in milliseconds. Each change is the median of paired development times divided by release times, minus one. Three process pairs alternated build order, matching the five timed calls in each pair by call index. Positive changes indicate slower calls.

| Operation | Python 0.20.0 | Python dev | Change | Node 0.20.0 | Node dev | Change |
|---|---:|---:|---:|---:|---:|---:|
| Validate records | 20.47 | 18.92 | -7.2% | 217.01 | 215.25 | -0.9% |
| Normalize records | 38.15 | 36.44 | -4.6% | 259.29 | 264.32 | +1.9% |
| Validate columns | 13.43 | 12.54 | -6.7% | 263.87 | 268.10 | +1.7% |
| Validate JSON | 15.46 | 13.88 | -9.9% | 43.86 | 43.03 | -2.1% |
| Validate Arrow | 12.26 | 10.92 | -10.0% | 13.19 | 11.88 | -10.1% |

No shared route crossed the [15% investigation threshold](../PERFORMANCE.md#measurement-protocol). The largest slowdown was 1.9% for Node records normalization.

Compared with the [preceding full run](../benchmark-results/phase-0.21-performance.json), median dense validation time fell 24.1% on Python and 20.0% on Node. Node alternate-dialect validation fell from 0.167 to 0.115 s. The earlier slowdown did not recur. These full runs occurred at different times. The [alternating comparison](#dense-validation-follow-up) measured both builds together.

### Slow consumers and bounded workspace

With a 1 ms pause every 8,192 accepted rows, the alternate file drained in 0.535 s on Python and 0.838 s on Node. Pausing every 256 KiB on the Node sparse byte stream gave 0.276 s. Node also finished header-only input in 0.424 ms, one million rejected rows in 0.086 s and one accepted row followed by 999,999 rejections in 0.087 s. Both CRLF split probes, cancellation and late failure checks passed.

The [scale checks](#local-qualification) recorded the same managed bytes at 100K, 1M and 5M rows for each operation. These reservations exclude consumer-held rows, DataFrames and normalized output. For example, Python charged 660,000,064 logical output bytes for plain normalization and 662,285,776 for quoted normalization.

| Runtime | Validate | Normalize | Accepted bytes | Typed rows |
|---|---:|---:|---:|---:|
| Python | 2,400,424 | 2,400,424 | 2,662,568 | 2,400,872 |
| Node | 2,400,424 | 3,498,152 | 2,662,568 | 3,449,384 |

### Node slow-consumer investigation

**The slowdown did not consistently follow the build.** The original sparse byte-stream test requested a 1 ms pause every 256 KiB. The full-suite median rose 38.4% from 0.199 to 0.276 s. An alternating six-pair repeat measured +16.8% with pauses and −0.7% without. A separate eight-pair diagnostic measured −0.8% overall, +1.1% inside the waits and −1.8% outside. The [full run](../benchmark-results/phase-0.21-v6.json) retains all three results.

The [follow-up measurements](../benchmark-results/phase-0.21-backpressure.json) added a second group using **the identical current installation**. On the original timer workload, those two groups had medians of 205.8 and 283.8 ms. With continuous draining they were 130.9 and 130.8 ms. The file source bypasses the async-iterable cancellation timer, and byte filtering bypasses the report-only validation cache.

On the same host, each round ran the preceding build and two groups of the current build in separate processes, one warmup and five measured calls each. All six orders ran twice per workload, except the separate worker test which ran each order once. Times are medians in milliseconds. Each change is the median of current/previous ratios paired by round and call index, minus one. Compare builds within each row because the sinks do different work.

| Consumer | Calls per group | Previous ms | Current A ms | Current B ms | A change | B change |
|---|---:|---:|---:|---:|---:|---:|
| Continuous drain | 60 | 132.6 | 130.9 | 130.8 | −1.2% | −0.9% |
| Original 1 ms timer | 60 | 283.7 | 205.8 | 283.8 | −5.7% | −0.7% |
| Same timer with wait tracing | 60 | 281.1 | 285.6 | 275.0 | +2.3% | −1.6% |
| `Atomics.waitAsync` with a 1 ms timeout | 60 | 166.8 | 167.9 | 167.7 | +1.0% | +0.6% |
| Separate worker enforcing a 1 ms minimum | 30 | 415.8 | 416.7 | 419.0 | +0.6% | +1.1% |

**The requested delay varied in practice.** Each drain made 140 waits. Across the 61 traced drains below 230 ms, a median of 97 waits completed in under 0.5 ms. Across the 107 drains at or above 260 ms, that count was 60. The remaining 12 fell between those groups. Median time in waits rose from 89.6 to 147.2 ms between the fast and slow groups. Time outside waits also rose, from 108.6 to 140.6 ms. Stream work can overlap a wait, so subtraction cannot isolate parser cost.

The separate worker acknowledged each request only after a monotonic 1 ms deadline. All 12,600 measured waits met that minimum. Both builds delivered the same 999,009 accepted records and 36,814,990 bytes, with matching hashes, 991 rejections, ordered capped details and 2,662,568 managed bytes. The timing variation is real, but these controls found no repeatable build-specific regression above 15%. The exact scheduling cause remains unresolved. Retain the original workload and compare it with continuous draining and measured waits when qualifying the release.
