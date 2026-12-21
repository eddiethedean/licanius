"""Generated Arrow cases for projection of opaque C Data and Stream sources."""

from hypothesis import given, strategies as st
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
def test_ignored_capsule_fields_require_valid_nested_names(suffix, operation, transport):
    assert_ignored_nested_name_rejected(pytest.importorskip("pyarrow"), b"\xff" + suffix, operation, transport)


@given(st.binary(max_size=32), st.sampled_from((
    ("check_schema", "struct"), ("check_schema", "schema"),
    ("validate", "stream"), ("normalize", "array"), ("normalize", "chunked"),
)))
def test_extension_metadata_bytes_stay_opaque(payload, route):
    operation, form = route
    assert_opaque_extension_mismatch(pytest.importorskip("pyarrow"), form, payload, operation)


@given(st.sampled_from(("int64", "int32", "string", "uint64")), st.booleans())
def test_capsule_schema_wins_over_advertised_pyarrow_metadata(wrong_type, matching):
    pa = pytest.importorskip("pyarrow")
    integer = pa.int64()
    wrong = getattr(pa, wrong_type)()
    assert_capsule_schema_is_authoritative(
        pa, integer if matching else wrong, wrong if matching else integer, matching or wrong == integer,
    )


@given(DATA_OPS, st.sampled_from(("chunked", "stream", "array")), st.integers(0, 5))
def test_null_roots_respect_metadata_and_batch_precedence(operation, transport, earlier):
    assert_null_root_precedence(pytest.importorskip("pyarrow"), operation, transport, earlier)


@given(st.text(alphabet="abcé", max_size=12), st.booleans(),
       st.sampled_from(("validate", "normalize", "check_schema")))
def test_nul_in_an_accepted_spelling_prevents_arrow_acquisition(suffix, nested, operation):
    assert_alternate_nul_is_unsupported("alternate\0" + suffix, nested, operation)


@given(st.integers(32, 200), st.sampled_from(("capsule", "visible")))
def test_source_width_drives_a_checked_name_binding_peak(width, transport):
    assert_wide_binding_reserves_workspace(pytest.importorskip("pyarrow"), width, transport)


@given(st.data(), st.sampled_from(("array", "stream")))
def test_struct_root_slices_preserve_the_logical_span_and_buffer(data, transport):
    rows = data.draw(st.lists(st.integers(-100, 100), min_size=2, max_size=20))
    offset = data.draw(st.integers(0, len(rows)))
    length = data.draw(st.integers(0, len(rows) - offset))
    assert_sliced_root(pytest.importorskip("pyarrow"), rows, offset, length, transport)


@given(st.integers(1, 32), st.sampled_from(("max_batches", "max_output_bytes")),
       st.sampled_from(("array", "stream")))
def test_arrow_failure_releases_producer_owners_before_exception_handler(size, cause, transport):
    assert_failed_normalization_releases_exports(pytest.importorskip("pyarrow"), size, cause, transport)


@given(st.integers(0, 6), DATA_OPS)
def test_visible_stream_limits_take_precedence_over_excess_batch_schema(batches, operation):
    assert_visible_limit_skips_schema(pytest.importorskip("pyarrow"), batches, operation)


@given(st.data(), st.sampled_from(("array", "stream")))
def test_normalization_rejects_invalid_null_counts_across_root_windows(data, transport):
    values = data.draw(st.lists(st.integers(-20, 20), min_size=2, max_size=15))
    values[data.draw(st.integers(0, len(values) - 1))] = None
    declared_nulls = data.draw(st.integers(2, len(values)))
    offset = data.draw(st.integers(0, len(values) - 1))
    length = data.draw(st.integers(1, len(values) - offset))
    assert_original_child_layout_checked(
        pytest.importorskip("pyarrow"), values, declared_nulls, offset, length, transport,
    )


@given(st.integers(32, 160), st.sampled_from((
    ("check_schema", "metadata"), ("validate", "array"), ("validate", "stream"),
    ("normalize", "array"), ("normalize", "stream"),
)))
def test_binding_budget_failure_drops_the_schema_even_when_retaining_the_error(width, route):
    assert_name_budget_releases_schema(pytest.importorskip("pyarrow"), width, *route)


@given(st.integers(1, 6), st.booleans(), st.sampled_from(("assembly", "projection")))
def test_failed_normalized_table_construction_releases_every_input_batch(batches, coerce, stage):
    assert_output_failure_releases_batches(pytest.importorskip("pyarrow"), batches, coerce, stage)
