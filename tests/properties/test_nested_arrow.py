import licanius as lc
import pyarrow as pa
from hypothesis import example, given
from hypothesis import strategies as st
from order_cases import ORDERS, TWO_FAILURES, caps, partition
from order_models import RULES, Order
from order_oracle import order_oracle
from report_checks import check_paths, check_summary

SCHEMA = Order.compile(predicates=RULES)
LAYOUT = pa.list_(
    pa.struct([(name, pa.int64()) for name in ("qty.ordered", "shipped", "price")])
)


@given(rows=ORDERS, data=st.data(), workers=st.sampled_from((1, 2, 4)))
@example(rows=TWO_FAILURES, data=None, workers=4)
@example(rows=[], data=None, workers=1)
def test_nested_arrow_partitions(rows, data, workers):
    expected = order_oracle(rows)
    padding = [{"qty.ordered": 0, "shipped": 4, "price": -1}]
    column = pa.array([padding, *(row["lines"] for row in rows), padding], type=LAYOUT)
    batch = pa.record_batch([column.slice(1, len(rows))], names=["lines"])
    cuts = (
        data.draw(st.lists(st.integers(0, len(rows)), max_size=6))
        if data is not None
        else [1, 1]
        if rows
        else [0]
    )
    for cap in caps(data, len(expected)) if data is not None else (0, 1, 2):
        options = lc.ValidationOptions(max_errors=cap, summarize=True)
        with pa.RecordBatchReader.from_batches(
            batch.schema, partition(batch, cuts)
        ) as stream:
            for source in (batch, stream):
                report = lc.arrow.read(source, workers=workers).validate(
                    SCHEMA, options=options
                )
                check_paths(report, expected, len(rows), cap, summarize=True)
                check_summary(report, ((0, code) for _, _, code, _ in expected))
