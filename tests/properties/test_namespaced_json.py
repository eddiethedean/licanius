import json

import licanius as lc
import pytest
from hypothesis import given
from hypothesis import strategies as st

from reader_cases import caps, check_report, values_strategy


@given(values=values_strategy, cap=caps)
def test_namespaced_json_matches_independent_counts(values, cap):
    pytest.importorskip("licanius_json")
    rows = [{"x": value} for value in values]
    output = check_report(lc.json.read(json.dumps(rows).encode()), values, cap)
    if output is not None:
        assert output == rows


@given(st.lists(st.one_of(st.none(), st.text(max_size=10), st.integers()), max_size=20), caps)
def test_strict_binary_nullability_and_findings(values, cap):
    pytest.importorskip("licanius_json")

    class NullableBinary(lc.ValidationModel):
        value: bytes | None

    source = json.dumps([{"value": value} for value in values]).encode()
    reader = lc.json.read(source)
    opts = lc.ValidationOptions(max_errors=cap)
    report = reader.validate(NullableBinary, options=opts)
    normalized_report, rows = reader.normalize(NullableBinary, options=opts)
    failures = [index for index, value in enumerate(values) if value is not None]
    for result in (report, normalized_report):
        assert result.error_count == len(failures) and result.rows_examined == len(values)
        assert [(issue.row, issue.code) for issue in result.errors] == [
            (index, "type_mismatch") for index in failures[:cap]
        ]
    assert rows == (None if failures else [{"value": None} for _ in values])
