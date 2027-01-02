<a name="start-with-licanius-0130"></a>
<a name="start-with-licanius-0140"></a>
<a name="start-with-licanius-0150"></a>
<a name="start-with-licanius-0160"></a>
<a name="start-with-licanius-0170"></a>
<a name="start-with-licanius-0180"></a>
<a name="start-with-licanius-0190"></a>
<a name="start-with-licanius-0200"></a>
# Start with Licanius 0.21.0

See the [0.21.0 installation instructions](../releases/0.21.0.md#install).

For CSV, [validate or filter a file](#csv) in either language. For tagged Arrow fields, try the [Python extension example](ARROW.md#canonical-extensions) or [Node buffer example](../NODE_API.md#direct-buffers-020).

## JavaScript and TypeScript

Start with [records](NODE.md#javascript), [TypeScript schemas](NODE.md#typescript), [columns and conversion](NODE.md#columns-and-conversion), [one-pass input](NODE.md#one-pass-records), [CSV](NODE.md#csv), [JSON](NODE.md#json) or [Arrow](NODE.md#arrow-tables-and-ipc). The [Node API](../NODE_API.md) validates strictly by default.

## Python

Declare one model and pass it to a reader for each batch. Choose the route that matches your existing data. Save your chosen example as `validate_readings.py` and run `python validate_readings.py` in the environment where you installed Licanius.

| Existing input | Start here | Install |
|---|---|---|
| UTF-8 CSV bytes, chunks or file path | [CSV](#csv) | `licanius[csv]` or `licanius.csv` |
| Python columns | [Python columns](#python-columns) | `licanius` or `licanius.columns` |
| Python dictionaries | [Python records](#python-records) | `licanius` |
| Arrow table, batch, or stream | [Arrow tables](#arrow-tables) | `licanius[arrow]` |
| Ordered Arrow events across batches | [Sequence gaps and group totals](DATASETS.md) | `licanius[arrow]` |
| Arrow columns stored as UTF-8, Large UTF-8 or UTF-8 views | [Explicit Arrow text conversion](ARROW.md#explicit-arrow-text-conversion) | `licanius[arrow]` |
| UTF-8 bytes containing one array of flat objects | [Flat JSON](#flat-json) | `licanius[json]` |
| Nested dictionaries and matching JSON | [Nested records](#nested-records) | `licanius[json]` |

[Install and compatibility](INSTALL.md) · [Supported inputs](INPUTS.md) · [Nested order example](#nested-records) · [Compare fields within a record or list item](PREDICATES.md) · [Timestamp and Decimal256 ledger](ARROW.md#validate-timestamps-and-decimals)

If you already have a compatible CPU Arrow producer, [install the Arrow adapter directly](INSTALL.md#use-a-direct-arrow-producer) to validate without PyArrow. Returning a typed table with `lc.arrow.read(source, text_sources=...).normalize(Model, coerce=True)` requires PyArrow. [Arrow text options](ARROW.md#explicit-arrow-text-conversion)

## Python records

Follow the [Python-record install steps](INSTALL.md#python-records). This path checks existing dictionaries and works on native Windows ARM64. The first value passes and the second falls below the declared bound.

```python
from typing import Annotated

import licanius as lc


class Reading(lc.ValidationModel):
    value: Annotated[lc.UInt64, lc.Ge(1)]


schema = Reading.compile()
rows = [{"value": 2}, {"value": 0}]
report = lc.records.read(rows).validate(schema, options=lc.ValidationOptions(max_errors=1))
print(report.rows_examined, report.error_count, report.valid)
print(report.errors[0].row, report.errors[0].code)
```

Expected output:

```text
2 1 False
1 lower_bound
```

Use `lc.records.read_one(row).validate` for one dictionary and `lc.records.read(rows).validate` for a finite iterable. Supply every declared key, including nullable keys. To add a sensor ID while keeping the same bound on `value`, [subclass `Reading`](SCHEMAS.md#share-fields-with-inheritance) and declare the new field.

[Opt into conversion](COERCION.md)

## CSV

[Install the CSV extra](INSTALL.md#native-csv). Read a file with `lc.csv.read("orders.csv")` or pass bytes directly. For a numeric model enable `coerce=True` to check the text. Use `validate` for counts, `normalize` for typed rows or `open_valid_csv` for original accepted records. Original-byte filters require a header in the source. For headerless data, supply names and [stream typed rows](CSV_RECORDS.md#stream-typed-orders).

[Check four orders in Python](CSV_RECORDS.md) · [Run the Node example](NODE.md#csv) · [Use pandas, PyArrow, Polars, DuckDB or Psycopg](CSV_RECORDS.md#use-the-accepted-records)

## Arrow tables

Follow the [Arrow install steps](INSTALL.md#arrow-tables-batches-and-streams). For view-backed strings, see [strict validation](ARROW.md#text-and-binary-columns) or [explicit conversion](ARROW.md#explicit-arrow-text-conversion). This example checks a table with two readings. The first value passes, and the second falls below the declared bound.

```python
from typing import Annotated

import licanius as lc
import pyarrow as pa


class Reading(lc.ValidationModel):
    value: Annotated[lc.UInt64, lc.Ge(1)]


schema = Reading.compile()
table = pa.table({"value": pa.array([2, 0], type=pa.uint64())})
assert lc.arrow.read(table).check_schema(schema, table.schema).valid
assert lc.arrow.read(table.slice(0, 1)).validate(schema).valid

report = lc.arrow.read(table).validate(schema, options=lc.ValidationOptions(max_errors=1))
print(report.rows_examined, report.error_count, report.valid)
print(report.errors[0].row, report.errors[0].code)
```

Expected output:

```text
2 1 False
1 lower_bound
```

`check_schema` checks column names, order, and physical types. The validation call checks the values. Here `pa.uint64()` matches the `UInt64` declaration, and row indices start at zero. Reuse this schema for independent batches. To check a sequence or reconcile totals across batches, pass one reader to a single call. [Check ordered Arrow datasets](DATASETS.md)

`error_count` is the exact issue total. `errors` contains the first `max_errors` details, and `truncated` tells you when that sample omits issues. Use `summarize=True` for exact field and code counts in `failure_summary`, including at a detail cap of zero. [Validate a Parquet file](PARQUET.md) · [Identify every invalid row](RESOURCES.md#identify-every-invalid-row)

## Flat JSON

Follow the [JSON install steps](INSTALL.md#raw-json). Pass bytes containing one JSON array of flat records. This example applies the same lower bound as the dictionary and Arrow examples.

```python
from typing import Annotated

import licanius as lc


class Reading(lc.ValidationModel):
    value: Annotated[lc.UInt64, lc.Ge(1)]


schema = Reading.compile()
payload = b'[{"value": 2}, {"value": 0}]'
report = lc.json.read(payload).validate(schema, options=lc.ValidationOptions(max_errors=1))
print(report.rows_examined, report.error_count, report.valid)
print(report.errors[0].row, report.errors[0].code)
```

Expected output:

```text
2 1 False
1 lower_bound
```

A completed scan can report bad values. A malformed document raises `JsonDocumentError`. Use `Path("readings.json").read_bytes()` after applying your application's file-size policy. [Validate a file or normalize JSON](JSON.md) · [Handle document errors](JSON_DIAGNOSTICS.md)

## Nested records

Install the [JSON extra](INSTALL.md#raw-json) to run both checks. It includes the records adapter.

Declare each product once, then reuse it as the item type of the order's list. This example checks matching Python and JSON records and locates a failure in the second product.

```python
from typing import Annotated

import licanius as lc


class Product(lc.ValidationModel):
    quantity: lc.PositiveInt


class Order(lc.ValidationModel):
    id: lc.UInt64
    products: Annotated[list[Product], lc.MinLength(1)]


schema = Order.compile()
row = {"id": 9007199254740993, "products": [{"quantity": 1}, {"quantity": 0}]}
payload = b'[{"id":9007199254740993,"products":[{"quantity":1},{"quantity":0}]}]'
for report in (lc.records.read_one(row).validate(schema), lc.json.read(payload).validate(schema)):
    issue, = report.errors
    assert issue.row == 0 and issue.code == "lower_bound"
    assert issue.path == ("products", 1, "quantity")
    assert issue.render_path() == "products[1].quantity"
```

The row and list indices start at zero. Use `Alias` to match an external key, and `T | None` to allow a present null. The same nested declaration accepts matching CPU Arrow batches. [Define nested schemas](SCHEMAS.md#nested-models-and-lists) · [Build a nested Arrow batch](ARROW.md#nested-structs-and-lists)

## Python columns

Install the columns adapter or the facade. Pass a built-in dict whose values are built-in lists or tuples of the same length. [Standalone installation](INSTALL.md#standalone-adapters) · [Columns guide](COLUMNS.md)

<!-- typecheck -->
```python
import licanius.api as api
import licanius.columns as columns

schema = api.compile_schema((api.RuntimeField("count", api.Int64().where(api.Gt(0))),))
artifact = api.export_contract(schema)
loaded = api.load_contract(artifact)
report, result = columns.read({"count": [1, 2]}).normalize(loaded)
assert report.valid and result == {"count": [1, 2]}
```
