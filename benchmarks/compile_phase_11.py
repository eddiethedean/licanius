"""Measure cold schema compilation, cache hits and rule binding separately."""

import argparse
import gc
import json
import time
import tracemalloc

import licanius as lc


class Direct(lc.ValidationModel):
    group: lc.UInt64
    sequence: lc.UInt64
    cents: int


class EventKey(lc.ValidationModel):
    group: lc.UInt64
    sequence: lc.UInt64 | None


class Inherited(EventKey):
    cents: int
    sequence: lc.UInt64


def benchmark(model, rules=None):
    assert model.compile().fields == ("group", "sequence", "cents")
    cold = []
    warm = []
    with_rules = []
    for _ in range(101):
        model.clear_schema_cache()
        start = time.perf_counter_ns()
        model.compile()
        cold.append(time.perf_counter_ns() - start)

        start = time.perf_counter_ns()
        for _ in range(100):
            model.compile()
        warm.append((time.perf_counter_ns() - start) / 100)

        if rules is not None:
            start = time.perf_counter_ns()
            model.compile(dataset_rules=rules)
            with_rules.append(time.perf_counter_ns() - start)

    gc.collect()
    model.clear_schema_cache()
    tracemalloc.start()
    snapshot = model.compile()
    retained, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert snapshot.fields == ("group", "sequence", "cents")
    return {
        "cold_default_ns": cold,
        "warm_cache_hit_ns": warm,
        "rules_ns": with_rules,
        "traced_python_retained_bytes": retained,
        "traced_python_peak_bytes": peak,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", action="store_true", help="Measure the direct schema on 0.10.0")
    args = parser.parse_args()
    if args.baseline:
        print(json.dumps({"direct": benchmark(Direct)}))
        return

    key = (lc.FieldRef("group"),)
    rules = (
        lc.SequenceStep("step", lc.FieldRef("sequence")),
        lc.GroupCount("count", by=key, lower=1000, upper=1000),
        lc.GroupSum("sum", lc.FieldRef("cents"), by=key, lower=1000, upper=1000),
    )
    diamond = Direct
    for level in range(12):
        left = type(f"Left{level}", (diamond,), {})
        right = type(f"Right{level}", (diamond,), {})
        diamond = type(f"Join{level}", (left, right), {})
    print(json.dumps({
        "direct": benchmark(Direct, rules),
        "inherited": benchmark(Inherited, rules),
        "diamond": benchmark(diamond, rules),
    }))


if __name__ == "__main__":
    main()
