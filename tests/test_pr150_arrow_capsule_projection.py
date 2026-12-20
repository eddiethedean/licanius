"""Arrow capsule projection and metadata boundary regressions."""

from typing import Annotated

import licanius as lc
import pytest

from test_pr150_arrow_source_boundary import Projected, Row, arrow_operation


class ArraySource:
    def __init__(self, array):
        self.array = array

    def __arrow_c_array__(self, requested_schema=None):
        assert requested_schema is None
        return self.array.__arrow_c_array__()


class StreamSource:
    def __init__(self, batches):
        self.batches = batches

    def __arrow_c_stream__(self, requested_schema=None):
        assert requested_schema is None
        return self.batches.__arrow_c_stream__()


class SchemaSource:
    def __init__(self, actual, advertised=None):
        self.actual = actual
        self.schema = advertised
        self.exports = 0

    def __arrow_c_schema__(self):
        self.exports += 1
        return self.actual.__arrow_c_schema__()


def assert_ignored_nested_name_rejected(pa, invalid, operation, transport):
    child = pa.StructArray.from_arrays([pa.array([1])], fields=[pa.field(invalid, pa.int64())])
    batch = pa.record_batch([pa.array([5]), child], names=["count", "ignored"])
    producer = ArraySource(batch) if transport == "array" else StreamSource(batch)
    with pytest.raises(lc.UnsupportedInputError, match="invalid UTF-8"):
        arrow_operation(producer, operation, Projected)


@pytest.mark.parametrize("transport", ["array", "stream"])
@pytest.mark.parametrize("operation", ["validate", "normalize"])
def test_projection_checks_nested_names_before_dropping_columns(transport, operation):
    assert_ignored_nested_name_rejected(pytest.importorskip("pyarrow"), b"\xff", operation, transport)


def assert_opaque_extension_mismatch(pa, form, payload, operation, marker=b"arrow.uuid"):
    field = pa.field("count", pa.int64(), metadata={
        b"ARROW:extension:name": marker, b"ARROW:extension:metadata": payload,
    })
    array = pa.StructArray.from_arrays([pa.array([1])], fields=[field])
    batch = pa.RecordBatch.from_struct_array(array)
    if operation == "check_schema":
        source = array.type if form == "struct" else pa.field("root", array.type) if form == "field" else SchemaSource(batch.schema)
    else:
        source = (array if form == "struct" else pa.chunked_array([array]) if form == "chunked"
                  else ArraySource(array) if form == "array" else StreamSource(batch))
    reader = lc.arrow.read(source)
    result = reader.check_schema(Projected, source) if operation == "check_schema" else getattr(reader, operation)(Projected)
    if operation == "normalize":
        result, output = result
        assert output is None
    assert result.stage == "metadata" and result.rows_examined == 0
    issue, = result.errors
    assert issue.code == "physical_type" and issue.field == "count"


@pytest.mark.parametrize("operation, form", [
    ("check_schema", "struct"), ("check_schema", "field"), ("check_schema", "schema"),
    ("validate", "array"), ("validate", "stream"), ("normalize", "struct"),
    ("normalize", "chunked"), ("normalize", "array"), ("normalize", "stream"),
])
def test_opaque_projection_does_not_call_registered_deserializers(operation, form):
    pa = pytest.importorskip("pyarrow")
    calls = []

    class Extension(pa.ExtensionType):
        def __init__(self):
            super().__init__(pa.int64(), "licanius.test.capsule")

        def __arrow_ext_serialize__(self):
            return b""

        @classmethod
        def __arrow_ext_deserialize__(cls, storage_type, serialized):
            calls.append(serialized)
            raise AssertionError("extension deserialization is outside validation")

    pa.register_extension_type(Extension())
    try:
        assert_opaque_extension_mismatch(pa, form, b"\xff", operation, b"licanius.test.capsule")
        assert calls == []
    finally:
        pa.unregister_extension_type("licanius.test.capsule")


def assert_capsule_schema_is_authoritative(pa, actual_type, advertised_type, valid):
    metadata = SchemaSource(
        pa.schema([("count", actual_type)]), pa.schema([("count", advertised_type)]),
    )
    reader = lc.arrow.read(None)
    for model in (Row, Projected):
        report = reader.check_schema(model, metadata)
        assert report.valid is valid and not reader.exhausted
        if not valid:
            assert report.errors[0].code == "physical_type"
    assert metadata.exports == 2


def test_rebinding_uses_the_schema_protocol_even_with_a_schema_attribute():
    pa = pytest.importorskip("pyarrow")
    assert_capsule_schema_is_authoritative(pa, pa.string(), pa.int64(), False)
    assert_capsule_schema_is_authoritative(pa, pa.int64(), pa.string(), True)


def assert_null_root_precedence(pa, operation, transport, earlier):
    dtype = pa.struct([("count", pa.int64())])
    good = pa.array([{"count": 1}], type=dtype)
    null = pa.array([None], type=dtype)
    wrong = pa.array([None], type=pa.struct([("wrong", pa.int64())]))

    def make(chunks):
        if transport == "array":
            return ArraySource(chunks[-1])
        source = pa.chunked_array(chunks)
        return StreamSource(source) if transport == "stream" else source

    for source, limit, error in (
        (make([good] * earlier + [null]), earlier if transport != "array" else 0, lc.LimitExceededError),
        (make([good] * earlier + [null]), None, lc.UnsupportedInputError),
    ):
        with pytest.raises(error):
            getattr(lc.arrow.read(source, max_batches=limit), operation)(Projected)
    report = getattr(lc.arrow.read(make([wrong]), max_batches=0), operation)(Projected)
    if operation == "normalize":
        report, output = report
        assert output is None
    assert report.stage == "metadata" and report.errors[0].code == "missing_field"


@pytest.mark.parametrize("operation", ["validate", "normalize"])
@pytest.mark.parametrize("transport", ["array", "chunked", "stream"])
def test_null_root_checks_follow_schema_match_and_batch_limit(operation, transport):
    assert_null_root_precedence(pytest.importorskip("pyarrow"), operation, transport, 2)


def assert_alternate_nul_is_unsupported(alternate, nested, operation):
    class Item(lc.ValidationModel):
        count: Annotated[int, lc.Alias("number", accept=(alternate,))]

    class Nested(lc.ValidationModel):
        inner: list[Item]

    class Untouched:
        def __arrow_c_stream__(self):
            pytest.fail("unsupported alias must be detected before export")

        def __arrow_c_schema__(self):
            pytest.fail("unsupported alias must be detected before metadata export")

    model, path = (Nested, ("inner", "count")) if nested else (Item, ("count",))
    source = Untouched()
    reader = lc.arrow.read(source)
    support = reader.check_support(model, operation=operation)
    assert support.reason is not None and support.reason.feature == "arrow_field_name"
    assert support.reason.path == path
    assert reader.estimate_workspace(model, operation=operation) == support.reason
    result = reader.check_schema(model, source) if operation == "check_schema" else getattr(reader, operation)(model)
    if operation == "normalize":
        result, output = result
        assert output is None
    assert result.unsupported == support.reason


@pytest.mark.parametrize("operation", ["check_schema", "validate", "normalize"])
@pytest.mark.parametrize("nested", [False, True])
def test_alternate_nul_rejected_before_any_arrow_export(operation, nested):
    assert_alternate_nul_is_unsupported("old\0name", nested, operation)


def assert_wide_binding_reserves_workspace(pa, width, transport):
    schema = pa.schema([("count", pa.int64()), *((f"ignored_{i}", pa.int64()) for i in range(width))])
    source = SchemaSource(schema) if transport == "capsule" else schema
    reader = lc.arrow.read(None)
    cap_zero = lc.ValidationOptions(max_errors=0)
    known = reader.estimate_workspace(Projected, operation="check_schema", options=cap_zero)
    with pytest.raises(lc.MemoryBudgetError) as small:
        reader.check_schema(Projected, source, options=lc.ValidationOptions(
            max_errors=0, max_workspace_bytes=known.required_bytes,
        ))
    required = small.value.required_bytes
    assert required > known.required_bytes
    report = reader.check_schema(Projected, source, options=lc.ValidationOptions(
        max_errors=0, max_workspace_bytes=required,
    ))
    assert report.valid and report.workspace.managed_bytes == required
    assert dict(report.workspace.categories)["arrow_name_binding"] == required
    with pytest.raises(lc.MemoryBudgetError) as short:
        reader.check_schema(Projected, source, options=lc.ValidationOptions(
            max_errors=0, max_workspace_bytes=required - 1,
        ))
    assert short.value.required_bytes == required


@pytest.mark.parametrize("transport", ["capsule", "visible"])
def test_arrow_rebinding_checks_the_dynamic_workspace_reservation(transport):
    assert_wide_binding_reserves_workspace(pytest.importorskip("pyarrow"), 500, transport)


def test_opaque_projection_preserves_field_metadata_and_output_ownership():
    pa = pytest.importorskip("pyarrow")
    from arrow_ffi import _CArrowArray, _count_arrow_capsule_release

    class Aliased(lc.ValidationModel, extra="ignore"):
        count: Annotated[int, lc.Alias("primary", accept=("alternate",))]

    fields = [
        pa.field("alternate", pa.int64(), metadata={b"comment": b"\xff"}),
        pa.field("ignored", pa.int64(), metadata={
            b"ARROW:extension:name": b"arrow.uuid", b"ARROW:extension:metadata": b"invalid",
        }),
    ]
    source = pa.StructArray.from_arrays([pa.array([9]), pa.array([20])], fields=fields)
    capsules = source.__arrow_c_array__()
    releases, callback = _count_arrow_capsule_release(capsules[1], b"arrow_array", _CArrowArray)

    class SingleExport:
        def __arrow_c_array__(self):
            return capsules

    report, output = lc.arrow.read(SingleExport()).normalize(Aliased)
    assert report.valid and output.to_pylist() == [{"count": 9}]
    assert output.schema.field(0).metadata == {b"comment": b"\xff"}
    assert output.column(0).chunk(0).buffers()[1].address == source.field(0).buffers()[1].address
    assert releases == [0]
    del output
    assert releases == [1] and callback


def test_opaque_stream_root_extension_is_rejected_before_pulling():
    pa = pytest.importorskip("pyarrow")
    schema = pa.schema([("count", pa.int64())], metadata={
        b"ARROW:extension:name": b"arrow.uuid", b"ARROW:extension:metadata": b"invalid",
    })

    def batches():
        pytest.fail("the extended root schema should fail before a batch is pulled")
        yield

    stream = StreamSource(pa.RecordBatchReader.from_batches(schema, batches()))
    with pytest.raises(lc.UnsupportedInputError, match="root may not be an extension"):
        lc.arrow.read(stream).normalize(Projected)


def test_matching_raw_normalization_uses_the_scan_reservation_at_large_caps():
    pa = pytest.importorskip("pyarrow")
    source = ArraySource(pa.record_batch({"count": [1]}))
    reader = lc.arrow.read(source)
    estimate = reader.estimate_workspace(Projected, operation="normalize", options=lc.ValidationOptions(max_errors=5000))
    report, table = reader.normalize(Projected, options=lc.ValidationOptions(
        max_errors=5000, max_workspace_bytes=estimate.required_bytes,
    ))
    assert report.workspace.managed_bytes == estimate.required_bytes
    assert table.to_pylist() == [{"count": 1}]


def test_opaque_limit_probe_releases_each_batch_and_the_stream_once():
    pa = pytest.importorskip("pyarrow")
    from arrow_ffi import _CArrowArrayStream, _count_arrow_capsule_release, _count_arrow_stream_batch_releases

    batch = pa.record_batch({"count": [1], "extra": [2]})
    pulls = []

    def batches():
        for index in range(3):
            pulls.append(index)
            yield batch

    capsule = pa.RecordBatchReader.from_batches(batch.schema, batches()).__arrow_c_stream__()
    releases, stream_callback = _count_arrow_capsule_release(capsule, b"arrow_array_stream", _CArrowArrayStream)
    records, next_callback = _count_arrow_stream_batch_releases(capsule)

    class SingleExport:
        def __arrow_c_stream__(self):
            return capsule

    with pytest.raises(lc.LimitExceededError, match="max_batches"):
        lc.arrow.read(SingleExport(), max_batches=1).normalize(Projected)
    assert pulls == [0, 1]
    assert releases == [1] and [count for count, _ in records] == [[1], [1]]
    assert stream_callback and next_callback
