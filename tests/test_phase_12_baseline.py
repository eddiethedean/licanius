"""Frozen migration cases shared by installed 0.11 and 0.12 runs."""

from _legacy import legacy
import base64
import pickle
from pathlib import Path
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
            report = legacy(schema).validate_rows([{"qty": 3}, {"qty": 0}, {"qty": -1}], max_errors=cap)
        case "json":
            report = legacy(schema).validate_json(b'[{"qty":3},{"qty":0},{"qty":-1}]', max_errors=cap)
        case "arrow":
            pa = pytest.importorskip("pyarrow")
            table = pa.table({"qty": pa.array([3, 0, -1], type=pa.int64())})
            report = legacy(schema).validate_many(table, max_errors=cap)

    expected = [(1, 0, "qty", (), "lower_bound", None), (2, 0, "qty", (), "lower_bound", None)]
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
    report = legacy(schema).validate_rows(source)
    assert (report.error_count, report.rows_examined) == (1, 1)
    assert [(e.row, e.path, e.code, e.rule_id) for e in report.errors] == [
        (0, ("products", 1), "predicate_failed", "ship_limit"),
    ]


def test_ordered_migration_and_source_access():
    pa = pytest.importorskip("pyarrow")
    schema = Quantity.compile(dataset_rules=(lc.Monotonic("sequence", lc.FieldRef("qty")),))
    source = iter([{"qty": 3}, {"qty": 0}, {"qty": -1}])
    if not hasattr(schema, "check_support"):
        with pytest.raises(lc.UnsupportedInputError):
            legacy(schema).validate_rows(source, max_errors=0)
    else:
        report = legacy(schema).validate_rows(source, max_errors=0)
        assert report.status == "unsupported" and report.error_count is None
        assert report.unsupported.feature == "ordered_dataset"
    assert next(source) == {"qty": 3}
    batch = pa.record_batch([pa.array([3, 0, -1], type=pa.int64())], names=["qty"])
    report = legacy(schema).validate_many(pa.RecordBatchReader.from_batches(batch.schema, [batch]))
    assert report.error_count == 4
    assert [(issue.row, issue.rule_id) for issue in report.errors] == [
        (1, None), (1, "sequence"), (2, None), (2, "sequence"),
    ]


def test_metadata_mismatch():
    pa = pytest.importorskip("pyarrow")
    schema = Quantity.compile()
    report = legacy(schema).check_schema(pa.schema([("qty", pa.int32())]))
    assert report.issue_count == 1 and not report.valid
    issue, = report.issues
    assert (issue.code, issue.expected_type, issue.actual_type) == (
        "physical_type", "Int64", "Int32",
    )


def test_conversion_and_late_failure():
    schema = Quantity.compile()
    report, rows = legacy(schema).coerce_json(b'[{"qty":"3"}]')
    assert report.valid and rows == [{"qty": 3}]
    report, rows = legacy(schema).coerce_json(b'[{"qty":"3"},{"qty":"0"}]')
    assert report.error_count == 1 and rows is None
    with pytest.raises(lc.JsonDocumentError) as failure:
        legacy(schema).coerce_json(b'[{"qty":"0"}]x', max_errors=0)
    assert (failure.value.code, failure.value.byte_offset) == ("trailing_input", 13)


def test_trusted_011_report_fixture():
    # Decode only the fixed fixture committed to this repository.
    path = Path(__file__).parent / "fixtures" / "phase12" / "report-0.11.0.base64"
    report = pickle.loads(base64.b64decode(path.read_bytes()))
    assert type(report) is lc.ValidationReport
    assert (report.rows_examined, report.error_count, report.valid, report.truncated) == (
        3, 2, False, True,
    )
    assert findings(report) == [(1, 0, "qty", (), "lower_bound", None)]
