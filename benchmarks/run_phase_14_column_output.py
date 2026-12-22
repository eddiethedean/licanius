#!/usr/bin/env python3
"""Measure normalization from installed records or columns wheels."""

import argparse
from importlib.metadata import version
import json
from pathlib import Path
import platform
import sys
from time import perf_counter_ns

import licanius as lc


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("route", choices=("records", "columns"))
    parser.add_argument("--width", type=int, default=500)
    parser.add_argument("--rows", type=int, default=200)
    parser.add_argument("--cap", type=int, default=100)
    parser.add_argument("--repeat", type=int, default=5)
    parser.add_argument("--coerce", action="store_true")
    parser.add_argument("--wait", action="store_true", help="Wait for an external sampler after input preparation")
    args = parser.parse_args()
    if args.width < 1 or args.rows < 1 or args.cap < 0 or args.repeat < 1:
        parser.error("width, rows and repeat must be positive, and cap must be nonnegative")
    assert Path(lc.__file__).resolve().is_relative_to(Path(sys.prefix))
    fields = {f"f{i}": int for i in range(args.width)}
    model = type("Wide", (lc.ValidationModel,), {"__annotations__": fields})
    schema = model.compile()
    cell = "1" if args.coerce else 1
    if args.route == "records":
        data = [dict.fromkeys(fields, cell) for _ in range(args.rows)]
        expected_row = dict.fromkeys(fields, 1)
        reader = lc.records.read(data)
        container_bytes = sys.getsizeof(data) + sum(map(sys.getsizeof, data))
    else:
        data = {field: [cell] * args.rows for field in reversed(fields)}
        expected_column = [1] * args.rows
        reader = lc.columns.read(data)
        container_bytes = sys.getsizeof(data) + sum(map(sys.getsizeof, data.values()))
    options = lc.ValidationOptions(max_errors=args.cap)
    if args.wait:
        print("ready", flush=True)
        sys.stdin.readline()
    estimate = reader.estimate_workspace(schema, operation="normalize", options=options, coerce=args.coerce)
    samples = []
    managed = 0
    for trial in range(2 + args.repeat):
        start = perf_counter_ns()
        report, output = reader.normalize(schema, options=options, coerce=args.coerce)
        elapsed = perf_counter_ns() - start
        assert report.valid and report.rows_examined == args.rows and report.error_count == 0
        assert output is not None and output is not data
        if args.route == "columns":
            assert list(output) == list(fields)
            assert all(output[field] == expected_column and output[field] is not data[field] for field in fields)
        else:
            assert all(
                result == expected_row and result is not original for result, original in zip(output, data, strict=True)
            )
        managed = report.workspace.managed_bytes
        assert managed == estimate.required_bytes
        if trial >= 2:
            samples.append(elapsed)
        del output
    if args.route == "records":
        header = 64 + args.rows * (8 + 64 + sum(48 + len(name) for name in fields))
        assert all(value == cell for row in data for value in row.values())
    else:
        header = 64 + sum(48 + len(name) + 64 + 8 * args.rows for name in fields)
        assert all(value == cell for column in data.values() for value in column)
    print(json.dumps({
        "version": version("licanius"), "python": platform.python_version(), "platform": platform.platform(),
        "route": args.route, "operation": "normalize", "width": args.width,
        "rows": args.rows, "cap": args.cap, "coerce": args.coerce,
        "input_container_bytes": container_bytes, "accounted_output_bytes": header + 32 * args.rows * args.width,
        "managed_bytes": managed, "managed_categories": report.workspace.categories, "samples_ns": samples,
    }))


if __name__ == "__main__":
    main()
