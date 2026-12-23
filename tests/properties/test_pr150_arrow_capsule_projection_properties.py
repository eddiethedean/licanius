"""Generated Arrow cases for projection of opaque C Data and Stream sources."""

from hypothesis import example, given, strategies as st
import pytest

from test_pr150_arrow_capsule_projection import (
    assert_alternate_nul_is_unsupported, assert_capsule_schema_is_authoritative,
    assert_failed_normalization_releases_exports, assert_ignored_nested_name_rejected,
    assert_name_budget_releases_schema, assert_null_root_precedence,
    assert_original_child_layout_checked, assert_output_failure_releases_batches,
    assert_opaque_extension_mismatch, assert_wide_binding_reserves_workspace,
    assert_sliced_root, assert_visible_limit_skips_schema,
)

DATA_OPS = st.sampled_from(("validate", "normalize"))


@given(st.binary(max_size=30), DATA_OPS, st.sampled_from(("array", "stream")))
@example(b"", "validate", "array")
@example(b"", "validate", "stream")
@example(b"", "normalize", "array")
@example(b"", "normalize", "stream")
def test_ignored_capsule_fields_require_valid_nested_names(suffix, operation, transport):
    assert_ignored_nested_name_rejected(pytest.importorskip("pyarrow"), b"\xff" + suffix, operation, transport)


@given(st.binary(max_size=32), st.sampled_from((
    ("check_schema", "struct"), ("check_schema", "schema"),
    ("validate", "stream"), ("normalize", "array"), ("normalize", "chunked"),
)))
def test_extension_metadata_bytes_stay_opaque(payload, route):
    operation, form = route
    assert_opaque_extension_mismatch(pytest.importorskip("pyarrow"), form, payload, operation)


@pytest.mark.parametrize("actual, advertised, valid", [
    ("int64", "int64", True),
    ("int64", "string", True),
    ("string", "int64", False),
    ("int32", "int64", False),
    ("int64", "int32", True),
    ("uint64", "int64", False),
    ("int64", "uint64", True),
])
def test_capsule_schema_wins_over_advertised_pyarrow_metadata(actual, advertised, valid):
    pa = pytest.importorskip("pyarrow")
    assert_capsule_schema_is_authoritative(pa, getattr(pa, actual)(), getattr(pa, advertised)(), valid)


@given(DATA_OPS, st.sampled_from(("chunked", "stream", "array")), st.integers(0, 5))
@example("validate", "array", 2)
@example("validate", "stream", 2)
@example("validate", "chunked", 2)
@example("normalize", "array", 2)
@example("normalize", "stream", 2)
@example("normalize", "chunked", 2)
def test_null_roots_respect_metadata_and_batch_precedence(operation, transport, earlier):
    assert_null_root_precedence(pytest.importorskip("pyarrow"), operation, transport, earlier)


@given(st.text(alphabet="abcé", max_size=12).map(lambda suffix: "alternate\0" + suffix),
       st.booleans(), st.sampled_from(("validate", "normalize", "check_schema")))
@example("old\0name", True, "validate")
@example("old\0name", True, "normalize")
@example("old\0name", True, "check_schema")
@example("old\0name", False, "validate")
@example("old\0name", False, "normalize")
@example("old\0name", False, "check_schema")
def test_nul_in_an_accepted_spelling_prevents_arrow_acquisition(name, nested, operation):
    assert_alternate_nul_is_unsupported(name, nested, operation)


@given(st.integers(32, 200), st.sampled_from(("capsule", "visible")))
@example(500, "capsule")
@example(500, "visible")
def test_source_width_drives_a_checked_name_binding_peak(width, transport):
    assert_wide_binding_reserves_workspace(pytest.importorskip("pyarrow"), width, transport)


@st.composite
def root_windows(draw):
    rows = draw(st.lists(st.integers(-100, 100), min_size=2, max_size=20))
    offset = draw(st.integers(0, len(rows)))
    length = draw(st.integers(0, len(rows) - offset))
    return rows, offset, length


@given(root_windows(), st.sampled_from(("array", "stream")))
@example(([4, 6, 8, 9], 0, 0), "array")
@example(([4, 6, 8, 9], 0, 0), "stream")
@example(([4, 6, 8, 9], 0, 2), "array")
@example(([4, 6, 8, 9], 0, 2), "stream")
@example(([4, 6, 8, 9], 1, 2), "array")
@example(([4, 6, 8, 9], 1, 2), "stream")
def test_struct_root_slices_preserve_the_logical_span_and_buffer(window, transport):
    assert_sliced_root(pytest.importorskip("pyarrow"), *window, transport)


@given(st.integers(1, 32), st.sampled_from(("max_batches", "max_output_bytes")),
       st.sampled_from(("array", "stream")))
@example(30, "max_batches", "array")
@example(30, "max_batches", "stream")
@example(30, "max_output_bytes", "array")
@example(30, "max_output_bytes", "stream")
def test_arrow_failure_releases_producer_owners_before_exception_handler(size, cause, transport):
    assert_failed_normalization_releases_exports(pytest.importorskip("pyarrow"), size, cause, transport)


@given(st.integers(0, 6), DATA_OPS)
@example(1, "validate")
@example(1, "normalize")
def test_visible_stream_limits_take_precedence_over_excess_batch_schema(batches, operation):
    assert_visible_limit_skips_schema(pytest.importorskip("pyarrow"), batches, operation)


@st.composite
def malformed_root_windows(draw):
    values = draw(st.lists(st.integers(-20, 20), min_size=2, max_size=15))
    values[draw(st.integers(0, len(values) - 1))] = None
    declared_nulls = draw(st.integers(2, len(values)))
    offset = draw(st.integers(0, len(values) - 1))
    length = draw(st.integers(1, len(values) - offset))
    return values, declared_nulls, offset, length


@given(malformed_root_windows(), st.sampled_from(("array", "stream")))
@example(([5, None, 2], 2, 1, 1), "array")
@example(([5, None, 2], 2, 1, 1), "stream")
def test_normalization_rejects_invalid_null_counts_across_root_windows(window, transport):
    assert_original_child_layout_checked(pytest.importorskip("pyarrow"), *window, transport)


@given(st.integers(32, 160), st.sampled_from((
    ("check_schema", "metadata"), ("validate", "array"), ("validate", "stream"),
    ("normalize", "array"), ("normalize", "stream"),
)))
@example(100, ("check_schema", "metadata"))
@example(100, ("validate", "array"))
@example(100, ("validate", "stream"))
@example(100, ("normalize", "array"))
@example(100, ("normalize", "stream"))
def test_binding_budget_failure_drops_the_schema_even_when_retaining_the_error(width, route):
    assert_name_budget_releases_schema(pytest.importorskip("pyarrow"), width, *route)


@given(st.integers(1, 6), st.booleans(), st.sampled_from(("assembly", "projection")))
@example(2, True, "assembly")
@example(2, True, "projection")
@example(2, False, "assembly")
@example(2, False, "projection")
def test_failed_normalized_table_construction_releases_every_input_batch(batches, coerce, stage):
    assert_output_failure_releases_batches(pytest.importorskip("pyarrow"), batches, coerce, stage)
