"""Independent prefix and ownership checks for the single-pass reader kernels."""

import json
import math
from typing import Annotated
from unittest.mock import patch

import licanius as lc
import pytest
from hypothesis import example, given, strategies as st
from licanius_api import _routes


class Product(lc.ValidationModel):
    quantity: Annotated[int, lc.Ge(1)]


class Measurement(lc.ValidationModel):
    reading: float


class Order(lc.ValidationModel):
    products: list[Product]


class Shipment(lc.ValidationModel, extra="ignore"):
    products: Annotated[list[Product], lc.Alias("p", accept=("items",))]
    tail: Annotated[int, lc.Ge(1)]


@given(st.lists(st.integers(-1, 2), max_size=32), st.integers(0, 35))
@example([0, 1, 1, 1], 1)
def test_singleton_nested_records(values, cap):
    row = {"products": [{"quantity": value} for value in values]}
    reader = lc.records.read([row, row])
    options = lc.ValidationOptions(max_errors=cap)
    expected = [(r, ("products", i, "quantity")) for r in (0, 1) for i, v in enumerate(values) if v < 1]
    report = reader.validate(Order, options=options)
    assert report.error_count == len(expected)
    assert [(issue.row, issue.path) for issue in report.errors] == expected[:cap]
    assert all(issue.message == "Value must be at least 1." for issue in report.errors)
    assert len({id(issue._description) for issue in report.errors}) <= 1
    assert reader.normalize(Order, options=options)[0].errors == report.errors


@given(st.permutations(("p", "tail", "items", "skip")), st.integers(0, 8), st.booleans())
@example(["p", "tail", "skip", "items"], 2, False)
def test_late_conflict_releases_the_provisional_prefix(keys, cap, coerce):
    row = {key: ([{"quantity": 0}] * 100 if key in ("items", "p") else 0) for key in keys}
    source = json.dumps([row] * 3).encode()
    reader = lc.json.read(source)
    opts = lc.ValidationOptions(max_errors=cap)
    second = [key for key in keys if key in ("p", "items")][1]
    expected = [(r, name, code, spelling) for r in range(3) for name, code, spelling in (
        ("products", "duplicate_field", second), ("tail", "lower_bound", None),
    )]
    for operation in ("validate", "normalize"):
        required = reader.estimate_workspace(Shipment, operation=operation, coerce=coerce, options=opts).required_bytes
        with patch.object(_routes, "_call", wraps=_routes._call) as execute:
            result = getattr(reader, operation)(Shipment, options=opts, coerce=coerce)
        assert execute.call_count == 1 and execute.call_args.args[1] is source
        report, output = result if operation == "normalize" else (result, None)
        assert output is None and report.error_count == len(expected)
        assert [(e.row, e.field, e.code, e.source_name) for e in report.errors] == expected[:cap]
        assert report.workspace.managed_bytes == required
        with pytest.raises(lc.MemoryBudgetError):
            getattr(reader, operation)(Shipment, coerce=coerce, options=lc.ValidationOptions(
                max_errors=cap, max_workspace_bytes=required - 1,
            ))


@given(st.integers(0, 20), st.booleans(), st.booleans())
@example(1, False, True)
def test_json_overflow_still_finishes_validation(rows, coerce, nested):
    valid = {"products": [{"quantity": 1}]} if nested else {"quantity": 1}
    invalid = {"products": [{"quantity": 0}]} if nested else {"quantity": 0}
    model = Order if nested else Product
    source = json.dumps([valid] * rows + [invalid]).encode()
    with patch.object(_routes, "_call", wraps=_routes._call) as execute:
        report, data = lc.json.read(source).normalize(model, coerce=coerce, max_output_bytes=64)
    assert execute.call_count == 1 and data is None
    assert report.error_count == 1 and report.errors[0].row == rows
    with pytest.raises(lc.JsonDocumentError):
        lc.json.read(source + b"!").normalize(model, coerce=coerce, max_output_bytes=64)


@pytest.mark.parametrize("cap", [0, 1, 2, 3])
@pytest.mark.parametrize("summarize", [False, True])
def test_arrow_schema_diagnostics_match_validation(cap, summarize):
    pa = pytest.importorskip("pyarrow")
    batch = pa.record_batch([pa.array(["1"])], names=["quantity"])
    reader = lc.arrow.read(batch)
    options = lc.ValidationOptions(max_errors=cap, summarize=summarize)
    metadata = reader.check_schema(Product, batch.schema, options=options)
    data = reader.validate(Product, options=options)
    assert metadata.error_count == data.error_count == 1
    assert metadata.errors == data.errors
    assert [(e.code, e.path, e.expected_type, e.actual_type) for e in metadata.errors] == [
        ("physical_type", ("quantity",), "Int64", "Utf8"),
    ][:cap]
    summary = (lc.FailureCount(0, "quantity", "physical_type", 1),) if summarize else None
    assert metadata.failure_summary == data.failure_summary == summary


@given(st.permutations(("p", "tail", "ignored")), st.sampled_from(("python", "alias")))
@example(["tail", "p", "ignored"], "python")
def test_unordered_json_output_follows_model_order(keys, names):
    row = {key: [{"quantity": 1}] if key == "p" else 1 for key in keys}
    report, data = lc.json.read(json.dumps([row]).encode()).normalize(Shipment, names=names)
    assert report.valid and list(data[0]) == ["p" if names == "alias" else "products", "tail"]


@given(st.integers(-10, 10), st.text(alphabet="abcd", min_size=1, max_size=10))
@example(0, "suffix")
def test_arrow_schema_identity_never_caches_values_or_truncated_names(value, suffix):
    import gc
    import weakref

    pa = pytest.importorskip("pyarrow")
    batch = pa.record_batch([pa.array([value])], names=["quantity"])
    ref = weakref.ref(batch.schema)
    with patch.object(_routes, "_arrow_probe", wraps=_routes._arrow_probe) as probe:
        for _ in range(2):
            assert lc.arrow.read(batch).validate(Product).valid == (value >= 1)
        assert probe.call_count == 1
    other = pa.record_batch([pa.array([1 - value])], schema=batch.schema)
    assert lc.arrow.read(other).validate(Product).valid == (value < 1)
    del other, batch
    gc.collect()
    assert ref() is None
    invalid = pa.record_batch([pa.array([1])], names=["quantity\0" + suffix])
    for _ in range(2):
        with pytest.raises(lc.UnsupportedInputError):
            lc.arrow.read(invalid).validate(Product)


@given(st.integers(1, 1000), st.integers(0, 8))
@example(123, 8)
def test_descriptions_only_expose_permitted_parameters(limit, cap):
    class Row(lc.ValidationModel):
        a: Annotated[int, lc.Ge(limit)]
        b: Annotated[int, lc.Ge(limit)]
        c: Annotated[float, lc.Ge(float(limit))]
        hidden: Annotated[int, lc.Range(limit, limit)]
        text: Annotated[str, lc.ExactByteLength(limit)]
        interval: Annotated[lc.DayTimeInterval, lc.Component("days", lc.Ge(limit))]

    row = dict(a=0, b=0, c=0.0, hidden=0, text="", interval=lc.DayTimeInterval(0, 0))
    report = lc.records.read([row]).validate(Row, options=lc.ValidationOptions(max_errors=cap))
    assert report.error_count == 6 and len(report.errors) == min(6, cap)
    if cap >= 3:
        a, b, c = report.errors[:3]
        assert a._description is b._description and a._description is not c._description
        assert a.message == b.message == c.message == f"Value must be at least {limit}."
    if cap >= 4:
        assert report.errors[3]._description is None
        assert str(limit) not in report.errors[3].message
    if cap >= 5:
        assert report.errors[4].message == f"UTF-8 length must be exactly {limit} byte{'s' if limit != 1 else ''}."
    if cap >= 6:
        assert report.errors[5].message == f"Value must be at least {limit}."


@given(st.lists(st.one_of(st.none(), st.integers(-9, 9)), min_size=1, max_size=60),
       st.integers(0, 60), st.integers(0, 100), st.booleans())
@example([4, 5, 2, None, -5, -5], 2, 10, True)
def test_adjacent_arrow_views_follow_slices_across_empty_batches(values, split, cap, strict):
    pa = pytest.importorskip("pyarrow")

    class Row(lc.ValidationModel):
        qty: int | None

    field = lc.FieldRef("qty")
    schema = Row.compile(dataset_rules=(
        lc.Monotonic("ordered", field, strict=strict, on_null="fail"),
        lc.SequenceStep("step", field, step=1, on_null="fail"),
    ))
    array = pa.array([99, *values, 99], type=pa.int64()).slice(1, len(values))
    cut = min(len(values), split)
    chunks = [array.slice(0, cut), array.slice(cut, 0), array.slice(cut)]
    batches = [pa.record_batch([chunk], names=["qty"]) for chunk in chunks]
    stream = pa.RecordBatchReader.from_batches(batches[0].schema, batches)
    report = lc.arrow.read(stream).validate(schema, options=lc.ValidationOptions(max_errors=cap))
    expected = []
    previous = None
    for row, value in enumerate(values):
        if value is None:
            expected.extend((row, "dataset_null", rule) for rule in ("ordered", "step"))
        elif previous is not None:
            if value < previous or (strict and value == previous):
                expected.append((row, "not_monotonic", "ordered"))
            if value - previous != 1:
                expected.append((row, "sequence_step", "step"))
        previous = value
    assert report.rows_examined == len(values) and report.error_count == len(expected)
    assert [(e.row, e.code, e.rule_id) for e in report.errors] == expected[:cap]


class PredicatePair(lc.ValidationModel):
    left: int
    right: int


class PredicateEnvelope(lc.ValidationModel):
    pair: PredicatePair


@given(st.lists(st.tuples(st.integers(-3, 3), st.integers(-3, 3)), max_size=40),
       st.integers(0, 42))
@example([(0, 1), (1, 1), (2, 1)], 1)
def test_ordered_nested_dicts_preserve_predicate_prefix(values, cap):
    schema = PredicateEnvelope.compile(predicates=(
        lc.RowPredicate("equal", lc.Compare(lc.FieldRef("pair", "left"), "==", lc.FieldRef("pair", "right"))),
    ))
    expected = [i for i, (left, right) in enumerate(values) if left != right]
    options = lc.ValidationOptions(max_errors=cap)
    for keys in (("left", "right"), ("right", "left")):
        rows = [{"pair": dict(zip(keys, (left, right) if keys[0] == "left" else (right, left)))}
                for left, right in values]
        reader = lc.records.read(rows)
        report = reader.validate(schema, options=options)
        assert report.error_count == len(expected)
        assert [(e.row, e.code, e.rule_id) for e in report.errors] == [
            (index, "predicate_failed", "equal") for index in expected[:cap]
        ]
        assert reader.normalize(schema, options=options)[0].errors == report.errors
        assert all(tuple(row["pair"]) == keys for row in rows)


class BoundedPair(lc.ValidationModel):
    left: Annotated[int, lc.Ge(0)]
    right: Annotated[int, lc.Le(0)]


class BoundedEnvelope(lc.ValidationModel):
    pair: BoundedPair


@given(st.lists(st.tuples(
    st.integers(-2, 2), st.integers(-2, 2),
    st.sampled_from(("ordered", "reversed", "extra", "missing", "invalid_key")),
), min_size=1, max_size=24), st.integers(0, 8), st.booleans())
@example([(-1, 1, "reversed"), (-1, 1, "extra"), (0, 0, "ordered")], 4, False)
def test_nested_pairs_preserve_diagnostics_across_dictionary_layouts(cases, cap, coerce):
    rows, expected = [], []
    for index, (left, right, shape) in enumerate(cases):
        pair = {"right": right, "left": left} if shape == "reversed" else {"left": left, "right": right}
        if shape in {"extra", "missing", "invalid_key"}:
            del pair["right"]
        if shape == "extra":
            pair["unexpected"] = right
        if shape == "invalid_key":
            pair[3] = right
        rows.append({"pair": pair})
        if left < 0:
            expected.append((index, "lower_bound", ("pair", "left")))
        if "right" not in pair:
            expected.append((index, "missing_field", ("pair", "right")))
        elif right > 0:
            expected.append((index, "upper_bound", ("pair", "right")))
        if shape == "extra":
            expected.append((index, "extra_field", ("pair",)))
        if shape == "invalid_key":
            expected.append((index, "invalid_key", ("pair",)))
    snapshots = [tuple(row["pair"].items()) for row in rows]

    reader = lc.records.read(rows)
    options = lc.ValidationOptions(max_errors=cap, summarize=True)
    report = reader.validate(BoundedEnvelope, options=options, coerce=coerce)
    assert report.rows_examined == len(cases) and report.error_count == len(expected)
    assert [(e.row, e.code, e.path) for e in report.errors] == expected[:cap]
    normalized, output = reader.normalize(BoundedEnvelope, options=options, coerce=coerce)
    assert normalized.errors == report.errors and normalized.error_count == len(expected)
    assert (output is None) == bool(expected)
    assert [tuple(row["pair"].items()) for row in rows] == snapshots


@given(st.sampled_from((1023, 1024, 4095, 4096, 8191, 8192, 12289, 16383, 16384,
                        32767, 32768, 65535, 65536, 65537, 131071, 131072, 131073)),
       st.integers(1, 120), st.booleans())
@example(8192, 5, True)
@example(16384, 7, False)
@example(65536, 3, True)
@example(65537, 1, False)
def test_uniform_output_strategies_keep_ownership_and_budget(rows, quantity, coerce):
    original = {"quantity": quantity}
    reader = lc.records.read([original] * rows)
    limit = 64 + rows * (8 + 64 + 48 + len("quantity") + 32)
    report, output = reader.normalize(Product, coerce=coerce, max_output_bytes=limit)
    assert report.valid and report.rows_examined == rows
    assert output == [original] * rows
    assert len(set(map(id, output))) == rows and all(row is not original for row in output)
    # Mutate the tail and interior independently, including positions
    # that can be swapped during private result construction.
    for index in sorted({0, min(1024, rows - 1), rows // 2, rows - 1}):
        output[index]["quantity"] = -index - 1
    assert output[-1] == {"quantity": -rows}
    assert output[0] == {"quantity": -1}
    assert output[1] == original == {"quantity": quantity}
    with pytest.raises(lc.LimitExceededError):
        reader.normalize(Product, coerce=coerce, max_output_bytes=limit - 1)


@given(st.integers(0, 31), st.sampled_from((1024, 16384, 32768, 65536)),
       st.integers(0, 3), st.booleans())
@example(15, 65536, 2, True)
@example(0, 65536, 0, False)
def test_uniform_scan_resumes_at_first_changed_field(offset, boundary, cap, coerce):
    # Vary the first miss across both sides of a signal or group boundary.
    first = boundary - 16 + offset
    count = max(65536, first + 32)
    row = {"quantity": 3}
    source = [row] * count
    source[first] = {"quantity": "4"}
    source[first + 1] = {"quantity": 0}
    source[first + 2] = {"quantity": 3, "other": 0}
    source[-1] = {}
    expected = [(first + 1, "lower_bound"), (first + 2, "extra_field"),
                (count - 1, "missing_field")]
    if not coerce:
        expected.insert(0, (first, "type_mismatch"))
    options = lc.ValidationOptions(max_errors=cap)
    reader = lc.records.read(source)
    report, result = reader.normalize(Product, options=options, coerce=coerce)
    assert result is None and report.rows_examined == count
    assert report.error_count == len(expected)
    assert [(issue.row, issue.code) for issue in report.errors] == expected[:cap]
    assert source[first] == {"quantity": "4"} and row == {"quantity": 3}


@given(st.integers(0, 7), st.integers(0, 8), st.booleans())
@example(0, 4, False)
@example(4, 0, True)
def test_uniform_scan_preserves_signed_zero_across_group_and_tail(tail, offset, coerce):
    # Numeric equality cannot prove that copying the first value is safe.
    count = 16385 + tail
    changed = count - 1 - offset
    original = {"reading": 0.0}
    rows = [original] * count
    rows[changed] = {"reading": -0.0}
    report, result = lc.records.read(rows).normalize(Measurement, coerce=coerce)
    assert report.valid and report.rows_examined == count
    assert len({id(row) for row in result}) == count
    assert [i for i, row in enumerate(result) if math.copysign(1, row["reading"]) < 0] == [changed]
    result[changed].clear()
    assert math.copysign(1, rows[changed]["reading"]) == -1
    assert result[changed - 1] == original == {"reading": 0.0}


@given(st.integers(1024, 16383), st.integers(2, 100), st.booleans())
@example(1024, 2, True)
@example(16383, 9, False)
def test_uniform_copy_resumes_with_changed_value_and_distinct_tail(index, quantity, coerce):
    original = {"quantity": 1}
    rows = [original] * 17409
    rows[index] = {"quantity": str(quantity) if coerce else quantity}
    rows[16384] = {"quantity": quantity + 1}
    reader = lc.records.read(rows)
    exact = 64 + len(rows) * (8 + 64 + 48 + len("quantity") + 32)
    report, result = reader.normalize(Product, coerce=coerce, max_output_bytes=exact)
    assert report.valid and report.rows_examined == len(rows)
    assert len(set(map(id, result))) == len(rows)
    assert result[:index] == [original] * index
    assert result[index] == {"quantity": quantity}
    assert result[index + 1:16384] == [original] * (16383 - index)
    assert result[16384] == {"quantity": quantity + 1}
    assert result[16385:] == [original] * 1024
    result[index].clear()
    assert rows[index] == {"quantity": str(quantity) if coerce else quantity}
    assert result[index - 1] == original == {"quantity": 1}
