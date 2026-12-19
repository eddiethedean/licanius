#!/usr/bin/env python3
"""Compare an installed Licanius wheel with JavaScript validators on prepared records and Arrow."""

try:
    from benchmarks._legacy_routes import legacy
except ImportError:  # Run as a script from the benchmarks directory.
    from _legacy_routes import legacy
import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from itertools import islice
import json
import os
from pathlib import Path
import platform
import random
import statistics
import subprocess
import sys
import tempfile
import time
from typing import Annotated

from run_phase_02 import command_version, cpu_model, file_sha256
from run_phase_03 import NATIVE_MODULE_FILES, check_artifact


HERE = Path(__file__).resolve().parent
NODE = HERE / "cross_language"
SEED = 20261202
FIRST_SPARSE_ROW = 17
SPARSE_INTERVAL = 997
U64_MINIMUM = 2**53 + 1
ENGINES = {
    "rows": ("licanius", "ajv", "typia", "zod"),
    "arrow": ("licanius", "arrow-js", "node-polars", "duckdb-wasm", "frictionless"),
    "arrow-u64": ("licanius", "arrow-js", "node-polars", "duckdb-wasm"),
}
PROTOTYPE_ENGINES = {"node-licanius-prepared", "node-licanius-ipc", "node-licanius-table"}
DEFAULT_CASES = (
    "rows:100000:valid:100", "rows:100000:sparse:100", "rows:100000:dense:0",
    "rows:100000:dense:100", "arrow:100000:valid:100", "arrow:1000000:valid:100",
    "arrow:5000000:valid:100", "arrow:1000000:sparse:100", "arrow:1000000:dense:0",
    "arrow:1000000:dense:100", "arrow-u64:1000000:sparse:100",
)


@dataclass(frozen=True)
class Case:
    layout: str
    rows: int
    distribution: str
    cap: int

    @classmethod
    def parse(cls, value):
        try:
            layout, rows, distribution, cap = value.split(":")
            if layout in ENGINES and distribution in {"valid", "sparse", "dense"}:
                if 0 <= int(rows) <= 5_000_000 and 0 <= int(cap) <= 1000:
                    return cls(layout, int(rows), distribution, int(cap))
        except ValueError:
            pass
        raise argparse.ArgumentTypeError(f"invalid case {value!r}; expected LAYOUT:ROWS:DISTRIBUTION:CAP")

    @property
    def minimum(self):
        return U64_MINIMUM if self.layout == "arrow-u64" else 1

    @property
    def fixture_name(self):
        return f"{self.layout}-{self.rows}-{self.distribution}"

    def __str__(self):
        return f"{self.layout}:{self.rows}:{self.distribution}:{self.cap}"


def write_fixture(case, directory):
    def values(index):
        bad = case.distribution == "dense" or (
            case.distribution == "sparse" and index % SPARSE_INTERVAL == FIRST_SPARSE_ROW
        )
        row_id = case.minimum - 1 if bad else case.minimum + index
        active = index % 2 == 0
        score = (-1.5 if active else 100.5) if bad else index % 100 + 0.5
        return row_id, score, active

    if case.layout == "rows":
        path = directory / f"{case.fixture_name}.json"
        with path.open("w", encoding="utf-8") as output:
            output.write("[")
            for index in range(case.rows):
                row_id, score, active = values(index)
                if index:
                    output.write(",")
                output.write(json.dumps({"id": row_id, "score": score, "active": active}, separators=(",", ":")))
            output.write("]")
        return path

    import pyarrow as pa

    path = directory / f"{case.fixture_name}.arrow"
    id_type = pa.uint64() if case.layout == "arrow-u64" else pa.uint32()
    schema = pa.schema([("id", id_type), ("score", pa.float64()), ("active", pa.bool_())])
    batch_size = 262144
    with pa.ipc.new_stream(str(path), schema) as writer:
        for start in range(0, case.rows, batch_size):
            ids, scores, active_flags = [], [], []
            for index in range(start, min(start + batch_size, case.rows)):
                row_id, score, active = values(index)
                ids.append(row_id)
                scores.append(score)
                active_flags.append(active)
            writer.write_batch(pa.record_batch([ids, scores, active_flags], schema=schema))
    return path


def oracle(case):
    if case.distribution == "valid":
        return range(0)
    if case.distribution == "dense":
        return range(case.rows)
    return range(FIRST_SPARSE_ROW, case.rows, SPARSE_INTERVAL)


def expected_details(failures):
    for row in failures:
        yield [row, 0, "lower_bound"]
        yield [row, 1, "upper_bound" if row % 2 else "lower_bound"]


def verify(case, engine, result):
    failures = oracle(case)
    expected_count = 2 * len(failures)
    actual = result["details"]
    valid = result["valid"]
    if engine == "frictionless":
        # The library exposes per-field samples and does not expose the uncapped count.
        if result["count"] is not None or len(actual) > min(case.cap, expected_count):
            raise ValueError(f"unexpected sampled report for {case}: {result}")
        if bool(actual) != bool(failures) or len({tuple(item) for item in actual}) != len(actual):
            raise ValueError(f"missing or duplicate sampled finding for {case}: {result}")
        for row, field, code in actual:
            upper = field == 1 and row % 2
            if row not in failures or field not in (0, 1) or code != ("upper_bound" if upper else "lower_bound"):
                raise ValueError(f"unexpected sampled finding for {case}: {(row, field, code)}")
    else:
        expected = list(islice(expected_details(failures), case.cap))
        if result["count"] != expected_count or actual != expected:
            raise ValueError(f"{engine} disagreed with the exact count or ordered prefix for {case}: {result}")
    if valid != (expected_count == 0):
        raise ValueError(f"{engine} disagreed with validity for {case}: {result}")


def licanius_worker(args):
    site = args.site.resolve()
    sys.path.insert(0, str(site))
    import licanius
    from licanius import Ge, Range, UInt32, UInt64, ValidationModel
    from licanius import _native

    package = site / "licanius"
    for module, files in ((licanius, ("__init__.py",)), (_native, NATIVE_MODULE_FILES)):
        if Path(module.__file__).resolve() not in {package / name for name in files}:
            raise RuntimeError(f"expected {module.__name__} in {package}, loaded from {module.__file__}")

    case = args.case[0]
    id_type = UInt64 if case.layout == "arrow-u64" else UInt32

    class Record(ValidationModel):
        id: Annotated[id_type, Ge(case.minimum)]
        score: Annotated[float, Range(0.0, 100.0)]
        active: bool

    schema = Record.compile()
    if case.layout == "rows":
        with args.fixture.open(encoding="utf-8") as data:
            records = json.load(data)
        validate = legacy(schema).validate_rows
    else:
        import numpy as np
        import pyarrow as pa

        source = pa.memory_map(str(args.fixture), "r")
        buffer = source.read_buffer(source.size())
        np.frombuffer(buffer, dtype=np.uint8)[::4096].sum()
        source.seek(0)
        records = pa.ipc.open_stream(source).read_all()
        validate = legacy(schema).validate_many

    for _ in range(args.warmups):
        validate(records, max_errors=case.cap)
    print(json.dumps({"phase": "ready"}), flush=True)
    if sys.stdin.readline().strip() != "START":
        raise RuntimeError("missing start signal")
    times, outputs = [], []
    for _ in range(args.repetitions):
        start = time.perf_counter_ns()
        report = validate(records, max_errors=case.cap)
        times.append(time.perf_counter_ns() - start)
        if report.rows_examined != case.rows or report.truncated != (report.error_count > case.cap):
            raise ValueError("inconsistent Licanius report")
        outputs.append({
            "valid": report.valid,
            "count": report.error_count,
            "details": [[error.row, error.field_index, error.code] for error in report.errors],
            "managed_bytes": report.managed_bytes,
            "effective_workers": report.effective_workers,
        })
    print(json.dumps({"phase": "result", "timings_ns": times, "outputs": outputs}), flush=True)


def run_worker(command, interval, env):
    import psutil

    with tempfile.TemporaryFile(mode="w+t") as stderr, ThreadPoolExecutor(1) as executor:
        with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=stderr, text=True, env=env) as worker:
            try:
                ready_line = executor.submit(worker.stdout.readline).result(timeout=180)
                ready = json.loads(ready_line) if ready_line else {}
                if ready.get("phase") != "ready":
                    raise RuntimeError(f"unexpected readiness record {ready_line!r}")
                process = psutil.Process(worker.pid)
                baseline = peak = process.memory_info().rss
                worker.stdin.write("START\n")
                worker.stdin.flush()
                end = time.monotonic() + 180
                future = executor.submit(worker.stdout.readline)
                samples = 1
                while not future.done():
                    if time.monotonic() >= end:
                        raise TimeoutError("worker did not complete")
                    try:
                        peak = max(peak, process.memory_info().rss)
                        samples += 1
                    except psutil.NoSuchProcess:
                        break
                    time.sleep(interval)
                line = future.result(timeout=1)
                if not line or worker.wait(timeout=10):
                    raise RuntimeError("worker did not return a successful result")
                result = json.loads(line)
                if result.pop("phase", None) != "result":
                    raise RuntimeError(f"unexpected result {result!r}")
                if "node_package_versions" in ready:
                    result["node_package_versions"] = ready["node_package_versions"]
                result["rss"] = {"baseline_bytes": baseline, "peak_bytes": peak, "samples": samples}
                return result
            except Exception as error:
                if worker.poll() is None:
                    worker.kill()
                worker.wait()
                stderr.seek(0)
                raise RuntimeError(f"{error}\n{stderr.read()}".rstrip()) from error


def worker_command(args, case, engine, fixture, warmups, repetitions):
    if engine == "licanius":
        return [sys.executable, __file__, "--worker", "--site", str(args.site), "--fixture", str(fixture),
                "--case", str(case), "--warmups", str(warmups), "--repetitions", str(repetitions)]
    settings = {"engine": engine, "layout": case.layout, "cap": case.cap, "rows": case.rows,
                "minimum": str(case.minimum), "fixture": str(fixture),
                "warmups": warmups, "repetitions": repetitions}
    if engine in PROTOTYPE_ENGINES:
        settings["prototypeAddon"] = str(args.node_prototype.resolve())
    return [args.node, str(NODE / "peers.mjs"), json.dumps(settings)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site", type=Path, required=True, help="directory containing the installed wheel")
    parser.add_argument("--wheel", type=Path, help="the exact wheel used to populate --site")
    parser.add_argument("--node", default="node")
    parser.add_argument("--node-prototype", type=Path, help="optional compiled Node-API .node addon")
    parser.add_argument("--case", type=Case.parse, action="append", metavar="LAYOUT:ROWS:DISTRIBUTION:CAP")
    available_engines = set().union(*ENGINES.values(), PROTOTYPE_ENGINES)
    parser.add_argument("--engine", action="append", choices=sorted(available_engines))
    parser.add_argument("--processes", type=int, default=3)
    parser.add_argument("--warmups", type=int, default=2)
    parser.add_argument("--repetitions", type=int, default=5)
    parser.add_argument("--rss-interval-ms", type=float, default=1.0)
    parser.add_argument("--output", type=Path, default=HERE / "results" / "cross-language.json")
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--fixture", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.processes < 1 or args.repetitions < 1 or args.warmups < 0 or args.rss_interval_ms <= 0:
        parser.error("use positive process, repetition and interval values and nonnegative warmups")
    if args.worker:
        licanius_worker(args)
        return
    if args.wheel is None:
        parser.error("--wheel is required")
    if args.node_prototype is None and PROTOTYPE_ENGINES.intersection(args.engine or ()):
        parser.error("Node Licanius engines require --node-prototype")
    if args.node_prototype is not None and not args.node_prototype.is_file():
        parser.error("--node-prototype must point to a compiled addon")
    import numpy as np
    import psutil
    import pyarrow as pa

    cases = args.case or [Case.parse(value) for value in DEFAULT_CASES]
    if len(cases) != len(set(cases)):
        parser.error("cases must be unique")
    default_engines = available_engines if args.node_prototype else available_engines - PROTOTYPE_ENGINES
    engines = set(args.engine or default_engines) | {"licanius"}
    jobs, skipped = [], []
    for case in cases:
        compatible = set(ENGINES[case.layout])
        if case.layout != "rows" and args.node_prototype:
            compatible.update(PROTOTYPE_ENGINES)
        for engine in sorted(engines & compatible):
            if engine == "frictionless" and not case.cap:
                skipped.append({"case": str(case), "engine": engine, "reason": "no exact count at cap zero"})
                continue
            jobs.append((case, engine))
        for engine in sorted(engines - compatible):
            if args.engine:
                skipped.append({"case": str(case), "engine": engine, "reason": "unsupported layout"})

    lockfile = NODE / "package-lock.json"
    payload = {
        "evidence_status": "synthetic research comparison using an installed release-profile wheel",
        "source_commit": command_version(["git", "rev-parse", "HEAD"]),
        "artifact": check_artifact(args.site, args.wheel),
        "harness_files_sha256": {path.name: file_sha256(path) for path in (
            Path(__file__), NODE / "peers.mjs", NODE / "typia.ts", NODE / "tsconfig.json", lockfile,
        )},
        "environment": {"platform": platform.platform(), "cpu": cpu_model(), "ram_bytes": psutil.virtual_memory().total,
                        "logical_cpus": psutil.cpu_count(), "python": platform.python_version(),
                        "node": command_version([args.node, "--version"]), "pyarrow": pa.__version__,
                        "numpy": np.__version__, "psutil": psutil.__version__,
                        "rustc": command_version(["rustc", "--version"]), "maturin": command_version(["maturin", "--version"]),
                        "load_start": os.getloadavg() if hasattr(os, "getloadavg") else None},
        "node_package_versions": {},
        "configuration": {"seed": SEED, "processes": args.processes, "warmups": args.warmups,
                          "repetitions": args.repetitions, "rss_interval_ms": args.rss_interval_ms,
                          "licanius_workers": 1, "polars_max_threads": 1, "duckdb_threads": 1},
        "fixtures": {}, "skipped": skipped, "timing_runs": [], "rss_runs": [], "summary": [],
    }
    if args.node_prototype:
        source = NODE / "node_prototype"
        payload["prototype_artifact"] = {
            "filename": args.node_prototype.name,
            "sha256": file_sha256(args.node_prototype),
            "source_hashes": {name: file_sha256(source / name) for name in (
                "Cargo.toml", "Cargo.lock", "build.rs", "src/lib.rs", "prototype.mjs",
            )},
        }
    rng = random.Random(SEED)
    env = {**os.environ, "POLARS_MAX_THREADS": "1", "OMP_NUM_THREADS": "1", "PYTHONHASHSEED": "0"}
    args.output.parent.mkdir(parents=True, exist_ok=True)

    def write_evidence():
        temporary = args.output.with_suffix(".tmp")
        temporary.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        temporary.replace(args.output)

    with tempfile.TemporaryDirectory(prefix="licanius-cross-language-") as directory:
        paths = {}
        for case in cases:
            if case.fixture_name not in paths:
                path = write_fixture(case, Path(directory))
                paths[case.fixture_name] = path
                payload["fixtures"][case.fixture_name] = {"bytes": path.stat().st_size, "sha256": file_sha256(path)}
        for index in range(args.processes + 1):
            memory_run = index == args.processes
            order = jobs.copy()
            rng.shuffle(order)
            for case, engine in order:
                warmups, repetitions = (0, 1) if memory_run else (args.warmups, args.repetitions)
                command = worker_command(args, case, engine, paths[case.fixture_name], warmups, repetitions)
                try:
                    record = run_worker(command, args.rss_interval_ms / 1000, env)
                except RuntimeError as error:
                    raise RuntimeError(f"{case} / {engine}: {error}") from error
                if engine != "licanius":
                    versions = record.pop("node_package_versions", None)
                    if not versions:
                        raise ValueError(f"{engine} did not report its resolved package versions")
                    previous = payload["node_package_versions"].setdefault(engine, versions)
                    if previous != versions:
                        raise ValueError(f"{engine} changed package versions during the run: {previous} vs {versions}")
                outputs = record.pop("outputs")
                if len(outputs) != repetitions or len(record["timings_ns"]) != repetitions:
                    raise ValueError(f"inconsistent repetition count for {case} / {engine}")
                for output in outputs:
                    verify(case, engine, output)
                record.update(case=str(case), engine=engine, fresh_process=index, verification=outputs[-1],
                              reporting="sample-only" if engine == "frictionless" else "exact")
                payload["rss_runs" if memory_run else "timing_runs"].append(record)
                elapsed = statistics.median(record["timings_ns"]) / 1e6
                print(f"{'RSS' if memory_run else index + 1} {case} {engine} {elapsed:.3f} ms", flush=True)
            write_evidence()

    for case, engine in jobs:
        runs = [run for run in payload["timing_runs"] if run["case"] == str(case) and run["engine"] == engine]
        times = [elapsed for run in runs for elapsed in run["timings_ns"]]
        payload["summary"].append({"case": str(case), "engine": engine, "reporting": runs[0]["reporting"],
                                   "median_ns": statistics.median(statistics.median(run["timings_ns"]) for run in runs),
                                   "min_ns": min(times), "max_ns": max(times)})
    payload["environment"]["load_end"] = os.getloadavg() if hasattr(os, "getloadavg") else None
    write_evidence()
    print(f"Wrote {args.output}", flush=True)


if __name__ == "__main__":
    main()
