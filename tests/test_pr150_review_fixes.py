"""Regression cases for settings, bounded reader findings and workspace examples."""

import json
from dataclasses import replace
from pathlib import Path
from typing import Annotated, ClassVar
from unittest.mock import patch

import licanius as lc
import pytest

from licanius_api import _execution, _providers


class Item(lc.ValidationModel):
    quantity: int


class Batch(lc.ValidationModel):
    items: list[Item]


class Parent(lc.records.Settings):
    size: Annotated[int, lc.Gt(0)] = 1


class Direct(lc.BaseSettings):
    blob: Annotated[bytes, lc.OneOf(b"ok", b"yes")]
    text: Annotated[str, lc.MinLength(1)]
    count: Annotated[int, lc.Gt(0)] = 1
    ratio: Annotated[float, lc.MultipleOf(0.25)] = 0.25
    enabled: Annotated[bool, lc.Eq(True)] = True


def only_provider(name):
    original = _providers._provider_module

    def load(adapter):
        if adapter != name:
            raise ImportError(adapter)
        return original(adapter)

    return patch.object(_providers, "_provider_module", load)


def report_for(row, model, adapter, operation):
    reader = lc.json.read(json.dumps([row]).encode()) if adapter == "json" else lc.records.read([row])
    if operation == "normalize":
        report, _ = reader.normalize(model)
        return report
    return reader.validate(model)


@pytest.mark.parametrize("adapter", ["records", "json", "arrow"])
def test_scalar_settings_use_only_the_native_settings_provider(adapter, monkeypatch):
    cls = type("DirectSettings", (Direct,), {})
    native_cls = type("ReaderSettings", (getattr(lc, adapter).Settings, Direct), {})

    def no_reader(name):
        pytest.fail(f"settings attempted to bind a data reader for {name}")

    monkeypatch.setattr(_providers, "adapter_for", no_reader)
    with only_provider(adapter):
        for settings in (cls, native_cls):
            value = settings(blob=b"ok", text="\0" * 50_000)
            assert value.text == "\0" * 50_000
            for change, code in (
                ({"blob": b"other"}, "not_in_set"), ({"text": ""}, "min_length"),
                ({"count": 0}, "lower_bound"), ({"ratio": 0.3}, "not_multiple_of"),
                ({"enabled": False}, "not_equal"),
            ):
                with pytest.raises(lc.InvalidOptionError, match=code):
                    replace(value, **change)


@pytest.mark.parametrize("field", ["size", "max_rows", "formats"])
def test_class_variable_cannot_hide_a_settings_invariant(field):
    cls = type("Masked", (Parent,), {"__annotations__": {field: ClassVar[int]}, field: -1})
    with pytest.raises(TypeError, match=f"Masked.{field} hides an inherited settings check"):
        cls()

    class Unrelated(Parent):
        label: ClassVar[str] = "safe"

    assert replace(Unrelated(), size=2).label == "safe"


@pytest.mark.parametrize("operation", ["validate", "normalize"])
def test_unclipped_wire_path_is_bounded_after_name_translation(operation):
    name = "p" * 500
    detail = type("Detail", (lc.ValidationModel,), {
        "__annotations__": {name: Annotated[int, lc.Alias("x")]},
    })
    model = type("Row", (lc.ValidationModel,), {"__annotations__": {"data": detail}})
    row = {"data": {"x": "bad"}}
    record, = report_for(row, model, "records", operation).errors
    issue, = report_for(row, model, "json", operation).errors
    assert issue == record
    assert issue.path_truncated and issue.path[-1] != name
    assert len(issue.render_path().encode()) <= 256


@pytest.mark.parametrize("adapter", ["records", "json"])
def test_conflict_source_names_are_bounded(adapter):
    name = "q" * 500
    alias = "é" * 300
    model = type("Row", (lc.ValidationModel,), {
        "__annotations__": {name: Annotated[int, lc.Alias("x", accept=(alias,))]},
    })
    for row, code, original in (
        ({"x": 1, alias: 2}, "duplicate_field", alias),
        ({name: 1}, "forbidden_name", name),
    ):
        issue, = report_for(row, model, adapter, "validate").errors
        assert issue.code == code
        assert issue.source_name is not None and issue.source_name.endswith("…")
        assert original.startswith(issue.source_name[:-1])
        assert len(issue.source_name.encode()) <= 256


@pytest.mark.parametrize("width", [248, 253, 500])
def test_nested_extra_spelling_is_independent_of_clipped_alias(width):
    alias = "z" * width

    class Row(lc.ValidationModel):
        data: Annotated[Item, lc.Alias(alias)]

    row = {alias: {"quantity": 1, "unexpected": 2}}
    json_issue, = report_for(row, Row, "json", "normalize").errors
    record_issue, = report_for(row, Row, "records", "validate").errors
    assert json_issue == record_issue
    assert (json_issue.path, json_issue.source_name, json_issue.path_truncated) == (
        ("data",), "unexpected", False,
    )


@pytest.mark.parametrize("adapter", ["json", "arrow"])
def test_embedded_format_rejection_has_a_bounded_path(adapter):
    name = "q" * 500
    model = type("Row", (lc.ValidationModel,), {"__annotations__": {name: Item}})
    module = getattr(lc, adapter)
    reader = module.read(b"" if adapter == "json" else None, formats={name: lc.json.JsonFormat()})
    reason = reader.check_support(model, operation="normalize").reason
    assert reason is not None and reason.path is not None
    assert reason.path[0] != name and name.startswith(reason.path[0])
    assert len(reason.path[0].encode()) <= 256
    assert reader.estimate_workspace(model, operation="normalize") == reason
    assert reader.normalize(model)[0].unsupported == reason


def predicate_wire(rule_id, indexed):
    path, location = (("items", 0), (-1, 0)) if indexed else (("items",), (-1,))
    issue = (0, 0, "items", "predicate_failed", path, True, None, rule_id, location)
    return ("data", 1, 1, (issue,), 8, (("report", 8),), 1, (), None)


@pytest.mark.parametrize("native", [True, False])
def test_clipped_predicate_locations_require_a_valid_rule_and_index(native, monkeypatch):
    schema = Batch.compile()
    if native:
        assert _providers._native_diagnostic("check_validation_wire") is not None
    else:
        monkeypatch.setattr(_providers, "_native_diagnostic", lambda name: None)
    publish = _execution.prepare_validation_report(
        _execution.Translator(schema._binding, "canonical"), 1, 1, 1024,
    )
    for rule, indexed in (("bad-id", True), ("1bad", True), ("valid", False)):
        with pytest.raises(lc.AdapterProtocolError):
            publish(predicate_wire(rule, indexed))
    issue, = publish(predicate_wire("valid_1", True)).errors
    assert (issue.rule_id, issue.path) == ("valid_1", ("items", 0))


def test_workspace_guide_example_runs_as_written():
    guide = Path(__file__).resolve().parents[1] / "docs/guide/RESOURCES.md"
    code = guide.read_text(encoding="utf-8").split("<!-- typecheck -->\n```python\n", 1)[1].split("```")[0]
    exec(compile(code, str(guide), "exec"), {})
