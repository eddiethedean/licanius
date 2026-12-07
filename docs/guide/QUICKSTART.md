# Start with Licanius 0.6.0

Compile one schema and reuse it to check batches. Choose the route that matches your existing data. Save your chosen example as `validate_readings.py` and run `python validate_readings.py` in the environment where you installed Licanius.

| Existing input | Start here | Install |
|---|---|---|
| Python dictionaries | [Python records](#python-records) | Licanius |
| Arrow table, batch, or stream | [Arrow tables](#arrow-tables) | Licanius and PyArrow for this example |
| UTF-8 bytes containing one array of flat objects | [Flat JSON](#flat-json) | Licanius |

[Install and compatibility](INSTALL.md) · [Supported inputs](INPUTS.md)

## Python records

Follow the [Python-record install steps](INSTALL.md#python-records). This path checks existing dictionaries and works on native Windows ARM64. The first value passes and the second falls below the declared bound.

```python
from typing import Annotated

import licanius as lc


class Reading(lc.ValidationModel):
    value: Annotated[lc.UInt64, lc.Ge(1)]


schema = Reading.compile()
rows = [{"value": 2}, {"value": 0}]
report = schema.validate_rows(rows, max_errors=1)
print(report.rows_examined, report.error_count, report.valid)
print(report.errors[0].row, report.errors[0].code)
```

Expected output:

```text
2 1 False
1 lower_bound
```

Use `validate_row` for one dictionary and `validate_rows` for a finite iterable. Supply every declared key, including nullable keys. [Validate CSV records](CSV_RECORDS.md) · [Opt into conversion](COERCION.md)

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

## Flat JSON

Follow the [Licanius-only install steps](INSTALL.md#python-records). Pass bytes containing one JSON array of flat records. This example applies the same lower bound as the dictionary and Arrow examples.

```python
from typing import Annotated

import licanius as lc


class Reading(lc.ValidationModel):
    value: Annotated[lc.UInt64, lc.Ge(1)]


schema = Reading.compile()
payload = b'[{"value": 2}, {"value": 0}]'
report = schema.validate_json(payload, max_errors=1)
print(report.rows_examined, report.error_count, report.valid)
print(report.errors[0].row, report.errors[0].code)
```

Expected output:

```text
2 1 False
1 lower_bound
```

A completed scan can report bad values. A malformed document raises `JsonDocumentError`. Use `Path("readings.json").read_bytes()` after applying your application's file-size policy. [Validate a file or normalize JSON](JSON.md) · [Handle document errors](JSON_DIAGNOSTICS.md)
