#!/usr/bin/env python3
"""Installed-wheel Phase 0.6 JSON latency and externally sampled RSS runner."""

from __future__ import annotations

try:
    from benchmarks._legacy_routes import legacy
except ImportError:  # Run as a script from the benchmarks directory.
    from _legacy_routes import legacy
import argparse
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import tempfile
from threading import Event, Thread
import time
from typing import Annotated

ID_BASE = 9_007_199_254_740_993
ORDER_FIELDS = ("order_id", "quantity", "expedited")
ENGINES = ("native", "python_json_rows")


@dataclass(frozen=True)
class InstalledWheel:
    site: Path
    wheel: Path
    wheel_hash: str
    verified_files: frozenset[Path]


def build_payload(
    path: Path,
    *,
    rows: int,
    bad_every: int,
    quantity_text_every: int,
    text_heavy: bool,
) -> tuple[int, str]:
    digest = hashlib.sha256()
    total_bytes = 0

    def write(file, data: bytes) -> None:
        nonlocal total_bytes
        file.write(data)
        digest.update(data)
        total_bytes += len(data)

    with path.open("wb") as file:
        write(file, b"[")
        for index in range(rows):
            if index:
                write(file, b",")
            invalid = bad_every > 0 and (index + 1) % bad_every == 0
            quantity = b"0" if invalid else b"3"
            if quantity_text_every > 0 and index % quantity_text_every == 0:
                quantity = b'"' + quantity + b'"'
            boolean = b"false" if index % 2 == 0 else b"true"
            item = (
                b'{"order_id":'
                + str(ID_BASE + index).encode("ascii")
                + b',"quantity":'
                + quantity
                + b',"expedited":'
                + boolean
            )
            if text_heavy:
                note = (
                    b'"leave at reception"'
                    if index % 2 == 0
                    else b'"caf\\u00e9 \\ud83d\\udce6"'
                )
                item += b',"note":' + note
            item += b"}"
            write(file, item)
        write(file, b"]")
    return total_bytes, digest.hexdigest()


def compile_schema(text_heavy: bool):
    import licanius as lc

    declarations = {
        "order_id": lc.UInt64,
        "quantity": Annotated[lc.UInt16, lc.Ge(1)],
        "expedited": lc.Bool,
    }
    if text_heavy:
        declarations["note"] = str
    model = type(
        "OrderBenchmark",
        (lc.ValidationModel,),
        {"__module__": __name__, "__annotations__": declarations},
    )
    return model.compile()


def expected_result(args):
    field_index = ORDER_FIELDS.index("quantity")
    if args.text_heavy:
        field_index = 1

    error_count = 0
    expected_prefix = []
    for row in range(args.rows):
        invalid = args.bad_every > 0 and (row + 1) % args.bad_every == 0
        text_quantity = (
            args.quantity_text_every > 0 and row % args.quantity_text_every == 0
        )
        if args.mode == "strict" and text_quantity:
            code = "type_mismatch"
        elif invalid:
            code = "lower_bound"
        else:
            continue
        error_count += 1
        if len(expected_prefix) < args.max_errors:
            expected_prefix.append((row, field_index, "quantity", code))

    return error_count, expected_prefix


def check_report(args, report, expected, *, check_prefix=False):
    error_count, expected_prefix = expected
    if report.rows_examined != args.rows or report.error_count != error_count:
        raise RuntimeError("row or finding count differs from the oracle")
    if len(report.errors) != len(expected_prefix) or report.truncated != (error_count > len(expected_prefix)):
        raise RuntimeError("report retention differs from the oracle")
    if not check_prefix:
        return
    actual_prefix = [
        (issue.row, issue.field_index, issue.field, issue.code)
        for issue in report.errors
    ]
    if actual_prefix != expected_prefix:
        raise RuntimeError("the ordered diagnostic prefix differs from the oracle")


def python_object_graph_bytes(root) -> int:
    """Estimate retained Python objects in a JSON tree or normalized output."""
    pending = [root]
    seen = set()
    total = 0
    while pending:
        value = pending.pop()
        identity = id(value)
        if identity in seen:
            continue
        seen.add(identity)
        total += sys.getsizeof(value)
        if isinstance(value, dict):
            for key, item in value.items():
                pending.append(key)
                pending.append(item)
        elif isinstance(value, (list, tuple, set, frozenset)):
            pending.extend(value)
    return total


def verify_output(output, args, error_count: int) -> None:
    if error_count:
        if output is not None:
            raise RuntimeError("invalid input returned normalized rows")
        return None
    if output is None or len(output) != args.rows:
        raise RuntimeError("normalized output length differs from the input")
    for index, row in enumerate(output):
        if type(row["order_id"]) is not int or row["order_id"] != ID_BASE + index:
            raise RuntimeError("normalized order_id differs from the input")
        if type(row["quantity"]) is not int or row["quantity"] != 3:
            raise RuntimeError("normalized quantity differs from the oracle")
        if row["expedited"] is not (index % 2 == 1):
            raise RuntimeError("normalized Boolean differs from the oracle")
        if args.text_heavy:
            expected_note = "leave at reception" if index % 2 == 0 else "café 📦"
            if row["note"] != expected_note:
                raise RuntimeError("normalized text differs from the oracle")


def installed_worker(args) -> int:
    import licanius

    payload = Path(args.input).read_bytes()
    schema = compile_schema(args.text_heavy)
    package_file = str(Path(licanius.__file__).resolve())
    if __package__:
        from .benchmark_wheels import licanius_native_module
    else:
        from benchmark_wheels import licanius_native_module

    extension_file = str(Path(licanius_native_module("json").__file__).resolve())
    resource = None
    if args.measure_rss and sys.platform in {"linux", "darwin"}:
        import resource

    print(
        json.dumps(
            {
                "ready": True,
                "package_file": package_file,
                "extension_file": extension_file,
            }
        ),
        flush=True,
    )

    def call():
        if args.engine == "native":
            if args.mode == "output":
                return legacy(schema).coerce_json(payload, max_errors=args.max_errors)
            return legacy(schema).validate_json(
                payload,
                max_errors=args.max_errors,
                coerce=args.mode == "coerce",
            )

        decoded = json.loads(payload)
        if args.mode == "output":
            return legacy(schema).coerce_rows(decoded, max_errors=args.max_errors)
        return legacy(schema).validate_rows(
            decoded,
            max_errors=args.max_errors,
            coerce=args.mode == "coerce",
        )

    def unpack(result):
        return result if args.mode == "output" else (result, None)

    if sys.stdin.readline().strip() != "start":
        raise RuntimeError("benchmark worker did not receive a start signal")

    if args.measure_rss:
        report, output = unpack(call())
        high_water_bytes = None
        if resource is not None:
            # getrusage reports KiB on Linux and bytes on macOS.
            scale = 1024 if sys.platform == "linux" else 1
            high_water_bytes = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * scale
        print("sample_complete", flush=True)
        # Keep the returned output alive until the parent records the final sample.
        if sys.stdin.readline().strip() != "verify":
            raise RuntimeError("RSS worker did not receive a verification signal")
        expected = expected_result(args)
        check_report(args, report, expected, check_prefix=True)
        if args.mode == "output":
            verify_output(output, args, expected[0])
        output_bytes = python_object_graph_bytes(output) if output is not None else None
        del output
        decoded_bytes = (
            python_object_graph_bytes(json.loads(payload))
            if args.engine == "python_json_rows"
            else 0
        )
        print(json.dumps({
            "process_high_water_bytes": high_water_bytes,
            "decoded_python_object_bytes": decoded_bytes,
            "normalized_python_object_bytes": output_bytes,
            "extension_file": extension_file,
        }), flush=True)
        return 0

    expected = expected_result(args)
    report, output = unpack(call())
    check_report(args, report, expected, check_prefix=True)
    if args.mode == "output":
        verify_output(output, args, expected[0])
    del report, output
    for _ in range(args.warmups):
        call()

    timings = []
    for _ in range(args.calls):
        started = time.perf_counter_ns()
        result = call()
        timings.append(time.perf_counter_ns() - started)
        report, output = unpack(result)
        check_report(args, report, expected)
        if args.mode == "output":
            if (output is None) != (expected[0] != 0) or (
                output is not None and len(output) != args.rows
            ):
                raise RuntimeError("output shape differs from the oracle")
        del result, output

    result_data = {
        "timings_ns": timings,
        "median_ns": statistics.median(timings),
        "input_bytes": len(payload),
        "rows_examined": report.rows_examined,
        "error_count": report.error_count,
        "retained_errors": len(report.errors),
        "managed_bytes": report.managed_bytes,
        "managed_capacities": dict(report.capacities),
        "package_file": package_file,
        "extension_file": extension_file,
        "rows_per_second": (
            report.rows_examined / (statistics.median(timings) / 1e9)
            if statistics.median(timings)
            else None
        ),
        "input_bytes_per_second": (
            len(payload) / (statistics.median(timings) / 1e9)
            if statistics.median(timings)
            else None
        ),
    }
    print(json.dumps(result_data), flush=True)
    return 0


def run_worker(args, artifact: InstalledWheel, input_path: Path, engine: str, psutil, *, measure_rss=False):
    site = artifact.site
    command = [
        sys.executable,
        str(Path(__file__).resolve()),
        "--worker",
        "--site",
        str(site),
        "--wheel",
        str(artifact.wheel),
        "--output",
        args.output,
        "--input",
        str(input_path),
        "--engine",
        engine,
        "--rows",
        str(args.rows),
        "--bad-every",
        str(args.bad_every),
        "--quantity-text-every",
        str(args.quantity_text_every),
        "--max-errors",
        str(args.max_errors),
        "--mode",
        args.mode,
        "--warmups",
        str(args.warmups),
        "--calls",
        str(args.calls),
    ]
    if args.text_heavy:
        command.append("--text-heavy")
    if measure_rss:
        command.append("--measure-rss")
    environment = os.environ.copy()
    existing_path = environment.get("PYTHONPATH")
    environment["PYTHONPATH"] = str(site) + (
        os.pathsep + existing_path if existing_path else ""
    )
    with subprocess.Popen(
        command,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=environment,
    ) as process:
        try:
            ready_line = process.stdout.readline()
            if not ready_line:
                raise RuntimeError(f"benchmark worker failed before setup: {process.stderr.read()}")
            ready = json.loads(ready_line)
            if not ready.get("ready"):
                raise RuntimeError("benchmark worker did not report readiness")
            for key in ("package_file", "extension_file"):
                if Path(ready[key]).resolve() not in artifact.verified_files:
                    raise RuntimeError(f"worker imported {key} outside verified wheel files: {ready[key]}")

            rss = sample_call_rss(process, psutil, args.rss_interval_ms) if measure_rss else {}
            # Keep the result out of the buffer used to read the readiness line.
            stdout, stderr = process.communicate(None if measure_rss else "start\n")
            if process.returncode:
                raise RuntimeError(f"benchmark worker failed: {stderr}\n{stdout}")
            return {"engine": engine, **json.loads(stdout), **rss}
        finally:
            if process.poll() is None:
                process.kill()


def sample_call_rss(process, psutil, interval_ms):
    worker = psutil.Process(process.pid)
    baseline = worker.memory_info().rss
    peak = baseline
    samples = 0
    stop = Event()

    def sample():
        nonlocal peak, samples
        while not stop.is_set():
            try:
                peak = max(peak, worker.memory_info().rss)
            except psutil.NoSuchProcess:
                return
            samples += 1
            stop.wait(interval_ms / 1000)

    sampler = Thread(target=sample)
    sampler.start()
    try:
        process.stdin.write("start\n")
        process.stdin.flush()
        milestone = process.stdout.readline()
        if not milestone:
            raise RuntimeError(f"RSS worker failed during the measured call: {process.stderr.read()}")
        if milestone.strip() != "sample_complete":
            raise RuntimeError(f"unexpected RSS worker milestone: {milestone!r}")
    finally:
        stop.set()
        sampler.join()
    peak = max(peak, worker.memory_info().rss)
    process.stdin.write("verify\n")
    process.stdin.flush()
    return {
        "external_rss_baseline_bytes": baseline,
        "external_rss_peak_bytes": peak,
        "external_rss_delta_bytes": peak - baseline,
        "external_rss_samples": samples + 1,
        "external_rss_interval_ms": interval_ms,
    }


def installed_wheel(site: str, wheel: str) -> InstalledWheel:
    if __package__:
        from .run_refactor_compatibility import _verify_wheel_files
    else:
        from run_refactor_compatibility import _verify_wheel_files

    site = Path(site).resolve()
    wheel = Path(wheel).resolve()
    if not site.is_dir() or not wheel.is_file():
        raise SystemExit("--site must be an installed wheel directory and --wheel must exist")
    wheel_hash = hashlib.sha256(wheel.read_bytes()).hexdigest()
    # Verify in the parent so reading the wheel cannot affect the RSS worker.
    verified_files = frozenset(_verify_wheel_files(site, wheel))
    return InstalledWheel(site, wheel, wheel_hash, verified_files)


def measure_call(args, artifact, input_path, engine, psutil):
    result = run_worker(args, artifact, input_path, engine, psutil)
    rss = run_worker(args, artifact, input_path, engine, psutil, measure_rss=True)
    return {**result, **rss}


def summarize_runs(args, runs, input_bytes):
    grouped = {}
    for engine in ENGINES:
        samples = [run["median_ns"] for run in runs if run["engine"] == engine]
        median_ns = statistics.median(samples)
        grouped[engine] = {
            "median_ns": median_ns,
            "latency_ns": samples,
            "rows_per_second": args.rows / (median_ns / 1e9) if median_ns else None,
            "input_bytes_per_second": input_bytes / (median_ns / 1e9) if median_ns else None,
        }
    return grouped


def run_parent(args) -> int:
    import psutil

    candidate = installed_wheel(args.site, args.wheel)
    artifacts = {"candidate": candidate}
    if args.baseline_wheel is not None:
        artifacts = {
            "baseline": installed_wheel(args.baseline_site, args.baseline_wheel),
            "candidate": candidate,
        }
        if artifacts["baseline"].site == candidate.site:
            raise SystemExit("paired runs require separate baseline and candidate sites")

    runs = {label: [] for label in artifacts}
    rounds = []
    with tempfile.TemporaryDirectory(prefix="licanius-phase-06-") as temporary:
        input_path = Path(temporary) / "orders.json"
        input_bytes, input_hash = build_payload(
            input_path,
            rows=args.rows,
            bad_every=args.bad_every,
            quantity_text_every=args.quantity_text_every,
            text_heavy=args.text_heavy,
        )
        for repetition in range(args.repetitions):
            wheel_order = list(artifacts)
            engines = ENGINES
            if repetition % 2:
                wheel_order.reverse()
                engines = ENGINES[::-1]
            rounds.append({
                "repetition": repetition,
                "wheel_order": wheel_order,
                "engine_order": engines,
            })
            # Measure the same engine on both wheels before switching engines.
            for engine in engines:
                for label in wheel_order:
                    result = measure_call(args, artifacts[label], input_path, engine, psutil)
                    runs[label].append({"repetition": repetition, **result})
                    name = f"{label} {engine}" if len(artifacts) > 1 else engine
                    print(
                        f"{name} repeat {repetition + 1}: "
                        f"{result['median_ns'] / 1e9:.3f}s; "
                        f"{result['external_rss_delta_bytes'] / 2**20:.1f} MiB sampled RSS increase",
                        flush=True,
                    )

    def artifact_record(label, artifact):
        grouped = summarize_runs(args, runs[label], input_bytes)
        native = grouped["native"]["median_ns"]
        return {
            "wheel": str(artifact.wheel),
            "wheel_sha256": artifact.wheel_hash,
            "medians": grouped,
            "baseline_to_native_ratio": grouped["python_json_rows"]["median_ns"] / native if native else None,
            "runs": runs[label],
        }

    result_document = {
        "phase": "0.6",
        "rows": args.rows,
        "mode": args.mode,
        "max_errors": args.max_errors,
        "bad_every": args.bad_every,
        "quantity_text_every": args.quantity_text_every,
        "text_heavy": args.text_heavy,
        "input_bytes": input_bytes,
        "input_sha256": input_hash,
        "python": sys.version,
        "platform": platform.platform(),
        "machine": platform.machine(),
        "processor": platform.processor(),
        "warmups_per_process": args.warmups,
        "repetitions_per_engine": args.repetitions,
        "timed_calls_per_process": args.calls,
        "external_rss_interval_ms": args.rss_interval_ms,
        "memory_note": (
            "managed_bytes is native managed workspace. decoded_python_object_bytes and "
            "normalized_python_object_bytes estimate Python object graphs separately; "
            "RSS uses a separate fresh worker and samples a single call from an input-ready "
            "baseline through output retention. The process high-water mark on Linux and "
            "macOS includes setup and the call. Verification and object sizing follow sampling."
        ),
    }
    if len(artifacts) == 1:
        result_document.update(artifact_record("candidate", candidate))
        print(f"baseline/native median ratio: {result_document['baseline_to_native_ratio']:.3f}")
    else:
        paired_latency = {}
        for engine in ENGINES:
            baseline_runs = [run for run in runs["baseline"] if run["engine"] == engine]
            candidate_runs = [run for run in runs["candidate"] if run["engine"] == engine]
            changes = [
                100 * (new["median_ns"] / old["median_ns"] - 1)
                for old, new in zip(baseline_runs, candidate_runs, strict=True)
            ]
            paired_latency[engine] = {
                "change_percent_by_round": changes,
                "median_change_percent": statistics.median(changes),
            }
        result_document.update({
            "artifacts": {label: artifact_record(label, artifact) for label, artifact in artifacts.items()},
            "rounds": rounds,
            "paired_latency": paired_latency,
        })
    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(result_document, indent=2) + "\n")
    print(f"evidence: {output_path}")
    return 0


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site", required=True, help="target directory containing the installed candidate wheel")
    parser.add_argument("--wheel", required=True, help="exact candidate wheel used in the installed site")
    parser.add_argument("--baseline-site", help="separate installed baseline for paired measurements")
    parser.add_argument("--baseline-wheel", help="exact wheel used in the baseline site")
    parser.add_argument("--rows", type=int, default=1_000_000)
    parser.add_argument("--bad-every", type=int, default=1_000)
    parser.add_argument("--quantity-text-every", type=int, default=0)
    parser.add_argument("--max-errors", type=int, default=100)
    parser.add_argument("--mode", choices=("strict", "coerce", "output"), default="strict")
    parser.add_argument("--warmups", type=int, default=2)
    parser.add_argument("--calls", type=int, default=5)
    parser.add_argument("--repetitions", type=int, default=3)
    parser.add_argument("--rss-interval-ms", type=float, default=0.5)
    parser.add_argument("--text-heavy", action="store_true")
    parser.add_argument("--output", required=True)
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--measure-rss", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--input", help=argparse.SUPPRESS)
    parser.add_argument("--engine", choices=("native", "python_json_rows"), help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.rows < 0 or args.bad_every < 0 or args.quantity_text_every < 0:
        parser.error("row counts and frequencies must be nonnegative")
    if args.max_errors < 0 or args.warmups < 0 or min(args.repetitions, args.calls) <= 0:
        parser.error("caps and warmups must be nonnegative; repetitions and calls must be positive")
    if args.rss_interval_ms <= 0:
        parser.error("--rss-interval-ms must be positive")
    if (args.baseline_site is None) != (args.baseline_wheel is None):
        parser.error("--baseline-site and --baseline-wheel must be supplied together")
    if args.worker and (not args.input or not args.engine):
        parser.error("worker mode requires --input and --engine")
    return args


if __name__ == "__main__":
    parsed = parse_args()
    raise SystemExit(
        installed_worker(parsed) if parsed.worker else run_parent(parsed)
    )
