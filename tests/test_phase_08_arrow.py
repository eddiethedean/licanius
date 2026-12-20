"""Independent integer fixtures and C Data/C Stream handoff for Phase 0.8."""


from concurrent.futures import ThreadPoolExecutor
import ctypes as c
import os
from datetime import date, datetime, time, timedelta
from decimal import Decimal
import random
import struct
import sys
from typing import Annotated

import pytest

import licanius as lc
import licanius.arrow as lca
from test_phase_08_rows import schema_for

pa = pytest.importorskip("pyarrow")

from test_phase_04_ffi import (
    CALL, GET_POINTER, TrackedArray, TrackedStream, _CArrowArrayStream, child, replace,
)


class ArrayOnly(TrackedArray):
    exports = 0

    def __arrow_c_array__(self, requested_schema=None):
        self.exports += 1
        # Transfer the only Python references, including on schema rejection.
        pair, self.capsules = self.capsules, None
        assert requested_schema is None
        return pair


class StreamOnly(TrackedStream):
    exports = 0

    def __arrow_c_stream__(self, requested_schema=None):
        self.exports += 1
        return super().__arrow_c_stream__(requested_schema)


def source_for(protocol, batches, **patches):
    if protocol == "array":
        (batch,) = batches
        return ArrayOnly(batch, **patches)
    return StreamOnly(batches, **patches)


def expect_releases(source, batches):
    assert source.exports == 1
    expected = {"schema": 1}
    if isinstance(source, StreamOnly):
        expected["stream"] = 1
    if batches:
        expected["batch"] = batches
    assert source.released == expected


def arrow_bytes(dtype, values, width, validity=None):
    raw = b"".join(v.to_bytes(width, sys.byteorder, signed=True) for v in values)
    buffer = pa.allocate_buffer(len(raw))
    memoryview(buffer).cast("B")[:] = raw
    bitmap = None
    if validity is not None:
        bits = bytearray((len(values) + 7) // 8)
        for i, valid in enumerate(validity):
            if valid:
                bits[i // 8] |= 1 << (i % 8)
        bitmap = pa.py_buffer(bits)
    return pa.Array.from_buffers(dtype, len(values), [bitmap, buffer])


def details(report):
    return [(e.row, e.field_index, e.code, e.path, e.component) for e in report.errors]


class Entry(lca.Model):
    posted: Annotated[datetime, lc.Timestamp("ns", timezone="UTC"), lc.Ge(lc.Ticks(0))]
    amount: Annotated[Decimal, lca.Decimal256(76, 2), lc.MultipleOf(lc.Coefficient(5))]


def ledger(ticks, amounts):
    return pa.record_batch([
        arrow_bytes(pa.timestamp("ns", tz="UTC"), ticks, 8),
        arrow_bytes(pa.decimal256(76, 2), amounts, 32),
    ], names=["posted", "amount"])


@pytest.mark.parametrize("protocol", ["array", "stream"])
@pytest.mark.parametrize("cap", [0, 1, 2, 100])
def test_installed_ledger_and_both_protocols(protocol, cap):
    schema = Entry.compile()
    batch = ledger([0, 0, -1, 1], [125, 125, 3, 2]).slice(1)
    empty = batch.slice(0, 0)
    source = source_for(protocol, [batch] if protocol == "array" else [batch.slice(0, 1), empty, batch.slice(1)])
    plan = lc.arrow.read(None).estimate_workspace(
        schema, options=lc.ValidationOptions(max_errors=cap, summarize=True)
    )
    report = lc.arrow.read(source).validate(
        schema,
        options=lc.ValidationOptions(max_errors=cap, summarize=True, max_workspace_bytes=plan.required_bytes),
    )
    assert report.rows_examined == report.error_count == 3
    assert report.workspace.managed_bytes == plan.required_bytes == sum(dict(report.workspace.categories).values())
    assert details(report) == [
        (1, 0, "lower_bound", ("posted",), None),
        (1, 1, "not_multiple_of", ("amount",), None),
        (2, 1, "not_multiple_of", ("amount",), None),
    ][:cap]
    assert [(x.field_index, x.code, x.count) for x in report.failure_summary] == [
        (0, "lower_bound", 1), (1, "not_multiple_of", 2),
    ]
    expect_releases(source, 1 if protocol == "array" else 3)
    for public in (batch, pa.Table.from_batches([empty, batch]), pa.RecordBatchReader.from_batches(batch.schema, [batch])):
        assert details(
            lc.arrow.read(public).validate(schema, options=lc.ValidationOptions(max_errors=cap))
        ) == details(report)


@pytest.mark.parametrize("protocol", ["array", "stream"])
@pytest.mark.parametrize("kind, ticks, format_type, width, failures", [
    (lc.Date32, [-(1 << 31), -1, 0, (1 << 31) - 1], pa.date32(), 4, []),
    (lc.Date64, [-86_400_000, -1, 0, 1, 86_400_000], pa.date64(), 8, [1, 3]),
    *[
        (Annotated[time, marker(unit)], [-1, 0, 86400 * rate - 1, 86400 * rate],
         dtype(unit), width, [0, 3])
        for unit, marker, rate, dtype, width in (
            ("s", lc.Time32, 1, pa.time32, 4), ("ms", lc.Time32, 1_000, pa.time32, 4),
            ("us", lc.Time64, 1_000_000, pa.time64, 8), ("ns", lc.Time64, 1_000_000_000, pa.time64, 8),
        )
    ],
    *[
        (Annotated[datetime, lc.Timestamp(unit, zone)], [-(1 << 63), -1, 0, 1, (1 << 63) - 1],
         pa.timestamp(unit, zone), 8, [])
        for unit in ("s", "ms", "us", "ns") for zone in (None, "UTC", "+05:30", "America/New_York")
    ],
    *[
        (Annotated[timedelta, lc.Duration(unit)], [-(1 << 63), -1, 0, 1, (1 << 63) - 1],
         pa.duration(unit), 8, [])
        for unit in ("s", "ms", "us", "ns")
    ],
])
def test_native_temporal_domains(protocol, kind, ticks, format_type, width, failures):
    schema = schema_for(kind)
    array = arrow_bytes(format_type, ticks, width)
    batch = pa.record_batch([array], names=["value"])
    source = source_for(protocol, [batch])
    assert lc.arrow.read(None).check_schema(schema, batch.schema).valid
    report = lc.arrow.read(source).validate(schema)
    assert details(report) == [(i, 0, "out_of_range", ("value",), None) for i in failures]
    assert array.buffers()[1].to_pybytes() == b"".join(tick.to_bytes(width, sys.byteorder, signed=True) for tick in ticks)
    expect_releases(source, 1)


@pytest.mark.parametrize("protocol", ["array", "stream"])
@pytest.mark.parametrize("width, precision", [(32, 9), (64, 18), (128, 38), (256, 76)])
@pytest.mark.parametrize("scale", [-(1 << 31), -129, -2, 0, 3, 128, (1 << 31) - 1])
def test_decimals_against_signed_integer_oracle(protocol, width, precision, scale):
    rng = random.Random(8001)
    limit = 10**precision
    low, high = -limit // 2, limit // 2
    member = high // 5 * 5
    values = [
        -(1 << (width - 1)), -limit, -limit + 1, -1, 0, 1, limit - 1, limit,
        (1 << (width - 1)) - 1, low, low + 1, high, high - 1, member, member - 1,
    ] + [rng.randrange(-limit - 10, limit + 10) for _ in range(83)]
    validity = [i % 9 != 7 for i in range(len(values))]
    marker = getattr(lca, f"Decimal{width}")(precision, scale)
    schema = schema_for(Annotated[
        Decimal, marker, lc.Range(lc.Coefficient(low), lc.Coefficient(high)),
        lc.Ne(lc.Coefficient(0)), lc.MultipleOf(lc.Coefficient(5)), lc.OneOf(lc.Coefficient(member)),
    ] | None)
    dtype = getattr(pa, f"decimal{width}")(precision, scale)
    array = arrow_bytes(dtype, values, width // 8, validity)
    imported = pa.Array._import_from_c_capsule(*array.__arrow_c_array__())
    assert imported.type == dtype and imported.buffers()[1].address == array.buffers()[1].address
    report_expected = []
    for i, value in enumerate(values):
        if not validity[i]:
            continue
        if abs(value) >= limit:
            code = "out_of_range"
        elif value < low:
            code = "lower_bound"
        elif value > high:
            code = "upper_bound"
        elif value == 0:
            code = "forbidden_value"
        elif value % 5:
            code = "not_multiple_of"
        elif value != member:
            code = "not_in_set"
        else:
            continue
        report_expected.append((i, 0, code, ("value",), None))
    batch = pa.record_batch([array], names=["value"])
    source = source_for(protocol, [batch])
    report = lc.arrow.read(source).validate(schema)
    assert report.error_count == len(report_expected)
    assert details(report) == report_expected
    assert lc.arrow.read(None).check_schema(schema, batch.schema).valid
    expect_releases(source, 1)


def replace_format(node, tag):
    value = c.create_string_buffer(tag)
    return replace(node, "format", c.addressof(value), value)


def fixed_interval(kind, parts):
    code = {lc.YearMonthInterval: "i", lc.DayTimeInterval: "ii", lc.MonthDayNanoInterval: "iiq"}[kind]
    payload = b"".join(struct.pack("=" + code, *part) for part in parts)
    stride = struct.calcsize("=" + code)
    buffer = pa.allocate_buffer(len(payload))
    memoryview(buffer).cast("B")[:] = payload
    return pa.Array.from_buffers(pa.binary(stride), len(parts), [None, buffer])


@pytest.mark.parametrize("protocol", ["array", "stream"])
@pytest.mark.parametrize("kind, tag, parts, name, failures", [
    (lc.YearMonthInterval, b"tiM", [(-(1 << 31),), (0,), ((1 << 31) - 1,)], "months", [0]),
    (lc.DayTimeInterval, b"tiD", [(1, -1), (0, (1 << 31) - 1), (-1, 0)], "days", [2]),
    (lc.MonthDayNanoInterval, b"tin", [(0, 1, -(1 << 63)), (-1, 0, 0), (0, -1, (1 << 63) - 1)], "nanoseconds", [0]),
])
def test_interval_layouts_and_exact_component_order(protocol, kind, tag, parts, name, failures):
    schema = schema_for(Annotated[kind, lc.Component(name, lc.Ge(0))])
    batch = pa.record_batch([fixed_interval(kind, parts)], names=["value"])

    class Metadata:
        def __arrow_c_schema__(self):
            capsule = batch.schema.__arrow_c_schema__()
            # Hand-written format over a compatible, independently packed
            # fixed-width buffer. Keep the replacement string live.
            self.tag = c.create_string_buffer(tag)
            from arrow_ffi import _CArrowSchema
            child(_CArrowSchema.from_address(GET_POINTER(capsule, b"arrow_schema")), 0).format = c.addressof(self.tag)
            return capsule

    assert lc.arrow.read(None).check_schema(schema, Metadata()).valid
    source = source_for(protocol, [batch], patch_schema=lambda root: replace_format(child(root, 0), tag))
    arrow_report = lc.arrow.read(source).validate(schema)
    row_report = lc.records.read([{'value': kind(*part)} for part in parts]).validate(schema)
    wanted = [(i, 0, "lower_bound", ("value",), name) for i in failures]
    assert details(arrow_report) == details(row_report) == wanted
    expect_releases(source, 1)


@pytest.mark.parametrize("protocol", ["array", "stream"])
def test_nested_decimal_scale_paths_and_unreachable_slots(protocol):
    class Exact(lca.Model):
        amount: Annotated[Decimal, lca.Decimal256(76, 256)]
        instant: Annotated[datetime, lc.Timestamp("ns"), lc.Ge(lc.Ticks(0))]

    class Journal(lca.Model):
        entries: Annotated[list[Exact], lc.MaxLength(1)] | None

    amounts = [1, 10**76, 1, 10**76]
    decimals = arrow_bytes(pa.decimal256(76, 256), amounts, 32)
    ticks = arrow_bytes(pa.timestamp("ns"), [0, -1000, 1000, -1000], 8)
    entries = pa.StructArray.from_arrays([decimals, ticks], names=["amount", "instant"])
    lists = pa.ListArray.from_arrays(pa.array([0, 1, 3, 4], type=pa.int32()), entries,
                                     mask=pa.array([False, False, True]))
    batch = pa.record_batch([lists], names=["entries"]).slice(1)
    schema = Journal.compile()
    source = source_for(protocol, [batch])
    report = lc.arrow.read(source, workers=8).validate(schema, options=lc.ValidationOptions(summarize=True))
    assert report.execution.effective_workers == 1
    assert details(report) == [
        (0, 0, "max_length", ("entries",), None),
        (0, 0, "out_of_range", ("entries", 0, "amount"), None),
        (0, 0, "lower_bound", ("entries", 0, "instant"), None),
    ]
    row_reports = lc.records.read(
        [
            {
                "entries": [
                    {
                        "amount": Decimal((0, (1,) + (0,) * 76, -256)),
                        "instant": datetime(1969, 12, 31, 23, 59, 59, 999999),
                    },
                    {"amount": Decimal("1e-256"), "instant": datetime(1970, 1, 1, 0, 0, 0, 1)},
                ]
            },
            {"entries": None},
        ]
    ).validate(schema)
    assert details(report) == details(row_reports)
    expect_releases(source, 1)

    wrong_decimals = arrow_bytes(pa.decimal256(76, 0), amounts, 32)
    wrong_entries = pa.StructArray.from_arrays([wrong_decimals, ticks], names=["amount", "instant"])
    wrong_lists = pa.ListArray.from_arrays(pa.array([0, 4], type=pa.int32()), wrong_entries)
    wrong = pa.record_batch([wrong_lists], names=["entries"])
    mismatch = lc.arrow.read(None).check_schema(schema, wrong.schema)
    issue, = mismatch.errors
    assert issue.code == "physical_type"
    assert "Decimal256(76, 256)" in issue.expected_type and "Decimal256(76, 0)" in issue.actual_type
    with pytest.raises(lc.SchemaMismatchError) as caught:
        lc.arrow.read(source_for(protocol, [wrong])).validate(schema).raise_for_errors()
    assert (caught.value.report.stage, caught.value.report.error_count, caught.value.report.errors) == (
        "metadata",
        mismatch.error_count,
        mismatch.errors,
    )


@pytest.mark.parametrize("protocol", ["array", "stream"])
@pytest.mark.parametrize("actual", [
    pa.timestamp("us", "UTC"), pa.timestamp("ns"), pa.timestamp("ns", "+00:00"),
    pa.timestamp("ns", "America/New_York"), pa.timestamp("ns", "é" * 2_000),
    pa.binary(8), pa.int64(),
])
def test_exact_metadata_mismatch_before_pulling_rows(protocol, actual):
    schema = Entry.compile()
    batch = pa.record_batch([
        pa.array([], type=actual), pa.array([], type=pa.decimal256(76, 2)),
    ], names=["posted", "amount"])
    expected = lc.arrow.read(None).check_schema(schema, batch.schema)
    issue, = expected.errors
    assert (issue.code, issue.field_index) == ("physical_type", 0)
    assert issue.expected_type == 'Timestamp(ns, timezone="UTC")'
    assert len(issue.actual_type.encode()) <= 128
    source = source_for(protocol, [batch])
    with pytest.raises(lc.SchemaMismatchError) as caught:
        lc.arrow.read(source).validate(schema).raise_for_errors()
    assert (caught.value.report.stage, caught.value.report.error_count, caught.value.report.errors) == (
        "metadata",
        expected.error_count,
        expected.errors,
    )
    if protocol == "stream":
        assert source.pulls == 0
    expect_releases(source, 0 if protocol == "stream" else 1)


def test_date_alias_hint_and_domain_parity():
    wrong = pa.schema([("value", pa.date64())])
    alias, explicit = schema_for(date), schema_for(lc.Date32)
    assert lc.arrow.read(None).estimate_workspace(alias) == lc.arrow.read(None).estimate_workspace(explicit)
    assert lc.arrow.read(None).check_schema(alias, wrong).errors[0].annotation_alias == "date"
    assert lc.arrow.read(None).check_schema(explicit, wrong).errors[0].annotation_alias is None
    batch = pa.record_batch([pa.array([date(2000, 2, 29)], type=pa.date32())], names=["value"])
    assert lc.arrow.read(batch).validate(alias) == lc.arrow.read(batch).validate(explicit)


@pytest.mark.parametrize("protocol", ["array", "stream"])
@pytest.mark.parametrize("cap", [0, 1, 100])
@pytest.mark.parametrize("defect", ["buffers", "pointer", "span", "alignment", "offset", "children", "format"])
def test_malformed_storage_fails_closed(protocol, cap, defect):
    schema = Entry.compile()
    batch = ledger([0, -1], [0, 1])

    def patch(root):
        leaf = child(root, 1)
        if defect == "buffers":
            return replace(leaf, "n_buffers", 1)
        if defect == "span":
            return replace(leaf, "offset", (1 << 62))
        if defect == "offset":
            return replace(leaf, "offset", -1)
        if defect == "children":
            return replace(leaf, "n_children", 1)
        payload = c.create_string_buffer(128)
        aligned = (c.addressof(payload) + 15) & ~15
        view = (c.c_void_p * 2)(None, None if defect == "pointer" else aligned + 1)
        return replace(leaf, "buffers", c.addressof(view), (view, payload))

    patches = ({"patch_schema": lambda root: replace_format(child(root, 1), b"d:76,2147483648,256")}
               if defect == "format" else {"patch_batch": patch})
    source = source_for(protocol, [batch], **patches)
    with pytest.raises(lc.UnsupportedInputError) as error:
        lc.arrow.read(source).validate(schema, options=lc.ValidationOptions(max_errors=cap))
    assert type(error.value) is lc.UnsupportedInputError
    expect_releases(source, 0 if protocol == "stream" and defect == "format" else 1)


def test_late_stream_failures_limit_and_dual_exporter():
    schema = Entry.compile()
    batch = ledger([-1], [1])
    source = StreamOnly([batch, batch], bad_batch=2,
                        patch_batch=lambda root: replace(child(root, 1), "n_buffers", 1))

    class Dual:
        def __arrow_c_stream__(self):
            return source.__arrow_c_stream__()

        def __arrow_c_array__(self):
            pytest.fail("dual exporter must not fall back to the array path")

    with pytest.raises(lc.UnsupportedInputError):
        lc.arrow.read(Dual()).validate(schema, options=lc.ValidationOptions(max_errors=1))
    expect_releases(source, 2)
    assert source.pulls == 2

    source = StreamOnly([batch, batch])
    with pytest.raises(lc.LimitExceededError):
        lc.arrow.read(source, max_batches=1).validate(schema)
    expect_releases(source, 2)

    source = StreamOnly([batch, batch])
    raw = _CArrowArrayStream.from_address(GET_POINTER(source.capsule, b"arrow_array_stream"))
    original = CALL(raw.get_next)
    calls = []

    @CALL
    def fail(stream, out):
        calls.append(1)
        return original(stream, out) if len(calls) == 1 else 5

    source.callbacks.append(fail)
    raw.get_next = c.cast(fail, c.c_void_p).value
    with pytest.raises(lc.ProducerError):
        lc.arrow.read(source).validate(schema, options=lc.ValidationOptions(max_errors=1))
    expect_releases(source, 1)


def test_slices_parallel_prefix_caps_and_concurrent_calls():
    # More than 32 MiB of touched values to exercise the real worker policy.
    rows = 1_050_000
    amounts = [2 if i % 7 == 0 else 5 for i in range(rows)]
    timestamps = [-1 if i % 5 == 0 else 1 for i in range(rows)]
    data = ledger(timestamps, amounts)
    schema = Entry.compile()
    expected = [
        (i, column, code, (("posted", "amount")[column],), None)
        for i in range(rows)
        for column, divisor, code in (
            (0, 5, "lower_bound"),
            (1, 7, "not_multiple_of"),
        )
        if i % divisor == 0
    ]
    for workers in (1, 2, 4, 8):
        for cap in (0, 1, 100, 1024, 1025):
            plan = lc.arrow.read(None, workers=workers).estimate_workspace(
                schema, options=lc.ValidationOptions(max_errors=cap, summarize=True)
            )
            report = lc.arrow.read(data, workers=workers).validate(
                schema,
                options=lc.ValidationOptions(
                    summarize=True, max_errors=cap, max_workspace_bytes=plan.required_bytes
                ),
            )
            assert report.error_count == len(expected)
            assert details(report) == expected[:cap]
            assert report.workspace.managed_bytes == plan.required_bytes
            if workers == 8 and os.environ.get("LICANIUS_TEST_REQUIRE_PARALLEL") == "1":
                assert report.execution.effective_workers > 1

    validity = [i % 3 != 0 for i in range(90)]
    amounts = arrow_bytes(pa.decimal256(76, 2), [1] * 90, 32, validity)
    decimal_only = schema_for(Annotated[Decimal, lca.Decimal256(76, 2), lc.MultipleOf(lc.Coefficient(5))] | None)
    with ThreadPoolExecutor(max_workers=4) as executor:
        def sample(offset):
            batch = pa.record_batch([amounts.slice(offset, 20)], names=["value"])
            return offset, details(
                lc.arrow.read(batch).validate(decimal_only, options=lc.ValidationOptions(max_errors=100))
            )

        for offset, result in executor.map(sample, range(64)):
            assert result == [(i, 0, "not_multiple_of", ("value",), None) for i in range(20) if validity[offset + i]]


def test_mixed_encoded_sibling_and_budget_before_export():
    class Mixed(lca.Model):
        date: date
        name_id: Annotated[lc.Int64, lca.Dictionary(lc.Int16), lc.Ge(0)]

    data = pa.record_batch([
        pa.array([date(2020, 1, 1)], type=pa.date32()),
        pa.DictionaryArray.from_arrays(pa.array([0], type=pa.int16()), pa.array([-1], type=pa.int64())),
    ], names=["date", "name_id"])
    schema = Mixed.compile()
    plan = lc.arrow.read(None).estimate_workspace(schema)

    class Uncalled:
        def __arrow_c_array__(self):
            pytest.fail("source called before reservation")

    with pytest.raises(lc.MemoryBudgetError) as caught:
        lc.arrow.read(Uncalled()).validate(
            schema, options=lc.ValidationOptions(max_workspace_bytes=plan.required_bytes - 1)
        )
    assert caught.value.required_bytes == plan.required_bytes
    assert details(
        lc.arrow.read(data).validate(schema, options=lc.ValidationOptions(max_workspace_bytes=plan.required_bytes))
    ) == [
        (0, 1, "lower_bound", ("name_id",), None),
    ]


def test_decimal256_wide_divisor_and_adjacent_equality():
    rng = random.Random(8001)
    step = 2**187 + 261
    values = [sign * (step * rng.randrange(1, 65536) + change)
              for sign in (-1, 1) for change in (-1, 0, 1) for _ in range(20)]
    boundary = 10**75 + 1
    data = pa.record_batch([
        arrow_bytes(pa.decimal256(76, 2), values + [0], 32),
        arrow_bytes(pa.decimal256(76, 2), [boundary + i % 2 for i in range(len(values) + 1)], 32),
    ], names=["amount", "adjacent"])

    class Exact(lca.Model):
        amount: Annotated[Decimal, lca.Decimal256(76, 2), lc.MultipleOf(lc.Coefficient(step))]
        adjacent: Annotated[Decimal, lca.Decimal256(76, 2), lc.Eq(lc.Coefficient(boundary))]

    expected = []
    for i, value in enumerate(values + [0]):
        if value % step:
            expected.append((i, 0, "not_multiple_of", ("amount",), None))
        if i % 2:
            expected.append((i, 1, "not_equal", ("adjacent",), None))
    for protocol in ("array", "stream"):
        source = source_for(protocol, [data])
        actual = lc.arrow.read(source).validate(Exact.compile(), options=lc.ValidationOptions(max_errors=200))
        assert details(actual) == expected
        expect_releases(source, 1)


def test_component_is_retained_by_large_prefix_reconstruction():
    class Period(lca.Model):
        value: Annotated[lc.MonthDayNanoInterval, lc.Component("days", lc.Ge(0)),
                         lc.Component("nanoseconds", lc.Ge(0))]

    # Offset and callback tracking are independent from PyArrow's calendar
    # conversion routines. Arrow bytes map directly to the component tuple.
    parts = [(0, -1, 0) if i % 2 == 0 else (0, 0, -1) for i in range(2_100)]
    batch = pa.record_batch([fixed_interval(lc.MonthDayNanoInterval, parts)], names=["value"])
    for cap in (1, 1024, 1025, 2200):
        source = ArrayOnly(batch, patch_schema=lambda root: replace_format(child(root, 0), b"tin"))
        report = lc.arrow.read(source, workers=4).validate(
            Period.compile(), options=lc.ValidationOptions(max_errors=cap, summarize=True)
        )
        assert report.error_count == len(parts)
        assert details(report) == [
            (i, 0, "lower_bound", ("value",), "nanoseconds" if i % 2 else "days")
            for i in range(min(cap, len(parts)))
        ]
        assert [(item.code, item.count) for item in report.failure_summary] == [("lower_bound", len(parts))]
        expect_releases(source, 1)


def test_interruption_discards_findings_and_releases_acquired_batches():
    import _thread
    from threading import Event, Thread

    schema = Entry.compile()
    first = ledger([-1], [1])
    length = 630_000
    payload = pa.allocate_buffer(length * 32)
    memoryview(payload).cast("B")[:] = bytes(length * 32)
    large = pa.record_batch([
        pa.Array.from_buffers(pa.timestamp("ns", "UTC"), length, [None, pa.py_buffer(bytes(length * 8))]),
        pa.Array.from_buffers(pa.decimal256(76, 2), length, [None, payload]),
    ], names=["posted", "amount"])
    source = StreamOnly([first, large])
    raw = _CArrowArrayStream.from_address(GET_POINTER(source.capsule, b"arrow_array_stream"))
    original = CALL(raw.get_next)
    entered = Event()
    ready = Event()

    @CALL
    def next_batch(stream, out):
        status = original(stream, out)
        if source.pulls == 2:
            entered.set()
        return status

    raw.get_next = c.cast(next_batch, c.c_void_p).value

    def interrupt():
        ready.set()
        if entered.wait(timeout=5):
            _thread.interrupt_main()

    thread = Thread(target=interrupt)
    interval = sys.getswitchinterval()
    try:
        # Keep both producer callbacks on the caller's timeslice. The
        # interrupter enters Python after the second batch detaches.
        sys.setswitchinterval(10.0)
        thread.start()
        assert ready.wait(timeout=5)
        with pytest.raises(KeyboardInterrupt):
            lc.arrow.read(source).validate(schema, options=lc.ValidationOptions(max_errors=1))
    finally:
        sys.setswitchinterval(interval)
        thread.join(timeout=5)
    assert not thread.is_alive()
    expect_releases(source, 2)


@pytest.mark.parametrize("protocol", ["array", "stream"])
@pytest.mark.parametrize("divisor", [1, 5, 2**29, 2**29 + 1, 2**187 + 261])
@pytest.mark.parametrize("with_bounds", [False, True])
def test_decimal256_divisibility_specializations(protocol, divisor, with_bounds):
    limit = 10**76
    lower, upper = -(10**75), 10**75
    rules = [lc.MultipleOf(lc.Coefficient(divisor))]
    if with_bounds:
        rules += [lc.Ge(lc.Coefficient(lower)), lc.Le(lc.Coefficient(upper))]
    schema = schema_for(Annotated[Decimal, lca.Decimal256(76, 2), *rules])
    coefficients = [-2**255, -limit, -limit + 1, lower - 1, lower, 0,
                    upper, upper + 1, limit - 1, limit, 2**255 - 1]
    rng = random.Random(8001)
    for _ in range(40):
        multiple = divisor * rng.randrange(-(limit // divisor), limit // divisor)
        coefficients.extend([multiple - 1, multiple, multiple + 1])
    expected = []
    for row, value in enumerate(coefficients):
        if abs(value) >= limit:
            code = "out_of_range"
        elif with_bounds and value < lower:
            code = "lower_bound"
        elif with_bounds and value > upper:
            code = "upper_bound"
        elif value % divisor:
            code = "not_multiple_of"
        else:
            continue
        expected.append((row, 0, code, ("value",), None))
    arr = arrow_bytes(pa.decimal256(76, 2), [0, *coefficients], 32).slice(1)
    batch = pa.record_batch([arr], names=["value"])
    source = source_for(protocol, [batch])
    report = lc.arrow.read(source).validate(schema, options=lc.ValidationOptions(max_errors=100))
    assert report.error_count == len(expected)
    assert details(report) == expected[:100]
    expect_releases(source, 1)


@pytest.mark.parametrize("cap", [0, 1, 100, 1025])
def test_sliced_tick_ranges_with_and_without_summary(cap):
    class Ranges(lca.Model):
        posted: Annotated[datetime, lc.Timestamp("ns"), lc.Ge(lc.Ticks(-5)), lc.Le(lc.Ticks(5))]
        elapsed: Annotated[timedelta, lc.Duration("ns"), lc.Ge(lc.Ticks(0))]
        unrestricted: Annotated[datetime, lc.Timestamp("ns")]

    posted = [-2**63, -6, -5, 0, 5, 6, 2**63 - 1] * 257
    elapsed = [2**63 - 1, -1, 0, 1, -2**63, 0, 0] * 257
    batch = pa.record_batch(
        [arrow_bytes(pa.timestamp("ns"), [0, *posted], 8).slice(1),
         arrow_bytes(pa.duration("ns"), [0, *elapsed], 8).slice(1),
         arrow_bytes(pa.timestamp("ns"), [0, *posted], 8).slice(1)],
        names=["posted", "elapsed", "unrestricted"],
    )
    expected = []
    for row, (tick, duration) in enumerate(zip(posted, elapsed)):
        if tick < -5 or tick > 5:
            expected.append((row, 0, "lower_bound" if tick < -5 else "upper_bound", ("posted",), None))
        if duration < 0:
            expected.append((row, 1, "lower_bound", ("elapsed",), None))
    schema = Ranges.compile()
    for summarize in (False, True):
        source = source_for("stream", [batch.slice(0, 290), batch.slice(290, 0), batch.slice(290)])
        estimate = lc.arrow.read(None).estimate_workspace(
            schema, options=lc.ValidationOptions(max_errors=cap, summarize=summarize)
        )
        report = lc.arrow.read(source).validate(
            schema,
            options=lc.ValidationOptions(
                max_errors=cap, summarize=summarize, max_workspace_bytes=estimate.required_bytes
            ),
        )
        assert report.error_count == len(expected)
        assert details(report) == expected[:cap]
        assert report.workspace.managed_bytes == estimate.required_bytes
        if summarize:
            assert [(x.field_index, x.code, x.count) for x in report.failure_summary] == [
                (0, "lower_bound", 514), (0, "upper_bound", 514), (1, "lower_bound", 514),
            ]
        expect_releases(source, 3)
