"""Arrow acquisition, metadata fidelity, and settings regressions."""

from typing import Annotated
import tracemalloc

import licanius as lc
import pytest


class Row(lc.ValidationModel):
    count: int


class Projected(Row, extra="ignore"):
    pass


def arrow_operation(source, operation, model, *, options=None):
    reader = lc.arrow.read(source)
    if operation == "check_schema":
        metadata = getattr(source, "schema", source)
        return reader.check_schema(model, metadata, options=options)
    return getattr(reader, operation)(model, options=options)


def assert_rebound_nul(pa, name, wrapped):
    metadata = pa.struct([(name, pa.int64())])
    if wrapped:
        metadata = pa.field("row", metadata)
    with pytest.raises(lc.UnsupportedInputError, match="NUL"):
        arrow_operation(metadata, "check_schema", Projected)


@pytest.mark.parametrize("wrapped", [False, True])
def test_rebound_metadata_rejects_nul_before_import(wrapped):
    pa = pytest.importorskip("pyarrow")
    assert_rebound_nul(pa, "count\0suffix", wrapped)
    struct = pa.struct([("count", pa.int64())])
    metadata = pa.field("row", struct) if wrapped else struct
    assert arrow_operation(metadata, "check_schema", Projected).valid


def assert_root_extension_rejected(pa, operation, extra, marker):
    source = pa.table({"count": [1], extra: [2]}).replace_schema_metadata(
        {b"ARROW:extension:name": marker, b"ARROW:extension:metadata": b"\xff"}
    )
    with pytest.raises(lc.UnsupportedInputError, match="root may not be an extension"):
        arrow_operation(source, operation, Projected, options=lc.ValidationOptions(max_errors=0))


@pytest.mark.parametrize("operation", ["check_schema", "validate", "normalize"])
def test_projection_cannot_drop_root_extension_marker(operation):
    assert_root_extension_rejected(pytest.importorskip("pyarrow"), operation, "ignored", b"unregistered.root")


def assert_extension_metadata_stays_opaque(pa, operation, marker, payload, model=Row):
    field = pa.field("count", pa.int64(), metadata={
        b"ARROW:extension:name": marker, b"ARROW:extension:metadata": payload,
    })
    source = pa.Table.from_arrays([pa.array([1], type=pa.int64())], schema=pa.schema([field]))
    result = arrow_operation(source, operation, model)
    if operation == "normalize":
        report, output = result
        assert output is None
    else:
        report = result
    assert report.stage == "metadata"
    issue, = report.errors
    assert issue.code == "physical_type" and issue.field == "count"


@pytest.mark.parametrize("operation", ["check_schema", "validate", "normalize"])
def test_name_probe_does_not_deserialize_extension_metadata(operation):
    pa = pytest.importorskip("pyarrow")
    calls = []

    class Extension(pa.ExtensionType):
        def __init__(self):
            super().__init__(pa.int64(), "licanius.test.opaque")

        def __arrow_ext_serialize__(self):
            return b""

        @classmethod
        def __arrow_ext_deserialize__(cls, storage_type, serialized):
            calls.append(serialized)
            raise AssertionError("unexpected extension deserializer")

    extension_type = Extension()
    pa.register_extension_type(extension_type)
    try:
        assert_extension_metadata_stays_opaque(pa, operation, b"licanius.test.opaque", b"\xff", Projected)
        assert calls == []
    finally:
        pa.unregister_extension_type("licanius.test.opaque")


def assert_stream_exception_preserved(pa, operation, error, prior):
    batch = pa.record_batch({"count": [1]})

    def batches():
        yield from [batch] * prior
        raise error

    source = pa.RecordBatchReader.from_batches(batch.schema, batches())
    reader = lc.arrow.read(source)
    with pytest.raises(type(error)) as caught:
        getattr(reader, operation)(Row)
    assert caught.value is error
    assert reader.exhausted


@pytest.mark.parametrize("exception", [MemoryError, KeyboardInterrupt, SystemExit])
@pytest.mark.parametrize("operation", ["validate", "normalize"])
def test_stream_wrapper_preserves_direct_exceptions(operation, exception):
    assert_stream_exception_preserved(pytest.importorskip("pyarrow"), operation, exception("stop"), 1)


_OPERATIONS = ("check_schema", "validate", "normalize")


def assert_null_root_rejected(pa, operation, model, shape, values):
    source = pa.array(values, type=pa.struct([("count", pa.int64())]))

    class ArrayProducer:
        def __arrow_c_array__(self, requested_schema=None):
            return source.__arrow_c_array__(requested_schema)

    candidate = source if shape == "array" else pa.chunked_array([source]) if shape == "chunked" else ArrayProducer()
    with pytest.raises(lc.UnsupportedInputError, match="root may not contain null"):
        arrow_operation(candidate, operation, model)


@pytest.mark.parametrize("model, operation", [(Row, "validate"), (Projected, "validate"), (Row, "normalize")])
@pytest.mark.parametrize("shape", ["array", "chunked", "capsule"])
def test_null_bearing_struct_root_is_an_unsupported_input(model, operation, shape):
    assert_null_root_rejected(pytest.importorskip("pyarrow"), operation, model, shape, [{"count": 1}, None])


def assert_invalid_union_metadata(rule, value, base):
    class Settings(base):
        count: Annotated[int | None, rule]

    with pytest.raises(TypeError, match=r"Settings.count.*not supported"):
        Settings(count=value)


@pytest.mark.parametrize("rule", [lc.PositiveInt | None, lc.Gt[int] | str])
def test_wrapped_licanius_metadata_is_rejected(rule):
    assert_invalid_union_metadata(rule, -1, lc.BaseSettings)

    class Allowed(lc.BaseSettings):
        count: Annotated[int, str | None]

    assert Allowed(count=-1).count == -1


def peak_rebound_allocations(pa, name, operation):
    source = pa.Table.from_arrays([pa.array([1]), pa.array([2]), pa.array([3])],
                                  names=["count", name + "a", name + "b"])
    options = lc.ValidationOptions(max_errors=0)
    arrow_operation(source, operation, Projected, options=options)
    was_tracing = tracemalloc.is_tracing()
    if not was_tracing:
        tracemalloc.start()
    try:
        tracemalloc.reset_peak()
        start, _ = tracemalloc.get_traced_memory()
        result = arrow_operation(source, operation, Projected, options=options)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        if not was_tracing:
            tracemalloc.stop()
    report = result[0] if operation == "normalize" else result
    assert report.valid and report.errors == ()
    if operation == "normalize":
        assert result[1].column_names == ["count"]
    return peak - start, report.workspace.managed_bytes


@pytest.mark.parametrize("operation", _OPERATIONS)
def test_rebinding_ignores_long_names_without_full_python_copies(operation):
    pa = pytest.importorskip("pyarrow")
    baseline, baseline_managed = peak_rebound_allocations(pa, "x", operation)
    peak, managed = peak_rebound_allocations(pa, "x" * 2_000_000, operation)
    assert peak < baseline + 128 * 1024
    assert managed == baseline_managed
