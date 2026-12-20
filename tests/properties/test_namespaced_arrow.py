import licanius as lc
import pyarrow as pa
from hypothesis import given
from hypothesis import strategies as st

from reader_cases import caps, check_report, values_strategy


@given(values=values_strategy, cap=caps, split=st.integers(0, 16))
def test_namespaced_arrow_batches_match_independent_counts(values, cap, split):
    batches = [
        pa.record_batch({"x": pa.array(part, type=pa.int64())})
        for part in (values[:split], values[split:])
    ]
    output = check_report(lc.arrow.read(pa.Table.from_batches(batches)), values, cap)
    if output is not None:
        assert output.to_pylist() == [{"x": value} for value in values]
