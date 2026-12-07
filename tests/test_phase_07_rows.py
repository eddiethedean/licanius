from __future__ import annotations

import ctypes as c
from typing import Annotated, TypedDict

import pytest
import pyarrow as pa

from test_phase_04_ffi import TrackedArray, TrackedStream, child, patch_values, replace

from licanius import (
    Column,
    Ge,
    JsonDocumentError,
    MinLength,
    PositiveFloat,
    PositiveInt,
    MemoryBudgetError,
    SchemaError,
    SchemaMismatchError,
    UnsupportedInputError,
    UInt64,
    ValidationModel,
)


class Address(ValidationModel):
    street: str
    city: str
    postal_code: Annotated[str, Column("postalCode")]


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


def test_nested_rows_keep_declared_order_and_typed_paths():
    import pickle

    schema = Order.compile()
    assert schema.validate_row(VALID).valid

    second = {**VALID, "id": VALID["id"] + 1}
    second["products"] = [dict(item) for item in VALID["products"]]
    second["products"][1]["quantity"] = 0
    second["quantities"] = [[], [0, -1]]
    report = schema.validate_rows([VALID, second], max_errors=1)

    assert report.error_count == 2
    assert report.errors[0].row == 1
    assert report.errors[0].field_index == 3
    assert report.errors[0].path == ("products", 1, "quantity")
    assert report.errors[0].path_truncated is False
    assert report.errors[0].code == "lower_bound"
    assert pickle.loads(pickle.dumps(report.errors[0])) == report.errors[0]
    assert report.truncated
    assert schema.validate_rows([VALID, second], max_errors=0).error_count == 2


def test_nested_paths_preserve_punctuation_and_bound_long_segments():
    class Child(ValidationModel):
        value: PositiveInt

    class Record(ValidationModel):
        child: Child

    report = Record.compile().validate_row({"child": {"value": 1, "a.b": 2}})
    assert [(issue.code, issue.path) for issue in report.errors] == [
        ("extra_field", ("child", "a.b")),
    ]

    long_name = "x" * 300

    class LongName(ValidationModel):
        value: Annotated[int, Column(long_name)]
        items: list[int]

    issue = LongName.compile().validate_row({}).errors[0]
    assert issue.path_truncated
    assert issue.path[0].endswith("…")
    assert len(issue.path[0].encode("utf-8")) <= 256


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
    estimate = schema.estimate_workspace(max_errors=0, mode="rows")

    class Untouched:
        def __iter__(self):
            raise AssertionError("input was consumed before reservation")

    with pytest.raises(MemoryBudgetError):
        schema.validate_rows(
            Untouched(), max_errors=0, memory_budget=estimate.required_bytes - 1
        )
    assert schema.validate_rows(
        [{"values": [1, 2, 3]}], max_errors=0, memory_budget=estimate.required_bytes
    ).managed_bytes == schema.validate_rows(
        [{"values": list(range(1000))}], max_errors=0, memory_budget=estimate.required_bytes
    ).managed_bytes


def test_nested_copy_on_write_reuses_unchanged_subtrees_and_is_atomic():
    schema = Order.compile()
    source_row = {**VALID, "products": [dict(item) for item in VALID["products"]]}
    source_row["products"][1]["quantity"] = "2"
    source = [source_row]

    strict = schema.validate_rows(source)
    assert strict.errors[0].path == ("products", 1, "quantity")
    assert strict.errors[0].code == "type_mismatch"

    report, output = schema.coerce_rows(source)
    assert report.valid
    assert output is not source
    assert output[0] is not source_row
    assert output[0]["products"] is not source_row["products"]
    assert output[0]["products"][0] is source_row["products"][0]
    assert output[0]["products"][1] is not source_row["products"][1]
    assert output[0]["shipping_address"] is source_row["shipping_address"]
    assert output[0]["products"][1]["quantity"] == 2
    assert source_row["products"][1]["quantity"] == "2"

    unchanged = [dict(VALID)]
    unchanged_report, unchanged_output = schema.coerce_rows(unchanged)
    assert unchanged_report.valid
    assert unchanged_output is unchanged

    invalid = [source_row, {**VALID, "products": []}]
    invalid_report, invalid_output = schema.coerce_rows(invalid)
    assert not invalid_report.valid
    assert invalid_output is None


def test_nested_null_missing_extra_and_summary_semantics():
    class Record(ValidationModel):
        child: Address | None

    row = {"child": {"city": "Albany", "postalCode": "12207", "unexpected": 1}, "root_extra": True}
    report = Record.compile().validate_row(row)
    assert [(issue.code, issue.path) for issue in report.errors] == [
        ("missing_field", ("child", "street")),
        ("extra_field", ("child", "unexpected")),
        ("extra_field", ("root_extra",)),
    ]

    null_report = Record.compile().validate_row({"child": None})
    assert null_report.valid
    bad_null = Record.compile().validate_row({"child": None, "extra": 1})
    assert [(issue.code, issue.path) for issue in bad_null.errors] == [("extra_field", ("extra",))]

    summary = Record.compile().validate_rows([row], max_errors=0, summarize=True)
    assert summary.error_count == 3
    assert summary.errors == ()
    assert [(item.field_index, item.code, item.count) for item in summary.failure_summary] == [
        (0, "missing_field", 1),
        (0, "extra_field", 1),
        (None, "extra_field", 1),
    ]


def test_nested_lists_enforce_exact_builtin_containers_and_lengths():
    class Record(ValidationModel):
        values: Annotated[list[list[int]], MinLength(1)]

    schema = Record.compile()
    assert schema.validate_row({"values": [[1, 2]]}).valid
    assert schema.validate_row({"values": []}).errors[0].code == "min_length"
    assert schema.validate_row({"values": ((1, 2),)}).errors[0].code == "type_mismatch"
    assert schema.validate_row({"values": [[1, None]]}).errors[0].path == ("values", 0, 1)


def test_column_aliases_apply_to_fields_but_not_unkeyed_list_items():
    class AliasedList(ValidationModel):
        values: Annotated[list[int], Column("externalValues")]

    assert AliasedList.compile().validate_row({"externalValues": [1]}).valid

    class InvalidItemAlias(ValidationModel):
        values: list[Annotated[int, Column("item")]]

    with pytest.raises(SchemaError, match="declared struct fields"):
        InvalidItemAlias.compile()


def test_active_input_cycles_fail_but_shared_acyclic_values_are_valid():
    class Leaf(ValidationModel):
        value: int

    class RecursiveShape(ValidationModel):
        children: list[Leaf]

    shared = {"value": 1}
    report = RecursiveShape.compile().validate_row({"children": [shared, shared]})
    assert report.valid

    cycle: list[object] = []
    cycle.append(cycle)

    class Cyclic(ValidationModel):
        values: list[list[int]]

    with pytest.raises(UnsupportedInputError, match="cyclic Python input"):
        Cyclic.compile().validate_row({"values": cycle})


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

    model_report = model_schema.validate_rows([model_input, bad])
    dict_report = dict_schema.validate_rows([model_input, bad])
    assert [(x.row, x.code, x.path) for x in model_report.errors] == [
        (x.row, x.code, x.path) for x in dict_report.errors
    ]
    assert model_report.errors[0].path == ("order", "products", 1, "quantity")


def test_nested_json_matches_python_paths_and_normalizes_exact_values():
    schema = Order.compile()
    payload = (
        b'[{"id":9007199254740993,"shipping_address":{"street":"1 Main",'
        b'"city":"Albany","postalCode":"12207"},"billing_address":null,'
        b'"products":[{"name":"bolt","price":1.5,"quantity":1},'
        b'{"name":"nut","price":2.5,"quantity":2}],"tags":[],'
        b'"quantities":[[],[0,2]]}]'
    )
    report = schema.validate_json(payload)
    assert report.valid
    assert report.rows_examined == 1

    bad = payload.replace(b'"quantity":2', b'"quantity":0')
    report = schema.validate_json(bad, max_errors=0)
    assert report.error_count == 1
    assert report.errors == ()
    report = schema.validate_json(bad, max_errors=1)
    assert [(item.code, item.path) for item in report.errors] == [
        ("lower_bound", ("products", 1, "quantity")),
    ]
    report, normalized = schema.coerce_json(bad)
    assert not report.valid
    assert normalized is None

    report, normalized = schema.coerce_json(payload)
    assert report.valid
    assert normalized[0]["id"] == 9007199254740993
    assert normalized[0]["shipping_address"]["postalCode"] == "12207"
    assert normalized[0]["quantities"] == [[], [0, 2]]

    coercible = payload.replace(b'"quantity":2', b'"quantity":"2"')
    strict = schema.validate_json(coercible)
    assert [(issue.code, issue.path) for issue in strict.errors] == [
        ("type_mismatch", ("products", 1, "quantity")),
    ]
    converted, normalized = schema.coerce_json(coercible)
    assert converted.valid
    assert normalized[0]["products"][1]["quantity"] == 2


def test_nested_json_diagnostic_order_aliases_and_document_key_failures():
    schema = Order.compile()
    payload = (
        b'[{"id":1,"shipping_address":{"street":"1 Main","city":"Albany",'
        b'"postal_code":"12207"},"billing_address":null,"products":[],'
        b'"tags":[],"quantities":[]}]'
    )
    report = schema.validate_json(payload)
    assert [(item.code, item.path) for item in report.errors] == [
        ("missing_field", ("shipping_address", "postalCode")),
        ("extra_field", ("shipping_address", "postal_code")),
        ("min_length", ("products",)),
    ]

    for invalid in (
        b'[{"id":1,"unknown":{"\\ud800":1,"\\uD800":2}}]',
        b'[{"id":1,"shipping_address":{"street":"a","street":"b",'
        b'"city":"c","postalCode":"d"}}]',
    ):
        with pytest.raises(JsonDocumentError) as error:
            schema.validate_json(invalid)
        assert getattr(error.value, "code", None) in {
            "invalid_key_unicode",
            "duplicate_key",
        }


def test_optional_typed_dict_keys_are_rejected_before_input_consumption():
    class Partial(TypedDict, total=False):
        value: int

    class Record(ValidationModel):
        partial: Partial

    with pytest.raises(SchemaError, match="all be required"):
        Record.compile()


def test_local_forward_annotations_and_functional_typed_dicts_compile():
    class Wrapper(ValidationModel):
        child: "Child"

    class Child(ValidationModel):
        value: PositiveInt

    assert Wrapper.compile().validate_row({"child": {"value": 3}}).valid
    report = Wrapper.compile().validate_row({"child": {"value": 0}})
    assert [(issue.code, issue.path) for issue in report.errors] == [
        ("lower_bound", ("child", "value")),
    ]

    Dynamic = TypedDict("Dynamic", {"values": list[PositiveInt]}, total=True)

    class DictWrapper(ValidationModel):
        item: Dynamic

    assert DictWrapper.compile().validate_row({"item": {"values": [1, 2]}}).valid


def test_nested_json_checks_keys_in_skipped_wrong_shape_and_unknown_subtrees():
    class Item(ValidationModel):
        label: str

    class Record(ValidationModel):
        items: list[Item]

    schema = Record.compile()
    cases = (
        (r'[{"items":[{"label":"ok","\ud800":1}]}]', "invalid_key_unicode"),
        (r'[{"items":[],"unknown":{"\ud800":1,"\uD800":2}}]', "invalid_key_unicode"),
        (r'[{"items":{"\ud800":1}}]', "invalid_key_unicode"),
        (r'[{"items":[],"unknown":{"😀":1,"\uD83D\uDE00":2}}]', "duplicate_key"),
    )
    for text, code in cases:
        payload = text.encode("utf-8")
        with pytest.raises(JsonDocumentError) as error:
            schema.validate_json(payload, max_errors=0)
        assert error.value.code == code

    long_key = "x" * 300
    payload = ('[{"items":[],"' + long_key + '":1}]').encode("utf-8")
    report = schema.validate_json(payload)
    issue = next(issue for issue in report.errors if issue.code == "extra_field")
    assert issue.path_truncated
    assert issue.path[-1].endswith("…")
    assert len(issue.path[-1].encode("utf-8")) <= 256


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

    assert schema.check_schema(batch.schema).valid
    report = schema.validate_many(batch, max_errors=1, summarize=True)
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
    sliced_report = schema.validate_many(sliced)
    assert sliced_report.rows_examined == 1
    assert [(item.row, item.path) for item in sliced_report.errors] == [
        (0, ("products", 1, "quantity")),
        (0, ("quantities", 1, 1)),
    ]

    stream = pa.RecordBatchReader.from_batches(
        batch.schema, [batch.slice(0, 1), batch.slice(1, 1)]
    )
    stream_report = schema.validate_many(stream, max_errors=1)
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
        schema.validate_many(source)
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
    assert schema.validate_many(batch).valid
    assert schema.validate_many(batch.slice(1, 1)).valid

    wrong_order = pa.schema([
        pa.field("child", pa.struct([
            pa.field("city", pa.string()),
            pa.field("street", pa.string()),
            pa.field("postalCode", pa.string()),
        ])),
        arrow_schema.field("values"),
    ])
    mismatch = schema.check_schema(wrong_order)
    assert not mismatch.valid
    assert mismatch.issues[0].code == "physical_type"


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
    assert NullableRecord.compile().validate_many(hidden_batch).valid

    class Lists(ValidationModel):
        values: list[int]

    large = pa.array([[1, 2]], type=pa.large_list(pa.int64()))
    batch = pa.record_batch([large], names=["values"])
    with pytest.raises(SchemaMismatchError):
        Lists.compile().validate_many(batch)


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
        schema.validate_many(source)
    assert source.pulls == 0
    expected = {"schema": 1}
    if protocol == "stream":
        expected["stream"] = 1
    assert source.released == expected
