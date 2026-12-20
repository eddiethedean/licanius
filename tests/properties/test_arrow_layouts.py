from dataclasses import replace
from typing import Annotated

import licanius as lc
import licanius.arrow as lca
import pyarrow as pa
import pytest
from arrow_ffi import TrackedArrowStream
from hypothesis import example, given
from hypothesis import strategies as st
from order_cases import caps, partition
from report_checks import check_paths, check_summary


class Plain(lc.ValidationModel):
    x: Annotated[int | None, lc.Ge(0)]


class Dictionary(lca.Model):
    x: Annotated[int | None, lca.Dictionary(lc.Int8), lc.Ge(0)]


class RunEnd(lca.Model):
    x: Annotated[int | None, lca.RunEndEncoded(lc.Int16), lc.Ge(0)]


VALUES = st.none() | st.integers(-2, 3)


@given(
    values=st.lists(VALUES, max_size=14),
    storage=st.sampled_from(("plain", "dictionary", "run_end")),
    offset=st.integers(0, 63),
    data=st.data(),
)
@example(values=[-1, None, -1, 2], storage="run_end", offset=9, data=None)
@example(values=[None, -1, 0], storage="dictionary", offset=7, data=None)
def test_encoded_and_offset_layouts(values, storage, offset, data):
    padded = [0] * offset + values + [0, -1]
    if storage == "dictionary":
        dictionary = [None, -2, -1, 0, 1, 2, 3, -999]
        indices = [
            None if i % 2 and value is None else dictionary.index(value)
            for i, value in enumerate(padded)
        ]
        array = pa.DictionaryArray.from_arrays(
            pa.array(indices, type=pa.int8()), pa.array(dictionary, type=pa.int64())
        )
        model = Dictionary
    elif storage == "run_end":
        ends, physical = [], []
        for i, value in enumerate(padded, start=1):
            if physical and value == physical[-1]:
                ends[-1] = i
            else:
                ends.append(i)
                physical.append(value)
        array = pa.RunEndEncodedArray.from_arrays(
            pa.array(ends, type=pa.int16()), pa.array(physical, type=pa.int64())
        )
        model = RunEnd
    else:
        array = pa.array(padded, type=pa.int64())
        model = Plain
    batch = pa.record_batch([array.slice(offset, len(values))], names=["x"])
    cuts = (
        data.draw(st.lists(st.integers(0, len(values)), max_size=5))
        if data is not None
        else [0, 1, 1]
    )
    expected = [
        (i, ("x",), "lower_bound", None)
        for i, value in enumerate(values)
        if value is not None and value < 0
    ]
    for cap in caps(data, len(expected)) if data is not None else (0, 1, 2):
        options = lc.ValidationOptions(max_errors=cap, summarize=True)
        batches = partition(batch, cuts)
        for source in (
            batch,
            TrackedArrowStream(
                pa.RecordBatchReader.from_batches(batch.schema, batches)
            ),
        ):
            report = lc.arrow.read(source).validate(model, options=options)
            check_paths(report, expected, len(values), cap, summarize=True)
            check_summary(report, ((0, code) for _, _, code, _ in expected))
            if isinstance(source, TrackedArrowStream):
                assert source.stream_releases == 1 and source.batch_releases == (
                    1,
                ) * len(batches)
    assert array.to_pylist() == padded


class Projection(lc.ValidationModel, extra="ignore"):
    x: Annotated[int, lc.Alias("X", accept=("old",))]
    y: int


@given(
    values=st.lists(st.integers(-2, 4), min_size=1, max_size=8),
    offset=st.integers(0, 5),
    names=st.sampled_from(("alias", "python")),
)
@example(values=[2, 3], offset=2, names="python")
def test_projection_shared_buffer_accounting(values, offset, names):
    padded = [0] * offset + values + [1]
    array = pa.array(padded, type=pa.int64()).slice(offset, len(values))
    fields = pa.schema(
        [
            pa.field("old", pa.int64(), nullable=False, metadata={b"key": b"original"}),
            pa.field("ignored", pa.int64()),
            pa.field("y", pa.int64()),
        ]
    )
    batch = pa.RecordBatch.from_arrays([array, array, array], schema=fields)
    key = "X" if names == "alias" else "x"
    # Table, batch, two array nodes, output names, and one full backing span per retained reference.
    cost = 64 + 64 + 2 * 64 + 2 + 2 * 8 * len(padded)
    table = pa.Table.from_batches([batch])
    with pytest.raises(lc.LimitExceededError, match="max_output_bytes"):
        lc.arrow.read(table).normalize(Projection, names=names, max_output_bytes=cost - 1)
    report, output = lc.arrow.read(table).normalize(
        Projection, names=names, max_output_bytes=cost
    )
    assert report.valid and output.to_pylist() == [
        {key: value, "y": value} for value in values
    ]
    assert output.schema[0] == fields[0].with_name(key)
    assert output.schema[0].metadata == {b"key": b"original"}
    assert output.schema[0].nullable is False
    assert output.column(0).chunk(0).buffers()[1].address == array.buffers()[1].address
    assert batch.column(0).to_pylist() == values


@given(length=st.integers(0, 7), cap=st.integers(0, 5), limit=st.integers(0, 7))
def test_arrow_reservation_and_batch_probe(length, cap, limit):
    batch = pa.record_batch([pa.array([], type=pa.int64())], names=["x"])
    options = lc.ValidationOptions(max_errors=cap, summarize=True)

    def stream():
        return TrackedArrowStream(
            pa.RecordBatchReader.from_batches(batch.schema, [batch] * length)
        )

    source = stream()
    reader = lc.arrow.read(source, max_batches=limit)
    required = reader.estimate_workspace(Plain, options=options).required_bytes
    with pytest.raises(lc.MemoryBudgetError):
        reader.validate(
            Plain, options=replace(options, max_workspace_bytes=required - 1)
        )
    assert not reader.exhausted and source.batch_releases == ()
    exact = replace(options, max_workspace_bytes=required)
    if length > limit:
        with pytest.raises(lc.LimitExceededError, match="max_batches"):
            reader.validate(Plain, options=exact)
    else:
        report = reader.validate(Plain, options=exact)
        assert report.valid and report.workspace.managed_bytes == required
    assert reader.exhausted and source.stream_releases == 1
    assert source.batch_releases == (1,) * min(length, limit + 1)


@given(
    values=st.lists(st.integers(0, 5), min_size=1, max_size=6),
    late_failure=st.booleans(),
)
@example(values=[1, 2], late_failure=True)
def test_stream_normalization_releases_owners(values, late_failure):
    batch = pa.record_batch([pa.array(values, type=pa.int64())], names=["x"])
    tail = pa.record_batch(
        [pa.array([-1] if late_failure else [1], type=pa.int64())], names=["x"]
    )
    live = TrackedArrowStream(
        pa.RecordBatchReader.from_batches(batch.schema, [batch, tail])
    )
    reader = lc.arrow.read(live)
    with reader:
        report, output = reader.normalize(Plain)
    assert live.stream_releases == 1
    if late_failure:
        assert output is None and report.error_count == 1
    else:
        assert report.valid and output.to_pylist() == [{"x": n} for n in [*values, 1]]
        del output
    assert live.batch_releases == (1, 1)
    assert batch.column(0).to_pylist() == values


@given(failure_after=st.integers(0, 5), cap=st.integers(0, 2))
@example(failure_after=2, cap=0)
def test_arrow_producer_failure_on_exhaustion_probe(failure_after, cap):
    batch = pa.record_batch([pa.array([-1], type=pa.int64())], names=["x"])
    trace = []

    def producer():
        for i in range(failure_after):
            trace.append(i)
            yield batch
        trace.append("fail")
        raise OSError("probe")

    live = TrackedArrowStream(
        pa.RecordBatchReader.from_batches(batch.schema, producer())
    )
    reader = lc.arrow.read(live, max_batches=failure_after)
    with pytest.raises(lc.ProducerError):
        reader.validate(Plain, options=lc.ValidationOptions(max_errors=cap))
    assert trace == [*range(failure_after), "fail"]
    assert live.stream_releases == 1 and live.batch_releases == (1,) * failure_after
    assert reader.exhausted
