"""Generated checks for Arrow names, metadata estimates and settings declarations."""

from typing import Annotated

from hypothesis import given, strategies as st
import licanius as lc
import pytest

from test_pr150_arrow_schema_and_settings import (
    arrow_names_source, interval_model, interval_reason, matching_metadata_workspace,
    peak_arrow_name_allocations, read_result,
)


@given(st.text(alphabet="éa.", min_size=1, max_size=30),
       st.sampled_from((("array", "validate"), ("chunked", "normalize"),
                        ("field", "check_schema"), ("type", "check_schema"))))
def test_arrow_names_cannot_match_a_prefix_before_nul(suffix, route):
    pa = pytest.importorskip("pyarrow")
    shape, operation = route
    with pytest.raises(lc.UnsupportedInputError, match="NUL"):
        read_result(arrow_names_source(pa, "count\0" + suffix, shape), operation)


@given(st.integers(64 * 1024, 512 * 1024), st.sampled_from(("e", "é", "🌱")))
def test_arrow_name_length_does_not_scale_python_allocations(width, char):
    pa = pytest.importorskip("pyarrow")
    peak, report = peak_arrow_name_allocations(pa, char * width)
    assert peak < 48 * 1024
    assert report.error_count == 2 and report.errors == ()


@given(st.booleans(), st.sampled_from((lc.DayTimeInterval, lc.YearMonthInterval)),
       st.text(alphabet="abcxyz", min_size=1, max_size=20))
def test_interval_output_reason_uses_the_declared_path(nested, interval, name):
    model, path = interval_model(interval, nested, name)
    assert interval_reason(model).path == path


@given(st.binary(max_size=24), st.sampled_from((("array", "validate"), ("chunked", "normalize"),
                                               ("field", "check_schema"), ("schema", "check_schema"))))
def test_arrow_invalid_name_bytes_keep_the_public_exception(suffix, route):
    shape, operation = route
    pa = pytest.importorskip("pyarrow")
    with pytest.raises(lc.UnsupportedInputError, match="invalid UTF-8"):
        read_result(arrow_names_source(pa, b"\xff" + suffix, shape), operation)


@given(st.sampled_from(("flat", "nested", "exact", "text")), st.integers(0, 130),
       st.integers(1, 32), st.booleans())
def test_workspace_estimate_is_exact_for_matching_arrow_metadata(layout, cap, workers, summarize):
    matching_metadata_workspace(pytest.importorskip("pyarrow"), layout, cap, workers, summarize)


@given(st.sampled_from((lc.PositiveInt, lc.NonEmptyStr, lc.NonNegativeInt)), st.none() | st.integers())
def test_alias_metadata_never_becomes_an_unconstrained_setting(alias, value):
    class Settings(lc.BaseSettings):
        limit: Annotated[int | None, alias]

    with pytest.raises(TypeError, match="Settings.limit"):
        Settings(limit=value)


@given(st.sampled_from(("__init__", "__post_init__")),
       st.sampled_from((lc.BaseSettings, lc.records.Settings, lc.json.Settings, lc.arrow.Settings)))
def test_reserved_hook_annotations_fail_for_every_settings_family(hook, base):
    with pytest.raises(TypeError, match="cannot declare"):
        type("Settings", (base,), {"__annotations__": {hook: int}})
