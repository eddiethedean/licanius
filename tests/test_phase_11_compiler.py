"""Phase 0.11 compilation and preflight work without an Arrow producer."""


from datetime import datetime
from decimal import Decimal
import sys
from typing import Annotated

import licanius as lc
import licanius.arrow as lca
import pytest


ref = lc.FieldRef
N = 2**64 - 1


@pytest.mark.parametrize("signed", [True, False])
@pytest.mark.parametrize("bits", [8, 16, 32, 64])
def test_integer_step_and_total_domains(bits, signed):
    dtype = getattr(lc, ("Int" if signed else "UInt") + str(bits))

    class Counter(lca.Model):
        value: dtype

    lo = -(2 ** (bits - 1)) if signed else 0
    hi = lo + 2**bits - 1
    field = ref("value")
    Counter.compile(dataset_rules=(
        lc.SequenceStep("negative", field, step=lo - hi),
        lc.SequenceStep("positive", field, step=hi - lo),
        lc.SequenceStep("zero", field, step=0),
        lc.GroupSum("sum", field, by=(field,), lower=N * lo, upper=N * hi),
    ))
    for rule in (
        lc.SequenceStep("negative", field, step=lo - hi - 1),
        lc.SequenceStep("positive", field, step=hi - lo + 1),
        lc.GroupSum("low", field, by=(field,), lower=N * lo - 1),
        lc.GroupSum("high", field, by=(field,), upper=N * hi + 1),
    ):
        with pytest.raises(lc.SchemaError):
            Counter.compile(dataset_rules=(rule,))


def test_key_count_identifier_and_declaration_limits():
    keys = tuple(ref(f"k{i}") for i in range(9))
    model = type("Keys", (lca.Model,), {"__annotations__": {f"k{i}": int for i in range(9)}})
    count = lc.GroupCount("x", by=keys[:1], lower=0, upper=N)
    model.compile(dataset_rules=(count, lc.GroupCount("_" * 64, by=keys[:8], upper=N)))
    for declarations in (
        [], [count], (count, count), (lc.GroupCount("", by=keys[:1], lower=1),),
        (lc.GroupCount("x" * 65, by=keys[:1], lower=1),),
        (lc.GroupCount("x", by=(), lower=1),), (lc.GroupCount("x", by=keys, lower=1),),
        (lc.GroupCount("x", by=[keys[0]], lower=1),),
        (lc.GroupCount("x", by=keys[:1], lower=-1),),
        (lc.GroupCount("x", by=keys[:1], upper=True),),
    ):
        with pytest.raises(lc.SchemaError):
            model.compile(dataset_rules=declarations)
    predicates = tuple(lc.RowPredicate(f"p{i}", lc.Compare(keys[0], "<=", keys[1])) for i in range(129))
    with pytest.raises(lc.SchemaError):
        model.compile(predicates=predicates, dataset_rules=(count,))


def test_field_binding_and_scope_collisions():
    class Item(lca.Model):
        n: int

    class Record(lca.Model):
        items: list[Item]
        key: int
        amount: Annotated[Decimal, lca.Decimal128(18, 2)]
        rate: float

    keys = (ref("key"),)
    predicate = lc.ItemPredicate("same", ref("items"), lc.Compare(ref("n"), "==", ref("n")))
    for rule in (
        lc.GroupCount("same", by=keys, lower=1),
        lc.GroupCount("float_key", by=(ref("rate"),), lower=0),
        lc.GroupSum("float_sum", ref("rate"), by=keys, upper=1),
        lc.GroupSum("bare_int", ref("amount"), by=keys, lower=0),
        lc.Monotonic("container", ref("items")),
        lc.Monotonic("nested", ref("items", "n")),
        lc.Monotonic("oversized", ref("k" * 100_000)),
    ):
        with pytest.raises(lc.SchemaError):
            Record.compile(predicates=(predicate,), dataset_rules=(rule,))

    class Ambiguous(lca.Model):
        a: Annotated[int, lc.Alias("x")]
        b: Annotated[int, lc.Alias("x")]

    with pytest.raises(lc.SchemaError):
        Ambiguous.compile(dataset_rules=(lc.Monotonic("order", ref("x")),))


@pytest.mark.parametrize("nested", [False, True])
@pytest.mark.parametrize("coerce", [False, True])
def test_dataset_route_rejection_precedes_python_timestamp_compatibility(nested, coerce):
    class Event(lca.Model):
        time: Annotated[datetime, lc.Timestamp("ms", timezone="Europe/London")]

    class NestedEvent(Event):
        payload: list[int]

    class Untouched:
        def __iter__(self):
            pytest.fail("iterated an unsupported dataset input")

    model = NestedEvent if nested else Event
    assert lc.records.read_one({}).validate(model.compile()).unsupported.feature == "record_timestamp_timezone"

    schema = model.compile(dataset_rules=(lc.Monotonic("clock", ref("time")),))
    for method, source in ((lc.records.read_one, {}), (lc.records.read, Untouched())):
        report = method(source).validate(schema, coerce=coerce)
        assert report.unsupported.feature == "ordered_dataset"
        assert report.unsupported.rule_id == "clock"


@pytest.mark.parametrize("nested", [False, True])
@pytest.mark.parametrize("cap", [0, 100, 1025])
def test_combined_budget_and_serial_estimate_before_export(nested, cap):
    class Record(lca.Model):
        key: int
        data: list[int] if nested else int

    class Untouched:
        @property
        def __arrow_c_stream__(self):
            pytest.fail("inspected source before preflight")

    schema = Record.compile(dataset_rules=(lc.GroupCount("count", by=(ref("key"),), lower=1),))
    options = dict(workers=64, max_errors=cap, summarize=True)
    estimate = lc.arrow.read(None, workers=options["workers"]).estimate_workspace(
        schema, options=lc.ValidationOptions(max_errors=options["max_errors"], summarize=options["summarize"])
    )
    assert estimate.requested_workers == 64 and estimate.effective_workers_upper_bound == 1
    assert "serial" in " ".join(estimate.worker_assumptions)
    assert sum(dict(estimate.categories).values()) == estimate.required_bytes
    for budget in (0, estimate.required_bytes - 1):
        with pytest.raises(lc.MemoryBudgetError) as err:
            lc.arrow.read(Untouched(), workers=options["workers"]).validate(
                schema,
                options=lc.ValidationOptions(
                    max_workspace_bytes=budget, max_errors=options["max_errors"], summarize=options["summarize"]
                ),
            )
        assert (err.value.required_bytes, err.value.budget_bytes) == (estimate.required_bytes, budget)
    with pytest.raises(lc.InvalidOptionError):
        lc.arrow.read(Untouched()).validate(
            schema, options=lc.ValidationOptions(max_errors=sys.maxsize, max_workspace_bytes=0)
        )
    for reader in (lc.records.read([]), lc.json.read(b"[]"), lc.arrow.read(None, text_sources={"key": lc.Utf8})):
        for operation in ("validate", "normalize"):
            reason = reader.estimate_workspace(schema, operation=operation, coerce=True)
            assert reason.feature == "ordered_dataset"
        if not isinstance(reader, lc.arrow.Reader):
            assert reader.estimate_workspace(schema).feature == "ordered_dataset"
    for method, source in ((lc.records.read_one, {}), (lc.records.read, []), (lc.json.read, b"malformed")):
        assert method(source).validate(schema, coerce=True).unsupported.feature == "ordered_dataset"
