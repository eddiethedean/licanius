# Start with Licanius

Compile one schema and reuse it to check existing data. Choose [Arrow tables](#arrow-tables) for columnar input, [Python records](#python-records) for dictionaries, or the [JSON guide](JSON.md) for UTF-8 bytes. The [nested order example](#nested-records) shows how the same declaration checks lists of records. [Install and compatibility](INSTALL.md) · [Supported types](SCHEMAS.md#supported-types)

## Arrow tables

Follow the [Arrow install steps](INSTALL.md#arrow-tables-batches-and-streams). This example checks a table with two readings. The first value passes, and the second falls below the declared bound.

```python
from typing import Annotated

import licanius as lc
import pyarrow as pa


class Reading(lc.ValidationModel):
    value: Annotated[lc.UInt64, lc.Ge(1)]


schema = Reading.compile()
table = pa.table({"value": pa.array([2, 0], type=pa.uint64())})
assert schema.check_schema(table.schema).valid
assert schema.validate_many(table.slice(0, 1)).valid

report = schema.validate_many(table, max_errors=1)
print(report.rows_examined, report.error_count, report.valid)
print(report.errors[0].row, report.errors[0].code)
```

Expected output:

```text
2 1 False
1 lower_bound
```

`check_schema` checks column names, order, and physical types. The validation call checks the values. Here `pa.uint64()` matches the `UInt64` declaration, and row indices start at zero. Use the same compiled schema for subsequent batches.

`error_count` is the exact issue total. `errors` contains the first `max_errors` details, and `truncated` tells you when that sample omits issues. Use `summarize=True` for exact field and code counts in `failure_summary`, including at a detail cap of zero. [Validate a Parquet file](PARQUET.md) · [Identify every invalid row](RESOURCES.md#identify-every-invalid-row)

## Python records

Follow the [Python-record install steps](INSTALL.md#python-records). This path checks existing dictionaries and works on native Windows ARM64. The example checks text length in UTF-8 bytes and a binary payload in octets.

```python
from typing import Annotated

import licanius as lc


class Event(lc.ValidationModel):
    label: Annotated[str, lc.MaxByteLength(4)]
    payload: Annotated[bytes, lc.ExactLength(2)]


schema = Event.compile()
assert schema.validate_row({"label": "é", "payload": b"ok"}).valid

rows = iter([
    {"label": "éé", "payload": b"ok"},
    {"label": "ééé", "payload": b"ok"},
])
report = schema.validate_rows(rows, max_errors=1)
print(report.rows_examined, report.error_count, report.valid)
print(report.errors[0].row, report.errors[0].code)
```

Expected output:

```text
2 1 False
1 max_byte_length
```

The second label contains three code points and six UTF-8 bytes. Use `MaxLength` when the limit is in code points. Use `validate_row` for one dictionary and `validate_rows` for a finite iterable. Supply every declared key, including nullable keys. [Text and binary rules](SCHEMAS.md#text-binary-and-membership) · [Validate CSV records](CSV_RECORDS.md) · [Troubleshooting](TROUBLESHOOTING.md)


## Nested records

Install the [Licanius 0.7.0 wheel](INSTALL.md#python-records) to run this example.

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
for report in (schema.validate_row(row), schema.validate_json(payload)):
    issue, = report.errors
    assert issue.row == 0 and issue.code == "lower_bound"
    assert issue.path == ("products", 1, "quantity")
    assert issue.render_path() == "products[1].quantity"
```

The row and list indices start at zero. Use `Column` to match an external key, and `T | None` to allow a present null. The same nested declaration accepts matching CPU Arrow batches. [Define nested schemas](SCHEMAS.md#nested-models-and-lists) · [Build a nested Arrow batch](ARROW.md#nested-structs-and-lists)
