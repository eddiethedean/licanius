import licanius as lc
import licanius_api as api
from hypothesis import given

from reader_cases import Positive, caps, check_report, values_strategy


@given(values=values_strategy, cap=caps)
def test_namespaced_records_match_independent_counts(values, cap):
    rows = [{"x": value} for value in values]
    output = check_report(api.records.read(iter(rows)), values, cap)
    if output is not None:
        assert output == rows
        assert all(new is not old for new, old in zip(output, rows, strict=True))
    for row in rows:
        report, single = lc.records.read_one(row).normalize(Positive)
        assert report.valid == (row["x"] > 0)
        assert single == (row if report.valid else None)
        assert single is not row
