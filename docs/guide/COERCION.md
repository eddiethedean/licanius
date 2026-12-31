# Optional scalar coercion

Strict validation never converts values implicitly. For Python records, opt in to checking converted values without changing the source, or explicitly request normalized dictionaries. The columns reader applies the same conversions and returns a dict of lists. [Normalize Python columns](COLUMNS.md#conversion-output-and-workspace) The native JSON methods accept raw UTF-8 bytes and share the scalar conversion rules. For Arrow, declare selected text columns with [the separate Arrow text methods](ARROW.md#explicit-arrow-text-conversion).

<!-- typecheck -->
```python
import licanius as lc
from licanius import Float64, UInt8, ValidationModel

class Reading(ValidationModel):
    percent: UInt8
    temperature: Float64
    active: bool

schema = Reading.compile()
rows = [{"percent": "25", "temperature": "12.5", "active": "true"}]
assert not lc.records.read(rows).validate(schema).valid
assert lc.records.read(rows).validate(schema, coerce=True).valid
report, normalized = lc.records.read(rows).normalize(schema, coerce=True)
assert report.valid
assert normalized == [{"percent": 25, "temperature": 12.5, "active": True}]
assert rows[0]["percent"] == "25"
```

[CSV cells](CSV_RECORDS.md#types-and-conversion) start as text. Exact unquoted null tokens are matched before conversion. Quoting protects a token from null matching. Enable conversion explicitly for numeric text, including quoted numbers. Filtering preserves the original spelling.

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

<!-- typecheck -->
```python
import licanius as lc
from datetime import date
from decimal import Decimal
from typing import Annotated


class Invoice(lc.ValidationModel):
    issued: date
    amount: Annotated[Decimal, lc.Decimal(precision=12, scale=2)]


schema = Invoice.compile()
rows = [{"issued": "2024-02-29", "amount": "1.2"}]
report, normalized = lc.records.read(rows).normalize(schema, coerce=True)
assert report.valid
assert normalized == [{"issued": date(2024, 2, 29), "amount": Decimal("1.20")}]
assert normalized is not None
amount = normalized[0]["amount"]
assert isinstance(amount, Decimal)
assert amount.as_tuple().exponent == -2
assert lc.json.read(b'[{"issued":"2024-02-29","amount":"1.2"}]').normalize(schema, coerce=True)[1] == normalized
```

The last line needs the JSON extra. `lc.Decimal` works with the base install. Use `lc.arrow.Decimal32`–`Decimal256` on a `lc.arrow.Model` only when you need to pin the Arrow storage width.

## Output and memory

Use `lc.records.read_one(row).validate(Model, coerce=True)` or `lc.records.read(rows).validate(Model, coerce=True)` when only the report is needed. `lc.records.read(rows).normalize` returns `(report, normalized)`; the normalized list is `None` for invalid input. The output is a fresh list with fresh dictionaries and nested lists, even when every value was already canonical. The default uses Python field names. Pass `names="alias"` to use declared aliases. Nested containers must already have the declared shape.

Normalized output allocates Python objects and can grow with record count. It is not part of the managed native workspace limit. Estimate with the reader and the same `operation` and `coerce` as the call, for example `reader.estimate_workspace(Model, operation="normalize", coerce=True)`. The output itself is bounded by `max_output_bytes`. JSON normalization returns new Python rows only after a successful call. [Memory and diagnostics](RESOURCES.md) · [Nested JSON example](JSON.md#validate-nested-order-items)
