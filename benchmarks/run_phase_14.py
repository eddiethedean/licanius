#!/usr/bin/env python3
"""Measure an installed reader on the Phase 0.13 order fixture."""

from __future__ import annotations

import argparse
from array import array
from importlib.metadata import version
import json
from pathlib import Path
import platform
import sys
from time import perf_counter_ns
from typing import Annotated

started = perf_counter_ns()
import licanius as lc

IMPORT_NS = perf_counter_ns() - started
CAP = 100


class Product(lc.ValidationModel):
    quantity: Annotated[lc.Int64, lc.Ge(1)]


class Order(lc.ValidationModel):
    products: list[Product]


def inputs(route: str, case: str, count: int, bad: range):
    flat = case == "flat"
    valid_items = [{"quantity": 1} for _ in range(4)]
    invalid_items = [{"quantity": 0}, *valid_items[1:]]
    name, good, invalid = ("quantity", 1, 0) if flat else ("products", valid_items, invalid_items)
    if route == "records":
        data = [{name: good} for _ in range(count)]
        for index in bad:
            data[index][name] = invalid
        size = sys.getsizeof(data) + count * sys.getsizeof({name: good})
        if not flat:
            size += sum(sys.getsizeof(item) for item in (*valid_items, invalid_items[0], good, invalid))
        return data, size
    if route in ("columns", "transpose"):
        column = [good] * count
        for index in bad:
            column[index] = invalid
        data = {name: column}
        size = sys.getsizeof(data) + sys.getsizeof(column)
        if not flat:
            size += sum(sys.getsizeof(item) for item in (*valid_items, invalid_items[0], good, invalid))
        return data, size

    import pyarrow as pa

    width = 1 if flat else 4
    values = array("q", (1,)) * (width * count)
    for index in bad:
        values[index * width] = 0
    numbers = pa.array(values, type=pa.int64())
    if flat:
        column = numbers
    else:
        structs = pa.StructArray.from_arrays([numbers], names=["quantity"])
        offsets = pa.array(array("i", range(0, 4 * count + 1, 4)), type=pa.int32())
        column = pa.ListArray.from_arrays(offsets, structs)
    data = pa.record_batch([column], names=[name])
    return data, data.nbytes


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("route", choices=("records", "columns", "transpose", "arrow"))
    parser.add_argument("case", choices=("sparse", "valid", "dense", "flat"))
    parser.add_argument("--rows", type=int, default=1_000_000)
    parser.add_argument("--repeat", type=int, default=5)
    parser.add_argument("--wait", action="store_true", help="Wait for a memory sampler after preparing the input")
    args = parser.parse_args()
    if args.rows < 0 or args.repeat < 1:
        parser.error("rows must be nonnegative and repeat must be positive")
    assert Path(lc.__file__).resolve().is_relative_to(Path(sys.prefix))
    bad = range(args.rows) if args.case == "dense" else range(0) if args.case == "valid" else range(4095, args.rows, 4096)
    data, source_bytes = inputs(args.route, args.case, args.rows, bad)
    path = ("quantity",) if args.case == "flat" else ("products", 0, "quantity")
    expected = [(row, path, "lower_bound") for row in bad[:CAP]]

    def validate(schema):
        if args.route != "transpose":
            return getattr(lc, args.route).read(data).validate(schema)
        name, column = next(iter(data.items()))
        return lc.records.read([{name: cell} for cell in column]).validate(schema)

    def check(report):
        assert report.rows_examined == args.rows and report.error_count == len(bad)
        assert [(e.row, e.path, e.code) for e in report.errors] == expected

    if args.wait:
        print("ready", flush=True)
        sys.stdin.readline()
    start = perf_counter_ns()
    schema = (Product if args.case == "flat" else Order).compile()
    compile_ns = perf_counter_ns() - start
    contract = {}
    if hasattr(lc, "export_contract"):
        start = perf_counter_ns()
        artifact = lc.export_contract(schema)
        export_ns = perf_counter_ns() - start
        start = perf_counter_ns()
        schema = lc.load_contract(artifact)
        load_ns = perf_counter_ns() - start
        cold = validate(schema)
        contract = {"artifact_bytes": len(artifact), "export_ns": export_ns, "load_ns": load_ns,
                    "load_first_report_ns": perf_counter_ns() - start}
        check(cold)
    for _ in range(2):
        check(validate(schema))
    observations = []
    for _ in range(args.repeat):
        start = perf_counter_ns()
        report = validate(schema)
        observations.append(perf_counter_ns() - start)
        check(report)
    print(json.dumps({
        "version": version("licanius"), "python": platform.python_version(), "platform": platform.platform(),
        "route": args.route, "case": args.case, "rows": args.rows, "cap": CAP, "findings": len(bad),
        "first_finding": next(iter(bad), None), "import_ns": IMPORT_NS, "compile_ns": compile_ns,
        "source_bytes": source_bytes, "managed_bytes": report.workspace.managed_bytes,
        "managed_categories": report.workspace.categories, "samples_ns": observations, **contract,
    }))


if __name__ == "__main__":
    main()
