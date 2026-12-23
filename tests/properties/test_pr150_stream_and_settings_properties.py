"""Generated boundary coverage for Arrow streams and immutable reader settings."""

from dataclasses import field
from typing import Annotated

from hypothesis import example, given, strategies as st
import licanius as lc
import pytest

from test_pr150_stream_and_settings import (
    Aliased, Direct, ForeignHook, Ignored, Pair, Projected, arrow_report,
    extra_path_issues, nul_source, stream_source,
)


_OPERATIONS = st.sampled_from(("validate", "normalize", "check_schema"))


@given(st.text(alphabet="xyé", max_size=24), st.booleans(), _OPERATIONS)
@example("hidden", True, "validate")
@example("hidden", True, "normalize")
@example("hidden", True, "check_schema")
@example("hidden", False, "validate")
@example("hidden", False, "normalize")
@example("hidden", False, "check_schema")
def test_visible_nul_source_never_validates_as_its_prefix(suffix, nested, operation):
    pa = pytest.importorskip("pyarrow")
    table, model = nul_source(pa, suffix, nested)
    with pytest.raises(lc.UnsupportedInputError, match="NUL"):
        arrow_report(table, model, operation)


@given(st.integers(-100, 100), st.integers(-100, 100), st.booleans(), st.booleans())
def test_only_stable_streams_normalize_in_declared_column_order(left, right, projected, coerce):
    pa = pytest.importorskip("pyarrow")
    model = Projected if projected else Pair
    kwargs = {"text_sources": {"left": lc.Utf8, "right": lc.Utf8}} if coerce else {}
    stable = stream_source(pa, left, right, projected=projected, coerce=coerce, drift=False)
    report, table = lc.arrow.read(stable, **kwargs).normalize(model, coerce=coerce)
    assert report.valid and table.to_pylist() == [{"left": left, "right": right}] * 2
    changed = stream_source(pa, left, right, projected=projected, coerce=coerce, drift=True)
    with pytest.raises(lc.ProducerError):
        lc.arrow.read(changed, **kwargs).normalize(model, coerce=coerce)


@given(st.lists(st.sampled_from(("a", "b", "x")), min_size=1, max_size=12),
       st.integers(0, 12), _OPERATIONS)
def test_duplicate_cap_matches_source_order_oracle(names, cap, operation):
    pa = pytest.importorskip("pyarrow")
    names.insert(0, "x")
    seen = set()
    duplicates = []
    for index, name in enumerate(names):
        if name in seen:
            duplicates.append((index, name))
        seen.add(name)
    table = pa.Table.from_arrays([[1]] * len(names), names=names)
    options = lc.ValidationOptions(max_errors=cap, summarize=True)
    result = arrow_report(table, Ignored, operation, options=options)
    assert result.error_count == len(duplicates)
    assert [(issue.source_index, issue.source_name) for issue in result.errors] == duplicates[:cap]
    expected = (lc.FailureCount(None, None, "duplicate_field", len(duplicates)),) if duplicates else ()
    assert result.failure_summary == expected


@given(st.integers(2, 8), st.integers(0, 8), _OPERATIONS, st.booleans())
def test_unused_spelling_keeps_ambiguous_metadata_identical(repeats, cap, operation, bad_type):
    pa = pytest.importorskip("pyarrow")
    table = pa.Table.from_arrays(([[0]] if not bad_type else [["bad"]]) + [[1]] * (repeats - 1),
                                 names=["x"] * repeats)
    options = lc.ValidationOptions(max_errors=cap, summarize=True)
    original = arrow_report(table, Direct, operation, options=options)
    rebound = arrow_report(table, Aliased, operation, options=options)
    assert rebound.error_count == original.error_count == repeats - 1
    assert rebound.errors == original.errors and rebound.failure_summary == original.failure_summary


@given(st.integers(230, 270), st.integers(250, 300), st.booleans())
@example(256, 257, True)
@example(256, 257, False)
def test_extra_and_container_receive_independent_utf8_budgets(parent_width, extra_width, normalize):
    parent, extra = "p" * parent_width, "x" * extra_width
    untruncated_source = extra_path_issues(parent, "unknown", normalize)
    for issue, control in zip(extra_path_issues(parent, extra, normalize), untruncated_source, strict=True):
        assert issue.path == control.path
        assert parent.startswith(issue.path[0])
        if parent_width <= 256:
            assert issue.path == (parent,)
            assert issue.render_path() == parent
        assert issue.path_truncated == (parent_width > 256)
        assert issue.source_name == (extra if extra_width <= 256 else extra[:253] + "…")


@pytest.mark.parametrize("metadata", [
    lc.Gt, lc.NotBlank, lc.Nullable, lc.Field, lc.Int64, lc.Alias,
    lc.PositiveInt, lc.NonEmptyStr, lc.NonNegativeInt, lc.Gt[int], lc.OneOf[int], lc.Eq[int],
])
@given(value=st.none() | st.integers())
def test_malformed_settings_metadata_is_rejected_independently_of_value(metadata, value):
    class Settings(lc.BaseSettings):
        value: Annotated[int | None, metadata]

    with pytest.raises(TypeError, match="Settings.value.*not supported"):
        Settings(value=value)


@given(st.sampled_from((lc.records.Settings, lc.json.Settings, lc.arrow.Settings)))
def test_custom_hook_rejected_for_each_settings_namespace(base):
    with pytest.raises(TypeError, match="custom __post_init__"):
        type("Settings", (ForeignHook, base), {})


@given(st.booleans(), st.integers())
def test_default_and_required_dataclass_fields_can_only_be_keyword_only(required, value):
    entry = field(kw_only=False) if required else field(kw_only=False, default=value)
    with pytest.raises(TypeError, match="keyword-only"):
        type("Settings", (lc.BaseSettings,), {"__annotations__": {"size": int}, "size": entry})


class Address(lc.ValidationModel):
    postal_code: Annotated[int, lc.Alias("postalCode")]


class Order(lc.ValidationModel):
    shipping_address: Address


@given(st.lists(st.booleans(), max_size=12))
@example([])
@example([True, False, True, False])
def test_missing_alias_summary_and_workspace_match_records(present):
    rows = [{"shipping_address": {"postalCode": 1} if value else {}} for value in present]
    reader = lc.records.read(rows)
    options = lc.ValidationOptions(summarize=True)
    estimate = reader.estimate_workspace(Order, options=options)
    result = reader.validate(Order, options=options)
    assert isinstance(estimate, lc.WorkspaceEstimate)
    assert estimate.required_bytes == result.workspace.managed_bytes
    missing = [i for i, value in enumerate(present) if not value]
    assert result.error_count == len(missing)
    assert [(e.row, e.path, e.code, e.source_name) for e in result.errors] == [
        (i, ("shipping_address", "postal_code"), "missing_field", None) for i in missing
    ]
    summary = (lc.FailureCount(0, "shipping_address", "missing_field", len(missing)),) if missing else ()
    assert result.failure_summary == summary
