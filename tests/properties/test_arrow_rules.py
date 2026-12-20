from datetime import datetime
from decimal import Decimal
from typing import Annotated

import licanius as lc
import licanius.arrow as lca
import pyarrow as pa
import pytest
from hypothesis import example, given
from hypothesis import strategies as st
from order_cases import caps, partition
from report_checks import check_data, check_paths, check_summary
from test_phase_11 import RULES, Event
from test_phase_11 import batch as event_batch
from test_phase_11 import oracle as event_oracle


@given(
    rows=st.lists(
        st.tuples(
            st.none() | st.integers(0, 3),
            st.none() | st.integers(0, 5),
            st.none() | st.sampled_from((-(2**63), -1, 0, 3, 2**63 - 1)),
        ),
        max_size=12,
    ),
    data=st.data(),
)
@example(
    rows=[(0, 0, 2**63 - 1), (0, 1, 2**63 - 1), (1, None, 0), (0, 3, None)], data=None
)
def test_ordered_rules_preserve_state_across_batches(rows, data):
    model = Event.compile(dataset_rules=RULES)
    expected = event_oracle(rows)
    batch = event_batch([(0, 9, 9), *rows]).slice(1)
    cuts = (
        data.draw(st.lists(st.integers(0, len(rows)), max_size=5))
        if data is not None
        else [1, 1, 2]
    )
    for cap in caps(data, len(expected)) if data is not None else (0, 1, 10):
        options = lc.ValidationOptions(max_errors=cap, summarize=True)
        for operation in ("validate", "normalize"):
            with pa.RecordBatchReader.from_batches(
                batch.schema, partition(batch, cuts)
            ) as stream:
                result = getattr(lc.arrow.read(stream), operation)(model, options=options)
            report = result[0] if operation == "normalize" else result
            check_data(report, len(rows), len(expected), cap, operation=operation)
            assert [
                (e.row, e.field_index, e.code, e.rule_id) for e in report.errors
            ] == expected[:cap]
            check_summary(report, ((field, code) for _, field, code, _ in expected))
            if operation == "normalize":
                if expected:
                    assert result[1] is None
                else:
                    assert result[1].to_pylist() == [
                        dict(zip(("key", "seq", "amount"), row)) for row in rows
                    ]


class Rich(lca.Model):
    tick: Annotated[datetime, lc.Timestamp("ns"), lc.Ge(lc.Ticks(0))]
    amount: Annotated[Decimal, lca.Decimal128(6, 2), lc.MultipleOf(lc.Coefficient(5))]


@given(
    st.lists(st.tuples(st.integers(-5, 5), st.integers(-999999, 999999)), max_size=10)
)
def test_decimal_coefficients_and_timestamp_ticks(rows):
    batch = pa.record_batch(
        [
            pa.array([tick for tick, _ in rows], type=pa.timestamp("ns")),
            pa.array(
                [Decimal(coefficient).scaleb(-2) for _, coefficient in rows],
                type=pa.decimal128(6, 2),
            ),
        ],
        names=["tick", "amount"],
    )
    expected = []
    for i, (tick, coeff) in enumerate(rows):
        if tick < 0:
            expected.append((i, ("tick",), "lower_bound", None))
        if coeff % 5:
            expected.append((i, ("amount",), "not_multiple_of", None))
    check_paths(lc.arrow.read(batch).validate(Rich), expected, len(rows), 100)


class Text(lc.ValidationModel):
    x: Annotated[int, lc.Ge(0)]
    label: Annotated[str, lc.MinLength(2)]


@given(
    values=st.lists(st.integers(-4, 4), max_size=8),
    label=st.sampled_from(("é", "🌱", "e\u0301", "éa", "abc", "")),
    large=st.booleans(),
)
def test_explicit_arrow_text_conversion(values, label, large):
    text_type = pa.large_string() if large else pa.string()
    descriptor = lca.LargeUtf8 if large else lc.Utf8
    labels = pa.array([label] * len(values), type=pa.string())
    text = pa.record_batch(
        [pa.array(list(map(str, values)), type=text_type), labels], names=["x", "label"]
    )
    typed = pa.record_batch(
        [pa.array(values, type=pa.int64()), labels], names=["x", "label"]
    )
    mapping = {"x": descriptor}
    assert lc.arrow.read(text, text_sources=mapping).validate(Text).stage == "metadata"
    expected = []
    for i, value in enumerate(values):
        if value < 0:
            expected.append((i, ("x",), "lower_bound", None))
        if len(label) < 2:
            expected.append((i, ("label",), "min_length", None))
    check_paths(
        lc.arrow.read(text, text_sources=mapping).validate(Text, coerce=True),
        expected,
        len(values),
        100,
    )
    check_paths(
        lc.arrow.read(typed, text_sources=mapping).validate(Text), expected, len(values), 100
    )
    report, output = lc.arrow.read(text, text_sources=mapping).normalize(Text, coerce=True)
    check_paths(report, expected, len(values), 100, operation="normalize")
    assert (None if output is None else output.to_pylist()) == (
        None if expected else [{"x": value, "label": label} for value in values]
    )
    with pytest.raises(lc.InvalidOptionError):
        lc.arrow.read(text, text_sources={"unknown": descriptor}).validate(Text, coerce=True)
