"""Regressions for typed projections of inherited fields."""

from __future__ import annotations

from collections import UserDict
from typing import Annotated

import licanius as lc
import licanius_arrow as arrow
import licanius_json as json_reader
import pytest


class Order(lc.ValidationModel, extra="ignore"):
    order_id: int
    quantity: lc.Field = lc.Int64().where(lc.Ge(1)).alias("qty")
    note: Annotated[str, lc.Alias("noteText", accept=("memo",))]


def test_project_snapshots_mapping_and_keeps_parent_snapshot() -> None:
    operations = UserDict({"note": lc.exclude(), "quantity": lc.extend(lc.Ge(10))})

    class Bulk(Order, project=operations):
        branch: int

    original = Order.compile()
    operations.clear()
    operations["order_id"] = lc.exclude()
    source = {"order_id": 5, "qty": 10, "memo": "keep", "branch": 7}
    for _ in range(2):
        assert Bulk.compile().fields == ("order_id", "quantity", "branch")
        report, output = lc.record(source).normalize(Bulk, names="alias")
        assert report.valid and output == {"order_id": 5, "qty": 10, "branch": 7}
        issue, = lc.record({**source, "qty": 9}).validate(Bulk).errors
        assert issue.path == ("quantity",) and issue.code == "lower_bound"
        Bulk.clear_schema_cache()

    assert Order.compile() is original
    assert lc.record({**source, "qty": 9}).validate(original).valid
    assert source == {"order_id": 5, "qty": 10, "memo": "keep", "branch": 7}


def test_project_selects_ancestor_and_restores_excluded_field() -> None:
    class Small(Order):
        quantity = lc.extend(lc.Le(8))

    class Bulk(Order, project={"quantity": lc.extend(lc.Ge(10))}):
        pass

    class Selected(Small, Bulk, project={"quantity": lc.extend(lc.Le(20), from_=Bulk)}):
        pass

    class Hidden(Selected, project={"note": lc.exclude(if_present="forbid")}):
        pass

    class Restored(Hidden, project={"note": lc.extend(from_=Selected)}):
        pass

    row = {"order_id": 1, "qty": 12, "memo": "note"}
    assert Selected.compile().fields == ("order_id", "quantity", "note")
    assert Hidden.compile().fields == ("order_id", "quantity")
    issue, = lc.record(row).validate(Hidden).errors
    assert issue.code == "extra_field" and issue.source_name == "memo"
    assert Restored.compile().fields == Selected.compile().fields
    assert lc.record(row).validate(Restored).valid
    assert lc.record({**row, "qty": 9}).validate(Restored).errors[0].code == "lower_bound"
    assert lc.record({**row, "qty": 21}).validate(Restored).errors[0].code == "upper_bound"


def test_project_restores_field_decoder_from_ancestor() -> None:
    class Detail(lc.ValidationModel):
        value: int

    class Envelope(lc.ValidationModel, extra="ignore"):
        code: int
        detail: lc.Field = lc.Struct(Detail).alias("payload").format(json_reader.JsonFormat())

    class Hidden(Envelope, project={"detail": lc.exclude()}):
        pass

    class Restored(Hidden, project={"detail": lc.extend(from_=Envelope)}):
        pass

    row = {"code": 1, "payload": '{"value": 17}'}
    assert lc.record(row).normalize(Hidden)[1] == {"code": 1}
    assert lc.record(row).normalize(Restored)[1] == {"code": 1, "detail": {"value": 17}}


def test_project_on_arrow_model_preserves_owned_normalized_table() -> None:
    pa = pytest.importorskip("pyarrow")

    class ArrowOrder(arrow.Model, extra="ignore"):
        quantity = lc.Int64()
        note = arrow.LargeUtf8()

    class Bulk(ArrowOrder, project={"quantity": lc.extend(lc.Ge(10)), "note": lc.exclude()}):
        pass

    source = pa.table({"quantity": [10, 12], "note": pa.array(["a", "b"], type=pa.large_string())})
    with lc.arrow(source) as reader:
        report, output = reader.normalize(Bulk)
    assert report.valid
    assert output is not None and output.to_pylist() == [{"quantity": 10}, {"quantity": 12}]
    assert source.column_names == ["quantity", "note"]


@pytest.mark.parametrize(
    ("project", "message"),
    [
        ([], "project requires a mapping"),
        ({1: lc.exclude()}, "project keys"),
        ({"": lc.exclude()}, "project keys"),
        ({"__secret": lc.exclude()}, "project keys"),
        ({"note": lc.String()}, "project values"),
    ],
)
def test_project_rejects_invalid_mapping_at_definition(project, message) -> None:
    with pytest.raises(lc.SchemaError, match=message):
        class Invalid(Order, project=project):
            pass


def test_project_conflicts_with_declarations_in_its_own_class() -> None:
    class AnnotatedConflict(Order, project={"note": lc.exclude()}):
        note: str

    class AssignedConflict(Order, project={"note": lc.exclude()}):
        note = lc.extend(lc.MinLength(2))

    for model in AnnotatedConflict, AssignedConflict:
        with pytest.raises(lc.SchemaError, match="duplicate declaration for projected field 'note'"):
            model.compile()


def test_invalid_project_fails_before_reader_acquires_source() -> None:
    class Unknown(Order, project={"memo": lc.exclude()}):
        new_field: int

    class BadRule(Order, project={"quantity": lc.extend(lc.MinLength(1))}):
        pass

    class Unrelated(lc.ValidationModel):
        note: str

    class BadAncestor(Order, project={"note": lc.extend(from_=Unrelated)}):
        pass

    class Hidden(Order, project={"note": lc.exclude()}):
        pass

    class NeedsAncestor(Hidden, project={"note": lc.extend(lc.MinLength(1))}):
        pass

    class ExcludedAncestor(Hidden, project={"note": lc.extend(from_=Hidden)}):
        pass

    def rows():
        pytest.fail("invalid projection acquired the source")
        yield

    for model, message in (
        (Unknown, "unknown field"),
        (BadRule, "constraint is incompatible"),
        (BadAncestor, "must name a model ancestor"),
        (NeedsAncestor, "restore it with extend"),
        (ExcludedAncestor, "selected ancestor excludes"),
    ):
        with pytest.raises(lc.SchemaError, match=message):
            lc.records(rows()).validate(model)
