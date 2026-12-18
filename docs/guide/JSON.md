# Validate JSON

Pass exact built-in `bytes` containing one UTF-8 JSON array to `validate_json`. Licanius scans directly in Rust and supports both flat and nested records. Install the [JSON extra](INSTALL.md#raw-json).

The same scan supports typed predicates across fields in a record or within one list item. JSON reports identify failed rules with `rule_id`. [Typed predicates](PREDICATES.md)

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

JSON integer tokens retain their decimal magnitude until the declared target is checked. Strict mode distinguishes integer tokens from fraction or exponent tokens, even when a token such as 1e0 has an integral value. Explicit coercion also accepts JSON strings for Date32, naive or UTC timestamps, and supported fixed-scale decimals, including at nested leaves. Strict JSON rejects schemas containing temporal or decimal fields. [Exact text conversions](COERCION.md#dates-timestamps-and-decimals)

Each object is checked against its declared schema. Keys remain required when their values are nullable. A non-object element of the top-level array produces one `invalid_row` finding. Within each object, declared-field findings come first, followed by unexpected keys in source order. Reports contain exact counts and a deterministic detail prefix without retaining input bytes or values.

## Validate nested order items

Install the [Licanius 0.7.0 wheel](INSTALL.md#python-records) to run this example.

Use a nested object or homogeneous list in the same top-level array. JSON supports numeric, Boolean, and text leaves. Use the [schema guide](SCHEMAS.md#nested-models-and-lists) for list rules and nullability.

~~~python
from licanius import PositiveInt, ValidationModel


class Product(ValidationModel):
    quantity: PositiveInt


class Cart(ValidationModel):
    products: list[Product]


cart_schema = Cart.compile()
cart_bytes = b'[{"products":[{"quantity":1},{"quantity":"2"}]}]'
issue, = cart_schema.validate_json(cart_bytes).errors
assert issue.path == ("products", 1, "quantity")
assert issue.render_path() == "products[1].quantity"
assert issue.code == "type_mismatch"

cart_report, carts = cart_schema.coerce_json(cart_bytes)
assert cart_report.valid
assert carts == [{"products": [{"quantity": 1}, {"quantity": 2}]}]

# Reserve the larger string cache for this nested output call.
estimate = cart_schema.estimate_workspace(mode="json_output", large_string_cache=True)
cart_report, carts = cart_schema.coerce_json(
    cart_bytes,
    large_string_cache=True,
    memory_budget=estimate.required_bytes,
)
assert cart_report.managed_bytes == estimate.required_bytes
~~~

The larger cache can help when normalized records repeat many short strings.
It uses 64 entries per call. The default uses eight.

## Framing and resource limits

The source must be exact `bytes`. Strings, byte subclasses, bytearrays, memory views, paths, and file-like objects raise `UnsupportedInputError`. Malformed JSON, invalid UTF-8, duplicate decoded keys, unpaired Unicode surrogates in keys, and trailing non-whitespace raise `JsonDocumentError` with a stable `code` and zero-based `byte_offset`. Object keys are checked even in ignored subtrees. Duplicate decoded keys use the code `duplicate_key`. An unpaired surrogate in a key uses `invalid_key_unicode`. A late document error takes precedence over any earlier value findings.

The parser bounds each record at 1 MiB, each string token at 256 KiB, each number token at 1,024 bytes, nesting at 32 containers, and object members at 4,096 per record, including ignored values. Exceeding a parser ceiling raises `LimitExceededError`. `max_rows` limits inspected array elements. Another value starter beyond the limit raises `LimitExceededError` before the extra value is scanned.

Use `estimate_workspace` for the same native reservation that the call will use:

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

The managed reservation covers parser scratch, duplicate-key state, field state, text matcher scratch, and bounded diagnostics. Nested calls itemize retained path space and object member spans. Keys in schema order let the nested reader validate fields as it encounters them. When the order differs, the reader may revisit bounded ranges of the input to preserve diagnostic and normalized key order. Report-only scans run in Rust without building Python rows or scalar values. Explicit normalization allocates Python output separately and returns it after the entire document passes.

## Validate before materializing rows

For batches that frequently fail near the end, call `validate_json(payload, coerce=True)` first. This checks conversions and returns the complete report without constructing Python row dictionaries. Call `coerce_json(payload)` only when that report is valid and you need the normalized rows.

~~~python
report = schema.validate_json(payload, coerce=True)
rows = None
if report.valid:
    report, rows = schema.coerce_json(payload)
~~~

Use the same schema, immutable payload, and validation options on both calls. The two calls have separate workspace estimates. Successful batches pay for two scans, so benchmark this recipe against a single `coerce_json` call with your expected mix of valid and invalid batches.
