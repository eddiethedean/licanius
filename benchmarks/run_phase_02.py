#!/usr/bin/env python3
"""Run matched phase 0.2 candidate benchmarks in fresh child processes.

The harness separates timing runs from first-call RSS runs. Every input is
prepared before the child signals ready; a separate parent samples RSS while
the timed calls execute. Results are local evidence for this exact candidate,
not a release certification.
"""

try:
    from benchmarks._legacy_routes import legacy
except ImportError:  # Run as a script from the benchmarks directory.
    from _legacy_routes import legacy
import argparse
import json
import os
import platform
import statistics
import subprocess
import sys
import time
from pathlib import Path


ARROW_CASES = {
    "A-100K-valid": 100_000,
    "A-1M-valid": 1_000_000,
    "A-5M-valid": 5_000_000,
    "A-1M-invalid": 1_000_000,
}
ROW_CASES = {"R-100K-valid": 100_000, "R-500K-valid": 500_000}
COERCE_CASES = {
    "C-100K-0": (100_000, 0),
    "C-100K-10": (100_000, 10),
    "C-100K-100": (100_000, 100),
    "C-500K-0": (500_000, 0),
    "C-500K-10": (500_000, 10),
    "C-500K-100": (500_000, 100),
}
ARROW_ENGINES = ("licanius_01", "licanius_02", "pyarrow", "polars")
ROW_ENGINES = (
    "licanius_rows", "pydantic_batch", "pydantic_discard", "msgspec_batch", "msgspec_discard"
)
COERCE_ENGINES = (
    "licanius_report", "licanius_output", "pydantic_report", "pydantic_output",
    "msgspec_report", "msgspec_output",
)


def prepare_arrow(rows: int, invalid: bool):
    import numpy as np
    import pyarrow as pa

    if invalid:
        ids = np.zeros(rows, dtype=np.uint64)
        ages = np.zeros(rows, dtype=np.uint8)
        salaries = np.full(rows, -1.0, dtype=np.float64)
    else:
        ids = np.arange(1, rows + 1, dtype=np.uint64)
        ids %= 1_000_000_000
        ids[ids == 0] = 1
        ages = np.full(rows, 35, dtype=np.uint8)
        salaries = np.full(rows, 1000.0, dtype=np.float64)
    table = pa.table(
        {
            "employee_id": pa.array(ids, type=pa.uint64()),
            "age": pa.array(ages, type=pa.uint8()),
            "salary": pa.array(salaries, type=pa.float64()),
        }
    )
    return table


def pyarrow_count(table, *, nullable_salary=False) -> int:
    import pyarrow as pa
    import pyarrow.compute as pc

    if table.schema != pa.schema(
        [
            pa.field("employee_id", pa.uint64()),
            pa.field("age", pa.uint8()),
            pa.field("salary", pa.float64()),
        ]
    ):
        raise AssertionError("Arrow baseline received an unexpected schema")
    invalid_columns = []
    for name, lower, upper in (
        ("employee_id", 1, 1_000_000_000),
        ("age", 18, 120),
        ("salary", 0.0, 1_000_000_000.0),
    ):
        column = table[name].chunk(0)
        bad = pc.or_kleene(pc.less(column, lower), pc.greater(column, upper))
        if name == "salary":
            bad = pc.or_kleene(bad, pc.invert(pc.is_finite(column)))
        if name != "salary" or not nullable_salary:
            bad = pc.or_kleene(bad, pc.is_null(column))
        count = pc.sum(pc.cast(pc.fill_null(bad, False), pa.uint64())).as_py() or 0
        invalid_columns.append(int(count))
    return sum(invalid_columns)


def polars_count(frame, *, nullable_salary=False) -> int:
    import polars as pl

    expected = {"employee_id": pl.UInt64, "age": pl.UInt8, "salary": pl.Float64}
    if frame.schema != expected:
        raise AssertionError("Polars baseline received an unexpected schema")
    salary = ((pl.col("salary") < 0.0) | (pl.col("salary") > 1_000_000_000.0) | ~pl.col("salary").is_finite())
    salary = salary.fill_null(False) if nullable_salary else (pl.col("salary").is_null() | salary)
    expressions = [
        (pl.col("employee_id").is_null() | (pl.col("employee_id") < 1) | (pl.col("employee_id") > 1_000_000_000)).cast(pl.UInt64).sum(),
        (pl.col("age").is_null() | (pl.col("age") < 18) | (pl.col("age") > 120)).cast(pl.UInt64).sum(),
        salary.cast(pl.UInt64).sum(),
    ]
    return int(sum(int(value or 0) for value in frame.select(expressions).row(0)))


def make_rows(rows: int, conversion_percent: int = 0) -> list[dict[str, object]]:
    converted_rows = rows * conversion_percent // 100
    result = []
    for index in range(rows):
        row: dict[str, object] = {
            "employee_id": index + 1,
            "age": 35,
            "salary": 1000.0,
            "active": True,
        }
        if index < converted_rows:
            row = {
                "employee_id": str(index + 1),
                "age": "35",
                "salary": "1000.0",
                "active": "true",
            }
        result.append(row)
    return result


def build_licanius_model(licanius, *, with_active: bool):
    from typing import Annotated

    declarations = {
        "employee_id": Annotated[licanius.UInt64, licanius.Ge(1), licanius.Le(1_000_000_000)],
        "age": Annotated[licanius.UInt8, licanius.Ge(18), licanius.Le(120)],
        "salary": Annotated[licanius.Float64, licanius.Ge(0.0), licanius.Le(1_000_000_000.0)],
    }
    if with_active:
        declarations["active"] = licanius.Bool

    model = type(
        "BenchmarkModel",
        (licanius.ValidationModel,),
        {"__module__": __name__, "__annotations__": declarations},
    )
    return model.compile()


def build_peers():
    from typing import Annotated

    import msgspec
    from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

    class PydanticRow(BaseModel):
        model_config = ConfigDict(extra="forbid", strict=True)
        employee_id: Annotated[int, Field(ge=1, le=1_000_000_000)]
        age: Annotated[int, Field(ge=18, le=120)]
        salary: Annotated[float, Field(ge=0.0, le=1_000_000_000.0, allow_inf_nan=False)]
        active: bool

    class PydanticLaxRow(BaseModel):
        model_config = ConfigDict(extra="forbid", strict=False)
        employee_id: Annotated[int, Field(ge=1, le=1_000_000_000)]
        age: Annotated[int, Field(ge=18, le=120)]
        salary: Annotated[float, Field(ge=0.0, le=1_000_000_000.0, allow_inf_nan=False)]
        active: bool

    class MsgspecRow(msgspec.Struct, forbid_unknown_fields=True):
        employee_id: Annotated[int, msgspec.Meta(ge=1, le=1_000_000_000)]
        age: Annotated[int, msgspec.Meta(ge=18, le=120)]
        salary: Annotated[float, msgspec.Meta(ge=0.0, le=1_000_000_000.0)]
        active: bool

    return {
        "pydantic_strict_adapter": TypeAdapter(list[PydanticRow]),
        "pydantic_lax_adapter": TypeAdapter(list[PydanticLaxRow]),
        "pydantic_strict_row": PydanticRow,
        "pydantic_lax_row": PydanticLaxRow,
        "msgspec_type": list[MsgspecRow],
        "msgspec_row": MsgspecRow,
    }


def load_licanius(package_path: str | None):
    if package_path:
        sys.path.insert(0, package_path)
    import licanius

    return licanius


def prepare_case(args):
    import gc
    import time

    global _WORKER_ROWS
    metadata: dict[str, object] = {}
    if args.scenario in ARROW_CASES:
        import pyarrow as pa
        import numpy as np

        rows = ARROW_CASES[args.scenario]
        invalid = args.scenario.endswith("invalid")
        table = prepare_arrow(rows, invalid)
        expected = rows * 3 if invalid else 0
        license_module = None
        schema = None
        frame = None
        if args.engine.startswith("licanius"):
            license_module = load_licanius(args.package_path)
            started = time.perf_counter_ns()
            schema = build_licanius_model(license_module, with_active=False)
            metadata["schema_compile_ns"] = time.perf_counter_ns() - started
        elif args.engine == "pyarrow":
            pa.set_cpu_count(1)
        elif args.engine == "polars":
            import polars as pl

            frame = pl.from_arrow(table)
            metadata["polars_version"] = pl.__version__
            metadata["effective_threads"] = pl.thread_pool_size()
        if args.engine in ("licanius_01", "licanius_02"):
            check = lambda: legacy(schema).validate_many(table, max_errors=100)
        elif args.engine == "pyarrow":
            check = lambda: pyarrow_count(table)
        else:
            check = lambda: polars_count(frame)
        metadata.update(
            rows=rows,
            expected_invalid_cells=expected,
            source="prepared Arrow Table",
            conversion_percent=0,
            pyarrow_version=pa.__version__,
            numpy_version=np.__version__,
            diagnostic_contract=(
                "bounded row-major details retained"
                if args.engine.startswith("licanius")
                else "exact count only; no ordered diagnostic samples"
            ),
        )
        if license_module is not None:
            from importlib.metadata import version

            metadata["licanius_version"] = version("licanius")
            estimate = legacy(schema).estimate_workspace(mode="arrow", max_errors=100)
            metadata["managed_bytes"] = estimate.required_bytes
            metadata["managed_capacities"] = dict(estimate.categories)
        return check, expected, metadata

    if args.scenario in ROW_CASES:
        rows_count, conversion = ROW_CASES[args.scenario], 0
        kind = "strict"
    else:
        rows_count, conversion = COERCE_CASES[args.scenario]
        kind = "coerce"
    rows = make_rows(rows_count, conversion)
    _WORKER_ROWS = rows
    metadata.update(
        rows=rows_count,
        expected_invalid_cells=0,
        expected_result_rows=rows_count,
        source="prepared list of exact dictionaries",
        conversion_percent=conversion,
    )

    licanius = None
    schema = None
    peers = None
    if args.engine.startswith("licanius"):
        licanius = load_licanius(args.package_path)
        from importlib.metadata import version

        metadata["licanius_version"] = version("licanius")
        started = time.perf_counter_ns()
        schema = build_licanius_model(licanius, with_active=True)
        metadata["schema_compile_ns"] = time.perf_counter_ns() - started
        mode = (
            "rows_output" if args.engine == "licanius_output"
            else "rows_coerce" if args.engine == "licanius_report"
            else "rows"
        )
        estimate = legacy(schema).estimate_workspace(max_errors=100, mode=mode)
        metadata["managed_bytes"] = estimate.required_bytes
        metadata["managed_capacities"] = dict(estimate.categories)
    else:
        peers = build_peers()
        import pydantic
        import msgspec

        metadata["pydantic_version"] = pydantic.__version__
        metadata["msgspec_version"] = msgspec.__version__

    if args.scenario in ROW_CASES:
        if args.engine == "licanius_rows":
            check = lambda: legacy(schema).validate_rows(rows, max_errors=100)
        elif args.engine == "pydantic_batch":
            check = lambda: peers["pydantic_strict_adapter"].validate_python(rows, strict=True)
        elif args.engine == "pydantic_discard":
            check = lambda: sum(1 for row in rows if peers["pydantic_strict_row"].model_validate(row))
        elif args.engine == "msgspec_batch":
            check = lambda: _msgspec_convert(rows, peers["msgspec_type"], strict=True)
        elif args.engine == "msgspec_discard":
            check = lambda: _msgspec_convert_each(rows, peers["msgspec_row"], strict=True)
        metadata["representation"] = {
            "licanius_rows": "bounded ValidationReport; input rows not reconstructed",
            "pydantic_batch": "list of BaseModel instances",
            "pydantic_discard": "one BaseModel at a time, immediately discarded",
            "msgspec_batch": "list of Struct instances",
            "msgspec_discard": "one Struct at a time, immediately discarded",
        }[args.engine]
    elif kind == "coerce":
        if args.engine == "licanius_report":
            check = lambda: legacy(schema).validate_rows(rows, max_errors=100, coerce=True)
        elif args.engine == "licanius_output":
            check = lambda: legacy(schema).coerce_rows(rows, max_errors=100)
        elif args.engine == "pydantic_report":
            check = lambda: sum(1 for row in rows if peers["pydantic_lax_row"].model_validate(row))
        elif args.engine == "pydantic_output":
            check = lambda: peers["pydantic_lax_adapter"].validate_python(rows, strict=False)
        elif args.engine == "msgspec_report":
            check = lambda: _msgspec_convert_each(rows, peers["msgspec_row"], strict=False)
        elif args.engine == "msgspec_output":
            check = lambda: _msgspec_convert(rows, peers["msgspec_type"], strict=False)
        metadata["representation"] = {
            "licanius_report": "bounded ValidationReport only",
            "licanius_output": "copy-on-write list of canonical dictionaries, or original list when unchanged",
            "pydantic_report": "one lax BaseModel at a time, immediately discarded",
            "pydantic_output": "retained list of lax BaseModel instances until call return",
            "msgspec_report": "one lax Struct at a time, immediately discarded",
            "msgspec_output": "retained list of lax Struct instances until call return",
        }[args.engine]
    else:
        raise ValueError(f"unsupported benchmark scenario: {args.scenario}")

    gc.collect()
    return check, rows_count, metadata


def _msgspec_convert(value, type_, *, strict):
    import msgspec

    return msgspec.convert(value, type=type_, strict=strict)


def _msgspec_convert_each(rows, type_, *, strict):
    import msgspec

    for row in rows:
        msgspec.convert(row, type=type_, strict=strict)
    return len(rows)


def result_count(result, engine: str, scenario: str) -> int:
    if engine.startswith("licanius"):
        if scenario.startswith("A-"):
            return result.error_count
        if scenario.startswith("C-") and engine == "licanius_output":
            return result[0].rows_examined
        return result.rows_examined
    if engine in ("pydantic_batch", "pydantic_output", "msgspec_batch", "msgspec_output"):
        return len(result)
    return int(result)


def verify_result(result, engine: str, scenario: str, expected: int, rows_count: int) -> dict[str, object]:
    count = result_count(result, engine, scenario)
    if count != expected:
        raise AssertionError(f"{engine} returned count {count}; expected {expected}")
    verification: dict[str, object] = {"result_count": count, "semantic_check": "passed"}
    if engine.startswith("licanius") and scenario.startswith("A-"):
        errors = [(item.row, item.field, item.code) for item in result.errors]
        if scenario.endswith("invalid"):
            expected_prefix = [
                (row, field, "lower_bound")
                for row in range((100 + 2) // 3)
                for field in ("employee_id", "age", "salary")
            ][:100]
            if errors != expected_prefix:
                raise AssertionError("invalid Arrow detail prefix differed from the oracle")
            verification["diagnostic_prefix_verified"] = True
        elif errors:
            raise AssertionError("valid Arrow input returned diagnostics")
    if engine.startswith("licanius") and not scenario.startswith("A-"):
        report = result[0] if engine == "licanius_output" else result
        assert report.valid and report.error_count == 0 and not report.errors
    if engine == "licanius_output" and scenario.startswith("C-"):
        report, output = result
        if output is None or len(output) != rows_count:
            raise AssertionError("coerce_rows did not return the complete valid output")
        if scenario.endswith("-0") and output is not None:
            if output is not _WORKER_ROWS:
                raise AssertionError("unchanged output should reuse the input list")
        elif scenario.endswith("-100"):
            if output[0] != {
                "employee_id": 1,
                "age": 35,
                "salary": 1000.0,
                "active": True,
            }:
                raise AssertionError("normalized output differs from the canonical row")
        verification["normalized_output_verified"] = True
        verification["report_valid"] = report.valid
    return verification


_WORKER_ROWS = None


def worker(args: argparse.Namespace) -> None:
    import gc
    import json
    import platform as platform_module
    import time as time_module

    import psutil

    check, expected, metadata = prepare_case(args)
    for _ in range(args.warmups):
        result = check()
        rows_count = int(metadata["rows"])
        verify_result(result, args.engine, args.scenario, expected, rows_count)
        del result
    gc.collect()
    ready_rss = psutil.Process().memory_info().rss
    ready = {
        "phase": "ready",
        "scenario": args.scenario,
        "engine": args.engine,
        "rows": metadata["rows"],
        "expected_invalid_cells": expected,
        "managed_bytes": metadata.get("managed_bytes"),
        "managed_capacities": metadata.get("managed_capacities"),
        "python": platform_module.python_version(),
        "platform": platform_module.platform(),
        "machine": platform_module.machine(),
        "ready_rss_bytes": ready_rss,
        "warmups": args.warmups,
        "repetitions": args.repetitions,
        **metadata,
    }
    print(json.dumps(ready, sort_keys=True), flush=True)
    if sys.stdin.readline().strip() != "START":
        raise RuntimeError("parent did not release benchmark worker")

    timings = []
    last_verification = None
    for _ in range(args.repetitions):
        started = time_module.perf_counter_ns()
        result = check()
        elapsed = time_module.perf_counter_ns() - started
        timings.append(elapsed)
        last_verification = verify_result(
            result, args.engine, args.scenario, expected, int(metadata["rows"])
        )
        del result
    gc.collect()
    hwm = getattr(psutil.Process().memory_info(), "peak_wset", None)
    try:
        import resource
        hwm = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        if sys.platform != "darwin":
            hwm *= 1024
    except ImportError:
        pass
    output = {
        "phase": "result",
        "timings_ns": timings,
        "median_ns": int(statistics.median(timings)),
        "min_ns": min(timings),
        "max_ns": max(timings),
        "verification": last_verification,
        "gc_enabled": gc.isenabled(),
        "rss_hwm_bytes": hwm,
    }
    print(json.dumps(output, sort_keys=True), flush=True)


def parent_run(
    script: Path,
    scenario: str,
    engine: str,
    package_path: str | None,
    process_index: int,
    warmups: int,
    repetitions: int,
    rss_interval_ms: float,
    env: dict[str, str],
    *,
    sample_before_verification: bool = False,
    measure_rss: bool = True,
) -> dict[str, object]:
    import psutil

    if sample_before_verification and (not measure_rss or warmups != 0 or repetitions != 1):
        raise ValueError("sampling before verification requires one first call")

    command = [
        sys.executable,
        str(script),
        "--worker",
        "--scenario",
        scenario,
        "--engine",
        engine,
        "--warmups",
        str(warmups),
        "--repetitions",
        str(repetitions),
    ]
    if package_path:
        command.extend(("--package-path", package_path))
    if sample_before_verification:
        command.append("--sample-before-verification")
    process = subprocess.Popen(
        command,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    ready_line = process.stdout.readline()
    if not ready_line:
        raise RuntimeError(f"worker exited before readiness: {process.stderr.read()}")
    ready = json.loads(ready_line)
    if ready.get("phase") != "ready":
        raise RuntimeError(f"unexpected readiness record: {ready}")
    rss_process = psutil.Process(process.pid) if measure_rss else None
    baseline = rss_process.memory_info().rss if rss_process is not None else 0
    peak = baseline
    samples = 1
    process.stdin.write("START\n")
    process.stdin.flush()
    def sample():
        nonlocal peak, samples
        assert rss_process is not None
        peak = max(peak, rss_process.memory_info().rss)
        samples += 1

    if sample_before_verification:
        from concurrent.futures import ThreadPoolExecutor, TimeoutError

        with ThreadPoolExecutor(max_workers=1) as executor:
            finished = executor.submit(process.stdout.readline)
            while True:
                try:
                    marker = finished.result(timeout=rss_interval_ms / 1000.0)
                    break
                except TimeoutError:
                    try:
                        sample()
                    except psutil.NoSuchProcess:
                        continue
        if marker.strip() != "MEASURED":
            _, stderr = process.communicate()
            raise RuntimeError(f"worker exited before ending RSS measurement: {stderr}")
        sample()
        process.stdin.write("VERIFY\n")
        process.stdin.flush()
    elif measure_rss:
        while process.poll() is None:
            try:
                sample()
            except psutil.Error:
                break
            time.sleep(rss_interval_ms / 1000.0)
    rest = process.stdout.read()
    stderr = process.stderr.read()
    returncode = process.wait()
    if returncode:
        raise RuntimeError(f"worker failed ({returncode}): {stderr}\n{rest}")
    result_lines = [line for line in rest.splitlines() if line]
    if not result_lines:
        raise RuntimeError(f"worker omitted a result: {stderr}")
    result = json.loads(result_lines[-1])
    if result.get("phase") != "result":
        raise RuntimeError(f"unexpected result record: {result}")
    measurements = {
        "rss_external_baseline_bytes": baseline,
        "rss_external_peak_bytes": peak,
        "rss_external_delta_bytes": max(0, peak - baseline),
        "rss_external_samples": samples,
        "rss_external_interval_ms": rss_interval_ms,
    } if measure_rss else {}
    return {**ready, **result, "fresh_process_index": process_index, **measurements}


def file_sha256(path: Path) -> str:
    import hashlib

    digest = hashlib.sha256()
    with path.open("rb") as artifact:
        for chunk in iter(lambda: artifact.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def command_version(command: list[str]) -> str | None:
    try:
        result = subprocess.run(command, capture_output=True, text=True, check=False)
    except OSError:
        return None
    return result.stdout.strip() or None


def cpu_model() -> str | None:
    if sys.platform == "darwin":
        try:
            result = subprocess.run(
                ["system_profiler", "SPHardwareDataType"],
                capture_output=True,
                text=True,
                check=False,
            )
            fields = {}
            for line in result.stdout.splitlines():
                if ":" in line:
                    key, value = line.strip().split(":", 1)
                    if key in {"Model Name", "Model Identifier", "Chip"}:
                        fields[key] = value.strip()
            model = " ".join(
                value for value in (
                    fields.get("Chip"),
                    fields.get("Model Name"),
                    f"({fields['Model Identifier']})" if fields.get("Model Identifier") else None,
                ) if value
            )
            if model:
                return model
        except OSError:
            pass
    return platform.processor() or platform.machine() or None


def run_matrix(args: argparse.Namespace) -> None:
    import psutil

    script = Path(__file__).resolve()
    env = os.environ.copy()
    env["POLARS_MAX_THREADS"] = "1"
    timing_matrix = []
    memory_matrix = []
    all_started = time.perf_counter()

    cases: list[tuple[str, str, str | None]] = []
    for scenario in ARROW_CASES:
        for engine in ARROW_ENGINES:
            package_path = args.current_site if engine == "licanius_02" else args.v01_site if engine == "licanius_01" else None
            cases.append((scenario, engine, package_path))
    for scenario in ROW_CASES:
        for engine in ROW_ENGINES:
            cases.append((scenario, engine, args.current_site if engine == "licanius_rows" else None))
    for scenario in COERCE_CASES:
        for engine in COERCE_ENGINES:
            cases.append((scenario, engine, args.current_site if engine.startswith("licanius") else None))

    total = len(cases) * args.processes
    for case_index, (scenario, engine, package_path) in enumerate(cases, start=1):
        for process_index in range(args.processes):
            record = parent_run(
                script,
                scenario,
                engine,
                package_path,
                process_index,
                args.warmups,
                args.repetitions,
                args.rss_interval_ms,
                env,
            )
            timing_matrix.append(record)
            print(
                f"[{len(timing_matrix)}/{total}] {scenario}/{engine} process {process_index + 1}: "
                f"{record['median_ns'] / 1e6:.3f} ms",
                flush=True,
            )

    rss_cases: list[tuple[str, str, str | None]] = []
    for scenario in ("A-100K-valid", "A-1M-valid", "A-5M-valid"):
        for engine in ARROW_ENGINES:
            rss_cases.append((scenario, engine, args.current_site if engine == "licanius_02" else args.v01_site if engine == "licanius_01" else None))
    for scenario in ROW_CASES:
        for engine in ROW_ENGINES:
            rss_cases.append((scenario, engine, args.current_site if engine == "licanius_rows" else None))
    for scenario in COERCE_CASES:
        for engine in COERCE_ENGINES:
            rss_cases.append((scenario, engine, args.current_site if engine.startswith("licanius") else None))
    for index, (scenario, engine, package_path) in enumerate(rss_cases, start=1):
        record = parent_run(
            script,
            scenario,
            engine,
            package_path,
            0,
            0,
            1,
            args.rss_interval_ms,
            env,
        )
        memory_matrix.append(record)
        print(
            f"[RSS {index}/{len(rss_cases)}] {scenario}/{engine}: "
            f"{record['rss_external_delta_bytes'] / 2**20:.3f} MiB sampled increase",
            flush=True,
        )

    payload = {
        "evidence_status": "versioned Phase 0.2 candidate evidence; not tagged-artifact certification",
        "command": [sys.executable, *sys.argv],
        "load_average": os.getloadavg() if hasattr(os, "getloadavg") else None,
        "github_run_id": os.environ.get("GITHUB_RUN_ID"),
        "source_commit": subprocess.run(
            ["git", "rev-parse", "HEAD"], check=True, capture_output=True, text=True
        ).stdout.strip(),
        "working_tree_status": subprocess.run(
            ["git", "status", "--short"], check=True, capture_output=True, text=True
        ).stdout.strip(),
        "hardware": platform.platform(),
        "machine": platform.machine(),
        "cpu_model": cpu_model(),
        "ram_bytes": psutil.virtual_memory().total,
        "toolchain": {
            "rustc": command_version(["rustc", "--version"]),
            "maturin": command_version(["maturin", "--version"]),
        },
        "processes_per_timing_case": args.processes,
        "warmups_per_timing_process": args.warmups,
        "timed_repetitions_per_process": args.repetitions,
        "rss_sampler_interval_ms": args.rss_interval_ms,
        "artifacts": {
            "licanius_0_1": {
                "wheel": args.v01_wheel.name,
                "sha256": file_sha256(args.v01_wheel),
                "source_commit": "4944385c137b25579567bb6c5a46fab919194107",
                "distribution_origin": "published wheel when downloaded from PyPI; otherwise frozen release-tag rebuild",
                "package_metadata_version": "0.1.0",
            },
            "phase_0_2_candidate": {
                "wheel": args.current_wheel.name,
                "sha256": file_sha256(args.current_wheel),
                "source_commit": subprocess.run(
                    ["git", "rev-parse", "HEAD"], check=True, capture_output=True, text=True
                ).stdout.strip(),
                "package_metadata_version": args.current_wheel.name.split("-")[1],
            },
        },
        "timing_runs": timing_matrix,
        "rss_runs": memory_matrix,
        "elapsed_seconds": time.perf_counter() - all_started,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"Wrote evidence to {args.output}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", action="store_true")
    parser.add_argument("--scenario", choices=tuple(ARROW_CASES | ROW_CASES | COERCE_CASES))
    parser.add_argument("--engine")
    parser.add_argument("--package-path")
    parser.add_argument("--warmups", type=int, default=2)
    parser.add_argument("--repetitions", type=int, default=5)
    parser.add_argument("--processes", type=int, default=3)
    parser.add_argument("--rss-interval-ms", type=float, default=0.5)
    parser.add_argument("--current-site", type=Path)
    parser.add_argument("--v01-site", type=Path)
    parser.add_argument("--current-wheel", type=Path)
    parser.add_argument("--v01-wheel", type=Path)
    parser.add_argument("--output", type=Path, default=Path("docs/releases/phase-0.2-local-candidate.json"))
    args = parser.parse_args()
    if args.worker:
        if args.scenario is None or not args.engine or args.repetitions <= 0 or args.warmups < 0:
            parser.error("worker mode requires scenario/engine and valid repetitions/warmups")
        worker(args)
        return
    if any(value is None for value in (args.current_site, args.v01_site, args.current_wheel, args.v01_wheel)):
        parser.error("parent mode requires current/baseline wheel paths and installed site paths")
    if args.processes <= 0 or args.repetitions <= 0 or args.warmups < 0 or args.rss_interval_ms <= 0:
        parser.error("processes/repetitions/interval must be positive and warmups nonnegative")
    run_matrix(args)


if __name__ == "__main__":
    main()
