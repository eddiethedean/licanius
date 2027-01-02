# Validate JSON

Pass exact built-in `bytes` containing one UTF-8 JSON array to `lc.json.read(data).validate`. Licanius scans directly in Rust and supports both flat and nested records. Install the [JSON extra](INSTALL.md#raw-json).

For JSON inside a CSV field, use [the CSV reader with an embedded format](CSV_RECORDS.md#types-and-conversion). The CSV adapter can decode these fields without installing the standalone JSON adapter.

The same scan supports typed predicates across fields in a record or within one list item. JSON reports identify failed rules with `rule_id`. [Typed predicates](PREDICATES.md)

## Validate and normalize an order array

~~~python
import licanius as lc
from typing import Annotated

from licanius import Bool, Ge, UInt16, UInt64, ValidationModel


class Order(ValidationModel):
    order_id: UInt64
    quantity: Annotated[UInt16, Ge(1)]
    expedited: Bool


schema = Order.compile()
payload = b'[{"order_id":9007199254740993,"quantity":"3","expedited":false}]'
original_payload = payload

strict = lc.json.read(payload).validate(schema)
assert [(issue.field, issue.code) for issue in strict.errors] == [
    ("quantity", "type_mismatch"),
]

# The detail cap leaves grouped counts intact.
options = lc.ValidationOptions(max_errors=0, summarize=True)
summary = lc.json.read(payload).validate(schema, options=options)
assert summary.errors == () and summary.error_count == 1
assert [(g.field, g.code, g.count) for g in summary.failure_summary] == [
    ("quantity", "type_mismatch", 1)
]

# Coercibility checks use the same bytes and return a report only.
assert lc.json.read(payload).validate(schema, coerce=True).valid

# Normalization is explicit and returns output only after the whole document passes.
report, rows = lc.json.read(payload, max_rows=1).normalize(schema, coerce=True)
assert report.valid
assert rows == [
    {"order_id": 9007199254740993, "quantity": 3, "expedited": False},
]
assert payload is original_payload

late_failure = (
    b'[{"order_id":9007199254740993,"quantity":3,"expedited":false},'
    b'{"order_id":9007199254740994,"quantity":0,"expedited":true}]'
)
report, rows = lc.json.read(late_failure, max_rows=2).normalize(schema, coerce=True)
assert report.rows_examined == 2 and report.error_count == 1 and rows is None
issue = report.errors[0]
assert (issue.row, issue.field, issue.code) == (1, "quantity", "lower_bound")
~~~

JSON integer tokens retain their decimal magnitude until the declared target is checked. Strict mode distinguishes integer tokens from fraction or exponent tokens, even when a token such as 1e0 has an integral value. Explicit coercion also accepts JSON strings for Date32, naive or UTC timestamps, and supported fixed-scale decimals, including at nested leaves. Strict JSON accepts null for nullable binary, temporal, interval and decimal fields. A non-null token produces `type_mismatch` for those fields. [Exact text conversions](COERCION.md#dates-timestamps-and-decimals)

Each object is checked against its declared schema. Keys remain required when their values are nullable. A non-object element of the top-level array produces one `invalid_row` finding. Within each object, declared-field findings come first, followed by unexpected keys in source order. Reports contain exact counts and a deterministic detail prefix without retaining input bytes or values.

## Validate nested order items

Install the [JSON extra](INSTALL.md#raw-json) to run this example.

Use a nested object or homogeneous list in the same top-level array. JSON supports numeric, Boolean, and text leaves. Use the [schema guide](SCHEMAS.md#nested-models-and-lists) for list rules and nullability.

~~~python
import licanius as lc
from licanius import PositiveInt, ValidationModel


class Product(ValidationModel):
    quantity: PositiveInt


class Cart(ValidationModel):
    products: list[Product]


cart_schema = Cart.compile()
cart_bytes = b'[{"products":[{"quantity":1},{"quantity":"2"}]}]'
issue, = lc.json.read(cart_bytes).validate(cart_schema).errors
assert issue.path == ("products", 1, "quantity")
assert issue.render_path() == "products[1].quantity"
assert issue.code == "type_mismatch"

cart_report, carts = lc.json.read(cart_bytes).normalize(cart_schema, coerce=True)
assert cart_report.valid
assert carts == [{"products": [{"quantity": 1}, {"quantity": 2}]}]

# Reserve the larger string cache for this nested output call.
estimate = lc.json.read(b'[]', large_string_cache=True).estimate_workspace(cart_schema, operation="normalize", coerce=True)
assert isinstance(estimate, lc.WorkspaceEstimate) and estimate.required_bytes is not None
cart_report, carts = lc.json.read(cart_bytes, large_string_cache=True).normalize(cart_schema, coerce=True, options=lc.ValidationOptions(max_workspace_bytes=estimate.required_bytes))
assert cart_report.workspace.managed_bytes == estimate.required_bytes
~~~

The larger cache can help when normalized records repeat many short strings.
It uses 64 entries per call. The default uses eight.

## Framing and resource limits

The source must be exact `bytes`. Strings, byte subclasses, bytearrays, memory views, paths, and file-like objects raise `UnsupportedInputError`. Malformed JSON, invalid UTF-8, duplicate decoded keys, unpaired Unicode surrogates in keys, and trailing non-whitespace raise `JsonDocumentError` with a stable `code` and zero-based `byte_offset`. Object keys are checked even in ignored subtrees. Duplicate decoded keys use the code `duplicate_key`. An unpaired surrogate in a key uses `invalid_key_unicode`. A late document error takes precedence over any earlier value findings.

The parser bounds each record at 1 MiB, each string token at 256 KiB, each number token at 1,024 bytes, nesting at 32 containers, and object members at 4,096 per record, including ignored values. Exceeding a parser ceiling raises `LimitExceededError`. `max_rows` limits inspected array elements. Another value starter beyond the limit raises `LimitExceededError` before the extra value is scanned.

Use `estimate_workspace` for the same native reservation that the call will use. This continues the [order example](#validate-and-normalize-an-order-array) and reuses its `schema` and `payload`:

~~~python
import licanius as lc
estimate = lc.json.read(b'[]').estimate_workspace(schema, options=lc.ValidationOptions(max_errors=100))
assert isinstance(estimate, lc.WorkspaceEstimate) and estimate.required_bytes is not None
report = lc.json.read(payload).validate(schema, options=lc.ValidationOptions(max_errors=100, max_workspace_bytes=estimate.required_bytes))
assert report.workspace.managed_bytes == estimate.required_bytes

output_estimate = lc.json.read(b'[]').estimate_workspace(schema, operation="normalize", coerce=True, options=lc.ValidationOptions(max_errors=100))
assert isinstance(output_estimate, lc.WorkspaceEstimate) and output_estimate.required_bytes is not None
report, rows = lc.json.read(payload).normalize(schema, coerce=True, options=lc.ValidationOptions(max_errors=100, max_workspace_bytes=output_estimate.required_bytes))
~~~

The managed reservation covers parser scratch, duplicate-key state, field state, text matcher scratch and bounded diagnostics. The native reader processes the original bytes once, including during normalization. It resolves aliases and projection as it reads. Out-of-order members and alternative spellings can require temporary storage for ordered findings. Normalization returns keys in declaration order and charges output separately. Bound the input document size in your application. [Bounded file example](PRODUCTION.md#validate-a-bounded-json-file)

## Validate before materializing rows

This recipe also reuses `schema` and `payload` from the [order example](#validate-and-normalize-an-order-array). For batches that frequently fail near the end, call `lc.json.read(payload).validate(Model, coerce=True)` first. This checks conversions without constructing normalized output. Call `lc.json.read(payload).normalize(Model, coerce=True)` only when that report is valid and you need the normalized rows.

~~~python
import licanius as lc
report = lc.json.read(payload).validate(schema, coerce=True)
rows = None
if report.valid:
    report, rows = lc.json.read(payload).normalize(schema, coerce=True)
~~~

Use the same schema, immutable payload, and validation options on both calls. The two calls have separate workspace estimates. Successful batches pay for an extra validation call. Strict JSON normalization on its own first validates and then produces Python output on success. Benchmark with your expected mix of valid and invalid batches.
