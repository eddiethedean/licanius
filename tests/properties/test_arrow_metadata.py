from typing import Annotated

import licanius as lc
import pyarrow as pa
from arrow_ffi import TrackedArrowStream
from hypothesis import event, example, given
from hypothesis import strategies as st
from order_cases import caps
from report_checks import check_summary


class Row(lc.ValidationModel):
    x: Annotated[int, lc.Alias("X", accept=("alt",))]
    y: int


@st.composite
def layout_cases(draw):
    alias = draw(st.sampled_from(("X", "alt")))
    shape = draw(
        st.sampled_from(
            ("matching", "widths", "reordered", "missing_and_extra", "forbidden")
        )
    )
    columns = [(alias, pa.int64()), ("y", pa.int64())]
    expected = []
    if shape == "widths":
        for index in draw(
            st.lists(st.integers(0, 1), min_size=1, unique=True).map(sorted)
        ):
            name, _ = columns[index]
            columns[index] = name, pa.int32()
            expected.append(
                (
                    index,
                    ("x", "y")[index],
                    "physical_type",
                    name,
                    index,
                    "Int64",
                    "Int32",
                )
            )
    elif shape == "reordered":
        columns.reverse()
        expected = [
            (0, "x", "field_order", alias, 1, None, None),
            (1, "y", "field_order", "y", 0, None, None),
        ]
    elif shape == "missing_and_extra":
        names = draw(
            st.lists(st.sampled_from(("z", "a.b", "é")), min_size=1, unique=True)
        )
        columns = [(name, pa.int64()) for name in names] + [columns[0]]
        expected = [(1, "y", "missing_field", None, None, "Int64", None)] + [
            (None, None, "extra_field", name, i, None, None)
            for i, name in enumerate(names)
        ]
    elif shape == "forbidden":
        columns[0] = "x", pa.int64()
        expected = [(0, "x", "forbidden_name", "x", 0, None, None)]
    return columns, expected


@given(layout=layout_cases(), length=st.integers(0, 6), data=st.data())
@example(
    layout=(
        [("X", pa.int32()), ("y", pa.int64())],
        [(0, "x", "physical_type", "X", 0, "Int64", "Int32")],
    ),
    length=0,
    data=None,
)
def test_metadata_matches_operations(layout, length, data):
    columns, expected = layout
    schema = pa.schema(columns)
    batch = pa.RecordBatch.from_arrays(
        [pa.array([0] * length, type=field.type) for field in schema], schema=schema
    )
    for cap in caps(data, len(expected)) if data is not None else (0, 1, 2):
        if length == 0 and expected:
            event("empty metadata mismatch")
        options = lc.ValidationOptions(max_errors=cap, summarize=True)
        for operation in ("validate", "normalize"):
            live = TrackedArrowStream(
                pa.RecordBatchReader.from_batches(schema, [batch])
            )
            reader = lc.arrow.read(live)
            metadata = reader.check_schema(Row, schema, options=options)
            assert (
                not reader.exhausted
                and live.stream_releases == 0
                and live.batch_releases == ()
            )
            result = getattr(reader, operation)(Row, options=options)
            report = result[0] if operation == "normalize" else result
            assert (
                report.operation == operation and metadata.operation == "check_schema"
            )
            assert reader.exhausted and live.stream_releases == 1
            assert report.stage == ("metadata" if expected else "data")
            assert report.rows_examined == (0 if expected else length)
            for observed in (metadata, report):
                assert observed.valid is (not expected)
                assert observed.error_count == len(expected) and observed.truncated is (
                    len(expected) > cap
                )
                assert [
                    (
                        e.field_index,
                        e.field,
                        e.code,
                        e.source_name,
                        e.source_index,
                        e.expected_type,
                        e.actual_type,
                    )
                    for e in observed.errors
                ] == expected[:cap]
                assert all(
                    e.scope == "schema"
                    and e.row is None
                    and e.path == ((e.field,) if e.field else ())
                    for e in observed.errors
                )
                check_summary(observed, ((row[0], row[2]) for row in expected))
            if expected:
                assert live.batch_releases == ()
                if operation == "normalize":
                    assert result[1] is None
            elif operation == "normalize":
                assert result[1].to_pylist() == [{"x": 0, "y": 0}] * length
                del result
                assert live.batch_releases == (1,)


class Child(lc.ValidationModel):
    quantity: Annotated[int, lc.Alias("qty")]


class Nested(lc.ValidationModel):
    order: Child


@given(st.integers(0, 5), st.integers(0, 2), st.sampled_from(("qty", "quantity")))
def test_nested_metadata_coordinates(length, cap, name):
    child = pa.struct([(name, pa.int32())])
    batch = pa.record_batch(
        [pa.array([{name: 1}] * length, type=child)], names=["order"]
    )
    options = lc.ValidationOptions(max_errors=cap, summarize=True)
    # A differing nested physical layout is attributed to the containing column.
    expected_code = "physical_type"
    reader = lc.arrow.read(batch)
    for report in (
        reader.check_schema(Nested, batch.schema, options=options),
        reader.validate(Nested, options=options),
    ):
        assert (
            report.stage == "metadata"
            and report.rows_examined == 0
            and report.error_count == 1
        )
        assert report.truncated is (cap == 0)
        assert [
            (e.field_index, e.path, e.code, e.source_name, e.source_index)
            for e in report.errors
        ] == [(0, ("order",), expected_code, "order", 0)][:cap]
        check_summary(report, [(0, expected_code)])
