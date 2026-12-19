"""Supplement the phase 0.10 primary benchmark with route and layout controls."""

try:
    from benchmarks._legacy_routes import legacy
except ImportError:  # Run as a script from the benchmarks directory.
    from _legacy_routes import legacy
try:
    from benchmarks.benchmark_wheels import prepared_predicate_bytes
except ImportError:  # Run as a script from the benchmarks directory.
    from benchmark_wheels import prepared_predicate_bytes
import argparse
import json
from statistics import median
from sys import getsizeof
from time import perf_counter_ns
from typing import Annotated

import licanius as lc
import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
from phase_10_arrow_predicates import (
    Approval,
    compile_predicates,
    fixture,
    measure_memory,
)


class Quantities(lc.ValidationModel):
    ordered: int
    shipped: int


RULE = lc.RowPredicate(
    "within_order", lc.Compare(lc.FieldRef("shipped"), "<=", lc.FieldRef("ordered"))
)


def nested_control(layout):
    rows = 100_000
    nullable = layout == "nullable-stream"
    lengths = {
        "nullable-stream": np.full(rows, 4, dtype=np.int32),
        "one": np.ones(rows, dtype=np.int32),
        "eight": np.full(rows, 8, dtype=np.int32),
        "variable": np.arange(rows, dtype=np.int32) % 9,
    }[layout]
    offsets = np.concatenate(
        (np.zeros(1, dtype=np.int32), lengths.cumsum(dtype=np.int32))
    )
    items = int(offsets[-1])
    bad = [i for i in range(63, rows, 64) if lengths[i]]
    bad_items = offsets[np.array(bad) + 1] - 1
    ordered = np.full(items, 4, dtype=np.int64)
    shipped = ordered.copy()
    shipped[bad_items] = 5
    mask = np.arange(items) % 7 == 0 if nullable else None
    products = pa.StructArray.from_arrays(
        [
            pa.array(ordered),
            pa.array(shipped, mask=mask),
            pa.array(np.full(items, 10, dtype=np.int64)),
        ],
        names=["qty.ordered", "shipped", "price"],
    )
    expected = [
        (
            row,
            ("products", int(lengths[row]) - 1),
            "predicate_failed",
            "shipped_within_order",
        )
        for row, item in zip(bad, bad_items, strict=True)
        if not nullable or not mask[item]
    ]
    approval = pa.StructArray.from_arrays(
        [pa.array(np.full(rows, 4, dtype=np.int64)) for _ in range(2)],
        names=["requested", "limit"],
    )
    batch = pa.record_batch(
        [approval, pa.ListArray.from_arrays(offsets, products)],
        names=["approval", "products"],
    )
    if nullable:
        # Only the shipped leaf accepts null, and its rule uses the default
        # null policy. Keep the other field and list checks from the primary case.
        class NullableProduct(lc.ValidationModel):
            ordered: Annotated[int, lc.Alias("qty.ordered")]
            shipped: int | None
            price: Annotated[int, lc.Ge(0)]

        class NullableOrder(lc.ValidationModel):
            approval: Approval
            products: list[NullableProduct]

        schema = NullableOrder.compile(
            predicates=(
                lc.RowPredicate(
                    "approval_limit",
                    lc.Compare(
                        lc.FieldRef("approval", "requested"),
                        "<=",
                        lc.FieldRef("approval", "limit"),
                    ),
                ),
                lc.ItemPredicate(
                    "shipped_within_order",
                    lc.FieldRef("products"),
                    lc.Compare(
                        lc.FieldRef("shipped"), "<=", lc.FieldRef("qty.ordered")
                    ),
                ),
            )
        )
        source = pa.Table.from_batches(
            [batch.slice(0, 337), batch.slice(337, 91_750), batch.slice(92_087)]
        )
    else:
        schema = compile_predicates()
        source = batch

    def call():
        return legacy(schema).validate_many(source, max_errors=100, workers=4)

    def verify(report):
        assert report.rows_examined == rows and report.error_count == len(expected)
        assert [(e.row, e.path, e.code, e.rule_id) for e in report.errors] == expected[
            :100
        ]

    return (
        call,
        verify,
        {"rows": rows, "items": items, "source_bytes": batch.get_total_buffer_size()},
    )


def host_control(route, shape):
    schema = Quantities.compile(predicates=(RULE,))
    rows = 32
    normalize = shape != "strict"
    late = shape == "late-invalid"
    expected = [(31, (), "predicate_failed", "within_order")] if late else []
    records = [
        {"ordered": 4, "shipped": str(5 if late and i == 31 else 4) if normalize else 4}
        for i in range(rows)
    ]
    planned = [{"ordered": 4, "shipped": 4}] * rows
    if route == "json":
        data = json.dumps(records).encode()
        call = (
            (lambda: legacy(schema).coerce_json(data))
            if normalize
            else (lambda: legacy(schema).validate_json(data))
        )
        bytes_in = len(data)
    elif route == "rows":
        call = (
            (lambda: legacy(schema).coerce_rows(records))
            if normalize
            else (lambda: legacy(schema).validate_rows(records))
        )
        bytes_in = None
    else:
        batch = pa.RecordBatch.from_pylist(records)
        mapping = {"shipped": lc.Utf8}
        call = lambda: legacy(schema).coerce_arrow_text(
            batch, text_sources=mapping, max_batches=1, max_output_bytes=4096
        )
        bytes_in = batch.get_total_buffer_size()

    def verify(result):
        report, output = result if normalize else (result, None)
        assert report.rows_examined == rows and report.error_count == len(expected)
        assert [(e.row, e.path, e.code, e.rule_id) for e in report.errors] == expected
        if normalize and not late:
            assert (output.to_pylist() if route == "arrow-text" else output) == planned
        else:
            assert output is None

    return call, verify, {"rows": rows, "source_bytes": bytes_in}


def pyarrow_primary():
    rows = 1_000_000
    batch, failing = fixture(rows, "sparse")
    expected = [
        (i, ("products", 3), "predicate_failed", "shipped_within_order")
        for i in failing[:100]
    ]
    physical = pa.schema(
        [
            ("approval", pa.struct([("requested", pa.int64()), ("limit", pa.int64())])),
            (
                "products",
                pa.list_(
                    pa.struct(
                        [
                            ("qty.ordered", pa.int64()),
                            ("shipped", pa.int64()),
                            ("price", pa.int64()),
                        ]
                    )
                ),
            ),
        ]
    )

    def call():
        received = pa.RecordBatch._import_from_c_capsule(*batch.__arrow_c_array__())
        received.validate(full=True)
        assert received.schema == physical and received.num_rows == rows
        approvals, products = received.columns
        items = pc.list_flatten(products)
        # The primary fixture contains no nullable fields and exactly four
        # products per order. Check those assumptions before mapping item indices.
        assert not any(
            array.null_count
            for array in (
                approvals,
                products,
                items,
                *approvals.flatten(),
                *items.flatten(),
            )
        )
        assert pc.all(pc.equal(pc.list_value_length(products), 4)).as_py()
        row_failures = pc.indices_nonzero(
            pc.greater(approvals.field("requested"), approvals.field("limit"))
        )
        price_failures = pc.indices_nonzero(pc.less(items.field("price"), 0))
        item_failures = pc.indices_nonzero(
            pc.greater(items.field("shipped"), items.field("qty.ordered"))
        )
        details = (
            [
                (i, 0, -1, (), "predicate_failed", "approval_limit")
                for i in row_failures[:100].to_pylist()
            ]
            + [
                (
                    i // 4,
                    1,
                    i % 4,
                    ("products", i % 4),
                    "predicate_failed",
                    "shipped_within_order",
                )
                for i in item_failures[:100].to_pylist()
            ]
            + [
                (i // 4, 2, i % 4, ("products", i % 4, "price"), "lower_bound", None)
                for i in price_failures[:100].to_pylist()
            ]
        )
        details.sort(key=lambda detail: (detail[0], detail[2], detail[1]))
        return (
            rows,
            len(row_failures) + len(price_failures) + len(item_failures),
            [(i, path, code, rule) for i, _, _, path, code, rule in details[:100]],
        )

    def verify(result):
        assert result == (rows, len(failing), expected)

    return (
        call,
        verify,
        {
            "rows": rows,
            "items": 4 * rows,
            "source_bytes": batch.get_total_buffer_size(),
        },
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    shapes = {
        "nested": ("nullable-stream", "one", "eight", "variable"),
        "rows": ("strict", "valid", "late-invalid"),
        "json": ("strict", "valid", "late-invalid"),
        "arrow-text": ("valid", "late-invalid"),
        "compile": ("primary",),
        "pyarrow": ("primary",),
    }
    parser.add_argument("route", choices=shapes)
    parser.add_argument("shape")
    args = parser.parse_args()
    if args.shape not in shapes[args.route]:
        parser.error(f"{args.route} requires one of: {', '.join(shapes[args.route])}")
    if args.route == "nested":
        call, verify, metrics = nested_control(args.shape)
    elif args.route == "compile":
        call = compile_predicates

        def verify(schema):
            assert prepared_predicate_bytes(schema) > 0

        metrics = {}
    elif args.route == "pyarrow":
        call, verify, metrics = pyarrow_primary()
    else:
        call, verify, metrics = host_control(args.route, args.shape)
    samples = []
    if args.route == "compile":
        start = perf_counter_ns()
        result = call()
        metrics["first_compile_ns"] = perf_counter_ns() - start
        verify(result)
    for _ in range(2):
        verify(call())
    calls_per_sample = (
        100 if args.route in ("rows", "json", "arrow-text", "compile") else 1
    )
    for _ in range(5):
        start = perf_counter_ns()
        for _ in range(calls_per_sample):
            result = call()
        samples.append(perf_counter_ns() - start)
        verify(result)
    metrics["calls_per_sample"] = calls_per_sample
    for unit in ("rows", "items"):
        if unit in metrics:
            metrics[f"median_{unit}_per_second"] = (
                metrics[unit] * calls_per_sample * 1e9 / median(samples)
            )
    if args.route != "compile" and args.route != "pyarrow":
        if isinstance(result, tuple):
            report, output = result
            metrics["retained_arrow_output_bytes"] = (
                output.get_total_buffer_size()
                if args.route == "arrow-text" and output is not None
                else None
            )
            if args.route in ("rows", "json") and output is not None:
                metrics["retained_python_container_bytes"] = getsizeof(output) + sum(
                    getsizeof(row) for row in output
                )
            if args.route == "arrow-text" and output is not None:
                # The unmapped ordered column in this fixture retains the same value buffer.
                metrics["pinned_arrow_input_bytes"] = output.column(
                    "ordered"
                ).get_total_buffer_size()
        else:
            report = result
        metrics.update(
            managed_bytes=report.managed_bytes,
            reservations=dict(report.capacities),
            effective_workers=report.effective_workers,
        )
    print(
        json.dumps(
            dict(
                metrics,
                route=args.route,
                shape=args.shape,
                samples_ns=samples,
                rss=measure_memory(call),
            )
        )
    )


if __name__ == "__main__":
    main()
