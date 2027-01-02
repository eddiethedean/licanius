<a id="validate-records-from-csv"></a>
# Validate and filter CSV

[Install the CSV extra](INSTALL.md#native-csv) for `import licanius as lc`. With [standalone `licanius.csv`](INSTALL.md#standalone-adapters), use `import licanius.api as lc` in the native CSV examples. The same `lc.csv` calls work with either installation. The [Node.js example](NODE.md#csv) uses the same input and checks.

## Choose the output

| What you need | Python | Node.js |
|---|---|---|
| [Suggest a dialect or preview a prefix](#inspect-a-file) | `lc.csv.sniff`, `lc.csv.preview` | `lc.csv.sniff`, `lc.csv.preview` |
| Decoded strings in file order, including uneven rows | `lc.csv.open_rows` | `lc.csv.openRows` |
| [Count findings without building output rows](#check-four-orders) | `validate` | `validateCsv` |
| All typed rows, only if the whole file passes | `normalize` | `normalizeCsv` |
| [Accepted typed rows](#stream-typed-orders), individually or in batches | `open_valid_rows`, `open_valid_batches` | `openValidCsvRows`, `openValidCsvBatches` |
| [One decision per checked record](#route-accepted-and-rejected-orders) | `open_csv_events` | `openCsvEvents` |
| Rejections with locations and diagnostics | `open_invalid_rows` | `openInvalidCsvRows` |
| [Original CSV bytes](#use-the-accepted-records) for one outcome | `open_valid_csv`, `open_invalid_csv` | `openValidCsv`, `openInvalidCsv` |

The first two rows need no model and perform no schema validation. For the remaining rows, call the method on a Python reader or a Node model or compiled plan. Use events if you need both outcomes from a one-pass upload. Opening two filters would require reading the source twice.

[Migrate from Python csv or csv-parse](MIGRATIONS.md#switch-csv-parsers) · [Import a vendor export](#import-a-vendor-export) · [Poll progress and stop early](#poll-progress-and-stop-early) · [Budget for rejection details](#budget-for-rejection-details)

### Compare performance for the same output

Time the work your application needs. For a report, include validation and final counts. For a DataFrame, include parsing the forwarded bytes and building the frame. For a stream, measure both first delivery and the time to drain the entire input through your destination.

The [local million-row benchmarks](../BENCHMARKS.md#csv-validation-and-filtering) separate these costs. For example, with 500,000 rejections, [draining rejected bytes](../phases/csv-reader.md#import-and-routing-measurements) took 136 ms in Python and 140 ms in Node. Iterating rejections with diagnostics, locations and original bytes took 1.725 s and 2.273 s respectively. These development-build measurements exclude disk writes. A [slow destination](NODE.md#send-csv-to-a-slow-destination) can change elapsed time substantially.

## Check four orders

Two orders fail. The second has both a quantity and a price problem, and the fourth has a quantity problem. Strict validation flags all 12 integer cells because they arrive as text. With conversion enabled, a sample of one still gives **three findings and two skipped records**. The stream keeps the quotes around the first quantity and the original CRLF endings.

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

Replace `data` with a path such as `"orders.csv"` to reopen the file on each pass. Exact `bytes` also support repeated passes. An iterable of exact `bytes` chunks is single-use. Recreate it for a second operation. Keep caller-owned file handles open during consumption and close them yourself.

Read to EOF, including any rejected tail. A completed report describes **all** input records, so it can be invalid even when the filtered file contains only valid records. A detail cap of zero still gives exact counts. For atomic file delivery, write to a temporary destination and publish it only after successful completion.

## Stream typed orders

Use the four orders above without their header. Pass the names in source order. `read_file` starts at the current position of a binary file or upload, makes bounded `read(size)` calls and leaves the handle open.

~~~python
from io import BytesIO

with BytesIO(b"".join(records)) as upload:
    orders = lc.csv.read_file(upload, header=["order_id", "quantity", "price_cents"])
    with orders.open_valid_rows(Order, coerce=True) as rows:
        units = sum(row["quantity"] for row in rows)
        assert units == 3
        assert rows.report.error_count == 3
        assert rows.rows_skipped == 2
    assert not upload.closed
~~~

Each dictionary belongs to the caller. For alias keys use `names="alias"`. The per-row output budget resets for each accepted record. Inspect support and workspace with `operation="filter_rows"`. If downstream work needs all rows to succeed before it starts, use `normalize`.

### Poll progress and stop early

By default `open_valid_rows` yields dictionaries. With `include_source_position=True` it yields accepted `CsvEvent` objects. Use `event.row` for the dictionary. The example checks progress at each delivery and stops when it notices a rejection. For a large file, poll less frequently.

```python
import licanius as lc


class Order(lc.ValidationModel):
    id: int


data = b"id\n1\noops\n3\n4\n"
with lc.csv.read(data).open_valid_rows(
    Order, coerce=True, include_source_position=True
) as rows:
    for event in rows:
        progress = rows.progress
        if progress.rows_rejected:
            assert event.row["id"] == 3 and event.row_index == 2
            assert data[event.start:event.end] == b"3\n"
            assert progress.rows_examined == 3
            break

assert rows.report is None and rows.rows_rejected is None
```

The bad ID produces no accepted row, so this loop sees the rejection when ID 3 arrives. Use [events](#route-accepted-and-rejected-orders) to react to the rejection itself. Leaving the `with` block closes the stream. Outside a context manager, call `rows.close()` in `finally`. The snapshot remains provisional and the last delivered row stays usable. [Node cancellation](NODE.md#poll-progress-and-stop-early)

## Route accepted and rejected orders

Use events when the source can only be read once. This example keeps order IDs and the locations of rejected records. In a larger import, send each event to its destination before requesting the next one.

```python
from typing import Annotated
import licanius as lc


class Order(lc.ValidationModel):
    id: int
    quantity: Annotated[int, lc.Ge(1)]


data = b"id,quantity\n1,2\n2,0\n"
accepted, rejected = [], []
with lc.csv.read(data).open_csv_events(Order, coerce=True) as events:
    for event in events:
        if event.kind == "accepted":
            accepted.append(event.row["id"])
        else:
            rejected.append((event.row_index, event.start, event.end, event.errors[0].field))
    assert events.rows_accepted == events.rows_rejected == 1

assert accepted == [1]
assert rejected == [(1, 16, 20, "quantity")]
```

For just the accepted rows and their locations, pass `include_source_position=True` to `open_valid_rows` or `includeSourcePosition: true` to `openValidCsvRows`. Row streams accept supplied names. Set `names="alias"` or `names: 'alias'` for alias keys.

An accepted event wraps the typed object in `row`. Each rejection has an exact `error_count` / `errorCount`, sampled `errors` and a `truncated` flag. Set `max_row_errors` / `maxRowErrors` to change the per-rejection sample (default 1, zero for counts alone). The global report cap is independent. Only events and rejection iterators accept `include_raw=True` / `includeRaw: true`. This adds an owned copy in `raw_bytes` / `rawBytes` which may contain sensitive input.

`row_index` / `rowIndex` counts data records from zero. Byte offsets `[start, end)` include the terminator and exclude the leading BOM. Skipped input still contributes to offsets. Node returns BigInt positions and counts. Poll `progress` for immutable provisional counts through the last complete record, including `bytes_processed` / `bytesProcessed` and `rows_examined` / `rowsExamined`. Read to exhaustion for final `report`, `rows_accepted` / `rowsAccepted` and `rows_rejected` / `rowsRejected`. The existing `rows_skipped` / `rowsSkipped` counts validation rejections. Syntax, encoding, header, producer and budget failures terminate the pass. Closing early leaves the report unavailable.

A batch is an owned list or array. The reader flushes at `batch_rows` / `batchRows` accepted records or before exceeding `max_batch_output_bytes` / `maxBatchOutputBytes` (default 256 MiB). A single row must fit its own budget and an empty batch. Allow for a pending row while consuming the previous batch. Discard uncommitted work on late failure when your destination needs atomicity.

### Budget for rejection details

This pass keeps two details per rejection and zero details in the final report. Pass the same caps to inspection and execution. Raising the local cap after estimating can cause a `MemoryBudgetError` before the first read.

```python
import licanius as lc


class Order(lc.ValidationModel):
    quantity: lc.PositiveInt
    price: lc.NonNegativeInt


reader = lc.csv.read(b"quantity,price\n0,-1\n")
settings = dict(coerce=True, max_row_errors=2)
options = lc.ValidationOptions(max_errors=0)
estimate = reader.estimate_workspace(Order, operation="events", options=options, **settings)
assert isinstance(estimate, lc.WorkspaceEstimate) and estimate.required_bytes is not None
budget = lc.ValidationOptions(max_errors=0, max_workspace_bytes=estimate.required_bytes)
with reader.open_csv_events(Order, options=budget, **settings) as events:
    rejection, = events
    assert len(rejection.errors) == 2
    assert events.report.error_count == 2 and not events.report.errors
    assert events.report.workspace.managed_bytes == estimate.required_bytes
```

Use `operation="invalid_rows"` for `open_invalid_rows`. An embedded JSON decoder can make the estimate unknown. Budget separately for retained rows and downstream buffers. [Node example](NODE.md#budget-for-rejection-details) · [Managed workspace](RESOURCES.md#csv-streams)

### Save the rejected records

For a quarantine file, the rejected byte stream avoids building a diagnostic object for each failed row. Both byte filters require a source header and preserve its original spelling, allowed BOM, quotes and record endings. Neither forwards skipped comments, preambles or skipped blank records. A block can split a record or even a UTF-8 character. Copy blocks as bytes.

```python
from io import BytesIO
from shutil import copyfileobj
import licanius as lc


class Reading(lc.ValidationModel):
    percent: lc.UInt8


source = lc.csv.read(b'percent\r\n42\r\n"256"\r\n7\r\noops')
destination = BytesIO()
with source.open_invalid_csv(Reading, coerce=True) as rejected:
    copyfileobj(rejected, destination, length=64 * 1024)
    assert rejected.rows_rejected == 2
    assert rejected.report.rows_examined == 4

assert destination.getvalue() == b'percent\r\n"256"\r\noops'
```

The example keeps a tiny result in memory. For a large file, pass an open binary destination instead. On Node use a [pipeline with backpressure](NODE.md#send-csv-to-a-slow-destination). A failed write or a later CSV error can leave partial bytes at the destination.

## Inspect a file

```python
import licanius as lc

data = b"code\tunits\n001\t2\n002\t\n"
suggestion = lc.csv.sniff(data[:65536])
assert not suggestion.inconclusive and suggestion.delimiter == "\t"
assert lc.csv.preview(data, rows=1, **lc.csv.TSV).rows == [["code", "units"]]
prefix = lc.csv.preview(data, rows=1, header=True, **lc.csv.TSV)
assert prefix.header == ["code", "units"] and prefix.rows == [["001", "2"]]
with lc.csv.open_rows(data, header=True, **lc.csv.TSV) as rows:
    assert list(rows) == [["001", "2"], ["002", ""]]
```

Both bindings expose immutable `lc.csv.CSV` and `lc.csv.TSV` settings. `sniff(sample)` accepts only a UTF-8 byte sample of at most 64 KiB. Pass exact `bytes` in Python or a fixed, unshared `Buffer` or `Uint8Array` in [Node](NODE.md#inspect-a-csv-prefix). Read the sample yourself. The function takes no path, stream or settings.

It compares comma, tab, semicolon and pipe using at least two complete, terminated records of consistent multi-field width. Tied delimiters or insufficient evidence are inconclusive. A trailing fragment is ignored. The suggestion includes `records` and candidate delimiters. An unknown quote character (`None` or `null`) can mean several conventions fit. Passing that value as a setting would disable quoting. Select settings explicitly. The suggestion never chooses a header or infers types.

Positional reads include the first row by default and keep uneven widths. Set `header=True` / `header: true` to separate names. Use lexical settings only. The iterator exposes its latest `location`, and preview returns `locations` for all returned rows. Python uses tuples of index, start and end. Node uses objects. Preview stops at the requested count without probing for excess. Its `eof` flag means exhaustion was observed. A zero-row preview reads nothing. Preview consumes the source, including possible buffered lookahead. Reopen or replay the input for validation. The preview output ceiling defaults to 256 MiB. An explicit row ceiling must cover the requested count and still counts skipped data records.

## Import a vendor export

This supplier uses a semicolon delimiter, a comment before the header, a units row and a comma decimal point. Trim the header before mapping `Total EUR` to `amount`. Apply null tokens only to `note` so the unquoted `NA` becomes null and the quoted `"NA"` stays text. [Same file in Node](NODE.md#import-a-vendor-export)

```python
from decimal import Decimal
from typing import Annotated
import licanius as lc


class Sale(lc.ValidationModel):
    active: bool
    amount: Annotated[Decimal, lc.Decimal(precision=10, scale=2)]
    note: str | None


data = (
    b"# weekly sales\nactive; Total EUR ;note\nflag;EUR;text\n"
    b"Y;1.234,50; NA \n"
    b'N;9,00;"NA"\n'
)
reader = lc.csv.read(
    data, delimiter=";", comment="#", skip_rows_after_header=1,
    header_trim=True, header_map={"Total EUR": "amount"}, trim="both",
    column_null_tokens={"note": ["NA"]},
    column_formats={
        "active": {"true_values": ["Y"], "false_values": ["N"]},
        "amount": {"decimal_point": ",", "thousands": "."},
    },
)
report, sales = reader.normalize(Sale, coerce=True)
report.raise_for_errors()
assert sales == [
    {"active": True, "amount": Decimal("1234.50"), "note": None},
    {"active": False, "amount": Decimal("9.00"), "note": "NA"},
]
assert report.rows_examined == 3
```

The units row counts toward the three examined records. The comment before the header does not. Normalization returns two sales. Byte filters would preserve the supplier's original header and selected record spellings.

## Read gzip input

Decompress before reading. Locations refer to the decompressed UTF-8 bytes. Python leaves binary handles open for the caller.

```python
import gzip
from io import BytesIO
import licanius as lc


class Item(lc.ValidationModel):
    id: int


compressed = gzip.compress(b"id\n1\n")
with gzip.open(BytesIO(compressed), "rb") as handle:
    with lc.csv.read_file(handle).open_valid_batches(Item, coerce=True, batch_rows=10) as batches:
        assert list(batches) == [[{"id": 1}]]
```

```js
import { Readable } from 'node:stream'
import { gzipSync, createGunzip } from 'node:zlib'
import { lc } from 'licanius'

const compressed = gzipSync('id\n1\n')
const input = Readable.from([compressed]).pipe(createGunzip())
const item = lc.object({ id: lc.int64() })
for await (const batch of item.openValidCsvBatches(input, { coerce: true, batchRows: 10 })) {
  console.log(batch[0].id)
}
```

## Use the accepted records

**Byte filters preserve ignored columns.** In this example, the accepted CSV still contains the private note. The rejected byte stream and optional raw event bytes also preserve complete records. To export a subset of fields, use [typed rows](#stream-typed-orders) and write only the fields the destination needs.

```python
import licanius as lc


class PublicOrder(lc.ValidationModel, extra="ignore"):
    id: str


source = lc.csv.read(b"id,note\n1,private\n")
with source.open_valid_csv(PublicOrder) as stream:
    assert stream.read() == b"id,note\n1,private\n"

with source.open_valid_rows(PublicOrder) as rows:
    assert list(rows) == [{"id": "1"}]
```

Run [Check four orders](#check-four-orders) first to define `Order` and `data`. Each example opens a fresh stream and reads orders 1 and 3. Install only the consumer you need.

| Goal | Consumer | Install |
|---|---|---|
| Build a DataFrame or iterate over chunks | [pandas](#read-with-pandas) | `python -m pip install pandas` |
| Process one record batch at a time | [PyArrow](#stream-batches-with-pyarrow) | `python -m pip install pyarrow` |
| Build a Polars DataFrame | [Polars](#read-with-polars) | `python -m pip install polars` |
| Query the accepted orders with SQL | [DuckDB](#query-with-duckdb) | `python -m pip install duckdb fsspec` |
| Load a PostgreSQL table in blocks | [Psycopg 3](#copy-into-postgresql-with-psycopg) | `python -m pip install "psycopg[binary]"` |

The stream contains the original CSV bytes. Each consumer parses them again and chooses its own types. Match the source delimiter, quoting and null conventions. Direct reads with Polars and DuckDB can buffer the entire filtered CSV. For incremental processing, use PyArrow batches or Psycopg blocks.

### Read with pandas

~~~python
import pandas as pd

with lc.csv.read(data).open_valid_csv(Order, coerce=True) as source:
    frame = pd.read_csv(source, engine="c", na_filter=False, skip_blank_lines=False)
    assert frame["order_id"].tolist() == [1, 3]
    assert source.rows_skipped == 2
~~~

For large files, pass `chunksize=10000` and consume every chunk within the context manager. Avoid an unbounded `read()` when you need bounded output memory. A consumer that stops early cannot rely on final totals.

### Stream batches with PyArrow

Use [`open_csv`](https://arrow.apache.org/docs/python/generated/pyarrow.csv.open_csv.html) to total the quantity without collecting a table. Specify the column types up front and allow quoted fields to span lines.

~~~python
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.csv as pacsv

types = {name: pa.int64() for name in ("order_id", "quantity", "price_cents")}
with lc.csv.read(data).open_valid_csv(Order, coerce=True) as source:
    batches = pacsv.open_csv(
        source,
        parse_options=pacsv.ParseOptions(newlines_in_values=True),
        convert_options=pacsv.ConvertOptions(column_types=types),
    )
    orders = units = 0
    for batch in batches:
        orders += batch.num_rows
        units += pc.sum(batch.column("quantity")).as_py()
    assert (orders, units) == (2, 3)
    assert source.rows_skipped == 2
~~~

### Read with Polars

Pass the stream directly to [`read_csv`](https://docs.pola.rs/api/python/stable/reference/api/polars.read_csv.html). The quoted quantity in order 1 becomes an integer in the DataFrame.

~~~python
import polars as pl

with lc.csv.read(data).open_valid_csv(Order, coerce=True) as source:
    frame = pl.read_csv(source)
    assert frame.select("order_id", "quantity").rows() == [(1, 2), (3, 1)]
    assert source.rows_skipped == 2
~~~

### Query with DuckDB

DuckDB uses `fsspec` for file-like input. Fetch the query result while the stream is open. Both accepted orders contribute to the count, including the one with a zero price.

~~~python
import duckdb

with duckdb.connect() as db, lc.csv.read(data).open_valid_csv(Order, coerce=True) as source:
    db.read_csv(source, header=True).create_view("orders")
    result = db.sql("SELECT count(*), sum(quantity * price_cents) FROM orders").fetchall()
    assert result == [(2, 200)]
    assert source.rows_skipped == 2
~~~

### Copy into PostgreSQL with Psycopg

Configure `PGHOST`, `PGDATABASE` and `PGUSER` for a PostgreSQL 16 test database where you can create temporary tables. Psycopg uses your PostgreSQL connection settings. The table disappears when the connection closes.

Licanius binds fields by name and preserves source order. PostgreSQL loads fields by position, so [`HEADER MATCH`](https://www.postgresql.org/docs/16/sql-copy.html) checks the names and order before inserting. Use [`Copy.write()`](https://www.psycopg.org/psycopg3/docs/basic/copy.html#copying-block-by-block) to send the original bytes in blocks. A block can end in the middle of a record.

~~~python
import psycopg


def copy_orders(conn, data):
    with conn.transaction(), conn.cursor() as cur:
        with lc.csv.read(data).open_valid_csv(Order, coerce=True) as source:
            with cur.copy("COPY orders FROM STDIN WITH (FORMAT CSV, HEADER MATCH)") as copy:
                while block := source.read(64 * 1024):
                    copy.write(block)
            return source.rows_skipped


with psycopg.connect() as conn:
    conn.execute("CREATE TEMP TABLE orders (order_id bigint, quantity bigint, price_cents bigint)")
    skipped = copy_orders(conn, data)
    rows = conn.execute("SELECT * FROM orders ORDER BY order_id").fetchall()
    assert rows == [(1, 2, 100), (3, 1, 0)]
    assert skipped == 2
~~~

The two rejected orders never reach PostgreSQL. If a later record has malformed CSV or the database rejects a value, let the exception leave the transaction block so PostgreSQL rolls back the load.

## Dialect and limits

| Python setting | Node option | Default and meaning |
|---|---|---|
| `header` | `header` | Read names from the first record. Alternatively supply a nonempty sequence of names (an array on Node) for validation, normalization or checked row streams. Both byte filters need a source header. |
| `delimiter` | `delimiter` | Comma. Choose one ASCII character. |
| `quotechar` | `quoteChar` | Double quote. Set `None` or `null` to read quotes as data. |
| `escapechar` | `escapeChar` | Disabled. An escape makes the next character literal inside or outside quotes, including a CRLF pair. |
| `doublequote` | `doubleQuote` | Enabled. Double a quote to include it inside a quoted cell. Disable this when the producer uses escapes exclusively. |
| `skipinitialspace` | `skipInitialSpace` | Disabled. Skip ASCII spaces at the start of each field before quote recognition. |
| `allow_bare_cr` | `allowBareCR` | Disabled. Accept a lone CR as a record terminator. |
| `allow_utf8_bom` | `allowUtf8Bom` | Disabled. Ignore one leading UTF-8 BOM during decoding. The original-byte stream preserves it. |
| `skip_blank_lines` | `skipBlankLines` | Disabled. Omit data records containing only a terminator. Always read the first record when a header is required. |
| `max_field_bytes` | `maxFieldBytes` | Optional positive raw field limit including quotes, escapes and skipped spaces. Excludes separators, record terminators and the leading BOM. |
| `null_tokens` | `nullTokens` | No tokens. Supply a sequence of strings. Only unquoted data cells match exactly, after any explicit CSV trimming. |
| `comment` | `comment` | Disabled. A distinct ASCII marker at the very start of a record skips that physical line. Quoted and inline markers are data. |
| `skip_rows` | `skipRows` | Skip zero or more complete non-comment records before the header or supplied-name data. Blank records count. |
| `max_preamble_bytes` | `maxPreambleBytes` | 1 MiB for skipped input before the header. With supplied names the preamble ends after the requested skips. |
| `skip_rows_after_header` | `skipRowsAfterHeader` | Skip zero or more non-comment records immediately after a required source header, including blanks. A short skip quota fails. |
| `trim` | `trim` | `none` by default. Choose `left`, `right` or `both` to remove ASCII spaces and tabs from unquoted data. Quote recognition stays unchanged. |
| `header_trim`, `header_map` | `headerTrim`, `headerMap` | Optionally strip ASCII spaces and tabs, then rename source names before alias binding. Keys must exist and results must be unique. |
| `column_null_tokens` | `columnNullTokens` | Override the null tokens per declared field. An empty list disables matching for that field. |
| `column_formats` | `columnFormats` | Select [explicit scalar spellings](#scalar-spellings) by declared field name. Requires conversion. |
| `max_record_bytes` | `maxRecordBytes` | 65,536 raw bytes including quotes, delimiters and terminator, also for the header. |
| `max_fields` | `maxFields` | 4,096 cells including empty and ignored cells. Also limits supplied names. |
| `chunk_bytes` | `chunkBytes` | 65,536 bytes per file read or scanner window. Caller chunks can be larger. |
| `max_rows` | `maxRows` | Normalization defaults to 1,000,000 data records. Set an explicit limit to count accepted and rejected records together. Headers never count. |

Choose distinct ASCII delimiter, quote and escape characters. CR and LF are reserved. A space cannot serve as a control when initial spaces are skipped. Use the same dialect in the downstream parser when forwarding bytes. Some consumers cannot represent every combination.

After the header, count comments, requested skips and skipped blanks in that order toward `max_rows` and examined rows, preserving source indices. On checked streams, track them as `comments_skipped` / `commentsSkipped`, `rows_skipped_after_header` / `rowsSkippedAfterHeader` and `blank_rows_skipped` / `blankRowsSkipped` separately from validation rejections. Whitespace, quoted empty fields and delimiters are data. Read to clean exhaustion for all counts.

The defaults require UTF-8 without a BOM and LF or CRLF endings. The final terminator is optional. Quote a cell at its start to include delimiters or newlines. Double an internal quote. A blank record is one empty cell. With `null_tokens=("", "NA")`, an unquoted `NA` becomes null, `"NA"` stays text and `""` stays the empty string. Quoted numbers still require conversion.

### Scalar spellings

Use `coerce=True` / `coerce: true` and a mapping such as `column_formats={"price": {"decimal_point": ",", "thousands": "."}}` or `columnFormats: { price: { decimalPoint: ',', thousands: '.' } }`. Use a compatible delimiter or quote the cell. Null matching happens first. These settings belong to the reader and leave the model contract unchanged.

- Custom Boolean spellings require two nonempty lists, `true_values` / `trueValues` and `false_values` / `falseValues`. Each token may contain at most 128 Unicode code points. Repeating a token within a list or using it in both lists is invalid. Matching is exact and replaces the default spellings.
- Numeric fields accept a decimal point of period or comma, and a distinct optional `thousands` separator of period, comma, space, apostrophe or underscore. Grouping requires one to three digits followed by groups of three. At scale 2, `1.234,50` represents 123450 unscaled units and `12.34,50` fails.
- For dates set `pattern` to `YYYY-MM-DD`, `DD/MM/YYYY` or `MM/DD/YYYY`. For timestamps append a space or `T`, then `HH:mm:ss`, optionally a period and one to nine `S` digits, and a literal `Z` for UTC. For example, `DD/MM/YYYY HH:mm:ss.SSSZ` requires exactly three fractional digits. Existing calendar, precision and range checks still apply.

## Types and conversion

Strict mode accepts non-null cells as strings. Enable `coerce=True` in Python or `coerce: true` in Node to check other supported scalars. Filtering uses the converted value for the decision and forwards the original bytes. [Token grammar](COERCION.md#text-grammar) · [Exact values in Node](../NODE_API.md#exact-values-and-storage)

| Target | Converted Python value | Converted Node value |
|---|---|---|
| UTF-8 text | Unchanged `str` | String |
| Signed or unsigned integers at 8, 16, 32 or 64 bits | `int` in range | Number through 32 bits, BigInt at 64 bits |
| Boolean, Float32 or Float64 | `bool` or finite `float` | Boolean or finite Number. Float32 must narrow exactly. |
| Date32 | `date` in years 1–9999 | Frozen object with BigInt days |
| Naive or UTC timestamp in s, ms, us or ns | `datetime` with whole microseconds | Frozen object with BigInt ticks, unit and zone. The same precision restrictions apply. |
| Decimal with precision 1–76 and scale 0 through precision | Exact `Decimal` | Frozen object with BigInt coefficient and scale |

Aliases, projections, scalar constraints and row predicates apply. Use an explicit embedded JSON format for struct or list cells. Bind a top-level field with `formats={"items": lc.json.JsonFormat()}` or `.jsonFormat()` in Node. Malformed embedded JSON gives an `invalid_json` finding. Embedded decoders do not support summaries. Binary targets, other temporal types, Arrow storage declarations and ordered dataset rules are unsupported. Check support before acquiring a source.

## Handle failures

- Missing, duplicate and forbidden names produce a metadata report with zero data rows. Unexpected names do too unless the model ignores them. Checked streams raise a schema mismatch before delivering any output.
- A missing key in `header_map` / `headerMap` is a configuration error. For example, mapping `ID` to `id` requires a source column named `ID` after any header trimming. If the file already uses `id`, Python raises `InvalidOptionError` and Node throws `invalid_options` when reading the header. Check the spelling or remove the mapping.
- A short record gives `missing_field` for each absent **bound** cell, even when nullable. A long record gives one row-level `extra_field` for its entire unnamed suffix, even when the model ignores extra named columns. [Diagnostic examples](../API.md#csv-diagnostics)
- A malformed quote, dangling escape, invalid UTF-8 or empty input requiring a header aborts the pass. A leading BOM or bare CR outside quotes also aborts unless enabled. Python exposes `CsvDocumentError.byte_offset`. Node exposes `LicaniusError` with `code === 'invalid_csv'` and `byteOffset`. Offsets count source bytes from zero. An unterminated quote at EOF points to the input length.
- An explicit limit raises a limit error. A producer failure stops the scan. Do not treat either case as an invalid row to skip. [Resource accounting](RESOURCES.md#csv-streams) · [Troubleshooting](TROUBLESHOOTING.md#csv)

## Use an external CSV parser

Choose this recipe when you want the Python parser to control the dialect and reject uneven row widths before validation. This changes error handling and loses the distinction between quoted and unquoted null tokens.

Use Python's `csv.reader` to check the header and row widths before building dictionaries. A CSV reader returns strings that can go directly into declared `str` fields. For numeric and Boolean targets, choose strict validation for values you already converted, report-only coercion to check convertible text, or `lc.records.read(rows).normalize` to return normalized values. [Python-record install](INSTALL.md#python-records)

```python
import csv
from io import StringIO

import licanius as lc


class Reading(lc.ValidationModel):
    percent: lc.UInt8
    active: bool


def csv_records(source, expected_columns):
    reader = csv.reader(source, strict=True)
    header = next(reader, [])
    if len(header) != len(expected_columns) or set(header) != set(expected_columns):
        raise ValueError("CSV header must contain each expected column exactly once")

    for values in reader:
        if len(values) != len(header):
            raise ValueError(f"Wrong number of CSV fields in record ending at line {reader.line_num}")
        yield dict(zip(header, values, strict=True))


schema = Reading.compile()
columns = ("percent", "active")
csv_text = "percent,active\n25,true\n40,false\n"

strict = lc.records.read(csv_records(StringIO(csv_text), columns)).validate(schema, options=lc.ValidationOptions(summarize=True))
assert strict.error_count == 4
assert {group.code for group in strict.failure_summary} == {"type_mismatch"}

convertible = lc.records.read(csv_records(StringIO(csv_text), columns)).validate(schema, coerce=True, options=lc.ValidationOptions(max_errors=0))
assert convertible.valid and convertible.rows_examined == 2

rows = list(csv_records(StringIO(csv_text), columns))
report, normalized = lc.records.read(rows).normalize(schema, coerce=True)
assert report.valid
assert normalized == [{"percent": 25, "active": True}, {"percent": 40, "active": False}]
assert rows[0] == {"percent": "25", "active": "true"}
print(strict.error_count, convertible.rows_examined, normalized)
```

Expected output:

```text
4 2 [{'percent': 25, 'active': True}, {'percent': 40, 'active': False}]
```

For a file, open it with `newline=""` and the appropriate encoding, then pass `csv_records(file, columns)` to `lc.records.read(rows).validate` inside the file's context manager. Give each validation pass a fresh reader. Set `columns` to the declared source names, including any `Alias` mappings. Header order may vary. The recipe checks the header even if there are no data rows. It rejects short and long records before building dictionaries, including short records with an omitted nullable field. Present empty fields remain text.

A parser or shape error raised during `lc.records.read(rows).validate` surfaces as `ProducerError` with the original exception as its cause. If you materialize the records yourself, handle the parser or shape error there. Invalid field values in well-shaped records produce report issues.

For large files, keep the report-only path streaming. When you need normalized data, pass a bounded list per call and account for the returned Python objects. If any record in that list is invalid, `lc.records.read(rows).normalize` returns a report and `None` for the normalized list. [Conversion rules and grammar](COERCION.md#conversion-rules) · [Workspace and limits](RESOURCES.md)
