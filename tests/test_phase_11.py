"""Installed tests for ordered Arrow datasets."""


from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from itertools import groupby
import pickle
import random
from typing import Annotated

import licanius as lc
import licanius.arrow as lca
import pytest

pa = pytest.importorskip("pyarrow")
ref = lc.FieldRef


class Event(lca.Model):
    key: Annotated[lc.UInt64, lc.Alias("account.id")]
    seq: lc.UInt64 | None
    amount: int | None


LAYOUT = pa.schema([("account.id", pa.uint64()), ("seq", pa.uint64()), ("amount", pa.int64())])
KEY = (ref("key"),)
RULES = (
    lc.GroupCount("count", by=KEY, lower=2, upper=3),
    lc.SequenceStep("step", ref("seq"), on_null="fail"),
    lc.GroupSum("sum", ref("amount"), by=KEY, lower=0, upper=4, on_null="fail"),
)


def batch(rows):
    return pa.RecordBatch.from_arrays(
        [pa.array([row[index] for row in rows], type=field.type)
         for index, field in enumerate(LAYOUT)],
        schema=LAYOUT,
    )


def observed(report):
    return [(issue.row, issue.field_index, issue.code, issue.rule_id) for issue in report.errors]


class ArrayOnly:
    def __init__(self, value):
        self.value = value

    def __arrow_c_array__(self):
        return self.value.__arrow_c_array__()


class StreamOnly:
    def __init__(self, value):
        self.value = value

    def __arrow_c_stream__(self):
        return self.value.__arrow_c_stream__()


def oracle(rows):
    # Independent, materializing reference. Compute adjacency and contiguous
    # group results separately, then sort by row and scope.
    findings = []
    for index, (_, seq, _) in enumerate(rows):
        if seq is None:
            findings.append((index, 1, 1, "dataset_null", "step"))
        elif index and rows[index - 1][1] is not None and seq - rows[index - 1][1] != 1:
            findings.append((index, 1, 1, "sequence_step", "step"))
    runs = [list(run) for _, run in groupby(enumerate(rows), key=lambda item: item[1][0])]
    for index, run in enumerate(runs):
        if run[0][1][0] is None:
            break
        if index and run[0][1][0] < runs[index - 1][0][1][0]:
            findings.extend((run[0][0], order, None, "group_key_order", name)
                            for order, name in [(0, "count"), (2, "sum")])
            break
        amounts = [row[2] for _, row in run]
        findings.extend((row, 2, 2, "dataset_null", "sum") for (row, _), amount in zip(run, amounts) if amount is None)
        next_key = runs[index + 1][0][1][0] if index + 1 < len(runs) else None
        if index + 1 < len(runs) and (next_key is None or next_key < run[0][1][0]):
            continue
        if not 2 <= len(run) <= 3:
            findings.append((run[-1][0], 3, None, "group_count_bounds", "count"))
        if None not in amounts and not 0 <= sum(amounts) <= 4:
            findings.append((run[-1][0], 4, None, "group_sum_bounds", "sum"))
    # Ordinary required-null findings still apply after group rules disable.
    findings.extend((i, -1, 0, "null_not_allowed", None) for i, row in enumerate(rows) if row[0] is None)
    return [(row, field, code, rule) for row, _, field, code, rule in sorted(findings, key=lambda item: item[:2])]


@pytest.mark.parametrize("cap", [0, 1, 100, 1024, 1025, 4096])
@pytest.mark.parametrize("workers", [1, 4, 64])
def test_seeded_oracle_across_transports(cap, workers):
    randomizer = random.Random(116)
    rows = [(key, i if i % 11 else None, randomizer.choice([None, -3, 1, 5]))
            for i, key in enumerate(sorted(randomizer.randrange(1600) for _ in range(2600)))]
    rows[2340] = (0, 55, None)
    rows[2590] = (None, None, None)
    expected = oracle(rows)
    schema = Event.compile(dataset_rules=RULES)
    opts = dict(max_errors=cap, workers=workers, summarize=True)
    estimate = lc.arrow.read(None, workers=opts["workers"]).estimate_workspace(
        schema, options=lc.ValidationOptions(max_errors=opts["max_errors"], summarize=opts["summarize"])
    )
    whole = batch([(0, 0, 0), *rows]).slice(1)
    parts = [whole.slice(i, 17) for i in range(0, len(rows), 17)]
    parts.insert(2, batch([]))
    for source in (ArrayOnly(whole), pa.Table.from_batches(parts),
                   StreamOnly(pa.RecordBatchReader.from_batches(LAYOUT, parts))):
        report = lc.arrow.read(source, workers=opts["workers"]).validate(
            schema,
            options=lc.ValidationOptions(
                max_workspace_bytes=estimate.required_bytes,
                max_errors=opts["max_errors"],
                summarize=opts["summarize"],
            ),
        )
        assert report.rows_examined == len(rows)
        assert report.error_count == len(expected)
        assert observed(report) == expected[:cap]
        assert report.truncated == (cap < len(expected))
        assert report.execution.requested_workers == workers and report.execution.effective_workers == 1
        assert report.workspace.managed_bytes == estimate.required_bytes
        assert dict(report.workspace.categories) == dict(estimate.categories)
        assert dict(report.workspace.categories)["dataset_rules"] > 0
        assert all(
            issue.path == (() if issue.field_index is None else (schema.fields[issue.field_index],))
            and not issue.path_truncated
            for issue in report.errors
        )
        keys = {(field, code) for _, field, code, _ in expected}
        summary = [(field, code, sum(item[1:3] == (field, code) for item in expected))
                   for field, code in sorted(keys, key=lambda key: (key[0] is None, key[0], key[1]))]
        assert [(f.field_index, f.code, f.count) for f in report.failure_summary] == summary
    assert estimate.effective_workers_upper_bound == 1
    assert whole.column(2).to_pylist() == [row[2] for row in rows]


@pytest.mark.parametrize("key,code", [(1, "group_key_order"), (None, "null_not_allowed")])
def test_invalid_same_row_key_precedes_null_sum(key, code):
    schema = Event.compile(dataset_rules=RULES)
    rows = [(2, 0, None), (key, 1, None), (3, 2, None)]
    report = lc.arrow.read(batch(rows)).validate(schema)
    assert observed(report) == oracle(rows)
    assert [e.code for e in report.errors] == ["dataset_null", code] + (
        ["group_key_order"] if key is not None else []
    )


def test_wide_integer_differences_and_totals():
    maximum = 2**64 - 1
    schema = Event.compile(dataset_rules=(
        lc.SequenceStep("negative", ref("seq"), step=-maximum),
        lc.SequenceStep("plus", ref("seq")),
        lc.GroupSum("sum", ref("seq"), by=KEY, lower=2 * maximum, upper=2 * maximum),
    ))
    batches = [batch([(1, maximum, 0), (1, maximum, 0)]), batch([(1, 0, 0)])]
    report = lc.arrow.read(pa.RecordBatchReader.from_batches(LAYOUT, batches)).validate(schema)
    assert [(e.row, e.rule_id) for e in report.errors] == [(1, "negative"), (1, "plus"), (2, "plus")]
    below = Event.compile(dataset_rules=(lc.GroupSum("sum", ref("seq"), by=KEY, upper=2 * maximum - 1),))
    assert observed(lc.arrow.read(batches[0]).validate(below)) == [(1, None, "group_sum_bounds", "sum")]


@pytest.mark.parametrize("scale", [2, -2])
@pytest.mark.parametrize("sign", [1, -1])
def test_decimal256_widening_and_cancellation(scale, sign):
    class Ledger(lca.Model):
        key: int
        amount: Annotated[Decimal, lca.Decimal256(76, scale)]

    coefficient = sign * (10**76 - 1)
    values = [coefficient, coefficient, -coefficient]
    storage = pa.py_buffer(b"".join(value.to_bytes(32, "little", signed=True) for value in values))
    decimals = pa.Array.from_buffers(pa.decimal256(76, scale), len(values), [None, storage])
    arrow = pa.record_batch(
        [pa.array([1, 1, 1]), decimals],
        names=["key", "amount"],
    )
    def schema(total):
        bound = lc.Coefficient(total)
        return Ledger.compile(dataset_rules=(
            lc.GroupSum("total", ref("amount"), by=(ref("key"),), lower=bound, upper=bound),
        ))

    assert lc.arrow.read(arrow).validate(schema(coefficient)).valid
    assert lc.arrow.read(arrow.slice(0, 2)).validate(schema(2 * coefficient)).valid
    assert observed(lc.arrow.read(arrow.slice(0, 2)).validate(schema(2 * coefficient - 1))) == [
        (1, None, "group_sum_bounds", "total"),
    ]
    assert observed(lc.arrow.read(arrow).validate(schema(coefficient + 1))) == [(2, None, "group_sum_bounds", "total")]


def test_mixed_scopes_and_closure_order():
    class Product(lca.Model):
        ordered: int
        shipped: int
        price: Annotated[int, lc.Ge(0)]

    class Order(lca.Model):
        key: int
        seq: int
        limit: int
        products: list[Product]

    schema = Order.compile(
        predicates=(
            lc.RowPredicate("limit", lc.Compare(ref("seq"), "<=", ref("limit"))),
            lc.ItemPredicate("shipped", ref("products"), lc.Compare(ref("shipped"), "<=", ref("ordered"))),
        ),
        dataset_rules=(
            lc.GroupCount("count", by=(ref("key"),), upper=1),
            lc.SequenceStep("step", ref("seq")),
            lc.GroupSum("sum", ref("seq"), by=(ref("key"),), upper=10),
            lc.Monotonic("sorted", ref("seq"), strict=True),
        ),
    )
    products = pa.list_(pa.struct([(name, pa.int64()) for name in ("ordered", "shipped", "price")]))
    layout = pa.schema([("key", pa.int64()), ("seq", pa.int64()), ("limit", pa.int64()), ("products", products)])
    first = pa.RecordBatch.from_pylist([
        dict(key=1, seq=10, limit=10, products=[]),
        dict(key=1, seq=9, limit=8, products=[dict(ordered=2, shipped=3, price=-1)]),
    ], schema=layout)
    next_batch = pa.RecordBatch.from_pylist([dict(key=2, seq=10, limit=9, products=[])], schema=layout)
    expected = [
        (1, None, "predicate_failed", "limit"), (1, 3, "predicate_failed", "shipped"),
        (1, 3, "lower_bound", None), (1, 1, "sequence_step", "step"),
        (1, 1, "not_monotonic", "sorted"), (1, None, "group_count_bounds", "count"),
        (1, None, "group_sum_bounds", "sum"),
    ]
    report = lc.arrow.read(first).validate(schema)
    assert observed(report) == expected
    assert [e.path for e in report.errors] == [
        (),
        ("products", 0),
        ("products", 0, "price"),
        ("seq",),
        ("seq",),
        (),
        (),
    ]
    passing = pa.RecordBatch.from_pylist([dict(key=2, seq=10, limit=10, products=[])], schema=layout)
    assert (
        observed(lc.arrow.read(pa.RecordBatchReader.from_batches(layout, [first, passing])).validate(schema))
        == expected
    )
    for cap in (0, 1, 7, 8, 100):
        report = lc.arrow.read(pa.RecordBatchReader.from_batches(layout, [first, next_batch])).validate(
            schema, options=lc.ValidationOptions(max_errors=cap, summarize=True)
        )
        assert report.error_count == 8 and report.truncated == (cap < 8)
        assert observed(report) == (expected + [(2, None, "predicate_failed", "limit")])[:cap]
        assert sum(f.count for f in report.failure_summary) == 8
    assert pickle.loads(pickle.dumps(report)) == report


def test_preflight_limits_and_concurrent_reuse():
    schema = Event.compile(dataset_rules=RULES)

    class Untouched:
        def __iter__(self):
            pytest.fail("iterated input during preflight")

        def __arrow_c_stream__(self):
            pytest.fail("exported source during preflight")

    estimate = lc.arrow.read(None).estimate_workspace(schema, options=lc.ValidationOptions(max_errors=0))
    with pytest.raises(lc.MemoryBudgetError) as err:
        lc.arrow.read(Untouched()).validate(
            schema, options=lc.ValidationOptions(max_errors=0, max_workspace_bytes=estimate.required_bytes - 1)
        )
    assert (err.value.required_bytes, err.value.budget_bytes) == (
        estimate.required_bytes, estimate.required_bytes - 1,
    )
    text = lc.arrow.read(Untouched(), text_sources={"seq": lc.Utf8}, max_batches=1)
    for result in (
        lc.records.read_one({}).validate(schema),
        lc.records.read(Untouched()).validate(schema, coerce=True),
        lc.records.read(Untouched()).normalize(schema, coerce=True),
        lc.json.read(b"malformed").validate(schema, coerce=True),
        lc.json.read(b"malformed").normalize(schema, coerce=True),
        text.validate(schema, coerce=True),
        text.normalize(schema, coerce=True, max_output_bytes=0),
    ):
        if isinstance(result, tuple):
            report, output = result
            assert output is None
        else:
            report = result
        assert report.unsupported.feature == "ordered_dataset"
    assert lc.records.read([]).estimate_workspace(schema).feature == "ordered_dataset"
    assert lc.arrow.read(None).check_schema(schema, LAYOUT).valid
    with pytest.raises(lc.SchemaMismatchError):
        lc.arrow.read(pa.record_batch([pa.array([], type=pa.int64())], names=["other"])).validate(
            schema
        ).raise_for_errors()
    rows = [(1, 1, 1), (1, 3, 2)]
    def reader():
        return pa.RecordBatchReader.from_batches(LAYOUT, [batch(rows), batch([])])

    with pytest.raises(lc.LimitExceededError):
        lc.arrow.read(reader(), max_batches=1).validate(schema, options=lc.ValidationOptions(max_errors=0))
    assert observed(lc.arrow.read(reader(), max_batches=2).validate(schema)) == oracle(rows)
    with ThreadPoolExecutor(max_workers=4) as executor:
        assert (
            list(executor.map(lambda _: observed(lc.arrow.read(reader()).validate(schema)), range(12)))
            == [oracle(rows)] * 12
        )
    assert Event.compile() is Event.compile(dataset_rules=())
    assert lc.arrow.read(batch(rows)).validate(Event.compile()).valid


@pytest.mark.parametrize("rule", [
    lc.SequenceStep("bad", ref("seq"), step=2**64),
    lc.SequenceStep("bad", ref("seq"), step=True),
    lc.Monotonic("bad", ref("seq"), strict=1),
    lc.Monotonic("bad", ref("seq"), on_null="pass"),
    lc.Monotonic("bad-id", ref("seq")),
    lc.Monotonic("bad", ref("account", "id")),
    lc.Monotonic("bad", ref("account.id")),  # rules name fields by Python name
    lc.GroupCount("bad", by=(ref("seq"),), lower=0),
    lc.GroupCount("bad", by=KEY * 2, lower=0),
    lc.GroupCount("bad", by=KEY),
    lc.GroupCount("bad", by=KEY, lower=2, upper=1),
    lc.GroupCount("bad", by=KEY, upper=2**64),
    lc.GroupSum("bad", ref("amount"), by=KEY, lower=lc.Coefficient(0)),
])
def test_invalid_declarations(rule):
    with pytest.raises(lc.SchemaError):
        Event.compile(dataset_rules=(rule,))


def test_256_distinct_rule_ids():
    predicates = tuple(lc.RowPredicate(f"p{i}", lc.Compare(ref("key"), ">", ref("key"))) for i in range(128))
    datasets = tuple(lc.SequenceStep(f"d{i}", ref("seq"), on_null="fail") for i in range(128))
    schema = Event.compile(predicates=predicates, dataset_rules=datasets)
    report = lc.arrow.read(batch([(1, None, 0)])).validate(
        schema, options=lc.ValidationOptions(max_errors=256, summarize=True)
    )
    assert report.error_count == 256
    assert [e.rule_id for e in report.errors] == [r.rule_id for r in (*predicates, *datasets)]
    assert [e.field_index for e in report.errors] == [None] * 128 + [1] * 128
    assert [(f.field_index, f.code, f.count) for f in report.failure_summary] == [
        (1, "dataset_null", 128), (None, "predicate_failed", 128),
    ]
    assert pickle.loads(pickle.dumps(report)) == report
    with pytest.raises(lc.SchemaError):
        Event.compile(predicates=predicates, dataset_rules=(lc.SequenceStep("p0", ref("seq")),))
    with pytest.raises(lc.SchemaError):
        Event.compile(dataset_rules=datasets + (lc.SequenceStep("last", ref("seq")),))


@pytest.mark.parametrize("second", [None, 9])
def test_composite_keys_validate_every_component_and_keep_other_tuples(second):
    class Buckets(lca.Model):
        first: int
        second: int
        independent: int
        amount: int | None

    schema = Buckets.compile(dataset_rules=(
        lc.GroupCount("first", by=(ref("first"), ref("second")), lower=2),
        lc.GroupCount("independent", by=(ref("independent"),), lower=2),
        lc.GroupSum("total", ref("amount"), by=(ref("first"), ref("second")), upper=0, on_null="fail"),
    ))
    data = pa.record_batch(
        [pa.array([1, 2, 1, 3]), pa.array([9, 0, second, 0]), pa.array([1, 1, 2, 3]),
         pa.array([1, 1, None, None])],
        names=["first", "second", "independent", "amount"],
    )
    key_errors = [(2, 1, "null_not_allowed", None)] if second is None else [
        (2, None, "group_key_order", "first"), (2, None, "group_key_order", "total"),
    ]
    assert observed(lc.arrow.read(data).validate(schema)) == [
        (0, None, "group_count_bounds", "first"),
        (0, None, "group_sum_bounds", "total"),
        *key_errors,
        (2, None, "group_count_bounds", "independent"),
        (3, None, "group_count_bounds", "independent"),
    ]


@pytest.mark.parametrize("float_type,dtype", [(lc.Float32, pa.float32()), (lc.Float64, pa.float64())])
def test_native_temporal_ticks_and_float_zero(float_type, dtype):
    from datetime import datetime
    class Reading(lca.Model):
        time: Annotated[datetime, lc.Timestamp("ns")]
        degree: float_type | None

    schema = Reading.compile(dataset_rules=(
        lc.Monotonic("time", ref("time"), strict=True),
        lc.Monotonic("degree", ref("degree"), strict=True, on_null="fail"),
        lc.Monotonic("nondecreasing", ref("degree")),
    ))
    data = pa.record_batch(
        [pa.array([-2**63, -2**63 + 1, 2**63 - 1, 2**63 - 2, 0], type=pa.timestamp("ns")),
         pa.array([-0.0, 0.0, float("nan"), -5.0, None], type=dtype)],
        names=["time", "degree"],
    )
    assert observed(lc.arrow.read(data).validate(schema)) == [
        (1, 1, "not_monotonic", "degree"), (2, 1, "non_finite", None),
        (3, 0, "not_monotonic", "time"), (4, 0, "not_monotonic", "time"),
        (4, 1, "dataset_null", "degree"),
    ]


def test_encoded_sibling_uses_inherited_validation():
    class Encoded(lca.Model):
        seq: int
        data: Annotated[lc.UInt8, lca.Dictionary(lc.Int16), lc.Ge(1)]

    schema = Encoded.compile(dataset_rules=(lc.SequenceStep("step", ref("seq")),))
    dictionary = pa.DictionaryArray.from_arrays(pa.array([0, 1], type=pa.int16()),
                                                pa.array([1, 0], type=pa.uint8()))
    data = pa.record_batch([pa.array([2, 4]), dictionary], names=["seq", "data"])
    assert observed(lc.arrow.read(data).validate(schema)) == [
        (1, 1, "lower_bound", None), (1, 0, "sequence_step", "step"),
    ]
    with pytest.raises(lc.SchemaError):
        Encoded.compile(dataset_rules=(lc.Monotonic("order", ref("data")),))


def test_batch_owners_released_on_success_failure_and_limit():
    from test_phase_04_ffi import TrackedStream, replace

    schema = Event.compile(dataset_rules=RULES)
    batches = [batch([(1, 1, 1)]), batch([]), batch([(1, 3, 1)])]

    # Apply a callback on every get_next to observe the release count at handoff.
    from test_phase_04_ffi import CALL, GET_POINTER, _CArrowArrayStream
    import ctypes as c

    def malform(batch_ffi):
        return replace(batch_ffi, "n_children", -1)

    for malformed, limit, exception in [
        (False, None, None), (False, 2, lc.LimitExceededError),
        (True, None, lc.UnsupportedInputError), (True, 2, lc.LimitExceededError),
    ]:
        source = TrackedStream(batches, patch_batch=malform if malformed else None, bad_batch=3)
        raw = _CArrowArrayStream.from_address(GET_POINTER(source.capsule, b"arrow_array_stream"))
        get_next = CALL(raw.get_next)
        releases_before_requests = []

        @CALL
        def next_batch(stream, out):
            releases_before_requests.append(source.released["batch"])
            return get_next(stream, out)

        raw.get_next = c.cast(next_batch, c.c_void_p).value
        if exception is None:
            assert lc.arrow.read(source).validate(schema, options=lc.ValidationOptions(max_errors=0)).error_count == 1
        else:
            with pytest.raises(exception):
                lc.arrow.read(source, max_batches=limit).validate(schema, options=lc.ValidationOptions(max_errors=0))
        assert releases_before_requests == list(range(len(releases_before_requests)))
        assert source.released == {"schema": 1, "batch": 3, "stream": 1}


def test_late_producer_failure_even_after_sample_cap_and_at_limit():
    schema = Event.compile(dataset_rules=RULES)

    def fail_after_one():
        yield batch([(1, None, 1)])
        raise RuntimeError("producer stopped")

    for limit in (None, 1):
        reader = pa.RecordBatchReader.from_batches(LAYOUT, fail_after_one())
        with pytest.raises(lc.ProducerError):
            lc.arrow.read(reader, max_batches=limit).validate(schema, options=lc.ValidationOptions(max_errors=0))


def test_predecessor_is_owned_when_producer_reuses_buffer():
    import ctypes as c
    from test_phase_04_ffi import CALL, GET_POINTER, TrackedStream, _CArrowArrayStream

    memory = bytearray(8)
    values = pa.Array.from_buffers(pa.uint64(), 1, [None, pa.py_buffer(memory)])
    record = pa.RecordBatch.from_arrays([pa.array([1], type=pa.uint64()), values, pa.array([0])], schema=LAYOUT)
    source = TrackedStream([record, record])
    raw = _CArrowArrayStream.from_address(GET_POINTER(source.capsule, b"arrow_array_stream"))
    get_next = CALL(raw.get_next)

    @CALL
    def next_batch(stream, out):
        # The producer uses the same eight bytes for both batches. Once the
        # previous batch is released, the next pull can overwrite its value.
        if source.released["batch"] == source.pulls:
            memory[:] = (source.pulls + 10).to_bytes(8, "little")
        return get_next(stream, out)

    raw.get_next = c.cast(next_batch, c.c_void_p).value
    schema = Event.compile(dataset_rules=(lc.SequenceStep("step", ref("seq")),))
    assert lc.arrow.read(source).validate(schema).valid
    assert source.released == {"schema": 1, "batch": 2, "stream": 1}


@pytest.mark.parametrize("cap", [1024, 1025])
def test_dense_prefix_puts_previous_group_closure_before_next_batch(cap):
    schema = Event.compile(dataset_rules=(
        lc.SequenceStep("step", ref("seq"), on_null="fail"),
        lc.GroupCount("count", by=KEY, upper=1),
    ))
    parts = [batch([(1, None, 0)] * 1024), batch([(2, None, 0)])]
    report = lc.arrow.read(pa.RecordBatchReader.from_batches(LAYOUT, parts)).validate(
        schema, options=lc.ValidationOptions(max_errors=cap)
    )
    assert report.error_count == 1026
    expected = [(i, 1, "dataset_null", "step") for i in range(1024)]
    expected += [(1023, None, "group_count_bounds", "count"), (1024, 1, "dataset_null", "step")]
    assert observed(report) == expected[:cap]


def test_exact_bounds_can_reach_the_full_dataset_domain():
    class Ledger(lca.Model):
        key: lc.UInt64
        amount: Annotated[Decimal, lca.Decimal256(76, 2)]

    bound = (10**76 - 1) * (2**64 - 1)
    keys = (ref("key"),)
    Ledger.compile(dataset_rules=(
        lc.GroupSum("total", ref("amount"), by=keys, lower=lc.Coefficient(-bound), upper=lc.Coefficient(bound)),
    ))
    for outside in (-bound - 1, bound + 1):
        with pytest.raises(lc.SchemaError):
            Ledger.compile(dataset_rules=(
                lc.GroupSum("total", ref("amount"), by=keys, upper=lc.Coefficient(outside)),
            ))


def test_simultaneous_group_closures_follow_rule_declaration_order():
    class Record(lca.Model):
        a: int
        b: int

    schema = Record.compile(dataset_rules=(
        lc.GroupCount("a_first", by=(ref("a"),), lower=2),
        lc.GroupCount("b_second", by=(ref("b"),), lower=2),
        lc.GroupCount("a_third", by=(ref("a"),), lower=2),
    ))
    arrow = pa.record_batch([pa.array([1, 2]), pa.array([3, 4])], names=["a", "b"])
    report = lc.arrow.read(arrow).validate(schema, options=lc.ValidationOptions(max_errors=4, summarize=True))
    assert [(e.row, e.rule_id) for e in report.errors] == [
        (0, "a_first"), (0, "b_second"), (0, "a_third"), (1, "a_first"),
    ]
    assert report.error_count == 6
    assert [(f.field_index, f.code, f.count) for f in report.failure_summary] == [
        (None, "group_count_bounds", 6),
    ]


@pytest.mark.parametrize("dtype, descriptor, low, high", [
    (pa.int64(), lc.Int64, -2**63, 2**63 - 1),
    (pa.uint64(), lc.UInt64, 0, 2**64 - 1),
])
def test_valid_endpoint_steps_and_mathematical_wraparound(dtype, descriptor, low, high):
    class Counter(lca.Model):
        value: descriptor

    schema = Counter.compile(dataset_rules=(
        lc.SequenceStep("plus", ref("value")),
        lc.SequenceStep("wide", ref("value"), step=low - high),
    ))
    head = pa.record_batch([pa.array([high - 1, high], type=dtype)], names=["value"])
    tail = pa.record_batch([pa.array([low, low + 1], type=dtype)], names=["value"])
    report = lc.arrow.read(pa.RecordBatchReader.from_batches(head.schema, [head, tail])).validate(schema)
    assert observed(report) == [
        (1, 0, "sequence_step", "wide"), (2, 0, "sequence_step", "plus"),
        (3, 0, "sequence_step", "wide"),
    ]


def test_256_rule_ids_on_the_nested_route():
    class Item(lca.Model):
        count: int

    class Document(lca.Model):
        seq: int | None
        a: int
        items: list[Item]

    predicates = tuple(lc.RowPredicate(f"p{i}", lc.Compare(ref("a"), "!=", ref("a"))) for i in range(128))
    datasets = tuple(lc.SequenceStep(f"d{i}", ref("seq"), on_null="fail") for i in range(128))
    schema = Document.compile(predicates=predicates, dataset_rules=datasets)
    layout = pa.schema([("seq", pa.int64()), ("a", pa.int64()),
                        ("items", pa.list_(pa.struct([("count", pa.int64())])))])
    batch = pa.RecordBatch.from_pylist([dict(seq=None, a=1, items=[])], schema=layout)
    report = lc.arrow.read(batch).validate(schema, options=lc.ValidationOptions(max_errors=256, summarize=True))
    assert report.error_count == 256
    assert [e.rule_id for e in report.errors] == [r.rule_id for r in (*predicates, *datasets)]
    assert [e.field_index for e in report.errors] == [None] * 128 + [0] * 128
    assert [e.path for e in report.errors] == [()] * 128 + [("seq",)] * 128
    assert [(f.field_index, f.code, f.count) for f in report.failure_summary] == [
        (0, "dataset_null", 128), (None, "predicate_failed", 128),
    ]
    assert pickle.loads(pickle.dumps(report)) == report


def test_nested_nullable_key_is_rejected():
    class Grouped(lca.Model):
        key: int | None
        items: list[int]

    with pytest.raises(lc.SchemaError, match="nonnullable"):
        Grouped.compile(dataset_rules=(lc.GroupCount("count", by=(ref("key"),), lower=1),))


@pytest.mark.parametrize("width,precision", [(32, 9), (64, 18), (128, 38), (256, 76)])
def test_decimal_keys_and_sums_against_seeded_integer_oracle(width, precision):
    from collections import Counter
    from test_phase_08_arrow import arrow_bytes

    marker = getattr(lca, f"Decimal{width}")(precision, -2)
    dtype = getattr(pa, f"decimal{width}")(precision, -2)

    class Ledger(lca.Model):
        key: Annotated[Decimal, marker]
        amount: Annotated[Decimal, marker]

    maximum = 10**precision - 1
    schema = Ledger.compile(dataset_rules=(
        lc.GroupCount("pairs", by=(ref("key"),), lower=2, upper=2),
        lc.Monotonic("ascending", ref("amount")),
        lc.GroupSum("total", ref("amount"), by=(ref("key"),),
                    lower=lc.Coefficient(-maximum), upper=lc.Coefficient(maximum)),
    ))
    rng = random.Random(1100 + width)
    keys = [maximum - 199 + i // 2 for i in range(400)]
    values = [rng.randint(-maximum, maximum) for _ in keys]
    expected = []
    for i, value in enumerate(values):
        if i and value < values[i - 1]:
            expected.append((i, 1, "not_monotonic", "ascending"))
        if i % 2 and abs(values[i - 1] + value) > maximum:
            expected.append((i, None, "group_sum_bounds", "total"))
    counts = Counter((field, code) for _, field, code, _ in expected)
    whole = pa.record_batch(
        [arrow_bytes(dtype, [0, *column], width // 8) for column in (keys, values)],
        names=["key", "amount"],
    ).slice(1)
    parts = [whole.slice(i, 13) for i in range(0, len(keys), 13)]
    parts.insert(1, whole.slice(0, 0))
    for cap in (0, 1, 100, len(expected) + 1):
        for workers, source in ((1, ArrayOnly(whole)), (64, StreamOnly(
                pa.RecordBatchReader.from_batches(whole.schema, parts)))):
            options = dict(workers=workers, max_errors=cap, summarize=True)
            estimate = lc.arrow.read(None, workers=options["workers"]).estimate_workspace(
                schema,
                options=lc.ValidationOptions(max_errors=options["max_errors"], summarize=options["summarize"]),
            )
            report = lc.arrow.read(source, workers=options["workers"]).validate(
                schema,
                options=lc.ValidationOptions(
                    max_workspace_bytes=estimate.required_bytes,
                    max_errors=options["max_errors"],
                    summarize=options["summarize"],
                ),
            )
            assert report.rows_examined == len(keys) and report.error_count == len(expected)
            assert not report.valid and report.truncated == (cap < len(expected))
            assert observed(report) == expected[:cap]
            assert [(f.field_index, f.code, f.count) for f in report.failure_summary] == [
                (1, "not_monotonic", counts[1, "not_monotonic"]),
                (None, "group_sum_bounds", counts[None, "group_sum_bounds"]),
            ]
            assert report.workspace.managed_bytes == estimate.required_bytes
            assert report.execution.requested_workers == workers and report.execution.effective_workers == 1


def test_unavailable_exact_values_break_adjacency_and_invalidate_only_affected_totals():
    from datetime import time
    from test_phase_08_arrow import arrow_bytes

    class Tick(lca.Model):
        clock: Annotated[time, lc.Time32("s")]
        amount: Annotated[Decimal, lca.Decimal32(2, 0)]
        key: int

    keys = (ref("key"),)
    schema = Tick.compile(dataset_rules=(
        lc.Monotonic("clock", ref("clock")),
        lc.Monotonic("amount", ref("amount")),
        lc.GroupCount("clock_group", by=(ref("clock"),), lower=2),
        lc.GroupSum("sum", ref("amount"), by=keys, lower=lc.Coefficient(99)),
        lc.GroupCount("count", by=keys, lower=4),
    ))
    record = pa.record_batch([
        arrow_bytes(pa.time32("s"), [5, 86400, 1, 2], 4),
        arrow_bytes(pa.decimal32(2, 0), [9, 100, 1, 2], 4),
        pa.array([1, 1, 1, 2]),
    ], names=["clock", "amount", "key"])
    assert observed(lc.arrow.read(record).validate(schema)) == [
        (1, 0, "out_of_range", None), (1, 1, "out_of_range", None),
        (2, None, "group_count_bounds", "count"),
        (3, None, "group_sum_bounds", "sum"), (3, None, "group_count_bounds", "count"),
    ]


def test_shared_key_null_policies_and_required_sum_reset_at_closure():
    class Account(lca.Model):
        key: int
        amount: int | None
        other: int

    keys = (ref("key"),)
    schema = Account.compile(dataset_rules=(
        lc.GroupCount("count", by=keys, lower=2, upper=2),
        lc.GroupSum("skip", ref("amount"), by=keys, lower=2),
        lc.GroupSum("fail", ref("amount"), by=keys, lower=2, on_null="fail"),
        lc.GroupSum("other", ref("other"), by=keys, lower=2, on_null="fail"),
    ))
    record = pa.record_batch([[1, 1, 2], [None, None, 1], [None, 1, 1]], names=["key", "amount", "other"])
    assert observed(lc.arrow.read(record).validate(schema)) == [
        (0, 2, "null_not_allowed", None), (0, 1, "dataset_null", "fail"),
        (1, 1, "dataset_null", "fail"), (1, None, "group_sum_bounds", "skip"),
        (2, None, "group_count_bounds", "count"), (2, None, "group_sum_bounds", "skip"),
        (2, None, "group_sum_bounds", "fail"), (2, None, "group_sum_bounds", "other"),
    ]


def test_leaf_constraint_failure_participates_in_adjacent_and_group_checks():
    class Amount(lca.Model):
        key: int
        value: Annotated[int, lc.Ge(0)]

    schema = Amount.compile(dataset_rules=(
        lc.GroupSum("sum", ref("value"), by=(ref("key"),), lower=5, upper=5),
        lc.SequenceStep("step", ref("value"), step=4),
    ))
    record = pa.record_batch([[1, 1, 1], [5, -2, 2]], names=["key", "value"])
    assert observed(lc.arrow.read(record).validate(schema)) == [
        (1, 1, "lower_bound", None), (1, 1, "sequence_step", "step"),
    ]


def test_ties_and_failed_comparisons_update_the_predecessor():
    schema = Event.compile(dataset_rules=(
        lc.Monotonic("ascending", ref("seq")),
        lc.Monotonic("strict", ref("seq"), strict=True),
        lc.SequenceStep("step", ref("seq")),
    ))
    parts = [batch([(1, value, 0)]) for value in (1, 1, 0, 2)]
    report = lc.arrow.read(pa.RecordBatchReader.from_batches(LAYOUT, parts)).validate(schema)
    assert [(e.row, e.rule_id) for e in report.errors] == [
        (1, "strict"), (1, "step"), (2, "ascending"), (2, "strict"), (2, "step"), (3, "step"),
    ]


def test_terminal_probe_closes_group_only_on_clean_exhaustion():
    import ctypes as c
    from test_phase_04_ffi import CALL, GET_POINTER, TrackedStream, _CArrowArrayStream

    schema = Event.compile(dataset_rules=RULES)
    for failed in (False, True):
        source = TrackedStream([batch([(1, None, 1)]), batch([])])
        raw = _CArrowArrayStream.from_address(GET_POINTER(source.capsule, b"arrow_array_stream"))
        pull = CALL(raw.get_next)

        @CALL
        def probe(stream, out):
            if failed and source.pulls == 2:
                return 5
            return pull(stream, out)

        raw.get_next = c.cast(probe, c.c_void_p).value
        if failed:
            with pytest.raises(lc.ProducerError):
                lc.arrow.read(source, max_batches=2).validate(schema, options=lc.ValidationOptions(max_errors=1))
        else:
            report = lc.arrow.read(source, max_batches=2).validate(schema, options=lc.ValidationOptions(max_errors=1))
            assert report.error_count == 2 and report.truncated
            assert observed(report) == [(0, 1, "dataset_null", "step")]
        assert source.released == {"schema": 1, "batch": 2, "stream": 1}
