import json

import licanius as lc
import licanius_api as api
import pytest
from hypothesis import given
from hypothesis import strategies as st


class Positive(lc.ValidationModel):
    x = lc.Int64().where(lc.Gt(0))


_values = st.lists(st.integers(-5, 5), max_size=16)
_caps = st.integers(0, 20)


def check_report(reader, values, cap):
    report, output = reader.normalize(Positive, options=lc.ValidationOptions(max_errors=cap))
    failures = [(i, "x", "lower_bound") for i, value in enumerate(values) if value <= 0]
    assert report.error_count == len(failures)
    assert [(e.row, e.field, e.code) for e in report.errors] == failures[:cap]
    assert (output is None) == bool(failures)
    return output


@given(values=_values, cap=_caps)
def test_namespaced_records_and_json_match_independent_counts(values, cap):
    rows = [{"x": value} for value in values]
    output = check_report(api.records.read(iter(rows)), values, cap)
    if output is not None:
        assert output == rows
        assert all(new is not old for new, old in zip(output, rows, strict=True))
    output = check_report(lc.json.read(json.dumps(rows).encode()), values, cap)
    if output is not None:
        assert output == rows
    for row in rows:
        report, single = lc.records.read_one(row).normalize(Positive)
        assert report.valid == (row["x"] > 0)
        assert single == (row if report.valid else None)
        assert single is not row


@given(values=_values, cap=_caps, split=st.integers(0, 16))
def test_namespaced_arrow_batches_match_independent_counts(values, cap, split):
    pa = pytest.importorskip("pyarrow")
    batches = [
        pa.record_batch({"x": pa.array(part, type=pa.int64())})
        for part in (values[:split], values[split:])
    ]
    output = check_report(lc.arrow.read(pa.Table.from_batches(batches)), values, cap)
    if output is not None:
        assert output.to_pylist() == [{"x": value} for value in values]
