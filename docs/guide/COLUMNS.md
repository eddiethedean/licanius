# Validate Python columns

Use `lc.columns.read(data)` when your data is already organized as one sequence per column. The base `licanius` package includes the reader. For a standalone install, use `licanius.columns` and import shared declarations from `licanius.api`. [Install options](INSTALL.md#standalone-adapters)

```python
from typing import Annotated

import licanius.api as lc
import licanius.columns as columns


class Order(lc.ValidationModel):
    order_id: Annotated[int, lc.Alias("orderId")]
    quantity: lc.PositiveInt


data = {"quantity": (2, "3"), "orderId": [101, 102]}
reader = columns.read(data, max_rows=2)
strict = reader.validate(Order)
assert [(issue.row, issue.code) for issue in strict.errors] == [(1, "type_mismatch")]

report, output = reader.normalize(Order, coerce=True)
assert report.valid and output == {"order_id": [101, 102], "quantity": [2, 3]}
assert data["quantity"] == (2, "3")
```

## Input shape and names

Pass an exact built-in dict with exact string keys and exact built-in list or tuple values. All columns have the same length, including ignored or excluded ones. Cells use the same Python representations as the records reader. Nested struct cells are dicts and list cells are lists.

Each pass checks the shape and row limit before reading cells. Unequal lengths raise `ColumnLengthError`. Inspect `column_name`, `expected_length` and `actual_length`. The first column supplies the expected length. Keep the mapping and its columns stable for the duration of the pass.

Input dict order is immaterial for name resolution. Every active field requires one accepted spelling, including nullable fields. If a forbidden Python spelling is present it takes precedence over duplicate or missing names. Name findings have `stage="metadata"`, schema scope, `row=None` and zero examined rows. They appear in model order, then extra names in Unicode code point order. Cell findings use zero-based row positions. [API reference](../API.md#column-inputs)

## Conversion, output and workspace

Strict validation is the default. Enable `coerce=True` for the same scalar conversions as records. Ordered dataset rules require Arrow. Columns support exact grouped summaries for calls without embedded decoders.

Normalization returns a new dict of new lists in model order. The default names are Python field names. Use `names="alias"` for primary aliases. Invalid or unsupported operations return `(report, None)`. Set `max_rows` to bound input and `max_output_bytes` to bound normalized output. The default normalization row ceiling is 1,000,000.

Managed workspace includes the binding for source columns and the scan scratch. For flat scalar models without predicates or embedded formats, normalization uses the same workspace as validation. It writes directly to private output lists and returns them only on success. Choose a budget for the actual schema, operation and error cap. The total managed reservation, including bindings and row scratch, must fit the records reservation for the same schema and options. [Resource limits](RESOURCES.md) · [0.14 measurements](../BENCHMARKS.md#0140-contract-and-columns-benchmarks)
