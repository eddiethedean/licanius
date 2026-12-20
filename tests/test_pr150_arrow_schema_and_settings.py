"""Regression tests for Arrow metadata handling and settings declarations."""

from typing import Annotated
import tracemalloc

import licanius as lc
import pytest


class Count(lc.ValidationModel):
    count: int


class Nested(lc.ValidationModel):
    rows: list[Count]


class Exact(lc.ValidationModel):
    day: lc.Date32


def read_result(source, operation, *, model=Count, coerce=False):
    reader = lc.arrow.read(source, text_sources={"count": lc.Utf8} if coerce else None)
    if operation == "check_schema":
        return reader.check_schema(model, source, coerce=coerce)
    return getattr(reader, operation)(model, coerce=coerce)


def arrow_names_source(pa, name, shape):
    field = pa.field(name, pa.int64())
    data_type = pa.struct([field])
    if shape == "type":
        return data_type
    if shape == "field":
        return pa.field("root", data_type)
    if shape == "schema":
        return pa.schema([field])
    values = pa.array([7], type=pa.int64())
    struct = pa.StructArray.from_arrays([values], fields=[field])
    if shape == "array":
        return struct
    if shape == "chunked":
        return pa.chunked_array([struct])
    if shape == "reader":
        batch = pa.RecordBatch.from_arrays([values], schema=pa.schema([field]))
        return pa.RecordBatchReader.from_batches(batch.schema, [batch])
    return pa.Table.from_arrays([values], schema=pa.schema([field]))


@pytest.mark.parametrize("shape, operation", [
    ("array", "validate"), ("array", "normalize"), ("chunked", "validate"),
    ("chunked", "normalize"), ("type", "check_schema"), ("field", "check_schema"),
    ("schema", "check_schema"), ("reader", "validate"), ("table", "normalize"),
])
def test_arrow_names_survive_c_data_exactly(shape, operation):
    pa = pytest.importorskip("pyarrow")
    source = arrow_names_source(pa, "count\0suffix", shape)
    with pytest.raises(lc.UnsupportedInputError, match="NUL"):
        read_result(source, operation)
    result = read_result(arrow_names_source(pa, "count", shape), operation)
    if operation == "normalize":
        report, table = result
        assert report.valid and table.to_pylist() == [{"count": 7}]
    else:
        assert result.valid


@pytest.mark.parametrize("operation", ["check_schema", "validate", "normalize"])
def test_bad_arrow_utf8_raises_public_input_error(operation):
    pa = pytest.importorskip("pyarrow")
    shape = "schema" if operation == "check_schema" else "table"
    with pytest.raises(lc.UnsupportedInputError, match="invalid UTF-8"):
        read_result(arrow_names_source(pa, b"\xff", shape), operation)


def peak_arrow_name_allocations(pa, name):
    schema = pa.schema([(name, pa.int64())])
    reader = lc.arrow.read(None)
    options = lc.ValidationOptions(max_errors=0)
    reader.check_schema(Count, schema, options=options)
    was_tracing = tracemalloc.is_tracing()
    if not was_tracing:
        tracemalloc.start()
    try:
        tracemalloc.reset_peak()
        start, _ = tracemalloc.get_traced_memory()
        report = reader.check_schema(Count, schema, options=options)
        _, peak = tracemalloc.get_traced_memory()
        return peak - start, report
    finally:
        if not was_tracing:
            tracemalloc.stop()


def test_arrow_name_probe_keeps_python_allocations_bounded():
    pa = pytest.importorskip("pyarrow")
    small, baseline = peak_arrow_name_allocations(pa, "a")
    large, report = peak_arrow_name_allocations(pa, "a" * 5_000_000)
    assert report.error_count == baseline.error_count == 2
    assert report.workspace == baseline.workspace
    assert large < small + 64 * 1024


class UntouchedSource:
    def __arrow_c_stream__(self, requested_schema=None):
        pytest.fail("unsupported normalization acquired the source")


def interval_model(interval, nested, name="duration"):
    model = type("Interval", (lc.ValidationModel,), {"__annotations__": {name: interval}})
    if not nested:
        return model, (name,)
    return type("Nested", (lc.ValidationModel,), {"__annotations__": {"items": list[model]}}), ("items", name)


def interval_reason(model):
    reader = lc.arrow.read(UntouchedSource())
    reason = reader.check_support(model, operation="normalize").reason
    assert reason is not None and reason.feature == "arrow_interval_output"
    assert reader.estimate_workspace(model, operation="normalize") == reason
    report, output = reader.normalize(model)
    assert report.unsupported == reason and output is None
    assert reader.check_support(model, operation="validate").supported
    assert reader.check_support(model, operation="check_schema").supported
    return reason


@pytest.mark.parametrize("interval", [lc.YearMonthInterval, lc.DayTimeInterval])
@pytest.mark.parametrize("nested", [False, True])
def test_unrepresentable_interval_output_is_rejected_without_acquisition(interval, nested):
    model, path = interval_model(interval, nested)
    assert interval_reason(model).path == path


def metadata_case(pa, layout):
    if layout == "nested":
        return Nested, pa.schema([("rows", pa.list_(pa.struct([("count", pa.int64())])))]), False
    if layout == "exact":
        return Exact, pa.schema([("day", pa.date32())]), False
    if layout == "text":
        return Count, pa.schema([("count", pa.string())]), True
    return Count, pa.schema([("count", pa.int64())]), False


def matching_metadata_workspace(pa, layout, cap, workers, summarize):
    model, schema, coerce = metadata_case(pa, layout)
    reader = lc.arrow.read(None, workers=workers, text_sources={"count": lc.Utf8} if coerce else None)
    options = lc.ValidationOptions(max_errors=cap, summarize=summarize)
    estimate = reader.estimate_workspace(model, operation="check_schema", coerce=coerce, options=options)
    assert isinstance(estimate, lc.WorkspaceEstimate) and estimate.required_bytes is not None
    assert estimate.effective_workers_upper_bound == 1
    assert estimate.requested_workers == workers
    exact = lc.ValidationOptions(max_errors=cap, summarize=summarize, max_workspace_bytes=estimate.required_bytes)
    report = reader.check_schema(model, schema, coerce=coerce, options=exact)
    assert report.valid and report.workspace.managed_bytes == estimate.required_bytes
    assert report.workspace.categories == estimate.categories
    short = lc.ValidationOptions(max_errors=cap, summarize=summarize, max_workspace_bytes=estimate.required_bytes - 1)
    with pytest.raises(lc.MemoryBudgetError) as exc:
        reader.check_schema(model, schema, coerce=coerce, options=short)
    assert exc.value.required_bytes == estimate.required_bytes


@pytest.mark.parametrize("layout", ["flat", "nested", "exact", "text"])
@pytest.mark.parametrize("cap", [0, 100])
def test_metadata_estimate_matches_checked_reservation(layout, cap):
    matching_metadata_workspace(pytest.importorskip("pyarrow"), layout, cap, 4, True)


@pytest.mark.parametrize("alias", [lc.PositiveInt, lc.NonEmptyStr])
def test_model_annotation_alias_is_rejected_as_settings_metadata(alias):
    class Settings(lc.BaseSettings):
        value: Annotated[int | None, alias] = None

    with pytest.raises(TypeError, match="Settings.value.*not supported"):
        Settings()


@pytest.mark.parametrize("hook", ["__init__", "__post_init__"])
def test_annotation_alone_cannot_reserve_a_settings_constructor_hook(hook):
    with pytest.raises(TypeError, match="cannot declare"):
        type("Settings", (lc.records.Settings,), {
            "__annotations__": {hook: int, "value": Annotated[int, lc.Gt(0)]},
            "value": -1,
        })
