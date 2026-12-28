"""Logical occurrence checks using independent Arrow storage and typed paths."""

import json
from typing import Annotated

import pytest

import licanius as lc
import licanius.arrow as arrow

pa = pytest.importorskip("pyarrow")

Positive = Annotated[lc.Int32, lc.Gt(0)]
Qty = Annotated[Positive, arrow.Variant(7, "qty")]
Label = Annotated[lc.Utf8, arrow.Variant(2, "label"), lc.MinLength(1)]
Unique = Annotated[arrow.Map[Positive, Positive], arrow.MapOptions(unique_keys=True)]


def compile_field(annotation):
    return type("Model", (arrow.Model,), {"__annotations__": {"x": annotation}}).compile()


def models(annotation):
    authored = compile_field(annotation)
    encoded = lc.export_contract(authored)
    loaded = lc.load_contract(encoded)
    assert lc.export_contract(loaded) == encoded
    return authored, loaded


def batch(values):
    return pa.record_batch({"x": values})


def sources(values):
    data = batch(values)
    return data, pa.Table.from_batches([data.slice(0, 1), data.slice(0, 0), data.slice(1)])


def details(report):
    return [(e.row, e.path[1:], e.code) for e in report.errors]


def union(dense=True, label=""):
    tags = pa.array([7, 2, 7], pa.int8())
    kwargs = dict(field_names=["qty", "label"], type_codes=[7, 2])
    if dense:
        return pa.UnionArray.from_dense(tags, pa.array([0, 0, 1], pa.int32()),
            [pa.array([2, 0], pa.int32()), pa.array([label], pa.string())], **kwargs)
    return pa.UnionArray.from_sparse(tags,
        [pa.array([2, -1, 0], pa.int32()), pa.array(["", label, ""])], **kwargs)


@pytest.mark.parametrize("layout,array", [
    (arrow.ListView, pa.ListViewArray), (arrow.LargeListView, pa.LargeListViewArray),
])
def test_overlapping_views(layout, array):
    child = pa.array([9, 2, 0, 3, 7, 8], pa.int32()).slice(1)
    data = array.from_arrays([4, 1, 0, 1, 3], [1, 2, 2, 2, 0], child).slice(1)
    for model in models(layout[Positive]):
        for source in sources(data):
            assert arrow.read(source).check_schema(model, source.schema).valid
            result = arrow.read(source, max_logical_visits=6).validate(model)
            assert details(result) == [(r, (i,), "lower_bound") for r, i in enumerate([0, 1, 0])]
    for leaf in (0, 1):
        values = array.from_arrays([0, 1], [2, 2], pa.array([2, leaf, 3], pa.int32()))
        for model in models(layout[Positive]):
            for source in sources(values):
                for cap in (0, 2):
                    options = lc.ValidationOptions(max_errors=cap, summarize=True)
                    with pytest.raises(lc.LimitExceededError) as exc:
                        arrow.read(source, workers=2, max_logical_visits=3).validate(model, options=options)
                    assert exc.value.limit_name == "max_logical_visits"
                    report = arrow.read(source, max_logical_visits=4).validate(model, options=options)
                    assert report.error_count == (0 if leaf else 2)
                    assert details(report) == ([] if leaf else [
                        (0, (1,), "lower_bound"), (1, (0,), "lower_bound"),
                    ][:cap])


@pytest.mark.parametrize("kind,layout", [(pa.list_, list), (pa.large_list, arrow.LargeList)])
def test_ordinary_and_large_list(kind, layout):
    source = batch(pa.array([None, [], [None]], kind(pa.int32())))
    for model in models(layout[Positive] | None):
        assert details(arrow.read(source).validate(model)) == [(2, (0,), "null_not_allowed")]
        with pytest.raises(lc.LimitExceededError):
            arrow.read(source, max_logical_visits=0).validate(model)
        assert arrow.read(source, max_logical_visits=1).validate(model).error_count == 1


def test_fixed_list_lengths_and_layout():
    values = pa.array([[0, None], None, [1, 2]], pa.list_(pa.int32(), 2))
    for model in models(Annotated[list[Positive], arrow.FixedSizeList(2)]):
        for source in sources(values):
            assert details(arrow.read(source).validate(model)) == [
                (0, (0,), "lower_bound"), (0, (1,), "null_not_allowed"), (1, (), "null_not_allowed"),
            ]
        mismatch = arrow.read(batch(pa.array([], pa.list_(pa.int32(), 1)))).validate(model)
        assert mismatch.rows_examined == 0 and mismatch.errors[0].code == "physical_type"
    zero = batch(pa.array([[], []], pa.list_(pa.int32(), 0)))
    model = compile_field(Annotated[list[Positive], arrow.FixedSizeList(0), lc.MinLength(1)])
    assert arrow.read(zero, max_logical_visits=0).validate(model).error_count == 2


def test_map_occurrences_summary_and_workspace():
    data = pa.array([[(0, 1), (0, 0)], [(0, 2)]], pa.map_(pa.int32(), pa.int32()))
    for model in models(Unique):
        assert arrow.read(None).estimate_workspace(model).estimate == "unknown"
        for source in sources(data):
            reader = arrow.read(source, max_logical_visits=3)
            result = reader.validate(model)
            assert details(result) == [
                (0, (0, "key"), "lower_bound"), (0, (1, "key"), "lower_bound"),
                (0, (1, "key"), "duplicate_key"), (0, (1, "value"), "lower_bound"),
                (1, (0, "key"), "lower_bound"),
            ]
            limited = reader.validate(model, options=lc.ValidationOptions(max_errors=0, summarize=True))
            assert not limited.errors
            assert [(g.code, g.count) for g in limited.failure_summary] == [("duplicate_key", 1), ("lower_bound", 4)]
            with pytest.raises(lc.LimitExceededError):
                arrow.read(source, max_logical_visits=2).validate(model)
            size = result.workspace.managed_bytes
            for budget in [size, size - 1]:
                opts = lc.ValidationOptions(max_workspace_bytes=budget)
                if budget == size:
                    assert reader.validate(model, options=opts).error_count == 5
                else:
                    with pytest.raises(lc.MemoryBudgetError):
                        reader.validate(model, options=opts)


@pytest.mark.parametrize("key,kind,keys", [
    (lc.UInt64, pa.uint64(), [0, 2**64 - 1, 2**64 - 1]),
    (str, pa.string(), ["é", "e\u0301", "é"]),
    (arrow.LargeBinary, pa.large_binary(), [b"", b"a\0", b""]),
])
def test_unique_key_domains(key, kind, keys):
    data = pa.array([list(zip(keys, [1, 2, 3]))], pa.map_(kind, pa.int32()))
    for model in models(Annotated[arrow.Map[key, Positive], arrow.MapOptions(unique_keys=True)]):
        assert details(arrow.read(batch(data)).validate(model)) == [(0, (2, "key"), "duplicate_key")]


@pytest.mark.parametrize("dense,layout", [(True, arrow.DenseUnion), (False, arrow.SparseUnion)])
def test_active_child(dense, layout):
    for model in models(layout[Qty, Label]):
        for source in sources(union(dense)):
            assert details(arrow.read(source).validate(model)) == [
                (1, ("label",), "min_length"), (2, ("qty",), "lower_bound"),
            ]
        null = union(dense, None).slice(1, 1)
        assert details(arrow.read(batch(null)).validate(model)) == [(0, ("label",), "null_not_allowed")]
        assert arrow.read(batch(null)).validate(compile_field(layout[Qty, Label] | None)).valid


def test_replayed_dense_union():
    values = pa.ListViewArray.from_arrays([1, 0], [2, 2], union())
    for model in models(arrow.ListView[arrow.DenseUnion[Qty, Label]]):
        for source in sources(values):
            assert details(arrow.read(source, max_logical_visits=8).validate(model)) == [
                (0, (0, "label"), "min_length"), (0, (1, "qty"), "lower_bound"), (1, (1, "label"), "min_length"),
            ]
            with pytest.raises(lc.LimitExceededError):
                arrow.read(source, max_logical_visits=7).validate(model)


@pytest.mark.parametrize("value", [None, True, 0.5, -1, 2**53])
def test_invalid_limit(value):
    with pytest.raises(lc.InvalidOptionError):
        arrow.Settings(max_logical_visits=value)
    with pytest.raises(lc.InvalidOptionError):
        arrow.read(None, max_logical_visits=value)


@pytest.mark.parametrize("bad", [
    arrow.Map[lc.Int32 | None, str], arrow.Map[arrow.Null, str],
    Annotated[arrow.Map[float, str], arrow.MapOptions(unique_keys=True)],
    arrow.DenseUnion[Qty, Qty], arrow.SparseUnion[Qty, Label | None], arrow.DenseUnion[str],
])
def test_bad_declaration(bad):
    with pytest.raises(lc.SchemaError):
        compile_field(bad)


@pytest.mark.parametrize("annotation", [Unique, arrow.DenseUnion[Qty, Label]])
def test_nullable_child_in_artifact_and_unsupported_routes(annotation):
    model = compile_field(annotation)
    raw = json.loads(lc.export_contract(model))
    typ = raw["root"]["fields"][0]["type"]
    child = typ["key"] if "key" in typ else typ["variants"][0]["item"]
    child["nullable"] = True
    with pytest.raises(lc.SchemaError):
        lc.load_contract(json.dumps(raw).encode())
    for reader in (lc.records.read(None), lc.columns.read({}), lc.json.read(b"[]")):
        assert reader.check_support(model).reason.path == ("x",)
    reader = arrow.read(None)
    assert reader.check_support(model, operation="normalize").reason.path == ("x",)
    assert reader.normalize(model)[1] is None


def test_seeded_collection_oracle():
    from collections import Counter
    from pathlib import Path
    from runpy import run_path

    cases = run_path(str(Path(__file__).with_name("node") / "fixtures.py"))["collection_cases"]
    plans = {
        "large": models(arrow.LargeList[Positive]),
        "fixed": models(Annotated[list[Positive], arrow.FixedSizeList(1)]),
        "view": models(arrow.ListView[Positive]),
        "largeview": models(arrow.LargeListView[Positive]),
        "map": models(Unique),
        "dense": models(arrow.DenseUnion[Qty, Label]),
        "sparse": models(arrow.SparseUnion[Qty, Label]),
    }
    counts = Counter()
    for name, array, triples in cases():
        counts[name] += 1
        expected = [(r, tuple(path[1:]), code) for r, path, code in triples]
        groups = Counter(code for _, _, code in triples)
        for model, source in zip(plans[name], sources(array)):
            for cap in (0, 1, 100, len(expected) + 1):
                options = lc.ValidationOptions(max_errors=cap, summarize=True)
                report = arrow.read(source, workers=1 + cap % 2).validate(model, options=options)
                assert report.rows_examined == len(array)
                assert report.error_count == len(expected)
                assert report.truncated == (cap < len(expected))
                assert details(report) == expected[:cap]
                assert {g.code: g.count for g in report.failure_summary} == groups
    assert counts == {name: 100 for name in plans}


@pytest.mark.parametrize("offsets", [[0, 0, 0], [1, 0, 0]])
def test_dense_ordering_only_in_selected_slice(offsets):
    valid = union()
    values = pa.UnionArray.from_dense(valid.type_codes, pa.array(offsets, pa.int32()),
        [valid.field(0), valid.field(1)], field_names=["qty", "label"], type_codes=[7, 2])
    model = compile_field(arrow.DenseUnion[Qty, Label])
    opts = lc.ValidationOptions(max_errors=0)
    assert arrow.read(batch(values.slice(1))).validate(model, options=opts).error_count == 1
    for source in (batch(values), pa.Table.from_batches([batch(values)])):
        with pytest.raises(lc.UnsupportedInputError, match="offsets"):
            arrow.read(source).validate(model, options=opts)

    class Keep(arrow.Model, extra="ignore"):
        y: Positive

    data = pa.record_batch({"x": values, "y": pa.array([1, 2, 0], pa.int32())})
    assert details(arrow.read(data).validate(Keep)) == [(2, (), "lower_bound")]


@pytest.mark.parametrize("tag", [7, 2])
@pytest.mark.parametrize("dense", [False, True])
def test_projected_map_checks_only_active_key_arm(tag, dense):
    class Keep(arrow.Model, extra="ignore"):
        y: Positive

    args = dict(field_names=["qty", "none"], type_codes=[7, 2])
    tags = pa.array([7, tag], pa.int8())
    children = [pa.array([1, 2], pa.int32()), pa.nulls(2)]
    if dense:
        keys = pa.UnionArray.from_dense(tags, pa.array([0, 1], pa.int32()), children, **args)
    else:
        keys = pa.UnionArray.from_sparse(tags, children, **args)
    values = pa.MapArray.from_arrays([0, 1, 2], keys, pa.array([1, 2], pa.int32()))
    data = pa.record_batch({"x": values, "y": pa.array([1, 1], pa.int32())})
    opts = lc.ValidationOptions(max_errors=0)
    for source in (data, pa.Table.from_batches([data])):
        if tag == 7:
            assert arrow.read(source, max_logical_visits=0).validate(Keep, options=opts).valid
        else:
            with pytest.raises(lc.UnsupportedInputError):
                arrow.read(source, max_logical_visits=0).validate(Keep, options=opts)


def test_map_over_union_and_shared_nested_uniqueness():
    key = arrow.SparseUnion[Qty, Annotated[arrow.Null, arrow.Variant(2, "none")]]
    model = compile_field(arrow.Map[key, Positive])
    for tag in [7, 2]:
        keys = pa.UnionArray.from_sparse(pa.array([tag], pa.int8()), [pa.array([1], pa.int32()), pa.nulls(1)],
            field_names=["qty", "none"], type_codes=[7, 2])
        data = batch(pa.MapArray.from_arrays([0, 1], keys, pa.array([1], pa.int32())))
        if tag == 7:
            assert arrow.read(data).validate(model).valid
        else:
            with pytest.raises(lc.UnsupportedInputError):
                arrow.read(data).validate(model, options=lc.ValidationOptions(max_errors=0))

    model = compile_field(Annotated[arrow.Map[lc.Int32, Unique], arrow.MapOptions(unique_keys=True)])
    data = batch(pa.array([[(1, [(2, 1), (2, 1)]), (1, [])]], pa.map_(pa.int32(), pa.map_(pa.int32(), pa.int32()))))
    assert details(arrow.read(data).validate(model)) == [
        (0, (0, "value", 1, "key"), "duplicate_key"), (0, (1, "key"), "duplicate_key"),
    ]


@pytest.mark.parametrize("layout,array", [(arrow.ListView, pa.ListViewArray), (arrow.LargeListView, pa.LargeListViewArray)])
def test_default_visit_allowance_bounds_repeated_ranges(layout, array):
    values = pa.array([0], pa.int32())
    annotation = Positive
    for _ in range(7):
        values = array.from_arrays([0] * 100, [len(values)] * 100, values)
        annotation = layout[annotation]
    model = compile_field(annotation)
    for options, limit in [({}, 2**24), ({"max_logical_visits": 100}, 100)]:
        with pytest.raises(lc.LimitExceededError) as exc:
            arrow.read(batch(values), **options).validate(model, options=lc.ValidationOptions(max_errors=0))
        assert exc.value.limit == limit


def test_list_depth_and_map_edges():
    annotation = Positive
    for _ in range(15):
        annotation = arrow.ListView[annotation]
    models(annotation)
    with pytest.raises(lc.SchemaError):
        compile_field(arrow.LargeList[annotation])
    annotation = Positive
    for _ in range(7):
        annotation = arrow.Map[lc.Int32, annotation]
    models(arrow.LargeList[annotation])
    with pytest.raises(lc.SchemaError):
        compile_field(arrow.Map[lc.Int32, annotation])


def test_present_struct_key_and_nullable_value():
    class Key(arrow.Model):
        n: lc.Int32 | None

    data = batch(pa.array([None, [({"n": None}, None)]],
        pa.map_(pa.struct([("n", pa.int32())]), pa.int32())))
    for model in models(arrow.Map[Key, Positive | None] | None):
        assert arrow.read(data, max_logical_visits=1).validate(model).valid


def test_node_collection_contracts():
    from pathlib import Path

    contracts = Path(__file__).with_name("fixtures") / "phase18"
    for name, annotation in {
        "large": arrow.LargeList[Positive],
        "fixed": Annotated[list[Positive], arrow.FixedSizeList(1)],
        "view": arrow.ListView[Positive],
        "largeview": arrow.LargeListView[Positive],
        "map": Unique,
        "dense": arrow.DenseUnion[Qty, Label],
        "sparse": arrow.SparseUnion[Qty, Label],
        "replay": arrow.ListView[arrow.DenseUnion[Qty, Label]],
    }.items():
        model = type("Collection", (arrow.Model,), {"__annotations__": {"x": annotation}})
        assert lc.export_contract(model.compile()) == (contracts / f"phase18-{name}.json").read_bytes()


def test_stream_workspace_peak_combines_only_live_batch_reservations():
    class Model(arrow.Model):
        x: Unique
        v: arrow.Utf8View

    def make_batch(entries, buffers):
        view = pa.Array.from_buffers(
            pa.string_view(), 1, [None, pa.py_buffer(bytes(16))] + [pa.py_buffer(b"x") for _ in range(buffers)]
        )
        pairs = pa.array([[(i, 1) for i in range(1, entries + 1)]], pa.map_(pa.int32(), pa.int32()))
        return pa.record_batch({"x": pairs, "v": view})

    def validate(batches, budget=1 << 20):
        options = lc.ValidationOptions(max_errors=0, max_workspace_bytes=budget)
        report = arrow.read(pa.Table.from_batches(batches)).validate(Model, options=options)
        assert report.valid
        return report.workspace

    a, b = make_batch(100, 0), make_batch(1, 5)
    peak = max((validate([a]), validate([b])), key=lambda ws: ws.managed_bytes)
    for order in ([a, b], [b, a]):
        actual = validate(order, peak.managed_bytes)
        assert actual.managed_bytes == peak.managed_bytes
        assert actual.categories == peak.categories
        with pytest.raises(lc.MemoryBudgetError):
            validate(order, peak.managed_bytes - 1)


def test_unique_map_and_dataset_report_full_call_budget():
    class Model(arrow.Model):
        x: Unique
        y: lc.Int32

    model = Model.compile(dataset_rules=(lc.Monotonic("seq", lc.FieldRef("y")),))
    data = pa.record_batch({
        "x": pa.array([[(i, 1) for i in range(1, 10001)]], pa.map_(pa.int32(), pa.int32())),
        "y": pa.array([1], pa.int32()),
    })
    for source in (data, pa.Table.from_batches([data])):
        def validate(limit):
            return arrow.read(source).validate(
                model, options=lc.ValidationOptions(max_errors=0, max_workspace_bytes=limit)
            )

        required = validate(1 << 20).workspace.managed_bytes
        assert validate(required).valid
        with pytest.raises(lc.MemoryBudgetError) as exc:
            validate(required - 1)
        assert exc.value.required_bytes == required
        assert exc.value.budget_bytes == required - 1


def test_nested_collection_capabilities_survive_contract_exchange():
    arm = Annotated[Unique, arrow.Variant(5, "counts")]
    for model in models(list[arrow.SparseUnion[arm]]):
        assert arrow.read(None).estimate_workspace(model).estimate == "unknown"
        reason = arrow.read(None, text_sources={"x": lc.Utf8}).check_support(model).reason
        assert reason.path == ("x",)


@pytest.mark.parametrize("name", ["large", "fixed", "view", "largeview", "map", "dense", "sparse"])
def test_arrow_layout_cannot_be_an_embedded_json_target(name):
    from pathlib import Path

    path = Path(__file__).with_name("fixtures") / "phase18" / f"phase18-{name}.json"
    raw = json.loads(path.read_bytes())
    raw["root"]["fields"][0]["format"] = "json"
    with pytest.raises(lc.SchemaError, match="struct or list"):
        lc.load_contract(json.dumps(raw).encode())
    model = lc.load_contract(path.read_bytes())
    with pytest.raises(lc.InvalidOptionError, match="struct or list"):
        arrow.read(None, formats={"x": lc.json.JsonFormat()}).check_support(model)


@pytest.mark.parametrize("layout", [list, arrow.LargeList])
@pytest.mark.parametrize("operation", ["check_support", "estimate_workspace", "validate", "normalize"])
def test_text_options_validated_before_collection_support(layout, operation):
    model = compile_field(layout[lc.Int32])
    with pytest.raises(lc.InvalidOptionError, match="requires text_sources"):
        getattr(arrow.read(None), operation)(model, coerce=True)
    reader = arrow.read(None, text_sources={"missing": lc.Utf8})
    for coerce in (False, True):
        with pytest.raises(lc.InvalidOptionError, match="unknown text source"):
            getattr(reader, operation)(model, coerce=coerce)
    if layout is arrow.LargeList:
        reader = arrow.read(None, text_sources={"x": lc.Utf8})
        assert reader.check_support(model, coerce=True).reason.path == ("x",)


def test_valid_text_mapping_preserves_strict_arrow_layout():
    model = compile_field(lc.Int32)
    reader = arrow.read(batch(pa.array([1], pa.int32())), text_sources={"x": arrow.Utf8View})
    assert reader.validate(model).valid
    assert reader.estimate_workspace(model) == arrow.read(None).estimate_workspace(model)
    assert reader.estimate_workspace(model, coerce=True).estimate == "unknown"


@pytest.mark.parametrize("annotation,child", [
    (arrow.Map[lc.Int32, list[lc.Int32]], "value"),
    (arrow.DenseUnion[Annotated[list[lc.Int32], arrow.Variant(1, "items")]], "items"),
])
@pytest.mark.parametrize("fmt", [None, lc.json.JsonFormat()])
def test_formats_cannot_target_synthetic_children(annotation, child, fmt):
    for model in models(annotation):
        with pytest.raises(lc.InvalidOptionError, match="declared field"):
            arrow.read(None, formats={("x", child): fmt}).check_support(model)


@pytest.mark.parametrize("view", [arrow.Utf8View, arrow.BinaryView])
def test_nested_view_and_unique_map_estimate_reasons(view):
    annotation = Annotated[arrow.Map[lc.Int32, list[view]], arrow.MapOptions(unique_keys=True)]
    for model in models(annotation):
        reader = arrow.read(None)
        estimate = reader.estimate_workspace(model)
        assert estimate.estimate == "unknown" and estimate.required_bytes is None
        assert "Map lengths determine uniqueness workspace" in estimate.worker_assumptions
        assert "Arrow view buffer counts determine additional workspace" in estimate.worker_assumptions
        metadata = reader.estimate_workspace(model, operation="check_schema")
        assert not any("view buffer" in reason or "Map lengths" in reason for reason in metadata.worker_assumptions)


def test_format_path_through_map_to_declared_field():
    class Payload(arrow.Model):
        items: list[lc.Int32]

    for model in models(arrow.Map[lc.Int32, Payload]):
        path = ("x", "value", "items")
        reader = arrow.read(None, formats={path: lc.json.JsonFormat()})
        assert reader.check_support(model).reason.path == path


def test_view_in_union_alone_makes_workspace_input_dependent():
    annotation = arrow.DenseUnion[Annotated[arrow.BinaryView, arrow.Variant(1, "data")]]
    for model in models(annotation):
        estimate = arrow.read(None).estimate_workspace(model)
        assert estimate.estimate == "unknown" and estimate.required_bytes is None
        assert "Arrow view buffer counts determine additional workspace" in estimate.worker_assumptions
