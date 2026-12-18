#!/usr/bin/env python3
"""Fresh-process comparison of valid, invalid, missing and null Python records.
Uses the same fixed-width employee schema and prepared dictionaries as the
0.2.0 release benchmark. Exact one-defect-per-bad-row semantics are deliberate.
"""

try:
    from benchmarks._legacy_routes import legacy
except ImportError:  # Run as a script from the benchmarks directory.
    from _legacy_routes import legacy
import argparse
import gc
import hashlib
import json
import os
import platform
import statistics
import sys
import time
import zipfile
from pathlib import Path
import psutil

from run_phase_02 import (
    make_rows,
    build_licanius_model,
    build_peers,
    parent_run,
    cpu_model,
)

N = 500_000
CAP = 100
SCENARIOS = ("valid", "range-1%", "missing-1%", "null-1%", "mixed-10%")
ENGINES = (
    "licanius",
    "pydantic-discard",
    "pydantic-batch",
    "msgspec-discard",
    "msgspec-batch",
)


def make_input(scenario):
    rows = make_rows(N)
    errors = []
    if scenario != "valid":
        step = 10 if scenario == "mixed-10%" else 100
        for index, i in enumerate(range(step - 1, N, step)):
            kind = (
                ("range", "missing", "null")[index % 3]
                if scenario.startswith("mixed")
                else scenario.split("-")[0]
            )
            if kind == "range":
                rows[i]["age"] = 0
                errors.append((i, "age", "lower_bound"))
            elif kind == "missing":
                del rows[i]["age"]
                errors.append((i, "age", "missing_field"))
            else:
                rows[i]["salary"] = None
                errors.append((i, "salary", "null_not_allowed"))
    return rows, errors


def worker(a):
    from collections import Counter

    rows, errors = make_input(a.scenario)
    expected = len(errors)
    metadata = {
        "rows": N,
        "expected_errors": expected,
        "defect_counts": dict(Counter(e[2] for e in errors)),
    }
    if a.engine == "licanius":
        import licanius
        from importlib.metadata import version

        schema = build_licanius_model(licanius, with_active=True)
        metadata.update(
            licanius_version=version("licanius"),
            managed_bytes=legacy(schema).estimate_workspace(
                max_errors=CAP, mode="rows"
            ).required_bytes,
            contract="full scan; exact failure count; ordered bounded report",
        )

        def call():
            return legacy(schema).validate_rows(rows, max_errors=CAP)

        def verify(result):
            assert (
                result.rows_examined == N
                and result.error_count == expected
                and result.valid == (expected == 0)
            )
            assert [(e.row, e.field, e.code) for e in result.errors] == errors[:CAP]
            assert result.truncated == (expected > CAP)
            assert result.managed_bytes == metadata["managed_bytes"]
            return {
                "error_count": result.error_count,
                "sampled_errors": len(result.errors),
                "rows_examined": result.rows_examined,
            }
    else:
        import msgspec
        import pydantic

        peers = build_peers()
        metadata.update(
            pydantic_version=pydantic.__version__, msgspec_version=msgspec.__version__
        )
        if a.engine.endswith("discard"):
            metadata["contract"] = (
                "full scan; count invalid records; construct and immediately discard each valid model/Struct"
            )
            if a.engine.startswith("pydantic"):
                validate = peers["pydantic_strict_row"].model_validate
                exc_type = pydantic.ValidationError
            else:

                def validate(row):
                    return msgspec.convert(row, type=peers["msgspec_row"], strict=True)

                exc_type = msgspec.ValidationError

            def call():
                bad = 0
                for row in rows:
                    try:
                        validate(row)
                    except exc_type:
                        bad += 1
                return bad

            def verify(result):
                assert result == expected
                return {"error_count": result, "rows_examined": N}
        elif a.engine == "pydantic-batch":
            metadata["contract"] = (
                "full batch; builds retained models on success or full error collection on failure"
            )

            def call():
                try:
                    return peers["pydantic_strict_adapter"].validate_python(
                        rows, strict=True
                    )
                except pydantic.ValidationError as err:
                    return err

            def verify(result):
                if not expected:
                    assert len(result) == N
                    return {"error_count": 0, "rows_examined": N}
                assert (
                    isinstance(result, pydantic.ValidationError)
                    and result.error_count() == expected
                )
                return {"error_count": result.error_count(), "rows_examined": N}
        else:
            metadata["contract"] = (
                "batch convert; retained Structs on success; fails at first invalid record on failure"
            )

            def call():
                try:
                    return msgspec.convert(
                        rows, type=peers["msgspec_type"], strict=True
                    )
                except msgspec.ValidationError as err:
                    return err

            def verify(result):
                if not expected:
                    assert len(result) == N
                    return {"error_count": 0, "rows_examined": N}
                assert isinstance(result, msgspec.ValidationError)
                assert f"$[{errors[0][0]}]" in str(result), (result, errors[0])
                return {
                    "rejected": True,
                    "first_error_row": errors[0][0],
                    "all_errors_counted": False,
                }

    for _ in range(a.warmups):
        result = call()
        verify(result)
        del result
    gc.collect()
    ready = {
        "phase": "ready",
        "scenario": a.scenario,
        "engine": a.engine,
        "warmups": a.warmups,
        "repetitions": a.repetitions,
        **metadata,
    }
    print(json.dumps(ready), flush=True)
    assert sys.stdin.readline().strip() == "START"
    times = []
    for _ in range(a.repetitions):
        start = time.perf_counter_ns()
        result = call()
        times.append(time.perf_counter_ns() - start)
        verified = verify(result)
        del result
    gc.collect()
    print(
        json.dumps(
            {
                "phase": "result",
                "timings_ns": times,
                "median_ns": statistics.median(times),
                "verification": verified,
            }
        ),
        flush=True,
    )


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--worker", action="store_true")
    p.add_argument("--scenario", choices=SCENARIOS)
    p.add_argument("--engine", choices=ENGINES)
    p.add_argument("--package-path")
    p.add_argument("--warmups", type=int, default=2)
    p.add_argument("--repetitions", type=int, default=5)
    p.add_argument("--processes", type=int, default=3)
    p.add_argument("--out", type=Path)
    p.add_argument("--wheel", type=Path)
    a = p.parse_args()
    if a.worker:
        if not a.scenario or not a.engine or a.warmups < 0 or a.repetitions < 1:
            p.error("worker mode requires scenario, engine and valid repetition counts")
        if a.package_path:
            sys.path.insert(0, a.package_path)
        return worker(a)
    if not a.out or not a.wheel or not a.package_path:
        p.error(
            "parent mode requires --out, --wheel and --package-path (installed wheel directory)"
        )
    if a.processes < 1 or a.repetitions < 1 or a.warmups < 0:
        p.error("positive process/repetition counts and nonnegative warmups required")
    # Reject mismatched installed artifacts instead of merely recording a wheel name.
    site = Path(a.package_path)
    with zipfile.ZipFile(a.wheel) as archive:
        files = [
            name
            for name in archive.namelist()
            if name.startswith("licanius/") and not name.endswith("/")
        ]
        if not files or any(
            not (site / name).is_file()
            or archive.read(name) != (site / name).read_bytes()
            for name in files
        ):
            p.error("installed Licanius files do not match the supplied wheel")
    a.out.parent.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["POLARS_MAX_THREADS"] = "1"
    env["RAYON_NUM_THREADS"] = "1"
    raw = {
        "hardware": platform.platform(),
        "cpu": cpu_model(),
        "python": platform.python_version(),
        "ram_bytes": psutil.virtual_memory().total,
        "wheel": a.wheel.name,
        "wheel_sha256": hashlib.sha256(a.wheel.read_bytes()).hexdigest(),
        "timing_runs": [],
        "rss_runs": [],
        "processes_per_case": a.processes,
        "warmups": a.warmups,
        "repetitions": a.repetitions,
        "rss_interval_ms": 0.5,
        "rows": N,
        "notes": "One defect per affected row; each error rate evenly distributed. Separate first-call RSS process. Prepared dictionaries, import/schema preparation excluded.",
    }
    for case in SCENARIOS:
        for engine in ENGINES:
            for i in range(a.processes):
                r = parent_run(
                    Path(__file__).resolve(),
                    case,
                    engine,
                    a.package_path,
                    i,
                    a.warmups,
                    a.repetitions,
                    0.5,
                    env,
                )
                raw["timing_runs"].append(r)
                print(case, engine, i, round(r["median_ns"] / 1e6, 3), flush=True)
            r = parent_run(
                Path(__file__).resolve(),
                case,
                engine,
                a.package_path,
                0,
                0,
                1,
                0.5,
                env,
            )
            raw["rss_runs"].append(r)
            print(
                case,
                engine,
                "RSS",
                round(r["rss_external_delta_bytes"] / 2**20, 3),
                flush=True,
            )
            a.out.write_text(json.dumps(raw, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
