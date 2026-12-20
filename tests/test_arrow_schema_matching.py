import licanius as lc
from typing import Annotated, ClassVar

import pyarrow as pa
import pytest

from licanius import (
    Binary, Bool, Alias, Float64, Int64, MemoryBudgetError, SchemaMismatchError,
    UInt64, Utf8, ValidationModel,
)
from test_phase_04 import ArrayOnly, as_stream


class Expected(ValidationModel):
    a: UInt64
    b: UInt64
    c: UInt64
    d: UInt64
    e: UInt64


def mismatched_metadata():
    return pa.schema([
        ("d", pa.uint8()), ("extra", pa.uint64()), ("b", pa.uint8()),
        ("junk", pa.uint64()), ("a", pa.uint64()), ("b", pa.uint64()),
        ("junk", pa.uint64()), ("e", pa.uint64()),
    ])


@pytest.mark.parametrize("cap", [0, 1, 7, 100])
def test_schema_name_index_preserves_exact_count_and_diagnostic_prefix(cap):
    report = lc.arrow.read(None).check_schema(
        Expected.compile(), mismatched_metadata(), options=lc.ValidationOptions(max_errors=cap)
    )
    expected = [
        ("duplicate_field", "b", None, 5),
        ("duplicate_field", "junk", None, 6),
        ("missing_field", "c", 2, None),
        ("extra_field", "extra", None, 1),
        ("extra_field", "junk", None, 3),
        ("field_order", "a", 0, 4),
        ("field_order", "d", 3, 0),
        ("physical_type", "d", 3, 0),
    ]
    assert report.error_count == len(expected)
    assert report.truncated == (cap < len(expected))
    assert [
        (i.code, i.source_name if i.source_name is not None else i.field, i.field_index, i.source_index)
        for i in report.errors
    ] == expected[:cap]
    assert dict(report.workspace.categories)["schema_name_lookup"] > 0
    assert report.workspace.managed_bytes == sum(size for _, size in report.workspace.categories)


@pytest.mark.parametrize("cap", [0, 1, 2, 100, 1025])
def test_repeated_unexpected_column_keeps_first_extra_field_issue(cap):
    class Reading(ValidationModel):
        x: int

    schema = Reading.compile()
    batch = pa.record_batch([[1], [1], [1]], names=["x", "y", "y"])
    report = lc.arrow.read(None).check_schema(schema, batch.schema, options=lc.ValidationOptions(max_errors=cap))
    assert report.error_count == 2
    assert report.truncated == (cap < 2)
    assert [(issue.code, issue.source_index) for issue in report.errors] == [
        ("duplicate_field", 2),
        ("extra_field", 1),
    ][:cap]

    with pytest.raises(SchemaMismatchError) as error:
        lc.arrow.read(batch).validate(schema, options=lc.ValidationOptions(max_errors=cap)).raise_for_errors()
    validation_report = error.value.report
    assert validation_report.error_count == report.error_count
    assert validation_report.truncated == report.truncated
    assert validation_report.errors == report.errors


@pytest.mark.parametrize("cap", [0, 1])
def test_wide_type_only_mismatch_uses_no_name_lookup_workspace(cap):
    names = [f"field_{index}" for index in range(1024)]
    model = type("Wide", (ValidationModel,), {"__annotations__": dict.fromkeys(names, UInt64)})
    schema = model.compile()
    matching = pa.schema([(name, pa.uint64()) for name in names])
    mismatch = matching.set(0, pa.field(names[0], pa.uint32()))
    budget = (
        lc.arrow.read(None)
        .check_schema(schema, matching, options=lc.ValidationOptions(max_errors=cap))
        .workspace.managed_bytes
    )
    report = lc.arrow.read(None).check_schema(
        schema, mismatch, options=lc.ValidationOptions(max_errors=cap, max_workspace_bytes=budget)
    )
    assert report.error_count == 1
    assert report.workspace.managed_bytes == budget
    assert "schema_name_lookup" not in dict(report.workspace.categories)
    assert [issue.code for issue in report.errors] == ["physical_type"][:cap]


def test_metadata_name_workspace_budget_exact_fit_and_one_byte_short():
    schema = Expected.compile()
    metadata = mismatched_metadata()
    report = lc.arrow.read(None).check_schema(schema, metadata)
    with pytest.raises(MemoryBudgetError) as error:
        lc.arrow.read(None).check_schema(
            schema,
            metadata,
            options=lc.ValidationOptions(max_workspace_bytes=report.workspace.managed_bytes - 1),
        )
    assert error.value.required_bytes == report.workspace.managed_bytes
    assert error.value.budget_bytes == report.workspace.managed_bytes - 1
    assert (
        lc.arrow.read(None)
        .check_schema(
            schema, metadata, options=lc.ValidationOptions(max_workspace_bytes=report.workspace.managed_bytes)
        )
        .errors
        == report.errors
    )


@pytest.mark.parametrize("cap", [0, 1, 2])
def test_oversized_names_use_fixed_lookup_capacity_and_bounded_rendering(cap):
    schema = Expected.compile()
    short = pa.schema([(name, pa.uint64()) for name in ("a", "b", "c", "d", "é")])
    control = lc.arrow.read(None).check_schema(schema, short, options=lc.ValidationOptions(max_errors=cap))
    long = short.set(4, pa.field("é" * (512 * 1024), pa.uint64()))
    budget = control.workspace.managed_bytes
    report = lc.arrow.read(None).check_schema(
        schema, long, options=lc.ValidationOptions(max_errors=cap, max_workspace_bytes=budget)
    )
    assert report.workspace.categories == control.workspace.categories
    assert report.error_count == 2
    assert report.truncated == (cap < 2)
    assert [issue.code for issue in report.errors] == ["missing_field", "extra_field"][:cap]
    if cap == 2:
        assert report.errors[1].source_name == "é" * 126 + "…"
    with pytest.raises(MemoryBudgetError) as error:
        lc.arrow.read(None).check_schema(
            schema, long, options=lc.ValidationOptions(max_errors=cap, max_workspace_bytes=budget - 1)
        )
    assert error.value.required_bytes == budget


@pytest.mark.parametrize("stream", [False, True], ids=["c-array", "c-stream"])
def test_validation_budgets_name_lookup_alongside_scan_workspace(stream):
    schema = Expected.compile()
    metadata = mismatched_metadata()
    batch = pa.RecordBatch.from_arrays([pa.array([], type=f.type) for f in metadata], schema=metadata)
    report = lc.arrow.read(None).check_schema(schema, metadata)
    budget = (
        lc.arrow.read(None, workers=4)
        .estimate_workspace(schema, options=lc.ValidationOptions(summarize=True))
        .required_bytes
    )
    budget += dict(report.workspace.categories)["schema_name_lookup"]

    class ArrayOnly:
        def __arrow_c_array__(self):
            return batch.__arrow_c_array__()

    def source():
        if stream:
            def no_batches():
                pytest.fail("schema mismatch must be detected before pulling batches")
                yield batch
            return pa.RecordBatchReader.from_batches(batch.schema, no_batches())
        return ArrayOnly()

    with pytest.raises(MemoryBudgetError) as short:
        lc.arrow.read(source(), workers=4).validate(
            schema, options=lc.ValidationOptions(summarize=True, max_workspace_bytes=budget - 1)
        )
    assert short.value.required_bytes == budget
    assert short.value.budget_bytes == budget - 1
    with pytest.raises(SchemaMismatchError) as mismatch:
        lc.arrow.read(source(), workers=4).validate(
            schema, options=lc.ValidationOptions(summarize=True, max_workspace_bytes=budget)
        ).raise_for_errors()
    assert (mismatch.value.report.stage, mismatch.value.report.error_count, mismatch.value.report.errors) == (
        "metadata",
        report.error_count,
        report.errors,
    )


@pytest.mark.parametrize(("annotation", "alias"), [(float, "float"), (Float64, None)])
def test_float_schema_mismatch_preserves_canonical_types_and_annotation_alias(annotation, alias):
    reading = type("Reading", (ValidationModel,), {"__annotations__": {"salary": annotation}})
    schema = reading.compile()
    batch = pa.record_batch([pa.array([1.5], type=pa.float32())], names=["salary"])

    report = lc.arrow.read(None).check_schema(schema, batch.schema)
    (issue,) = report.errors
    assert (
        issue.code,
        issue.source_name if issue.source_name is not None else issue.field,
        issue.expected_type,
        issue.actual_type,
    ) == (
        "physical_type",
        "salary",
        "Float64",
        "Float32",
    )
    assert issue.annotation_alias == alias
    if alias:
        assert "annotation_alias='float'" in repr(issue)
    for source in (ArrayOnly(batch), as_stream(batch)):
        with pytest.raises(SchemaMismatchError) as error:
            lc.arrow.read(source).validate(schema).raise_for_errors()
        assert error.value.report.errors == report.errors


def test_wrapped_aliases_follow_declaration_indices_in_bounded_schema_issues():
    class Reading(ValidationModel):
        helper: ClassVar[int] = 1
        text: Annotated[str | None, Alias("source text")]
        raw: bytes
        active: bool
        count: int

    class Explicit(ValidationModel):
        text: Annotated[Utf8 | None, Alias("source text")]
        raw: Binary
        active: Bool
        count: Int64

    metadata = pa.schema([
        ("source text", pa.large_string()), ("active", pa.uint8()),
        ("raw", pa.large_binary()), ("count", pa.int32()),
    ])
    schema = Reading.compile()
    canonical = lc.arrow.read(None).check_schema(Explicit.compile(), metadata)
    full = lc.arrow.read(None).check_schema(schema, metadata)
    assert [(issue.code, issue.annotation_alias) for issue in full.errors] == [
        ("field_order", None),
        ("field_order", None),
        ("physical_type", "str"),
        ("physical_type", "bytes"),
        ("physical_type", "bool"),
        ("physical_type", "int"),
    ]
    assert [issue.annotation_alias for issue in canonical.errors] == [None] * full.error_count
    for cap in (0, 1, 4, 100):
        report = lc.arrow.read(None).check_schema(schema, metadata, options=lc.ValidationOptions(max_errors=cap))
        assert report.errors == full.errors[:cap]
        assert report.error_count == canonical.error_count
        assert report.truncated == (cap < report.error_count)
        assert (
            report.workspace.managed_bytes
            == lc.arrow.read(None)
            .check_schema(Explicit.compile(), metadata, options=lc.ValidationOptions(max_errors=cap))
            .workspace.managed_bytes
        )
