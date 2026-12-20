"""Installed-wheel stress tests for every target, including Windows ARM64."""

from concurrent.futures import ProcessPoolExecutor
from itertools import cycle, islice
from multiprocessing import get_context
import sys
from typing import Annotated

import pytest

import licanius as lc
from licanius import (
    Bool, FailureCount, Ge, Int64, LimitExceededError, MemoryBudgetError, MultipleOf, UInt64,
    ValidationError, ValidationModel, ValidationOptions,
)

from stress_oracle import assert_report, periodic_failures


class StressRow(ValidationModel):
    id: Annotated[UInt64, Ge(1)]
    amount: Annotated[Int64, MultipleOf(2)]
    active: Bool


ROW_CASES = (
    ({"active": True, "amount": -4, "id": 9}, ()),
    ({"id": 0, "amount": 7, "active": False},
     ((0, "id", "lower_bound"), (1, "amount", "not_multiple_of"))),
    ({"id": 2, "active": None, "extra": True},
     ((1, "amount", "missing_field"), (2, "active", "null_not_allowed"), (None, "extra", "extra_field"))),
    (None, ((None, None, "invalid_row"),)),
    ({"amount": -2, "active": 1, "id": -1}, ((0, "id", "out_of_range"), (2, "active", "type_mismatch"))),
)


def options(cap, budget=None):
    if budget is None:
        return ValidationOptions(max_errors=cap, summarize=True)
    return ValidationOptions(max_errors=cap, summarize=True, max_workspace_bytes=budget)


def estimate_rows(schema, cap, operation="validate", coerce=False):
    return lc.records.read([]).estimate_workspace(schema, operation=operation, coerce=coerce, options=options(cap))


def row_report(row_count, cap):
    schema = StressRow.compile()
    estimate = estimate_rows(schema, cap)
    rows = (row for row, _ in islice(cycle(ROW_CASES), row_count))
    report = lc.records.read(rows).validate(schema, options=options(cap, estimate.required_bytes))
    return report, estimate


@pytest.mark.parametrize("cap", [0, 100])
def test_million_row_stream_keeps_exact_totals_and_fixed_workspace(cap):
    pattern = tuple(failures for _, failures in ROW_CASES)
    for row_count in (len(pattern) + 1, 1_000_003):
        report, estimate = row_report(row_count, cap)
        prefix, summary = periodic_failures(pattern, [(0, row_count)], cap)
        assert_report(report, row_count, prefix, summary, estimate)
        assert report.execution.requested_workers == report.execution.effective_workers == 1
        assert report.execution.simd_backends == ()


def test_row_stream_budget_rejection_and_single_limit_probe():
    schema = StressRow.compile()
    estimate = estimate_rows(schema, 0)
    pulls = 0
    limit = 300_007

    def rows():
        nonlocal pulls
        for row, _ in cycle(ROW_CASES):
            pulls += 1
            assert pulls <= limit + 1
            yield row

    class Untouched:
        def __iter__(self):
            pytest.fail("row producer was touched during budget preflight")

    with pytest.raises(MemoryBudgetError) as budget:
        lc.records.read(Untouched()).validate(schema, options=options(0, estimate.required_bytes - 1))
    assert budget.value.required_bytes == estimate.required_bytes

    with pytest.raises(LimitExceededError) as caught:
        lc.records.read(rows(), max_rows=limit).validate(schema, options=options(0, estimate.required_bytes))
    assert (caught.value.limit_name, caught.value.limit) == ("max_rows", limit)
    assert pulls == limit + 1


def test_large_normalization_preserves_sources_after_success_and_late_failure():
    schema = StressRow.compile()
    unchanged = {"id": 1, "amount": 8, "active": True}
    changed = {"active": "false", "amount": -6, "id": "19"}
    # A range of runtime-created values makes normalization allocate real output.
    row_count = 160_003
    source = [unchanged if i % 3 else {**changed, "id": str(i + 1)} for i in range(row_count)]
    original = source.copy()
    before = [row.copy() for row in source]
    estimate = estimate_rows(schema, 1, operation="normalize", coerce=True)
    budget = options(1, estimate.required_bytes)

    def normalize(rows, opts):
        return lc.records.read(rows).normalize(schema, coerce=True, options=opts)

    with pytest.raises(MemoryBudgetError):
        normalize(source, options(1, estimate.required_bytes - 1))
    report, output = normalize(source, budget)
    assert_report(report, row_count, (), (), estimate)
    assert output is not source and len(output) == row_count
    # 0.13 normalization always returns fresh rows in model order.
    for i, (row, normalized) in enumerate(zip(source, output, strict=True)):
        assert normalized is not row
        if i % 3:
            assert normalized == row
        else:
            assert normalized == {"id": i + 1, "amount": -6, "active": False}
    assert all(row is old for row, old in zip(source, original, strict=True))
    assert source == before

    failure_row = row_count - 2
    source[failure_row] = {"id": "-1", "amount": -6, "active": "false"}
    original[failure_row] = source[failure_row]
    before[failure_row] = source[failure_row].copy()
    del output
    unchanged_references = sys.getrefcount(unchanged)
    report, output = normalize(source, budget)
    assert output is None
    assert_report(
        report, row_count,
        ((failure_row, 0, "id", "out_of_range"),),
        (FailureCount(0, "id", "out_of_range", 1),), estimate,
    )
    assert sys.getrefcount(unchanged) == unchanged_references
    assert all(row is old for row, old in zip(source, original, strict=True))
    assert source == before


def initialize_child(barrier):
    global child_barrier
    child_barrier = barrier


def validate_in_child(row_count, raise_for_errors):
    # Both workers take part in each pair of failed or successful calls.
    child_barrier.wait(timeout=60)
    report, _ = row_report(row_count, 1)
    if raise_for_errors:
        report.raise_for_errors()
    return report


def test_spawned_row_scans_keep_returning_reports_after_large_failures():
    pattern = tuple(failures for _, failures in ROW_CASES)
    row_count = 300_007
    prefix, summary = periodic_failures(pattern, [(0, row_count)], 1)
    estimate = estimate_rows(StressRow.compile(), 1)
    context = get_context("spawn")
    with ProcessPoolExecutor(
        max_workers=2, mp_context=context, initializer=initialize_child, initargs=(context.Barrier(2),),
    ) as pool:
        failed = [pool.submit(validate_in_child, row_count, True) for _ in range(4)]
        for future in failed:
            with pytest.raises(ValidationError) as caught:
                future.result(timeout=120)
            assert_report(caught.value.report, row_count, prefix, summary, estimate)

        reports = [pool.submit(validate_in_child, row_count, False) for _ in range(4)]
        for future in reports:
            assert_report(future.result(timeout=120), row_count, prefix, summary, estimate)
