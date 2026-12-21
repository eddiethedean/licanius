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


def assert_sliced_root(pa, rows, offset, length, transport):
    values = pa.array(rows, type=pa.int64())
    root = pa.StructArray.from_arrays([values, values], names=["ignored", "count"])
    sliced = root.slice(offset, length)
    def producer():
        if transport == "array":
            return ArraySource(sliced)
        return StreamSource(pa.chunked_array([sliced]))

    validated = lc.arrow.read(producer()).validate(Projected)
    assert validated.valid and validated.rows_examined == length
    report, output = lc.arrow.read(producer()).normalize(Projected)
    assert report.valid and report.rows_examined == length
    assert output.to_pylist() == [{"count": n} for n in rows[offset:offset + length]]
    if length:
        chunk = output.column(0).chunk(0)
        assert chunk.offset == offset
        assert chunk.buffers()[1].address == values.buffers()[1].address


@pytest.mark.parametrize("transport", ["array", "stream"])
@pytest.mark.parametrize(("offset", "length"), [(0, 0), (0, 2), (1, 2)])
def test_sliced_record_root_normalizes_without_copying(transport, offset, length):
    assert_sliced_root(pytest.importorskip("pyarrow"), [4, 6, 8, 9], offset, length, transport)


def assert_original_child_layout_checked(pa, values, declared_nulls, offset, length, transport):
    class Nullable(lc.ValidationModel, extra="ignore"):
        count: int | None

    valid = pa.array(values, type=pa.int64())
    child = pa.Array.from_buffers(pa.int64(), len(valid), valid.buffers(), null_count=declared_nulls)
    root = pa.StructArray.from_arrays([valid, child], names=["ignored", "count"]).slice(offset, length)
    for operation in ("validate", "normalize"):
        source = ArraySource(root) if transport == "array" else StreamSource(pa.chunked_array([root]))
        with pytest.raises(lc.UnsupportedInputError, match="validity disagrees with the declared null count"):
            getattr(lc.arrow.read(source), operation)(Nullable)


@pytest.mark.parametrize("transport", ["array", "stream"])
def test_normalization_checks_the_original_child_header_before_slicing(transport):
    assert_original_child_layout_checked(pytest.importorskip("pyarrow"), [5, None, 2], 2, 1, 1, transport)


def assert_name_budget_releases_schema(pa, width, operation, transport):
    from arrow_ffi import _CArrowSchema, _count_arrow_capsule_release
    from test_phase_04_ffi import TrackedStream
    from test_phase_08_arrow import ArrayOnly

    batch = pa.record_batch({"count": [1], **{f"ignored{i}": [i] for i in range(width)}})
    options = lc.ValidationOptions(max_errors=0)
    plan = lc.arrow.read(None).estimate_workspace(Projected, operation=operation, options=options)
    tight = lc.ValidationOptions(max_errors=0, max_workspace_bytes=plan.required_bytes)
    if operation == "check_schema":
        capsule = batch.schema.__arrow_c_schema__()
        releases, callback = _count_arrow_capsule_release(capsule, b"arrow_schema", _CArrowSchema)

        class Metadata:
            def __arrow_c_schema__(self):
                return capsule

        with pytest.raises(lc.MemoryBudgetError) as caught:
            lc.arrow.read(None).check_schema(Projected, Metadata(), options=tight)
        assert caught.value.required_bytes > plan.required_bytes
        assert releases == [1] and callback
    else:
        source = ArrayOnly(batch) if transport == "array" else TrackedStream([batch])
        with pytest.raises(lc.MemoryBudgetError) as caught:
            getattr(lc.arrow.read(source), operation)(Projected, options=tight)
        assert caught.value.required_bytes > plan.required_bytes
        assert source.released == {"schema": 1, "batch" if transport == "array" else "stream": 1}
        assert source.pulls == 0


@pytest.mark.parametrize(("operation", "transport"), [
    ("check_schema", "metadata"), ("validate", "array"), ("validate", "stream"),
    ("normalize", "array"), ("normalize", "stream"),
])
def test_name_binding_budget_error_releases_the_exported_schema(operation, transport):
    assert_name_budget_releases_schema(pytest.importorskip("pyarrow"), 100, operation, transport)


def assert_output_failure_releases_batches(pa, batches, coerce, stage):
    from unittest.mock import patch
    from test_phase_04_ffi import TrackedStream

    class Output(lc.ValidationModel, extra="ignore"):
        amount: Annotated[int, lc.Alias("number")]
        count: int

    batch = pa.record_batch({"number": ["1"] if coerce else [1], "count": [2], "ignored": [3]})
    source = TrackedStream([batch] * batches)
    original = pa.Table

    class FailingTable:
        @staticmethod
        def from_batches(batches, schema):
            if stage == "assembly":
                raise MemoryError("injected assembly failure")
            return original.from_batches(batches, schema=schema)

        @staticmethod
        def from_arrays(arrays, *, schema):
            assert schema.names == ["amount", "count"]
            raise MemoryError("injected projection failure")

    with patch.object(pa, "Table", FailingTable), pytest.raises(MemoryError) as caught:
        lc.arrow.read(source, text_sources={"amount": lc.Utf8}).normalize(Output, coerce=coerce)
    assert caught.value.__traceback__ is not None
    assert caught.value.__cause__ is None
    assert caught.value.__context__ is None
    assert source.released == {"batch": batches, "schema": 1, "stream": 1}


@pytest.mark.parametrize("coerce", [False, True])
@pytest.mark.parametrize("stage", ["assembly", "projection"])
def test_output_construction_failure_releases_batches_with_exception_retained(coerce, stage):
    assert_output_failure_releases_batches(pytest.importorskip("pyarrow"), 2, coerce, stage)


@pytest.mark.parametrize("model", [Row, Projected])
@pytest.mark.parametrize("operation", ["validate", "normalize", "check_schema"])
def test_malformed_nested_schema_rejected_on_all_routes(model, operation):
    pa = pytest.importorskip("pyarrow")
    from test_phase_08_arrow import ArrayOnly

    child = pa.StructArray.from_arrays([pa.array([1])], fields=[pa.field(b"\xff", pa.int64())])
    batch = pa.record_batch([pa.array([5]), child], names=["count", "unexpected"])
    source = ArrayOnly(batch)
    with pytest.raises(lc.UnsupportedInputError, match="invalid UTF-8") as caught:
        if operation == "check_schema":
            lc.arrow.read(None).check_schema(model, SchemaSource(batch.schema))
        else:
            getattr(lc.arrow.read(source), operation)(model)
    assert caught.value.__traceback__ is not None
    if operation != "check_schema":
        assert source.released == {"schema": 1, "batch": 1}


def assert_failed_normalization_releases_exports(pa, size, cause, transport):
    from test_phase_04_ffi import TrackedStream
    from test_phase_08_arrow import ArrayOnly

    batch = pa.record_batch({"count": range(size), "ignored": range(size)})
    source = ArrayOnly(batch) if transport == "array" else TrackedStream([batch, batch])
    options = {"max_batches": 0} if cause == "max_batches" else {}
    output = {"max_output_bytes": 64 + len("count")} if cause == "max_output_bytes" else {}
    with pytest.raises(lc.LimitExceededError, match=cause) as caught:
        lc.arrow.read(source, **options).normalize(Projected, **output)
    assert caught.value.__traceback__ is not None
    expected = {"schema": 1, "batch": 1}
    if transport == "stream":
        expected["stream"] = 1
    assert source.released == expected


@pytest.mark.parametrize("transport", ["array", "stream"])
@pytest.mark.parametrize("cause", ["max_batches", "max_output_bytes"])
def test_failed_normalization_releases_exports_with_exception_retained(cause, transport):
    assert_failed_normalization_releases_exports(pytest.importorskip("pyarrow"), 30, cause, transport)


def assert_visible_limit_skips_schema(pa, batches, operation):
    good = pa.record_batch({"count": [1]})
    wrong = pa.record_batch({"other": [2]})
    pulls = []

    def produce():
        for batch in [good] * batches + [wrong]:
            pulls.append(batch)
            yield batch

    visible = pa.RecordBatchReader.from_batches(good.schema, produce())
    with pytest.raises(lc.LimitExceededError, match="max_batches"):
        getattr(lc.arrow.read(visible, max_batches=batches), operation)(Projected)
    assert len(pulls) == batches + 1


@pytest.mark.parametrize("operation", ["validate", "normalize"])
def test_visible_stream_probe_skips_schema_of_excess_batch(operation):
    assert_visible_limit_skips_schema(pytest.importorskip("pyarrow"), 1, operation)


def test_projected_text_scan_uses_the_selected_capsule_columns():
    pa = pytest.importorskip("pyarrow")

    class Aliased(lc.ValidationModel, extra="ignore"):
        count: Annotated[int, lc.Alias("number", accept=("COUNT",))]

    source = ArraySource(pa.record_batch({"ignored": [2], "COUNT": ["3"]}))
    text_sources = {"count": lc.Utf8}
    assert lc.arrow.read(source, text_sources=text_sources).validate(Aliased, coerce=True).valid
    report, output = lc.arrow.read(source, text_sources=text_sources).normalize(Aliased, coerce=True)
    assert report.valid and output.to_pylist() == [{"count": 3}]


def test_projected_capsule_operations_do_not_import_pyarrow():
    import subprocess
    import sys
    from pathlib import Path

    result = subprocess.run(
        [sys.executable, "-c", """
import importlib.abc
import sys

class BlockPyArrow(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname == 'pyarrow' or fullname.startswith('pyarrow.'):
            raise AssertionError('unexpected PyArrow import')

sys.meta_path.insert(0, BlockPyArrow())
from test_phase_12_arrow import Batch
import licanius as lc
from typing import Annotated

class Model(lc.ValidationModel, extra='ignore'):
    amount: Annotated[lc.Int64, lc.Alias('quantity', accept=('qty',)), lc.Ge(1)]

source = Batch()
reader = lc.arrow.read(source)
assert reader.check_support(Model).supported
assert isinstance(reader.estimate_workspace(Model), lc.WorkspaceEstimate)
assert reader.check_schema(Model, source).valid
report = reader.validate(Model)
assert report.rows_examined == 3 and report.error_count == 2
assert source.releases == {'schema': 2, 'field_schema': 2, 'batch': 1, 'column': 1}
assert 'pyarrow' not in sys.modules
"""],
        cwd=Path(__file__).parent, capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("raised", ["unsupported", "arrow"])
def test_typed_output_failures_keep_their_type_and_reader(monkeypatch, raised):
    pa = pytest.importorskip("pyarrow")
    from licanius_api import _routes

    error = lc.UnsupportedInputError("output") if raised == "unsupported" else pa.ArrowInvalid("output")

    def fail(*args, **kwargs):
        raise error

    table = pa.table({"count": pa.array([1, 2], type=pa.int64())})
    with lc.arrow.read(table) as reader:
        monkeypatch.setattr(_routes, "_project_arrow", fail)
        expected = lc.UnsupportedInputError
        with pytest.raises(expected, match="output") as caught:
            reader.normalize(Row)
        assert caught.value.__cause__ is None and caught.value.__context__ is None
        monkeypatch.undo()
        # A construction failure is not a producer failure, so the reader stays usable.
        report, output = reader.normalize(Row)
        assert report.valid and output.column("count").to_pylist() == [1, 2]
