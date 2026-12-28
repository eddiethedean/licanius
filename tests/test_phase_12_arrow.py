"""Strict Arrow C producer conformance without a PyArrow producer."""


from collections import Counter
import ctypes as c
from importlib.util import find_spec
from typing import Annotated

import pytest

from arrow_ffi import _CArrowArray, _CArrowArrayStream, _CArrowSchema
import licanius as lc
import licanius.arrow as lca

_RELEASE = c.CFUNCTYPE(None, c.c_void_p)
_CALLBACK = c.CFUNCTYPE(c.c_int, c.c_void_p, c.c_void_p)
_LAST_ERROR = c.CFUNCTYPE(c.c_void_p, c.c_void_p)
_CAPSULE = c.pythonapi.PyCapsule_New
_CAPSULE.argtypes = [c.c_void_p, c.c_char_p, c.c_void_p]
_CAPSULE.restype = c.py_object


class Order(lca.Model):
    qty: Annotated[lc.Int64, lc.Ge(1)]


class Producer:
    """Own ctypes export storage until the adapter finishes consuming it."""

    def __init__(self):
        self.exports = Counter()
        self.releases = Counter()
        self.events = []
        self.owned = []

    def hold(self, obj):
        self.owned.append(obj)
        return obj

    def release(self, layout, name, child=None):
        @_RELEASE
        def callback(pointer):
            item = layout.from_address(pointer)
            self.releases[name] += 1
            self.events.append(("release", name))
            if child is not None and child.release:
                _RELEASE(child.release)(c.addressof(child))
            item.release = None

        return c.cast(self.hold(callback), c.c_void_p).value

    def schema(self, format_code=b"l"):
        child = self.hold(_CArrowSchema(
            format=self.string(format_code), name=self.string(b"qty"),
            release=self.release(_CArrowSchema, "field_schema"),
        ))
        children = self.hold((c.c_void_p * 1)(c.addressof(child)))
        return self.hold(_CArrowSchema(
            format=self.string(b"+s"), name=self.string(b""), n_children=1,
            children=c.addressof(children), release=self.release(_CArrowSchema, "schema", child),
        ))

    def string(self, text):
        return c.addressof(self.hold(c.create_string_buffer(text)))

    def root_array(self, child, length):
        children = self.hold((c.c_void_p * 1)(c.addressof(child)))
        validity = self.hold((c.c_void_p * 1)(None))
        return self.hold(_CArrowArray(
            length=length, n_buffers=1, buffers=c.addressof(validity), n_children=1,
            children=c.addressof(children), release=self.release(_CArrowArray, "batch", child),
        ))

    def array(self, values):
        data = self.hold((c.c_int64 * max(1, len(values)))(*values))
        buffers = self.hold((c.c_void_p * 2)(None, c.addressof(data)))
        child = self.hold(_CArrowArray(
            length=len(values), n_buffers=2, buffers=c.addressof(buffers),
            release=self.release(_CArrowArray, "column"),
        ))
        return self.root_array(child, len(values))

    def __arrow_c_schema__(self):
        self.exports["metadata"] += 1
        return _CAPSULE(c.addressof(self.schema()), b"arrow_schema", None)


class Batch(Producer):
    def __arrow_c_array__(self):
        self.exports["array"] += 1
        return (
            _CAPSULE(c.addressof(self.schema()), b"arrow_schema", None),
            _CAPSULE(c.addressof(self.array((3, 0, -1))), b"arrow_array", None),
        )


class Stream(Producer):
    def __init__(self, values, *, fail_at=None):
        super().__init__()
        self.values = values
        self.fail_at = fail_at
        self.pulls = 0

    def __arrow_c_stream__(self):
        self.exports["stream"] += 1

        @_CALLBACK
        def schema(_, out):
            c.memmove(out, c.byref(self.schema()), c.sizeof(_CArrowSchema))
            return 0

        @_CALLBACK
        def next_batch(_, out):
            position = self.pulls
            self.pulls += 1
            self.events.append(("pull", position))
            if position == self.fail_at:
                return 5
            if position == len(self.values):
                _CArrowArray.from_address(out).release = None
            else:
                c.memmove(out, c.byref(self.array(self.values[position])), c.sizeof(_CArrowArray))
            return 0

        message = self.string(b"test producer failure")

        @_LAST_ERROR
        def last_error(_):
            return message

        for callback in (schema, next_batch, last_error):
            self.hold(callback)
        stream = self.hold(_CArrowArrayStream(
            get_schema=c.cast(schema, c.c_void_p).value,
            get_next=c.cast(next_batch, c.c_void_p).value,
            get_last_error=c.cast(last_error, c.c_void_p).value,
            release=self.release(_CArrowArrayStream, "stream"),
        ))
        return _CAPSULE(c.addressof(stream), b"arrow_array_stream", None)


def test_strict_arrow_metadata_and_array_need_no_pyarrow():
    schema = Order.compile()
    source = Batch()
    assert lc.arrow.read(None).check_schema(schema, source).valid
    assert source.exports == {"metadata": 1}
    report = lc.arrow.read(source).validate(schema, options=lc.ValidationOptions(max_errors=1, summarize=True))
    assert source.exports == {"metadata": 1, "array": 1}
    assert report.rows_examined == 3 and report.error_count == 2
    assert [(e.row, e.field, e.code) for e in report.errors] == [(1, "qty", "lower_bound")]
    assert source.releases == {"schema": 2, "field_schema": 2, "batch": 1, "column": 1}


def test_strict_arrow_ordered_stream_release_and_probe():
    schema = Order.compile(dataset_rules=(lc.Monotonic("sequence", lc.FieldRef("qty")),))
    opts = {"max_errors": 1, "workers": 4, "summarize": True}
    budget = (
        lc.arrow.read(None, workers=opts["workers"])
        .estimate_workspace(
            schema, options=lc.ValidationOptions(max_errors=opts["max_errors"], summarize=opts["summarize"])
        )
        .required_bytes
    )
    source = Stream(((3,), (), (0, -1)))
    with pytest.raises(lc.MemoryBudgetError):
        lc.arrow.read(source, workers=opts["workers"]).validate(
            schema,
            options=lc.ValidationOptions(
                max_workspace_bytes=budget - 1, max_errors=opts["max_errors"], summarize=opts["summarize"]
            ),
        )
    assert source.exports == {} and source.pulls == 0
    report = lc.arrow.read(source, max_batches=3, workers=opts["workers"]).validate(
        schema,
        options=lc.ValidationOptions(
            max_workspace_bytes=budget, max_errors=opts["max_errors"], summarize=opts["summarize"]
        ),
    )
    assert report.error_count == 4 and report.execution.effective_workers == 1
    assert source.pulls == 4
    assert source.releases == {
        "stream": 1, "schema": 1, "field_schema": 1, "batch": 3, "column": 3,
    }
    assert source.events.index(("release", "batch")) < source.events.index(("pull", 1))

    limited = Stream(((3,), (2,), (1,)))
    with pytest.raises(lc.LimitExceededError) as error:
        lc.arrow.read(limited, max_batches=1).validate(schema)
    assert error.value.limit_name == "max_batches" and limited.pulls == 2
    assert limited.releases["batch"] == 2 and limited.releases["stream"] == 1


def test_strict_arrow_late_producer_error_releases_every_export():
    source = Stream(((3, 0),), fail_at=1)
    with pytest.raises(lc.ProducerError, match="test producer failure"):
        lc.arrow.read(source).validate(Order.compile(), options=lc.ValidationOptions(max_errors=0))
    assert source.pulls == 2
    assert source.releases == {
        "stream": 1, "schema": 1, "field_schema": 1, "batch": 1, "column": 1,
    }


class TextBatch(Producer):
    def __init__(self, large):
        super().__init__()
        self.large = large

    def __arrow_c_array__(self):
        self.exports["array"] += 1
        index_type = c.c_int64 if self.large else c.c_int32
        offsets = self.hold((index_type * 4)(0, 1, 2, 4))
        data = self.string(b"30-1")
        buffers = self.hold((c.c_void_p * 3)(None, c.addressof(offsets), data))
        child = self.hold(_CArrowArray(
            length=3, n_buffers=3, buffers=c.addressof(buffers),
            release=self.release(_CArrowArray, "column"),
        ))
        return (
            _CAPSULE(c.addressof(self.schema(b"U" if self.large else b"u")), b"arrow_schema", None),
            _CAPSULE(c.addressof(self.root_array(child, 3)), b"arrow_array", None),
        )


@pytest.mark.parametrize(("large", "width"), [(False, lc.Utf8), (True, lca.LargeUtf8)])
def test_report_only_arrow_text_accepts_both_c_data_text_widths(large, width):
    schema = Order.compile()
    source = TextBatch(large)
    mapping = {"qty": width}
    assert (
        lc.arrow.read(None, text_sources=mapping).check_support(schema, operation="validate", coerce=True).supported
    )
    plan = lc.arrow.read(None, text_sources=mapping).estimate_workspace(
        schema, coerce=True, options=lc.ValidationOptions(max_errors=1)
    )
    report = lc.arrow.read(source, text_sources=mapping).validate(
        schema, coerce=True, options=lc.ValidationOptions(max_errors=1, max_workspace_bytes=plan.required_bytes)
    )
    assert report.error_count == 2 and report.errors[0].row == 1 and report.truncated
    assert source.releases == {"schema": 1, "field_schema": 1, "batch": 1, "column": 1}


@pytest.mark.parametrize("blocker", [None, "ordered_dataset", "arrow_text_target"])
def test_missing_pyarrow_for_text_output_is_reported_before_export(blocker):
    if find_spec("pyarrow") is not None:
        pytest.skip("requires an installation without PyArrow")
    source = TextBatch(False)
    if blocker == "ordered_dataset":
        schema = Order.compile(dataset_rules=(lc.Monotonic("sequence", lc.FieldRef("qty")),))
    elif blocker == "arrow_text_target":
        class TextOrder(lca.Model):
            qty: str

        schema = TextOrder.compile()
    else:
        schema = Order.compile()
    options = dict(text_sources={"qty": lc.Utf8}, max_batches=1, max_output_bytes=1024)
    if blocker is not None:
        # Unsupported operations are rejected before PyArrow is required.
        support = lc.arrow.read(None, text_sources=options["text_sources"]).check_support(
            schema, operation="normalize", coerce=True
        )
        assert support.reason.feature == blocker
        report, output = lc.arrow.read(
            source, text_sources=options["text_sources"], max_batches=options["max_batches"]
        ).normalize(schema, max_output_bytes=options["max_output_bytes"], coerce=True, names="alias")
        assert output is None and report.unsupported.feature == blocker
        assert not source.exports and not source.releases
        return
    with pytest.raises(ImportError, match=r"install licanius\[arrow\]") as error:
        lc.arrow.read(None, text_sources=options["text_sources"]).check_support(
            schema, operation="normalize", coerce=True
        )
    assert isinstance(error.value.__cause__, ModuleNotFoundError)
    with pytest.raises(ImportError, match=r"install licanius\[arrow\]") as error:
        lc.arrow.read(source, text_sources=options["text_sources"], max_batches=options["max_batches"]).normalize(
            schema, max_output_bytes=options["max_output_bytes"], coerce=True, names="alias"
        )
    assert isinstance(error.value.__cause__, ModuleNotFoundError)
    assert source.exports == {} and source.releases == {}


def test_wide_arrow_text_selection_uses_schema_order_and_rejects_unknown_names():
    pa = pytest.importorskip("pyarrow")
    names = [f"qty{i}" for i in range(2048)]
    model = type("WideOrder", (lca.Model,), {
        "__annotations__": dict.fromkeys(names, Annotated[lc.Int64, lc.Ge(1)]),
    })
    schema = model.compile()
    layouts = dict.fromkeys(reversed(names), lc.Utf8)
    source = pa.record_batch([pa.array(["0"])] * len(names), names=names)

    assert lc.arrow.read(None, text_sources=layouts).check_support(schema, operation='validate', coerce=True).supported
    for mapping in (layouts, dict.fromkeys(names, lc.Utf8)):
        report = lc.arrow.read(source, text_sources=mapping).validate(schema, coerce=True)
        assert report.error_count == len(names)
        assert [issue.field for issue in report.errors] == names[:100]

    del layouts[names[-1]]
    layouts["unknown"] = lc.Utf8
    for mapping in (layouts, {"unknown": lc.Utf8}):
        with pytest.raises(lc.InvalidOptionError, match="unknown text source field"):
            lc.arrow.read(source, text_sources=mapping).validate(schema, coerce=True)


@pytest.mark.parametrize("layout", ["flat", "struct_field", "list_item"])
def test_arrow_rejects_nul_field_names_before_export(layout):
    name = "qty\0internal"

    class Item(lca.Model):
        qty: Annotated[lc.Int64, lc.Alias(name)]

    class Group(lca.Model):
        item: Item

    class ItemList(lca.Model):
        items: list[Item]

    record, path, model = {
        "flat": ({name: 1}, ("qty",), Item),
        "struct_field": ({"item": {name: 1}}, ("item", "qty"), Group),
        "list_item": ({"items": [{name: 1}]}, ("items", "qty"), ItemList),
    }[layout]
    schema = model.compile()
    assert lc.records.read_one(record).validate(schema).valid

    producer = Stream([(1,)])
    support = lc.arrow.read(None).check_support(schema, options=lc.ValidationOptions(max_errors=0))
    assert not support.supported
    assert support.reason.feature == "arrow_field_name"
    assert support.reason.path == path
    report = lc.arrow.read(producer).validate(schema, options=lc.ValidationOptions(max_errors=0))
    assert report.status == "unsupported"
    assert report.unsupported == support.reason

    reader = lc.arrow.read(producer)
    metadata = reader.check_support(schema, operation="check_schema")
    assert metadata.reason.feature == "arrow_field_name"
    assert metadata.reason.path == path
    assert reader.check_schema(schema, producer).unsupported == metadata.reason
    assert reader.estimate_workspace(schema) == support.reason
    assert not producer.exports


def test_arrow_text_rejects_nul_field_names_before_export():
    name = "qty\0internal"

    class Item(lca.Model):
        qty: Annotated[lc.Int64, lc.Alias(name)]

    schema = Item.compile()
    options = {"text_sources": {"qty": lc.Utf8}}
    support = lc.arrow.read(None, text_sources=options["text_sources"]).check_support(
        schema, operation="validate", coerce=True
    )
    producer = Batch()
    report = lc.arrow.read(producer, text_sources=options['text_sources']).validate(schema, coerce=True)
    assert not support.supported
    assert support.reason.feature == "arrow_field_name"
    assert support.reason.path == ("qty",)
    assert report.unsupported == support.reason
    assert not producer.exports


@pytest.mark.parametrize("limit", ["max_output_bytes", "output_schema_bytes"])
def test_text_plan_rejects_partial_output_limits_before_export(limit):
    from licanius_arrow._provider import _plan

    class Source:
        def __arrow_c_stream__(self):
            pytest.fail("input acquired before validating the output budget")

    plan = _plan(Order.compile()._wire("direct").description)
    with pytest.raises(ValueError, match="requires both"):
        plan.arrow_text(Source(), text_sources={"qty": "Utf8"}, **{limit: 1024})


class ViewStream(Stream):
    """C Data view descriptors and a trailing size vector without PyArrow."""

    def schema(self):
        return super().schema(b"vu")

    def array(self, values):
        import struct

        text = b"1234567890123"
        slots = self.string(struct.pack("<i4sii", 13, text[:4], 0, 0) + struct.pack("<i12s", 1, values))
        sizes = self.hold((c.c_int64 * 1)(len(text)))
        pointers = self.hold((c.c_void_p * 4)(None, slots, self.string(text), c.addressof(sizes)))
        column = self.hold(_CArrowArray(
            length=2, n_buffers=4, buffers=c.addressof(pointers),
            release=self.release(_CArrowArray, "column"),
        ))
        return self.root_array(column, 2)


def test_view_stream_conversion_budget_and_release():
    mapping = {"qty": lca.Utf8View}
    reader = lc.arrow.read(None, text_sources=mapping)
    estimate = reader.estimate_workspace(Order, coerce=True)
    assert (estimate.estimate, estimate.required_bytes, estimate.categories) == ("unknown", None, ())
    # The fixed portion is still reserved before requesting a C export.
    budget = lc.arrow.read(None, text_sources={"qty": lc.Utf8}).estimate_workspace(
        Order, coerce=True).required_bytes
    source = ViewStream([b"0", b"1"])
    with pytest.raises(lc.MemoryBudgetError):
        lc.arrow.read(source, text_sources=mapping).validate(
            Order, coerce=True, options=lc.ValidationOptions(max_workspace_bytes=budget - 1))
    assert not source.exports
    report = lc.arrow.read(source, text_sources=mapping).validate(
        Order, coerce=True, options=lc.ValidationOptions(max_workspace_bytes=budget))
    assert report.rows_examined == 4 and [(e.row, e.code) for e in report.errors] == [(1, "lower_bound")]
    assert source.releases == {"stream": 1, "batch": 2, "column": 2, "schema": 1, "field_schema": 1}
    bad = ViewStream([b"0", b"1\1"])
    with pytest.raises(lc.UnsupportedInputError):
        lc.arrow.read(bad, text_sources=mapping).validate(
            Order, coerce=True, options=lc.ValidationOptions(max_errors=1))
    assert bad.releases == source.releases


class ListViewStream(Stream):
    """Independent starts and sizes with one physical slot outside each slice."""

    def __init__(self, large, sizes=(2, 2)):
        super().__init__(((2, 0, 3), (2, 0, 3)))
        self.large = large
        self.sizes = sizes

    def schema(self):
        schema = super().schema(b"+vL" if self.large else b"+vl")
        column = _CArrowSchema.from_address(c.c_void_p.from_address(schema.children).value)
        item = self.hold(_CArrowSchema(
            format=self.string(b"i"), name=self.string(b"element"),
            release=self.release(_CArrowSchema, "item_schema"),
        ))
        column.n_children = 1
        column.children = c.addressof(self.hold((c.c_void_p * 1)(c.addressof(item))))
        column.release = self.release(_CArrowSchema, "field_schema", item)
        return schema

    def array(self, values):
        data = self.hold((c.c_int32 * 4)(-1, *values))
        buffers = self.hold((c.c_void_p * 2)(None, c.addressof(data)))
        items = self.hold(_CArrowArray(
            offset=1, length=3, n_buffers=2, buffers=c.addressof(buffers),
            release=self.release(_CArrowArray, "items"),
        ))
        width = c.c_int64 if self.large else c.c_int32
        offsets = self.hold((width * 3)(0, 0, 1))
        sizes = self.hold((width * 3)(0, *self.sizes))
        spans = self.hold((c.c_void_p * 3)(None, c.addressof(offsets), c.addressof(sizes)))
        child = self.hold((c.c_void_p * 1)(c.addressof(items)))
        column = self.hold(_CArrowArray(
            offset=1, length=2, n_buffers=3, buffers=c.addressof(spans), n_children=1, children=c.addressof(child),
            release=self.release(_CArrowArray, "column", items),
        ))
        return self.root_array(column, 2)


@pytest.mark.parametrize("large", [False, True])
def test_list_view_stream_limits_and_owner_release(large):
    layout = lca.LargeListView if large else lca.ListView
    model = type("Order", (lca.Model,), {
        "__annotations__": {"qty": layout[Annotated[lc.Int32, lc.Gt(0)]]},
    }).compile()
    for limit, sizes, error in [
        (8, (2, 2), None), (3, (2, 2), lc.LimitExceededError),
        (0, (1, -1), lc.UnsupportedInputError), (8, (1, 3), lc.UnsupportedInputError),
    ]:
        source = ListViewStream(large, sizes)
        reader = lca.read(source, max_logical_visits=limit)
        if error:
            with pytest.raises(error):
                reader.validate(model, options=lc.ValidationOptions(max_errors=0))
            assert source.pulls == 1
            batches = 1
        else:
            report = reader.validate(model)
            assert [(e.row, e.path) for e in report.errors] == [(i, ("qty", 1 - i % 2)) for i in range(4)]
            batches = 2
        assert source.releases == {
            "schema": 1, "field_schema": 1, "item_schema": 1, "stream": 1,
            "batch": batches, "column": batches, "items": batches,
        }
