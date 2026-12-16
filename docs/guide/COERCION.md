# Optional scalar coercion

Strict validation never converts values implicitly. For Python records, opt in to checking converted values without changing the source, or explicitly request normalized dictionaries. The native JSON methods accept raw UTF-8 bytes and share the scalar conversion rules. For Arrow, declare selected text columns with [the separate Arrow text methods](ARROW.md#explicit-arrow-text-conversion).

```python
from licanius import Float64, UInt8, ValidationModel

class Reading(ValidationModel):
    percent: UInt8
    temperature: Float64
    active: bool

schema = Reading.compile()
rows = [{"percent": "25", "temperature": "12.5", "active": "true"}]
assert not schema.validate_rows(rows).valid
assert schema.validate_rows(rows, coerce=True).valid
report, normalized = schema.coerce_rows(rows)
assert report.valid
assert normalized == [{"percent": 25, "temperature": 12.5, "active": True}]
assert rows[0]["percent"] == "25"
```

## Conversion rules

| Exact source type | Accepted targets |
|---|---|
| Already canonical scalar | Unchanged, subject to all value rules |
| `str` | Integer, float, and Bool using the ASCII grammar below. Date32, naive or UTC timestamps, and fixed-scale decimals in the supported subset. |
| `int` | Integer in range; float only when exactly representable and within the Int64/UInt64 union; Bool only 0 or 1 |
| `float` | Integer only when finite, integral and in range; Float32 only when lossless; Float64 finite |
| `bool` | Bool only |
| `None` | Nullable fields only |

Text and binary targets keep exact `str` and `bytes` acceptance in every mode. Other types, including scalar subclasses, do not convert. Numeric-object conversions are exact; float text is first parsed to correctly rounded binary64 and then checked for range and exact Float32 representation as applicable. No custom conversion hooks, input-type inference or text-to-null conversion occurs.

### Text grammar

For integers, floats and Bool, the limit is 128 characters before trimming. The parser accepts ASCII and trims surrounding ASCII space, tab, newline, carriage return, vertical tab, and form feed. The grammar applies to the entire trimmed token.

| Target | Grammar / values |
|---|---|
| Integer | `[+-]?[0-9]+` |
| Float | `[+-]?(?:[0-9]+(?:\.[0-9]*)?\|\.[0-9]+)(?:[eE][+-]?[0-9]+)?` |
| Bool | `true`, `false` (ASCII case-insensitive), `0`, `1` |

Leading zeros and signed integer zero are allowed; negative nonzero unsigned values reject. The initial binary64 text parse may underflow to signed zero. A nonzero binary64 value that would become zero when narrowed to Float32 fails with `precision_loss`; a parsed signed zero remains signed zero. Empty tokens, Unicode digits/whitespace, underscores, hexadecimal, `nan`, `inf`, embedded whitespace and textual null reject. Parsed values must satisfy all declared constraints. For example, a numeric field declared with `OneOf(1, 2)` accepts the string `"2"` on the coercing path and rejects `"3"` with `not_in_set`.

### Dates, timestamps, and decimals

Date, timestamp and decimal conversion accepts up to 128 ASCII characters with no surrounding whitespace. Use an ISO calendar date for Date32. A UTC timestamp requires an explicit numeric offset or `Z`. A naive timestamp has no timezone suffix. Python and JSON output require whole microseconds. Decimal strings use ordinary decimal notation and must fit the declared scale and precision exactly. [Exact grammar and boundary examples](../phases/0.9.md#3-exact-rich-text-grammar)

```python
from datetime import date
from decimal import Decimal
from typing import Annotated

from licanius import Decimal64, ValidationModel


class Invoice(ValidationModel):
    issued: date
    amount: Annotated[Decimal, Decimal64(12, 2)]


schema = Invoice.compile()
rows = [{"issued": "2024-02-29", "amount": "1.2"}]
report, normalized = schema.coerce_rows(rows)
assert report.valid
assert normalized == [{"issued": date(2024, 2, 29), "amount": Decimal("1.20")}]
assert normalized[0]["amount"].as_tuple().exponent == -2
assert schema.coerce_json(b'[{"issued":"2024-02-29","amount":"1.2"}]')[1] == normalized
```

## Output and memory

Use `validate_row(..., coerce=True)` or `validate_rows(..., coerce=True)` when only the report is needed. `coerce_rows` requires an exact list and returns `(report, normalized)`; the normalized list is `None` for invalid input. If every value is canonical and valid, the original list is returned by identity. If a scalar changes, Python normalization copies its ancestor dictionaries and lists. Unchanged rows, sibling values, and subtrees are shared. Nested containers must already have the declared shape.

Normalized output allocates Python objects and can grow with record count. It is not part of the managed native workspace limit. Use the `rows_coerce` or `rows_output` estimate mode for Python records. For UTF-8 JSON, use `validate_json(..., coerce=True)` with the `json_coerce` estimate mode, or `coerce_json` with the `json_output` estimate mode. JSON normalization returns new Python rows only after a successful call. [Memory and diagnostics](RESOURCES.md) · [Nested JSON example](JSON.md#validate-nested-order-items)
