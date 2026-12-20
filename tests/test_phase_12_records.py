"""Conformance cases at the installed records boundary."""


from typing import Annotated

import pytest

import licanius as lc


class Order(lc.ValidationModel):
    qty: Annotated[lc.Int64, lc.Ge(1)]


class NestedOrder(lc.ValidationModel):
    records: list[Order]


def test_records_budget_one_extra_pull_and_producer_failure():
    schema = Order.compile()
    calls = []

    def rows(fail=False):
        calls.append(1)
        yield {"qty": 2}
        calls.append(2)
        if fail:
            raise RuntimeError("producer failure")
        yield {"qty": 0}
        pytest.fail("probed more than one row beyond the limit")

    required = lc.records.read([]).estimate_workspace(schema, options=lc.ValidationOptions(max_errors=0)).required_bytes
    with pytest.raises(lc.MemoryBudgetError) as error:
        lc.records.read(rows(), max_rows=1).validate(
            schema, options=lc.ValidationOptions(max_workspace_bytes=required - 1, max_errors=0)
        )
    assert error.value.required_bytes == required
    assert not calls
    with pytest.raises(lc.LimitExceededError) as error:
        lc.records.read(rows(), max_rows=1).validate(
            schema, options=lc.ValidationOptions(max_workspace_bytes=required, max_errors=0)
        )
    assert calls == [1, 2] and error.value.limit_name == "max_rows"
    calls.clear()
    with pytest.raises(lc.ProducerError) as error:
        lc.records.read(rows(fail=True), max_rows=1).validate(
            schema, options=lc.ValidationOptions(max_workspace_bytes=required, max_errors=0)
        )
    assert calls == [1, 2] and isinstance(error.value.__cause__, RuntimeError)


def test_records_single_nested_reports_and_path_copying_are_atomic():
    schema = NestedOrder.compile()
    good, convertible = {"qty": 2}, {"qty": "3"}
    row = {"records": [good, convertible]}
    strict = lc.records.read_one(row).validate(schema, options=lc.ValidationOptions(summarize=True))
    assert lc.records.read([row]).validate(schema, options=lc.ValidationOptions(summarize=True)) == strict
    assert strict.errors[0].path == ("records", 1, "qty")
    assert strict.errors[0].render_path() == "records[1].qty"
    assert lc.records.read_one(row).validate(schema, coerce=True).valid
    report, output = lc.records.read([row]).normalize(schema, coerce=True)
    assert report.valid and output == [{"records": [{"qty": 2}, {"qty": 3}]}]
    assert output[0]["records"][0] == good and output[0]["records"][0] is not good
    assert row["records"][1] is convertible and convertible["qty"] == "3"
    report, output = lc.records.read([row, {"records": [{"qty": "0"}]}]).normalize(
        schema, coerce=True, options=lc.ValidationOptions(max_errors=0)
    )
    assert report.status == "invalid" and report.error_count == 1 and output is None
    assert row["records"][0] is good


def test_records_ordered_preparation_never_observes_an_iterable():
    schema = Order.compile(dataset_rules=(lc.Monotonic("declared_order", lc.FieldRef("qty")),))

    class Unread:
        def __iter__(self):
            pytest.fail("iterated an unsupported source")

    report = lc.records.read(Unread()).validate(schema, options=lc.ValidationOptions(max_errors=0))
    assert report.unsupported == lc.records.read([]).check_support(schema).reason
    assert report.unsupported.rule_id == "declared_order"
    assert report.status == "unsupported" and report.error_count is None
