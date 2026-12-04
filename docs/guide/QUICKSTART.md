# Start with Licanius 0.4.0

Compile one schema and reuse it to check existing data. Licanius 0.4.0 supports fixed-width integers, floating-point values, and Booleans. Choose [Arrow tables](#arrow-tables) for columnar inputs or [Python records](#python-records) for dictionaries. [Install and compatibility](INSTALL.md) · [Supported types](SCHEMAS.md#supported-types)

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

Follow the [Python-record install steps](INSTALL.md#python-records). This path checks existing dictionaries and works on native Windows ARM64.

```python
from typing import Annotated

import licanius as lc


class Reading(lc.ValidationModel):
    value: Annotated[lc.UInt64, lc.Ge(1)]


schema = Reading.compile()
assert schema.validate_row({"value": 2}).valid

report = schema.validate_rows(iter([{"value": 2}, {"value": 0}]), max_errors=1)
print(report.rows_examined, report.error_count, report.valid)
print(report.errors[0].row, report.errors[0].code)
```

Expected output:

```text
2 1 False
1 lower_bound
```

Use `validate_row` for one dictionary and `validate_rows` for a finite iterable of dictionaries. Supply every declared key, including nullable keys. [Validate CSV records](CSV_RECORDS.md) · [Troubleshooting](TROUBLESHOOTING.md)
