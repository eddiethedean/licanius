import pyarrow as pa
import pytest

from licanius import SchemaMismatchError, UInt64, UnsupportedInputError, ValidationModel


class Event(ValidationModel):
    id: UInt64


class Tagged(pa.ExtensionType):
    def __init__(self, storage_type):
        super().__init__(storage_type, "licanius.test.tagged")

    def __arrow_ext_serialize__(self):
        return b""

    @classmethod
    def __arrow_ext_deserialize__(cls, storage_type, serialized):
        return cls(storage_type)


@pytest.mark.parametrize("stream", [False, True])
def test_arrow_import_rejects_struct_backed_extension_record_root(stream):
    storage = pa.StructArray.from_arrays([pa.array([10], pa.uint64())], names=["id"])
    extension = pa.ExtensionArray.from_storage(Tagged(storage.type), storage)
    schema = Event.compile()
    if stream:
        storage, extension = pa.chunked_array([storage]), pa.chunked_array([extension])
    assert schema.validate_many(storage).valid
    with pytest.raises(UnsupportedInputError, match="record root may not be an extension type"):
        schema.validate_many(extension)


def test_metadata_check_rejects_extension_root_and_preserves_child_diagnostics():
    schema = Event.compile()
    metadata = pa.schema([("id", pa.uint64())], metadata={b"other": b"metadata"})
    assert schema.check_schema(metadata).valid

    extension = metadata.with_metadata({b"ARROW:extension:name": b"licanius.test.tagged"})
    with pytest.raises(UnsupportedInputError, match="record root may not be an extension type"):
        schema.check_schema(extension)

    child = pa.ExtensionArray.from_storage(Tagged(pa.uint64()), pa.array([10], pa.uint64()))
    batch = pa.record_batch([child], names=["id"])
    assert schema.check_schema(batch.schema).issues[0].code == "physical_type"
    with pytest.raises(SchemaMismatchError) as error:
        schema.validate_many(batch)
    assert error.value.report.issues[0].code == "physical_type"
