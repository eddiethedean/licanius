from __future__ import annotations

import licanius as lc
import ctypes as c
import struct
from concurrent.futures import ThreadPoolExecutor
from typing import Annotated

import pytest

from licanius import (
    Gt, Lt, MemoryBudgetError, OneOf, PositiveInt, SchemaMismatchError, UInt8,
    UnsupportedInputError, ValidationModel,
)
from test_phase_07_rows import Address, Order, VALID

# This fixture module also calls importorskip before exposing its helpers.
from test_phase_04_ffi import TrackedArray, TrackedStream, child, patch_values, replace
from test_phase_07_oracle import (
    DictWrapper, LengthOrder, ModelWrapper, assert_thread_runs_during, order_fixtures,
)

pa = pytest.importorskip("pyarrow")

def _order_arrow_batch(rows):
    address = pa.struct([
        pa.field("street", pa.string()),
        pa.field("city", pa.string()),
        pa.field("postalCode", pa.string()),
    ])
    product = pa.struct([
        pa.field("name", pa.string()),
        pa.field("price", pa.float64()),
        pa.field("quantity", pa.int64()),
    ])
    schema = pa.schema([
        pa.field("id", pa.uint64()),
        pa.field("shipping_address", address),
        pa.field("billing_address", address),
        pa.field("products", pa.list_(product)),
        pa.field("tags", pa.list_(pa.string())),
        pa.field("quantities", pa.list_(pa.list_(pa.int64()))),
    ])
    return pa.RecordBatch.from_pylist(rows, schema=schema)


def test_nested_arrow_schema_and_values_match_python_order_and_paths():
    schema = Order.compile()
    later = {
        **VALID,
        "id": VALID["id"] + 1,
        "products": [dict(item) for item in VALID["products"]],
        "quantities": [[], [0, -1]],
    }
    later["products"][1]["quantity"] = 0
    batch = _order_arrow_batch([VALID, later])

    assert lc.arrow.read(None).check_schema(schema, batch.schema).valid
    report = lc.arrow.read(batch).validate(schema, options=lc.ValidationOptions(max_errors=1, summarize=True))
    assert report.rows_examined == 2
    assert report.error_count == 2
    assert report.errors[0].row == 1
    assert report.errors[0].path == ("products", 1, "quantity")
    assert report.errors[0].code == "lower_bound"
    assert report.truncated
    assert [(item.field, item.code, item.count) for item in report.failure_summary] == [
        ("products", "lower_bound", 1),
        ("quantities", "lower_bound", 1),
    ]

    sliced = batch.slice(1, 1)
    sliced_report = lc.arrow.read(sliced).validate(schema)
    assert sliced_report.rows_examined == 1
    assert [(item.row, item.path) for item in sliced_report.errors] == [
        (0, ("products", 1, "quantity")),
        (0, ("quantities", 1, 1)),
    ]

    stream = pa.RecordBatchReader.from_batches(
        batch.schema, [batch.slice(0, 1), batch.slice(1, 1)]
    )
    stream_report = lc.arrow.read(stream).validate(schema, options=lc.ValidationOptions(max_errors=1))
    assert stream_report.rows_examined == 2
    assert stream_report.error_count == 2
    assert [(item.row, item.path) for item in stream_report.errors] == [
        (1, ("products", 1, "quantity")),
    ]


@pytest.mark.parametrize("protocol", ("array", "stream"))
def test_nested_arrow_rejects_malformed_list_offsets_and_releases_owners(protocol):
    schema = Order.compile()
    batch = _order_arrow_batch([VALID, {**VALID, "id": VALID["id"] + 1}])

    def patch(root):
        products = child(root, 3)
        return patch_values(products, (c.c_int32 * 3)(0, 2, 1))

    source = (
        TrackedArray(batch, patch_batch=patch)
        if protocol == "array"
        else TrackedStream([batch], patch_batch=patch)
    )
    with pytest.raises(UnsupportedInputError, match="list offsets are decreasing"):
        lc.arrow.read(source).validate(schema)
    expected = {"schema": 1, "batch": 1}
    if protocol == "stream":
        expected["stream"] = 1
    assert source.released == expected


def test_nested_arrow_checks_sliced_structs_nullable_containers_and_schema_order():
    class Record(ValidationModel):
        child: Address | None
        values: list[int | None]

    schema = Record.compile()
    child_type = pa.struct([
        pa.field("street", pa.string()),
        pa.field("city", pa.string()),
        pa.field("postalCode", pa.string()),
    ])
    arrow_schema = pa.schema([
        pa.field("child", child_type),
        pa.field("values", pa.list_(pa.int64())),
    ])
    batch = pa.RecordBatch.from_pylist(
        [
            {"child": None, "values": [1, None]},
            {"child": {"street": "1 Main", "city": "Albany", "postalCode": "12207"}, "values": []},
        ],
        schema=arrow_schema,
    )
    assert lc.arrow.read(batch).validate(schema).valid
    assert lc.arrow.read(batch.slice(1, 1)).validate(schema).valid

    wrong_order = pa.schema([
        pa.field("child", pa.struct([
            pa.field("city", pa.string()),
            pa.field("street", pa.string()),
            pa.field("postalCode", pa.string()),
        ])),
        arrow_schema.field("values"),
    ])
    mismatch = lc.arrow.read(None).check_schema(schema, wrong_order)
    assert not mismatch.valid
    assert mismatch.errors[0].code == "physical_type"


def test_nested_arrow_skips_hidden_children_and_rejects_other_list_layouts():
    class Child(ValidationModel):
        value: PositiveInt

    class NullableRecord(ValidationModel):
        child: Child | None

    child_type = pa.struct([pa.field("value", pa.int64())])
    hidden_invalid_child = pa.StructArray.from_arrays(
        [pa.array([0], type=pa.int64())],
        fields=child_type,
        mask=pa.array([True]),
    )
    hidden_batch = pa.record_batch([hidden_invalid_child], names=["child"])
    assert lc.arrow.read(hidden_batch).validate(NullableRecord.compile()).valid

    class Lists(ValidationModel):
        values: list[int]

    large = pa.array([[1, 2]], type=pa.large_list(pa.int64()))
    batch = pa.record_batch([large], names=["values"])
    with pytest.raises(SchemaMismatchError):
        lc.arrow.read(batch).validate(Lists.compile()).raise_for_errors()


@pytest.mark.parametrize("protocol", ("array", "stream"))
def test_nested_arrow_rejects_malformed_nested_schema_before_batch_pull(protocol):
    schema = Order.compile()
    batch = _order_arrow_batch([VALID])

    def patch(root):
        # A primitive schema node cannot advertise children.
        return replace(child(root, 0), "n_children", 1)

    source = (
        TrackedArray(batch, patch_schema=patch)
        if protocol == "array"
        else TrackedStream([batch], patch_schema=patch)
    )
    with pytest.raises(UnsupportedInputError, match="invalid Arrow schema child array"):
        lc.arrow.read(source).validate(schema)
    assert source.pulls == 0
    expected = {"schema": 1}
    if protocol == "stream":
        expected["stream"] = 1
    assert source.released == expected


def _strings_and_value(text, number, *, hidden=False):
    values = pa.ListArray.from_arrays(
        pa.array([0, len(text)], type=pa.int32()),
        text,
        mask=pa.array([hidden]),
    )
    return pa.record_batch([values, pa.array([number], type=pa.int64())], names=["text", "quantity"])


def _bad_arrow_utf8():
    return pa.Array.from_buffers(pa.string(), 1, [
        None, pa.py_buffer(struct.pack("=ii", 0, 1)), pa.py_buffer(b"\xff"),
    ])


class TextAndQuantity(ValidationModel):
    text: list[str] | None
    quantity: PositiveInt


@pytest.mark.parametrize("cap", (0, 1))
def test_nested_invalid_utf8_is_structural(cap):
    batch = _strings_and_value(_bad_arrow_utf8(), 1)
    source = TrackedArray(batch)
    with pytest.raises(UnsupportedInputError, match="invalid UTF-8"):
        lc.arrow.read(source).validate(TextAndQuantity.compile(), options=lc.ValidationOptions(max_errors=cap))
    assert source.released == {"schema": 1, "batch": 1}


@pytest.mark.parametrize("cap", (0, 1))
def test_nested_late_invalid_utf8_supersedes_findings(cap):
    schema = TextAndQuantity.compile()
    earlier = _strings_and_value(pa.array(["valid"]), 0)
    for hidden in (False, True):
        malformed = _strings_and_value(_bad_arrow_utf8(), 1, hidden=hidden)
        source = TrackedStream([earlier, malformed])
        if hidden:
            report = lc.arrow.read(source).validate(schema, options=lc.ValidationOptions(max_errors=cap))
            assert (report.rows_examined, report.error_count) == (2, 1)
            assert [issue.code for issue in report.errors] == ["lower_bound"][:cap]
        else:
            with pytest.raises(UnsupportedInputError, match="invalid UTF-8"):
                lc.arrow.read(source).validate(schema, options=lc.ValidationOptions(max_errors=cap))
        assert source.released == {"stream": 1, "schema": 1, "batch": 2}

    # This string is present in the backing buffers but outside the list view.
    offsets = pa.py_buffer(struct.pack("=iii", 0, 1, 2))
    child_strings = pa.Array.from_buffers(pa.string(), 2, [None, offsets, pa.py_buffer(b"\xffa")])
    batch = _strings_and_value(child_strings.slice(1, 1), 1)
    assert lc.arrow.read(batch).validate(schema).valid


def test_nested_metadata_ignores_unrelated_binary_values():
    class Record(ValidationModel):
        items: list[int]

    schema = Record.compile()
    for metadata, compatible in (
        ({b"foo": b"\xff"}, True),
        ({b"foo": b"\xff", b"ARROW:extension:name": b"private.extension"}, False),
    ):
        layout = pa.list_(pa.field("ignored_item_name", pa.int64(), metadata=metadata))
        batch = pa.record_batch([pa.array([[1, 2]], type=layout)], names=["items"])
        assert lc.arrow.read(None).check_schema(schema, batch.schema).valid is compatible
        if compatible:
            assert lc.arrow.read(batch).validate(schema).valid
        else:
            with pytest.raises(SchemaMismatchError):
                lc.arrow.read(batch).validate(schema).raise_for_errors()


@pytest.mark.parametrize("cap", (0, 1, 100))
def test_nested_schema_name_diagnostics(cap):
    class Record(ValidationModel):
        x: list[int]

    schema = Record.compile()
    mismatch = lc.arrow.read(None).check_schema(
        schema, pa.schema([("y", pa.list_(pa.int64()))]), options=lc.ValidationOptions(max_errors=cap)
    )
    assert mismatch.error_count == 2
    assert [
        (issue.code, issue.source_name if issue.source_name is not None else issue.field)
        for issue in mismatch.errors
    ] == [
        ("missing_field", "x"),
        ("extra_field", "y"),
    ][:cap]

    class Mixed(ValidationModel):
        x: list[int]
        y: float
        absent: list[int]

    mixed = Mixed.compile()
    actual = pa.schema([
        ("y", pa.float32()), ("x", pa.list_(pa.uint8())), ("extra", pa.int8()), ("extra", pa.int8()),
    ])
    mismatch = lc.arrow.read(None).check_schema(mixed, actual, options=lc.ValidationOptions(max_errors=cap))
    expected = [
        ("duplicate_field", "extra", None, 3),
        ("missing_field", "absent", 2, None),
        ("extra_field", "extra", None, 2),
        ("field_order", "x", 0, 1),
        ("field_order", "y", 1, 0),
        ("physical_type", "x", 0, 1),
        ("physical_type", "y", 1, 0),
    ]
    assert mismatch.error_count == len(expected)
    assert [
        (i.code, i.source_name if i.source_name is not None else i.field, i.field_index, i.source_index)
        for i in mismatch.errors
    ] == expected[:cap]
    if cap > 1:
        nested_type = mismatch.errors[-2]
        assert (nested_type.expected_type, nested_type.actual_type) == ("List<Int64>", "List<UInt8>")
        alias = mismatch.errors[-1]
        assert (alias.expected_type, alias.actual_type, alias.annotation_alias) == ("Float64", "Float32", "float")

    name_bytes = (
        lc.arrow.read(None)
        .check_schema(mixed, actual, options=lc.ValidationOptions(max_errors=cap))
        .workspace.managed_bytes
    )
    with pytest.raises(MemoryBudgetError) as error:
        lc.arrow.read(None).check_schema(
            mixed, actual, options=lc.ValidationOptions(max_errors=cap, max_workspace_bytes=name_bytes - 1)
        )
    assert error.value.required_bytes == name_bytes


def _omit_offsets(array):
    pointers = (c.c_void_p * array.n_buffers).from_address(array.buffers)
    modified = (c.c_void_p * array.n_buffers)(*pointers)
    modified[1] = None
    return replace(array, "buffers", c.addressof(modified), modified)


@pytest.mark.parametrize("transport", ("array", "stream"))
@pytest.mark.parametrize("case", ("empty-parent", "bad-child-header", "bad-child-nulls", "empty-text-descendant"))
def test_nested_empty_child_preflight(transport, case):
    if case == "empty-text-descendant":
        batch = _strings_and_value(pa.array([], type=pa.string()), 0)
    else:
        batch = _strings_and_value(pa.array([], type=pa.string()), 1).slice(0, 0)

    def patch(root):
        parent = child(root, 0)
        values = child(parent, 0)
        if case == "empty-text-descendant":
            return _omit_offsets(values)
        restore_parent = _omit_offsets(parent)
        if case == "bad-child-header":
            restore_child = replace(values, "n_buffers", 2)
        elif case == "bad-child-nulls":
            restore_child = replace(values, "null_count", 1)
        else:
            restore_child = _omit_offsets(values)

        def restore():
            restore_child()
            restore_parent()

        return restore

    source = (
        TrackedArray(batch, patch_batch=patch) if transport == "array"
        else TrackedStream([batch], patch_batch=patch)
    )
    schema = TextAndQuantity.compile()
    if case.startswith("bad-"):
        message = "buffer or child structure" if case == "bad-child-header" else "invalid Arrow array null count"
        with pytest.raises(UnsupportedInputError, match=message):
            lc.arrow.read(source).validate(schema)
    else:
        report = lc.arrow.read(source).validate(schema)
        assert report.rows_examined == batch.num_rows
        expected = ["lower_bound"] if case == "empty-text-descendant" else []
        assert [issue.code for issue in report.errors] == expected
    releases = {"schema": 1, "batch": 1}
    if transport == "stream":
        releases["stream"] = 1
    assert source.released == releases


@pytest.mark.parametrize("cap", (0, 1, 100))
@pytest.mark.parametrize("workers", (1, 4))
@pytest.mark.parametrize("summarize", (False, True))
def test_nested_arrow_exact_workspace(cap, workers, summarize):
    class Record(ValidationModel):
        x: list[UInt8]

    class Untouched:
        def __arrow_c_stream__(self):
            pytest.fail("workspace admission accessed the producer")

    schema = Record.compile()
    options = dict(max_errors=cap, workers=workers, summarize=summarize)
    estimate = lc.arrow.read(None, workers=options["workers"]).estimate_workspace(
        schema, options=lc.ValidationOptions(max_errors=options["max_errors"], summarize=options["summarize"])
    )
    required = estimate.required_bytes
    categories = dict(estimate.categories)
    assert sum(categories.values()) == required
    assert categories["schema_compatibility"] > 0 and categories["nested_path"] > 0
    assert "serial" in " ".join(estimate.worker_assumptions)
    with pytest.raises(MemoryBudgetError) as error:
        lc.arrow.read(Untouched(), workers=options["workers"]).validate(
            schema,
            options=lc.ValidationOptions(
                max_workspace_bytes=required - 1,
                max_errors=options["max_errors"],
                summarize=options["summarize"],
            ),
        )
    assert (error.value.required_bytes, error.value.budget_bytes) == (required, required - 1)
    batch = pa.record_batch([pa.array([[7]], type=pa.list_(pa.uint8()))], names=["x"])
    report = lc.arrow.read(batch, workers=options["workers"]).validate(
        schema,
        options=lc.ValidationOptions(
            max_workspace_bytes=required, max_errors=options["max_errors"], summarize=options["summarize"]
        ),
    )
    assert report.valid and report.execution.effective_workers == 1
    assert (
        report.workspace.managed_bytes == required == sum(bytes_ for _, bytes_ in report.workspace.categories)
    )
    assert dict(report.workspace.categories) == categories


def test_nested_arrow_releases_gil():
    schema = LengthOrder.compile()
    size = 1_000_000
    values = pa.array([1] * (size - 1) + [0], type=pa.int64())
    items = pa.ListArray.from_arrays(pa.array([0, size], type=pa.int32()), values)
    batch = pa.record_batch([items], names=["items"])
    report = assert_thread_runs_during(lambda: lc.arrow.read(batch).validate(schema))
    assert [(issue.code, issue.path) for issue in report.errors] == [
        ("max_length", ("items",)), ("lower_bound", ("items", size - 1)),
    ]
    with ThreadPoolExecutor(max_workers=3) as pool:
        assert list(pool.map(lambda _: lc.arrow.read(batch).validate(schema), range(3))) == [report] * 3


def test_nested_arrow_borrowed_buffer_addresses():
    # The Rust import regression asserts identity after import. Also exercise
    # the same sliced layout through public validation and check producer ownership.
    data = _order_arrow_batch([{**VALID, "billing_address": VALID["shipping_address"]}, VALID])
    batch = data.slice(1, 1)
    list_array = batch.column("products")
    address = batch.column("billing_address")
    values = list_array.values.field("quantity")
    pointers = [address.buffers()[0].address, list_array.buffers()[1].address, values.buffers()[1].address]
    source = TrackedArray(batch)
    assert lc.arrow.read(source).validate(Order.compile()).valid
    assert source.released == {"schema": 1, "batch": 1}
    assert [address.buffers()[0].address, list_array.buffers()[1].address, values.buffers()[1].address] == pointers


def test_arrow_length_before_children():
    schema = LengthOrder.compile()
    batch = pa.record_batch([pa.array([[None, 0], None], type=pa.list_(pa.int64()))], names=["items"])
    expected = [("max_length", ("items",)), ("lower_bound", ("items", 1))]
    for cap in (0, 1, 8):
        report = lc.arrow.read(batch).validate(schema, options=lc.ValidationOptions(max_errors=cap))
        assert report.error_count == 2
        assert [(issue.code, issue.path) for issue in report.errors] == expected[:cap]


@pytest.mark.parametrize("case", ("valid", "late-child", "capped", "alias"))
def test_arrow_wrapped_models_and_typed_dicts(case):
    rows, expected = order_fixtures(case)
    if case == "alias":
        baseline = _order_arrow_batch([VALID])
        arrays = list(baseline.columns)
        address_type = pa.struct([("street", pa.string()), ("city", pa.string()), ("postal_code", pa.string())])
        arrays[1] = pa.array([rows[0]["shipping_address"]], type=address_type)
        batch = pa.record_batch(arrays, names=baseline.schema.names)
    else:
        batch = _order_arrow_batch(rows)
    root = pa.StructArray.from_arrays(batch.columns, fields=list(batch.schema))
    wrapped = pa.record_batch([root], names=["order"])
    for schema in (ModelWrapper.compile(), DictWrapper.compile()):
        if case == "alias":
            (issue,) = lc.arrow.read(None).check_schema(schema, wrapped.schema).errors
            assert (issue.source_name if issue.source_name is not None else issue.field, issue.code) == (
                "order",
                "physical_type",
            )
            with pytest.raises(SchemaMismatchError):
                lc.arrow.read(wrapped).validate(schema).raise_for_errors()
            continue
        assert lc.arrow.read(None).check_schema(schema, wrapped.schema).valid
        for cap in (0, 1, 100):
            stream = TrackedStream([wrapped.slice(i, 1) for i in range(len(rows))])
            report = lc.arrow.read(stream).validate(schema, options=lc.ValidationOptions(max_errors=cap))
            assert report.error_count == len(expected)
            assert [(issue.row, issue.code, issue.path) for issue in report.errors] == [
                (row, code, ("order", *path)) for row, code, path in expected[:cap]
            ]


def test_nested_metadata_rejects_cyclic_and_deep_storage():
    class Record(ValidationModel):
        items: list[int]

    schema = Record.compile()
    compatible = pa.record_batch([pa.array([[1]], type=pa.list_(pa.int64()))], names=["items"])

    def cycle(root):
        node = child(root, 0)
        children = (c.c_void_p * 1)(c.addressof(node))
        return replace(node, "children", c.addressof(children), children)

    producer = TrackedStream([compatible], patch_schema=cycle)
    with pytest.raises(UnsupportedInputError, match="cyclic"):
        lc.arrow.read(producer).validate(schema, options=lc.ValidationOptions(max_errors=0))
    assert producer.pulls == 0 and producer.released == {"stream": 1, "schema": 1}

    too_deep = pa.int64()
    for _ in range(35):
        too_deep = pa.list_(too_deep)
    with pytest.raises(UnsupportedInputError, match="excessively deep"):
        lc.arrow.read(None).check_schema(
            schema, pa.schema([("items", too_deep)]), options=lc.ValidationOptions(max_errors=0)
        )


def test_nested_integer_prepared_bounds_and_membership_preserve_diagnostics():
    class Entry(ValidationModel):
        interval: Annotated[int, Gt(-2), Lt(2)]
        permitted: Annotated[int, Gt(-2), Lt(2), OneOf(-1, 1)]

    class Batch(ValidationModel):
        entries: list[Entry | None]

    values = [-2, -1, 0, 1, 2]
    rows = [
        {"entries": [{"interval": value, "permitted": value} for value in values] + [None]},
    ]
    entry = pa.struct([("interval", pa.int64()), ("permitted", pa.int64())])
    arrow_schema = pa.schema([("entries", pa.list_(entry))])
    batch = pa.RecordBatch.from_pylist(rows, schema=arrow_schema)
    schema = Batch.compile()
    expected = [
        (("entries", 0, "interval"), "lower_bound"),
        (("entries", 0, "permitted"), "lower_bound"),
        (("entries", 2, "permitted"), "not_in_set"),
        (("entries", 4, "interval"), "upper_bound"),
        (("entries", 4, "permitted"), "upper_bound"),
    ]
    for report in (lc.arrow.read(batch).validate(schema), lc.records.read(rows).validate(schema)):
        assert report.error_count == len(expected)
        assert [(issue.path, issue.code) for issue in report.errors] == expected
