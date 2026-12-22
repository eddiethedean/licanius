"""Portable contract, runtime descriptor and columns checks on installed wheels."""

from __future__ import annotations

from collections import Counter
from dataclasses import replace
import json
import subprocess
import sys
from typing import Annotated, Required, TypedDict

import pytest

import licanius as lc


# Hand-authored fixture for the documented portable v1 scalar envelope.
LINE = b'''{
    "format": "licanius", "version": 1, "family": "base", "model_name": "Line",
    "root": {"kind": "struct", "extra": "forbid", "excluded": [], "fields": [
        {"name": "quantity", "alias": "qty", "accept": [], "allow_name": false,
         "nullable": false, "type": {"kind": "int64"},
         "rules": [{"kind": "gt", "value": {"kind": "i64", "value": "0"}}]}
    ]},
    "predicates": [], "dataset_rules": []
}'''


class Line(lc.ValidationModel):
    quantity: lc.Field = lc.Int64().where(lc.Gt(0)).alias("qty")


def issues(report):
    return [(issue.row, issue.path, issue.code, issue.source_name) for issue in report.errors]


def test_independent_contract_and_runtime_parity():
    model = Line.compile()
    loaded = lc.load_contract(LINE)
    runtime = lc.compile_schema((lc.RuntimeField("quantity", lc.Int64().where(lc.Gt(0)).alias("qty")),))
    assert loaded.model_name == "Line"
    assert runtime.model_name == "RuntimeSchema"
    assert all(schema.fields == ("quantity",) for schema in (model, loaded, runtime))
    assert json.loads(lc.export_contract(model)) == json.loads(LINE)
    assert lc.export_contract(model) == lc.export_contract(loaded)
    assert lc.load_contract(lc.export_contract(runtime)).model_name == "RuntimeSchema"

    class OtherLine(Line):
        pass

    assert lc.export_contract(OtherLine.compile()) != lc.export_contract(model)
    for schema in (model, loaded, runtime):
        report = lc.records.read([{"qty": 2}, {"qty": 0}, {"qty": "2"}]).validate(schema)
        assert report.error_count == 2
        assert issues(report) == [
            (1, ("quantity",), "lower_bound", None), (2, ("quantity",), "type_mismatch", None),
        ]
        report, result = lc.columns.read({"qty": ("2", "3")}).normalize(schema, coerce=True, names="alias")
        assert report.valid and result == {"qty": [2, 3]}
        assert lc.columns.read({"qty": [1]}).estimate_workspace(schema) == lc.columns.read(
            {"qty": [1]}
        ).estimate_workspace(model)


@pytest.mark.parametrize("data", [
    LINE.replace(b'"version": 1', b'"version": true'),
    LINE.replace(b'"version": 1', b'"version": 1.0'),
    LINE.replace(b'"version": 1', b'"version": 2'),
    LINE.replace(b'"format": "licanius"', b'"format": "licanius", "for\\u006dat": "licanius"'),
    LINE.replace(b'"model_name": "Line"', b'"model_name": "\\ud800"'),
    LINE.replace(b'"model_name": "Line"', b'"model_name": false'),
    LINE.replace(b'"value": "0"', b'"value": "00"'),
    LINE.replace(b'"kind": "int64"', b'"kind": "unknown"'),
    LINE.replace(b'"kind": "gt"', b'"kind": "unknown"'),
    LINE + b"{}",
    b"\xef\xbb\xbf" + LINE,
    b"\xff",
])
def test_reject_malformed_artifact(data):
    with pytest.raises(lc.SchemaError) as error:
        lc.load_contract(data)
    assert len(str(error.value).encode()) <= 256
    assert lc.load_contract(LINE).fields == ("quantity",)


def test_contract_limits_and_retry():
    limits = lc.ContractLimits()
    assert lc.load_contract(LINE, limits=replace(limits, max_artifact_bytes=len(LINE))).fields
    for name, limit in (("max_artifact_bytes", len(LINE) - 1), ("max_fields", 0),
                        ("max_depth", 0), ("max_metadata_bytes", 0)):
        with pytest.raises(lc.LimitExceededError) as error:
            lc.load_contract(LINE, limits=replace(limits, **{name: limit}))
        assert error.value.limit_name == name
    for call in (
        lambda options: lc.load_contract(LINE, limits=options),
        lambda options: lc.compile_schema((lc.RuntimeField("number", lc.Int32()),), limits=options),
        lambda options: lc.export_contract(Line.compile(), limits=options),
    ):
        low, high = 0, limits.max_workspace_bytes
        while high - low > 1:
            trial = (low + high) // 2
            try:
                call(replace(limits, max_workspace_bytes=trial))
            except lc.MemoryBudgetError:
                low = trial
            else:
                high = trial
        with pytest.raises(lc.MemoryBudgetError):
            call(replace(limits, max_workspace_bytes=high - 1))
        assert call(replace(limits, max_workspace_bytes=high))


def test_shared_tree_boundary():
    child = type("Child", (lc.ValidationModel,), {"__annotations__": {f"v{i}": int for i in range(50)}})
    def schema(extra):
        return type(
            "Root", (lc.ValidationModel,),
            {"__annotations__": {**{f"c{i}": child for i in range(40)}, **{f"f{i}": int for i in range(extra)}}},
        ).compile()

    okay = lc.export_contract(schema(7))
    assert lc.export_contract(lc.load_contract(okay)) == okay
    with pytest.raises(lc.SchemaError, match="4096-node"):
        lc.export_contract(schema(8))
    external = json.loads(okay)
    extra = {**external["root"]["fields"][-1], "name": "f7"}
    external["root"]["fields"].append(extra)
    with pytest.raises(lc.SchemaError, match="4096-node"):
        lc.load_contract(json.dumps(external).encode())


class Item(TypedDict):
    quantity: Annotated[int, lc.Gt(0)]


class Order(lc.ValidationModel):
    oid: Annotated[lc.UInt64, lc.Eq(9007199254740993)]
    items: list[Item]
    note: str | None


def test_nested_typed_dict_uint64_and_predicate_parity():
    class PredicateRow(lc.ValidationModel):
        x: int
        y: int

    predicate = lc.RowPredicate("ascending", lc.Compare(lc.FieldRef("x"), "<=", lc.FieldRef("y")))
    plan = PredicateRow.compile(predicates=(predicate,))
    assert issues(lc.columns.read({"x": [2], "y": [1]}).validate(lc.load_contract(lc.export_contract(plan)))) == [
        (0, (), "predicate_failed", None),
    ]
    schema = lc.load_contract(lc.export_contract(Order.compile()))
    rows = [{"oid": 2**53, "items": [{"quantity": 0}], "note": None}]
    assert issues(lc.columns.read({key: [value] for key, value in rows[0].items()}).validate(schema)) == [
        (0, ("oid",), "not_equal", None),
        (0, ("items", 0, "quantity"), "lower_bound", None),
    ]


@pytest.mark.parametrize("cap", [0, 1, 3, 4, 100])
def test_columns_metadata_alias_order(cap):
    class Alias(lc.ValidationModel):
        x: lc.Field = lc.Int64().alias("X", accept=("legacy", "old"))
        y: int | None

    options = lc.ValidationOptions(max_errors=cap, summarize=True)
    source = {"z": [], "old": [], "a": [], "X": []}
    expected = [
        (None, ("x",), "duplicate_field", "old"),
        (None, ("y",), "missing_field", None),
        (None, (), "extra_field", "a"),
        (None, (), "extra_field", "z"),
    ]
    for names in (source, dict(reversed(source.items()))):
        report = lc.columns.read(names).validate(Alias, options=options)
        assert report.stage == "metadata" and report.rows_examined == 0 and report.error_count == 4
        assert issues(report) == expected[:cap]
        assert all(issue.scope == "schema" and issue.source_index is None for issue in report.errors)
        assert sum(entry.count for entry in report.failure_summary) == 4
    report = lc.columns.read({"x": [], "X": [], "legacy": [], "old": [], "y": []}).validate(Alias)
    assert issues(report) == [(None, ("x",), "forbidden_name", "x")]


def test_column_lengths_lifecycle_and_limits():
    class X(lc.ValidationModel, extra="ignore"):
        x: int

    data = {"x": [1, 2], "extra": []}
    with lc.columns.read(data) as reader:
        with pytest.raises(lc.ColumnLengthError) as error:
            reader.validate(X)
        assert (error.value.column_name, error.value.expected_length, error.value.actual_length) == ("extra", 2, 0)
        data["extra"] = [None, None]
        assert reader.validate(X).valid
        fit = reader.estimate_workspace(X).required_bytes
        assert reader.validate(X, options=lc.ValidationOptions(max_workspace_bytes=fit)).valid
        with pytest.raises(lc.MemoryBudgetError):
            reader.validate(X, options=lc.ValidationOptions(max_workspace_bytes=fit - 1))
        report, output = reader.normalize(X, max_output_bytes=257)
        assert report.valid and output == {"x": [1, 2]}
        assert output["x"] is not data["x"]
        with pytest.raises(lc.LimitExceededError, match="max_output_bytes"):
            reader.normalize(X, max_output_bytes=256)
    with pytest.raises(lc.LimitExceededError, match="max_rows"):
        lc.columns.read(data, max_rows=1).validate(X)
    assert lc.columns.read({"x": []}).validate(X).valid
    assert not lc.columns.read({}).validate(X).valid


@pytest.mark.parametrize("data", [{1: []}, {"x": range(2)}, {"x": iter(())}, {"x": {}}])
def test_unsupported_columns(data):
    with pytest.raises(lc.UnsupportedInputError):
        lc.columns.read(data).validate(Line)


def test_columns_normalization_ownership_embedded_and_late_failure():
    class Cell(lc.ValidationModel):
        amount: Annotated[int, lc.Gt(0)]

    class Cells(lc.ValidationModel):
        cell: lc.Field = lc.Struct(Cell).format(lc.json.JsonFormat())

    data = {"cell": [{"amount": 1}, '{"amount":0}']}
    report, output = lc.columns.read(data).normalize(Cells)
    assert output is None and issues(report) == [(1, ("cell", "amount"), "lower_bound", None)]
    data["cell"][1] = '{"amount":2}'
    report, output = lc.columns.read(data).normalize(Cells)
    assert report.valid and output == {"cell": [{"amount": 1}, {"amount": 2}]}
    assert output["cell"][0] is not data["cell"][0]


def test_runtime_exact_intervals_and_physical_scalar_operands():
    from decimal import Decimal

    point = lc.DayTimeInterval(3, 4)
    schema = lc.compile_schema((
        lc.RuntimeField("window", lc.DayTimeInterval.field().where(lc.Eq(point))),
        lc.RuntimeField("amount", lc.Decimal(precision=5, scale=2).where(lc.Eq(lc.Coefficient(123)))),
        lc.RuntimeField("ratio", lc.Float32().where(lc.Ge(-0.0))),
        lc.RuntimeField("key", lc.Binary().where(lc.OneOf(b"\x00\xff"))),
    ))
    data = {"window": [point], "amount": [Decimal("1.23")], "ratio": [0.0], "key": [b"\x00\xff"]}
    artifact = lc.export_contract(schema)
    assert b'"value":"80000000"' in artifact
    assert b'"kind":"binary","value":"00ff"' in artifact
    restored = lc.load_contract(artifact)
    assert lc.export_contract(restored) == artifact
    assert lc.columns.read(data).validate(restored).valid


def test_projected_alias_formats_and_dataset_round_trips():
    class Base(lc.ValidationModel, extra="ignore"):
        keep: lc.Field = lc.Int64().alias("K", allow_name=True, accept=("old",))
        drop: lc.Field = lc.Int64().alias("D")

    class Project(Base, project={"drop": lc.exclude(if_present="forbid")}):
        pass

    artifact = lc.export_contract(Project.compile())
    loaded = lc.load_contract(artifact)
    assert loaded.fields == ("keep",) and lc.export_contract(loaded) == artifact
    for reader in (
        lc.columns.read({"old": [1]}),
        lc.records.read([{"old": 1}]),
        lc.json.read(b'[{"old":1}]'),
    ):
        assert reader.validate(loaded).valid
    error = lc.columns.read({"K": [1], "D": [2]}).validate(loaded)
    assert issues(error) == [(None, (), "extra_field", "D")]

    class Encoded(lc.arrow.Model):
        value: Annotated[lc.Int64, lc.arrow.Dictionary(lc.Int16)]
        index: int

    compiled = Encoded.compile(dataset_rules=(lc.Monotonic("ascending", lc.FieldRef("index")),))
    artifact = lc.export_contract(compiled)
    restored = lc.load_contract(artifact)
    assert lc.export_contract(restored) == artifact
    assert not lc.columns.read({"value": [1]}).check_support(restored).supported


def test_loaded_flat_keys_can_match_by_value_and_keep_the_failure_prefix():
    class Quantity(lc.ValidationModel):
        quantity: Annotated[int, lc.Gt(0)]

    loaded = lc.load_contract(lc.export_contract(Quantity.compile()))
    separate_key = bytes("quantity", "utf-8").decode()
    rows = [{"quantity": 1} for _ in range(2200)]
    rows[1200] = {separate_key: 0}
    rows[1800] = {"quantity": 0}
    report = lc.records.read(rows).validate(loaded)
    assert report.error_count == 2
    assert issues(report) == [
        (1200, ("quantity",), "lower_bound", None),
        (1800, ("quantity",), "lower_bound", None),
    ]


def test_typed_dict_preserves_specialized_arrow_leaf_family():
    Child = TypedDict("Child", {"text": lc.arrow.LargeUtf8})

    class Parent(lc.arrow.Model):
        child: Child

    artifact = lc.export_contract(Parent.compile())
    loaded = lc.load_contract(artifact)
    assert lc.export_contract(loaded) == artifact
    assert lc.records.read([{"child": {"text": "one"}}]).validate(loaded).valid


@pytest.mark.parametrize("width", (32, 64, 128, 256))
def test_typed_dict_preserves_explicit_arrow_decimal_storage(width):
    from decimal import Decimal

    physical = getattr(lc.arrow, f"Decimal{width}")
    child = TypedDict("Child", {
        "amount": Annotated[Decimal, physical(precision=6, scale=2), lc.Eq(lc.Coefficient(123))],
        "items": list[Annotated[Decimal, physical(precision=6, scale=2)]],
    })
    model = type("Price", (lc.arrow.Model,), {"__annotations__": {"child": child}})
    artifact = lc.export_contract(model.compile())
    assert artifact.count(f'"kind":"decimal{width}"'.encode()) == 2
    loaded = lc.load_contract(artifact)
    assert lc.export_contract(loaded) == artifact
    assert lc.records.read([{"child": {"amount": Decimal("1.23"), "items": [Decimal("1.24")]}}]).validate(loaded).valid


@pytest.mark.parametrize("float_type,bits", [(lc.Float32, "80000000"), (lc.Float64, "8000000000000000")])
def test_contract_preserves_signed_zero_even_after_compiling_positive_zero(float_type, bits):
    def declared(value):
        return lc.compile_schema((lc.RuntimeField("value", float_type().where(lc.Ge(value))),))

    positive = lc.export_contract(declared(0.0))
    negative = lc.export_contract(declared(-0.0))
    assert positive.replace(("0" * len(bits)).encode(), bits.encode()) == negative
    assert lc.export_contract(lc.load_contract(negative)) == negative


def test_enum_membership_is_snapshotted_at_schema_compilation():
    from enum import Enum

    class Kind(Enum):
        INCLUDED = "accepted"

    rule = lc.OneOf.from_enum(Kind)
    child = TypedDict("Child", {"name": Required[Annotated[str, rule] | None]})
    model = type("Enumeration", (lc.ValidationModel,), {
        "__annotations__": {"top": Annotated[str, rule], "children": list[child]},
    })
    original = model.compile()
    artifact = lc.export_contract(original)
    Kind.INCLUDED._value_ = "changed"
    assert lc.export_contract(original) == artifact
    data = [{"top": "accepted", "children": [{"name": "accepted"}]}]
    assert lc.records.read(data).validate(original).valid
    assert lc.records.read(data).validate(lc.load_contract(artifact)).valid
    new_model = type("NewEnumeration", (lc.ValidationModel,), {"__annotations__": model.__annotations__})
    assert lc.records.read(data).validate(new_model.compile()).error_count == 2


def test_alias_workspace_reservation_precedes_compilation():
    aliases = tuple(f"alternate{i}" for i in range(10_000))
    fields = (lc.RuntimeField("value", lc.Int64().alias("primary", accept=aliases)),)
    with pytest.raises(lc.MemoryBudgetError):
        lc.compile_schema(fields, limits=lc.ContractLimits(max_workspace_bytes=1024))
    with pytest.raises(lc.MemoryBudgetError) as error:
        lc.compile_schema(fields, limits=lc.ContractLimits(max_workspace_bytes=0))
    assert error.value.budget_bytes == 0
    fitted = lc.compile_schema(fields)
    artifact = lc.export_contract(fitted)
    with pytest.raises(lc.MemoryBudgetError):
        lc.load_contract(artifact, limits=lc.ContractLimits(max_workspace_bytes=1_000_000))
    loaded = lc.load_contract(artifact)
    assert lc.records.read([{aliases[-1]: 1}]).validate(loaded).valid


@pytest.mark.parametrize("cap", (0, 1, 100))
def test_prebound_flat_columns_workspace_and_diagnostics(cap):
    class X(lc.ValidationModel):
        x: Annotated[int, lc.Gt(0)]

    opts = lc.ValidationOptions(max_errors=cap, summarize=True)
    records = lc.records.read([{"x": 1}, {"x": 0}, {"x": 2}, {"x": "3"}])
    columns = lc.columns.read({"x": [1, 0, 2, "3"]})
    observed = columns.validate(X, options=opts)
    expected = records.validate(X, options=opts)
    assert observed.error_count == expected.error_count == 2
    assert issues(observed) == [(1, ("x",), "lower_bound", None), (3, ("x",), "type_mismatch", None)][:cap]
    assert observed.failure_summary == expected.failure_summary
    assert observed.workspace.managed_bytes <= expected.workspace.managed_bytes
    fit = columns.estimate_workspace(X, options=opts).required_bytes
    assert fit == observed.workspace.managed_bytes
    assert columns.validate(X, options=replace(opts, max_workspace_bytes=fit)).error_count == 2
    with pytest.raises(lc.MemoryBudgetError):
        columns.validate(X, options=replace(opts, max_workspace_bytes=fit - 1))


def test_prebound_nested_columns_retain_only_nested_extras():
    child = TypedDict("Child", {"number": int})

    class Parent(lc.ValidationModel):
        rows: list[child]

    values = [{"number": 1, "extra": 0}, {"number": "bad", "other": 0}]
    opts = lc.ValidationOptions(max_errors=100, summarize=True)
    cols = lc.columns.read({"rows": [values]}).validate(Parent, options=opts)
    rows = lc.records.read([{"rows": values}]).validate(Parent, options=opts)
    assert cols.error_count == rows.error_count == 3
    assert issues(cols) == issues(rows) == [
        (0, ("rows", 0), "extra_field", "extra"),
        (0, ("rows", 1, "number"), "type_mismatch", None),
        (0, ("rows", 1), "extra_field", "other"),
    ]
    assert cols.failure_summary == rows.failure_summary
    assert cols.workspace.managed_bytes <= rows.workspace.managed_bytes


@pytest.mark.parametrize("rule", [
    True, None, "junk", [], {"kind": "i64", "value": "1"}, {"kind": "physical_type", "name": "utf8"},
    {"kind": "coefficient", "value": {"kind": "i64", "value": "1"}},
    {"kind": "component", "name": "days", "rule": True},
])
@pytest.mark.parametrize("excluded", [False, True])
def test_reject_declarations_that_are_not_rules(rule, excluded):
    class Base(lc.ValidationModel):
        keep: int
        drop: Annotated[int, lc.Gt(0)]

    class Project(Base, project={"drop": lc.exclude()}):
        pass

    contract = json.loads(lc.export_contract((Project if excluded else Base).compile()))
    field = contract["root"]["excluded"][0] if excluded else contract["root"]["fields"][1]
    assert field["name"] == "drop"
    assert lc.load_contract(json.dumps(contract).encode()).fields
    field["rules"].append(rule)
    with pytest.raises(lc.SchemaError):
        lc.load_contract(json.dumps(contract).encode())


def test_default_limits_load_every_default_export():
    def schema(count):
        return lc.compile_schema(tuple(
            lc.RuntimeField(f"f{index}", lc.Int64().where(lc.OneOf(*range(4000)))) for index in range(count)
        ))

    # Many short literals need the most parser scratch per encoded byte.
    artifact = lc.export_contract(schema(17))
    assert len(artifact) > 0.95 * lc.ContractLimits().max_artifact_bytes
    assert len(lc.load_contract(artifact).fields) == 17
    with pytest.raises(lc.LimitExceededError) as error:
        lc.export_contract(schema(18))
    assert error.value.limit_name == "max_artifact_bytes"


def test_reader_settings_reject_the_other_python_reader():
    class Rows(lc.records.Reader):
        def open_source(self):
            raise AssertionError("settings must be checked first")

    class Columns(lc.columns.Reader):
        def open_source(self):
            raise AssertionError("settings must be checked first")

    for reader, settings in ((Rows(), lc.columns.Settings(max_rows=1)), (Columns(), lc.records.Settings(max_rows=1))):
        reader.settings = settings
        with pytest.raises(lc.InvalidOptionError):
            reader.validate(Line)


def test_default_contract_limits_cover_short_alias_arrays():
    class Child(lc.ValidationModel):
        value: lc.Field = lc.Int64().alias("V", accept=tuple(f"{index:03x}" for index in range(3200)))

    root = type("Root", (lc.ValidationModel,), {"__annotations__": {f"child{n}": Child for n in range(100)}})
    artifact = lc.export_contract(root.compile())
    assert len(artifact) == 1_947_061
    loaded = lc.load_contract(artifact)
    assert loaded.fields == tuple(f"child{n}" for n in range(100))
    assert lc.export_contract(loaded) == artifact


@pytest.mark.parametrize("rule", [
    {"kind": "gt", "value": {"kind": "i64", "value": "-1"}},
    {"kind": "gt", "value": {"kind": "field", "path": ["keep"]}},
    {"kind": "one_of", "values": []},
    {"kind": "pattern", "expr": "a", "mode": "bogus"},
])
def test_exclusion_preserves_compiler_checks(rule):
    class Base(lc.ValidationModel):
        keep: int
        drop: Annotated[lc.UInt64, lc.Gt(0)]

    class Project(Base, project={"drop": lc.exclude(if_present="ignore")}):
        pass

    artifact = lc.export_contract(Project.compile())
    loaded = lc.load_contract(artifact)
    assert loaded.fields == ("keep",)
    assert lc.export_contract(loaded) == artifact
    contract = json.loads(artifact)
    contract["root"]["excluded"][0]["rules"] = [rule]
    with pytest.raises(lc.SchemaError):
        lc.load_contract(json.dumps(contract).encode())


def test_component_enum_snapshot_survives_enum_mutation():
    from enum import Enum

    class Days(Enum):
        ALLOWED = 1

    class Interval(lc.ValidationModel):
        delta: Annotated[lc.DayTimeInterval, lc.Component("days", lc.OneOf.from_enum(Days))]

    compiled = Interval.compile()
    expected = lc.export_contract(compiled)
    Days.ALLOWED._value_ = 2
    artifact = lc.export_contract(compiled)
    assert artifact == expected
    source = [{"delta": lc.DayTimeInterval(1, 0)}, {"delta": lc.DayTimeInterval(2, 0)}]
    for schema in (compiled, lc.load_contract(artifact)):
        report = lc.records.read(source).validate(schema)
        assert [(issue.row, issue.component) for issue in report.errors] == [(1, "days")]


@pytest.mark.parametrize("width", (32, 64, 256))
def test_explicit_decimal_width_requires_arrow_family_even_without_family_tag(width):
    from decimal import Decimal

    physical = getattr(lc.arrow, f"Decimal{width}")
    child = TypedDict("Child", {"amount": list[Annotated[Decimal, physical(precision=6, scale=2)]]})
    model = type("Price", (lc.arrow.Model,), {"__annotations__": {"child": child}})
    data = json.loads(lc.export_contract(model.compile()))
    data["family"] = "base"
    del data["root"]["fields"][0]["type"]["fields"][0]["family"]
    with pytest.raises(lc.SchemaError, match="arrow"):
        lc.load_contract(json.dumps(data).encode())


@pytest.mark.parametrize("width,cap,kind", [(1, 0, str), (2, 0, int), (16, 0, int), (500, 100, int)])
def test_flat_columns_workspace_bound(width, cap, kind):
    model = type("Wide", (lc.ValidationModel,), {"__annotations__": {f"f{i}": kind for i in range(width)}})
    good = "é" if kind is str else 1
    row = {f"f{i}": good for i in range(width)}
    bad = dict(row, f0=[])
    options = lc.ValidationOptions(max_errors=cap)
    records = lc.records.read([row, bad])
    columns = lc.columns.read({key: [row[key], bad[key]] for key in reversed(row)})
    left, right = records.validate(model, options=options), columns.validate(model, options=options)
    assert right.error_count == left.error_count == 1
    assert issues(right) == issues(left) == [(1, ("f0",), "type_mismatch", None)][:cap]
    fit = columns.estimate_workspace(model, options=options).required_bytes
    assert fit == right.workspace.managed_bytes <= left.workspace.managed_bytes
    assert columns.validate(model, options=replace(options, max_workspace_bytes=fit)).error_count == 1
    with pytest.raises(lc.MemoryBudgetError):
        columns.validate(model, options=replace(options, max_workspace_bytes=fit - 1))


def test_compact_columns_validate_aliases_and_coerce_exact_cells():
    from datetime import time

    class Model(lc.ValidationModel, extra="ignore"):
        time: lc.Field = lc.Time32("s").alias("T", accept=("clock",))
        quantity: Annotated[int, lc.Gt(0)]
        name: str

    raw = {"clock": [time(12), time(12, 0, 1)], "quantity": ["1", "0"], "name": ["é", "😀"], "extra": [1, 2]}
    rows = [{key: column[index] for key, column in raw.items()} for index in range(2)]
    options = lc.ValidationOptions(max_errors=1, summarize=True)
    left = lc.records.read(rows).validate(Model, coerce=True, options=options)
    right = lc.columns.read(raw).validate(Model, coerce=True, options=options)
    assert right.error_count == left.error_count == 1
    assert issues(right) == issues(left) == [(1, ("quantity",), "lower_bound", None)]
    assert right.failure_summary == left.failure_summary


def _unsupported_declarations():
    from decimal import Decimal
    from enum import Flag

    class Bits(Flag):
        ONE = 1

    class Child(lc.ValidationModel):
        value: Annotated[int, lc.OneOf.from_enum(Bits)]

    return [
        dict, object, set[int], int | str, Decimal, list[dict], Annotated[int, lc.Email()],
        Annotated[str, lc.Pattern("(")], Annotated[int, lc.OneOf.from_enum(Bits)], Child,
    ]


@pytest.mark.parametrize("annotation", _unsupported_declarations(), ids=str)
@pytest.mark.parametrize("nested", [False, True])
def test_models_can_exclude_unsupported_fields(annotation, nested):
    base = type("Base", (lc.ValidationModel,), {"__annotations__": {"drop": annotation, "keep": int}})
    model = type("Project", (base,), {}, project={"drop": lc.exclude()})
    rows = [{"keep": 1}, {"keep": "1"}, {"keep": 1, "drop": 0}]
    if nested:
        model = type("Parent", (lc.ValidationModel,), {"__annotations__": {"child": model}})
        rows = [{"child": row} for row in rows]
    schema = model.compile()
    report = lc.records.read(rows).validate(schema)
    assert [(issue.row, issue.code) for issue in report.errors] == [(1, "type_mismatch"), (2, "extra_field")]
    with pytest.raises(lc.SchemaError, match="unsupported excluded field"):
        lc.export_contract(schema)
    active = type("Active", (lc.ValidationModel,), {"__annotations__": {"value": annotation}})
    with pytest.raises(lc.SchemaError):
        active.compile()


@pytest.mark.parametrize("coerce", [False, True])
@pytest.mark.parametrize("names,key", [("python", "count"), ("alias", "qty")])
def test_flat_column_normalization_budgets_and_atomicity(coerce, names, key):
    class Model(lc.ValidationModel, extra="ignore"):
        count: lc.Field = lc.Int64().alias("qty", accept=("amount",)).where(lc.Gt(0))
        label: str | None

    source = {"label": ["α", None], "amount": ("1", "2") if coerce else (1, 2), "ignored": [3, 4]}
    reader = lc.columns.read(source)
    options = lc.ValidationOptions(max_errors=1, summarize=True)
    workspace = reader.estimate_workspace(Model, operation="normalize", options=options, coerce=coerce)
    fit = workspace.required_bytes
    assert fit is not None
    options = replace(options, max_workspace_bytes=fit)
    # Dict, two column headers, four slots, and exact cell costs.
    output_fit = 64 + (48 + len(key) + 64) + (48 + 5 + 64) + 4 * 8 + 3 * 32 + 66
    kwargs = {"coerce": coerce, "names": names}
    report, output = reader.normalize(Model, options=options, max_output_bytes=output_fit, **kwargs)
    assert report.valid and report.workspace.managed_bytes == fit
    assert report.workspace.categories == workspace.categories
    assert output == {key: [1, 2], "label": ["α", None]}
    assert output is not None and list(output) == [key, "label"] and output["label"] is not source["label"]
    assert source["amount"] == (("1", "2") if coerce else (1, 2))
    with pytest.raises(lc.MemoryBudgetError):
        reader.normalize(Model, options=replace(options, max_workspace_bytes=fit - 1), **kwargs)
    with pytest.raises(lc.LimitExceededError, match="max_output_bytes"):
        reader.normalize(Model, options=options, max_output_bytes=output_fit - 1, **kwargs)

    source["amount"] = ("1", "0") if coerce else (1, 0)
    report, output = reader.normalize(Model, options=options, max_output_bytes=64, **kwargs)
    assert output is None
    assert issues(report) == [(1, ("count",), "lower_bound", None)]
    assert report.error_count == 1 and report.failure_summary[0].count == 1


@pytest.mark.parametrize("width,cap", [(1, 0), (37, 0), (500, 0), (500, 10), (500, 100)])
@pytest.mark.parametrize("nested", [False, True])
@pytest.mark.parametrize("operation", ["validate", "normalize"])
def test_columns_workspace_itemized_reservation(width, cap, nested, operation):
    attr = {f"field_{index}": list[int] if nested else int for index in range(width)}
    model = type("Bound", (lc.ValidationModel,), {"__annotations__": attr})
    row = {key: [1] if nested else 1 for key in attr}
    records = lc.records.read([row, row])
    options = lc.ValidationOptions(max_errors=cap)
    baseline = records.estimate_workspace(model, operation=operation, options=options).required_bytes
    assert baseline is not None
    binding = 224 + 8 * width if nested else 480
    row_scratch = 64 + 8 * width if nested else 0
    for count in (0, 2):
        reader = lc.columns.read({key: [row[key]] * count for key in reversed(row)})
        estimate = reader.estimate_workspace(model, operation=operation, options=options)
        fit = estimate.required_bytes
        assert fit is not None and fit <= baseline
        result = getattr(reader, operation)(model, options=replace(options, max_workspace_bytes=fit))
        report = result[0] if operation == "normalize" else result
        assert report.valid and report.rows_examined == count and report.workspace.managed_bytes == fit
        parts = dict(report.workspace.categories)
        if "column_metadata" not in parts:
            assert parts.pop("column_binding") == binding
            assert parts.pop("column_row_scratch", 0) == row_scratch
            assert sum(parts.values()) <= baseline
        with pytest.raises(lc.MemoryBudgetError):
            getattr(reader, operation)(model, options=replace(options, max_workspace_bytes=fit - 1))


@pytest.mark.parametrize("cap", [0, 1, 100])
@pytest.mark.parametrize("summarize", [False, True])
@pytest.mark.parametrize("coerce", [False, True])
def test_flat_normalization_fits_validation_workspace(cap, summarize, coerce):
    width = 500
    fields = {f"f{i}": int for i in range(width)}
    model = type("Wide", (lc.ValidationModel,), {"__annotations__": fields})
    options = lc.ValidationOptions(max_errors=cap, summarize=summarize)
    source = {key: [str(i) if coerce else i] * 3 for i, key in reversed(list(enumerate(fields)))}
    reader = lc.columns.read(source)
    scan = reader.estimate_workspace(model, options=options, coerce=coerce)
    estimate = reader.estimate_workspace(model, operation="normalize", options=options, coerce=coerce)
    records = lc.records.read([]).estimate_workspace(model, options=options, coerce=coerce)
    fit = estimate.required_bytes
    assert fit == scan.required_bytes <= records.required_bytes
    assert estimate.categories == scan.categories
    assert "column_row_scratch" not in dict(estimate.categories)
    exact = replace(options, max_workspace_bytes=fit)
    report, output = reader.normalize(model, options=exact, coerce=coerce)
    assert report.valid and report.workspace.managed_bytes == fit
    assert report.workspace.categories == estimate.categories
    assert output == {key: [i] * 3 for i, key in enumerate(fields)}
    assert list(output) == list(fields)
    with pytest.raises(lc.MemoryBudgetError):
        reader.normalize(model, options=replace(options, max_workspace_bytes=fit - 1), coerce=coerce)

    # Exhaust the budget after one value, then fail twice on the last row.
    source["f499"][-1] = None
    source["f1"][-1] = None
    header = 64 + sum(48 + len(key) + 64 for key in fields)
    report, output = reader.normalize(model, options=exact, coerce=coerce, max_output_bytes=header + 40)
    assert output is None and report.rows_examined == 3 and report.error_count == 2
    assert [(e.row, e.field, e.code) for e in report.errors] == [
        (2, "f1", "null_not_allowed"), (2, "f499", "null_not_allowed"),
    ][:cap]
    if summarize:
        assert sum(item.count for item in report.failure_summary) == 2


def test_native_flat_output_scalar_charges():
    from datetime import date
    from decimal import Decimal

    fields = {"amount": Annotated[Decimal, lc.arrow.Decimal128(8, 2)], "day": date,
              "payload": bytes, "label": str, "enabled": bool, "value": float}
    model = type("Mixed", (lc.arrow.Model,), {"__annotations__": fields})
    source = {"payload": (b"abc",), "label": ["α"], "day": [date(2025, 1, 1)],
              "enabled": [True], "amount": [Decimal("1.20")], "value": [2.5]}
    reader = lc.columns.read(source)
    header = 64 + sum(48 + len(key) + 64 for key in fields)
    fit = header + 6 * 8 + 128 + 64 + 67 + 66 + 32 + 32
    report, output = reader.normalize(model, max_output_bytes=fit)
    assert report.valid and output == {key: list(source[key]) for key in fields}
    assert all(output[key] is not source[key] for key in fields)
    for limit in (header - 1, fit - 1):
        with pytest.raises(lc.LimitExceededError, match="max_output_bytes"):
            reader.normalize(model, max_output_bytes=limit)


@pytest.mark.parametrize("outcome", ["success", "short_budget", "late_failure"])
def test_flat_column_normalization_does_not_cache_source_utf8(outcome):
    class Model(lc.ValidationModel):
        label: str

    repeats = 100_000
    texts = [ch * repeats for ch in ("a", "é", "€", "😀")]
    before = [sys.getsizeof(text) for text in texts]
    cells = [*texts, None] if outcome == "late_failure" else texts
    reader = lc.columns.read({"label": cells})
    header = 64 + 48 + len("label") + 64
    fit = header + sum(8 + 64 + width * repeats for width in range(1, 5))

    if outcome == "short_budget":
        with pytest.raises(lc.LimitExceededError, match="max_output_bytes"):
            reader.normalize(Model, max_output_bytes=fit - 1)
    else:
        report, output = reader.normalize(Model, max_output_bytes=fit)
        if outcome == "late_failure":
            assert output is None
            assert [(e.row, e.code) for e in report.errors] == [(4, "null_not_allowed")]
        else:
            assert report.valid and output == {"label": texts}
            assert output["label"] is not texts

    assert [sys.getsizeof(text) for text in texts] == before


def test_flat_column_conversion_checks_budget_before_boxing_decimal():
    # The native decimal constructor is cached for the lifetime of the process.
    script = """
import decimal
import licanius as lc

schema = lc.compile_schema((lc.RuntimeField("x", lc.Decimal(precision=5, scale=2)),))
reader = lc.columns.read({"x": ["1.23"]})
assert reader.validate(schema, coerce=True).valid

original = decimal.Decimal
boxed = []

class ObservedDecimal(original):
    def __new__(cls, value):
        if value == "1.23":
            boxed.append(value)
        return super().__new__(cls, value)

decimal.Decimal = ObservedDecimal
fit = 64 + 48 + len("x") + 64 + 8 + 128
try:
    reader.normalize(schema, coerce=True, max_output_bytes=fit - 1)
except lc.LimitExceededError as error:
    assert error.limit_name == "max_output_bytes"
else:
    raise AssertionError("one byte short must fail")
assert boxed == []

report, output = reader.normalize(schema, coerce=True, max_output_bytes=fit)
assert report.valid and output == {"x": [original("1.23")]}
assert boxed == ["1.23"]
"""
    subprocess.run([sys.executable, "-I", "-c", script], check=True)


def test_bound_columns_canonical_predicate_and_nested_aliases():
    class Item(lc.ValidationModel):
        count: lc.Field = lc.Int64().alias("qty", accept=("Q",)).where(lc.Gt(0))

    class Model(lc.ValidationModel):
        low: lc.Field = lc.Int64().alias("L", accept=("min",))
        high: int
        item: Item

    predicate = lc.RowPredicate("range", lc.Compare(lc.FieldRef("low"), "<=", lc.FieldRef("high")))
    schema = Model.compile(predicates=(predicate,))
    cells = [{"Q": 2}, {"Q": 0}]
    data = {"item": cells, "high": [3, 1], "min": (1, 2)}
    reader = lc.columns.read(data)
    options = lc.ValidationOptions(max_errors=10, summarize=True)
    expected = lc.records.read([
        {"min": 1, "high": 3, "item": {"Q": 2}},
        {"min": 2, "high": 1, "item": {"Q": 0}},
    ]).validate(schema, options=options)
    report, output = reader.normalize(schema, options=options)
    assert output is None and report.error_count == expected.error_count == 2
    assert issues(report) == issues(expected)
    assert report.errors[0].rule_id == "range"
    assert report.failure_summary == expected.failure_summary
    cells[1] = {"Q": 4}
    data["high"][1] = 3
    report, output = reader.normalize(schema, options=options)
    assert report.valid
    assert output == {"low": [1, 2], "high": [3, 3], "item": [{"count": 2}, {"count": 4}]}
    assert cells == [{"Q": 2}, {"Q": 4}]


@pytest.mark.parametrize("cap", [0, 1, 3, 100, 500])
def test_column_major_prefix_keeps_earliest_rows_and_field_order(cap):
    class Model(lc.ValidationModel):
        first: lc.Field = lc.Int64().alias("A", accept=("old",)).where(lc.Gt(0))
        second: Annotated[int, lc.Gt(0)]
        third: Annotated[int, lc.Gt(0)]

    data = {"third": [0] * 150, "second": [0] * 150, "old": (1,) * 25 + (0,) * 125}
    expected = [(i, name, "lower_bound") for i in range(150) for name in ("first", "second", "third")
                if name != "first" or i >= 25]
    reader = lc.columns.read(data)
    options = lc.ValidationOptions(max_errors=cap, summarize=True)
    report, output = reader.normalize(Model, options=options)
    assert output is None and report.rows_examined == 150 and report.error_count == len(expected)
    assert [(e.row, e.field, e.code) for e in report.errors] == expected[:cap]
    assert [item.count for item in report.failure_summary] == [125, 150, 150]
    assert data["old"][:25] == (1,) * 25


@pytest.mark.parametrize("width,cap", [(2, 0), (500, 0), (500, 10), (500, 100)])
@pytest.mark.parametrize("coerce", [False, True])
def test_predicate_column_workspace_and_ordered_output(width, cap, coerce):
    fields = {f"f{i}": int for i in range(width)}
    model = type("Range", (lc.ValidationModel,), {"__annotations__": fields})
    predicate = lc.RowPredicate("ascending", lc.Compare(lc.FieldRef("f0"), "<=", lc.FieldRef("f1")))
    plan = model.compile(predicates=(predicate,))
    options = lc.ValidationOptions(max_errors=cap)
    row = {key: str(i) if coerce else i for i, key in enumerate(fields)}
    source = {key: [row[key]] for key in reversed(row)}
    reader = lc.columns.read(source)
    for operation in ("validate", "normalize"):
        args = dict(operation=operation, options=options, coerce=coerce)
        fit = reader.estimate_workspace(plan, **args).required_bytes
        assert fit <= lc.records.read([row]).estimate_workspace(plan, **args).required_bytes
        call = getattr(reader, operation)
        result = call(plan, options=replace(options, max_workspace_bytes=fit), coerce=coerce)
        if operation == "normalize":
            report, output = result
            assert output == {name: [i] for i, name in enumerate(fields)}
            assert list(output) == list(fields)
        else:
            report = result
        assert report.valid and report.workspace.managed_bytes == fit
        with pytest.raises(lc.MemoryBudgetError):
            call(plan, options=replace(options, max_workspace_bytes=fit - 1), coerce=coerce)
    assert source == {key: [value] for key, value in row.items()}


def test_embedded_columns_keep_invalid_json_distinct_from_null():
    class Row(lc.ValidationModel):
        items: lc.Field = lc.List(lc.Int64()).format(lc.json.JsonFormat())
        count: int

    data = {"items": [b"[1]", b"[", b"[3]"], "count": [1, None, 3]}
    report, output = lc.columns.read(data).normalize(Row)
    assert output is None and report.error_count == 2
    assert [(e.row, e.field, e.code) for e in report.errors] == [
        (1, "items", "invalid_json"), (1, "count", "null_not_allowed"),
    ]
    assert data == {"items": [b"[1]", b"[", b"[3]"], "count": [1, None, 3]}


@pytest.mark.parametrize("sequence_type", [list, tuple])
@pytest.mark.parametrize("cap", [0, 1, 7, 100])
def test_strict_numeric_columns_keep_order_counts_and_exact_types(sequence_type, cap):
    class IntSubclass(int):
        def __index__(self):
            raise AssertionError("strict validation called __index__")

    class FloatSubclass(float):
        def __float__(self):
            raise AssertionError("strict validation called __float__")

    class Model(lc.ValidationModel):
        quantity: Annotated[lc.Int64, lc.Range(-10, 10)]
        price: Annotated[lc.Float64, lc.Range(0.0, 100.0)] | None

    # Early misses, misses just before and after the retry interval, and late
    # misses in each column. Expected codes are derived from the declarations.
    changes = [
        (0, "price", float("nan"), "non_finite"),
        (1, "quantity", None, "null_not_allowed"),
        (1, "price", float("inf"), "non_finite"),
        (2, "quantity", True, "type_mismatch"),
        (7, "quantity", IntSubclass(0), "type_mismatch"),
        (63, "price", FloatSubclass(1.0), "type_mismatch"),
        (1023, "quantity", 2**63, "out_of_range"),
        (1024, "quantity", -(2**80), "out_of_range"),
        (1024, "price", 1, "type_mismatch"),
        (1025, "quantity", -11, "lower_bound"),
        (1025, "price", 100.5, "upper_bound"),
        (2050, "quantity", 11, "upper_bound"),
        (2051, "price", -0.5, "lower_bound"),
    ]
    values = {"price": [-0.0, 100.0, None] * 684, "quantity": [-10, 10, 0] * 684}
    for row, field, value, _ in changes:
        values[field][row] = value
    data = {field: sequence_type(column) for field, column in values.items()}
    expected = [(row, (field,), code, None) for row, field, _, code in changes]
    options = lc.ValidationOptions(max_errors=cap, summarize=True)

    reader = lc.columns.read(data)
    report = reader.validate(Model, options=options)
    assert report.rows_examined == 2052
    assert report.error_count == len(expected)
    assert not report.valid
    assert issues(report) == expected[:cap]
    assert {(entry.field, entry.code.value): entry.count for entry in report.failure_summary} == Counter(
        (field, code) for _, field, _, code in changes
    )
    for field, column in data.items():
        assert all(current is original for current, original in zip(column, values[field], strict=True))


@pytest.mark.parametrize("length", [0, 1, 128, 129])
@pytest.mark.parametrize("ruled", [False, True])
def test_column_normalization_measures_each_text_value_at_exact_budget(length, ruled):
    field = lc.String().where(lc.MinLength(0)) if ruled else lc.String()
    schema = lc.compile_schema((lc.RuntimeField("text", field),))
    values = [(ch + "a") * (length // 2) + ch * (length % 2) for ch in ("a", "é", "€", "😀")]
    before = [sys.getsizeof(text) for text in values]
    # Header plus one list slot and exactly the UTF-8 payload charge for each value.
    payload = sum(width * ((length + 1) // 2) + length // 2 for width in range(1, 5))
    fit = 64 + 48 + len("text") + 64 + len(values) * (8 + 64) + payload
    reader = lc.columns.read({"text": values})
    report, output = reader.normalize(schema, max_output_bytes=fit)
    assert report.valid and output == {"text": values}
    assert output["text"] is not values
    with pytest.raises(lc.LimitExceededError, match="max_output_bytes"):
        reader.normalize(schema, max_output_bytes=fit - 1)
    assert [sys.getsizeof(text) for text in values] == before

    invalid = [*values, "é" * 129 + "\ud800"]
    report, output = lc.columns.read({"text": invalid}).normalize(schema, max_output_bytes=fit - 1)
    assert output is None
    assert issues(report) == [(len(values), ("text",), "invalid_unicode", None)]
