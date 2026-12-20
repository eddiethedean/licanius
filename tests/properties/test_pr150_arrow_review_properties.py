"""Generated coverage for Arrow reporting and reader documentation."""

import json
from typing import Annotated

import licanius as lc
import pytest
from hypothesis import given
from hypothesis import strategies as st

from test_pr150_arrow_review_fixes import (
    metadata_finding, nested_failure, predicate_failure, rejected_text_operation, run_api_examples, troubleshoot_summary,
)


@given(st.integers(265, 540), st.sampled_from(("a", "x", "z")), st.sampled_from(("validate", "normalize")))
def test_clipped_arrow_aliases_preserve_field_attribution(length, char, operation):
    pa = pytest.importorskip("pyarrow")
    issue = nested_failure(pa, char * length, operation)
    assert issue.field_index == 0 and issue.path == ("data", "amount") and not issue.path_truncated


@given(st.integers(258, 510), st.integers(0, 12))
def test_arrow_predicate_locations_preserve_the_failing_item(width, index):
    pa = pytest.importorskip("pyarrow")
    issue = predicate_failure(pa, "a" * width, index)
    assert issue.path == ("items", index) and issue.rule_id == "positive"


@given(st.sampled_from((lc.Gt, lc.NotBlank, lc.Nullable, lc.Field, lc.Int64, lc.Alias)), st.none() | st.integers())
def test_malformed_settings_metadata_is_rejected_independently_of_value(metadata, value):
    class Settings(lc.BaseSettings):
        value: Annotated[int | None, metadata]

    with pytest.raises(TypeError, match="Settings.value"):
        Settings(value=value)


@given(st.text(alphabet="qé🌱", min_size=1, max_size=280), st.sampled_from(("validate", "normalize", "check_schema")))
def test_arrow_name_blockers_use_the_same_python_path_for_every_operation(alias, operation):
    # Arrow C Data cannot carry a NUL in a field name. The prefix can exceed its display budget.
    class Row(lc.ValidationModel):
        quantity: Annotated[int, lc.Alias(alias + "\0suffix")]

    reader = lc.arrow.read(None)
    reason = reader.check_support(Row, operation=operation).reason
    assert reason is not None and reason.feature == "arrow_field_name" and reason.path == ("quantity",)
    assert reader.estimate_workspace(Row, operation=operation) == reason


@given(st.integers(260, 500), st.text(alphabet="qé🌱", min_size=1, max_size=16),
       st.sampled_from(("validate", "normalize", "check_schema")))
def test_arrow_metadata_reports_the_original_spelling_after_rebinding(width, supplied, operation):
    pa = pytest.importorskip("pyarrow")
    issue = metadata_finding(pa, "x" * width, supplied, operation)
    assert (issue.source_name, issue.source_index) == (supplied, 1)


@given(st.text(alphabet="qé", min_size=1, max_size=24))
def test_unsupported_arrow_normalize_never_attempts_to_load_pyarrow(alias):
    reason = rejected_text_operation(alias, "normalize")
    assert reason.path == ("count",) and reason.operation is lc.ValidationOperation.NORMALIZE


@given(st.integers(178, 240), st.integers(80, 180), st.booleans())
def test_extra_name_budget_is_independent_of_container_path_budget(parent_size, extra_size, normalize):
    class Detail(lc.ValidationModel):
        amount: int

    parent, extra = "q" * parent_size, "e" * extra_size
    model = type("Row", (lc.ValidationModel,), {"__annotations__": {parent: Detail}})
    row = {parent: {"amount": 1, extra: 2}}
    for reader in (lc.json.read(json.dumps([row]).encode()), lc.records.read([row])):
        report = reader.normalize(model)[0] if normalize else reader.validate(model)
        issue, = report.errors
        assert issue.source_name == extra and issue.path == (parent,)
        assert not issue.path_truncated and issue.render_path() == parent


# The predicate protocol parity property lives in test_pr150_review_properties.py.
@given(st.integers(min_value=-(1 << 63), max_value=(1 << 63) - 1))
def test_workspace_example_input_cannot_change_the_shared_api_example(value):
    pytest.importorskip("pyarrow")
    ns = run_api_examples(value)
    assert ns["budget_records"] == [{"value": value}]
    assert ns["records"] == [{"value": 2}, {"value": 0}]


@given(st.lists(st.integers(-10, 10), max_size=12))
def test_troubleshooting_summary_example_runs_with_decoded_rows(values):
    report = troubleshoot_summary([{"value": value} for value in values])
    expected = sum(value <= 0 for value in values)
    assert report.error_count == expected
    assert report.failure_summary is not None
    assert sum(group.count for group in report.failure_summary) == expected
