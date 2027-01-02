# licanius.csv

**Validate UTF-8 CSV as you read it.** Give the next step in your pipeline a binary stream containing the original header and only the records that pass your schema. Quotes, column order and line endings stay intact, even when you check a field as an integer or date.

## Install

```sh
python -m pip install --only-binary=:all: "licanius.csv==0.21.0"
```

The standalone package includes the native Rust reader and installs the matching `licanius.api` dependency. The examples below run in order with just those packages. If you already use `import licanius as lc`, install `licanius[csv]==0.21.0` and use `lc.csv.read` in place of `csv_reader.read`.

## Filter orders as they arrive

Two orders fail. Order 2 has a zero quantity and a negative price. Order 4 has a zero quantity. The stream passes orders 1 and 3 through unchanged.

```python
import licanius.api as lc
import licanius.csv as csv_reader


class Order(lc.ValidationModel):
    order_id: int
    quantity: lc.PositiveInt
    price_cents: lc.NonNegativeInt


data = (
    b'order_id,quantity,price_cents\r\n'
    b'1,"2",100\r\n'
    b'2,0,-1\r\n'
    b'3,1,0\r\n'
    b'4,0,25'
)
reader = csv_reader.read(data)
with reader.open_valid_csv(Order, coerce=True) as stream:
    accepted = stream.read()
    assert stream.rows_skipped == 2
    assert stream.report.rows_examined == 4
    assert stream.report.error_count == 3

assert accepted == b'order_id,quantity,price_cents\r\n1,"2",100\r\n3,1,0\r\n'
```

The report describes the **whole input**. One row can fail several checks, so three issues here mean two skipped rows. Read through the last record, even if it fails. Both `report` and `rows_skipped` stay `None` if you close the stream early or a read fails.

## Inspect failures without collecting rows

Present, non-null cells start as text. Strict validation flags all 12 cells in this integer model. Pass `coerce=True` to check conversions and apply the numeric rules. Limit the details you keep without losing the exact count.

```python
assert reader.validate(Order).error_count == 12

options = lc.ValidationOptions(max_errors=1, summarize=True)
report = reader.validate(Order, coerce=True, options=options)
assert report.error_count == 3 and report.truncated
issue = report.errors[0]
assert (issue.row, issue.field, issue.code) == (1, "quantity", "lower_bound")
assert {item.field: item.count for item in report.failure_summary} == {
    "quantity": 2,
    "price_cents": 1,
}
```

Row indices start at zero after the header. A quoted field can span multiple lines and still belong to one record.

## Get typed Python rows

Use `normalize` when you need a list of dictionaries and every row must pass. The original input fails. The filtered bytes from the first example produce two dictionaries with integer values.

```python
report, rows = reader.normalize(Order, coerce=True)
assert not report.valid and rows is None

report, rows = csv_reader.read(accepted).normalize(Order, coerce=True)
report.raise_for_errors()
assert rows == [
    {"order_id": 1, "quantity": 2, "price_cents": 100},
    {"order_id": 3, "quantity": 1, "price_cents": 0},
]
```

## Filter a file in blocks

For large inputs, pass a path and copy in blocks. An unbounded `read()` like the one in the small example above collects the entire filtered CSV in memory. This function writes to a temporary file beside the destination and replaces the destination only after the stream finishes successfully.

```python
from pathlib import Path
from shutil import copyfileobj
from tempfile import TemporaryDirectory


def filter_orders(source, destination):
    destination = Path(destination)
    reader = csv_reader.read(source)
    with TemporaryDirectory(dir=destination.parent) as directory:
        pending = Path(directory) / "orders.csv"
        with reader.open_valid_csv(Order, coerce=True) as stream:
            with pending.open("wb") as output:
                copyfileobj(stream, output, length=64 * 1024)
            skipped = stream.rows_skipped
        pending.replace(destination)
    return skipped
```

Call `filter_orders("orders.csv", "accepted.csv")` with distinct paths. A header mismatch raises `lc.SchemaMismatchError` before any output. Invalid UTF-8 or a malformed quote raises `lc.CsvDocumentError`, possibly after earlier records have been written. In either case the destination stays untouched.

## Use the stream with other packages

**Both byte filters preserve ignored columns.** If a file contains private notes and the model ignores them, those notes still reach the CSV consumer. Use `reader.open_valid_rows(Order, coerce=True)` to stream dictionaries containing only the model’s active fields.

Pass the open stream directly to a CSV consumer inside the `with` block. Each consumer parses the accepted bytes and chooses its own types. The linked examples use the same four orders.

| Task | Example |
|---|---|
| Read a DataFrame or iterate over chunks | [pandas](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/CSV_RECORDS/#read-with-pandas) |
| Process one record batch at a time | [PyArrow](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/CSV_RECORDS/#stream-batches-with-pyarrow) |
| Build a Polars DataFrame | [Polars](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/CSV_RECORDS/#read-with-polars) |
| Run SQL over the passing orders | [DuckDB](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/CSV_RECORDS/#query-with-duckdb) |
| Load PostgreSQL with `COPY FROM STDIN` | [Psycopg 3](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/CSV_RECORDS/#copy-into-postgresql-with-psycopg) |

## Input and limits

- Pass a file path or `bytes` for repeated scans. An iterable of `bytes` chunks supports one pass. Chunks can split records or UTF-8 characters.
- By default, input is UTF-8 without a BOM and records end in LF or CRLF. Pass `allow_utf8_bom=True` to ignore one leading BOM and `allow_bare_cr=True` to accept a lone CR as a record ending.
- For headerless input, supply column names with `header=` to validate, normalize or stream typed rows, events, rejected rows and batches. The byte streams `open_valid_csv` and `open_invalid_csv` require a header in the source.
- Set `delimiter=";"` for semicolon-separated files. With `null_tokens=("", "NA")`, an unquoted `NA` becomes null and `"NA"` remains text.
- The default limits are 65,536 bytes per record including its terminator and 4,096 fields per record. Both apply to the header. Normalization also defaults to 1,000,000 data rows.

[CSV guide](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/CSV_RECORDS/) · [Supported types](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/CSV_RECORDS/#types-and-conversion) · [Memory and limits](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/RESOURCES/#csv-streams) · [Python API](https://licanius.readthedocs.io/en/v0.21.0/docs/API/#csv-reader)
