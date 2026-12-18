# Upgrade Licanius

Pin the installed version and compare reports on representative input before changing a production pipeline. [Changelog](../../CHANGELOG.md) · [Compatibility policy](COMPATIBILITY.md)

| Upgrade | What to review |
|---|---|
| Partial 0.12.0 publication to 0.12.1 | [Install the complete adapter set](#upgrade-from-the-partial-0120-publication). |
| 0.11.0 to 0.12.1 | [Select format adapters and handle unsupported reports](#upgrade-from-0110). |
| 0.10.0 to 0.11.0 | [Check ordered Arrow datasets and reuse model fields](#upgrade-from-0100). |
| 0.9.0 to 0.10.0 | [Add typed predicates and handle their findings](#upgrade-from-090). |
| 0.8.1 to 0.9.0 | [Opt into Arrow text conversion and exact host text conversion](#upgrade-from-081). |
| 0.7.0 to 0.8.0 | [Temporal and decimal validation and migration notes](../releases/0.8.0.md#upgrade-from-070). |
| 0.6.0 to 0.7.0 | [Nested validation and migration notes](../releases/0.7.0.md#upgrade-from-060). |
| 0.5.1 to 0.6.0 | [Move a decoded-record pipeline to flat JSON](#move-from-decoded-python-records-to-flat-json). Existing Arrow and Python-record method signatures are unchanged. |
| 0.5.0 to 0.5.1 | [Text-validation patch notes](../releases/0.5.1.md). |
| 0.4.0 to 0.5.0 | [Text, binary, and scalar constraints](../releases/0.5.0.md). |
| 0.3.0 to 0.4.0 | [Validate encoded Arrow columns directly](UPGRADE_04.md). |
| Earlier releases | [0.3.0 release record](../releases/0.3.0.md) and [0.1 to 0.2 migration](../releases/0.2.0.md#compatibility-and-migration-from-01). |

## Upgrade from the partial 0.12.0 publication

Use matching 0.12.1 versions of the interface and every adapter your application uses. If you installed the standalone 0.12.0 records wheel, the 0.12.1 interface replaces it through its exact dependency pin. The patch repairs the source archives and retains the 0.12 validation API. [Installation options](INSTALL.md) · [0.12.1 recovery record](../releases/0.12.1.md)

## Upgrade from 0.11.0

Licanius 0.12.1 installs the pure Python interface and native records adapter together. Select the extras that match your inputs and regenerate your lockfile. Use matching versions for all Licanius distributions.

| Inputs or output | Requirement |
|---|---|
| Exact Python dictionaries | `licanius` |
| Raw UTF-8 JSON | `licanius[json]` |
| PyArrow input or typed Arrow table output | `licanius[arrow]` |
| All three formats | `licanius[arrow,json]` |
| Direct Arrow C Data or C Stream producer | Matching `licanius` and `licanius-arrow` |

Test in a clean environment. For an offline installation of all three routes, place the four Licanius wheels for your platform and a compatible PyArrow wheel in your [verified wheelhouse](INSTALL.md#install-from-a-verified-wheelhouse).

```bash
python -m pip install --no-index --find-links ./wheelhouse 'licanius[arrow,json]==0.12.1'
```

Your existing format-specific methods delegate to the corresponding typed accessors. Pass an explicit mode when estimating workspace. For an old call to `schema.estimate_workspace()`, use `schema.estimate_workspace(mode="arrow")`. Use the same cap, worker and conversion options as the scan.

```python
from typing import Annotated

import licanius as lc


class Order(lc.ValidationModel):
    qty: Annotated[lc.Int64, lc.Ge(1)]


schema = Order.compile()
estimate = schema.estimate_workspace(mode="rows", max_errors=1)
report = schema.records.validate(
    [{"qty": 3}, {"qty": 0}],
    max_errors=1,
    memory_budget=estimate.required_bytes,
)
assert report.status == "invalid"
assert report.error_count == 1
assert report.errors[0].code == "lower_bound"

ordered = Order.compile(dataset_rules=(lc.Monotonic("order", lc.FieldRef("qty")),))
source = iter([{"qty": 3}])
decision = ordered.check_support(adapter="records")
report = ordered.records.validate(source, max_errors=0)
assert report.status == "unsupported"
assert report.unsupported == decision.reason
assert report.error_count is None
assert next(source) == {"qty": 3}

try:
    report.raise_for_errors()
except lc.UnsupportedOperationError as exc:
    assert exc.report is report
else:
    raise AssertionError("Expected an unsupported operation")
```

Use `report.valid` when accepting data. An unsupported report has `error_count=None` and an empty `errors` tuple. Use `report.raise_for_errors()` to raise `ValidationError` for findings or `UnsupportedOperationError` for a capability gap. Both exceptions carry the report. A missing package raises `ImportError` and names its extra. Dropping an optional adapter leaves the other installed routes available after restarting the application.

The interface restores trusted reports saved with 0.11. Rendered paths now quote non-ASCII field names in brackets. Use the typed `issue.path` tuple when reading diagnostic coordinates programmatically. To roll back in a fresh environment, install your pinned 0.11.0 wheel. For an environment that already contains 0.12 adapters, remove the split distributions before installing the older version.

```bash
python -m pip uninstall licanius licanius-records licanius-json licanius-arrow
python -m pip install 'licanius==0.11.0'
```

[Adapter contract and method mapping](../ADAPTERS.md) · [0.12.0 release review](../releases/0.12.0.md)

## Upgrade from 0.10.0

Existing calls retain their behavior with `dataset_rules=()`. To add [ordered dataset rules](DATASETS.md), compile a separate schema and pass the whole ordered input to one `validate_many` call. Keep the original schema for Python records, JSON and Arrow text conversion. Recalculate the Arrow workspace budget with the new schema. Dataset checks run serially even when you request more workers.

When consuming diagnostics, read `rule_id` on field findings as well as non-field findings. A group bounds issue points to the group's last row and has no field index. A single row may have both a predicate failure and a dataset finding. Summaries combine rules that share a field index and code.

To move repeated fields into a [shared base model](SCHEMAS.md#share-fields-with-inheritance) while preserving an existing Arrow layout, follow these steps.

1. Move the common leading fields into a `ValidationModel` in their original order. Subclass it for each record type.
2. Repeat any `Column`, constraints, nullability and storage markers you need when overriding a field. An override replaces the whole annotation.
3. Compile each subclass with its own rules. Check `schema.fields` for Python name order and run [`check_schema`](../API.md#check_schema) against the existing Arrow schema to verify external names, order and physical types. Update `FieldRef` paths if you intentionally renamed a column.

## Upgrade from 0.9.0

Existing calls to `Model.compile()` keep the default field rules. To add cross-field rules, pass a tuple of predicates and reuse the resulting schema. Strict validation is still the default. Explicit coercion checks predicates on successfully converted values. [Typed predicates](PREDICATES.md)

When enabling predicates, update any code that reads findings. A row predicate has an empty path and no field index. An item predicate points to the list item. Both include a `rule_id`, and their findings precede the affected scope's descendants. Check `truncated` when using retained findings to classify rows. Re-estimate workspace with the predicate-enabled schema and the options used in production. [Reports and diagnostic limits](RESOURCES.md)

## Upgrade from 0.8.1

Strict Arrow, Python and JSON validation keep their existing defaults. For an Arrow source that supplies numbers as strings, declare the external column names and their offset widths in `text_sources`. Start with `validate_arrow_text` to check coercibility. Use `coerce_arrow_text` with batch and output-byte limits when downstream code needs a typed table. Keep shared source buffers stable for as long as output views use them. [Arrow text conversion](ARROW.md#explicit-arrow-text-conversion)

For Python and JSON, explicitly enable coercion to accept strings for Date32, naive or UTC timestamps, and supported fixed-scale decimals. Python datetime output requires whole microseconds. Check schema and token boundaries against representative input before replacing an existing parser. [Dates, timestamps, and decimals](COERCION.md#dates-timestamps-and-decimals)

## Move from decoded Python records to flat JSON

Use `validate_json` when you already have immutable UTF-8 bytes containing one array of flat objects. Keep `validate_rows` when an upstream decoder supplies dictionaries, when you need grouped failure counts, or when the application intentionally applies its own JSON decoding or framing policy.

For well-formed input with unique keys, compare exact counts and ordered findings on representative fixtures. The following example also exercises explicit normalization, token types, duplicate keys, framing, and caller limits.

~~~python
import json
from typing import Annotated

import licanius as lc


class Order(lc.ValidationModel):
    order_id: lc.UInt64
    quantity: Annotated[lc.UInt16, lc.Ge(1)]


schema = Order.compile()
payload = b'[{"order_id":9007199254740993,"quantity":3},{"order_id":2,"quantity":0}]'
before = schema.validate_rows(json.loads(payload), max_errors=1)
after = schema.validate_json(payload, max_errors=1)
assert (before.rows_examined, before.error_count, before.errors) == (
    after.rows_examined, after.error_count, after.errors
)
assert schema.validate_json(payload, max_errors=0).error_count == 1

convertible = b'[{"order_id":9007199254740993,"quantity":"3"}]'
assert schema.validate_json(convertible).errors[0].code == "type_mismatch"
assert schema.validate_json(convertible, coerce=True).valid
report, normalized = schema.coerce_json(convertible)
assert report.valid and normalized == [{"order_id": 9007199254740993, "quantity": 3}]
assert schema.coerce_json(payload)[1] is None

fraction_token = b'[{"order_id":1,"quantity":3.0}]'
assert schema.validate_json(fraction_token).errors[0].code == "type_mismatch"

duplicate = b'[{"order_id":1,"quantity":0},{"order_id":2,"quantity":3,"quantity":4}]'
assert json.loads(duplicate)[1]["quantity"] == 4
for bad_document, expected_code in (
    (duplicate, "duplicate_key"),
    (b'[]\n[]', "trailing_input"),
    (b'{"order_id":1,"quantity":3}', "invalid_framing"),
):
    try:
        schema.validate_json(bad_document)
    except lc.JsonDocumentError as exc:
        assert exc.code == expected_code
    else:
        raise AssertionError("Expected a document error")

try:
    schema.validate_json(payload, max_rows=1)
except lc.LimitExceededError as exc:
    assert (exc.limit_name, exc.limit) == ("max_rows", 1)
else:
    raise AssertionError("Expected a row-limit error")
~~~

The native API also applies fixed parser ceilings to keys, values, and per-record syntax. JSON normalization produces new dictionaries. Before replacing a decoder, verify its treatment of duplicate keys, malformed input, leading byte-order marks, numeric token kinds, and any pre-validation hooks. [JSON diagnostic reference](JSON_DIAGNOSTICS.md) · [Operator guidance](PRODUCTION.md)
