"""Check multicore alternatives for the Licanius 0.3.0 Arrow peer workload."""

try:
    from benchmarks._legacy_routes import legacy
except ImportError:  # Run as a script from the benchmarks directory.
    from _legacy_routes import legacy
import argparse
from concurrent.futures import ThreadPoolExecutor
import gc
import hashlib
from importlib.metadata import distribution, version
import json
import os
from pathlib import Path
import platform
from random import Random
from statistics import median
import subprocess
import sys
import tempfile
import time
from zipfile import ZipFile

FIELDS = ("employee_id", "age", "salary")
LIMITS = ((1, 1_000_000_000), (18, 120), (0.0, 1_000_000_000.0))
CASES = {"valid": 5_000_000, "sparse": 1_000_000}
ENGINES = (
    "licanius-direct", "polars-direct", "proofframe-partitions", "proofframe-external",
    "pandera-polars", "pandera-polars-slices", "pyarrow-acero",
)
NATIVE_POLARS_POOL = {"polars-direct", "pandera-polars"}
RELEASE_COMMIT = "f7aa406ac18495cec4960e126af5653018facd78"
RELEASE_WHEEL_SHA256 = "0efe9daeb0524bdaf23f92d4046de5931b6aebf495097ca24037376b6bf8bbe9"
CAP = 100
PARTITIONS = 4
ROUNDS = 3
SAMPLES = 5
WARMUPS = 2


def verify_installed_wheel(path):
    sha256 = hashlib.sha256(path.read_bytes()).hexdigest()
    if sha256 != RELEASE_WHEEL_SHA256:
        raise ValueError("Expected the published Licanius 0.3.0 macOS ARM64 wheel")
    installed = distribution("licanius")
    with ZipFile(path) as wheel:
        package_files = [name for name in wheel.namelist() if name.startswith("licanius/")]
        for name in package_files:
            if Path(installed.locate_file(name)).read_bytes() != wheel.read(name):
                raise ValueError(f"Installed Licanius differs from the release wheel at {name}")
    return {"filename": path.name, "sha256": sha256}


def run_benchmark_worker(script, fixture_directory, *case, **env_overrides):
    env = dict(os.environ, **env_overrides)
    env["PYTHONPATH"] = os.pathsep.join((str(fixture_directory), str(script.parent)))
    env["PYTHONHASHSEED"] = "0"
    # Skip Python's automatic insertion of the checkout script directory.
    command = [sys.executable, "-P", str(script), "--worker-case", *case]
    return json.loads(subprocess.check_output(command, env=env, timeout=80))


def slices(table):
    offsets = [i * len(table) // PARTITIONS for i in range(PARTITIONS + 1)]
    return [(start, table.slice(start, stop - start)) for start, stop in zip(offsets, offsets[1:])]


def acero_partitioned_input(table):
    import pyarrow as pa

    batches = [batch for _, part in slices(table) for batch in part.to_batches()]
    partitioned = pa.Table.from_batches(batches, schema=table.schema)
    if partitioned.num_rows != table.num_rows:
        raise RuntimeError("Acero input partitioning changed the row count")
    return partitioned


def run_case(engine, workers, pattern):
    import licanius
    from pandera.errors import SchemaError
    import pandera.polars as pn
    import polars as pl
    import proofframe as pf
    import pyarrow as pa
    import pyarrow.acero as ac
    import pyarrow.compute as pc

    from run_phase_02 import polars_count
    from run_phase_03 import arrow_input, build_licanius_model, report_verifier

    rows = CASES[pattern]
    pa.set_cpu_count(workers if engine == "pyarrow-acero" else 1)
    pa.set_io_thread_count(1)
    types = (pa.uint64(), pa.uint8(), pa.float64())
    arrow_schema = pa.schema(zip(FIELDS, types))

    def build_pandera_schema():
        return pn.DataFrameSchema(
            {
                name: pn.Column(dtype, pn.Check.in_range(*limits))
                for name, dtype, limits in zip(FIELDS, (pl.UInt64, pl.UInt8, pl.Float64), LIMITS)
            },
            strict=True, ordered=True,
        )

    # Warm backend registration serially and reuse a separate schema per shard.
    pandera_schemas = [build_pandera_schema() for _ in range(PARTITIONS)]
    licanius_schema = build_licanius_model(licanius, with_active=False)
    assert pl.thread_pool_size() == (workers if engine in NATIVE_POLARS_POOL else 1)
    proof = {
        "version": "proofframe.contract.v2",
        "columns": {
            name: {"type": dtype, "required": True, "not_null": True, "min": lower, "max": upper}
            for name, dtype, (lower, upper) in zip(FIELDS, ("uint64", "uint8", "float64"), LIMITS)
        },
    }
    proof["columns"]["salary"]["nan"] = "reject"

    def proof_check(table, _index):
        return pf.check(table, proof, threads=1, max_samples=CAP)

    def pandera_check(table, index):
        try:
            frame = pl.from_arrow(table, rechunk=False)
            validated = pandera_schemas[index].validate(frame)
            assert validated.shape == frame.shape and validated.schema == frame.schema
            return 0
        except SchemaError as exc:
            return len(exc.failure_cases)

    def map_parts(check, parts):
        tables = [part for _, part in parts]
        indices = range(len(tables))
        if workers == 1:
            return [check(part, index) for part, index in zip(tables, indices)]
        with ThreadPoolExecutor(max_workers=workers) as executor:
            return list(executor.map(check, tables, indices))

    def run_proof_partitions(table):
        return pf.check_partitions(
            [part for _, part in slices(table)], proof, threads=workers, max_samples=CAP
        )

    def run_proof_external(table):
        parts = slices(table)
        results = map_parts(proof_check, parts)
        findings = []
        for (offset, _), result in zip(parts, results):
            for finding in result["findings"][:CAP - len(findings)]:
                findings.append({**finding, "row": finding["row"] + offset})
        return {
            "rows": sum(result["rows"] for result in results),
            "valid": all(result["valid"] for result in results),
            "violation_count": sum(result["violation_count"] for result in results),
            "findings": findings,
        }

    def run_pandera_external(table):
        return sum(map_parts(pandera_check, slices(table)))

    expressions = []
    for name, (lower, upper) in zip(FIELDS, LIMITS):
        field = pc.field(name)
        bad = pc.or_kleene(field < lower, field > upper)
        if name == "salary":
            bad = pc.or_kleene(bad, ~pc.is_finite(field))
        expressions.append(pc.or_kleene(field.is_null(), bad).cast(pa.uint64()))
    project = ac.ProjectNodeOptions(expressions, list(FIELDS))
    aggregate = ac.AggregateNodeOptions([(name, "sum", None, name) for name in FIELDS])

    def run_acero(table):
        assert table.schema == arrow_schema
        partitioned = acero_partitioned_input(table)
        plan = ac.Declaration.from_sequence([
            ac.Declaration("table_source", ac.TableSourceNodeOptions(partitioned)),
            ac.Declaration("project", project),
            ac.Declaration("aggregate", aggregate),
        ])
        reduced = plan.to_table(use_threads=True)
        return sum((reduced[name][0].as_py() or 0) for name in FIELDS)

    validate = {
        "licanius-direct": lambda table: legacy(licanius_schema).validate_many(table, workers=workers, max_errors=CAP),
        "polars-direct": lambda table: polars_count(pl.from_arrow(table, rechunk=False)),
        "proofframe-partitions": run_proof_partitions,
        "proofframe-external": run_proof_external,
        "pandera-polars": lambda table: pandera_check(table, 0),
        "pandera-polars-slices": run_pandera_external,
        "pyarrow-acero": run_acero,
    }[engine]

    def verify(result, n, count, detail_rows):
        if isinstance(result, int):
            assert result == count, (engine, count, result)
            return
        assert result["rows"] == n and result["valid"] == (count == 0)
        assert result["violation_count"] == count and len(result["findings"]) == min(count, CAP)
        assert [finding["row"] for finding in result["findings"]] == detail_rows

    if engine == "pyarrow-acero":
        for salary, expected in [(0.0, 0), (1e9, 0), (-1.0, 1), (None, 1), (float("nan"), 1), (float("inf"), 1)]:
            probe = pa.Table.from_arrays(
                [pa.array([value], dtype) for value, dtype in zip((1, 18, salary), types)],
                schema=arrow_schema,
            )
            assert validate(probe) == expected

    arrays, mask, groups, prefix = arrow_input(rows, pattern)
    table = pa.Table.from_arrays(
        [pa.array(array, dtype, mask=mask if i == 2 else None) for i, (array, dtype) in enumerate(zip(arrays, types))],
        schema=arrow_schema,
    )
    if engine.startswith("pandera-"):
        probe = pa.Table.from_arrays(
            [pa.array([value], dtype) for value, dtype in zip((1, 18, 0.0), types)],
            schema=arrow_schema,
        )
        for index in range(PARTITIONS):
            assert pandera_check(probe, index) == 0
    verify_licanius = report_verifier(rows, groups, prefix, CAP, FIELDS, False)
    count = sum(groups.values())
    detail_rows = [row for row, _, _ in prefix[:CAP]]
    samples = []
    cpu_samples = []
    for index in range(WARMUPS + SAMPLES):
        gc.collect()
        cpu_start = time.process_time_ns()
        start = time.perf_counter_ns()
        result = validate(table)
        elapsed = time.perf_counter_ns() - start
        cpu_elapsed = time.process_time_ns() - cpu_start
        if engine == "licanius-direct":
            assert verify_licanius(result)["effective_workers"] == workers
        else:
            verify(result, rows, count, detail_rows)
        del result
        if index >= WARMUPS:
            samples.append(elapsed)
            cpu_samples.append(cpu_elapsed)
    return {
        "engine": engine, "workers": workers, "pattern": pattern, "rows": rows,
        "verified_invalid_cells": count, "wall_ns": samples, "cpu_ns": cpu_samples,
    }


def run_matrix(output, wheel_path, cpu):
    script = Path(__file__).resolve()
    root = script.parents[1]
    result = {
        "tag_commit": RELEASE_COMMIT,
        "versions": {
            name: version(name) for name in ("licanius", "polars", "pyarrow", "pandera", "proofframe", "numpy", "psutil")
        },
        "cpu": cpu,
        "platform": platform.platform(),
        "python": platform.python_version(),
        "wheel": verify_installed_wheel(wheel_path),
        "warmups": WARMUPS,
        "samples": SAMPLES,
        "runs": [],
    }
    cases = [(engine, workers, pattern) for engine in ENGINES for workers in (1, 4) for pattern in CASES]
    rng = Random(371114)
    with tempfile.TemporaryDirectory(prefix="parallel-arrow-") as directory:
        for name in ("run_phase_02.py", "run_phase_03.py"):
            source = subprocess.check_output(
                ["git", "show", f"{RELEASE_COMMIT}:benchmarks/{name}"], cwd=root
            )
            (Path(directory) / name).write_bytes(source)
        for index in range(ROUNDS):
            rng.shuffle(cases)
            for engine, workers, pattern in cases:
                run = run_benchmark_worker(
                    script, directory, engine, str(workers), pattern,
                    POLARS_MAX_THREADS=str(workers) if engine in NATIVE_POLARS_POOL else "1",
                )
                result["runs"].append({"round": index + 1, **run})
                print(
                    f"{index + 1}  {engine:23} {workers} {pattern:6}  "
                    f"{median(run['wall_ns']) / 1e6:.3f} ms",
                    flush=True,
                )
                output.write_text(json.dumps(result, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker-case", nargs=3, help=argparse.SUPPRESS)
    parser.add_argument("--wheel", type=Path, help="Published Licanius 0.3.0 macOS ARM64 wheel")
    parser.add_argument("--output", type=Path, help="Destination for raw JSON")
    parser.add_argument("--cpu", default=platform.processor(), help="CPU model to record")
    args = parser.parse_args()
    if args.worker_case:
        engine, workers, pattern = args.worker_case
        print(json.dumps(run_case(engine, int(workers), pattern)))
        return
    if not args.wheel or not args.output:
        parser.error("--wheel and --output are required")
    run_matrix(args.output, args.wheel, args.cpu)


if __name__ == "__main__":
    main()
