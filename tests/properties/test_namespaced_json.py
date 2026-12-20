import json

import licanius as lc
import pytest
from hypothesis import given

from reader_cases import caps, check_report, values_strategy


@given(values=values_strategy, cap=caps)
def test_namespaced_json_matches_independent_counts(values, cap):
    pytest.importorskip("licanius_json")
    rows = [{"x": value} for value in values]
    output = check_report(lc.json.read(json.dumps(rows).encode()), values, cap)
    if output is not None:
        assert output == rows
