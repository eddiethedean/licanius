"""Independent logical controls for encoded Arrow values."""

from typing import Annotated

import pytest

import licanius as lc
import licanius.arrow as arrow

pa = pytest.importorskip("pyarrow")

D = arrow.Dictionary(lc.Int8)
R = arrow.RunEndEncoded(lc.Int16)
Positive = Annotated[lc.Int32, lc.Gt(0)]


def plans(annotation):
    authored = type("Model", (arrow.Model,), {"__annotations__": {"x": annotation}}).compile()
    data = lc.export_contract(authored)
    loaded = lc.load_contract(data)
    assert lc.export_contract(loaded) == data
    return authored, loaded


def dictionary(keys, values):
    return pa.DictionaryArray.from_arrays(pa.array(keys, pa.int8()), values)


@pytest.mark.parametrize("storage", [D, R])
def test_logical_scalar_encoding_requires_flat_model(storage):
    class Flat(arrow.Model):
        n: Annotated[lc.Int32, storage]
        sku: str

    class Nested(arrow.Model):
        n: Annotated[lc.Int32, storage]
        sku: str
        items: list[str]

    flat = {"n": 1, "sku": "A"}
    for model, row, status in [(Flat, flat, "valid"), (Nested, {**flat, "items": ["A"]}, "unsupported")]:
        for reader in (lc.records.read([row]), lc.columns.read({k: [v] for k, v in row.items()})):
            assert reader.check_support(model).supported is (status == "valid")
            assert reader.validate(model).status == status


@pytest.mark.parametrize("storage", [D, R, arrow.EncodingChain(R, D), arrow.EncodingChain(D, R)])
def test_encoded_list_visits(storage):
    values = pa.array([[2, 3], [2, 0]], pa.list_(pa.int32()))
    layers = getattr(storage, "layers", (storage,))
    for i, layer in reversed(list(enumerate(layers))):
        if layer == D:
            values = dictionary([0, 1] if i else [0, 1, 1], values)
        else:
            values = pa.RunEndEncodedArray.from_arrays(pa.array([1, 2 if i else 3], pa.int16()), values)
    batch = pa.record_batch({"x": values})
    for plan in plans(Annotated[list[Positive], storage]):
        for source in (batch, pa.Table.from_batches([batch.slice(0, 2), batch.slice(2, 0), batch.slice(2)])):
            with pytest.raises(lc.LimitExceededError):
                arrow.read(source, max_logical_visits=5).validate(plan)
            for cap in (0, 1, 2, 100):
                options = lc.ValidationOptions(max_errors=cap, summarize=True)
                report = arrow.read(source, max_logical_visits=6).validate(plan, options=options)
                assert report.rows_examined == 3 and report.error_count == 2
                assert report.truncated == (cap < 2)
                assert [(e.row, e.path) for e in report.errors] == [(1, ("x", 1)), (2, ("x", 1))][:cap]
                assert [(g.code, g.count) for g in report.failure_summary] == [("lower_bound", 2)]


def test_dictionary_generations():
    first = dictionary([1, 0, None, 2, 1], pa.array(["ok", "é", None, ""]))
    arrays = [first, first.slice(0, 0), dictionary([1, 0, 1], pa.array(["x", "ok"])),
              dictionary([2, 1], pa.array(["x", "ok", ""]))]
    source = pa.Table.from_batches([pa.record_batch({"x": a}) for a in arrays])
    for plan in plans(Annotated[lc.Utf8, D, lc.MinLength(2)]):
        for cap in (0, 1, 100):
            options = lc.ValidationOptions(max_errors=cap, summarize=True)
            report = arrow.read(source).validate(plan, options=options)
            assert report.rows_examined == 10 and report.error_count == 6
            assert [e.row for e in report.errors] == [0, 2, 3, 4, 6, 8][:cap]
            assert {g.code: g.count for g in report.failure_summary} == {"min_length": 4, "null_not_allowed": 2}


def test_large_zero_visit_run():
    n = 2_000_000_000
    values = pa.array([[]], pa.list_(pa.int32()))
    source = pa.record_batch({"x": pa.RunEndEncodedArray.from_arrays(pa.array([n], pa.int32()), values)})
    for plan in plans(Annotated[list[lc.Int32], arrow.RunEndEncoded(lc.Int32), lc.MinLength(1)]):
        options = lc.ValidationOptions(max_errors=3, summarize=True)
        report = arrow.read(source, max_logical_visits=0).validate(plan, options=options)
        assert report.rows_examined == report.error_count == n
        assert [e.row for e in report.errors] == [0, 1, 2]
        assert report.failure_summary[0].count == n


def test_unused_dictionary_text_checked_without_rules():
    values = pa.Array.from_buffers(pa.string(), 2, [
        None, pa.array([0, 2, 3], pa.int32()).buffers()[1], pa.py_buffer(b"ok\xff")])
    source = pa.record_batch({"x": dictionary([0], values)})
    for plan in plans(Annotated[lc.Utf8, D]):
        with pytest.raises(lc.UnsupportedInputError, match="UTF-8"):
            arrow.read(source).validate(plan, options=lc.ValidationOptions(max_errors=0))


@pytest.mark.parametrize("storage", [D, R, arrow.EncodingChain(R, D), arrow.EncodingChain(D, R)])
def test_sliced_occurrences(storage):
    from random import Random

    rng = Random(190019)
    models = plans(Annotated[list[Positive], storage])
    for case in range(100):
        logical = [[rng.randrange(-2, 3) for _ in range(rng.randrange(5))] for _ in range(6)]
        values = pa.array(logical, pa.list_(pa.int32()))
        for layer in reversed(getattr(storage, "layers", (storage,))):
            if layer == D:
                keys = [rng.randrange(len(logical)) for _ in range(12)]
                values = dictionary(keys, values)
                logical = [logical[k] for k in keys]
            else:
                ends, expanded = [], []
                for items in logical:
                    expanded.extend([items] * rng.randint(1, 5))
                    ends.append(len(expanded))
                values = pa.RunEndEncodedArray.from_arrays(pa.array(ends, pa.int16()), values)
                logical = expanded
        start = rng.randrange(len(logical))
        size = rng.randint(0, len(logical) - start)
        source = pa.record_batch({"x": values.slice(start, size)})
        expected = [(i, ("x", j)) for i, items in enumerate(logical[start:start + size])
                    for j, item in enumerate(items) if item <= 0]
        cap = (0, 1, 100, 500)[case % 4]
        options = lc.ValidationOptions(max_errors=cap, summarize=True)
        report = arrow.read(source, workers=1 + case % 2).validate(models[case % 2], options=options)
        assert report.rows_examined == size
        assert report.error_count == len(expected)
        assert report.truncated == (cap < len(expected))
        assert [(e.row, e.path) for e in report.errors] == expected[:cap]
        assert sum(g.count for g in report.failure_summary) == len(expected)


def test_intersecting_struct_runs():
    class Pair(arrow.Model):
        a: Positive
        b: Positive

    class Record(arrow.Model):
        pair: Annotated[Pair, R]
        sibling: Annotated[Positive, R]

    def runs(ends, values):
        return pa.RunEndEncodedArray.from_arrays(pa.array(ends, pa.int16()), values).slice(8, 4)

    zero = pa.array([0], pa.int32())
    source = pa.record_batch({
        "pair": runs([20], pa.StructArray.from_arrays([zero, zero], names=["a", "b"])),
        "sibling": runs([10, 20], pa.array([1, 0], pa.int32())),
    })
    report = arrow.read(source, max_logical_visits=0).validate(
        Record.compile(), options=lc.ValidationOptions(max_errors=7))
    assert report.error_count == 10
    assert [(e.row, e.path) for e in report.errors] == [
        (i, ("pair", k)) for i in range(3) for k in ("a", "b")
    ] + [(2, ("sibling",))]


def test_dictionary_map_uniqueness_compares_logical_keys():
    keys = dictionary([0, 1, 0] * 2, pa.array(["x", "x"]))
    values = pa.MapArray.from_arrays([0, 3, 6], keys, pa.array(range(6), pa.int32()))
    key = Annotated[lc.Utf8, D]
    for plan in plans(Annotated[arrow.Map[key, lc.Int32], arrow.MapOptions(unique_keys=True)]):
        report = arrow.read(pa.record_batch({"x": values})).validate(plan)
        assert [(e.row, e.path, e.code) for e in report.errors] == [
            (i, ("x", j, "key"), "duplicate_key") for i in range(2) for j in (1, 2)
        ]


def test_adjacent_dictionary_offsets_and_null_keys():
    inner = dictionary([0, 1, 0], pa.array(["skip", "ok", ""]).slice(1)).slice(1)
    values = dictionary([1, 0, None, 1], inner).slice(1)
    for plan in plans(Annotated[lc.Utf8, arrow.EncodingChain(D, D), lc.MinLength(2)]):
        report = arrow.read(pa.record_batch({"x": values})).validate(plan)
        assert [(e.row, e.code) for e in report.errors] == [(0, "min_length"), (1, "null_not_allowed")]


def test_encoded_item_preserves_outer_list_path():
    items = dictionary([0, None, 1, 0], pa.array([0, 1], pa.int32()))
    values = pa.ListArray.from_arrays([0, 2, 4], items)
    for plan in plans(list[Annotated[Positive, D]]):
        report = arrow.read(pa.record_batch({"x": values})).validate(plan)
        assert [(e.row, e.path, e.code) for e in report.errors] == [
            (0, ("x", 0), "lower_bound"), (0, ("x", 1), "null_not_allowed"), (1, ("x", 1), "lower_bound")
        ]


def test_million_order_run_control():
    ends = pa.array(range(1000, 1_000_001, 1000), pa.int32())
    values = pa.array([[2, 0 if i % 10 == 0 else 3] for i in range(1000)], pa.list_(pa.int32()))
    source = pa.table({"x": pa.RunEndEncodedArray.from_arrays(ends, values)})
    plan, _ = plans(Annotated[list[Positive], arrow.RunEndEncoded(lc.Int32)])
    options = lc.ValidationOptions(max_errors=100, max_workspace_bytes=64 << 20)
    report = arrow.read(source, workers=1, max_logical_visits=2_000_000).validate(plan, options=options)
    assert report.rows_examined == 1_000_000 and report.error_count == 100_000
    assert [(e.row, e.path) for e in report.errors] == [(i, ("x", 1)) for i in range(100)]
    with pytest.raises(lc.LimitExceededError):
        arrow.read(source, workers=1, max_logical_visits=1_999_999).validate(plan, options=options)


def test_node_encoding_contracts():
    from pathlib import Path

    contracts = Path(__file__).with_name("fixtures") / "phase19"
    for name, field, annotation in [
        ("Text", "sku", Annotated[lc.Utf8, D, lc.MinLength(2)]),
        ("Order", "qty", Annotated[list[Positive], arrow.EncodingChain(R, D)]),
        ("Empty", "items", Annotated[list[lc.Int32], arrow.RunEndEncoded(lc.Int32), lc.MinLength(1)]),
    ]:
        model = type(name, (arrow.Model,), {"__annotations__": {field: annotation}})
        expected = (contracts / f"phase19-{name.lower()}.json").read_bytes()
        assert lc.export_contract(model.compile()) == expected
        assert lc.export_contract(lc.load_contract(expected)) == expected


@pytest.mark.parametrize("storage", ["dictionary", "runs", "chain"])
@pytest.mark.parametrize("missing", [True, False])
def test_ignored_encoded_map_keys(storage, missing):
    class Keep(arrow.Model, extra="ignore"):
        y: lc.Int32

    values = pa.array(["ok", None])
    if storage == "dictionary":
        keys = dictionary([0, 0, int(missing)], values).slice(1)
    else:
        if storage == "chain":
            values = dictionary([0, int(missing)], values)
        elif not missing:
            values = pa.array(["ok", "ok"])
        keys = pa.RunEndEncodedArray.from_arrays(pa.array([2, 3], pa.int16()), values).slice(1)
    numbers = pa.array([1, 2], pa.int32())
    maps = pa.MapArray.from_arrays([0, 1, 2], keys, numbers)
    batch = pa.record_batch({"x": maps, "y": numbers})
    for source in (batch, pa.Table.from_batches([batch])):
        reader = arrow.read(source, max_logical_visits=0)
        if missing:
            with pytest.raises(lc.UnsupportedInputError, match="map key"):
                reader.validate(Keep, options=lc.ValidationOptions(max_errors=0))
        else:
            assert reader.validate(Keep).valid


def test_zero_visit_runs_through_struct_and_null_sibling():
    class Inner(arrow.Model):
        items: Annotated[list[lc.Int32], arrow.RunEndEncoded(lc.Int32), lc.MinLength(1)]

    class Outer(arrow.Model):
        row: Inner
        other: arrow.Null | None

    n = 2_000_000_000
    values = pa.array([[]], pa.list_(pa.int32()))
    runs = pa.RunEndEncodedArray.from_arrays(pa.array([n], pa.int32()), values)
    batch = pa.record_batch({"row": pa.StructArray.from_arrays([runs], names=["items"]), "other": pa.nulls(n)})
    report = arrow.read(batch, max_logical_visits=0).validate(
        Outer, options=lc.ValidationOptions(max_errors=3, summarize=True))
    assert report.rows_examined == report.error_count == n
    assert [(e.row, e.path) for e in report.errors] == [(i, ("row", "items")) for i in range(3)]
    assert report.failure_summary[0].count == n


def test_struct_validity_and_child_boundaries_split_runs():
    class Inner(arrow.Model):
        items: Annotated[list[lc.Int32], R, lc.MinLength(1)]

    class Outer(arrow.Model):
        row: Inner

    values = pa.array([[], [1]], pa.list_(pa.int32()))
    runs = pa.RunEndEncodedArray.from_arrays(pa.array([3, 5], pa.int16()), values)
    for mask in (None, pa.array([False, True, False, False, True])):
        rows = pa.StructArray.from_arrays([runs], names=["items"], mask=mask)
        batch = pa.record_batch({"row": rows}).slice(1)
        result = arrow.read(batch).validate(Outer)
        assert [(e.row, e.path, e.code) for e in result.errors] == (
            [(0, ("row", "items"), "min_length"), (1, ("row", "items"), "min_length")]
            if mask is None else [
                (0, ("row",), "null_not_allowed"), (1, ("row", "items"), "min_length"),
                (3, ("row",), "null_not_allowed"),
            ]
        )


def test_shared_encoded_model_counts_each_layer_at_every_use():
    import json

    # Each repeated child costs 32 nodes including its incoming field edge.
    child = type("Child", (arrow.Model,), {"__annotations__": {
        **{f"x{i}": Annotated[lc.Utf8, D] for i in range(8)},
        "runs": Annotated[lc.Utf8, arrow.EncodingChain(R, D)],
        "plain": lc.Int32,
    }})

    def model(count, extra):
        fields = {f"t{i}": child for i in range(count)}
        fields.update({f"v{i}": lc.Int32 for i in range(14)})
        fields["last"] = extra
        return type("Root", (arrow.Model,), {"__annotations__": fields})

    # 1 + 127 * 32 + 14 * 2 + 3 = 4096. One more layer exceeds the limit.
    data = lc.export_contract(model(127, Annotated[lc.Utf8, D]).compile())
    assert lc.export_contract(lc.load_contract(data)) == data
    with pytest.raises(lc.SchemaError, match="4096-node"):
        model(127, Annotated[lc.Utf8, arrow.EncodingChain(R, D)]).compile()
    with pytest.raises(lc.SchemaError, match="4096-node"):
        model(135, lc.Int32).compile()

    external = json.loads(data)
    fields = external["root"]["fields"]
    fields[-1]["rules"] = fields[0]["type"]["fields"][8]["rules"]
    with pytest.raises(lc.SchemaError, match="4096-node"):
        lc.load_contract(json.dumps(external).encode())
