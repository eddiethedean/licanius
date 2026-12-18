from _legacy import legacy
import pyarrow as pa
import pytest

from licanius import SchemaMismatchError, UInt64, UnsupportedInputError, ValidationModel


class Event(ValidationModel):
    id: UInt64


class Tagged(pa.ExtensionType):
    def __init__(self, storage_type, payload):
        self.payload = payload
        super().__init__(storage_type, "licanius.test.tagged")

    def __arrow_ext_serialize__(self):
        return self.payload

    @classmethod
    def __arrow_ext_deserialize__(cls, storage_type, serialized):
        return cls(storage_type, serialized)


class ArrayOnly:
    def __init__(self, source):
        self.source = source

    def __arrow_c_array__(self):
        return self.source.__arrow_c_array__()


@pytest.fixture(params=[b"", b"\xff\x00"], ids=["empty-metadata", "binary-metadata"])
def payload(request):
    return request.param


@pytest.mark.parametrize("protocol", ["array", "stream", "empty-stream"])
def test_arrow_import_rejects_struct_backed_extension_record_root(protocol, payload):
    storage = pa.StructArray.from_arrays([pa.array([10], pa.uint64())], names=["id"])
    extension = pa.ExtensionArray.from_storage(Tagged(storage.type, payload), storage)
    if protocol == "stream":
        storage, extension = pa.chunked_array([storage]), pa.chunked_array([extension])
    elif protocol == "empty-stream":
        storage = pa.chunked_array([], type=storage.type)
        extension = pa.chunked_array([], type=extension.type)
    schema = Event.compile()
    assert legacy(schema).validate_many(storage).valid
    with pytest.raises(UnsupportedInputError, match="record root may not be an extension type"):
        legacy(schema).validate_many(extension)


def test_metadata_check_rejects_extension_root(payload):
    metadata = pa.schema([("id", pa.uint64())], metadata={
        b"ARROW:extension:name": b"licanius.test.tagged",
        b"ARROW:extension:metadata": payload,
    })
    with pytest.raises(UnsupportedInputError, match="record root may not be an extension type"):
        legacy(Event.compile()).check_schema(metadata)


def test_child_extension_preserves_physical_type_diagnostics(payload):
    child = pa.ExtensionArray.from_storage(
        Tagged(pa.uint64(), payload), pa.array([10], pa.uint64())
    )
    batch = pa.record_batch([child], names=["id"])
    schema = Event.compile()
    report = legacy(schema).check_schema(batch.schema)
    assert report.issue_count == 1
    assert report.issues[0].code == "physical_type"
    for source in (ArrayOnly(batch), batch):
        with pytest.raises(SchemaMismatchError) as error:
            legacy(schema).validate_many(source)
        assert error.value.report.issues == report.issues


def test_ordinary_binary_metadata_does_not_mark_an_extension():
    metadata = {b"ARROW:extension:name:other": b"\xff", b"other": b"ARROW:extension:name\x00"}
    arrow_schema = pa.schema([pa.field("id", pa.uint64(), metadata=metadata)], metadata=metadata)
    batch = pa.record_batch([pa.array([10], pa.uint64())], schema=arrow_schema)
    schema = Event.compile()
    assert legacy(schema).check_schema(arrow_schema).valid
    assert legacy(schema).validate_many(ArrayOnly(batch)).valid
    assert legacy(schema).validate_many(batch).valid
