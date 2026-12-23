"""Generated cases for the Arrow source boundary and wrapped settings metadata."""

from typing import Annotated

from hypothesis import example, given, strategies as st
import licanius as lc
import pytest

from test_pr150_arrow_source_boundary import (
    Projected, Row, arrow_operation, assert_extension_metadata_stays_opaque,
    assert_invalid_union_metadata, assert_null_root_rejected, assert_rebound_nul,
    assert_root_extension_rejected, assert_stream_exception_preserved, peak_rebound_allocations,
)

OPERATIONS = st.sampled_from(("check_schema", "validate", "normalize"))
DATA_OPERATIONS = st.sampled_from(("validate", "normalize"))


@given(st.text(alphabet="abcé🌱", min_size=1, max_size=50), st.booleans())
def test_rebound_visible_struct_names_never_accept_a_nul_prefix(suffix, wrapped):
    assert_rebound_nul(pytest.importorskip("pyarrow"), "count\0" + suffix, wrapped)


@given(OPERATIONS, st.text(alphabet="xyz", min_size=1, max_size=30), st.binary(min_size=1, max_size=20))
@example("validate", "ignored", b"unregistered.root")
@example("normalize", "ignored", b"unregistered.root")
@example("check_schema", "ignored", b"unregistered.root")
def test_ignored_columns_do_not_hide_an_extension_root(operation, extra, marker):
    assert_root_extension_rejected(pytest.importorskip("pyarrow"), operation, extra, marker)


@given(OPERATIONS, st.sampled_from((b"arrow.uuid", b"arrow.bool8", b"arrow.fixed_shape_tensor")), st.binary(max_size=20))
def test_extension_payload_bytes_do_not_control_the_name_probe(operation, marker, payload):
    assert_extension_metadata_stays_opaque(pytest.importorskip("pyarrow"), operation, marker, payload)


@given(DATA_OPERATIONS, st.sampled_from((MemoryError, KeyboardInterrupt, SystemExit)), st.integers(0, 4))
@example("validate", MemoryError, 1)
@example("validate", SystemExit, 1)
@example("validate", KeyboardInterrupt, 1)
@example("normalize", MemoryError, 1)
@example("normalize", SystemExit, 1)
@example("normalize", KeyboardInterrupt, 1)
def test_processed_batches_do_not_change_direct_stream_exception_types(operation, exception, prior):
    assert_stream_exception_preserved(pytest.importorskip("pyarrow"), operation, exception("stop"), prior)


@given(DATA_OPERATIONS, st.sampled_from((Row, Projected)), st.sampled_from(("array", "chunked", "capsule")),
       st.lists(st.integers(-10, 10), max_size=6), st.integers(0, 6))
@example("validate", Row, "array", [1], 1)
@example("validate", Row, "stream", [1], 1)
@example("validate", Row, "chunked", [1], 1)
@example("normalize", Row, "array", [1], 1)
@example("normalize", Row, "stream", [1], 1)
@example("normalize", Row, "chunked", [1], 1)
@example("validate", Projected, "array", [1], 1)
@example("validate", Projected, "stream", [1], 1)
@example("validate", Projected, "chunked", [1], 1)
def test_null_root_location_and_import_route_do_not_change_the_exception(operation, model, shape, values, offset):
    rows = [{"count": value} for value in values]
    rows.insert(offset, None)
    assert_null_root_rejected(pytest.importorskip("pyarrow"), operation, model, shape, rows)


@given(st.sampled_from((lc.PositiveInt | None, lc.NonEmptyStr | str, lc.Gt[int] | None)),
       st.none() | st.integers(), st.sampled_from((lc.BaseSettings, lc.arrow.Settings, lc.json.Settings)))
def test_union_wrapped_rules_cannot_become_unconstrained(rule, value, base):
    assert_invalid_union_metadata(Annotated[str, rule], value, base)


@given(OPERATIONS, st.integers(128 * 1024, 512 * 1024), st.sampled_from(("a", "é", "🌱")))
def test_python_arrow_rebinding_allocations_do_not_scale_with_source_name_bytes(operation, length, char):
    pa = pytest.importorskip("pyarrow")
    name = char * length
    peak, _ = peak_rebound_allocations(pa, name, operation)
    assert peak < 128 * 1024

    # Names with identical bounded prefixes remain distinct until the full
    # spelling repeats. Only the true duplicate contributes a finding.
    source = pa.Table.from_arrays([[1], [2], [3], [4]], names=["count", name + "a", name + "b", name + "b"])
    result = arrow_operation(source, operation, Projected)
    report = result[0] if operation == "normalize" else result
    issue, = report.errors
    assert report.error_count == 1 and issue.code == "duplicate_field" and issue.source_index == 3
    assert issue.source_name.endswith("…")
