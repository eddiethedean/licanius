"""Owned C Data and C Stream fixtures for encoded ingestion boundaries."""

import licanius as lc
from collections import Counter
import ctypes as c
import struct
import sys
from typing import Annotated

import pytest

from arrow_ffi import _CArrowArray, _CArrowArrayStream, _CArrowSchema
from licanius import (
    Int16, Int32, LimitExceededError, Range, SchemaMismatchError, UInt8, UInt64, UnsupportedInputError,
)
from licanius.arrow import Dictionary, RunEndEncoded, Model as ValidationModel
from test_phase_04 import batch, dictionary, runs

pa = pytest.importorskip("pyarrow")

RELEASE = c.CFUNCTYPE(None, c.c_void_p)
CALL = c.CFUNCTYPE(c.c_int, c.c_void_p, c.c_void_p)
GET_POINTER = c.pythonapi.PyCapsule_GetPointer
GET_POINTER.argtypes = [c.py_object, c.c_char_p]
GET_POINTER.restype = c.c_void_p


class DictField(ValidationModel):
    value: Annotated[UInt8, Dictionary(Int16), Range(1, 4)]


class RunField(ValidationModel):
    value: Annotated[UInt8, RunEndEncoded(Int32), Range(1, 4)]


def child(raw, index):
    return type(raw).from_address((c.c_void_p * raw.n_children).from_address(raw.children)[index])


def replace(raw, key, value, owner=None):
    original = getattr(raw, key)
    setattr(raw, key, value)

    def restore():
        setattr(raw, key, original)
        # The replacement table or payload stays alive until after restoration.
        return owner

    return restore


def track(owner_address, layout, kind, tracked, patch=None):
    raw = layout.from_address(owner_address)
    original = RELEASE(raw.release)
    restore = None
    root_fields = {}
    if patch is not None:
        # The root may move after export. Patch a private copy so restore
        # closures can still refer to it, and restore the moved root below.
        header = layout.from_buffer_copy(raw)
        restore = patch(header)
        for name, _ in layout._fields_:
            previous = getattr(raw, name)
            patched = getattr(header, name)
            if previous != patched:
                root_fields[name] = previous
                setattr(raw, name, patched)
    released = tracked.released

    @RELEASE
    def release(moved):
        released[kind] += 1
        moved_root = layout.from_address(moved)
        for name, previous in root_fields.items():
            setattr(moved_root, name, previous)
        if restore is not None:
            restore()
        original(moved)

    tracked.callbacks.append(release)
    raw.release = c.cast(release, c.c_void_p).value


class Tracked:
    def __init__(self):
        self.released = Counter()
        self.callbacks = []
        self.pulls = 0


class TrackedArray(Tracked):
    def __init__(self, data, *, patch_batch=None, patch_schema=None):
        super().__init__()
        self.capsules = data.__arrow_c_array__()
        schema, array = self.capsules
        track(GET_POINTER(schema, b"arrow_schema"), _CArrowSchema, "schema", self, patch_schema)
        track(GET_POINTER(array, b"arrow_array"), _CArrowArray, "batch", self, patch_batch)

    def __arrow_c_array__(self, requested_schema=None):
        assert requested_schema is None
        return self.capsules


class TrackedStream(Tracked):
    def __init__(self, batches, *, patch_batch=None, patch_schema=None, bad_batch=1):
        super().__init__()
        self.reader = pa.RecordBatchReader.from_batches(batches[0].schema, batches)
        self.capsule = self.reader.__arrow_c_stream__()
        address = GET_POINTER(self.capsule, b"arrow_array_stream")
        raw = _CArrowArrayStream.from_address(address)
        get_schema, get_next = CALL(raw.get_schema), CALL(raw.get_next)

        @CALL
        def schema(stream, out):
            status = get_schema(stream, out)
            if status == 0 and _CArrowSchema.from_address(out).release:
                track(out, _CArrowSchema, "schema", self, patch_schema)
            return status

        @CALL
        def next_batch(stream, out):
            self.pulls += 1
            status = get_next(stream, out)
            if status == 0 and _CArrowArray.from_address(out).release:
                track(out, _CArrowArray, "batch", self, patch_batch if self.pulls == bad_batch else None)
            return status

        self.callbacks.extend([schema, next_batch])
        raw.get_schema = c.cast(schema, c.c_void_p).value
        raw.get_next = c.cast(next_batch, c.c_void_p).value
        track(address, _CArrowArrayStream, "stream", self)

    def __arrow_c_stream__(self, requested_schema=None):
        assert requested_schema is None
        return self.capsule


def test_tracked_export_restores_moved_root_and_borrowed_child():
    released = []

    @RELEASE
    def release(address):
        moved = _CArrowArray.from_address(address)
        released.append((moved.length, child(moved, 0).null_count))
        moved.release = None

    leaf = _CArrowArray(length=1, null_count=0)
    children = (c.c_void_p * 1)(c.addressof(leaf))
    root = _CArrowArray(length=1, n_children=1, children=c.addressof(children),
                        release=c.cast(release, c.c_void_p).value)

    def patch(header):
        restore_root = replace(header, "length", 2)
        restore_child = replace(child(header, 0), "null_count", 1)

        def restore():
            restore_root()
            restore_child()

        return restore

    tracked = Tracked()
    track(c.addressof(root), _CArrowArray, "batch", tracked, patch)
    assert root.length == 2 and leaf.null_count == 1
    moved = _CArrowArray.from_buffer_copy(root)
    root.release = None
    root.length = 9
    RELEASE(moved.release)(c.addressof(moved))

    assert root.length == 9
    assert released == [(1, 0)]
    assert tracked.released == {"batch": 1}


def patch_values(array, payload):
    original = (c.c_void_p * array.n_buffers).from_address(array.buffers)
    buffers = (c.c_void_p * len(original))(*original)
    buffers[1] = c.addressof(payload)
    return replace(array, "buffers", c.addressof(buffers), (buffers, payload))


def malformed(root, case):
    array = child(root, 0)
    if case == "wrong run shape":
        return replace(array, "n_children", 1)
    if case == "wrong buffer count":
        return replace(array, "n_buffers", 1)
    if case == "missing child table":
        return replace(array, "children", None)
    if case == "missing buffer table":
        return replace(child(array, 0), "buffers", None)
    if case == "missing child slot":
        original = (c.c_void_p * array.n_children).from_address(array.children)
        children = (c.c_void_p * len(original))(*original)
        children[1] = None
        return replace(array, "children", c.addressof(children), children)
    if case == "invalid span":
        return replace(array, "offset", (1 << 63) - 1)
    if case == "wrong run length":
        return replace(child(array, 1), "length", 1)
    if case == "physical parent null":
        return replace(array, "null_count", 1)
    if case == "nonincreasing ends":
        return patch_values(child(array, 0), (c.c_int32 * 2)(2, 1))
    if case == "short run coverage":
        return patch_values(child(array, 0), (c.c_int32 * 2)(1, 2))
    if case == "negative key":
        return patch_values(array, (c.c_int16 * 3)(0, -1, 0))
    if case == "out-of-range unsigned key":
        return patch_values(array, (c.c_uint64 * 3)(0, (1 << 64) - 1, 0))
    raise AssertionError(case)


@pytest.mark.parametrize("protocol", ("array", "stream"))
@pytest.mark.parametrize("case,expected", [
    ("wrong run shape", "buffer or child structure"),
    ("wrong buffer count", "buffer or child structure"),
    ("missing child table", "pointer table or index"),
    ("missing buffer table", "pointer table or index"),
    ("missing child slot", "invalid Arrow child array"),
    ("invalid span", "span overflow"),
    ("wrong run length", "different lengths"),
    ("physical parent null", "physical null count"),
    ("nonincreasing ends", "strictly increasing"),
    ("short run coverage", "cover the logical span"),
    ("negative key", "key outside the dictionary"),
    ("out-of-range unsigned key", "key outside the dictionary"),
])
def test_malformed_encoding_fails_with_exactly_once_release(protocol, case, expected):
    if case == "negative key":
        data, schema = batch(dictionary([0, 0, 0], [2])), DictField.compile()
    elif case == "out-of-range unsigned key":
        class Unsigned(ValidationModel):
            value: Annotated[UInt8, Dictionary(UInt64)]

        data, schema = batch(dictionary([0, 0, 0], [2], pa.uint64())), Unsigned.compile()
    else:
        data, schema = batch(runs([1, 3], [0, 4])), RunField.compile()
    patch = lambda root: malformed(root, case)
    source = TrackedArray(data, patch_batch=patch) if protocol == "array" else TrackedStream([data], patch_batch=patch)
    with pytest.raises(UnsupportedInputError, match=expected) as caught:
        lc.arrow.read(source).validate(schema, options=lc.ValidationOptions(max_errors=0))
    assert len(str(caught.value).encode()) <= 1024
    assert source.released == ({"batch": 1, "schema": 1, "stream": 1} if protocol == "stream" else {"batch": 1, "schema": 1})


@pytest.mark.parametrize("protocol", ("array", "stream"))
def test_dictionary_key_span_rejected_before_bitmap_access(protocol):
    data = batch(dictionary([0, 0, 0], [2]))

    def patch(root):
        keys = child(root, 0)
        original = (c.c_void_p * keys.n_buffers).from_address(keys.buffers)
        buffers = (c.c_void_p * len(original))(None, *original[1:])
        restore_buffers = replace(keys, "buffers", c.addressof(buffers), buffers)
        restore_offset = replace(keys, "offset", sys.maxsize // 2 + 1)
        # Advertise nulls with an absent bitmap so bitmap access fails safely.
        restore_nulls = replace(keys, "null_count", 1)

        def restore():
            restore_nulls()
            restore_offset()
            restore_buffers()

        return restore

    source = TrackedArray(data, patch_batch=patch) if protocol == "array" else TrackedStream([data], patch_batch=patch)
    with pytest.raises(UnsupportedInputError, match="value buffer span overflow"):
        lc.arrow.read(source).validate(DictField.compile(), options=lc.ValidationOptions(max_errors=0))
    expected_releases = {"batch": 1, "schema": 1}
    if protocol == "stream":
        expected_releases["stream"] = 1
    assert source.released == expected_releases


@pytest.mark.parametrize("protocol", ("array", "stream"))
@pytest.mark.parametrize("bad_live_key", (False, True))
def test_dictionary_sparse_validity_still_checks_live_key_spans(protocol, bad_live_key):
    rows, null_row = 257, 13
    keys = [0] * rows
    keys[null_row] = None
    data = batch(dictionary(keys, [2]))
    payload = (c.c_int16 * rows)()
    payload[null_row] = -1
    if bad_live_key:
        payload[rows - 1] = -1
    patch = lambda root: patch_values(child(root, 0), payload)
    source = TrackedArray(data, patch_batch=patch) if protocol == "array" else TrackedStream([data], patch_batch=patch)
    schema = DictField.compile()
    if bad_live_key:
        with pytest.raises(UnsupportedInputError, match="key outside the dictionary"):
            lc.arrow.read(source).validate(schema, options=lc.ValidationOptions(max_errors=0))
    else:
        report = lc.arrow.read(source).validate(schema, options=lc.ValidationOptions(max_errors=1))
        assert report.error_count == 1
        assert [(issue.row, issue.code) for issue in report.errors] == [(null_row, "null_not_allowed")]
    assert source.released == ({"batch": 1, "schema": 1, "stream": 1} if protocol == "stream" else {"batch": 1, "schema": 1})


@pytest.mark.parametrize("protocol", ("array", "stream"))
@pytest.mark.parametrize("null_count", (0, 2, -1))
def test_flat_validity_count_in_mixed_batch(protocol, null_count):
    class Mixed(ValidationModel):
        value: UInt8
        encoded: Annotated[UInt8, Dictionary(Int16)]

    data = pa.record_batch(
        [pa.array([1, None, 2], type=pa.uint8()), dictionary([0, 0, 0], [2])],
        names=["value", "encoded"],
    ).slice(1)
    patch = lambda root: replace(child(root, 0), "null_count", null_count)
    if protocol == "array":
        source = TrackedArray(data, patch_batch=patch)
        releases = {"batch": 1, "schema": 1}
    else:
        source = TrackedStream([data], patch_batch=patch)
        releases = {"batch": 1, "schema": 1, "stream": 1}
    schema = Mixed.compile()
    if null_count == -1:
        report = lc.arrow.read(source).validate(schema, options=lc.ValidationOptions(summarize=True))
        assert report.error_count == 1
        assert [(e.row, e.field, e.code) for e in report.errors] == [(0, "value", "null_not_allowed")]
        assert [group.count for group in report.failure_summary] == [1]
    else:
        with pytest.raises(UnsupportedInputError, match="validity disagrees with the declared null count"):
            lc.arrow.read(source).validate(schema)
    assert source.released == releases


@pytest.mark.parametrize("protocol", ("array", "stream"))
def test_unaligned_flat_buffers_preserve_inherited_validation(protocol):
    class Flat(ValidationModel):
        value: Annotated[UInt64, Range(1, 4)]

    payload = pa.py_buffer(b"\x00" + struct.pack("=3Q", 2, 7, 0)).slice(1)
    assert payload.address % 8 != 0
    values = pa.Array.from_buffers(pa.uint64(), 3, [None, payload]).slice(1)
    values.validate(full=True)
    data = batch(values)
    schema = Flat.compile()
    assert lc.arrow.read(None).check_schema(schema, data.schema).valid
    if protocol == "array":
        source = TrackedArray(data)
        releases = {"batch": 1, "schema": 1}
    else:
        source = TrackedStream([data])
        releases = {"batch": 1, "schema": 1, "stream": 1}
    report = lc.arrow.read(source).validate(schema, options=lc.ValidationOptions(summarize=True))
    assert report.error_count == 2
    assert [(issue.row, issue.code) for issue in report.errors] == [
        (0, "upper_bound"), (1, "lower_bound"),
    ]
    assert values.to_pylist() == [7, 0]
    assert source.released == releases


@pytest.mark.parametrize("limit", (None, 1))
def test_late_malformed_empty_batch_and_excess_batch_probe(limit):
    data = batch(runs([1, 3], [0, 2]))
    source = TrackedStream([data, data.slice(0, 0), data], bad_batch=2,
                           patch_batch=lambda root: malformed(root, "nonincreasing ends"))
    expected = UnsupportedInputError if limit is None else LimitExceededError
    with pytest.raises(expected):
        lc.arrow.read(source, max_batches=limit).validate(RunField.compile(), options=lc.ValidationOptions(max_errors=1))
    assert source.pulls == source.released["batch"] == 2
    assert source.released["stream"] == source.released["schema"] == 1


def test_null_key_payload_is_ignored():
    data = batch(dictionary([0, None, 0], [3]))
    source = TrackedArray(data, patch_batch=lambda root: malformed(root, "negative key"))
    report = lc.arrow.read(source).validate(DictField.compile())
    assert [(issue.row, issue.code) for issue in report.errors] == [(1, "null_not_allowed")]
    assert source.released == {"batch": 1, "schema": 1}


def patch_extension(root, location):
    if location == "root":
        target = root
    else:
        field = child(root, 0)
        target = _CArrowSchema.from_address(field.dictionary) if location == "dictionary" else child(field, location)
    marker = b"ARROW:extension:name"
    payload = b"\xffbinary"
    metadata = c.create_string_buffer(struct.pack("=ii", 1, len(marker)) + marker
                                      + struct.pack("=i", len(payload)) + payload)
    return replace(target, "metadata", c.addressof(metadata), metadata)


def test_root_extension_rejects_metadata_and_data_before_consumption():
    data = batch(dictionary([0], [2]))
    schema = DictField.compile()
    assert lc.arrow.read(None).check_schema(schema, data.schema).valid
    assert lc.arrow.read(data).validate(schema).valid
    marked = data.replace_schema_metadata({b"ARROW:extension:name": b"custom.root"})
    with pytest.raises(UnsupportedInputError, match="root may not be an extension type"):
        lc.arrow.read(None).check_schema(schema, marked.schema)
    array, stream = TrackedArray(marked), TrackedStream([marked])
    for source in (array, stream):
        with pytest.raises(UnsupportedInputError, match="root may not be an extension type"):
            lc.arrow.read(source).validate(schema)
    assert array.released == {"schema": 1, "batch": 1}
    assert stream.pulls == 0 and stream.released == {"schema": 1, "stream": 1}


@pytest.mark.parametrize("location", ("dictionary", 0, 1))
def test_raw_extension_markers_are_rejected_before_consumption(location):
    if location == "dictionary":
        data, schema = batch(dictionary([0], [2])), DictField.compile()
    else:
        data, schema = batch(runs([1], [2])), RunField.compile()
    assert lc.arrow.read(None).check_schema(schema, data.schema).valid
    patch = lambda root: patch_extension(root, location)
    capsule = data.schema.__arrow_c_schema__()
    tracked = Tracked()
    track(GET_POINTER(capsule, b"arrow_schema"), _CArrowSchema, "schema", tracked, patch)

    class Metadata:
        def __arrow_c_schema__(self):
            return capsule

    report = lc.arrow.read(None).check_schema(schema, Metadata())
    assert report.error_count == 1 and not report.valid
    assert report.errors[0].actual_type.endswith(" (extension)")
    assert tracked.released == {"schema": 1}

    array, stream = TrackedArray(data, patch_schema=patch), TrackedStream([data], patch_schema=patch)
    for source in (array, stream):
        with pytest.raises(SchemaMismatchError) as error:
            lc.arrow.read(source).validate(schema).raise_for_errors()
        assert (error.value.report.stage, error.value.report.error_count, error.value.report.errors) == (
            "metadata",
            report.error_count,
            report.errors,
        )
    assert array.released == {"schema": 1, "batch": 1}
    assert stream.pulls == 0 and stream.released == {"schema": 1, "stream": 1}


@pytest.mark.parametrize("protocol", ("array", "stream"))
def test_raw_schema_arity_fails_before_arrow_decoder(protocol):
    data = batch(runs([1], [2]))
    patch = lambda root: replace(child(root, 0), "n_children", 1)
    source = TrackedArray(data, patch_schema=patch) if protocol == "array" else TrackedStream([data], patch_schema=patch)
    with pytest.raises(UnsupportedInputError, match="wrong Arrow schema child count"):
        lc.arrow.read(source).validate(RunField.compile())
    assert source.released == ({"batch": 1, "schema": 1} if protocol == "array" else {"schema": 1, "stream": 1})
    assert source.pulls == 0
