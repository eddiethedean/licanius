"""Generated coverage for Arrow reporting and reader documentation."""

import json
from typing import Annotated

import licanius as lc
import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from test_pr150_arrow_review_fixes import (
    metadata_finding, nested_failure, predicate_failure, rejected_text_operation,
)


@given(st.integers(265, 540), st.sampled_from(("a", "x", "z")), st.sampled_from(("validate", "normalize")))
@example(500, "a", "validate")
@example(500, "a", "normalize")
def test_clipped_arrow_aliases_preserve_field_attribution(length, char, operation):
    pa = pytest.importorskip("pyarrow")
    issue = nested_failure(pa, char * length, operation)
    assert issue.code == "lower_bound"
    assert issue.field_index == 0 and issue.path == ("data", "amount") and not issue.path_truncated


@given(st.integers(258, 510), st.integers(0, 12))
@example(500, 4)
def test_arrow_predicate_locations_preserve_the_failing_item(width, index):
    pa = pytest.importorskip("pyarrow")
    issue = predicate_failure(pa, "a" * width, index)
    assert issue.code == "predicate_failed" and not issue.path_truncated
    assert issue.path == ("items", index) and issue.rule_id == "positive"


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
@example(500, "supplied", "validate")
@example(500, "supplied", "normalize")
@example(500, "supplied", "check_schema")
def test_arrow_metadata_reports_the_original_spelling_after_rebinding(width, supplied, operation):
    pa = pytest.importorskip("pyarrow")
    issue = metadata_finding(pa, "x" * width, supplied, operation)
    assert (issue.source_name, issue.source_index) == (supplied, 1)


@given(st.text(alphabet="qé", min_size=1, max_size=24),
       st.sampled_from(("validate", "normalize", "check_schema")))
@example("rowCount", "normalize")
@example("x" * 500, "validate")
@example("x" * 500, "normalize")
@example("x" * 500, "check_schema")
def test_unsupported_arrow_text_rejected_before_loading_pyarrow(alias, operation):
    reason = rejected_text_operation(alias, operation)
    assert reason.path == ("count",)
    assert reason.operation is lc.ValidationOperation(operation)


@given(st.integers(178, 240).map(lambda n: "q" * n), st.integers(80, 180).map(lambda n: "e" * n), st.booleans())
@example("p" * 200, "x" * 60, False)
def test_extra_name_budget_is_independent_of_container_path_budget(parent, extra, normalize):
    class Detail(lc.ValidationModel):
        amount: int

    model = type("Row", (lc.ValidationModel,), {"__annotations__": {parent: Detail}})
    row = {parent: {"amount": 1, extra: 2}}
    for reader in (lc.json.read(json.dumps([row]).encode()), lc.records.read([row])):
        report = reader.normalize(model)[0] if normalize else reader.validate(model)
        issue, = report.errors
        assert issue.source_name == extra and issue.path == (parent,)
        assert not issue.path_truncated and issue.render_path() == parent


class PositiveReading(lc.ValidationModel):
    value: Annotated[int, lc.Gt(0)]


@given(st.lists(st.integers(-10, 10), max_size=12), st.sampled_from((0, 1, 100)))
@example([], 0)
@example([0, 1, -2], 1)
def test_reading_summary_counts_all_invalid_rows(values, cap):
    rows = [{"value": value} for value in values]
    options = lc.ValidationOptions(summarize=True, max_errors=cap)
    report = lc.records.read(rows).validate(PositiveReading, options=options)
    failures = [i for i, value in enumerate(values) if value <= 0]
    assert report.error_count == len(failures)
    assert [(e.row, e.path, e.code) for e in report.errors] == [
        (i, ("value",), "lower_bound") for i in failures[:cap]
    ]
    summary = (lc.FailureCount(0, "value", "lower_bound", len(failures)),) if failures else ()
    assert report.failure_summary == summary
