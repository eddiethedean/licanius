import licanius as lc
from array import array
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import math
import os
from pathlib import Path
import platform
import random
import sys
from typing import Annotated

import pyarrow as pa
import pytest

from licanius import (
    Bool, Eq, FailureCount, Float64, InvalidOptionError, MemoryBudgetError, MultipleOf,
    Ne, Range, SchemaMismatchError, UInt8, UInt64, ValidationModel,
)

REQUIRE_PARALLEL = os.environ.get("LICANIUS_TEST_REQUIRE_PARALLEL") == "1"


class Primitive(ValidationModel):
    id: Annotated[UInt64, Range(1, 1000)]
    age: Annotated[UInt8, Range(18, 120)]
    salary: Annotated[Float64, Range(0.0, 100.0)]


def make_batch(ids, ages, salaries):
    return pa.record_batch(
        [pa.array(ids, pa.uint64()), pa.array(ages, pa.uint8()), pa.array(salaries, pa.float64())],
        names=["id", "age", "salary"],
    )


def primitive_code(field, value):
    if value is None:
        return "null_not_allowed"
    if field == 2 and not math.isfinite(value):
        return "non_finite"
    lo, hi = [(1, 1000), (18, 120), (0.0, 100.0)][field]
    return "lower_bound" if value < lo else "upper_bound" if value > hi else None


@pytest.fixture(scope="module")
def parallel_data():
    count = 2_100_109
    ids = [0 if i % 97 == 0 else 1001 if i % 211 == 0 else 8 for i in range(count)]
    ages = [None if i % 3 == 0 else 123 if i % 31 == 0 else 31 for i in range(count)]
    salaries = [-0.0 if i % 7 else math.nan if i % 11 else math.inf for i in range(count)]
    start = 13
    values = ids[start:], ages[start:], salaries[start:]
    groups = Counter()
    prefix = []
    names = ("id", "age", "salary")
    for row, record in enumerate(zip(*values)):
        for field, value in enumerate(record):
            code = primitive_code(field, value)
            if code:
                groups[field, code] += 1
                if len(prefix) < 1500:
                    prefix.append((row, field, names[field], code))
    summary = tuple(FailureCount(f, names[f], code, n) for (f, code), n in sorted(groups.items()))
    return make_batch(ids, ages, salaries).slice(start), prefix, summary


@pytest.mark.parametrize("workers", [1, 2, 4, 8])
@pytest.mark.parametrize("cap", [0, 1, 100, 1500])
def test_parallel_arrow_matches_independent_ordered_oracle(parallel_data, workers, cap):
    batch, prefix, summary = parallel_data
    schema = Primitive.compile()
    for summarize in (False, True):
        estimate = lc.arrow.read(None, workers=workers).estimate_workspace(
            schema, options=lc.ValidationOptions(max_errors=cap, summarize=summarize)
        )
        report = lc.arrow.read(batch, workers=workers).validate(
            schema,
            options=lc.ValidationOptions(
                max_errors=cap, summarize=summarize, max_workspace_bytes=estimate.required_bytes
            ),
        )
        assert report.rows_examined == batch.num_rows
        assert report.error_count == sum(g.count for g in summary)
        assert tuple((e.row, e.field_index, e.field, e.code) for e in report.errors) == tuple(prefix[:cap])
        assert report.failure_summary == (summary if summarize else None)
        assert not report.valid and report.truncated
        assert report.execution.requested_workers == workers
        assert 1 <= report.execution.effective_workers <= estimate.effective_workers_upper_bound
        assert (
            report.workspace.managed_bytes
            == estimate.required_bytes
            == sum(dict(report.workspace.categories).values())
        )
        assert report.workspace.managed_bytes <= 128 * 1024 or cap > 100
        if workers == 1:
            assert report.execution.effective_workers == 1
        elif REQUIRE_PARALLEL:
            assert report.execution.effective_workers > 1


@pytest.mark.parametrize("nullable", [False, True])
@pytest.mark.parametrize("fragmented", [False, True])
def test_masked_ranges_preserve_sliced_summary_and_workspace(nullable, fragmented):
    n, offset = 1_000_000, 13
    names = ("before", "value", "after")
    bounds = Annotated[Float64, Range(-10.0, 10.0)]
    schema = type("Masked", (ValidationModel,), {"__annotations__": {
        "before": bounds, "value": bounds | None if nullable else bounds, "after": bounds,
    }}).compile()
    size = n + offset
    values = array("d", [0.0]) * size
    mask = bytearray(size)
    if fragmented:
        mask[::2] = b"\x01" * ((size + 1) // 2)
        for start in range(offset, size, n // 4):
            stop = min(size, start + 1024)
            mask[start:stop] = bytes(stop - start)
    else:
        mask[::997] = b"\x01" * ((size + 996) // 997)
    for row, value in ((0, math.nan), (1, 11.0), (32, -11.0), (249_999, math.inf), (n - 1, 11.0)):
        mask[offset + row] = 0
        values[offset + row] = value

    validity = bytearray((size + 7) // 8)
    prefix = []
    counts = Counter()
    for index, (value, is_null) in enumerate(zip(values, mask, strict=True)):
        if is_null:
            # Use raw buffers so masked slots retain these out-of-range payloads.
            values[index] = -999.0
            code = None if nullable else "null_not_allowed"
        else:
            validity[index // 8] |= 1 << (index % 8)
            if not math.isfinite(value):
                code = "non_finite"
            elif value < -10.0:
                code = "lower_bound"
            elif value > 10.0:
                code = "upper_bound"
            else:
                code = None
        if index >= offset and code is not None:
            counts[code] += 1
            if len(prefix) < 1025:
                prefix.append((index - offset, 1, "value", code))

    column = pa.Array.from_buffers(pa.float64(), size, [
        pa.py_buffer(validity), pa.py_buffer(values),
    ], null_count=sum(mask))
    zeros = pa.Array.from_buffers(pa.float64(), size, [None, pa.py_buffer(bytes(size * 8))])
    batch = pa.record_batch([zeros, column, zeros], names=names).slice(offset)
    summary = tuple(FailureCount(1, "value", code, total) for code, total in sorted(counts.items()))
    count = sum(counts.values())

    for workers in (1, 4):
        for cap in (0, 1, 100, 1025):
            options = {"workers": workers, "max_errors": cap, "summarize": True}
            plan = lc.arrow.read(None, workers=options["workers"]).estimate_workspace(
                schema,
                options=lc.ValidationOptions(max_errors=options["max_errors"], summarize=options["summarize"]),
            )
            with pytest.raises(MemoryBudgetError):
                lc.arrow.read(batch, workers=options["workers"]).validate(
                    schema,
                    options=lc.ValidationOptions(
                        max_workspace_bytes=plan.required_bytes - 1,
                        max_errors=options["max_errors"],
                        summarize=options["summarize"],
                    ),
                )
            report = lc.arrow.read(batch, workers=options["workers"]).validate(
                schema,
                options=lc.ValidationOptions(
                    max_workspace_bytes=plan.required_bytes,
                    max_errors=options["max_errors"],
                    summarize=options["summarize"],
                ),
            )
            assert report.rows_examined == n
            assert report.error_count == count and report.truncated == (count > cap)
            assert tuple((e.row, e.field_index, e.field, e.code) for e in report.errors) == tuple(prefix[:cap])
            assert report.failure_summary == summary
            assert (
                report.workspace.managed_bytes
                == plan.required_bytes
                == sum(dict(report.workspace.categories).values())
            )
            if workers == 4 and REQUIRE_PARALLEL:
                assert report.execution.effective_workers > 1


def test_parallel_stream_prefix_survives_repeated_and_concurrent_calls(parallel_data):
    batch, prefix, summary = parallel_data
    schema = Primitive.compile()
    midpoint = batch.num_rows // 2
    chunks = [batch.slice(0, 0), batch.slice(0, 17), batch.slice(17, midpoint - 17),
              batch.slice(midpoint), batch.slice(0, 0)]

    def validate(workers):
        reader = pa.RecordBatchReader.from_batches(batch.schema, chunks)
        return lc.arrow.read(reader, workers=workers).validate(schema, options=lc.ValidationOptions(summarize=True))

    with ThreadPoolExecutor(3) as clients:
        reports = list(clients.map(validate, [4, 8, 2, 4, 8, 2]))
    error_count = sum(group.count for group in summary)
    for report in reports:
        assert report.rows_examined == batch.num_rows
        assert report.error_count == error_count
        assert tuple((e.row, e.field_index, e.field, e.code) for e in report.errors) == tuple(prefix[:100])
        assert report.failure_summary == summary
        if REQUIRE_PARALLEL:
            assert report.execution.effective_workers > 1
    for first, second in zip(reports, reports[3:]):
        assert first == second
        assert first.execution.effective_workers == second.execution.effective_workers
        assert first.execution.simd_backends == second.execution.simd_backends


@pytest.mark.parametrize("options", [
    {"workers": True}, {"workers": 0}, {"workers": 65}, {"workers": 1.0}, {"summarize": 1},
    {"max_errors": sys.maxsize},
])
def test_invalid_options_leave_producer_untouched(options):
    class Producer:
        @property
        def __arrow_c_stream__(self):
            pytest.fail("producer accessed during option preflight")

    schema = Primitive.compile()
    with pytest.raises(InvalidOptionError):
        lc.arrow.read(Producer(), workers=options.get("workers", 1)).validate(
            schema,
            options=lc.ValidationOptions(
                summarize=options.get("summarize", False), max_errors=options.get("max_errors", 100)
            ),
        )
    with pytest.raises(InvalidOptionError):
        lc.arrow.read(None, workers=options.get("workers", 1)).estimate_workspace(
            schema,
            options=lc.ValidationOptions(
                summarize=options.get("summarize", False), max_errors=options.get("max_errors", 100)
            ),
        )


@pytest.mark.parametrize("cap", [0, 100, 1025])
def test_arrow_workspace_preflight_and_stable_empty_capacity(cap):
    schema = Primitive.compile()
    estimate = lc.arrow.read(None, workers=8).estimate_workspace(
        schema, options=lc.ValidationOptions(summarize=True, max_errors=cap)
    )
    assert estimate.effective_workers_upper_bound == 8
    assert "conservative" in estimate.estimate

    class Producer:
        @property
        def __arrow_c_array__(self):
            pytest.fail("producer accessed during budget preflight")

    for budget in (0, estimate.required_bytes - 1):
        with pytest.raises(MemoryBudgetError) as caught:
            lc.arrow.read(Producer(), workers=8).validate(
                schema, options=lc.ValidationOptions(summarize=True, max_errors=cap, max_workspace_bytes=budget)
            )
        assert caught.value.required_bytes == estimate.required_bytes
        assert caught.value.budget_bytes == budget

    for length in (0, 1, 101):
        batch = make_batch([1] * length, [18] * length, [0.0] * length)
        report = lc.arrow.read(batch, workers=8).validate(
            schema,
            options=lc.ValidationOptions(
                summarize=True, max_errors=cap, max_workspace_bytes=estimate.required_bytes
            ),
        )
        assert report.valid and report.failure_summary == ()
        assert report.execution.effective_workers == min(length, 1)
        assert report.execution.simd_backends == (("portable",) if length else ())
        assert report.workspace.managed_bytes == estimate.required_bytes
    with pytest.raises(SchemaMismatchError):
        lc.arrow.read(pa.record_batch([pa.array([1])], names=["wrong"]), workers=8).validate(
            schema, options=lc.ValidationOptions(summarize=True)
        ).raise_for_errors()


def test_vacuous_fields_skip_kernels_even_with_nullable_payloads():
    class Vacuous(ValidationModel):
        value: UInt64 | None
        flag: Bool

    batch = pa.record_batch([pa.array([None, 0], pa.uint64()), pa.array([False, True])],
                            names=["value", "flag"])
    for summarize in (False, True):
        report = lc.arrow.read(batch, workers=64).validate(
            Vacuous.compile(), options=lc.ValidationOptions(summarize=summarize)
        )
        assert report.valid and report.execution.effective_workers == 1
        assert report.execution.simd_backends == ()


def test_installed_wheel_simd_backend_matches_unsigned_scalar_oracle():
    host = (sys.platform, platform.machine())
    if host == ("darwin", "arm64"):
        backend = "neon"
    elif host in (("linux", "x86_64"), ("linux", "aarch64")):
        backend, field, feature = (
            ("avx2", "flags", "avx2") if host[1] == "x86_64" else ("neon", "Features", "asimd")
        )
        cpuinfo = Path("/proc/cpuinfo").read_text().splitlines()
        entries = (line.partition(":") for line in cpuinfo)
        flags = next((values.split() for name, _, values in entries if name.strip() == field), ())
        if feature not in flags:
            pytest.skip(f"runner does not expose {backend.upper()}")
    else:
        pytest.skip("requires Apple Silicon or Linux with AVX2 or NEON")

    low, high = 2**63 - 11, 2**63 + 17

    class Unsigned(ValidationModel):
        value: Annotated[UInt64, Range(low, high)]

    extremes = [0, low - 1, low, 2**63, high, high + 1, 2**64 - 1]
    values = [extremes[i % len(extremes)] for i in range(401)]
    batch = pa.record_batch([pa.array(values, pa.uint64())], names=["value"])
    compiled = Unsigned.compile()
    for offset in range(16):
        length = 256 + offset
        expected = [
            (row, 0, "value", "lower_bound" if value < low else "upper_bound")
            for row, value in enumerate(values[offset:offset + length])
            if not low <= value <= high
        ]
        report = lc.arrow.read(batch.slice(offset, length)).validate(
            compiled, options=lc.ValidationOptions(max_errors=100)
        )
        assert report.execution.simd_backends == (backend,)
        assert report.error_count == len(expected)
        assert tuple((e.row, e.field_index, e.field, e.code) for e in report.errors) == tuple(expected[:100])


def test_offsets_validity_density_and_combined_rules_against_scalar_oracle():
    class Mixed(ValidationModel):
        v: Annotated[UInt64, Range(1, 255), Ne(7), MultipleOf(2)]
        b: Annotated[Bool, Eq(True)] | None

    rng = random.Random(371114)
    for layout in ("clustered", "alternating", "sparse", "all_null", "all_valid"):
        ids = [rng.choice([0, 1, 2, 7, 254, 255, 256, 2**64 - 1]) for _ in range(401)]
        flags = [rng.choice([False, True]) for _ in ids]
        for k in range(len(ids)):
            if (layout == "clustered" and k < 96
                or layout == "alternating" and k % 2
                or layout == "sparse" and k % 97 == 0
                or layout == "all_null"):
                ids[k] = None
                flags[-1-k] = None
        batch = pa.record_batch([pa.array(ids, pa.uint64()), pa.array(flags, pa.bool_())], names=["v", "b"])
        for offset in range(64):
            count = 273 + offset % 16
            issues = []
            for row, (v, b) in enumerate(zip(ids[offset:offset+count], flags[offset:offset+count])):
                code = ("null_not_allowed" if v is None else "lower_bound" if v < 1 else
                        "upper_bound" if v > 255 else "forbidden_value" if v == 7 else
                        "not_multiple_of" if v % 2 else None)
                if code:
                    issues.append((row, 0, "v", code))
                if b is False:
                    issues.append((row, 1, "b", "not_equal"))
            groups = Counter(e[1:] for e in issues)
            for summarize in (False, True):
                report = lc.arrow.read(batch.slice(offset, count), workers=4).validate(
                    Mixed.compile(), options=lc.ValidationOptions(summarize=summarize, max_errors=100)
                )
                assert report.error_count == len(issues)
                assert tuple((e.row, e.field_index, e.field, e.code) for e in report.errors) == tuple(issues[:100])
                expected = tuple(FailureCount(*g, n) for g, n in sorted(groups.items()))
                assert report.failure_summary == (expected if summarize else None)
