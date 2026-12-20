"""Reader conformance on installed adapters."""


from typing import Annotated

import licanius as lc
import pytest


class Quantity(lc.ValidationModel):
    qty: Annotated[lc.Int64, lc.Ge(1)]


class Shipment(lc.ValidationModel):
    ordered: Annotated[lc.Int64, lc.Alias("qty.ordered")]
    shipped: lc.Int64


class Order(lc.ValidationModel):
    products: list[Shipment]


def findings(report):
    return [(e.row, e.field_index, e.field, e.path, e.code, e.rule_id) for e in report.errors]


@pytest.mark.parametrize("cap", [0, 1, 100, 101])
@pytest.mark.parametrize("route", ["records", "json", "arrow"])
def test_flat_cap(route, cap):
    schema = Quantity.compile()
    match route:
        case "records":
            report = lc.records.read([{"qty": 3}, {"qty": 0}, {"qty": -1}]).validate(
                schema, options=lc.ValidationOptions(max_errors=cap)
            )
        case "json":
            report = lc.json.read(b'[{"qty":3},{"qty":0},{"qty":-1}]').validate(
                schema, options=lc.ValidationOptions(max_errors=cap)
            )
        case "arrow":
            pa = pytest.importorskip("pyarrow")
            table = pa.table({"qty": pa.array([3, 0, -1], type=pa.int64())})
            report = lc.arrow.read(table).validate(schema, options=lc.ValidationOptions(max_errors=cap))

    expected = [(1, 0, "qty", ("qty",), "lower_bound", None), (2, 0, "qty", ("qty",), "lower_bound", None)]
    assert (report.rows_examined, report.error_count, report.valid) == (3, 2, False)
    assert report.truncated == (cap < 2)
    assert findings(report) == expected[:cap]


def test_nested_predicate_and_alias():
    rule = lc.ItemPredicate(
        "ship_limit",
        lc.FieldRef("products"),
        lc.Compare(lc.FieldRef("shipped"), "<=", lc.FieldRef("ordered")),
    )
    schema = Order.compile(predicates=(rule,))
    source = [{"products": [{"qty.ordered": 4, "shipped": 1}, {"qty.ordered": 1, "shipped": 4}]}]
    report = lc.records.read(source).validate(schema)
    assert (report.error_count, report.rows_examined) == (1, 1)
    assert [(e.row, e.path, e.code, e.rule_id) for e in report.errors] == [
        (0, ("products", 1), "predicate_failed", "ship_limit"),
    ]


def test_metadata_mismatch():
    pa = pytest.importorskip("pyarrow")
    schema = Quantity.compile()
    report = lc.arrow.read(None).check_schema(schema, pa.schema([('qty', pa.int32())]))
    assert report.error_count == 1 and not report.valid
    issue, = report.errors
    assert (issue.code, issue.expected_type, issue.actual_type) == (
        "physical_type", "Int64", "Int32",
    )


def test_conversion_and_late_failure():
    schema = Quantity.compile()
    report, rows = lc.json.read(b'[{"qty":"3"}]').normalize(schema, coerce=True, names='alias')
    assert report.valid and rows == [{"qty": 3}]
    report, rows = lc.json.read(b'[{"qty":"3"},{"qty":"0"}]').normalize(schema, coerce=True, names='alias')
    assert report.error_count == 1 and rows is None
    with pytest.raises(lc.JsonDocumentError) as failure:
        lc.json.read(b'[{"qty":"0"}]x').normalize(
            schema, coerce=True, names="alias", options=lc.ValidationOptions(max_errors=0)
        )
    assert (failure.value.code, failure.value.byte_offset) == ("trailing_input", 13)
