"""Typed predicates through the public API of the installed native package."""


import json
import pickle
import random
from datetime import UTC, datetime
from decimal import Decimal, localcontext
from typing import Annotated

import licanius as lc
import licanius.arrow as lca
import pytest


def compare(left, op, right):
    return lc.Compare(lc.FieldRef(left), op, lc.FieldRef(right))


class Product(lca.Model):
    ordered: Annotated[int, lc.Alias("qty.ordered")]
    shipped: int | None
    price: Annotated[int, lc.Ge(0)]


class Order(lca.Model):
    limit: int
    requested: int | None
    products: list[Product | None] | None


ORDERS = (
    lc.RowPredicate("limit", compare("requested", "<=", "limit"), on_null="fail"),
    lc.ItemPredicate("shipped", lc.FieldRef("products"), compare("shipped", "<=", "ordered")),
    lc.ItemPredicate("unequal", lc.FieldRef("products"), compare("shipped", "!=", "ordered")),
)


def details(report):
    return [(issue.row, issue.path, issue.code, issue.rule_id) for issue in report.errors]


def order_oracle(rows):
    for i, order in enumerate(rows):
        request = order["requested"]
        if request is None:
            yield (i, (), "predicate_null", "limit")
        elif request > order["limit"]:
            yield (i, (), "predicate_failed", "limit")
        for j, item in enumerate(order["products"] or []):
            if item is None:
                continue
            shipped = item["shipped"]
            if shipped is not None:
                if shipped > item["qty.ordered"]:
                    yield (i, ("products", j), "predicate_failed", "shipped")
                if shipped == item["qty.ordered"]:
                    yield (i, ("products", j), "predicate_failed", "unequal")
            if item["price"] < 0:
                yield (i, ("products", j, "price"), "lower_bound", None)


def order_fixture():
    randomizer = random.Random(101001)
    rows = []
    shared = {"price": -1, "shipped": 4, "qty.ordered": 2}
    for i in range(71):
        products = None if i % 7 == 0 else [
            None if randomizer.randrange(4) == 0 else {
                "price": randomizer.randrange(-2, 3),
                "shipped": None if j == 3 else randomizer.randrange(5),
                "qty.ordered": randomizer.randrange(4),
            }
            for j in range(i % 5)
        ]
        rows.append({"products": products, "requested": None if i % 11 == 0 else i % 9, "limit": 4})
    rows.append({"products": [shared, shared], "requested": 3, "limit": 1})
    return rows


@pytest.mark.parametrize("cap", [0, 1, 2, 100, 1000])
def test_nested_prefix_against_independent_oracle(cap):
    schema = Order.compile(predicates=ORDERS)
    rows = order_fixture()
    expected = list(order_oracle(rows))
    json_source = json.dumps(rows).encode()
    for report in (
        lc.records.read(iter(rows)).validate(schema, options=lc.ValidationOptions(max_errors=cap, summarize=True)),
        lc.json.read(json_source).validate(schema, options=lc.ValidationOptions(max_errors=cap)),
        lc.records.read(rows).normalize(
            schema, coerce=True, names="alias", options=lc.ValidationOptions(max_errors=cap)
        )[0],
        lc.json.read(json_source).normalize(
            schema, coerce=True, names="alias", options=lc.ValidationOptions(max_errors=cap)
        )[0],
    ):
        assert report.rows_examined == len(rows)
        assert report.error_count == len(expected)
        assert report.truncated == (len(expected) > cap)
        assert details(report) == expected[:cap]
        if report.failure_summary is not None:
            assert sum(entry.count for entry in report.failure_summary) == len(expected)
        assert pickle.loads(pickle.dumps(report)) == report


@pytest.mark.parametrize("cap", [0, 1, 100, 1025])
def test_arrow_slices_batches_summaries_and_offsets(cap):
    pa = pytest.importorskip("pyarrow")
    schema = Order.compile(predicates=ORDERS)
    rows = order_fixture()
    record_schema = pa.schema([
        ("limit", pa.int64()), ("requested", pa.int64()),
        ("products", pa.list_(pa.struct([
            ("qty.ordered", pa.int64()), ("shipped", pa.int64()), ("price", pa.int64()),
        ]))),
    ])
    batch = pa.RecordBatch.from_pylist([rows[0], *rows, rows[-1]], schema=record_schema)
    for workers in (1, 4):
        stream = pa.RecordBatchReader.from_batches(record_schema, [
            batch.slice(0, 0), batch.slice(1, 22), batch.slice(23, len(rows) - 22),
        ])
        report = lc.arrow.read(stream, workers=workers).validate(
            schema, options=lc.ValidationOptions(max_errors=cap, summarize=True)
        )
        expected = list(order_oracle(rows))
        assert details(report) == expected[:cap]
        assert report.rows_examined == len(rows)
        assert report.error_count == len(expected)
        assert sum(entry.count for entry in report.failure_summary) == len(expected)


def test_flat_arrow_report_prefix_parallel_and_large_caps():
    pa = pytest.importorskip("pyarrow")

    class Quantities(lca.Model):
        a: Annotated[int, lc.Ge(1)]
        b: int

    schema = Quantities.compile(predicates=(
        lc.RowPredicate("upper", compare("a", ">", "b")),
        lc.RowPredicate("equal", compare("a", "==", "b")),
    ))
    count = 100_000
    batch = pa.record_batch([pa.array([0] * count), pa.array([1] * count)], names=["a", "b"])
    for cap, workers in [(0, 4), (3, 4), (100, 4), (1500, 4), (1500, 1)]:
        stream = pa.RecordBatchReader.from_batches(batch.schema, [batch.slice(0, 50_000), batch.slice(50_000)])
        estimate = lc.arrow.read(None, workers=workers).estimate_workspace(
            schema, options=lc.ValidationOptions(max_errors=cap, summarize=True)
        )
        report = lc.arrow.read(stream, workers=workers).validate(
            schema,
            options=lc.ValidationOptions(
                max_errors=cap, summarize=True, max_workspace_bytes=estimate.required_bytes
            ),
        )
        assert report.error_count == count * 3
        assert report.workspace.managed_bytes == estimate.required_bytes
        assert details(report) == [
            (i, ("a",) if rule is None else (), code, rule)
            for i in range(cap // 3 + 1)
            for code, rule in [("predicate_failed", "upper"), ("predicate_failed", "equal"), ("lower_bound", None)]
        ][:cap]
        assert [(item.field_index, item.code, item.count) for item in report.failure_summary] == [
            (0, "lower_bound", count), (None, "predicate_failed", 2 * count),
        ]


def test_compound_truth_and_unavailable():
    class Values(lca.Model):
        left: Annotated[int, lc.Ge(0)]
        right: int
        optional: int | None

    false = compare("left", ">", "right")
    true = lc.Not(false)
    unknown = compare("right", "==", "optional")
    rules = (
        lc.RowPredicate("all", lc.AllOf(false, unknown), on_null="fail"),
        lc.RowPredicate("any", lc.AnyOf(true, unknown), on_null="fail"),
        lc.RowPredicate("not", lc.Not(unknown), on_null="fail"),
    )
    schema = Values.compile(predicates=rules)
    row = {"left": -1, "right": 2, "optional": None}
    reports = [lc.records.read_one(row).validate(schema), lc.json.read(json.dumps([row]).encode()).validate(schema)]
    for report in reports:
        assert [(e.code, e.rule_id) for e in report.errors] == [
            ("predicate_failed", "all"), ("predicate_null", "not"), ("lower_bound", None),
        ]
    for invalid, code in [
        ({"left": -1, "right": 2}, "missing_field"),
        (row | {"optional": False}, "type_mismatch"),
        (row | {"optional": "bad"}, "invalid_token"),
    ]:
        report = lc.records.read_one(invalid).validate(schema, coerce=True)
        assert [(e.code, e.rule_id) for e in report.errors] == [("lower_bound", None), (code, None)]


def test_item_scope_through_nullable_struct():
    class Container(lca.Model):
        items: list[Product]

    class Model(lca.Model):
        primary: Container | None
        other: list[Product]

    rule = lc.ItemPredicate("primary", lc.FieldRef("primary", "items"), compare("shipped", "==", "ordered"))
    schema = Model.compile(predicates=(rule,))
    item = {"qty.ordered": 3, "shipped": 2, "price": 0}
    data = [{"primary": None, "other": [item, item]}, {"primary": {"items": [item]}, "other": []}]
    expected = [(1, ("primary", "items", 0), "predicate_failed", "primary")]
    assert details(lc.records.read(data).validate(schema)) == expected
    assert details(lc.json.read(json.dumps(data).encode()).validate(schema)) == expected
    nullable = lc.RowPredicate("parent", lc.Compare(
        lc.FieldRef("primary", "items", "shipped"), "==", lc.FieldRef("other", "shipped")), on_null="fail")
    with pytest.raises(lc.SchemaError):
        Model.compile(predicates=(nullable,))


@pytest.mark.parametrize("shipped, finding", [("2", None), ("3", "predicate_failed"), ("bad", "invalid_token")])
def test_explicit_conversion(shipped, finding):
    pa = pytest.importorskip("pyarrow")

    class Quantities(lca.Model):
        ordered: int
        shipped: int

    schema = Quantities.compile(predicates=(lc.RowPredicate("limit", compare("shipped", "<=", "ordered")),))
    rows = [{"ordered": 2, "shipped": shipped}]
    as_json = json.dumps(rows).encode()
    batch = pa.record_batch([pa.array([2]), pa.array([shipped])], names=["ordered", "shipped"])
    mapping = {"shipped": lc.Utf8}
    for report, normalized in (
        lc.records.read(rows).normalize(schema, coerce=True, names='alias'),
        lc.json.read(as_json).normalize(schema, coerce=True, names='alias'),
        lc.arrow.read(batch, text_sources=mapping, max_batches=1).normalize(schema, coerce=True, names='alias'),
    ):
        assert [e.code for e in report.errors] == ([finding] if finding else [])
        assert (normalized is None) == (finding is not None)
        if normalized is not None:
            if type(normalized) is list:
                assert normalized == [{"ordered": 2, "shipped": 2}]
                assert lc.records.read(normalized).validate(schema).valid
            else:
                assert normalized.to_pylist() == [{"ordered": 2, "shipped": 2}]
                assert lc.arrow.read(normalized).validate(schema).valid
    assert lc.records.read(rows).validate(schema).errors[0].code == "type_mismatch"
    assert lc.json.read(as_json).validate(schema).errors[0].code == "type_mismatch"
    with pytest.raises(lc.SchemaMismatchError):
        lc.arrow.read(batch).validate(schema).raise_for_errors()
    report = lc.arrow.read(batch, text_sources=mapping).validate(
        schema, coerce=True, options=lc.ValidationOptions(max_errors=0)
    )
    assert details(report) == [] and report.error_count == bool(finding)


def test_exact_operands_use_canonical_storage_not_python_context():
    pa = pytest.importorskip("pyarrow")

    class Model(lca.Model):
        a: Annotated[Decimal, lca.Decimal256(76, 2), lc.Ge(lc.Coefficient(0))]
        b: Annotated[Decimal, lca.Decimal256(76, 2)]
        c: Annotated[datetime, lc.Timestamp("ns", timezone="UTC")]
        d: Annotated[datetime, lc.Timestamp("ns", timezone="UTC")]

    schema = Model.compile(predicates=(
        lc.RowPredicate("money", compare("a", ">", "b")),
        lc.RowPredicate("time", compare("c", ">", "d")),
    ))
    amount = "-" + "9" * 74 + ".99"
    original = [{"a": amount, "b": "0.00", "c": "1970-01-01T00:00:00Z", "d": "1970-01-01T00:00:00Z"}]
    expected = ["predicate_failed", "predicate_failed", "lower_bound"]
    with localcontext() as context:
        context.prec = 1
        canonical = [{"a": Decimal(amount), "b": Decimal("0.00"),
                      "c": datetime(1970, 1, 1, tzinfo=UTC),
                      "d": datetime(1970, 1, 1, tzinfo=UTC)}]
        assert [issue.code for issue in lc.records.read(canonical).validate(schema).errors] == expected
        assert [issue.code for issue in lc.records.read(original).validate(schema, coerce=True).errors] == expected
        assert [
            issue.code for issue in lc.json.read(json.dumps(original).encode()).validate(schema, coerce=True).errors
        ] == expected
    time_type = pa.timestamp("ns", tz="UTC")
    decimals = [pa.array([canonical[0][name]], type=pa.decimal256(76, 2)) for name in ("a", "b")]
    batch = pa.record_batch([*decimals, pa.array([-1]).cast(time_type), pa.array([0]).cast(time_type)],
                            names=["a", "b", "c", "d"])
    assert [issue.code for issue in lc.arrow.read(batch).validate(schema).errors] == expected


def test_json_escaped_text_suppresses_invalid_operand_and_keeps_parsing():
    class Model(lca.Model):
        a: str
        b: str

    schema = Model.compile(predicates=(lc.RowPredicate("eq", compare("a", "==", "b")),))
    equal = b'[{"b":"\\ud83d\\ude00\\u00e9","a":"' + "😀é".encode() + b'"}]'
    assert lc.json.read(equal).validate(schema).valid
    assert lc.json.read(b'[{"a":"\\ud800","b":"x"}]').validate(schema).error_count == 1
    assert [e.code for e in lc.json.read(b'[{"a":"\\u00e9","b":"e\\u0301"}]').validate(schema).errors] == [
        "predicate_failed"
    ]
    with pytest.raises(lc.JsonDocumentError):
        lc.json.read(b'[{"a":"x","b":"y"},{"a":"z","a":"z","b":"z"}]').normalize(
            schema, coerce=True, names="alias", options=lc.ValidationOptions(max_errors=0)
        )


def test_compile_limits_and_cache_isolation():
    class Model(lca.Model):
        a: lc.UInt64
        b: lc.UInt64
        signed: lc.Int64

    plain = Model.compile()
    atom = compare("a", "==", "b")
    good = lc.RowPredicate("good", atom)
    different = Model.compile(predicates=(good,))
    assert Model.compile() is plain and plain is not different
    expr = atom
    for _ in range(15):
        expr = lc.Not(expr)
    assert Model.compile(predicates=(lc.RowPredicate("depth", expr),))
    assert Model.compile(predicates=(lc.RowPredicate("nodes", lc.AllOf(*([atom] * 1023))),))
    assert Model.compile(predicates=tuple(lc.RowPredicate(f"r_{i}", atom) for i in range(128)))
    for bad in (
        (good, good),
        (lc.RowPredicate("bad id", atom),),
        (lc.RowPredicate("bad", atom, on_null="unknown"),),
        (lc.RowPredicate("bad", compare("a", "<", "signed")),),
        (lc.RowPredicate("bad", compare("a", "<", "missing")),),
        (lc.RowPredicate("bad", lc.Not(expr)),),
        (lc.RowPredicate("bad", lc.AllOf(*([atom] * 1024))),),
        tuple(lc.RowPredicate(f"r_{i}", atom) for i in range(129)),
        [good],
    ):
        with pytest.raises(lc.SchemaError):
            Model.compile(predicates=bad)


def test_exact_workspace_budgets_and_preflight():
    pa = pytest.importorskip("pyarrow")
    schema = Order.compile(predicates=ORDERS)
    record = {"limit": 5, "requested": 4, "products": []}
    arrow_schema = pa.schema([
        ("limit", pa.int64()), ("requested", pa.int64()),
        ("products", pa.list_(pa.struct([
            ("qty.ordered", pa.int64()), ("shipped", pa.int64()), ("price", pa.int64()),
        ]))),
    ])
    batch = pa.RecordBatch.from_pylist([record], schema=arrow_schema)

    class Untouched:
        def __iter__(self):
            raise AssertionError("iterated before budgeting")

        def __arrow_c_array__(self):
            raise AssertionError("exported before budgeting")

    cases = [
        ("rows", lc.records.read, [record], Untouched()),
        ("json", lc.json.read, json.dumps([record]).encode(), b"invalid"),
        ("arrow", lc.arrow.read, batch, Untouched()),
    ]
    for mode, run, data, sentinel in cases:
        for cap in (0, 100):
            estimate = run(data).estimate_workspace(schema, options=lc.ValidationOptions(max_errors=cap))
            report = run(data).validate(
                schema,
                options=lc.ValidationOptions(max_errors=cap, max_workspace_bytes=estimate.required_bytes),
            )
            assert report.valid
            assert report.workspace.managed_bytes == estimate.required_bytes
            assert sum(size for _, size in report.workspace.categories) == report.workspace.managed_bytes
            assert dict(report.workspace.categories)["predicates"] > 0
            with pytest.raises(lc.MemoryBudgetError) as error:
                run(sentinel).validate(
                    schema,
                    options=lc.ValidationOptions(
                        max_errors=cap, max_workspace_bytes=estimate.required_bytes - 1
                    ),
                )
            assert error.value.required_bytes == estimate.required_bytes


def test_nested_arrow_predicate_and_late_storage_failure_release():
    pa = pytest.importorskip("pyarrow")
    from test_phase_04_ffi import TrackedArray, TrackedStream, child, replace

    class Leaves(lca.Model):
        shipped: int
        qty: int

    class Batch(lca.Model):
        items: list[Leaves]

    schema = Batch.compile(predicates=(
        lc.ItemPredicate("limit", lc.FieldRef("items"), compare("shipped", "<=", "qty")),
    ))
    physical = pa.schema([("items", pa.list_(pa.struct([("shipped", pa.int64()), ("qty", pa.int64())])))])
    batch = pa.RecordBatch.from_pylist([{"items": [{"shipped": 2, "qty": 1}]}], schema=physical)
    array = TrackedArray(batch)
    report = lc.arrow.read(array).validate(schema)
    assert details(report) == [(0, ("items", 0), "predicate_failed", "limit")]
    assert array.released == {"schema": 1, "batch": 1}

    def short_child(root):
        return replace(child(child(root, 0), 0), "length", 0)

    stream = TrackedStream([batch, batch], patch_batch=short_child, bad_batch=2)
    with pytest.raises(lc.UnsupportedInputError):
        lc.arrow.read(stream).validate(schema, options=lc.ValidationOptions(max_errors=0))
    assert stream.released == {"stream": 1, "schema": 1, "batch": 2}


def test_arrow_text_late_predicate_discards_shared_batches():
    pa = pytest.importorskip("pyarrow")
    from test_phase_04_ffi import TrackedStream

    class Model(lca.Model):
        a: int
        b: int

    schema = Model.compile(predicates=(lc.RowPredicate("eq", compare("a", "==", "b")),))
    first = pa.record_batch([pa.array([1]), pa.array(["1"])], names=["a", "b"])
    last = pa.record_batch([pa.array([1]), pa.array(["2"])], names=["a", "b"])
    source = TrackedStream([first, last])
    report, result = lc.arrow.read(source, text_sources={"b": lc.Utf8}, max_batches=2).normalize(
        schema, coerce=True, names="alias", options=lc.ValidationOptions(max_errors=1)
    )
    assert result is None
    assert details(report) == [(1, (), "predicate_failed", "eq")]
    assert source.released == {"stream": 1, "schema": 1, "batch": 2}


def test_float_signed_zero_and_invalid_operand_parity():
    pa = pytest.importorskip("pyarrow")

    class Model(lca.Model):
        a: lc.Float32 | None
        b: lc.Float32 | None

    schema = Model.compile(predicates=(
        lc.RowPredicate("eq", compare("a", "==", "b"), on_null="fail"),
        lc.RowPredicate("ne", compare("a", "!=", "b"), on_null="fail"),
    ))
    rows = [(0.0, -0.0), (None, None), (float("inf"), None)]
    fields = ["a", "b"]
    batch = pa.record_batch([pa.array(values, type=pa.float32()) for values in zip(*rows)], names=fields)
    expected = [
        (0, (), "predicate_failed", "ne"),
        (1, (), "predicate_null", "eq"),
        (1, (), "predicate_null", "ne"),
        (2, ("a",), "non_finite", None),
    ]
    assert details(lc.arrow.read(batch).validate(schema)) == expected
    assert details(lc.records.read([dict(zip(fields, row)) for row in rows]).validate(schema)) == expected


def test_flat_predicate_keeps_json_cache_option_and_encoding_boundaries():
    class Model(lca.Model):
        a: int
        b: int

    schema = Model.compile(predicates=(lc.RowPredicate("same", compare("a", "==", "b")),))
    # In 0.13 large_string_cache is a JSON reader setting; flat output ignores it.
    assert lc.json.read(b'[]', large_string_cache=True).normalize(schema, coerce=True, names='alias')[0].valid

    class WithDictionary(lca.Model):
        a: int
        b: int
        extra: Annotated[int, lca.Dictionary(lc.Int16)]

    with pytest.raises(lc.SchemaError, match="unencoded"):
        WithDictionary.compile(predicates=(lc.RowPredicate("bad", compare("a", "==", "extra")),))
    compiled = WithDictionary.compile(predicates=(lc.RowPredicate("same", compare("a", "==", "b")),))
    assert lc.records.read_one({'a': 1, 'b': 1, 'extra': 2}).validate(compiled).valid
    assert lc.json.read(b'[]').validate(compiled).unsupported.feature == "encoded_json_field"
    pa = pytest.importorskip("pyarrow")
    extra = pa.DictionaryArray.from_arrays(pa.array([0], type=pa.int16()), pa.array([2]))
    batch = pa.record_batch([pa.array([1]), pa.array([2]), extra], names=["a", "b", "extra"])
    assert details(lc.arrow.read(batch).validate(compiled)) == [(0, (), "predicate_failed", "same")]


@pytest.mark.parametrize(
    ("descriptor", "physical", "outside_domain"),
    [
        (lc.Int8, "int8", -129),
        (lc.Int16, "int16", 2**15),
        (lc.Int32, "int32", 2**31),
        (lc.UInt8, "uint8", 2**8),
        (lc.UInt16, "uint16", 2**16),
        (lc.UInt32, "uint32", 2**32),
    ],
)
def test_arrow_text_checks_target_width_before_predicates(descriptor, physical, outside_domain):
    pa = pytest.importorskip("pyarrow")

    class Model(lca.Model):
        a: Annotated[descriptor, lc.Ge(1)]
        b: descriptor | None

    schema = Model.compile(predicates=(lc.RowPredicate(
        "equal", compare("a", "==", "b"), on_null="fail",
    ),))
    rows = [
        {"a": str(outside_domain), "b": 1},
        {"a": str(outside_domain), "b": None},
        {"a": "0", "b": 1},
        {"a": "1", "b": None},
    ]
    expected = [
        (0, ("a",), "out_of_range", None),
        (1, ("a",), "out_of_range", None),
        (2, (), "predicate_failed", "equal"),
        (2, ("a",), "lower_bound", None),
        (3, (), "predicate_null", "equal"),
    ]
    batch = pa.record_batch(
        [pa.array([row["a"] for row in rows]), pa.array([row["b"] for row in rows], type=pa.type_for_alias(physical))],
        names=["a", "b"],
    )
    source = json.dumps(rows).encode()
    mapping = {"a": lc.Utf8}
    for cap in (0, 1, 2, 100):
        arrow_out, output = lc.arrow.read(batch, text_sources=mapping, max_batches=1).normalize(
            schema, coerce=True, names="alias", options=lc.ValidationOptions(max_errors=cap, summarize=True)
        )
        python_out, py_rows = lc.records.read(rows).normalize(
            schema, coerce=True, names="alias", options=lc.ValidationOptions(max_errors=cap, summarize=True)
        )
        json_out, json_rows = lc.json.read(source).normalize(
            schema, coerce=True, names="alias", options=lc.ValidationOptions(max_errors=cap)
        )
        assert output is py_rows is json_rows is None
        for report in (
            lc.arrow.read(batch, text_sources=mapping).validate(
                schema, coerce=True, options=lc.ValidationOptions(max_errors=cap, summarize=True)
            ),
            lc.records.read(rows).validate(
                schema, coerce=True, options=lc.ValidationOptions(max_errors=cap, summarize=True)
            ),
            lc.json.read(source).validate(schema, coerce=True, options=lc.ValidationOptions(max_errors=cap)),
            arrow_out,
            python_out,
            json_out,
        ):
            assert report.error_count == len(expected)
            assert report.truncated == (cap < len(expected))
            assert details(report) == expected[:cap]
            if report.failure_summary is not None:
                assert [(e.field_index, e.code, e.count) for e in report.failure_summary] == [
                    (0, "lower_bound", 1), (0, "out_of_range", 2),
                    (None, "predicate_failed", 1), (None, "predicate_null", 1),
                ]


def test_shared_operands_at_nullable_paths_are_isolated_by_scope():
    class Quantities(lca.Model):
        ordered: Annotated[int, lc.Alias("qty.ordered")]
        shipped: Annotated[int, lc.Ge(0)]

    class Product(lca.Model):
        quantity: Quantities | None

    class Model(lca.Model):
        header: Quantities | None
        products: Annotated[list[Product], lc.MaxLength(2)]
        backup: list[Product]

    def expression(parent):
        ordered = lc.FieldRef(parent, "ordered")
        shipped = lc.FieldRef(parent, "shipped")
        atom = lc.Compare(shipped, "<=", ordered)
        return lc.AllOf(*([atom] * 128))

    item_expression = expression("quantity")
    schema = Model.compile(predicates=(
        lc.RowPredicate("header", expression("header"), on_null="fail"),
        lc.ItemPredicate("primary", lc.FieldRef("products"), item_expression, on_null="fail"),
        lc.ItemPredicate("backup", lc.FieldRef("backup"), item_expression, on_null="fail"),
    ))
    extra = {str(i): 0 for i in range(2048)}
    invalid = {"quantity": extra | {"shipped": "-1", "qty.ordered": -2}}
    shared = {"quantity": {"shipped": "2", "qty.ordered": 1}}
    rows = [
        {"backup": [shared], "products": [invalid, {"quantity": None}, {"quantity": {"shipped": 2}}],
         "header": None},
        {"products": [{"quantity": None}], "header": {"shipped": 2, "qty.ordered": 1}, "backup": []},
        {"header": {}, "backup": [], "products": [shared]},
    ]
    expected = [
        (0, (), "predicate_null", "header"),
        (0, ("products",), "max_length", None),
        (0, ("products", 0), "predicate_failed", "primary"),
        (0, ("products", 0, "quantity", "shipped"), "lower_bound", None),
        *((0, ("products", 0, "quantity"), "extra_field", None) for key in extra),
        (0, ("products", 1), "predicate_null", "primary"),
        (0, ("products", 2, "quantity", "ordered"), "missing_field", None),
        (0, ("backup", 0), "predicate_failed", "backup"),
        (1, (), "predicate_failed", "header"),
        (1, ("products", 0), "predicate_null", "primary"),
        (2, ("header", "ordered"), "missing_field", None),
        (2, ("header", "shipped"), "missing_field", None),
        (2, ("products", 0), "predicate_failed", "primary"),
    ]
    source = json.dumps(rows).encode()
    for cap in (0, 1, 4, 2100):
        py_report, py_output = lc.records.read(rows).normalize(
            schema, coerce=True, names="alias", options=lc.ValidationOptions(max_errors=cap)
        )
        json_report, json_output = lc.json.read(source).normalize(
            schema, coerce=True, names="alias", options=lc.ValidationOptions(max_errors=cap)
        )
        assert py_output is json_output is None
        for report in (py_report, json_report):
            assert report.error_count == len(expected)
            assert details(report) == expected[:cap]
            assert [e.source_name for e in report.errors if e.code == "extra_field"] == list(extra)[:max(0, cap - 4)]


def test_wide_json_captures_only_declared_operands_in_schema_order():
    fields = {f"f{i}": int for i in range(2048)}
    model = type("Wide", (lca.Model,), {"__annotations__": fields})
    comparisons = [compare(f"f{i}", "==", f"f{i + 1}") for i in range(0, 2046, 2)]
    schema = model.compile(predicates=(lc.RowPredicate("pairs", lc.AllOf(*comparisons)),))
    valid = dict.fromkeys(fields, 1)
    false = dict(reversed(list((valid | {"f2045": 2}).items())))
    missing = {name: value for name, value in false.items() if name != "f0"}
    source = json.dumps([valid, false, missing, valid]).encode()
    expected = [(1, (), "predicate_failed", "pairs"), (2, ("f0",), "missing_field", None)]
    for cap in (0, 1, 2):
        estimate = lc.json.read(b"[]").estimate_workspace(schema, options=lc.ValidationOptions(max_errors=cap))
        report = lc.json.read(source).validate(
            schema, options=lc.ValidationOptions(max_errors=cap, max_workspace_bytes=estimate.required_bytes)
        )
        assert report.rows_examined == 4
        assert report.workspace.managed_bytes == estimate.required_bytes
        assert report.error_count == 2
        assert details(report) == expected[:cap]


def test_large_predicate_prefix_preserves_previous_rows_and_descendant_order():
    class Model(lca.Model):
        a: int
        b: int
        lead: Annotated[int, lc.Ge(0)]
        items: list[Annotated[int, lc.Ge(0)]]

    atom = compare("a", "==", "b")
    rule_ids = [f"same_{i}" for i in range(128)]
    schema = Model.compile(predicates=tuple(lc.RowPredicate(name, atom) for name in rule_ids))
    descendants = 50_000
    rows = [
        {"a": 1, "b": 1, "lead": -1, "items": []},
        {"a": 1, "b": 2, "lead": 0, "items": [-1] * descendants},
    ]
    source = json.dumps(rows).encode()
    expected = [
        (0, ("lead",), "lower_bound", None),
        *((1, (), "predicate_failed", name) for name in rule_ids),
        *((1, ("items", i), "lower_bound", None) for i in range(descendants)),
    ]
    for cap in (0, 1, 100, 129, 50_000, len(expected) + 1):
        for mode, call, data, options in (
            ("rows", lc.records.read, rows, {"summarize": True}),
            ("json", lc.json.read, source, {}),
        ):
            estimate = call(data).estimate_workspace(
                schema, options=lc.ValidationOptions(max_errors=cap, summarize=options.get("summarize", False))
            )
            report = call(data).validate(
                schema,
                options=lc.ValidationOptions(
                    max_errors=cap, max_workspace_bytes=estimate.required_bytes, **options
                ),
            )
            assert report.workspace.managed_bytes == estimate.required_bytes
            assert report.error_count == len(expected)
            assert report.truncated == (cap < len(expected))
            assert details(report) == expected[:cap]
            if report.failure_summary is not None:
                assert [(entry.field_index, entry.code, entry.count) for entry in report.failure_summary] == [
                    (2, "lower_bound", 1),
                    (3, "lower_bound", descendants),
                    (None, "predicate_failed", len(rule_ids)),
                ]


def test_flat_predicate_metadata_accounts_for_host_tree():
    from licanius_records._provider import _plan

    def prepared_bytes(width):
        model = type(
            "Wide",
            (lca.Model,),
            {"__annotations__": {f"f{i}": int for i in range(width)}},
        )
        assert _plan(model.compile()._wire('direct').description, None).prepared_predicate_bytes == 0
        schema = model.compile(predicates=(lc.RowPredicate("eq", compare("f0", "==", "f1")),))
        return _plan(schema._wire('direct').description, None).prepared_predicate_bytes

    narrow = prepared_bytes(2)
    assert narrow > 0
    added_name_bytes = sum(len(f"f{i}") for i in range(2, 256))
    assert prepared_bytes(256) - narrow >= added_name_bytes
