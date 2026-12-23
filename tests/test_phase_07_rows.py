from __future__ import annotations

import licanius as lc
import gc
import pickle
import subprocess
import sys
from types import ModuleType
from typing import Annotated, NotRequired, Required, TypedDict

import pytest

from licanius import (
    Alias,
    Ge,
    LimitExceededError,
    OneOf,
    MaxLength,
    MinLength,
    PositiveFloat,
    PositiveInt,
    ProducerError,
    MemoryBudgetError,
    SchemaError,
    UnsupportedInputError,
    UInt64,
    ValidationModel,
)


class Address(ValidationModel):
    street: str
    city: str
    postal_code: Annotated[str, Alias("postalCode")]


class Product(ValidationModel):
    name: Annotated[str, MinLength(1)]
    price: PositiveFloat
    quantity: PositiveInt


class Order(ValidationModel):
    id: UInt64
    shipping_address: Address
    billing_address: Address | None
    products: Annotated[list[Product], MinLength(1)]
    tags: list[str]
    quantities: list[list[Annotated[int, Ge(0)]]]


VALID = {
    "id": 9007199254740993,
    "shipping_address": {"street": "1 Main", "city": "Albany", "postalCode": "12207"},
    "billing_address": None,
    "products": [
        {"name": "bolt", "price": 1.5, "quantity": 1},
        {"name": "nut", "price": 2.5, "quantity": 2},
    ],
    "tags": [],
    "quantities": [[], [0, 2]],
}


def test_nested_text_bulk_unicode_boundaries_and_precedence():
    class Text(ValidationModel):
        text: str

    class Record(ValidationModel):
        value: Text

    schema = Record.compile()
    for text in (
        "a",
        "é" * 9,
        "😀" * 64,
        "x" * 65,
        "界" * 128,
    ):
        assert lc.records.read_one({'value': {'text': text}}).validate(schema).valid

    report = lc.records.read_one({'value': {'text': '\ud800'}}).validate(schema)
    assert [(issue.code, issue.path) for issue in report.errors] == [
        ("invalid_unicode", ("value", "text")),
    ]

    class LimitedText(ValidationModel):
        text: Annotated[str, MaxLength(1)]

    class LimitedRecord(ValidationModel):
        value: LimitedText

    limited = LimitedRecord.compile()
    report = lc.records.read_one({'value': {'text': '😀😀'}}).validate(limited)
    assert [(issue.code, issue.path) for issue in report.errors] == [
        ("max_length", ("value", "text")),
    ]
    report = lc.records.read_one({'value': {'text': '\ud800'}}).validate(limited)
    assert [(issue.code, issue.path) for issue in report.errors] == [
        ("invalid_unicode", ("value", "text")),
    ]


def test_nested_rows_keep_declared_order_and_typed_paths():
    schema = Order.compile()
    assert lc.records.read_one(VALID).validate(schema).valid

    second = {**VALID, "id": VALID["id"] + 1}
    second["products"] = [dict(item) for item in VALID["products"]]
    second["products"][1]["quantity"] = 0
    second["quantities"] = [[], [0, -1]]
    report = lc.records.read([VALID, second]).validate(schema, options=lc.ValidationOptions(max_errors=1))

    assert report.error_count == 2
    assert report.errors[0].row == 1
    assert report.errors[0].field_index == 3
    assert report.errors[0].path == ("products", 1, "quantity")
    assert report.errors[0].path_truncated is False
    assert report.errors[0].code == "lower_bound"
    assert pickle.loads(pickle.dumps(report.errors[0])) == report.errors[0]
    assert report.truncated
    assert lc.records.read([VALID, second]).validate(schema, options=lc.ValidationOptions(max_errors=0)).error_count == 2


def test_nested_paths_preserve_punctuation_and_bound_long_segments():
    class Child(ValidationModel):
        value: PositiveInt

    class Record(ValidationModel):
        child: Child

    report = lc.records.read_one({'child': {'value': 1, 'a.b': 2}}).validate(Record.compile())
    assert [(issue.code, issue.path) for issue in report.errors] == [
        ("extra_field", ("child",)),
    ]

    assert report.errors[0].source_name == "a.b"
    long_name = "x" * 300

    # Paths use Python names in 0.13, so the long segment is the field name.
    LongName = type("LongName", (ValidationModel,), {
        "__annotations__": {long_name: int, "items": list[int]},
    })

    issue = lc.records.read_one({}).validate(LongName.compile()).errors[0]
    assert issue.path_truncated
    assert issue.render_path().endswith("…")
    assert len(issue.path[0].encode("utf-8")) <= 256


@pytest.mark.parametrize("unexpected", ["\ud800", "\udfff"])
@pytest.mark.parametrize("nested", [False, True], ids=["root", "child"])
@pytest.mark.parametrize("coerce", [False, True], ids=["strict", "coerce"])
def test_nested_extra_key_with_surrogate_omits_lossy_path(unexpected, nested, coerce):
    replacement = "\ufffd"

    class Item(ValidationModel):
        items: Annotated[list[int], Alias(replacement)]

    class Record(ValidationModel):
        child: Item

    # The replacement character belongs to a declared field, so replacing the
    # surrogate in the path would point callers to the wrong input key.
    item = {replacement: [1], unexpected: 2}
    row = {"child": item} if nested else item
    schema = (Record if nested else Item).compile()

    def check(row, cap):
        if coerce:
            report, output = lc.records.read([row]).normalize(
                schema, coerce=True, names="alias", options=lc.ValidationOptions(max_errors=cap, summarize=True)
            )
            assert output is None
            return report
        return lc.records.read([row]).validate(schema, options=lc.ValidationOptions(max_errors=cap, summarize=True))

    parent = ("child",) if nested else ()
    for cap in (0, 1):
        report = check(row, cap)
        assert report.error_count == 1
        assert [(count.field_index, count.code, count.count) for count in report.failure_summary] == [
            (None, "extra_field", 1),
        ]
        assert len(report.errors) == cap
        if cap:
            issue, = report.errors
            assert issue.code == "extra_field"
            assert issue.path == parent
            assert issue.path_truncated
            assert issue.render_path() == ("child…" if nested else "…")
            assert pickle.loads(pickle.dumps(issue)) == issue

    valid_extra = replacement + "x"
    control = {replacement: [1], valid_extra: 2}
    issue, = check({"child": control} if nested else control, 1).errors
    assert issue.path == parent and issue.source_name == valid_extra
    assert not issue.path_truncated
    assert item == {replacement: [1], unexpected: 2}


@pytest.mark.parametrize("route", ["root", "nested-model", "nested-typeddict"])
def test_deep_annotations_raise_schema_error(route):
    annotation = int
    for _ in range(600):
        annotation = list[annotation]

    if route == "nested-model":
        annotation = type("Child", (ValidationModel,), {"__annotations__": {"value": annotation}})
    elif route == "nested-typeddict":
        annotation = TypedDict("ChildDict", {"value": annotation})
    model = type("TooDeep", (ValidationModel,), {"__annotations__": {"data": annotation}})

    with pytest.raises(SchemaError, match="recursion limit|depth limit") as caught:
        model.compile()
    assert len(str(caught.value).encode("utf-8")) <= 1024

    class Valid(ValidationModel):
        data: list[int]

    assert lc.records.read_one({'data': [1]}).validate(Valid.compile()).valid


def test_nested_depth_limit_and_workspace_are_checked_before_iteration():
    class Leaf(ValidationModel):
        value: int

    nested = Leaf
    for index in range(14):
        nested = type(
            f"Level{index}",
            (ValidationModel,),
            {"__annotations__": {"child": nested}},
        )
    Boundary = type(
        "Boundary", (ValidationModel,), {"__annotations__": {"child": nested}}
    )
    assert Boundary.compile()

    TooDeep = type(
        "TooDeep", (ValidationModel,), {"__annotations__": {"child": Boundary}}
    )
    with pytest.raises(SchemaError, match="depth limit"):
        TooDeep.compile()

    class Record(ValidationModel):
        values: list[int]

    schema = Record.compile()
    estimate = lc.records.read([]).estimate_workspace(schema, options=lc.ValidationOptions(max_errors=0))

    class Untouched:
        def __iter__(self):
            raise AssertionError("input was consumed before reservation")

    with pytest.raises(MemoryBudgetError):
        lc.records.read(Untouched()).validate(
            schema, options=lc.ValidationOptions(max_errors=0, max_workspace_bytes=estimate.required_bytes - 1)
        )
    assert (
        lc.records.read([{"values": [1, 2, 3]}])
        .validate(
            schema, options=lc.ValidationOptions(max_errors=0, max_workspace_bytes=estimate.required_bytes)
        )
        .workspace.managed_bytes
        == lc.records.read([{"values": list(range(1000))}])
        .validate(
            schema, options=lc.ValidationOptions(max_errors=0, max_workspace_bytes=estimate.required_bytes)
        )
        .workspace.managed_bytes
    )


def test_nested_null_missing_extra_and_summary_semantics():
    class Record(ValidationModel):
        child: Address | None

    row = {"child": {"city": "Albany", "postalCode": "12207", "unexpected": 1}, "root_extra": True}
    report = lc.records.read_one(row).validate(Record.compile())
    assert [(issue.code, issue.path) for issue in report.errors] == [
        ("missing_field", ("child", "street")),
        ("extra_field", ("child",)),
        ("extra_field", ()),
    ]

    assert [e.source_name for e in report.errors[1:]] == ["unexpected", "root_extra"]
    null_report = lc.records.read_one({'child': None}).validate(Record.compile())
    assert null_report.valid
    bad_null = lc.records.read_one({'child': None, 'extra': 1}).validate(Record.compile())
    assert [(issue.code, issue.path) for issue in bad_null.errors] == [("extra_field", ())]

    summary = lc.records.read([row]).validate(
        Record.compile(), options=lc.ValidationOptions(max_errors=0, summarize=True)
    )
    assert summary.error_count == 3
    assert summary.errors == ()
    assert [(item.field_index, item.code, item.count) for item in summary.failure_summary] == [
        (0, "missing_field", 1),
        (None, "extra_field", 2),
    ]


def test_nested_lists_enforce_exact_builtin_containers_and_lengths():
    class Record(ValidationModel):
        values: Annotated[list[list[int]], MinLength(1)]

    schema = Record.compile()
    assert lc.records.read_one({'values': [[1, 2]]}).validate(schema).valid
    assert lc.records.read_one({'values': []}).validate(schema).errors[0].code == "min_length"
    assert lc.records.read_one({'values': ((1, 2),)}).validate(schema).errors[0].code == "type_mismatch"
    assert lc.records.read_one({'values': [[1, None]]}).validate(schema).errors[0].path == ("values", 0, 1)


def test_column_aliases_apply_to_fields_but_not_unkeyed_list_items():
    class AliasedList(ValidationModel):
        values: Annotated[list[int], Alias("externalValues")]

    assert lc.records.read_one({'externalValues': [1]}).validate(AliasedList.compile()).valid

    class InvalidItemAlias(ValidationModel):
        values: list[Annotated[int, Alias("item")]]

    with pytest.raises(SchemaError, match="outer Annotated"):
        InvalidItemAlias.compile()


def test_active_input_cycles_fail_but_shared_acyclic_values_are_valid():
    class Leaf(ValidationModel):
        value: int

    class RecursiveShape(ValidationModel):
        children: list[Leaf]

    shared = {"value": 1}
    report = lc.records.read_one({'children': [shared, shared]}).validate(RecursiveShape.compile())
    assert report.valid

    cycle: list[object] = []
    cycle.append(cycle)

    class Cyclic(ValidationModel):
        values: list[list[int]]

    with pytest.raises(UnsupportedInputError, match="cyclic Python input"):
        lc.records.read_one({'values': cycle}).validate(Cyclic.compile())


class AddressDict(TypedDict):
    street: str
    city: str
    postalCode: str


class ProductDict(TypedDict):
    name: Annotated[str, MinLength(1)]
    price: PositiveFloat
    quantity: PositiveInt


class OrderDict(TypedDict):
    id: UInt64
    shipping_address: AddressDict
    billing_address: AddressDict | None
    products: Annotated[list[ProductDict], MinLength(1)]
    tags: list[str]
    quantities: list[list[Annotated[int, Ge(0)]]]


def test_required_typed_dict_declarations_match_reusable_models():
    class ModelWrapper(ValidationModel):
        order: Order

    class DictWrapper(ValidationModel):
        order: OrderDict

    model_schema = ModelWrapper.compile()
    dict_schema = DictWrapper.compile()
    model_input = {"order": VALID}
    bad = {"order": {**VALID, "products": [dict(item) for item in VALID["products"]]}}
    bad["order"]["products"][1]["quantity"] = 0

    model_report = lc.records.read([model_input, bad]).validate(model_schema)
    dict_report = lc.records.read([model_input, bad]).validate(dict_schema)
    assert [(x.row, x.code, x.path) for x in model_report.errors] == [
        (x.row, x.code, x.path) for x in dict_report.errors
    ]
    assert model_report.errors[0].path == ("order", "products", 1, "quantity")


class Partial(TypedDict, total=False):
    value: int


def test_optional_typed_dict_keys_are_rejected_before_input_consumption():
    class Record(ValidationModel):
        partial: Partial

    with pytest.raises(SchemaError, match="all be required"):
        Record.compile()

    class Unreadable:
        def __iter__(self):
            pytest.fail("invalid schema must fail before opening the source")

    with pytest.raises(SchemaError, match="all be required"):
        lc.records.read(Unreadable()).validate(Record)


def test_local_forward_annotations_and_functional_typed_dicts_compile():
    class Wrapper(ValidationModel):
        child: "Child"

    class Child(ValidationModel):
        value: PositiveInt

    assert lc.records.read_one({'child': {'value': 3}}).validate(Wrapper.compile()).valid
    report = lc.records.read_one({'child': {'value': 0}}).validate(Wrapper.compile())
    assert [(issue.code, issue.path) for issue in report.errors] == [
        ("lower_bound", ("child", "value")),
    ]

    Dynamic = TypedDict("Dynamic", {"values": list[Child]}, total=True)

    class DictWrapper(ValidationModel):
        item: Dynamic

    assert lc.records.read_one({'item': {'values': [{'value': 1}]}}).validate(DictWrapper.compile()).valid


def test_native_nested_descriptor_rejects_repeated_nullable_wrappers():
    from licanius_records._provider import check_schema_description
    fields = [("leaf", "Int64", False, None, None, ())]
    scalar = ("scalar", 0)
    for node in (
        ("nullable", True, ("struct", (("x", scalar),))),
        ("struct", (("x", ("nullable", True, ("nullable", False, scalar))),)),
        ("struct", (("x", ()),)),
    ):
        with pytest.raises(ValueError):
            check_schema_description(fields, nested_tree=node)

    code = """
from licanius_records._provider import check_schema_description

fields = [("leaf", "Int64", False, None, None, ())]
node = ("scalar", 0)
for _ in range(100_000):
    node = ("nullable", True, node)
try:
    check_schema_description(fields, nested_tree=("struct", (("x", node),)))
except ValueError:
    print("ValueError")
else:
    raise AssertionError("invalid descriptor was accepted")
"""
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30)
    assert (result.returncode, result.stdout.strip(), result.stderr) == (0, "ValueError", "")


@pytest.mark.parametrize("primitive,members,other,invalid", [
    (int, (1, 2), 3, True),
    (UInt64, (2**53 + 1, 2**64 - 1), 0, 2**64),
    (float, (1.5, 2.5), 3.0, float("inf")),
    (bool, (True,), False, 1),
    (str, ("é", "z"), "no", b"z"),
    (bytes, (b"\x00", b"x"), b"y", "x"),
])
def test_nested_one_of_scalar_parity(primitive, members, other, invalid):
    good = Annotated[primitive, OneOf(*members)]
    declaration = {"scalar": good, "items": list[good]}
    record = type("Record", (ValidationModel,), {"__annotations__": declaration})
    schema = record.compile()
    assert lc.records.read_one({'scalar': members[0], 'items': list(members)}).validate(schema).valid
    bad = lc.records.read_one({'scalar': other, 'items': [members[0], other]}).validate(schema)
    assert [(issue.code, issue.path) for issue in bad.errors] == [
        ("not_in_set", ("scalar",)), ("not_in_set", ("items", 1)),
    ]

    for bad_member in (OneOf(invalid), OneOf(members[0], members[0])):
        broken = Annotated[primitive, bad_member]
        for annotation in ({"scalar": broken, "items": list[good]}, {"items": list[broken]}):
            model = type("Invalid", (ValidationModel,), {"__annotations__": annotation})
            with pytest.raises(SchemaError):
                model.compile()


class RequiredParent(TypedDict, total=False):
    __annotations__ = {"y": Required[int]}


class RequiredChild(RequiredParent, total=False):
    # Python 3.11 can discard TypedDict ancestry. Use evaluated annotations
    # to exercise inherited requiredness and constraints on every version.
    __annotations__ = {"z": Annotated[Required[int | None], Ge(1)]}


class OptionalBase(TypedDict, total=False):
    __annotations__ = {"omitted": int}


class InheritedOptional(OptionalBase):
    __annotations__ = {"required": Required[int]}


class OptionalExplicit(TypedDict):
    omitted: NotRequired[int]


def test_required_typed_dict_wrappers():
    Functional = TypedDict("Functional", {"text": Required[str]}, total=False)

    class Record(ValidationModel):
        child: RequiredChild
        functional: Functional

    schema = Record.compile()
    assert lc.records.read_one({'child': {'y': 1, 'z': None}, 'functional': {'text': 'ok'}}).validate(schema).valid
    issue, = lc.records.read_one({'child': {'y': 1, 'z': 0}, 'functional': {'text': 'ok'}}).validate(schema).errors
    assert (issue.code, issue.path) == ("lower_bound", ("child", "z"))

    for declaration in (InheritedOptional, OptionalExplicit):
        model = type("Invalid", (ValidationModel,), {"__annotations__": {"value": declaration}})
        with pytest.raises(SchemaError, match="all be required"):
            model.compile()

    class Outside(ValidationModel):
        value: Required[int]

    with pytest.raises(SchemaError, match="only to TypedDict"):
        Outside.compile()


LocalMeasure = float


def test_local_typed_dict_does_not_substitute_a_shadowed_module_type():
    def make_declarations():
        LocalMeasure = int

        class Deferred(TypedDict):
            values: list[LocalMeasure]

        evaluated = TypedDict("Evaluated", {"values": list[LocalMeasure]})
        return Deferred, evaluated

    deferred, evaluated = make_declarations()

    class DeferredRecord(ValidationModel):
        entry: deferred

    class EvaluatedRecord(ValidationModel):
        entry: evaluated

    with pytest.raises(SchemaError, match=r"cannot resolve deferred TypedDict field 'values'"):
        DeferredRecord.compile()
    schema = EvaluatedRecord.compile()
    assert lc.records.read_one({'entry': {'values': [1]}}).validate(schema).valid
    assert not lc.records.read_one({'entry': {'values': [1.0]}}).validate(schema).valid


def _functional_declaration(nested):
    LocalMeasure = int
    deferred = list["LocalMeasure"] if nested else "LocalMeasure"
    evaluated = list[LocalMeasure] if nested else LocalMeasure
    return TypedDict("Deferred", {"value": deferred}), TypedDict("Evaluated", {"value": evaluated})


class InheritedFunctional(_functional_declaration(False)[0]):
    other: int


@pytest.mark.parametrize("nested", [False, True])
def test_functional_typed_dict_requires_evaluated_field_types(nested):
    deferred, evaluated = _functional_declaration(nested)

    class DeferredRecord(ValidationModel):
        entry: deferred

    class EvaluatedRecord(ValidationModel):
        entry: evaluated

    with pytest.raises(SchemaError, match=r"cannot resolve deferred TypedDict field 'value'"):
        DeferredRecord.compile()
    schema = EvaluatedRecord.compile()
    assert lc.records.read_one({'entry': {'value': [1] if nested else 1}}).validate(schema).valid
    assert not lc.records.read_one({'entry': {'value': [1.0] if nested else 1.0}}).validate(schema).valid


class ModuleEntry(TypedDict):
    value: LocalMeasure


class ModuleChild(ModuleEntry):
    other: int


def test_module_typed_dict_still_resolves_deferred_field_types():
    class Record(ValidationModel):
        entry: ModuleEntry

    assert lc.records.read_one({'entry': {'value': 1.0}}).validate(Record.compile()).valid
    if sys.version_info >= (3, 12):
        class ChildRecord(ValidationModel):
            entry: ModuleChild

        assert lc.records.read_one({'entry': {'value': 1.0, 'other': 1}}).validate(ChildRecord.compile()).valid


def _local_typed_dict_base():
    LocalMeasure = int

    class Base(TypedDict):
        value: LocalMeasure

    return Base


class InheritedLocalTypedDict(_local_typed_dict_base()):
    other: int


@pytest.mark.parametrize("entry_type", [InheritedFunctional, InheritedLocalTypedDict])
def test_inherited_typed_dict_cannot_resolve_shadowed_factory_type(entry_type):
    class Record(ValidationModel):
        entry: entry_type

    with pytest.raises(SchemaError, match="cannot resolve deferred TypedDict field 'value'"):
        Record.compile()


def test_local_schema_metadata_does_not_collide_with_field_names():
    def make_schema():
        class Record(ValidationModel):
            _licanius_declaration_scope: int

        return Record.compile()

    schema = make_schema()
    name = "_licanius_declaration_scope"
    assert schema.fields == (name,)
    assert lc.records.read_one({name: 1}).validate(schema).valid


class ShadowedChild(ValidationModel):
    x: str


UnresolvedModel = type("UnresolvedModel", (ValidationModel,), {
    "__module__": __name__,
    "__annotations__": {"child": "CallerOnlyChild"},
})


@pytest.mark.parametrize("replacement_first", [False, True])
@pytest.mark.parametrize("check_arrow", [False, True], ids=["rows", "arrow"])
def test_rebound_module_class_cannot_supply_enclosing_annotation_scope(monkeypatch, replacement_first, check_arrow):
    pa = pytest.importorskip("pyarrow") if check_arrow else None

    module = ModuleType("_licanius_rebound_schema")
    monkeypatch.setitem(sys.modules, module.__name__, module)
    exec(
        """from __future__ import annotations
from licanius import ValidationModel

Amount = str

class Group:
    Amount = int

    class Entry(ValidationModel):
        amount: Amount

    class Evaluated(ValidationModel):
        __annotations__ = {"amount": int}

original = Group

class Group:
    Amount = str

    class Entry(ValidationModel):
        amount: Amount

class Wrapper(ValidationModel):
    entries: list[original.Entry]
""",
        vars(module),
    )

    def check_replacement():
        schema = module.Group.Entry.compile()
        assert lc.records.read_one({'amount': '3'}).validate(schema).valid
        if pa is not None:
            assert lc.arrow.read(None).check_schema(schema, pa.schema([('amount', pa.string())])).valid

    previous = module.original.Entry
    if replacement_first:
        check_replacement()
    with pytest.raises(SchemaError, match="unique live declaration scope"):
        previous.compile()
    with pytest.raises(SchemaError, match="unique live declaration scope"):
        module.Wrapper.compile()
    if not replacement_first:
        check_replacement()

    # Evaluated annotations do not need the original enclosing class bindings.
    assert lc.records.read_one({'amount': 3}).validate(module.original.Evaluated.compile()).valid

    replacement = module.Group
    module.Group = module.original
    schema = previous.compile()
    assert lc.records.read_one({'amount': 3}).validate(schema).valid
    assert not lc.records.read_one({'amount': '3'}).validate(schema).valid
    if pa is not None:
        assert lc.arrow.read(None).check_schema(schema, pa.schema([('amount', pa.int64())])).valid
        assert not lc.arrow.read(None).check_schema(schema, pa.schema([('amount', pa.string())])).valid

    module.Group = replacement
    assert previous.compile() is schema
    previous.clear_schema_cache()
    with pytest.raises(SchemaError, match="unique live declaration scope"):
        previous.compile()
    del module.Group
    with pytest.raises(SchemaError, match="unique live declaration scope"):
        previous.compile()


def test_reexported_model_cannot_resolve_against_replacement_owner(monkeypatch):
    module = ModuleType("_licanius_reexported_schema")
    monkeypatch.setitem(sys.modules, module.__name__, module)
    exec(
        """from __future__ import annotations
import weakref
from licanius import ValidationModel

class Group:
    Amount = int

    class Entry(ValidationModel):
        amount: Amount

original = Group
original_ref = weakref.ref(Group)
entry = Group.Entry

# A replacement can even copy the original class dictionary.
namespace = {key: value for key, value in vars(Group).items()
             if key not in ("__dict__", "__weakref__")}
namespace["Amount"] = str
Group = type("Group", (), namespace)
""",
        vars(module),
    )

    assert module.Group.Entry is module.entry
    with pytest.raises(SchemaError, match="unique live declaration scope"):
        module.entry.compile()

    del module.original
    gc.collect()
    assert module.original_ref() is None
    with pytest.raises(SchemaError, match="unique live declaration scope"):
        module.entry.compile()


def test_class_copy_keeps_late_shadowed_names_after_owner_collection(monkeypatch):
    module = ModuleType("_licanius_late_copy_scope")
    monkeypatch.setitem(sys.modules, module.__name__, module)
    exec(
        """from __future__ import annotations
import weakref
from licanius import ValidationModel

Amount = str

class Group:
    class Entry(ValidationModel):
        amount: Amount

    class Independent(ValidationModel):
        amount: int

original = Group
original_ref = weakref.ref(Group)
Group.Amount = int
namespace = {name: value for name, value in vars(Group).items()
             if name not in ("__dict__", "__weakref__", "Amount")}
Group = type("Group", (), namespace)
""",
        vars(module),
    )

    def check():
        with pytest.raises(SchemaError, match="Amount.*unique live declaration scope"):
            module.Group.Entry.compile()
        schema = module.Group.Independent.compile()
        assert lc.records.read_one({'amount': 1}).validate(schema).valid
        module.Group.Independent.clear_schema_cache()

    check()
    del module.original
    gc.collect()
    assert module.original_ref() is None
    check()

    # The same marker copied after the original died cannot verify a new copy.
    module.Group = type("Group", (), module.namespace)
    with pytest.raises(SchemaError, match="unique live declaration scope"):
        module.Group.Independent.compile()


def test_slotted_dataclass_can_enclose_model_with_independent_annotations(monkeypatch):
    module = ModuleType("_licanius_slotted_class_schema")
    monkeypatch.setitem(sys.modules, module.__name__, module)
    exec(
        """from __future__ import annotations
from dataclasses import dataclass
from licanius import ValidationModel

Amount = str

@dataclass(slots=True)
class Group:
    flag: bool
    Amount = int

    class Independent(ValidationModel):
        amount: int

    class Dependent(ValidationModel):
        amount: Amount
""",
        vars(module),
    )

    schema = module.Group.Independent.compile()
    assert lc.records.read_one({'amount': 1}).validate(schema).valid
    assert not lc.records.read_one({'amount': '1'}).validate(schema).valid
    with pytest.raises(SchemaError, match="Amount.*unique live declaration scope"):
        module.Group.Dependent.compile()


def test_nested_typeddict_requires_evaluated_annotations(monkeypatch):
    module = ModuleType("_licanius_nested_typeddict_scope")
    monkeypatch.setitem(sys.modules, module.__name__, module)
    exec(
        """from __future__ import annotations
from typing import TypedDict
from licanius import ValidationModel

Amount = str

class Group:
    Amount = int

    class Deferred(TypedDict):
        amount: Amount

    class Evaluated(TypedDict):
        __annotations__ = {"amount": int}

original = Group

class Group:
    Amount = str
    Deferred = original.Deferred
    Evaluated = original.Evaluated

class DeferredDerived(Group.Deferred):
    label: str

class EvaluatedDerived(Group.Evaluated):
    __annotations__ = {"label": str}

class OverrideDerived(Group.Deferred):
    __annotations__ = {"amount": int, "label": "str"}

class DeferredRecord(ValidationModel):
    entry: Group.Deferred

class InheritedRecord(ValidationModel):
    entry: DeferredDerived

class EvaluatedRecord(ValidationModel):
    entry: EvaluatedDerived

class OverrideRecord(ValidationModel):
    entry: OverrideDerived
""",
        vars(module),
    )

    with pytest.raises(SchemaError, match="unique live declaration scope"):
        module.DeferredRecord.compile()
    # CPython 3.11 may reject deferred inheritance before reaching the base.
    with pytest.raises(SchemaError, match="nested TypedDict|without its declaration bases"):
        module.InheritedRecord.compile()
    schema = module.EvaluatedRecord.compile()
    assert lc.records.read_one({'entry': {'amount': 1, 'label': 'ok'}}).validate(schema).valid
    assert not lc.records.read_one({'entry': {'amount': '1', 'label': 'ok'}}).validate(schema).valid
    if hasattr(module.OverrideDerived, "__orig_bases__"):
        override = module.OverrideRecord.compile()
        assert lc.records.read_one({'entry': {'amount': 1, 'label': 'ok'}}).validate(override).valid
        assert not lc.records.read_one({'entry': {'amount': '1', 'label': 'ok'}}).validate(override).valid


@pytest.mark.parametrize("annotation", ["list['Amount']", "Annotated[list['Amount'], MinLength(1)]"])
def test_inherited_rebuilt_typeddict_annotation_preserves_scope(monkeypatch, annotation):
    module = ModuleType("_licanius_rebuilt_typeddict_annotation")
    monkeypatch.setitem(sys.modules, module.__name__, module)
    source = f"""from typing import Annotated, TypedDict
from licanius import MinLength, ValidationModel

Amount = str

class Group:
    Amount = int

    class Base(TypedDict):
        amount: {annotation}

class Safe(TypedDict):
    amount: list[int]

class Inherited(Group.Base):
    pass

class DeferredWins(Safe, Group.Base):
    pass

class SafeWins(Group.Base, Safe):
    pass

class ExplicitOverride(Group.Base):
    amount: {annotation}

class InheritedRecord(ValidationModel):
    entry: Inherited

class DeferredRecord(ValidationModel):
    entry: DeferredWins

class SafeRecord(ValidationModel):
    entry: SafeWins

class OverrideRecord(ValidationModel):
    entry: ExplicitOverride
"""
    # Exercise Python 3.14's lazy annotations without the test module's future import.
    exec(compile(source, "<rebuilt TypedDict>", "exec", dont_inherit=True), vars(module))
    for model in (module.InheritedRecord, module.DeferredRecord):
        with pytest.raises(SchemaError, match="nested TypedDict|without its declaration bases"):
            model.compile()
    schema = module.SafeRecord.compile()
    assert lc.records.read_one({'entry': {'amount': [1]}}).validate(schema).valid
    assert not lc.records.read_one({'entry': {'amount': ['1']}}).validate(schema).valid
    if hasattr(module.ExplicitOverride, "__orig_bases__"):
        override = module.OverrideRecord.compile()
        assert lc.records.read_one({'entry': {'amount': ['1']}}).validate(override).valid
        assert not lc.records.read_one({'entry': {'amount': [1]}}).validate(override).valid


@pytest.mark.parametrize("annotation", ["'Amount'", "int"])
def test_parameterized_typeddict_base_is_rejected(monkeypatch, annotation):
    module = ModuleType("_licanius_parameterized_typeddict")
    monkeypatch.setitem(sys.modules, module.__name__, module)
    exec(
        f"""from typing import Generic, TypedDict, TypeVar
from licanius import ValidationModel

T = TypeVar("T")
Amount = str

class Group:
    Amount = int

    class GenericBase(TypedDict, Generic[T]):
        __annotations__ = {{"amount": {annotation}}}

class Derived(Group.GenericBase[int]):
    __annotations__ = {{"label": str}}

class Indirect(Derived):
    pass

class Record(ValidationModel):
    entry: Derived

class IndirectRecord(ValidationModel):
    entry: Indirect
""",
        vars(module),
    )

    for model in (module.Record, module.IndirectRecord):
        with pytest.raises(SchemaError, match="generic nested TypedDict"):
            model.compile()


def test_nested_model_compiles_before_module_binds_enclosing_class(monkeypatch):
    module = ModuleType("_licanius_live_class_schema")
    monkeypatch.setitem(sys.modules, module.__name__, module)
    exec(
        """from __future__ import annotations
from licanius import ValidationModel

class Group:
    Amount = int

    class Subgroup:
        class Entry(ValidationModel):
            amount: Amount
            count: int

        live_schema = Entry.compile()

    parent_schema = Subgroup.Entry.compile()
""",
        vars(module),
    )

    def check(schema):
        assert lc.records.read_one({'amount': 1, 'count': 2}).validate(schema).valid
        assert not lc.records.read_one({'amount': '1', 'count': 2}).validate(schema).valid

    check(module.Group.Subgroup.live_schema)
    check(module.Group.parent_schema)
    entry = module.Group.Subgroup.Entry
    entry.clear_schema_cache()
    check(entry.compile())


def test_enclosing_subclass_hook_can_compile_nested_model(monkeypatch):
    module = ModuleType("_licanius_class_hook_schema")
    monkeypatch.setitem(sys.modules, module.__name__, module)
    exec(
        """from __future__ import annotations
from licanius import ValidationModel

class Hook:
    def __init_subclass__(cls):
        cls.schema = cls.Entry.compile()

class Group(Hook):
    class Entry(ValidationModel):
        amount: int
""",
        vars(module),
    )
    assert lc.records.read_one({'amount': 1}).validate(module.Group.schema).valid
    assert module.Group.schema is module.Group.Entry.compile()


def test_factory_reexport_cannot_change_nested_model_field_type():
    def factory():
        class Group:
            Amount = int

            class Entry(ValidationModel):
                amount: Amount

        original = Group
        schema = original.Entry.compile()
        assert lc.records.read_one({'amount': 1}).validate(schema).valid
        original.Entry.clear_schema_cache()

        class Group:
            Amount = str
            Entry = original.Entry

        assert Group.Entry is original.Entry
        with pytest.raises(SchemaError, match="unique live declaration scope"):
            original.Entry.compile()

    factory()


def test_local_forward_reference_shadows_module_declaration():
    class Wrapper(ValidationModel):
        child: "ShadowedChild"

    class ShadowedChild(ValidationModel):
        y: int

    assert ShadowedChild.compile()
    schema = Wrapper.compile()
    assert schema is Wrapper.compile()
    assert lc.records.read_one({'child': {'y': 1}}).validate(schema).valid


def test_recursive_factory_resolves_forward_reference_in_declaration_frame():
    def factory(prior=None):
        class Wrapper(ValidationModel):
            child: ShadowedChild

        class ShadowedChild(ValidationModel):
            y: int

        if prior is None:
            return factory(Wrapper)
        return prior.compile()

    schema = factory()
    assert lc.records.read_one({'child': {'y': 1}}).validate(schema).valid
    assert not lc.records.read_one({'child': {'x': 'unrelated'}}).validate(schema).valid


def test_forward_reference_rejects_other_invocation_after_declaration_scope_exits():
    def factory(Wrapper=None):
        class ShadowedChild(ValidationModel):
            y: int

        if Wrapper is None:
            class Wrapper(ValidationModel):
                children: list[ShadowedChild]

            return Wrapper
        return Wrapper.compile()

    wrapper = factory()
    with pytest.raises(SchemaError, match="unique live declaration scope"):
        factory(wrapper)
    with pytest.raises(SchemaError, match="unique live declaration scope"):
        wrapper.compile()


def test_local_flat_model_compiles_after_factory_returns():
    def factory():
        class Record(ValidationModel):
            value: Annotated[int, Ge(1)]

        return Record

    schema = factory().compile()
    assert lc.records.read_one({'value': 1}).validate(schema).valid
    assert not lc.records.read_one({'value': 0}).validate(schema).valid


def test_outer_factory_reentry_does_not_fall_back_to_module_declaration():
    def outer(reenter=True):
        class ShadowedChild(ValidationModel):
            y: int

        def inner():
            class Wrapper(ValidationModel):
                child: ShadowedChild

            return Wrapper.compile()

        return outer(False) if reenter else inner()

    with pytest.raises(SchemaError, match="ShadowedChild.*unique live declaration scope"):
        outer()


def test_local_forward_reference_resolves_explicit_closure_binding():
    def outer():
        class ShadowedChild(ValidationModel):
            y: int

        def inner():
            child_type = ShadowedChild

            class Wrapper(ValidationModel):
                child: child_type

            return Wrapper.compile()

        return inner()

    assert lc.records.read_one({'child': {'y': 1}}).validate(outer()).valid


def test_expired_local_binding_does_not_keep_factory_objects_alive():
    import weakref

    class Data:
        pass

    def factory():
        local_data = Data()

        class Record(ValidationModel):
            value: int

        return Record, weakref.ref(local_data)

    record, reference = factory()
    assert reference() is None
    assert lc.records.read_one({'value': 1}).validate(record.compile()).valid


def test_unrelated_caller_cannot_resolve_annotation():
    class CallerOnlyChild(ValidationModel):
        value: int

    assert CallerOnlyChild.compile()
    with pytest.raises(SchemaError, match="CallerOnlyChild"):
        UnresolvedModel.compile()


def test_reused_submodel_graph_is_not_expanded():
    class Leaf(ValidationModel):
        value: PositiveInt

    model = Leaf
    data = {"value": 0}
    for level in range(12):
        model = type(f"Model{level}", (ValidationModel,), {
            "__annotations__": {"left": model, "right": model},
        })
        data = {"left": data, "right": data}
    report = lc.records.read_one(data).validate(model.compile(), options=lc.ValidationOptions(max_errors=1))
    assert report.error_count == 2**12
    assert report.errors[0].path == ("left",) * 12 + ("value",)


def test_nested_schema_node_boundary():
    class Child(ValidationModel):
        value: int

    def make_model(extra_edge=False):
        # Four entries for the root and child's definition, field, and scalar.
        # Two shared child edges plus two entries for each local scalar.
        annotations = {"left": Child, "right": Child}
        annotations.update({f"x{i}": int for i in range(2045)})
        if extra_edge:
            annotations["third"] = Child
        return type("Boundary", (ValidationModel,), {"__annotations__": annotations})

    assert make_model().compile()
    with pytest.raises(SchemaError, match="4096-node limit"):
        make_model(extra_edge=True).compile()


def test_oversized_extra_key_has_bounded_scratch():
    class Record(ValidationModel):
        items: list[int]

    schema = Record.compile()
    for cap in (0, 1):
        control = lc.records.read_one({"items": [], "short": 1}).validate(
            schema, options=lc.ValidationOptions(max_errors=cap)
        )
        report = lc.records.read_one({"items": [], "🌍" * 1000000: 1}).validate(
            schema, options=lc.ValidationOptions(max_errors=cap)
        )
        assert report.workspace.managed_bytes == control.workspace.managed_bytes
        assert report.error_count == 1
        assert len(report.errors) == cap
        if cap:
            issue, = report.errors
            assert issue.code == "extra_field" and not issue.path_truncated
            assert issue.render_path() == ""
            assert issue.source_name is not None and issue.source_name.endswith("…")
            assert len(issue.source_name.encode()) <= 256


def test_nested_summary_groups_unexpected_keys():
    class Child(ValidationModel):
        number: PositiveInt

    class Root(ValidationModel):
        child: Child

    schema = Root.compile()
    row = {"child": {"number": 0, "extra": True, 1: True}, "extra": True}
    findings = (
        ("lower_bound", ("child", "number")),
        ("extra_field", ("child",)),
        ("invalid_key", ("child",)),
        ("extra_field", ()),
    )
    for cap in (0, 1, 2, 3, 10):
        estimate = lc.records.read([]).estimate_workspace(
            schema, options=lc.ValidationOptions(max_errors=cap, summarize=True)
        )
        report = lc.records.read([row]).validate(
            schema,
            options=lc.ValidationOptions(
                max_errors=cap, summarize=True, max_workspace_bytes=estimate.required_bytes
            ),
        )
        assert report.workspace.managed_bytes == estimate.required_bytes
        assert report.error_count == len(findings)
        assert tuple((issue.code, issue.path) for issue in report.errors) == findings[:cap]
        assert [(entry.field_index, entry.code, entry.count) for entry in report.failure_summary] == [
            (0, "lower_bound", 1), (None, "extra_field", 2), (None, "invalid_key", 1),
        ]


def test_nested_path_rendering_and_truncation():
    class Child(ValidationModel):
        quantity: int

    class Root(ValidationModel):
        products: list[Child]

    schema = Root.compile()
    report = lc.records.read_one(
        {"products": [{"quantity": 1}, {"quantity": None}], "a.b": 0, 'a"b\\c\n\t\x00': 0, "🦉": 0, "ends…": 0}
    ).validate(schema)
    assert [item.render_path() for item in report.errors] == ["products[1].quantity", "", "", "", ""]
    assert [item.source_name for item in report.errors[1:]] == ["a.b", 'a"b\\c\n\t\x00', "🦉", "ends…"]
    assert not any(item.path_truncated for item in report.errors)

    names = ["a" * 224, "🦉" * 10]
    child_model = type("Child", (ValidationModel,), {
        "__annotations__": {names[1]: int},
    })
    model = type("Root", (ValidationModel,), {
        "__annotations__": {names[0]: child_model},
    })
    issue, = lc.records.read_one({names[0]: {}}).validate(model.compile()).errors
    assert issue.path[0] == names[0]
    assert issue.path_truncated
    assert issue.render_path() == names[0] + '["' + "🦉" * 6 + '"]…'
    assert len(issue.render_path().encode()) == 255


def test_nested_producer_limit_and_late_cleanup():
    class Record(ValidationModel):
        items: list[int]

    schema = Record.compile()
    rows = [{"items": ["1"]}, {"items": [2]}]
    assert lc.records.read(iter(rows), max_rows=2).validate(schema, coerce=True).rows_examined == 2
    seen = []

    def over():
        for row in [*rows, None]:
            seen.append(row)
            yield row

    with pytest.raises(LimitExceededError) as error:
        lc.records.read(over(), max_rows=2).validate(schema, coerce=True)
    assert (error.value.limit_name, error.value.limit) == ("max_rows", 2)
    assert seen == [*rows, None]

    def probe_failure():
        yield from rows
        raise LookupError("failed during exhaustion probe")

    with pytest.raises(ProducerError) as error:
        lc.records.read(probe_failure(), max_rows=2).validate(schema, coerce=True)
    assert isinstance(error.value.__cause__, LookupError)
    assert str(error.value.__cause__) == "failed during exhaustion probe"
    rows.append({"items": ["no"]})
    report, output = lc.records.read(rows).normalize(schema, coerce=True, names='alias')
    assert report.error_count == 1 and output is None
    assert rows == [{"items": ["1"]}, {"items": [2]}, {"items": ["no"]}]


@pytest.mark.parametrize("max_rows", (None, 2))
@pytest.mark.parametrize("coerce", (False, True))
def test_nested_iterator_releases_field_references_before_each_pull(max_rows, coerce):
    class Record(ValidationModel):
        items: list[int]

    def rows():
        for item in range(2):
            values = [str(item) if coerce else item]
            references = sys.getrefcount(values)
            yield {"items": values}
            assert sys.getrefcount(values) == references

    report = lc.records.read(rows(), max_rows=max_rows).validate(Record.compile(), coerce=coerce)
    assert report.valid and report.rows_examined == 2
