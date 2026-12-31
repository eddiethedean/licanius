<a id="validate-records-from-csv"></a>
# Validate and filter CSV

[Install the CSV extra](INSTALL.md#native-csv) for `import licanius as lc`. For a [standalone install](INSTALL.md#standalone-adapters), import `licanius.api as lc` and `licanius.csv as csv_reader` and call `csv_reader.read`. The [Node.js example](NODE.md#csv) uses the same input and checks.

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

| Goal | Method | Failure behavior |
|---|---|---|
| Count problems without building rows | `validate` | Inspect the report even if `max_errors=0`. |
| Get typed rows in model order | `normalize` | An invalid or unsupported request returns no output. Exceptions discard provisional rows. |
| Give a consumer the original accepted bytes | `open_valid_csv` | Requires a source header. A late failure can follow earlier output. Final totals stay unavailable. |

Read to EOF, including any rejected tail. A completed report describes **all** input records, so it can be invalid even when the filtered file contains only valid records. For atomic file delivery, write to a temporary destination and publish it only after successful completion.

## Use the accepted records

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
| `header` | `header` | Read names from the first record. Alternatively supply a nonempty sequence of names (an array on Node) and treat the first record as data for validation or normalization. |
| `delimiter` | `delimiter` | Comma. Choose one ASCII character other than double quote, CR or LF. |
| `null_tokens` | `nullTokens` | No tokens. Supply a sequence of strings. Only unquoted data cells match exactly, before trimming. |
| `max_record_bytes` | `maxRecordBytes` | 65,536 raw bytes including quotes, delimiters and terminator, also for the header. |
| `max_fields` | `maxFields` | 4,096 cells including empty and ignored cells. Also limits supplied names. |
| `chunk_bytes` | `chunkBytes` | 65,536 bytes per file read or scanner window. Caller chunks can be larger. |
| `max_rows` | `maxRows` | Normalization defaults to 1,000,000 data records. Set an explicit limit to count accepted and rejected records together. Headers never count. |

Use UTF-8 without a BOM and LF or CRLF endings. The final terminator is optional. Quote a cell at its start to include delimiters or newlines. Double an internal quote. A blank record is one empty cell. With `null_tokens=("", "NA")`, an unquoted `NA` becomes null, `"NA"` stays text and `""` stays the empty string. Quoted numbers still require conversion.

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

- Missing, duplicate and forbidden names produce a metadata report with zero data rows. Unexpected names do too unless the model ignores them. A filter raises a schema mismatch before delivering the header. A missing cell in a short record gives `missing_field` even when nullable. A long record gives one `extra_field` for its unnamed suffix.
- A malformed quote, invalid UTF-8, BOM, bare CR outside quotes or empty input requiring a header aborts the pass. Python exposes `CsvDocumentError.byte_offset`. Node exposes `LicaniusError` with `code === 'invalid_csv'` and `byteOffset`. Offsets count source bytes from zero. An unterminated quote at EOF points to the input length.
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
