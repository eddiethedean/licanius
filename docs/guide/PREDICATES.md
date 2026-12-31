# Compare fields with typed predicates

Use a row predicate to compare two fields in the same record. Use an item predicate to compare fields within one item of a list of structs. Declare ordinary field and list constraints alongside predicates when both checks matter.

## Check an order and its items

Install the [JSON extra](INSTALL.md#raw-json) to run both the Python records and JSON checks. The order exceeds its approval limit, the second item ships too many units, and its price is negative. The predicate and price failures are independent.

```python
import csv
import io
import json
from typing import Annotated

import licanius as lc


class Approval(lc.ValidationModel):
    requested: int
    limit: int


class Product(lc.ValidationModel):
    ordered: Annotated[int, lc.Alias("qty.ordered")]
    shipped: int | None
    price: Annotated[int, lc.Ge(0)]


class Order(lc.ValidationModel):
    approval: Approval
    products: list[Product]


schema = Order.compile(predicates=(
    lc.RowPredicate(
        "approval_limit",
        lc.Compare(lc.FieldRef("approval", "requested"), "<=", lc.FieldRef("approval", "limit")),
    ),
    lc.ItemPredicate(
        "within_order",
        lc.FieldRef("products"),
        lc.Compare(lc.FieldRef("shipped"), "<=", lc.FieldRef("ordered")),
        on_null="fail",
    ),
))

rows = [{
    "approval": {"requested": 6, "limit": 5},
    "products": [
        {"qty.ordered": 4, "shipped": 4, "price": 10},
        {"qty.ordered": 2, "shipped": 3, "price": -1},
    ],
}]
expected = [
    (0, (), "predicate_failed", "approval_limit"),
    (0, ("products", 1), "predicate_failed", "within_order"),
    (0, ("products", 1, "price"), "lower_bound", None),
]
for report in (
    lc.records.read(rows).validate(schema, options=lc.ValidationOptions(max_errors=2)),
    lc.json.read(json.dumps(rows).encode("utf-8")).validate(schema, options=lc.ValidationOptions(max_errors=2)),
):
    assert report.error_count == 3 and report.truncated
    assert [(e.row, e.path, e.code, e.rule_id) for e in report.errors] == expected[:2]
```

An ordinary field finding has `rule_id=None`. A row predicate finding has `path=()`, `field=None` and `field_index=None`. An item predicate finding has the path to the item and the name and index of its top-level field. Row and item rules appear in declaration order before their scope's descendant findings. A list length finding still comes before the item findings. [Reports and diagnostics](RESOURCES.md#working-with-a-report)

## Declare paths and expressions

- `FieldRef(*segments)` takes Python field names, so a rule does not change when an alias does. `FieldRef("ordered")` names the field read from `"qty.ordered"` and `FieldRef("approval", "limit")` is a two-segment path.
- A `RowPredicate(rule_id, expression)` resolves each operand from the row root through struct fields. An `ItemPredicate(rule_id, scope, expression)` takes a `FieldRef` from the row root to a list of structs. Its expression resolves from the current item. A rule cannot cross a second list boundary, compare different items or lists, or refer back to its parent.
- `Compare(left, op, right)` takes two field references. Numeric, temporal, duration and decimal operands support `==`, `!=`, `<`, `<=`, `>` and `>=`. Boolean, text, binary and calendar interval operands support `==` and `!=`. An expression can use `AllOf` or `AnyOf` with two or more children, or `Not` with one. For literal bounds use [schema constraints](SCHEMAS.md).
- Both operands must use the same canonical scalar descriptor. For example, `int` and `Int64` match, while `Int32` and `Int64` differ. Decimal scale and precision, time unit and timezone, and text and binary offset widths must also match. Referenced fields must be unencoded.
- Rule IDs must be unique across row, item and [dataset rules](DATASETS.md). Use 1–64 ASCII characters matching `[A-Za-z_][A-Za-z0-9_]*`. Compilation allows up to 128 declarations and 1,024 expression nodes in total, with depth up to 16. A comparison has depth one, and each occurrence of a reused expression counts. Invalid declarations raise `SchemaError` when compiled. [Exact operand rules and limits](../phases/0.10.md#2-declarations-and-compilation)

Pass an ordered tuple of predicates to `Model.compile(predicates=...)` and keep the returned schema for repeated use. A nonempty tuple creates a separate immutable snapshot each time. `Model.compile()` and `Model.compile(predicates=())` use the default per-class cache.

## Understand nulls and unavailable operands

A present nullable null operand, including a null reached through a nullable struct, makes its comparison unknown. `AllOf` is false if any child is false and true if all children are true. `AnyOf` is true if any child is true and false if all children are false. Both are unknown otherwise. `Not` negates true and false and preserves unknown. A false result produces `predicate_failed`. A final unknown is skipped by default. Set `on_null="fail"` to report `predicate_null`.

A missing field, wrong type, required null, or failed conversion makes the operand unavailable. If any operand in the expression is unavailable, the whole rule is skipped and the ordinary validation findings explain the input failure. A representable value that fails a field constraint still participates in predicates. Item predicates run only for present, correctly shaped items in the scoped list.

Here a compound row rule requires the score to be at least the floor and at most the ceiling. An explicit null triggers the null policy. An absent key produces only the missing-field finding.

```python
import licanius as lc


class Score(lc.ValidationModel):
    score: int | None
    floor: int
    ceiling: int


score, floor, ceiling = map(lc.FieldRef, ("score", "floor", "ceiling"))
schema = Score.compile(predicates=(
    lc.RowPredicate(
        "within_limits",
        lc.AllOf(lc.Compare(score, ">=", floor), lc.Compare(score, "<=", ceiling)),
        on_null="fail",
    ),
))
assert lc.records.read_one({"score": 4, "floor": 2, "ceiling": 6}).validate(schema).valid
assert [e.code for e in lc.records.read_one({"score": 7, "floor": 2, "ceiling": 6}).validate(schema).errors] == [
    "predicate_failed",
]
assert [e.code for e in lc.records.read_one({"score": None, "floor": 2, "ceiling": 6}).validate(schema).errors] == [
    "predicate_null",
]
assert [e.code for e in lc.records.read_one({"floor": 2, "ceiling": 6}).validate(schema).errors] == [
    "missing_field",
]
```

## Choose a validation route

| Input | Predicate behavior |
|---|---|
| Python dictionaries, Python columns, CSV and JSON | Strict methods compare canonical values within the route's supported types. Explicit conversion checks compare successfully converted values. A failed predicate prevents normalized output. |
| Strict CPU Arrow tables, batches and streams | Compare supported, unencoded operands in matching physical layouts. Item predicates support structs in List, LargeList, FixedSizeList, ListView and LargeListView. A shared item is checked once per logical position. Two ranges that start at the same failing item each report it at index zero in their own row. Map entries and union arms cannot be item scopes. |
| Explicit Arrow text conversion | Row predicates work on supported flat targets. They compare converted mapped fields and strict unmapped fields. |

The schema's scalar types and input layouts still determine which routes you can use. With [ordered dataset rules](DATASETS.md), use strict Arrow `validate` or `normalize`. Normalization requires PyArrow. Workspace estimates include predicate evaluation. [Input matrix](INPUTS.md#supported-inputs-and-types) · [Order example on every reader](#check-the-same-order-on-every-reader) · [Workspace options](RESOURCES.md#workspace-options)

## Check the same order on every reader

Install the CSV, JSON and Arrow extras to run all five Python readers on a [supported PyArrow platform](INSTALL.md#tested-compatibility).

For 0.21.0 use the [matching packages](../releases/0.21.0.md#python).

```sh
python -m pip install --only-binary=:all: "licanius[arrow,json,csv]==0.21.0" "pyarrow==23.0.1"
```

This order has a row predicate over a nested struct and an item predicate over an aliased product field. The `FieldRef` uses the Python name `ordered`, while the readers match the `qty.ordered` key and column. Python records, Python columns, CSV, JSON and an Arrow stream report the same findings at every cap. The CSV reader decodes the two [embedded JSON fields](CSV_RECORDS.md#types-and-conversion) after CSV unquoting.

```python
import csv
import io
import json
from typing import Annotated

import licanius as lc
import pyarrow as pa


class Approval(lc.ValidationModel):
    requested: int
    limit: int


class Product(lc.ValidationModel):
    ordered: Annotated[int, lc.Alias("qty.ordered")]
    shipped: int
    price: Annotated[int, lc.Ge(0)]


class Order(lc.ValidationModel):
    approval: Approval
    products: list[Product]


schema = Order.compile(predicates=(
    lc.RowPredicate("approval_limit", lc.Compare(
        lc.FieldRef("approval", "requested"), "<=", lc.FieldRef("approval", "limit"),
    )),
    lc.ItemPredicate("shipped_within_order", lc.FieldRef("products"), lc.Compare(
        lc.FieldRef("shipped"), "<=", lc.FieldRef("ordered"),
    )),
))

valid = {
    "approval": {"requested": 5, "limit": 5},
    "products": [{"qty.ordered": 5, "shipped": 5, "price": 10}],
}
late = {
    "approval": {"requested": 5, "limit": 5},
    "products": [
        {"qty.ordered": 2, "shipped": 3, "price": -1},
        {"qty.ordered": 1, "shipped": 2, "price": 10},
    ],
}
arrow_schema = pa.schema([
    ("approval", pa.struct([("requested", pa.int64()), ("limit", pa.int64())])),
    ("products", pa.list_(pa.struct([
        ("qty.ordered", pa.int64()), ("shipped", pa.int64()), ("price", pa.int64()),
    ]))),
])


def reports(rows, cap):
    options = lc.ValidationOptions(max_errors=cap)
    batches = [pa.RecordBatch.from_pylist([row], schema=arrow_schema) for row in rows]
    yield lc.records.read(iter(rows)).validate(schema, options=options)
    columns = {name: [row[name] for row in rows] for name in schema.fields}
    yield lc.columns.read(columns).validate(schema, options=options)
    text = io.StringIO(newline="")
    writer = csv.writer(text)
    writer.writerow(schema.fields)
    for row in rows:
        writer.writerow([json.dumps(row[name]) for name in schema.fields])
    formats = {name: lc.json.JsonFormat() for name in schema.fields}
    yield lc.csv.read(text.getvalue().encode(), formats=formats).validate(schema, options=options)
    yield lc.json.read(json.dumps(rows).encode("utf-8")).validate(schema, options=options)
    yield lc.arrow.read(pa.RecordBatchReader.from_batches(arrow_schema, batches)).validate(schema, options=options)


expected = [
    (1, ("products", 0), "predicate_failed", "shipped_within_order"),
    (1, ("products", 0, "price"), "lower_bound", None),
    (1, ("products", 1), "predicate_failed", "shipped_within_order"),
]
for report in reports([valid], 100):
    assert report.valid and report.rows_examined == 1 and report.error_count == 0
for cap in (0, 1, 2, 100):
    for report in reports([valid, late], cap):
        assert not report.valid and report.rows_examined == 2 and report.error_count == 3
        assert report.truncated == (cap < 3)
        assert [(e.row, e.path, e.code, e.rule_id) for e in report.errors] == expected[:cap]

report, output = lc.records.read([valid, late]).normalize(schema, options=lc.ValidationOptions(max_errors=1))
assert report.error_count == 3 and output is None
```
