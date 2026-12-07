# Validate flat JSON

Licanius 0.6.0 adds a native JSON path for a single UTF-8 document containing a top-level array of flat records. It accepts exact built-in bytes, scans directly in Rust, and does not require PyArrow.

## Validate and normalize an order array

~~~python
from typing import Annotated

from licanius import Bool, Ge, UInt16, UInt64, ValidationModel


class Order(ValidationModel):
    order_id: UInt64
    quantity: Annotated[UInt16, Ge(1)]
    expedited: Bool


schema = Order.compile()
payload = b'[{"order_id":9007199254740993,"quantity":"3","expedited":false}]'
original_payload = payload

strict = schema.validate_json(payload)
assert [(issue.field, issue.code) for issue in strict.errors] == [
    ("quantity", "type_mismatch"),
]

# Coercibility checks use the same bytes and return a report only.
assert schema.validate_json(payload, coerce=True).valid

# Normalization is explicit and returns output only after the whole document passes.
report, rows = schema.coerce_json(payload, max_rows=1)
assert report.valid
assert rows == [
    {"order_id": 9007199254740993, "quantity": 3, "expedited": False},
]
assert payload is original_payload

late_failure = (
    b'[{"order_id":9007199254740993,"quantity":3,"expedited":false},'
    b'{"order_id":9007199254740994,"quantity":0,"expedited":true}]'
)
report, rows = schema.coerce_json(late_failure, max_rows=2)
assert report.rows_examined == 2 and report.error_count == 1 and rows is None
issue = report.errors[0]
assert (issue.row, issue.field, issue.code) == (1, "quantity", "lower_bound")
~~~

JSON integer tokens retain their decimal magnitude until the declared target is checked. Strict mode distinguishes integer tokens from fraction or exponent tokens, even when a token such as 1e0 has an integral value. Explicit coercion enables the released scalar conversion rules.

Each JSON object is checked against the declared flat schema. Declared keys are required; nullable fields must still be present. Non-object array elements count as invalid_row. Unexpected keys appear after declared-field findings, in source order. The report contains exact counts and a capped, deterministic prefix. It does not retain the input bytes or include values in diagnostics.

## Framing and resource limits

Read a file as bytes after enforcing your input-size policy. [Run the bounded file recipe](PRODUCTION.md#validate-a-bounded-json-file). The source must be an exact bytes object containing one JSON array. Strings, byte subclasses, bytearrays, memory views, paths and file-like objects raise UnsupportedInputError. The document is scanned through its closing bracket and trailing whitespace. Malformed JSON, invalid UTF-8, duplicate decoded keys in any object, and non-whitespace trailing input raise JsonDocumentError, with a stable code and a zero-based byte offset. [Document codes and resource limits](JSON_DIAGNOSTICS.md)

The parser bounds each record at 1 MiB, each string token at 256 KiB, each number token at 1,024 bytes, nesting at 32 containers, and object members at 4,096 per record. Exceeding a parser ceiling raises LimitExceededError. max_rows limits inspected array elements; if another value begins after the limit, the call raises rather than returning a partial report.

Use estimate_workspace for the same native reservation that the call will use:

~~~python
estimate = schema.estimate_workspace(max_errors=100, mode="json")
report = schema.validate_json(
    payload,
    max_errors=100,
    memory_budget=estimate.required_bytes,
)
assert report.managed_bytes == estimate.required_bytes

output_estimate = schema.estimate_workspace(max_errors=100, mode="json_output")
report, rows = schema.coerce_json(
    payload,
    max_errors=100,
    memory_budget=output_estimate.required_bytes,
)
~~~

The managed reservation covers parser scratch, duplicate-key state, field state, text matcher scratch and bounded diagnostics. Returned Python dictionaries and values are output allocations and are accounted separately. A report-only call does not create Python row dictionaries or field values. No normalized rows are returned when validation finds any issue, and a late document or limit failure discards all staged rows.

## Validate before materializing rows

For batches that frequently fail near the end, call `validate_json(payload, coerce=True)` first. This checks conversions and returns the complete report without constructing Python row dictionaries. Call `coerce_json(payload)` only when that report is valid and you need the normalized rows.

```python
report = schema.validate_json(payload, coerce=True)
rows = None
if report.valid:
    report, rows = schema.coerce_json(payload)
```

Use the same schema, immutable payload, and validation options on both calls. The two calls have separate workspace estimates. Successful batches pay for two scans, so benchmark this recipe against a single `coerce_json` call with your expected mix of valid and invalid batches.
