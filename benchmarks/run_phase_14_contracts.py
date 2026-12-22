"""Measure cold scalar compilation, contract load and late normalization failure."""

import argparse
import json
import platform
from pathlib import Path
import sys
from time import perf_counter_ns
import tracemalloc
from typing import Annotated

import licanius as lc


def check(report, rows, expected):
    assert report.rows_examined == rows and report.error_count == len(expected)
    assert [(issue.row, issue.path, issue.code) for issue in report.errors] == expected


def compiler(width):
    names = tuple(f"f{index}" for index in range(width))
    annotations = {name: Annotated[int, lc.Gt(0)] for name in names}
    descriptors = tuple(lc.RuntimeField(name, lc.Int64().where(lc.Gt(0))) for name in names)
    artifact = lc.export_contract(type("Scalars", (lc.ValidationModel,), {"__annotations__": annotations}).compile())
    row = dict.fromkeys(names, 1)
    row[names[-1]] = 0

    def scenario():
        model = type("Scalars", (lc.ValidationModel,), {"__annotations__": annotations})
        start = perf_counter_ns()
        declared = model.compile()
        class_ns = perf_counter_ns() - start
        start = perf_counter_ns()
        runtime = lc.compile_schema(descriptors)
        runtime_ns = perf_counter_ns() - start
        start = perf_counter_ns()
        exported = lc.export_contract(declared)
        export_ns = perf_counter_ns() - start
        start = perf_counter_ns()
        loaded = lc.load_contract(artifact)
        load_ns = perf_counter_ns() - start
        reader = lc.records.read([row])
        start = perf_counter_ns()
        support = reader.check_support(loaded)
        prepare_ns = perf_counter_ns() - start
        start = perf_counter_ns()
        report = reader.validate(loaded)
        scan_ns = perf_counter_ns() - start
        assert support.supported and exported == artifact
        assert loaded.model_name == "Scalars" and runtime.model_name == "RuntimeSchema"
        expected = [(0, (names[-1],), "lower_bound")]
        check(report, 1, expected)
        for plan in (declared, runtime):
            assert plan.fields == loaded.fields == names
            match = reader.validate(plan)
            check(match, 1, expected)
            assert match.workspace.managed_bytes == report.workspace.managed_bytes
        return {
            "class_compile_ns": class_ns, "runtime_compile_ns": runtime_ns, "export_ns": export_ns,
            "load_ns": load_ns, "check_support_ns": prepare_ns, "prepared_first_validate_ns": scan_ns,
            "managed_validation_bytes": report.workspace.managed_bytes,
        }

    return scenario, {"fields": width, "artifact_bytes": len(artifact)}, artifact


def normalization():
    class Line(lc.ValidationModel):
        quantity: Annotated[int, lc.Gt(0)]

    rows = 1_000_001
    source = {"quantity": [1] * (rows - 1) + [0]}
    schema = lc.load_contract(lc.export_contract(Line.compile()))
    try:
        lc.columns.read(source).normalize(schema)
    except lc.LimitExceededError as error:
        assert error.limit_name == "max_rows"
    else:
        raise AssertionError("default row limit must reject this fixture")

    # Budget for a complete single-field result if every cell were valid.
    output_budget = 64 + 48 + len("quantity") + 64 + 40 * rows
    reader = lc.columns.read(source, max_rows=rows)

    def scenario():
        start = perf_counter_ns()
        report, output = reader.normalize(schema, max_output_bytes=output_budget)
        elapsed = perf_counter_ns() - start
        check(report, rows, [(rows - 1, ("quantity",), "lower_bound")])
        assert output is None and source["quantity"][-1] == 0 and len(source["quantity"]) == rows
        return {"normalize_ns": elapsed, "managed_validation_bytes": report.workspace.managed_bytes}

    return scenario, {
        "rows": rows, "source_container_bytes": sys.getsizeof(source) + sys.getsizeof(source["quantity"]),
        "output_budget_bytes": output_budget, "retained_output_bytes": 0,
        "default_row_limit_rejected": True, "finding_row": rows - 1,
    }, None


def collect(args):
    from run_phase_14_c6 import metadata, run, sha256

    if args.wheel_dir is None or args.revision is None or args.out is None:
        raise SystemExit("all requires --wheel-dir, --revision and --out")
    python = Path(sys.executable)
    build = metadata(python, args.wheel_dir, args.revision, "0.14.0")
    for name, digest in build["wheels"].items():
        provenance = json.loads((args.wheel_dir / f"{name}.provenance.json").read_text())
        assert provenance == {"commit": args.revision, "sha256": digest}
    script = "benchmarks/run_phase_14_contracts.py"
    cases = [("compiler", "--width", str(width)) for width in (1, 128, 2047)] + [("late-failure",)]
    observations = [
        {"round": index, **run(python, script, case)}
        for case in cases for index in range(3)
    ]
    args.out.write_text(json.dumps({
        "platform": platform.platform(), "python": platform.python_version(), "build": build,
        "benchmark_sha256": sha256(Path(script)), "runs": observations,
    }, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=("all", "compiler", "late-failure"))
    parser.add_argument("--width", type=int, default=1)
    parser.add_argument("--wait", action="store_true")
    parser.add_argument("--wheel-dir", type=Path)
    parser.add_argument("--revision")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.case == "all":
        collect(args)
        return
    assert Path(lc.__file__).resolve().is_relative_to(Path(sys.prefix))
    run, fixture, artifact = compiler(args.width) if args.case == "compiler" else normalization()
    if args.wait:
        print("ready", flush=True)
        sys.stdin.readline()
    for _ in range(2):
        run()
    samples = [run() for _ in range(5)]
    if artifact is not None:
        # This separate sample measures Python allocations kept by the loaded plan.
        # Native provider allocations and the already held artifact are outside it.
        tracemalloc.start()
        retained = lc.load_contract(artifact)
        fixture["retained_python_traced_bytes"], fixture["peak_python_traced_bytes"] = tracemalloc.get_traced_memory()
        assert len(retained.fields) == args.width
        tracemalloc.stop()
    timer = "load_ns" if args.case == "compiler" else "normalize_ns"
    print(json.dumps({
        "case": args.case, **fixture, "observations": samples,
        "samples_ns": [sample[timer] for sample in samples],
    }))


if __name__ == "__main__":
    main()
