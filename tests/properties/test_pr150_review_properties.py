"""Generated boundaries for PR 150's settings and report changes."""

from typing import Annotated, ClassVar
from unittest.mock import patch

import licanius as lc
import pytest
from hypothesis import given
from hypothesis import strategies as st

from test_pr150_review_fixes import Batch, Direct, Item, Parent, only_provider, predicate_wire, report_for
from licanius_api import _execution, _providers


@given(
    st.sampled_from(("records", "json", "arrow")),
    st.sampled_from((b"ok", b"yes")) | st.binary(max_size=6),
    st.text(alphabet="aé\0🌱", max_size=10),
)
def test_native_scalar_settings_have_the_same_domains_on_all_adapters(adapter, blob, text):
    settings = type("Settings", (Direct,), {})
    with only_provider(adapter):
        if blob in (b"ok", b"yes") and text:
            assert settings(blob=blob, text=text).blob == blob
        else:
            with pytest.raises(lc.InvalidOptionError, match="not_in_set" if blob not in (b"ok", b"yes") else "min_length"):
                settings(blob=blob, text=text)


@given(st.sampled_from(("size", "max_rows")), st.integers())
def test_checked_fields_cannot_be_masked_by_class_variables(field, value):
    cls = type("Masked", (Parent,), {"__annotations__": {field: ClassVar[int]}, field: value})
    with pytest.raises(TypeError, match="hides an inherited settings check"):
        cls()


@given(st.integers(250, 550), st.sampled_from(("q", "é", "🌱")), st.sampled_from(("validate", "normalize")))
def test_logical_path_is_bounded_after_translation(width, ch, operation):
    name = "x" + width * ch
    model = type("Row", (lc.ValidationModel,), {
        "__annotations__": {name: Annotated[int, lc.Alias("x")]},
    })
    for adapter in ("json", "records"):
        issue, = report_for({"x": "bad"}, model, adapter, operation).errors
        display_size = len(name.encode()) + (0 if name.isascii() else 4)
        assert issue.path_truncated == (display_size > 256)
        assert name.startswith(issue.path[0])
        assert len(issue.path[0].encode()) <= (253 if issue.path_truncated else 256)
        assert len(issue.render_path().encode()) <= 256


@given(st.sampled_from(("json", "records")), st.sampled_from(("é", "🌱", "q")), st.integers(258, 512))
def test_conflicting_input_names_keep_a_bounded_utf8_prefix(adapter, ch, width):
    alias = ch * width

    class Row(lc.ValidationModel):
        quantity: Annotated[int, lc.Alias("qty", accept=(alias,))]

    issue, = report_for({"qty": 1, alias: 2}, Row, adapter, "normalize").errors
    assert issue.source_name is not None and alias.startswith(issue.source_name.removesuffix("…"))
    assert len(issue.source_name.encode()) <= 256


@given(st.integers(244, 510), st.text(alphabet="éq🌱", min_size=1, max_size=30), st.booleans())
def test_extra_field_reports_agree_across_readers(width, extra, normalize):
    name = "z" * width

    class Row(lc.ValidationModel):
        data: Annotated[Item, lc.Alias(name)]

    row = {name: {"quantity": 1, extra: 2}}
    operation = "normalize" if normalize else "validate"
    json_issue, = report_for(row, Row, "json", operation).errors
    record_issue, = report_for(row, Row, "records", operation).errors
    assert json_issue == record_issue
    assert json_issue.path == ("data",) and json_issue.source_name == extra


@given(st.integers(258, 400), st.sampled_from(("json", "arrow")), st.sampled_from(("q", "é", "🌱")))
def test_format_rejection_bounds_python_names(width, adapter, ch):
    name = ch * width
    model = type("Row", (lc.ValidationModel,), {"__annotations__": {name: Item}})
    reader = getattr(lc, adapter).read(b"[]" if adapter == "json" else None, formats={name: lc.json.JsonFormat()})
    reason = reader.check_support(model).reason
    assert reason is not None and reason.path is not None
    assert name.startswith(reason.path[0]) and len(reason.path[0].encode()) <= 256


@given(st.text(alphabet="abc12_-.", min_size=1, max_size=64), st.booleans())
def test_predicate_wire_rules_and_location_shape_agree(rule, indexed):
    schema = Batch.compile()
    valid = indexed and not rule[0].isdigit() and all(ch.isalnum() or ch == "_" for ch in rule)
    native_checker = _providers._native_diagnostic
    assert native_checker("check_validation_wire") is not None
    for checker in (native_checker, lambda name: None):
        with patch.object(_providers, "_native_diagnostic", checker):
            publish = _execution.prepare_validation_report(
                _execution.Translator(schema._binding, "canonical"), 1, 1, 1024,
            )
            if valid:
                assert publish(predicate_wire(rule, indexed)).errors[0].rule_id == rule
            else:
                with pytest.raises(lc.AdapterProtocolError):
                    publish(predicate_wire(rule, indexed))


@given(st.integers(0, 20), st.lists(st.integers(), max_size=5))
def test_narrowed_workspace_estimate_can_be_reused(cap, values):
    class Value(lc.ValidationModel):
        number: int

    reader = lc.records.read([{"number": number} for number in values])
    options = lc.ValidationOptions(max_errors=cap)
    estimate = reader.estimate_workspace(Value, options=options)
    assert isinstance(estimate, lc.WorkspaceEstimate) and estimate.required_bytes is not None
    report = reader.validate(Value, options=lc.ValidationOptions(max_errors=cap, max_workspace_bytes=estimate.required_bytes))
    assert report.workspace.managed_bytes == estimate.required_bytes
