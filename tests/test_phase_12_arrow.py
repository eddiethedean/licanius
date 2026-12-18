"""Strict Arrow C producer conformance without a PyArrow producer."""

from _legacy import legacy
from collections import Counter
import ctypes as c
from importlib.util import find_spec
from typing import Annotated

import pytest

from arrow_ffi import _CArrowArray, _CArrowArrayStream, _CArrowSchema
import licanius as lc
import licanius_arrow as lca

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
    assert legacy(schema).arrow.check_schema(source).valid
    assert source.exports == {"metadata": 1}
    report = legacy(schema).arrow.validate(source, max_errors=1, summarize=True)
    assert source.exports == {"metadata": 1, "array": 1}
    assert report.rows_examined == 3 and report.error_count == 2
    assert [(e.row, e.field, e.code) for e in report.errors] == [(1, "qty", "lower_bound")]
    assert source.releases == {"schema": 2, "field_schema": 2, "batch": 1, "column": 1}


def test_strict_arrow_ordered_stream_release_and_probe():
    schema = Order.compile(dataset_rules=(lc.Monotonic("sequence", lc.FieldRef("qty")),))
    opts = {"max_errors": 1, "workers": 4, "summarize": True}
    budget = legacy(schema).estimate_workspace(mode="arrow", **opts).required_bytes
    source = Stream(((3,), (), (0, -1)))
    with pytest.raises(lc.MemoryBudgetError):
        legacy(schema).arrow.validate(source, memory_budget=budget - 1, **opts)
    assert source.exports == {} and source.pulls == 0
    report = legacy(schema).arrow.validate(source, memory_budget=budget, max_batches=3, **opts)
    assert report.error_count == 4 and report.effective_workers == 1
    assert source.pulls == 4
    assert source.releases == {
        "stream": 1, "schema": 1, "field_schema": 1, "batch": 3, "column": 3,
    }
    assert source.events.index(("release", "batch")) < source.events.index(("pull", 1))

    limited = Stream(((3,), (2,), (1,)))
    with pytest.raises(lc.LimitExceededError) as error:
        legacy(schema).arrow.validate(limited, max_batches=1)
    assert error.value.limit_name == "max_batches" and limited.pulls == 2
    assert limited.releases["batch"] == 2 and limited.releases["stream"] == 1


def test_strict_arrow_late_producer_error_releases_every_export():
    source = Stream(((3, 0),), fail_at=1)
    with pytest.raises(lc.ProducerError, match="test producer failure"):
        legacy(Order.compile()).arrow.validate(source, max_errors=0)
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
    assert legacy(schema).check_support(adapter="arrow", operation="validate_text", text_sources=mapping).supported
    plan = legacy(schema).estimate_workspace(mode="arrow_text", text_sources=mapping, max_errors=1)
    report = legacy(schema).arrow.validate_text(source, text_sources=mapping, max_errors=1, memory_budget=plan.required_bytes)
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
    if blocker == "ordered_dataset":
        # 0.13: an unsupported request is reported before PyArrow is required.
        support = legacy(schema).check_support(adapter="arrow", operation="coerce_text", **options)
        assert support.reason.feature == "ordered_dataset"
        report, output = legacy(schema).arrow.coerce_text(source, **options)
        assert output is None and report.unsupported.feature == "ordered_dataset"
        assert not source.exports and not source.releases
        return
    with pytest.raises(ImportError, match=r"install licanius\[arrow\]") as error:
        legacy(schema).check_support(adapter="arrow", operation="coerce_text", **options)
    assert isinstance(error.value.__cause__, ModuleNotFoundError)
    with pytest.raises(ImportError, match=r"install licanius\[arrow\]") as error:
        legacy(schema).arrow.coerce_text(source, **options)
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

    assert legacy(schema).check_support(adapter="arrow", operation="validate_text", text_sources=layouts).supported
    for mapping in (layouts, dict.fromkeys(names, lc.Utf8)):
        report = legacy(schema).arrow.validate_text(source, text_sources=mapping)
        assert report.error_count == len(names)
        assert [issue.field for issue in report.errors] == names[:100]

    del layouts[names[-1]]
    layouts["unknown"] = lc.Utf8
    for mapping in (layouts, {"unknown": lc.Utf8}):
        with pytest.raises(lc.InvalidOptionError, match="unknown text source field"):
            legacy(schema).arrow.validate_text(source, text_sources=mapping)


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
        "flat": ({name: 1}, (name,), Item),
        "struct_field": ({"item": {name: 1}}, ("item", name), Group),
        "list_item": ({"items": [{name: 1}]}, ("items", name), ItemList),
    }[layout]
    schema = model.compile()
    assert legacy(schema).records.validate_one(record).valid

    producer = Stream([(1,)])
    support = legacy(schema).check_support(adapter="arrow", max_errors=0)
    assert not support.supported
    assert support.reason.feature == "arrow_field_name"
    assert support.reason.path == path
    report = legacy(schema).validate_many(producer, max_errors=0)
    assert report.status == "unsupported"
    assert report.unsupported == support.reason

    for operation, check, source, options in (
        ("check_schema", legacy(schema).check_schema, (producer,), {}),
        ("estimate_workspace", legacy(schema).estimate_workspace, (), {"mode": "arrow"}),
    ):
        support = legacy(schema).check_support(adapter="arrow", operation=operation, **options)
        assert not support.supported
        assert support.reason.feature == "arrow_field_name"
        assert support.reason.path == path
        with pytest.raises(lc.UnsupportedOperationError) as rejected:
            check(*source, **options)
        assert rejected.value.report.unsupported == support.reason
    assert not producer.exports


def test_arrow_text_rejects_nul_field_names_before_export():
    name = "qty\0internal"

    class Item(lca.Model):
        qty: Annotated[lc.Int64, lc.Alias(name)]

    schema = Item.compile()
    options = {"text_sources": {"qty": lc.Utf8}}
    support = legacy(schema).check_support(adapter="arrow", operation="validate_text", **options)
    producer = Batch()
    report = legacy(schema).arrow.validate_text(producer, **options)
    assert not support.supported
    assert support.reason.feature == "arrow_field_name"
    assert support.reason.path == (name,)
    assert report.unsupported == support.reason
    assert not producer.exports
