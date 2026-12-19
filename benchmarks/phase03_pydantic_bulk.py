#!/usr/bin/env python3
"""Compare reusable Pydantic bulk adapters with published Licanius 0.3.0."""

try:
    from benchmarks._legacy_routes import legacy
except ImportError:  # Run as a script from the benchmarks directory.
    from _legacy_routes import legacy
import argparse
import gc
from importlib.metadata import version
import json
from pathlib import Path
import platform
from random import Random
from statistics import median
import subprocess
from tempfile import TemporaryDirectory
import time

from phase03_arrow_peers import RELEASE_COMMIT, run_benchmark_worker, verify_installed_wheel


ROWS = 500_000
CAP = 100
SCENARIOS = ("valid", "sparse", "last-row")
ENGINES = ("licanius", "pydantic-model", "pydantic-typed-dict", "pydantic-typed-dict-fail-fast")
ROUNDS = 3
WARMUPS = 2
SAMPLES = 5


def run_case(engine, scenario):
    from typing import Annotated

    import licanius
    from pydantic import ConfigDict, FailFast, Field, TypeAdapter, ValidationError, with_config
    from typing_extensions import TypedDict

    from run_phase_02 import build_licanius_model, build_peers, make_rows

    @with_config(ConfigDict(extra="forbid", strict=True))
    class EmployeeDict(TypedDict):
        employee_id: Annotated[int, Field(ge=1, le=1_000_000_000)]
        age: Annotated[int, Field(ge=18, le=120)]
        salary: Annotated[float, Field(ge=0.0, le=1_000_000_000.0, allow_inf_nan=False)]
        active: bool

    rows = make_rows(ROWS)
    invalid = {
        "valid": (),
        "sparse": tuple(range(99, ROWS, 100)),
        "last-row": (ROWS - 1,),
    }[scenario]
    for index in invalid:
        rows[index]["employee_id"] = 0
    expected_errors = invalid[:1] if engine == "pydantic-typed-dict-fail-fast" else invalid

    if engine == "licanius":
        schema = build_licanius_model(licanius, with_active=True)

        def validate():
            return legacy(schema).validate_rows(rows, max_errors=CAP)
    else:
        if engine == "pydantic-model":
            adapter = build_peers()["pydantic_strict_adapter"]
        elif engine == "pydantic-typed-dict":
            adapter = TypeAdapter(list[EmployeeDict])
        else:
            adapter = TypeAdapter(Annotated[list[EmployeeDict], FailFast()])

        def validate():
            try:
                return adapter.validate_python(rows, strict=True)
            except ValidationError as error:
                return error

    def verify(result):
        if engine == "licanius":
            assert result.rows_examined == ROWS and result.error_count == len(invalid)
            assert result.valid == (not invalid) and result.truncated == (len(invalid) > CAP)
            assert [(e.row, e.field, e.code) for e in result.errors] == [
                (index, "employee_id", "lower_bound") for index in invalid[:CAP]
            ]
            return {"rows_examined": ROWS, "error_count": result.error_count, "details": len(result.errors)}
        if invalid:
            assert isinstance(result, ValidationError) and result.error_count() == len(expected_errors)
            errors = result.errors(include_url=False, include_context=False, include_input=False)
            assert [e["loc"] for e in errors] == [(index, "employee_id") for index in expected_errors]
            assert all(e["type"] == "greater_than_equal" for e in errors)
            return {"error_count": result.error_count(), "first_error": errors[0]["loc"][0]}
        assert isinstance(result, list) and len(result) == ROWS and result is not rows
        for index in (0, ROWS // 2, ROWS - 1):
            item = result[index]
            if engine == "pydantic-model":
                assert item.model_dump() == rows[index]
            else:
                assert type(item) is dict and item is not rows[index] and item == rows[index]
        return {"output_items": ROWS, "output": "BaseModel list" if engine == "pydantic-model" else "dict list"}

    samples = []
    for index in range(WARMUPS + SAMPLES):
        gc.collect()
        start = time.perf_counter_ns()
        result = validate()
        elapsed = time.perf_counter_ns() - start
        observation = verify(result)
        del result
        if index >= WARMUPS:
            samples.append(elapsed)
    return {"engine": engine, "scenario": scenario, "wall_ns": samples, "verification": observation}


def run_matrix(args):
    script = Path(__file__).resolve()
    root = script.parents[1]
    record = {
        "tag_commit": RELEASE_COMMIT,
        "wheel": verify_installed_wheel(args.wheel),
        "cpu": args.cpu,
        "platform": platform.platform(),
        "python": platform.python_version(),
        "versions": {name: version(name) for name in ("licanius", "pydantic", "pydantic-core", "msgspec", "psutil")},
        "rows": ROWS,
        "max_errors": CAP,
        "warmups": WARMUPS,
        "samples": SAMPLES,
        "rounds": ROUNDS,
        "runs": [],
    }
    cases = [(engine, scenario) for engine in ENGINES for scenario in SCENARIOS]
    rng = Random(3700)
    with TemporaryDirectory(prefix="pydantic-bulk-") as directory:
        name = "run_phase_02.py"
        fixture = subprocess.check_output(["git", "show", f"{RELEASE_COMMIT}:benchmarks/{name}"], cwd=root)
        (Path(directory) / name).write_bytes(fixture)
        for round_index in range(ROUNDS):
            rng.shuffle(cases)
            for engine, scenario in cases:
                result = run_benchmark_worker(script, directory, engine, scenario)
                record["runs"].append({"round": round_index + 1, **result})
                print(f"{round_index + 1}  {engine:30} {scenario:8} {median(result['wall_ns']) / 1e6:.3f} ms",
                      flush=True)
                args.output.write_text(json.dumps(record, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker-case", nargs=2, help=argparse.SUPPRESS)
    parser.add_argument("--wheel", type=Path, help="Published Licanius 0.3.0 macOS ARM64 wheel")
    parser.add_argument("--output", type=Path, help="Destination for raw JSON")
    parser.add_argument("--cpu", default=platform.processor(), help="CPU model to record")
    args = parser.parse_args()
    if args.worker_case:
        print(json.dumps(run_case(*args.worker_case)))
        return
    if not args.wheel or not args.output:
        parser.error("--wheel and --output are required")
    run_matrix(args)


if __name__ == "__main__":
    main()
