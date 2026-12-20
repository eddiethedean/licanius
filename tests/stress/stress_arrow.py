"""Installed-wheel stress tests for targets with an Arrow producer."""

from concurrent.futures import ThreadPoolExecutor
import gc
import hashlib
from itertools import cycle
import os
from threading import Barrier
from typing import Annotated

import pyarrow as pa
import pytest

import licanius as lc
from licanius import (
    Float64, LimitExceededError, MemoryBudgetError, ProducerError, Range, UInt8, UInt64,
    ValidationModel, ValidationOptions,
)

from stress_oracle import assert_report, periodic_failures


class ArrowRecord(ValidationModel):
    id: Annotated[UInt64, Range(1, 1000)]
    age: Annotated[UInt8, Range(18, 120)]
    salary: Annotated[Float64, Range(0.0, 100.0)] | None


ARROW_CASES = (
    ((0, None, float("nan")), ((0, "id", "lower_bound"), (1, "age", "null_not_allowed"),
                             (2, "salary", "non_finite"))),
    ((1, 18, -0.0), ()),
    ((1001, 121, float("inf")), ((0, "id", "upper_bound"), (1, "age", "upper_bound"),
                                (2, "salary", "non_finite"))),
    ((None, 120, None), ((0, "id", "null_not_allowed"),)),
    ((19, 12, -1.0), ((1, "age", "lower_bound"), (2, "salary", "lower_bound"))),
    ((1000, 35, 101.0), ((2, "salary", "upper_bound"),)),
    ((8, 23, 12.0), ()),
    ((31, 21, None), ()),
    ((2, 18, 100.0), ()),
    ((2, 120, 0.0), ()),
    ((3, 41, 10.5), ()),
)


def make_backing_batch():
    row_count = 1_400_037
    repeats = (row_count + len(ARROW_CASES) - 1) // len(ARROW_CASES)
    columns = zip(*(values for values, _ in ARROW_CASES), strict=True)
    arrays = [
        pa.array((values * repeats)[:row_count], type=kind)
        for values, kind in zip(columns, (pa.uint64(), pa.uint8(), pa.float64()), strict=True)
    ]
    return pa.record_batch(arrays, names=["id", "age", "salary"])


def stream_slices(row_count):
    remaining = row_count
    for offset, length in cycle(((17, 0), (3, 19), (13, 1_400_003), (51, 64_019), (27, 1_100_003))):
        count = min(length, remaining)
        yield offset, count
        remaining -= count
        if remaining == 0:
            return


def options(cap, budget=None):
    if budget is None:
        return ValidationOptions(max_errors=cap, summarize=True)
    return ValidationOptions(max_errors=cap, summarize=True, max_workspace_bytes=budget)


class Untouched:
    def __arrow_c_stream__(self, requested_schema=None):
        pytest.fail("Arrow producer was touched during budget preflight")


def estimate_arrow(schema, workers, cap):
    return lc.arrow.read(Untouched(), workers=workers).estimate_workspace(schema, options=options(cap))


def buffer_hashes(batch):
    return tuple(
        hashlib.sha256(buffer).hexdigest()
        for column in batch.columns
        for buffer in column.buffers()
        if buffer is not None
    )


@pytest.mark.parametrize(("workers", "cap"), [(1, 0), (4, 100)], ids=["serial-count", "parallel-prefix"])
def test_hundred_million_arrow_rows_hold_workspace_and_order(workers, cap):
    schema = ArrowRecord.compile()
    estimate = estimate_arrow(schema, workers, cap)
    pattern = tuple(failures for _, failures in ARROW_CASES)
    batch = make_backing_batch()
    original = buffer_hashes(batch)

    with pytest.raises(MemoryBudgetError) as budget:
        lc.arrow.read(Untouched(), workers=workers).validate(schema, options=options(cap, estimate.required_bytes - 1))
    assert budget.value.required_bytes == estimate.required_bytes

    for row_count in (1_400_003, 100_000_000):
        slices = tuple(stream_slices(row_count))
        prefix, summary = periodic_failures(pattern, slices, cap)
        reader = pa.RecordBatchReader.from_batches(
            batch.schema, (batch.slice(offset, count) for offset, count in slices),
        )
        report = lc.arrow.read(reader, workers=workers).validate(schema, options=options(cap, estimate.required_bytes))
        assert_report(report, row_count, prefix, summary, estimate)
        assert report.workspace.managed_bytes <= 128 * 1024
        assert report.execution.requested_workers == workers
        assert 1 <= report.execution.effective_workers <= workers
        if workers > 1 and os.environ.get("LICANIUS_TEST_REQUIRE_PARALLEL") == "1":
            assert report.execution.effective_workers > 1
    assert buffer_hashes(batch) == original


class ArrowId(ValidationModel):
    id: Annotated[UInt64, Range(1, 100)]


def verify_stream_recovery(schema, pool, first_pull, track_arrow_stream):
    row_count = 1_100_003
    batch = pa.record_batch([pa.array([7] * row_count, type=pa.uint64(), memory_pool=pool)], names=["id"])
    estimate = estimate_arrow(schema, 2, 1)
    budget = options(1, estimate.required_bytes)
    for mode in ("valid", "limited", "producer_error", "valid"):
        pulls = []

        def batches():
            first_pull.wait()
            for i in range(3):
                pulls.append(i)
                if mode == "producer_error" and i == 2:
                    raise RuntimeError("stress producer failed")
                yield batch

        source = track_arrow_stream(pa.RecordBatchReader.from_batches(batch.schema, batches()))
        assert not pulls
        if mode == "limited":
            with pytest.raises(LimitExceededError) as caught:
                lc.arrow.read(source, workers=2, max_batches=1).validate(schema, options=budget)
            assert (caught.value.limit_name, caught.value.limit) == ("max_batches", 1)
            assert pulls == [0, 1]
        elif mode == "producer_error":
            with pytest.raises(ProducerError, match="stress producer failed"):
                lc.arrow.read(source, workers=2).validate(schema, options=budget)
            assert pulls == [0, 1, 2]
        else:
            report = lc.arrow.read(source, workers=2).validate(schema, options=budget)
            assert_report(report, 3 * row_count, (), (), estimate)
            assert pulls == [0, 1, 2]
        assert source.stream_releases == 1
        assert source.batch_releases == ((1, 1, 1) if mode == "valid" else (1, 1))


def test_concurrent_arrow_streams_release_buffers_after_errors_and_limits(track_arrow_stream):
    schema = ArrowId.compile()
    pools = [pa.proxy_memory_pool(pa.default_memory_pool()) for _ in range(3)]
    first_pull = Barrier(len(pools), timeout=30)
    with ThreadPoolExecutor(max_workers=len(pools)) as clients:
        futures = [clients.submit(verify_stream_recovery, schema, pool, first_pull, track_arrow_stream) for pool in pools]
        for future in futures:
            future.result(timeout=120)
    gc.collect()
    assert [pool.bytes_allocated() for pool in pools] == [0] * len(pools)
