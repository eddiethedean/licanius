"""Independent layout and report expectations for Phase 0.11 inheritance."""

from __future__ import annotations


import gc
import json
import sys
import types
import weakref
from concurrent.futures import ThreadPoolExecutor
from typing import Annotated, ClassVar, Generic, TypeVar, no_type_check

import pytest

import licanius as lc
import licanius.arrow as lca


class EventKey(lca.Model):
    account: Annotated[lc.UInt64, lc.Alias("account.id")]
    sequence: lc.UInt64 | None


class Payment(EventKey):
    cents: int
    sequence: lc.UInt64


class DirectPayment(lca.Model):
    account: Annotated[lc.UInt64, lc.Alias("account.id")]
    sequence: lc.UInt64
    cents: int


class Envelope(lca.Model):
    header: EventKey
    payments: list[Payment]


class DirectEnvelope(lca.Model):
    header: EventKey
    payments: list[DirectPayment]


@pytest.mark.parametrize("nested", [False, True])
def test_multiple_inheritance_annotations_and_metadata(nested):
    class Root(lca.Model):
        id: Annotated[int, lc.Alias("account.id"), lc.Ge(1)]

    class Left(Root):
        region: str

    class Right(Root):
        source: str
        id: str

    class Hidden(Root):
        id: ClassVar[int] = 5
        source: str

    class Flag(lca.Model):
        active: bool

    class Extended(Root, Flag):
        region: str

    class Both(Left, Right):
        pass

    class Reverse(Right, Left):
        pass

    class Reset(Left, Right):
        id: int

    class Mask(Left, Hidden):
        pass

    class Restore(Mask):
        id: int

    class Combined(Extended, Right):
        pass

    for model, row, fields in (
        # Normal MRO finds Right's override before Root's aliased declaration.
        (Both, {"id": "s", "source": "s", "region": "r"}, ("id", "source", "region")),
        (Reverse, {"id": "s", "source": "s", "region": "r"}, ("id", "region", "source")),
        (Reset, {"id": 0, "source": "s", "region": "r"}, ("id", "source", "region")),
        (Mask, {"source": "s", "region": "r"}, ("source", "region")),
        (Restore, {"id": 0, "source": "s", "region": "r"}, ("id", "source", "region")),
        (Combined, {"active": True, "id": "s", "source": "s", "region": "r"},
         ("active", "id", "source", "region")),
    ):
        schema = model.compile()
        assert schema.model_name == model.__name__
        assert schema.fields == fields
        if nested:
            class Wrapper(lca.Model):
                items: list[model]

            assert lc.records.read_one({'items': [row]}).validate(Wrapper.compile()).valid
        else:
            assert lc.records.read_one(row).validate(schema).valid

    extended = Extended.compile()
    row = {"active": True, "account.id": 0, "region": "r"}
    assert lc.records.read_one(row).validate(extended).errors[0].code == "lower_bound"


def test_annotated_classvar_preserves_its_slot_for_reintroduction():
    class Hidden(Payment):
        sequence: Annotated[ClassVar[int], "metadata"] = 3

    class Restored(Hidden):
        sequence: int

    assert Hidden.compile().fields == ("account", "cents")
    assert lc.records.read_one({'account.id': 1, 'cents': 1}).validate(Hidden.compile()).valid
    restored = Restored.compile()
    assert restored.fields == ("account", "sequence", "cents")
    report = lc.records.read_one({'account.id': 1, 'cents': 1}).validate(restored)
    assert [(e.field_index, e.code) for e in report.errors] == [(1, "missing_field")]


def test_earlier_base_descriptor_cannot_shadow_a_later_base_field():
    class Descriptor:
        def __get__(self, instance, owner):
            pytest.fail("descriptor invoked during compilation")

    class Helpers(lca.Model):
        sequence = Descriptor()

    class Ambiguous(Helpers, Payment):
        pass

    class Descendant(Ambiguous):
        sequence: int

    for model in (Ambiguous, Descendant):
        with pytest.raises(lc.SchemaError, match="shadowing.*sequence"):
            model.compile()


@pytest.mark.parametrize("cap", [0, 1, 2, 3, 100])
@pytest.mark.parametrize("route", ["rows", "json", "batch", "stream"])
def test_nested_base_and_child_bind_predicates(cap, route):
    predicates = (
        lc.RowPredicate("header_order", lc.Compare(
            lc.FieldRef("header", "account"), "<=", lc.FieldRef("header", "sequence"),
        ), on_null="fail"),
        lc.ItemPredicate("payment_order", lc.FieldRef("payments"), lc.Compare(
            lc.FieldRef("account"), "<=", lc.FieldRef("sequence"),
        ), on_null="fail"),
    )
    rows = [{
        "header": {"account.id": 7, "sequence": None},
        "payments": [
            {"account.id": 7, "sequence": 6, "cents": 4},
            {"account.id": 7, "sequence": None, "cents": 5},
        ],
    }]
    valid = [{
        "header": {"account.id": 7, "sequence": 7},
        "payments": [
            {"account.id": 7, "sequence": 7, "cents": 4},
            {"account.id": 7, "sequence": 8, "cents": 5},
        ],
    }]
    expected = [
        (0, None, (), "predicate_null", "header_order"),
        (0, 1, ("payments", 0), "predicate_failed", "payment_order"),
        (0, 1, ("payments", 1, "sequence"), "null_not_allowed", None),
    ]

    def validate(schema, data):
        if route == "rows":
            return lc.records.read(data).validate(schema, options=lc.ValidationOptions(max_errors=cap, summarize=True))
        if route == "json":
            return lc.json.read(json.dumps(data).encode()).validate(schema, options=lc.ValidationOptions(max_errors=cap))
        pa = pytest.importorskip("pyarrow")
        fields = [("account.id", pa.uint64()), ("sequence", pa.uint64())]
        layout = pa.schema([
            ("header", pa.struct(fields)),
            ("payments", pa.list_(pa.struct([*fields, ("cents", pa.int64())]))),
        ])
        assert lc.arrow.read(None).check_schema(schema, layout).valid
        batch = pa.RecordBatch.from_pylist(data, schema=layout)
        source = batch if route == "batch" else pa.RecordBatchReader.from_batches(layout, [batch])
        return lc.arrow.read(source).validate(schema, options=lc.ValidationOptions(max_errors=cap, summarize=True))

    for model in (Envelope, DirectEnvelope):
        schema = model.compile(predicates=predicates)
        assert validate(schema, valid).valid
        report = validate(schema, rows)
        assert report.error_count == 3 and report.truncated == (cap < 3)
        assert [(e.row, e.field_index, e.path, e.code, e.rule_id)
                for e in report.errors] == expected[:cap]
        if route == "json":
            assert report.failure_summary is None
        else:
            assert [(f.field, f.code, f.count) for f in report.failure_summary] == [
                ("payments", "null_not_allowed", 1), ("payments", "predicate_failed", 1),
                (None, "predicate_null", 1),
            ]


def test_excluded_slots_and_overrides_align_arrow_diagnostics():
    pa = pytest.importorskip("pyarrow")

    class Parent(lca.Model):
        removed: float
        count: Annotated[int, lc.Alias("old.count")]
        label: Annotated[str, lc.Alias("external.label")]

    class Child(Parent):
        removed: ClassVar[float] = 1.0
        count: float
        active: bool

    class Direct(lca.Model):
        count: float
        label: Annotated[str, lc.Alias("external.label")]
        active: bool

    metadata = pa.schema([
        ("count", pa.int64()), ("external.label", pa.large_string()), ("active", pa.int8()),
    ])
    expected = [(0, "count", "float"), (1, "external.label", "str"), (2, "active", "bool")]
    for cap in (0, 1, 3, 100):
        report = lc.arrow.read(None).check_schema(
            Child.compile(), metadata, options=lc.ValidationOptions(max_errors=cap)
        )
        assert report == lc.arrow.read(None).check_schema(
            Direct.compile(), metadata, options=lc.ValidationOptions(max_errors=cap)
        )
        assert report.error_count == 3 and report.truncated == (cap < 3)
        assert [
            (i.field_index, i.source_name if i.source_name is not None else i.field, i.annotation_alias)
            for i in report.errors
        ] == expected[:cap]


def test_failed_child_compile_can_retry_without_clearing_any_cache():
    @no_type_check
    class Parent(lca.Model):
        original: int

    class Child(Parent):
        extra: Annotated[str, lc.Alias("original")]

    with pytest.raises(lc.SchemaError, match="reserved by both"):
        Child.compile()
    Child.__annotations__["extra"] = str
    schema = Child.compile()
    assert schema.fields == ("original", "extra")
    assert lc.records.read_one({'original': 1, 'extra': 'x'}).validate(schema).valid
    assert Child.compile() is schema


def test_override_can_repair_layout_but_cannot_hide_invalid_declaration():
    class Empty(lca.Model):
        pass

    class Parent(lca.Model):
        key: Annotated[int, lc.Alias("id")]

    class Other(lca.Model):
        value: Annotated[int, lc.Alias("id")]

    class Collision(Parent, Other):
        pass

    class Repaired(Collision, Empty):
        key: int

    assert lc.records.read_one({'id': 2, 'key': 1}).validate(Repaired.compile()).valid
    with pytest.raises(lc.SchemaError, match="reserved by both"):
        Collision.compile()

    class Unresolved(lca.Model):
        value: UndefinedInThisModule

    class Default(lca.Model):
        value: int = 1

    class Descriptor:
        def __get__(self, instance, owner):
            raise AssertionError("the compiler accessed a shadowing descriptor")

    class Shadow(Other):
        value = Descriptor()

    for base, match in ((Unresolved, "resolve"), (Default, "defaults"), (Shadow, "shadowing")):
        fixed = type("Fixed", (base,), {"__annotations__": {"value": int}})
        with pytest.raises(lc.SchemaError, match=match):
            fixed.compile()

    param = TypeVar("param")

    class GenericModel(lca.Model, Generic[param]):
        value: int

    class Concrete(GenericModel[int]):
        pass

    class Mixin:
        pass

    class Mixed(Other, Mixin):
        pass

    for model in (Concrete, Mixed):
        with pytest.raises(lc.SchemaError):
            model.compile()


@pytest.mark.parametrize("future", ["", "from __future__ import annotations\n"])
def test_annotation_owner_across_modules(monkeypatch, future):
    parent = types.ModuleType("_licanius_inheritance_parent")
    child = types.ModuleType("_licanius_inheritance_child")
    monkeypatch.setitem(sys.modules, parent.__name__, parent)
    monkeypatch.setitem(sys.modules, child.__name__, child)
    exec(compile(future + """
from licanius import ValidationModel, UInt8 as Width
class Parent(ValidationModel):
    keep: Width
    replace: Width
""", "<parent>", "exec", dont_inherit=True), vars(parent))
    exec(compile(future + """
from licanius import UInt64 as Width
from _licanius_inheritance_parent import Parent
class Child(Parent):
    replace: Width
""", "<child>", "exec", dont_inherit=True), vars(child))
    schema = child.Child.compile()
    assert lc.records.read_one({'keep': 255, 'replace': 256}).validate(schema).valid
    assert [e.field for e in lc.records.read_one({'keep': 256, 'replace': 256}).validate(schema).errors] == ["keep"]


def test_child_uses_only_live_declaring_invocation():
    def declare():
        Width = lc.UInt8

        class Parent(lca.Model):
            value: "Width"

        class Live(Parent):
            pass

        assert lc.records.read_one({'value': 255}).validate(Live.compile()).valid
        return Parent

    class Expired(declare()):
        Width = lc.UInt64

    with pytest.raises(lc.SchemaError, match="live declaration scope"):
        Expired.compile()


@pytest.mark.parametrize("cooperative", [False, True])
def test_custom_subclass_hook_preserves_verified_annotation_scope(monkeypatch, cooperative):
    monkeypatch.setitem(globals(), "HookWidth", lc.UInt64)

    class Hook(lca.Model):
        def __init_subclass__(cls):
            if cooperative:
                super().__init_subclass__()

    def factory():
        HookWidth = lc.UInt8

        class Parent(Hook):
            value: HookWidth

        class Child(Parent):
            pass

        class Evaluated(Hook):
            __annotations__ = {"value": HookWidth}

        if cooperative:
            schema = Child.compile()
            assert lc.records.read_one({'value': 255}).validate(schema).valid
            assert lc.records.read_one({'value': 256}).validate(schema).errors[0].code == "out_of_range"
        else:
            with pytest.raises(lc.SchemaError, match="declaration scope"):
                Child.compile()
        return Child, Evaluated

    child, evaluated = factory()
    child.clear_schema_cache()
    with pytest.raises(lc.SchemaError, match="declaration scope"):
        child.compile()
    assert lc.records.read_one({'value': 256}).validate(evaluated.compile()).errors[0].code == "out_of_range"


def test_expired_local_enclosing_class_cannot_redirect_a_late_base_binding(monkeypatch):
    monkeypatch.setitem(globals(), "LateWidth", lc.UInt64)

    def factory():
        class Group:
            class Parent(lca.Model):
                value: LateWidth

            LateWidth = lc.UInt8

        class Child(Group.Parent):
            pass

        schema = Child.compile()
        assert lc.records.read_one({'value': 256}).validate(schema).errors[0].code == "out_of_range"
        return Group.Parent, Child

    parent, child = factory()
    gc.collect()
    child.clear_schema_cache()
    for model in (parent, child):
        with pytest.raises(lc.SchemaError, match="live declaration scope"):
            model.compile()


@pytest.mark.parametrize("parent_first", [True, False])
def test_snapshot_identity_and_lifetime(parent_first):
    class Equal(type):
        __hash__ = None

        def __eq__(self, other):
            return True

    def compile_family():
        parent = Equal("Parent", (lca.Model,), {"__annotations__": {"id": lc.UInt8}})
        child = Equal("Child", (parent,), {})
        sibling = Equal("Sibling", (parent,), {})
        if not parent_first:
            child.compile()
            sibling.compile()
        cached = parent.compile(), child.compile(), sibling.compile()
        with ThreadPoolExecutor(max_workers=4) as pool:
            assert all(schema is cached[1] for schema in pool.map(lambda _: child.compile(), range(16)))
        parent.__annotations__["id"] = lc.UInt64
        child.clear_schema_cache()
        new = child.compile()
        assert parent.compile() is cached[0] and sibling.compile() is cached[2]
        return tuple(map(weakref.ref, (parent, child, sibling))), cached, new

    refs, cached, new = compile_family()
    gc.collect()
    assert all(ref() is None for ref in refs)
    assert lc.records.read_one({'id': 256}).validate(new).valid
    assert all(lc.records.read_one({'id': 256}).validate(schema).errors[0].code == "out_of_range"
               for schema in cached)


def test_inherited_conversion_preserves_each_routes_output_order():
    schema = Payment.compile()
    rows = [{"cents": "4", "sequence": 10, "account.id": 7}]
    before = rows[0].copy()
    assert not lc.records.read(rows).validate(schema).valid
    report, output = lc.records.read(rows).normalize(schema, coerce=True, names='alias')
    # 0.13 output follows model order.
    assert report.valid and list(output[0]) == ["account.id", "sequence", "cents"]
    assert output[0] == {**before, "cents": 4} and rows[0] == before
    report, output = lc.json.read(json.dumps(rows).encode()).normalize(schema, coerce=True, names='alias')
    assert report.valid and list(output[0]) == ["account.id", "sequence", "cents"]
    assert output[0]["cents"] == 4
    report, output = lc.records.read(rows + [{"account.id": 7, "sequence": 11, "cents": "x"}]).normalize(
        schema, coerce=True, names="alias"
    )
    assert not report.valid and output is None and rows[0] == before


def test_nested_limits_and_inherited_storage():
    class Child(lca.Model):
        value: int

    class Extended(Child):
        pass

    def nest(levels):
        model = Extended
        for level in range(levels):
            model = type(f"Level{level}", (lca.Model,), {"__annotations__": {"child": model}})
        return model

    for deep_first in (False, True):
        shapes = [("shallow", Extended), ("deep", nest(14))]
        if deep_first:
            shapes.reverse()
        type("Valid", (lca.Model,), {"__annotations__": dict(shapes)}).compile()
        shapes = [(key, nest(15) if key == "deep" else shape) for key, shape in shapes]
        with pytest.raises(lc.SchemaError, match="16-level depth limit"):
            type("TooDeep", (lca.Model,), {"__annotations__": dict(shapes)}).compile()

    scalars = type("Scalars", (lca.Model,), {
        "__annotations__": {f"x{i}": int for i in range(2045)},
    })

    class Boundary(scalars):
        left: Extended
        right: Extended

    Boundary.compile()

    class TooWide(Boundary):
        third: Extended

    with pytest.raises(lc.SchemaError, match="4096-node limit"):
        TooWide.compile()

    class Encoded(lca.Model):
        kind: Annotated[str, lca.Dictionary(lc.Int8)]

    class Nested(Encoded):
        child: Extended

    with pytest.raises(lc.SchemaError, match="unencoded"):
        Nested.compile()

    class Override(Encoded):
        kind: Extended

    class FlatAgain(Override):
        kind: str

    assert lc.records.read_one({'kind': {'value': 4}}).validate(Override.compile()).valid
    assert lc.records.read_one({'kind': 'text'}).validate(FlatAgain.compile()).valid

    class CycleBase(lca.Model):
        value: Cycle

    class Cycle(CycleBase):
        pass

    with pytest.raises(lc.SchemaError, match="recursive nested"):
        Cycle.compile()


def test_shared_ancestors_are_resolved_once(monkeypatch):
    import licanius_api._compiler as compiler

    seen = []
    resolve = compiler._own_model_annotations

    def record(model):
        seen.append(model)
        return resolve(model)

    monkeypatch.setattr(compiler, "_own_model_annotations", record)

    class Root(lca.Model):
        value: int

    model = Root
    for level in range(12):
        left = type(f"Left{level}", (model,), {})
        right = type(f"Right{level}", (model,), {})
        model = type(f"Join{level}", (left, right), {})
    schema = model.compile()
    assert schema.fields == ("value",)
    assert len(seen) == 37 and len({id(owner) for owner in seen}) == 37


def test_inherited_arrow_text_conversion_and_preflight():
    pa = pytest.importorskip("pyarrow")
    pa_source = pa.record_batch([
        pa.array([7], pa.uint64()), pa.array([10], pa.uint64()), pa.array(["4"]),
    ], names=["account.id", "sequence", "cents"])
    schema = Payment.compile()
    assert not lc.arrow.read(None).check_schema(schema, pa_source.schema).valid
    sources = {"cents": lc.Utf8}
    assert lc.arrow.read(pa_source, text_sources=sources).validate(schema, coerce=True).valid
    report, typed = lc.arrow.read(pa_source, text_sources=sources, max_batches=1).normalize(
        schema, coerce=True, names="alias"
    )
    assert report.valid and typed.to_pylist() == [{"account.id": 7, "sequence": 10, "cents": 4}]
    assert lc.arrow.read(None).check_schema(schema, typed.schema).valid
    assert pa_source.column(2).to_pylist() == ["4"]
    assert typed.column(0).chunk(0).buffers()[1].address == pa_source.column(0).buffers()[1].address


def test_combined_inherited_scalar_rule_budget_allows_replacement():
    heavy = Annotated[str, *((lc.StartsWith("x" * 4096),) * 1100)]

    class Left(lca.Model):
        first: heavy

    class Right(lca.Model):
        second: heavy

    class TooLarge(Left, Right):
        pass

    class Replaced(TooLarge):
        first: str

    Left.compile()
    Right.compile()
    with pytest.raises(lc.SchemaError, match="schema size limit"):
        TooLarge.compile()
    assert lc.records.read_one({'first': '', 'second': 'x' * 4096}).validate(Replaced.compile()).valid


def test_inherited_dataset_rule_routes_and_release():
    pa = pytest.importorskip("pyarrow")
    from test_phase_04_ffi import TrackedStream, replace

    rules = (lc.SequenceStep("step", lc.FieldRef("sequence")),)
    schema = Payment.compile(dataset_rules=rules)
    parent = EventKey.compile(dataset_rules=rules)
    row = {"account.id": 7, "sequence": 1}
    assert lc.records.read_one(row).validate(EventKey.compile()).valid
    assert lc.records.read_one({**row, 'cents': 1}).validate(Payment.compile()).valid
    assert lc.records.read_one(row).validate(parent).unsupported.feature == "ordered_dataset"

    class Untouched:
        def __iter__(self):
            pytest.fail("iterated unsupported source")

        def __arrow_c_stream__(self):
            pytest.fail("exported source during preflight")

    budget = lc.arrow.read(None).estimate_workspace(schema, options=lc.ValidationOptions(max_errors=0)).required_bytes
    with pytest.raises(lc.MemoryBudgetError):
        lc.arrow.read(Untouched()).validate(
            schema, options=lc.ValidationOptions(max_errors=0, max_workspace_bytes=budget - 1)
        )
    text = lc.arrow.read(Untouched(), text_sources={"cents": lc.Utf8}, max_batches=1)
    for result in (
        lc.records.read_one({}).validate(schema),
        lc.records.read(Untouched()).validate(schema, coerce=True),
        lc.records.read(Untouched()).normalize(schema, coerce=True),
        lc.json.read(b"malformed").validate(schema, coerce=True),
        lc.json.read(b"malformed").normalize(schema, coerce=True),
        text.validate(schema, coerce=True),
        text.normalize(schema, coerce=True, max_output_bytes=0),
    ):
        if isinstance(result, tuple):
            report, output = result
            assert output is None
        else:
            report = result
        assert report.unsupported.feature == "ordered_dataset"

    batch = pa.record_batch([
        pa.array([7], pa.uint64()), pa.array([1], pa.uint64()), pa.array([1], pa.int64()),
    ], names=["account.id", "sequence", "cents"])
    batches = [batch, batch.slice(0, 0), batch]
    producer = TrackedStream(batches)
    assert (
        lc.arrow.read(producer)
        .validate(schema, options=lc.ValidationOptions(max_errors=0, max_workspace_bytes=budget))
        .error_count
        == 1
    )
    assert producer.released == {"schema": 1, "batch": 3, "stream": 1}
    malformed = TrackedStream(
        batches, patch_batch=lambda value: replace(value, "n_children", -1), bad_batch=3,
    )
    with pytest.raises(lc.UnsupportedInputError):
        lc.arrow.read(malformed).validate(schema, options=lc.ValidationOptions(max_errors=0))
    assert malformed.released == producer.released
