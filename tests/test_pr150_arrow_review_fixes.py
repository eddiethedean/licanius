"""Regression cases for Arrow paths, settings declarations and migrated examples."""

import json
import re
from pathlib import Path
from typing import Annotated
from unittest.mock import patch

import licanius as lc
import pytest

from licanius_api import _execution, _providers
from test_pr150_review_fixes import Batch, Item, predicate_wire

DOCS = Path(__file__).resolve().parents[1] / "docs"


def nested_failure(pa, alias, operation):
    class Detail(lc.ValidationModel):
        amount: Annotated[int, lc.Alias(alias), lc.Gt(0)]
        price: Annotated[int, lc.Alias(alias[:245])]

    class Row(lc.ValidationModel):
        data: Detail

    fields = pa.struct([(alias, pa.int64()), (alias[:245], pa.int64())])
    table = pa.table({"data": pa.array([{alias: 0, alias[:245]: 1}], type=fields)})
    reader = lc.arrow.read(table)
    if operation == "validate":
        issue, = reader.validate(Row).errors
    else:
        report, output = reader.normalize(Row)
        assert output is None
        issue, = report.errors
    return issue


def predicate_failure(pa, alias, index):
    rule = lc.ItemPredicate(
        "positive", lc.FieldRef("items"),
        lc.Compare(lc.FieldRef("quantity"), ">", lc.FieldRef("quantity")),
        on_null="skip",
    )
    # Null items do not invoke the item predicate. The last item fails.
    class NullableRow(lc.ValidationModel):
        items: Annotated[list[Item | None], lc.Alias(alias)]

    table = pa.table({alias: [[None] * index + [{"quantity": 1}]]})
    issue, = lc.arrow.read(table).validate(NullableRow.compile(predicates=(rule,))).errors
    return issue


def encoded_quantity(alias):
    class Row(lc.arrow.Model):
        count: Annotated[lc.UInt64, lc.Alias(alias), lc.arrow.Dictionary(lc.UInt8)]

    return Row


def rejected_text_operation(alias, operation):
    from licanius_arrow import _provider

    class Source:
        def __arrow_c_stream__(self, requested_schema=None):
            pytest.fail("unsupported operation attempted to export its source")

    model = encoded_quantity(alias)
    reader = lc.arrow.read(Source(), text_sources={"count": lc.Utf8})
    with patch.object(_provider._native, "require_pyarrow", side_effect=ImportError("PyArrow unavailable")) as check:
        reason = reader.check_support(model, operation=operation, coerce=True).reason
        assert reason is not None and reason.feature == "encoded_arrow_text"
        assert reader.estimate_workspace(model, operation=operation, coerce=True) == reason
        if operation == "validate":
            report = reader.validate(model, coerce=True)
        elif operation == "normalize":
            report, output = reader.normalize(model, coerce=True)
            assert output is None
        else:
            report = reader.check_schema(model, object(), coerce=True)
        assert report.unsupported == reason
        check.assert_not_called()
    return reason


def metadata_finding(pa, alias, source_name, operation):
    class Row(lc.ValidationModel, extra="ignore"):
        amount: Annotated[int, lc.Alias(alias, accept=(source_name,))]

    table = pa.table({"ignored": [42], source_name: ["invalid"]})
    reader = lc.arrow.read(table)
    if operation == "check_schema":
        report = reader.check_schema(Row, table.schema)
    elif operation == "normalize":
        report, output = reader.normalize(Row)
        assert output is None
    else:
        report = reader.validate(Row)
    issue, = report.errors
    assert issue.code == "physical_type" and issue.path == ("amount",)
    return issue


def guide_examples(path):
    return re.findall(r"^\x60\x60\x60python\n(.*?)^\x60\x60\x60$", (DOCS / path).read_text(encoding="utf-8"), re.M | re.S)


def run_api_examples(value):
    namespace = {}
    for code in guide_examples("API.md"):
        if any(marker in code for marker in (
            "class Reading(", "class BudgetReading(", "check_schema(Reading", '.validate(Reading)\ntry:',
        )):
            if "class BudgetReading(" in code:
                code = code.replace('[{"value": 42}]', repr([{"value": value}]))
            exec(compile(code, "docs/API.md", "exec"), namespace)
    return namespace


def run_output_guide():
    for code in guide_examples("guide/RESOURCES.md"):
        if 'text_sources={"order_id": lc.Utf8}' in code:
            namespace = {}
            exec(compile(code, "docs/guide/RESOURCES.md", "exec"), namespace)
            return namespace["table"]
    pytest.fail("missing Arrow normalization example")


def troubleshoot_summary(rows):
    guide = (DOCS / "guide/TROUBLESHOOTING.md").read_text(encoding="utf-8")
    code, = re.findall(r"`(lc\.records\.read\(rows\)\.validate\([^\n`]+)`", guide)

    class Model(lc.ValidationModel):
        value: Annotated[int, lc.Gt(0)]

    return eval(code, {"lc": lc, "rows": rows, "Model": Model})


@pytest.mark.parametrize("operation", ["validate", "normalize"])
def test_arrow_clipped_nested_alias_uses_the_actual_field(operation):
    pa = pytest.importorskip("pyarrow")
    issue = nested_failure(pa, "a" * 500, operation)
    assert (issue.code, issue.path, issue.path_truncated) == ("lower_bound", ("data", "amount"), False)


def test_arrow_clipped_item_predicate_keeps_its_index():
    pa = pytest.importorskip("pyarrow")
    issue = predicate_failure(pa, "a" * 500, 4)
    assert (issue.code, issue.path, issue.path_truncated, issue.rule_id) == (
        "predicate_failed", ("items", 4), False, "positive",
    )


class DerivedGt(lc.Gt[int]):
    pass


@pytest.mark.parametrize("metadata", [
    lc.Gt, lc.NotBlank, lc.Nullable, lc.Field, lc.Int64, lc.Alias, DerivedGt, DerivedGt(0),
])
def test_settings_reject_unsupported_licanius_metadata(metadata):
    class Settings(lc.BaseSettings):
        value: Annotated[int | None, metadata] = None

    with pytest.raises(TypeError, match="Settings.value.*not supported"):
        Settings()


@pytest.mark.parametrize("operation", ["validate", "normalize", "check_schema"])
def test_arrow_capability_rejection_uses_the_logical_name(operation):
    assert rejected_text_operation("x" * 500, operation).path == ("count",)


@pytest.mark.parametrize("operation", ["validate", "normalize", "check_schema"])
def test_arrow_type_mismatch_recovers_original_column_spelling(operation):
    pa = pytest.importorskip("pyarrow")
    issue = metadata_finding(pa, "x" * 500, "supplied", operation)
    assert (issue.source_name, issue.source_index) == ("supplied", 1)


def test_unsupported_arrow_normalization_does_not_require_pyarrow():
    reason = rejected_text_operation("rowCount", "normalize")
    assert reason.operation is lc.ValidationOperation.NORMALIZE


@pytest.mark.parametrize("adapter", ["json", "records"])
def test_full_extra_source_name_does_not_mark_the_container_path_truncated(adapter):
    parent, extra = "p" * 200, "x" * 60

    class Detail(lc.ValidationModel):
        amount: int

    row_type = type("Row", (lc.ValidationModel,), {"__annotations__": {parent: Detail}})
    row = {parent: {"amount": 1, extra: 2}}
    reader = lc.json.read(json.dumps([row]).encode()) if adapter == "json" else lc.records.read([row])
    issue, = reader.validate(row_type).errors
    assert (issue.path, issue.source_name, issue.path_truncated, issue.render_path()) == ((parent,), extra, False, parent)


def test_predicate_wire_parity_prepares_the_python_fallback():
    schema = Batch.compile()
    with patch.object(_providers, "_native_diagnostic", return_value=None):
        publish = _execution.prepare_validation_report(
            _execution.Translator(schema._binding, "canonical"), 1, 1, 1024,
        )
        with patch.object(_execution, "check_data", wraps=_execution.check_data) as fallback:
            assert publish(predicate_wire("valid", True)).errors[0].rule_id == "valid"
            with pytest.raises(lc.AdapterProtocolError):
                publish(predicate_wire("bad-id", True))
        assert fallback.call_count == 2


def test_api_workspace_example_preserves_the_shared_example_model():
    pytest.importorskip("pyarrow")
    ns = run_api_examples(42)
    assert not lc.records.read_one({"value": 0}).validate(ns["Reading"]).valid


def test_current_guide_examples_use_the_reader_and_public_table_protocol():
    report = troubleshoot_summary([{"value": 0}, {"value": 1}])
    assert report.error_count == 1 and report.failure_summary[0].count == 1
    pytest.importorskip("pyarrow")
    assert run_output_guide().to_pylist() == [{"order_id": 42}, {"order_id": 43}]
