#!/usr/bin/env python3
"""Compare an installed candidate with a published baseline on matched workloads.

The baseline may be a 0.11 or 0.12 wheel with schema-first methods. A 0.13 or later
installation runs through the compatibility wrapper. Timings include dispatch and
fresh reader construction. Conversion to the historical report shape happens afterwards.
"""


import sys
from pathlib import Path

try:
    from benchmarks._legacy_routes import legacy, pair_for, report_for
except ImportError:  # Run as a script; isolated workers omit the script directory.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from _legacy_routes import legacy, pair_for, report_for
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import statistics
import subprocess
import sys
from threading import Event, Thread
from time import perf_counter_ns
from typing import Annotated
from zipfile import ZipFile

FORMATS = ("records", "json", "arrow")
CAP = 100
PREWARM_CALLS = 25
WIDE_ARROW_COLUMNS = 8000
CONTROLS = ("empty", "single", "valid", "dense", "nested", "ordered", "conversion", "normalize", "late")


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def prepare(lc, pa, route, case, count, columns):
    if case == "wide_arrow_text":
        names = [f"qty{i}" for i in range(columns)]
        model = type("WideOrder", (lc.ValidationModel,), {"__annotations__": dict.fromkeys(names, lc.Int64)})
        source = pa.record_batch([pa.array([], type=pa.string())] * columns, names=names)
        options = {"text_sources": dict.fromkeys(names, lc.Utf8)}
        return (
            model, {}, lambda: source, source.nbytes, "validate_arrow_text", options,
            "arrow_text", options, [], False, 0,
        )

    class Order(lc.ValidationModel):
        qty: Annotated[lc.Int64, lc.Ge(1)]

    fixtures = {"empty": 0, "single": 1}
    count = fixtures.get(case, count)
    output = case in ("normalize", "late", "normalize_mixed", "normalize_unchanged")
    converted = output or case == "conversion"
    values = [
        0 if case == "dense" or (case == "sparse" and i % 4096 == 4095)
        or (case == "late" and i == count - 1) or (case == "ordered" and i % 127 == 126)
        else 3
        for i in range(count)
    ]
    expected = [(i, "lower_bound") for i, value in enumerate(values) if value == 0]
    if case == "ordered":
        expected += [
            (i, "not_monotonic") for i in range(1, len(values)) if values[i] < values[i - 1]
        ]
        expected.sort(key=lambda item: (item[0], item[1] != "lower_bound"))
    estimate = {
        "records": "rows", "json": "json", "arrow": "arrow",
    }[route]
    options: dict = {}
    estimate_options: dict = {}
    declarations: dict = {}
    model = Order
    if case == "alias":
        alias = lc.Alias if hasattr(lc, "Alias") else lc.Column

        class Aliased(lc.ValidationModel):
            quantity: Annotated[lc.Int64, alias("qty"), lc.Ge(1)]

        model = Aliased
    if case == "nested":
        class Detail(lc.ValidationModel):
            left: int
            right: int

        class Entry(lc.ValidationModel):
            inner: Detail

        declarations["predicates"] = (
            lc.RowPredicate(
                "same", lc.Compare(lc.FieldRef("inner", "left"), "==", lc.FieldRef("inner", "right"))
            ),
        )
        model = Entry
        source_values = [0 if index % 17 == 16 else 1 for index in range(count)]
        expected = [(index, "predicate_failed") for index, value in enumerate(source_values) if value == 0]
        if route == "arrow":
            array = pa.StructArray.from_arrays(
                [pa.array(source_values, type=pa.int64()), pa.array([1] * count, type=pa.int64())],
                fields=[pa.field("left", pa.int64(), nullable=False), pa.field("right", pa.int64(), nullable=False)],
            )
            source = pa.RecordBatch.from_arrays([array], schema=pa.schema([pa.field("inner", array.type, nullable=False)]))
        else:
            rows = [{"inner": {"left": value, "right": 1}} for value in source_values]
            source = json.dumps(rows, separators=(",", ":")).encode() if route == "json" else rows
            del rows
    elif route == "arrow":
        data = list(map(str, values)) if converted else values
        ty = pa.string() if converted else pa.int64()
        source = pa.RecordBatch.from_arrays(
            [pa.array(data, type=ty)], schema=pa.schema([pa.field("qty", ty, nullable=False)]),
        )
        if case == "ordered":
            declarations["dataset_rules"] = (lc.Monotonic("ascending", lc.FieldRef("qty")),)
        if converted:
            options["text_sources"] = estimate_options["text_sources"] = {"qty": lc.Utf8}
            estimate = "arrow_text_output" if output else "arrow_text"
            if output:
                options.update(max_output_bytes=count * 8 + (count + 7) // 8, max_batches=1)
    elif route == "records":
        if case == "normalize_mixed":
            source = [{"qty": str(value)} for value in values]
            source[-1]["qty"] = values[-1]
        elif case == "normalize_unchanged":
            source = [{"qty": value} for value in values]
        else:
            source = [{"qty": str(value) if converted else value} for value in values]
        if converted:
            estimate = "rows_output" if output else "rows_coerce"
            if not output:
                options["coerce"] = True
    else:
        tokens = (b'{"qty":"3"}', b'{"qty":"0"}') if converted else (b'{"qty":3}', b'{"qty":0}')
        source = b"[" + b",".join(tokens[value == 0] for value in values) + b"]"
        if converted:
            estimate = "json_output" if output else "json_coerce"
            if not output:
                options["coerce"] = True

    if route == "arrow":
        producer_bytes = source.nbytes
        if case == "ordered":
            chunks = [source.slice(start, 8192) for start in range(0, count, 8192)]
            source_for_call = lambda: pa.RecordBatchReader.from_batches(source.schema, chunks)
        else:
            source_for_call = lambda: source
    elif route == "records":
        producer_bytes = sys.getsizeof(source) + sum(
            sys.getsizeof(row) + (
                sys.getsizeof(row["inner"]) if case == "nested"
                else sys.getsizeof(row["qty"]) if converted else 0
            )
            for row in source
        )
        source_for_call = lambda: source
    else:
        producer_bytes = sys.getsizeof(source)
        source_for_call = lambda: source

    if route == "records":
        method = "coerce_rows" if output else "validate_rows"
    elif route == "json":
        method = "coerce_json" if output else "validate_json"
    else:
        method = "coerce_arrow_text" if output else "validate_arrow_text" if converted else "validate_many"
    return (
        model, declarations, source_for_call, producer_bytes, method, options,
        estimate, estimate_options, expected, output, count,
    )


def worker(args):
    sys.path.insert(0, str(args.site.resolve()))
    started = perf_counter_ns()
    import licanius as lc
    imported = perf_counter_ns() - started
    require(Path(lc.__file__).resolve().is_relative_to(args.site.resolve()), "unexpected Licanius origin")
    pa = None
    if args.route == "arrow":
        import pyarrow as pa
    (
        model, declarations, source_for_call, producer_bytes, method, options, estimate_mode,
        estimate_options, expected, output, count,
    ) = prepare(lc, pa, args.route, args.case, args.rows, args.columns)

    print(json.dumps({"producer_bytes": producer_bytes}), flush=True)
    sys.stdin.readline()
    started = perf_counter_ns()
    schema = model.compile(**declarations)
    compile_ns = perf_counter_ns() - started
    if hasattr(schema, method):
        # Schema-first releases before 0.13.
        api = schema
        call = getattr(schema, method)
        convert = lambda result: result
    else:
        # The legacy wrapper dispatches the public reader call. Convert the
        # returned report only after stopping the timer.
        api = legacy(schema)
        call = getattr(legacy(schema, raw=True), method)
        convert = (lambda result: pair_for(schema, result)) if output else (lambda result: report_for(schema, result))
    expected_prefix = expected[:CAP]

    output_bytes = None

    def verify(result):
        nonlocal output_bytes
        result = convert(result)
        report, data = result if output else (result, None)
        require(report.rows_examined == count and report.error_count == len(expected), "scan counts differ")
        require(report.valid == (not expected) and report.truncated == (len(expected) > CAP), "scan status differs")
        require([(issue.row, issue.code) for issue in report.errors] == expected_prefix, "retained prefix differs")
        if output:
            require((data is None) == bool(expected), "normalization did not commit atomically")
            if data is not None and output_bytes is None:
                if args.route == "arrow":
                    require(data.column("qty").to_pylist() == [3] * count, "normalized Arrow values differ")
                    output_bytes = data.nbytes
                else:
                    require(data == [{"qty": 3}] * count, "normalized Python values differ")
                    output_bytes = sys.getsizeof(data) + sum(sys.getsizeof(row) for row in data)
        return report

    def timed():
        source = source_for_call()
        started = perf_counter_ns()
        result = call(source, max_errors=CAP, **options)
        elapsed = perf_counter_ns() - started
        report = verify(result)
        return elapsed, report

    first, report = timed()
    prewarm = [timed()[0] for _ in range(PREWARM_CALLS)] if args.warmups else []
    warm = [timed()[0] for _ in range(args.warmups)]
    plan = api.estimate_workspace(mode=estimate_mode, max_errors=CAP, **estimate_options)
    reserved = {plan.required_bytes}
    if api is not schema and output and expected:
        # A 0.13 normalization that finds an issue stops after its validation pass.
        check_mode = {"rows_output": "rows_coerce", "json_output": "json_coerce", "arrow_text_output": "arrow_text"}
        reserved.add(api.estimate_workspace(mode=check_mode[estimate_mode], max_errors=CAP, **estimate_options).required_bytes)
    require(report.managed_bytes in reserved, "workspace estimate differs from execution")
    verify(call(source_for_call(), max_errors=CAP, memory_budget=plan.required_bytes, **options))
    try:
        call(source_for_call(), max_errors=CAP, memory_budget=plan.required_bytes - 1, **options)
    except lc.MemoryBudgetError as error:
        require(error.required_bytes == plan.required_bytes, "budget rejection bytes differ")
    else:
        raise RuntimeError("one-byte-short budget was admitted")
    try:
        api.estimate_workspace(mode=estimate_mode, max_errors=sys.maxsize, **estimate_options)
    except lc.InvalidOptionError:
        pass
    else:
        raise RuntimeError("oversized detail capacity was admitted")

    split_plans = getattr(schema, "_plans", None)
    if split_plans is None and hasattr(schema, "_wire"):
        # 0.13 keeps a plan cache per lowered wire mode.
        split_plans = schema._wire(schema._preferred_mode).plans
    retained = None
    if split_plans is not None:
        entries = split_plans._plans
        retained = sys.getsizeof(entries) + sum(sys.getsizeof(key) + sys.getsizeof(value) for key, value in entries.items())
    else:
        native = schema._native_schema
        retained = getattr(native, "prepared_scalar_bytes", 0) + getattr(native, "prepared_predicate_bytes", 0)

    print(json.dumps({
        "licanius_origin": lc.__file__,
        "pyarrow": pa.__version__ if pa is not None else None,
        "import_ns": imported, "compile_ns": compile_ns, "first_ns": first,
        "prewarm_ns": prewarm, "warm_ns": warm,
        "managed_bytes": report.managed_bytes, "categories": report.capacities,
        "output_bytes": output_bytes, "retained_python_cache_shallow_bytes": retained if split_plans is not None else None,
        "retained_native_rule_bytes": split_plans.retained_rule_bytes() if split_plans is not None else None,
        "baseline_reported_scalar_predicate_plan_bytes": retained if split_plans is None else None,
        "rows": count, "error_count": report.error_count, "prefix": expected_prefix,
        "budget_checks": ["exact_fit", "one_byte_short", "detail_count_overflow"],
    }), flush=True)


def measure(site, route, case, rows, warmups, *, columns=WIDE_ARROW_COLUMNS):
    import psutil

    child = subprocess.Popen(
        [sys.executable, "-I", "-S", __file__, "--worker", "--site", str(site), "--route", route,
         "--case", case, "--rows", str(rows), "--warmups", str(warmups), "--columns", str(columns)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
    )
    if child.stdin is None or child.stdout is None:
        raise RuntimeError("benchmark pipes unavailable")
    ready_line = child.stdout.readline()
    require(bool(ready_line), "worker exited before loading its fixture")
    ready = json.loads(ready_line)
    # Sample only the independent memory sweep. Concurrent RSS polling can
    # perturb both the measured process and the system scheduler.
    process = psutil.Process(child.pid) if warmups == 0 else None
    baseline_rss = process.memory_info().rss if process is not None else None
    peak_rss = baseline_rss
    done = Event()

    def sample():
        nonlocal peak_rss
        assert process is not None and peak_rss is not None
        while not done.wait(0.002):
            try:
                peak_rss = max(peak_rss, process.memory_info().rss)
            except psutil.NoSuchProcess:
                break

    sampler = Thread(target=sample) if process is not None else None
    if sampler is not None:
        sampler.start()
    try:
        child.stdin.write("\n")
        child.stdin.flush()
        line = child.stdout.readline()
        require(bool(line), "worker exited before reporting a verified measurement")
        result = json.loads(line)
        require(child.wait(timeout=90) == 0, "benchmark worker failed")
    finally:
        if sampler is not None:
            done.set()
            sampler.join()
        if child.poll() is None:
            child.kill()
            child.wait(timeout=10)
    memory = {}
    if baseline_rss is not None and peak_rss is not None:
        memory = {
            "sampled_rss_baseline": baseline_rss,
            "sampled_rss_peak": peak_rss,
            "sampled_rss_delta": peak_rss - baseline_rss,
        }
    return {**ready, **result, **memory}


def wheel_inventory(directory, installed):
    artifacts = []
    for wheel in sorted(directory.glob("*.whl")):
        package = wheel.name.split("-", 1)[0]
        root = installed / package
        with ZipFile(wheel) as archive:
            files = [item for item in archive.infolist() if not item.is_dir()]
        artifacts.append({
            "filename": wheel.name, "download_bytes": wheel.stat().st_size,
            "wheel_uncompressed_bytes": sum(item.file_size for item in files),
            "installed_import_package_bytes": sum(
                path.stat().st_size for path in root.rglob("*")
                if path.is_file() and path.suffix != ".pyc"
            ),
            "sha256": hashlib.sha256(wheel.read_bytes()).hexdigest(),
        })
    return artifacts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", action="store_true")
    parser.add_argument("--site", type=Path)
    parser.add_argument("--route", choices=FORMATS)
    parser.add_argument("--case")
    parser.add_argument("--rows", type=int, default=1_000_000)
    parser.add_argument("--columns", type=int, default=WIDE_ARROW_COLUMNS, help="Width of the wide Arrow text control")
    parser.add_argument("--warmups", type=int, default=5)
    parser.add_argument("--processes", type=int, default=3)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--candidate", type=Path)
    parser.add_argument("--baseline-wheels", type=Path)
    parser.add_argument("--candidate-wheels", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--primary-only", action="store_true")
    parser.add_argument("--cpu-model", help="Identified CPU model if system metadata is restricted")
    args = parser.parse_args()
    if args.columns < 1:
        parser.error("--columns must be positive")
    if args.case == "wide_arrow_text" and args.route != "arrow":
        parser.error("--case wide_arrow_text requires --route arrow")
    if args.case in ("normalize_mixed", "normalize_unchanged") and args.route != "records":
        parser.error("mixed and unchanged normalization require --route records")
    if args.case == "normalize_mixed" and args.rows < 2:
        parser.error("mixed normalization requires at least two rows")
    if args.worker:
        worker(args)
        return
    if not all((args.baseline, args.candidate, args.baseline_wheels, args.candidate_wheels, args.out)):
        parser.error("both installations, both wheel directories and --out are required")
    cpu = args.cpu_model
    if cpu is None and sys.platform == "darwin":
        probe = subprocess.run(
            ["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True,
        )
        if probe.returncode == 0:
            cpu = probe.stdout.strip()
    result = {
        "platform": platform.platform(), "python": sys.version, "load_average_at_start": os.getloadavg(),
        "cpu_model": cpu or platform.processor(),
        "rustc": subprocess.check_output(["rustc", "--version"], text=True).strip(),
        "fixtures": {
            "cap": CAP, "workers": 1, "stride": 4096, "primary_rows": args.rows,
            "prewarm_calls": PREWARM_CALLS, "wide_arrow_columns": args.columns,
        },
        "reader_dispatch": "legacy wrapper with module resolved once and matching reader defaults",
        "baseline_wheels": wheel_inventory(args.baseline_wheels, args.baseline),
        "candidate_wheels": wheel_inventory(args.candidate_wheels, args.candidate),
        "cases": [], "unmatched": ["ordered records and JSON are outside both adapters' capabilities"],
    }
    sites = (("baseline", args.baseline), ("candidate", args.candidate))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    routes = (args.route,) if args.route else FORMATS
    for route in routes:
        cases = [("sparse", args.rows)]
        if args.case:
            cases = [(args.case, args.rows)]
        elif not args.primary_only:
            cases += [(case, 4096) for case in CONTROLS if case != "ordered" or route == "arrow"]
            if route == "arrow":
                cases.append(("wide_arrow_text", 0))
        for case, rows in cases:
            runs = {"baseline": [], "candidate": []}
            for round_index in range(args.processes):
                for name, site in sites[::1 if round_index % 2 == 0 else -1]:
                    runs[name].append(measure(site, route, case, rows, args.warmups, columns=args.columns))
            medians = {
                name: statistics.median(sample for run in entries for sample in run["warm_ns"])
                for name, entries in runs.items()
            }
            change = medians["candidate"] / medians["baseline"] - 1
            result["cases"].append({"route": route, "case": case, "runs": runs,
                                    "warm_medians_ns": medians, "warm_change": change})
            args.out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
            print(route, case, round(change * 100, 1), flush=True)
    if not args.primary_only and not args.case:
        result["memory_sweep"] = []
        for route in routes:
            for rows in (100_000, 1_000_000, 5_000_000):
                for name, site in sites:
                    run = measure(site, route, "sparse", rows, 0)
                    result["memory_sweep"].append({"route": route, "rows": rows, "engine": name, **run})
                    args.out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
