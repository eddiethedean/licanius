"""Installed-wheel tests for borrowed variable-width Arrow input and rule parity."""

import licanius as lc
from collections import Counter
import ctypes as c
import os
import random
import re
import struct
import sys
from typing import Annotated

import pytest

from licanius import (
    Binary, Contains, ExactLength, FailureCount, Float32, Ge, Int16, Int32, LimitExceededError, MaxByteLength, MemoryBudgetError, MinLength, Nullable, OneOf, Pattern, SchemaError, SchemaMismatchError, UInt8, UnsupportedInputError, Utf8,
)
from licanius.arrow import Dictionary, LargeBinary, LargeUtf8, RunEndEncoded, Model as ValidationModel
from test_phase_04 import ArrayOnly, as_stream, batch, dictionary, runs
from test_phase_04_ffi import TrackedArray, TrackedStream, child, replace
from test_phase_05_rows import model

pa = pytest.importorskip("pyarrow")


@pytest.mark.parametrize(("annotation", "arrow_type", "values", "other"), [
    (str, pa.string(), ["💡", "", "é"], pa.large_string()),
    (Utf8, pa.string(), ["💡", "", "é"], pa.large_string()),
    (LargeUtf8, pa.large_string(), ["💡", "", "é"], pa.string()),
    (bytes, pa.binary(), [b"\xff", b"", b"\0"], pa.large_binary()),
    (Binary, pa.binary(), [b"\xff", b"", b"\0"], pa.large_binary()),
    (LargeBinary, pa.large_binary(), [b"\xff", b"", b"\0"], pa.binary()),
])
def test_physical_width_metadata_and_sliced_buffers(annotation, arrow_type, values, other):
    schema = model(Annotated[annotation, MinLength(1)])
    data = batch(pa.array([values[0], *values], type=arrow_type).slice(1))
    before = data.column(0).buffers()
    assert lc.arrow.read(None).check_schema(schema, data.schema).valid
    for source in [ArrayOnly(data), as_stream(data)]:
        report = lc.arrow.read(source).validate(schema, options=lc.ValidationOptions(summarize=True))
        assert [(e.row, e.code) for e in report.errors] == [(1, "min_length")]
        assert report.rows_examined == 3
    assert [b.address if b is not None else None for b in data.column(0).buffers()] == [
        b.address if b is not None else None for b in before
    ]
    assert data.column(0).to_pylist() == values
    empty = batch(pa.array([], type=arrow_type))
    assert lc.arrow.read(ArrayOnly(empty)).validate(schema).valid
    assert lc.arrow.read(as_stream(empty)).validate(schema).valid
    swapped = batch(pa.array(values, type=other))
    assert not lc.arrow.read(None).check_schema(schema, swapped.schema).valid
    with pytest.raises(SchemaMismatchError):
        lc.arrow.read(swapped).validate(schema).raise_for_errors()


def test_flat_arrow_extension_identifies_actual_type():
    schema = model(str)
    plain = batch(pa.array(["abc"]))
    field = plain.schema.field(0).with_metadata({b"ARROW:extension:name": b"example.tag"})
    marked = pa.record_batch([plain.column(0)], schema=pa.schema([field]))

    assert lc.arrow.read(None).check_schema(schema, plain.schema).valid
    for source in (ArrayOnly(plain), as_stream(plain)):
        assert lc.arrow.read(source).validate(schema).valid

    report = lc.arrow.read(None).check_schema(schema, marked.schema)
    assert report.error_count == 1
    issue, = report.errors
    assert (issue.code, issue.expected_type, issue.actual_type) == (
        "physical_type", "Utf8", "Utf8 (extension)",
    )
    for source in (ArrayOnly(marked), as_stream(marked)):
        with pytest.raises(SchemaMismatchError) as error:
            lc.arrow.read(source).validate(schema).raise_for_errors()
        assert error.value.report.errors == report.errors


@pytest.mark.parametrize(("annotation", "arrow_type", "width"), [
    (str, pa.string(), "i"), (LargeUtf8, pa.large_string(), "q"),
    (bytes, pa.binary(), "i"), (LargeBinary, pa.large_binary(), "q"),
])
@pytest.mark.parametrize("omit_offsets", [False, True])
def test_empty_batch_offsets(annotation, arrow_type, width, omit_offsets):
    offsets = None if omit_offsets else pa.py_buffer(struct.pack(width, 3))
    data = pa.Array.from_buffers(arrow_type, 0, [
        None, offsets, pa.py_buffer(b"abc"),
    ])
    data.validate(full=True)
    schema = model(annotation)
    array = TrackedArray(batch(data))
    assert lc.arrow.read(array).validate(schema).rows_examined == 0
    assert array.released == {"batch": 1, "schema": 1}
    value = "x" if annotation in (str, LargeUtf8) else b"x"
    stream = TrackedStream([batch(data), batch(pa.array([value], type=arrow_type))])
    assert lc.arrow.read(stream).validate(schema).rows_examined == 1
    assert stream.released == {"batch": 2, "schema": 1, "stream": 1}


def test_unsupported_variable_storage_is_explicit():
    for annotation, plain in [
        (Annotated[str, Dictionary(Int16)], pa.array(["x"])),
        (Annotated[LargeBinary, RunEndEncoded(Int32)], pa.array([b"x"], pa.large_binary())),
    ]:
        report = lc.arrow.read(batch(plain)).validate(model(annotation))
        assert report.stage == "metadata" and report.errors[0].code == "physical_type"
    for actual in [pa.array(["x"], type=pa.string_view()), pa.array([b"x"], type=pa.binary_view())]:
        schema = model(str if actual.type == pa.string_view() else bytes)
        assert not lc.arrow.read(None).check_schema(schema, batch(actual).schema).valid
        with pytest.raises(SchemaMismatchError):
            lc.arrow.read(batch(actual)).validate(schema).raise_for_errors()


class Mixed(ValidationModel):
    text: Annotated[LargeUtf8, MinLength(1), MaxByteLength(24), Contains("a"), Pattern(r"é?a+[aé]?!", mode="full")]
    raw: Annotated[bytes, ExactLength(1), OneOf(b"a", b"\xff"), Nullable()]
    key: Annotated[UInt8, Dictionary(Int16), Ge(1), OneOf(1, 3)]
    run: Annotated[UInt8, RunEndEncoded(Int32), OneOf(2)]


def expected_errors(texts, blobs, keys, run_values):
    errors = []
    for i, (text, blob, key, value) in enumerate(zip(texts, blobs, keys, run_values)):
        if text is None:
            errors.append((i, 0, "null_not_allowed"))
        elif not len(text):
            errors.append((i, 0, "min_length"))
        elif len(text.encode()) > 24:
            errors.append((i, 0, "max_byte_length"))
        elif "a" not in text:
            errors.append((i, 0, "substring_missing"))
        elif not re.fullmatch(r"é?a+[aé]?!", text):
            errors.append((i, 0, "pattern_mismatch"))
        if blob is not None:
            if len(blob) != 1:
                errors.append((i, 1, "min_length" if not blob else "max_length"))
            elif blob not in [b"a", b"\xff"]:
                errors.append((i, 1, "not_in_set"))
        if key is None:
            errors.append((i, 2, "null_not_allowed"))
        elif key == 0:
            errors.append((i, 2, "lower_bound"))
        elif key not in [1, 3]:
            errors.append((i, 2, "not_in_set"))
        if value not in [2]:
            errors.append((i, 3, "not_in_set"))
    return errors


@pytest.fixture(scope="module")
def mixed_oracle():
    rng = random.Random(428050)
    size = 150_000
    texts = rng.choices(["a!", "éa!", "aaé!", " ", "é" * 16, "a?", None, "", "a💡"], k=size)
    blobs = rng.choices([None, b"a", b"\xff", b"b", b"", b"aa"], k=size)
    keys = rng.choices([None, 0, 1, 2, 3], k=size)
    lengths = (40000, 50000, 60000)
    run_values = [1] * lengths[0] + [2] * lengths[1] + [0] * lengths[2]
    end_points = [lengths[0], sum(lengths[:2]), size]
    columns = [
        pa.array(texts, type=pa.large_string()), pa.array(blobs, type=pa.binary()),
        dictionary(keys, [0, 1, 2, 3]), runs(end_points, [1, 2, 0]),
    ]
    data = pa.RecordBatch.from_arrays(columns, names=["text", "raw", "key", "run"])
    errors = expected_errors(texts, blobs, keys, run_values)
    summary = Counter((field, code) for _, field, code in errors)
    return data, errors, sorted((field, code, count) for (field, code), count in summary.items())


@pytest.mark.parametrize(("workers", "cap"), [
    (1, 0), (1, 1), (2, 100), (4, 1024), (4, 1025), (8, 100_000),
])
def test_mixed_counts_and_order_across_batches_and_workers(mixed_oracle, workers, cap):
    data, errors, summary = mixed_oracle
    reader = pa.RecordBatchReader.from_batches(data.schema, [
        data.slice(0, 7), data.slice(7, 0), data.slice(7, 135_000), data.slice(135_007),
    ])
    schema = Mixed.compile()
    report = lc.arrow.read(reader, workers=workers).validate(
        schema, options=lc.ValidationOptions(max_errors=cap, summarize=True)
    )
    assert report.rows_examined == len(data)
    assert 1 <= report.execution.effective_workers <= workers
    assert report.error_count == len(errors)
    assert [(e.row, e.field_index, e.code) for e in report.errors] == errors[:cap]
    assert [(group.field_index, group.code, group.count) for group in report.failure_summary] == summary
    assert report.truncated == (len(errors) > cap)


def test_arrow_workspace_reserves_before_export(mixed_oracle):
    schema = Mixed.compile()
    data, _, _ = mixed_oracle

    class Untouched:
        def __arrow_c_stream__(self):
            pytest.fail("preflight budget rejection must precede export")

    for cap in [0, 100, 1025]:
        plan = lc.arrow.read(None, workers=4).estimate_workspace(
            schema, options=lc.ValidationOptions(max_errors=cap, summarize=True)
        )
        assert dict(plan.categories)["text_scratch"] > 0
        with pytest.raises(MemoryBudgetError):
            lc.arrow.read(Untouched(), workers=4).validate(
                schema,
                options=lc.ValidationOptions(
                    max_errors=cap, summarize=True, max_workspace_bytes=plan.required_bytes - 1
                ),
            )
        report = lc.arrow.read(data.slice(0, 1234), workers=4).validate(
            schema,
            options=lc.ValidationOptions(
                max_errors=cap, summarize=True, max_workspace_bytes=plan.required_bytes
            ),
        )
        assert report.workspace.managed_bytes == plan.required_bytes


@pytest.mark.parametrize("cap", [0, 1, 100, 1024, 1025, 100_000])
def test_variable_width_uses_parallel_count_and_ordered_prefix(cap):
    n = 800_000
    values = ["bad" if row % 31 == 0 else "okay" for row in range(n)]
    schema = model(Annotated[str, Pattern("okay", mode="full")])
    data = batch(pa.array(values, type=pa.string()))
    report = lc.arrow.read(data, workers=4).validate(schema, options=lc.ValidationOptions(max_errors=cap, summarize=True))
    if os.environ.get("LICANIUS_TEST_REQUIRE_PARALLEL") == "1":
        assert report.execution.effective_workers >= 2
    failures = range(0, n, 31)
    assert report.error_count == len(failures)
    assert report.truncated == (len(failures) > cap)
    assert report.failure_summary == (FailureCount(0, "value", "pattern_mismatch", len(failures)),)
    assert [(e.row, e.code) for e in report.errors] == [(row, "pattern_mismatch") for row in failures[:cap]]


@pytest.mark.parametrize(("annotation", "arrow_type"), [(str, pa.string()), (LargeUtf8, pa.large_string())])
def test_unconstrained_arrow_text_scheduling_uses_visible_utf8_payload(annotation, arrow_type):
    long_rows = 8192
    values = ["é" * 2048] * long_rows + [""] * (800_000 + long_rows)
    data = batch(pa.array(values, type=arrow_type))
    schema = model(annotation)
    for sliced, parallel in (
        (data.slice(1, long_rows - 1), True),
        (data.slice(long_rows, long_rows), False),
        (data.slice(long_rows + long_rows), True),
    ):
        for source in (ArrayOnly(sliced), as_stream(sliced)):
            report = lc.arrow.read(source, workers=4).validate(schema, options=lc.ValidationOptions(max_errors=0))
            assert report.valid and report.rows_examined == len(sliced)
            if not parallel:
                assert report.execution.effective_workers == 1
            elif os.environ.get("LICANIUS_TEST_REQUIRE_PARALLEL") == "1":
                assert report.execution.effective_workers >= 2


def test_flat_float_membership_preserves_numeric_precedence():
    schema = model(Annotated[Float32, Ge(0.0), OneOf(0.0, 0.5)])
    data = batch(pa.array([-0.0, 0.25, -1, float("nan"), 0.5], pa.float32()))
    report = lc.arrow.read(data).validate(schema, options=lc.ValidationOptions(max_errors=4096, summarize=True))
    assert [(e.row, e.code) for e in report.errors] == [
        (1, "not_in_set"), (2, "lower_bound"), (3, "non_finite"),
    ]


def patch_buffers(array, *, offsets=None, data=None, misaligned=False, width=32):
    table = (c.c_void_p * array.n_buffers).from_address(array.buffers)
    pointers = (c.c_void_p * len(table))(*table)
    owners = [pointers]
    if offsets is not None:
        cell_type = c.c_int64 if width == 64 else c.c_int32
        payload = (cell_type * len(offsets))(*offsets)
        owners.append(payload)
        pointers[1] = c.addressof(payload)
    if data is not None:
        payload = c.create_string_buffer(data)
        owners.append(payload)
        pointers[2] = c.addressof(payload)
    if misaligned:
        payload = c.create_string_buffer(64)
        owners.append(payload)
        pointers[1] = c.addressof(payload) + 1
    return replace(array, "buffers", c.addressof(pointers), owners)


@pytest.mark.parametrize("protocol", ["array", "stream"])
@pytest.mark.parametrize("width", [32, 64])
@pytest.mark.parametrize(("case", "message"), [
    ("negative", "offset"), ("decreasing", "offset"),
    ("terminal", "data span"), ("unaligned", "misaligned"),
    ("utf8", "invalid UTF-8"), ("split", "invalid UTF-8"),
    ("nulls", "validity"), ("overflow", "span overflow"),
])
def test_malformed_layout_owns_every_acquired_buffer(protocol, width, case, message):
    arrow_type, annotation = (pa.string(), str) if width == 32 else (pa.large_string(), LargeUtf8)
    data = batch(pa.array(["a", "b"], type=arrow_type))
    def patch(root):
        array = child(root, 0)
        if case == "negative":
            return patch_buffers(array, offsets=[-1, 1, 2], width=width)
        if case == "decreasing":
            return patch_buffers(array, offsets=[1, 0, 2], width=width)
        if case == "terminal":
            return patch_buffers(array, offsets=[0, 2, 1], width=width)
        if case == "unaligned":
            return patch_buffers(array, misaligned=True)
        if case == "utf8":
            return patch_buffers(array, data=b"\xffa")
        if case == "split":
            return patch_buffers(array, data=b"\xc3\xa9")
        if case == "nulls":
            return replace(array, "null_count", 1)
        return replace(array, "offset", sys.maxsize // 2)
    if protocol == "array":
        source, releases = TrackedArray(data, patch_batch=patch), {"batch": 1, "schema": 1}
    else:
        source = TrackedStream([data, data], bad_batch=2, patch_batch=patch)
        releases = {"batch": 2, "schema": 1, "stream": 1}
    with pytest.raises(UnsupportedInputError, match=message):
        lc.arrow.read(source).validate(model(annotation), options=lc.ValidationOptions(max_errors=0))
    assert source.released == releases


def test_nonzero_null_spans_and_limit_probe():
    data = batch(pa.array([None, "b"], type=pa.string()))
    patch = lambda root: patch_buffers(child(root, 0), offsets=[0, 1, 2], data=b"\xffb")
    source = TrackedArray(data, patch_batch=patch)
    assert lc.arrow.read(source).validate(model(Annotated[str, Nullable()])).valid
    assert source.released == {"batch": 1, "schema": 1}

    data = batch(pa.array(["a", "b"], type=pa.string()))
    source = TrackedStream([data, data, data], bad_batch=2,
                           patch_batch=lambda root: patch_buffers(child(root, 0), data=b"\xffb"))
    with pytest.raises(LimitExceededError):
        lc.arrow.read(source, max_batches=1).validate(
            model(Annotated[str, ExactLength(2)]), options=lc.ValidationOptions(max_errors=1)
        )
    assert source.pulls == 2
    assert source.released == {"batch": 2, "schema": 1, "stream": 1}


@pytest.mark.parametrize(("annotation", "arrow_type", "width"), [
    (str, pa.string(), 32), (LargeUtf8, pa.large_string(), 64),
])
@pytest.mark.parametrize("cap", [0, 1, 1025])
def test_nullable_text_uses_only_present_utf8_even_after_prefix_fills(annotation, arrow_type, width, cap):
    data = batch(pa.array([None, "a", "b"], type=arrow_type))
    schema = model(Annotated[annotation | None, ExactLength(2)])
    def patch(raw, payload):
        return patch_buffers(child(raw, 0), offsets=[0, 1, 2, 3], data=payload, width=width)

    array = TrackedArray(data, patch_batch=lambda raw: patch(raw, b"\xffab"))
    report = lc.arrow.read(array).validate(schema, options=lc.ValidationOptions(max_errors=cap, summarize=True))
    assert report.error_count == 2
    assert [(error.row, error.code) for error in report.errors] == [
        (1, "min_length"), (2, "min_length"),
    ][:cap]
    assert array.released == {"batch": 1, "schema": 1}

    # The first batch fills the sample when cap=1. A later invalid present
    # string still aborts the call, even when the detail pass is skipped.
    stream = TrackedStream([data, data], bad_batch=2, patch_batch=lambda raw: patch(raw, b"xa\xff"))
    with pytest.raises(UnsupportedInputError, match="invalid UTF-8"):
        lc.arrow.read(stream).validate(schema, options=lc.ValidationOptions(max_errors=cap))
    assert stream.released == {"batch": 2, "schema": 1, "stream": 1}


def test_sliced_root_and_child_validate_only_the_visible_text():
    values = pa.array(["discard", "a", "bb", "c", "zz"], type=pa.string()).slice(1, 3)
    root = pa.StructArray.from_arrays([values], names=["value"]).slice(1, 1)
    source = TrackedArray(root, patch_batch=lambda raw: patch_buffers(child(raw, 0), data=b"discard\xffbb\xffzz"))
    assert lc.arrow.read(source).validate(model(Annotated[str, ExactLength(2)])).valid
    assert source.released == {"batch": 1, "schema": 1}
