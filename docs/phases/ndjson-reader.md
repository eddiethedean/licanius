---
tags:
  - Planned work
search:
  boost: 0.25
---

<a id="future-phase--json-lines-reader"></a>

# Phase 0.22 — NDJSON reader

**Planned for [0.22.0](../../ROADMAP.md#0220--native-ndjson-ingestion).** [ADR-064](../DECISIONS.md#adr-064--2026-12-30--ndjson-after-csv) gives newline-delimited JSON (JSON Lines) a dedicated phase after CSV. The interfaces below are proposals. Implementation, qualification and release approval are pending.

Read a file, bytes or one-pass chunks in Python and Node.js. Choose a report, atomic typed output or a stream of original accepted lines. Reuse the native [JSON scanner](../guide/JSON.md) for one value at a time and [CSV’s streaming validation](csv-reader.md#shared-streaming-validation) for the whole pass. Keep `lc.json.read()` and the Node JSON array methods unchanged.

## First workflow

Use the [four CSV orders](csv-reader.md#reuse-checks) with JSON integers. A sample of one hides two findings. Filtering must still exclude both rejected orders.

```python
from typing import Annotated
import licanius as lc


class Order(lc.ValidationModel):
    order_id: int
    quantity: Annotated[int, lc.Ge(1)]
    price_cents: Annotated[int, lc.Ge(0)]


lines = [
    b'{"order_id":1, "quantity":2,"price_cents":100}\r\n',
    b'{"order_id":2,"quantity":0,"price_cents":-1}\n',
    b'{"order_id":3,"quantity":1,"price_cents":0}\n',
    b'{"order_id":4,"quantity":0,"price_cents":25}',
]
reader = lc.json.read_lines(b"".join(lines))
options = lc.ValidationOptions(max_errors=1, summarize=True)
with reader.open_valid_lines(Order, options=options) as stream:
    assert stream.report is None
    assert stream.read() == lines[0] + lines[2]
    assert stream.rows_skipped == 2
    report = stream.report

assert (report.rows_examined, report.error_count) == (4, 3)
assert report.truncated and report.errors[0].row == 1
assert report.errors[0].field == "quantity"
assert reader.normalize(Order)[1] is None

valid = lc.json.read_lines(lines[0] + lines[2])
report, rows = valid.normalize(Order)
assert report.error_count == 0
assert [row["order_id"] for row in rows] == [1, 3]
```

Expect two `lower_bound` findings for quantity and one for price. Repeat with a malformed second line such as `b'{"quantity":0,}\n'`. Expect only `invalid_json` on row 1 and `lower_bound` on row 3, two skipped rows and identical accepted bytes. At cap zero both summaries and all totals must survive.

## API

| Proposed Python operation | Behavior |
|---|---|
| `lc.json.read_lines(source, *, max_rows=None, max_line_bytes=DEFAULT, chunk_bytes=DEFAULT, large_string_cache=False, formats=None)` | Return `NdjsonReader[NdjsonSettings]`. Accept exact `bytes`, a path (`str` or `os.PathLike[str]`) or a one-pass iterable of exact `bytes` chunks. |
| `check_support`, `estimate_workspace` | Follow the [common interface](../READERS.md#common-interface). Use `operation="filter"` for accepted lines. No header or schema-only read. |
| `validate(model, *, coerce=False, options=None)` | Return one report over the source without constructing Python records. |
| `normalize(model, *, coerce=False, options=None)` | Return the report and a fresh list of dicts on success. Any finding discards provisional output and returns the complete report with `None`. |
| `open_valid_lines(model, *, coerce=False, options=None)` | Open a context-managed, forward-only binary stream with `report` and `rows_skipped`. |

Use the existing `licanius.json` distribution and `licanius[json]` extra. Export `read_lines`, `NdjsonReader` and `NdjsonSettings` from the JSON adapter. Accept model classes, compiled plans and loaded portable contracts. Reuse the JSON model family, strict token rules, aliases, nested paths, predicates, opt-in summaries and explicit conversions. Freeze supported combinations, signatures, defaults and consumer versions before implementation. Reject unsupported requests before source access.

<a id="diagnostics-and-resources"></a>

## Line rules

- Split on LF, treating a preceding CR as part of CRLF. A final nonempty line can omit its terminator. A lone CR never separates records. Apply JSON whitespace rules inside the line. Empty input has zero rows. One final newline adds no row. Two consecutive terminators include a blank line.
- Count from zero in original line order, including rejected lines. Ignore empty chunks. Apply `max_line_bytes` to the entire payload, including surrounding whitespace and excluding LF or CRLF. Use bounded lookahead for a split terminator. A line overflow reports `limit_name="max_line_bytes"` before parsing, even when the record would also overflow.
- Allow `max_line_bytes` above 1,048,576 without raising the [JSON parser limits](../guide/JSON.md#framing-and-resource-limits). For a line that fits, count the JSON value from its first byte through its last, including internal whitespace. Exceeding 1,048,576 bytes in that span reports `limit_name="max_record_bytes"`. Keep the token, depth and member limits active in ignored subtrees.
- Malformed syntax, trailing content, invalid string escapes, invalid UTF-8 inside a string or a repeated decoded key produce one row-level `invalid_json`. Discard tentative findings, summary contributions and output for that line. Resume at the next line. A valid non-object value gives one `invalid_row`. Distinct keys resolving to one declared field follow the JSON alias rules.
- Preserve the original proposal’s source errors. A leading UTF-8 BOM, blank or whitespace-only line, or invalid UTF-8 outside a string raises `JsonDocumentError` in Python. Use absolute byte offsets. A producer or I/O failure raises `ProducerError`. Exceeding a line, row or parser limit raises `LimitExceededError`. Match error categories in Node. Fatal failures discard the report and any normalized output.
- Apply one checked issue count and global detail cap. Preserve JSON field order, typed paths and unexpected-key order within each row. Register the unbound `invalid_json` summary separately from field-local embedded JSON errors under the [summary registry rules](../READERS.md#distinct-bit-positions-for-field-and-unbound-codes). Keep diagnostic text bounded and omit input values.

### Error precedence

Apply these decisions in order on both bindings. A recoverable error always replaces the entire line’s tentative results. Run the same checks after the detail cap fills and in ignored subtrees.

1. Apply [byte-stream row limits](../READERS.md#row-limits-on-byte-streams) before scanning another line. At `max_rows=1`, a second line starting with a BOM or invalid byte is excess input. Do not classify that line.
2. Frame the permitted line, enforcing `max_line_bytes` as bytes arrive, excluding the terminator. Stop at the first proven overflow, even after a malformed prefix. A producer failure while awaiting the rest of a permitted line propagates immediately. Never pull again after a decisive fatal error.
3. For an in-budget line, reject an initial document BOM, a blank line or invalid UTF-8 outside strings as a source error before JSON parsing. Check the full line for these errors even after an apparent syntax error. For byte classification start outside a string on each line. An unescaped double quote changes state. Inside a string an odd run of backslashes escapes the next quote. Record the earliest offending absolute byte, using the line start for blank lines. Preserve scanner context across chunk splits.
4. Scan the JSON value in source order. The first parser ceiling reached raises a limit error. The first syntax error, duplicate decoded key, invalid UTF-8 inside a quoted token or unpaired surrogate in a key ends parsing with one unbound `invalid_json`. Skip further JSON interpretation of that line. A syntactically valid unpaired surrogate escape in a declared text value follows [JSON value diagnostics](../guide/JSON_DIAGNOSTICS.md#document-errors) and yields `invalid_unicode` on that field if the line is otherwise well formed. Commit field and predicate findings only after the whole line succeeds syntactically.

**J1/J2 regression cases.** For `b'{"x":,}\xff\n'` expect a fatal encoding error at byte 7. For `b'{"x":"\xff"}\n'` expect a recoverable row error. Compare `{"\uD800":1}` with `{"x":"\uD800"}` for a declared string `x`. Append a trailing comma inside the latter object and expect only `invalid_json`. Exercise an oversized line beginning with a syntax error, a depth violation before a trailing syntax error, and a syntax error before an over-deep suffix. Repeat at every split and after a multibyte first line to verify absolute offsets, rollback, summaries and continuation.

## Accepted lines

Use [filtered read preflight](../READERS.md#filtered-read-preflight). Reject dataset rules before acquisition. Decide admission once the entire line passes syntax and model checks, independently of retained details. Forward accepted lines in source order with their exact whitespace, escapes, key order and original terminators. Preserve a missing final newline. Explicit conversion affects admission only.

Support Python `read(size)` and `readinto(buffer)`. A zero-size read leaves the pass unchanged. A positive read can split a line and must continue across rejected lines until data or EOF. Account for an unbounded `read()` as caller output. Test optional pandas consumption with `pd.read_json(stream, lines=True)` and chunked iteration on compatible inputs. Consumers control their own dtype inference.

Publish the immutable `validate` report and skipped count only on clean exhaustion after all pending bytes drain. Count each rejected line once. Keep results available after successful close. On early exit, cancellation or fatal failure leave both unavailable. Consumers may already hold accepted bytes when a late error occurs.

## Node.js acceptance

Propose `plan.validateJsonLines`, `plan.normalizeJsonLines` and `plan.openValidLines` in the existing npm package. Support synchronous validation and normalization on byte views, asynchronous file and chunk input, and a readable stream for accepted bytes. Distinguish file paths explicitly from document bytes. Type the lifecycle, output and cancellation in TypeScript before implementation. Check Node-authored and exchanged plans, BigInt positions, totals and skipped counts, and precise numeric token handling beyond JavaScript’s safe integer range.

Use the same native scanner and line rules. Respect backpressure, bound queued bytes and stop pulling on abort or consumer destruction. Never parse chunks independently or pass raw numbers through a lossy host representation. Exercise slow consumers and split UTF-8 with the same expected output as Python.

<a id="testing-and-gates"></a>

## Acceptance gates

Apply [U1–U9](../../ROADMAP.md#universal-gates-u1u9-every-phase) and [N1–N4](node-parity.md#required-checks-for-each-phase) to both installed bindings. Each J gate has the same purpose as its [CSV counterpart](csv-reader.md#implementation-milestones).

| Gate | Required evidence |
|---|---|
| J1 — framing | Freeze independent expected bytes and outcomes. Apply [error precedence](#error-precedence). Test every split of small fixtures, empty and single-byte chunks, large chunks, split UTF-8, escapes, CRLF, lone CR, blank lines, BOM, empty input and missing final LF. Distinguish recoverable and fatal cases at the first, middle and last lines. |
| J2 — reports | Replay the four orders and check valid JSON values against equivalent array fixtures and independent expectations. Cover nested data, nulls, aliases, projections, duplicate decoded keys, truncated objects, trailing data, non-objects and late errors after the sample fills. Compare summaries, order and counts at caps 0, 1, 100 and above total. |
| J3 — normalization | Test strict and explicitly converted values including exact integers, numeric spelling and overflow. Verify output names, ownership, row and byte ceilings and atomic discard on late findings, limits and failed reads. Continue reporting after discarding invalid output. |
| J4 — limits and lifecycle | Check estimates, exact fit, one byte short and retry. Reserve the line buffer, bounded file window, parser, validation state and pending output before the first pull. Check additional allocations before use. Run the [shared row probe cases](../READERS.md#row-limits-on-byte-streams). Run the [line and record boundary cases](#j4-line-and-record-boundaries). Test a rejected limit row, reusable bytes, reopened paths, one-pass reuse rejection and exactly-once cleanup. Leave caller-owned files open. |
| J5 — distribution | Apply [14E](0.14.md#installed-acceptance-matrix). Test standalone and facade imports, upgrades from 0.21, ESM, CommonJS and strict TypeScript with the packed declarations, including operation without Arrow JS. Retain artifact hashes, runnable examples and JSON array regressions. |
| J6 — performance | Apply the [J6 targets](#proposed-j6-targets) to the [matched workloads](#measurements) and record raw samples, environments, regression decisions and unsupported comparisons for both bindings. |
| J7 — accepted lines | Check byte equality, complete counts and skipped rows at cap zero. Include a converted value, multiple failures on one line, all rejected, a long rejected tail, missing final newline, slow reads, pandas, cancellation and a fatal final line. Verify no further pulls or completed report on interrupted passes. |

### J4 line and record boundaries

Let `M = 1_048_576`. Pad the first valid order with spaces immediately before the closing brace to reach each value size. Repeat with LF, CRLF split across chunks and no terminator. Check the reported limit name and value on both bindings.

| JSON value bytes | Leading spaces outside value | `max_line_bytes` | Expected result |
|---|---|---|---|
| M | 0 | M | Valid |
| M | 1 | M | `max_line_bytes` at M |
| M | 1 | M + 1 | Valid |
| M + 1 | 0 | M | `max_line_bytes` at M |
| M + 1 | 0 | M + 1 | `max_record_bytes` at M |

## Measurements

Measure 1M lines from before file open through the report, completed normalization or drained accepted bytes and final counts. Repeat the four orders with increasing IDs for 50% rejection, use a sparse failure every 1,000 rows and include an all-valid normalization case. Check expected outputs, counts and prefix independently outside timing. Measure time to the first accepted line when present. Exercise a slow Node consumer and measure Python pandas consumption separately.

Compare each runtime with a pinned line reader plus equivalent parsing, validation and output work where semantics match. Measure prepared JSON arrays separately as a scanner control. Recheck existing JSON and CSV routes against installed 0.21. The approved CSV thresholds apply only to CSV.

At 100K, 1M and 5M rows with fixed schema, caps and buffer limits, demonstrate bounded managed scratch. Record producer chunks, pending bytes, retained typed output, consumer allocations and sampled process RSS separately. Use explicit output limits for successful normalization. Keep failure and cancellation measurements separate from complete passes.

### Proposed J6 targets

These are planning thresholds for each binding independently. There is no measured NDJSON prototype baseline yet. After implementation approval, run the first correct untuned release build and matched controls before optimizing. Record the prototype revision, host, hashes, observed medians, spread and target decision for every row. Freeze the fixtures, controls and reviewed thresholds before tuning. Keep the calibration with the candidate evidence.

| Million-line workflow | Independent expectation | Proposed acceptance per case |
|---|---|---|
| Validation, valid and sparse | Zero findings or 1,000 quantity failures at zero-based rows 0, 1,000, …, 999,000 | Median paired baseline time divided by candidate time ≥ 1.00 |
| Normalization, valid | 1M typed rows in order, matching names, values and logical types | Same ratio ≥ 1.00 |
| Drained accepted lines, sparse and 50% rejected | 999,000 or 500,000 accepted lines. Exact bytes, 1,000 or 750,000 findings and 1,000 or 500,000 skipped lines | Same ratio ≥ 1.00 through final counts |
| Workspace, each operation | At 100K, 1M and 5M rows with the same schema and settings | Same managed reservation across sizes, within 64 MiB. Budget retained normalization output separately |

**Controls.** Use a pinned binary line iterator on Python and an equivalent byte-preserving splitter on Node. Compile plans before timing. Keep the global cap at 100, summaries off, one worker and a 64 KiB file window. Use the [strict records baseline](#strict-records-baseline) for the three workflows. Check byte digests, complete report expectations and typed rows outside timing. Exclude unequal work from ratios and resolve missing controls before signing off.

**Decision.** Follow the [measurement protocol](../PERFORMANCE.md#measurement-protocol) with alternating order and at least three fresh processes per version and five timed calls per process. Check each fixture separately. Repeat a missed ratio under low load. Investigate repeatable median regressions above 15% against the frozen prototype and shared 0.21 controls. Record fixes or explicit maintainer tradeoffs under U6. Never waive incorrect output or unbounded scratch. Keep slow consumers, pandas, rejected tails, fatal failures and sampled RSS as separate controls.

### Strict records baseline

Use the [four-order model](#first-workflow) with three signed Int64 fields. Restrict the timed comparison to well-formed, unique-key objects with integer tokens in range. Include splitting, decoding, parsing, conversion and the strict records call in the baseline timer. Send the original file to the NDJSON candidate. Keep coercion disabled on both routes.

**Python.** Use `msgspec==0.20.0` from `requirements-benchmark.txt`. Call `msgspec.json.decode(line)` on each binary line without a target type, then pass the resulting dictionaries to `lc.records.read`. This preserves integer tokens as Python `int` values and leaves schema validation to Licanius. Record the Python and parser versions before calibration. Recalibrate if the parser or version changes.

**Node.** Use [BigInt for Int64 records](../NODE_API.md#schemas-and-compilation), even for small values. For each UTF-8 line, convert the original decimal tokens directly to BigInt.

```js
function parseOrder(line) {
  return JSON.parse(line, (key, value, context) => {
    if (typeof value !== 'number') return value
    const token = context?.source
    if (typeof token !== 'string' || !/^-?(0|[1-9][0-9]*)$/.test(token)) throw new Error('Expected integer token')
    return BigInt(token)
  })
}
```

Pin a runtime exposing the original token to the reviver or use a pinned lossless parser with equivalent checks. Never construct a BigInt from a rounded Number. A Number-only records control yields type mismatches and is ineligible.

**Before timing.** Require both baselines to preserve `9007199254740993` exactly and reproduce three `lower_bound` findings on the four orders at rows 1, 1 and 3. Compare against independent expectations and the strict JSON array route. Check `1.0` and `1e0` separately. Python decodes them as floats and strict Int64 validation must report `type_mismatch`. The Node reviver must reject both tokens.

For validation and normalization use batches of up to 4,096 records and materialize the complete typed result on successful normalization. For filtering, retain the original line bytes and validate groups of at most 50 records on both runtimes. Each fixture row can fail at most two bounds, so cap 100 covers every finding in a group. Require no local truncation. Reject each affected row once, forward the remaining original lines to the same sink and continue through EOF. Rebase positions, add exact counts and retain only the first 100 global details across calls. Include all grouping, report aggregation and output work in timing.
