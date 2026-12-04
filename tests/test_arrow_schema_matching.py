import pyarrow as pa
import pytest

from licanius import MemoryBudgetError, SchemaMismatchError, UInt64, ValidationModel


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
    report = Expected.compile().check_schema(mismatched_metadata(), max_errors=cap)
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
    assert report.issue_count == len(expected)
    assert report.truncated == (cap < len(expected))
    assert [(i.code, i.name, i.declaration_index, i.source_index) for i in report.issues] == expected[:cap]
    assert dict(report.capacities)["schema_name_lookup"] > 0
    assert report.managed_bytes == sum(size for _, size in report.capacities)


@pytest.mark.parametrize("cap", [0, 1, 2, 100, 1025])
def test_repeated_unexpected_column_keeps_first_extra_field_issue(cap):
    class Reading(ValidationModel):
        x: int

    schema = Reading.compile()
    batch = pa.record_batch([[1], [1], [1]], names=["x", "y", "y"])
    report = schema.check_schema(batch.schema, max_errors=cap)
    assert report.issue_count == 2
    assert report.truncated == (cap < 2)
    assert [(issue.code, issue.source_index) for issue in report.issues] == [
        ("duplicate_field", 2),
        ("extra_field", 1),
    ][:cap]

    with pytest.raises(SchemaMismatchError) as error:
        schema.validate_many(batch, max_errors=cap)
    validation_report = error.value.report
    assert validation_report.issue_count == report.issue_count
    assert validation_report.truncated == report.truncated
    assert validation_report.issues == report.issues


@pytest.mark.parametrize("cap", [0, 1])
def test_wide_type_only_mismatch_uses_no_name_lookup_workspace(cap):
    names = [f"field_{index}" for index in range(1024)]
    model = type("Wide", (ValidationModel,), {"__annotations__": dict.fromkeys(names, UInt64)})
    schema = model.compile()
    matching = pa.schema([(name, pa.uint64()) for name in names])
    mismatch = matching.set(0, pa.field(names[0], pa.uint32()))
    budget = schema.check_schema(matching, max_errors=cap).managed_bytes
    report = schema.check_schema(mismatch, max_errors=cap, memory_budget=budget)
    assert report.issue_count == 1
    assert report.managed_bytes == budget
    assert "schema_name_lookup" not in dict(report.capacities)
    assert [issue.code for issue in report.issues] == ["physical_type"][:cap]


def test_metadata_name_workspace_budget_exact_fit_and_one_byte_short():
    schema = Expected.compile()
    metadata = mismatched_metadata()
    report = schema.check_schema(metadata)
    with pytest.raises(MemoryBudgetError) as error:
        schema.check_schema(metadata, memory_budget=report.managed_bytes - 1)
    assert error.value.required_bytes == report.managed_bytes
    assert error.value.budget_bytes == report.managed_bytes - 1
    assert schema.check_schema(metadata, memory_budget=report.managed_bytes) == report


@pytest.mark.parametrize("cap", [0, 1, 2])
def test_oversized_names_use_fixed_lookup_capacity_and_bounded_rendering(cap):
    schema = Expected.compile()
    short = pa.schema([(name, pa.uint64()) for name in ("a", "b", "c", "d", "é")])
    control = schema.check_schema(short, max_errors=cap)
    long = short.set(4, pa.field("é" * (512 * 1024), pa.uint64()))
    budget = control.managed_bytes
    report = schema.check_schema(long, max_errors=cap, memory_budget=budget)
    assert report.capacities == control.capacities
    assert report.issue_count == 2
    assert report.truncated == (cap < 2)
    assert [issue.code for issue in report.issues] == ["missing_field", "extra_field"][:cap]
    if cap == 2:
        assert report.issues[1].name == "é" * 126 + "…"
    with pytest.raises(MemoryBudgetError) as error:
        schema.check_schema(long, max_errors=cap, memory_budget=budget - 1)
    assert error.value.required_bytes == budget


@pytest.mark.parametrize("stream", [False, True], ids=["c-array", "c-stream"])
def test_validation_budgets_name_lookup_alongside_scan_workspace(stream):
    schema = Expected.compile()
    metadata = mismatched_metadata()
    batch = pa.RecordBatch.from_arrays([pa.array([], type=f.type) for f in metadata], schema=metadata)
    report = schema.check_schema(metadata)
    budget = schema.estimate_workspace(workers=4, summarize=True).required_bytes
    budget += dict(report.capacities)["schema_name_lookup"]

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
        schema.validate_many(source(), workers=4, summarize=True, memory_budget=budget - 1)
    assert short.value.required_bytes == budget
    assert short.value.budget_bytes == budget - 1
    with pytest.raises(SchemaMismatchError) as mismatch:
        schema.validate_many(source(), workers=4, summarize=True, memory_budget=budget)
    assert mismatch.value.report == report
