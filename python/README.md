# Licanius for Python

Validate a batch of records, columns, CSV, JSON or Arrow data against one Python model. Licanius checks types and constraints in Rust and reports the exact number of failures. You choose how many examples to keep.

[Quickstart](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/QUICKSTART/#python-records) · [Python API](https://licanius.readthedocs.io/en/v0.21.0/docs/API/) · [Changelog](https://licanius.readthedocs.io/en/v0.21.0/CHANGELOG/)

[Licanius 0.21.0](https://github.com/eddiethedean/licanius/blob/main/docs/releases/0.21.0.md#publication) adds [native CSV validation, normalization and filtering](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/CSV_RECORDS/).

## Install

```sh
python -m pip install --only-binary=:all: "licanius==0.21.0"
```

The base package includes records and columns for standard CPython 3.11–3.14. See [supported platforms and installation options](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/INSTALL/#tested-compatibility).

## Find a bad value

An order needs an integer quantity of at least one. The second order supplies the string `"3"`. Strict validation flags it even though it looks like an integer.

```python
from typing import Annotated

import licanius as lc


class Order(lc.ValidationModel):
    order_id: int
    quantity: Annotated[int, lc.Ge(1)]


orders = [
    {"order_id": 101, "quantity": 2},
    {"order_id": 102, "quantity": "3"},
]
reader = lc.records.read(orders)
report = reader.validate(Order)

for issue in report.errors:
    print(issue.row, issue.render_path(), issue.code)
# 1 quantity type_mismatch
```

Rows start at zero. For a single dictionary, use `lc.records.read_one(order)`.

## Convert only when you choose

If the feed allows integer strings, reuse the reader and opt into [conversion](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/COERCION/). A successful normalization returns a fresh batch. If any value fails, the output is `None`.

```python
report, normalized = reader.normalize(Order, coerce=True)
report.raise_for_errors()
print(normalized[1])  # {'order_id': 102, 'quantity': 3}
assert orders[1]["quantity"] == "3"
```

## Count every failure with a small sample

Use the same model when the source already stores data by column. Here two quantities fail the bound. Keeping one example still gives the full count.

```python
columns = {"order_id": [101, 102, 103], "quantity": [2, 0, -1]}
options = lc.ValidationOptions(max_errors=1, summarize=True)
report = lc.columns.read(columns).validate(Order, options=options)

print(report.error_count, len(report.errors), report.truncated)  # 2 1 True
for failure in report.failure_summary:
    print(failure.field, failure.code, failure.count)
# quantity lower_bound 2
```

Check `report.status` to distinguish `valid`, `invalid` and `unsupported`. An unsupported request has no error count. See [reports and issues](https://licanius.readthedocs.io/en/v0.21.0/docs/API/#reports-and-issues).

## Read CSV, JSON and Arrow

| Input | Install with pip | Validate with the same model |
| --- | --- | --- |
| [CSV files or UTF-8 bytes](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/CSV_RECORDS/) | `"licanius[csv]==0.21.0"` | `lc.csv.read(data).validate(Order, coerce=True)` |
| [UTF-8 JSON array as bytes](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/JSON/) | `"licanius[json]==0.21.0"` | `lc.json.read(data).validate(Order)` |
| [PyArrow table or record batch](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/ARROW/) | `"licanius[arrow]==0.21.0"` | `lc.arrow.read(table).validate(Order)` |

Install all three extras with `python -m pip install --only-binary=:all: "licanius[arrow,json,csv]==0.21.0"`. Keep all Licanius distributions on the same version.

[Define nested models](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/QUICKSTART/#nested-records) · [Share a compiled contract](https://licanius.readthedocs.io/en/v0.21.0/docs/guide/CONTRACTS/) · [Report an issue](https://github.com/eddiethedean/licanius/issues)
