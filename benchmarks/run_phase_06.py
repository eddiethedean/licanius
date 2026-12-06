#!/usr/bin/env python3
"""Installed-wheel Phase 0.6 JSON latency and externally sampled RSS runner."""

from __future__ import annotations

import argparse
import gc
import hashlib
import json
import os
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import tempfile
import time
from typing import Annotated
import zipfile


ID_BASE = 9_007_199_254_740_993
ORDER_FIELDS = ("order_id", "quantity", "expedited")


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


def expected_result(args, report):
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

    actual_prefix = [
        (issue.row, issue.field_index, issue.field, issue.code)
        for issue in report.errors
    ]
    if report.rows_examined != args.rows:
        raise RuntimeError(f"expected {args.rows} rows, got {report.rows_examined}")
    if report.error_count != error_count:
        raise RuntimeError(f"expected {error_count} findings, got {report.error_count}")
    if actual_prefix != expected_prefix:
        raise RuntimeError("the ordered diagnostic prefix differs from the oracle")
    if report.truncated != (error_count > len(expected_prefix)):
        raise RuntimeError("the report truncation flag differs from the oracle")
    return error_count, expected_prefix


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


def verify_output(output, args, error_count: int) -> int | None:
    if error_count:
        if output is not None:
            raise RuntimeError("invalid input returned normalized rows")
        return None
    if output is None or len(output) != args.rows:
        raise RuntimeError("normalized output length differs from the input")
    for index, row in enumerate(output):
        if row["order_id"] != ID_BASE + index:
            raise RuntimeError("normalized order_id differs from the input")
        if row["quantity"] != 3:
            raise RuntimeError("normalized quantity differs from the oracle")
        if row["expedited"] is not (index % 2 == 1):
            raise RuntimeError("normalized Boolean differs from the oracle")
        if args.text_heavy:
            expected_note = "leave at reception" if index % 2 == 0 else "café 📦"
            if row["note"] != expected_note:
                raise RuntimeError("normalized text differs from the oracle")
    return python_object_graph_bytes(output)


def installed_worker(args) -> int:
    import licanius

    payload = Path(args.input).read_bytes()
    schema = compile_schema(args.text_heavy)
    decoded_python_object_bytes = 0
    if args.engine == "python_json_rows":
        decoded = json.loads(payload)
        decoded_python_object_bytes = python_object_graph_bytes(decoded)
        del decoded
        gc.collect()
    package_file = str(Path(licanius.__file__).resolve())
    extension_file = str(Path(licanius._native.__file__).resolve())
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
                return schema.coerce_json(payload, max_errors=args.max_errors)
            return schema.validate_json(
                payload,
                max_errors=args.max_errors,
                coerce=args.mode == "coerce",
            )

        decoded = json.loads(payload)
        if args.mode == "output":
            return schema.coerce_rows(decoded, max_errors=args.max_errors)
        return schema.validate_rows(
            decoded,
            max_errors=args.max_errors,
            coerce=args.mode == "coerce",
        )

    for _ in range(args.warmups):
        call()

    timings = []
    result = None
    for _ in range(args.repetitions):
        started = time.perf_counter_ns()
        result = call()
        timings.append(time.perf_counter_ns() - started)

    if args.mode == "output":
        report, output = result
        output_bytes = verify_output(
            output,
            args,
            expected_result(args, report)[0],
        )
    else:
        report = result
        output_bytes = None
        expected_result(args, report)

    result_data = {
        "timings_ns": timings,
        "median_ns": statistics.median(timings),
        "input_bytes": len(payload),
        "rows_examined": report.rows_examined,
        "error_count": report.error_count,
        "retained_errors": len(report.errors),
        "managed_bytes": report.managed_bytes,
        "decoded_python_object_bytes": decoded_python_object_bytes,
        "normalized_python_object_bytes": output_bytes,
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


def run_worker(args, site: Path, input_path: Path, engine: str, psutil):
    command = [
        sys.executable,
        str(Path(__file__).resolve()),
        "--worker",
        "--site",
        str(site),
        "--wheel",
        args.wheel,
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
        "--repetitions",
        str(args.repetitions),
    ]
    if args.text_heavy:
        command.append("--text-heavy")
    environment = os.environ.copy()
    existing_path = environment.get("PYTHONPATH")
    environment["PYTHONPATH"] = str(site) + (
        os.pathsep + existing_path if existing_path else ""
    )
    process = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=environment,
    )
    ready_line = process.stdout.readline()
    if not ready_line:
        stderr = process.stderr.read()
        raise RuntimeError(f"benchmark worker failed before setup: {stderr}")
    ready = json.loads(ready_line)
    if not ready.get("ready"):
        raise RuntimeError("benchmark worker did not report readiness")
    package_file = Path(ready["package_file"]).resolve()
    extension_file = Path(ready["extension_file"]).resolve()
    if not package_file.is_relative_to(site.resolve()):
        raise RuntimeError(f"worker imported Licanius outside installed site: {package_file}")
    if not extension_file.is_relative_to(site.resolve()):
        raise RuntimeError(f"worker imported the extension outside installed site: {extension_file}")

    rss_process = psutil.Process(process.pid)
    try:
        baseline_rss = rss_process.memory_info().rss
    except psutil.Error:
        baseline_rss = 0
    peak_rss = baseline_rss
    samples = 0
    while process.poll() is None:
        try:
            peak_rss = max(peak_rss, rss_process.memory_info().rss)
            samples += 1
        except psutil.Error:
            break
        time.sleep(args.rss_interval_ms / 1000)
    stdout, stderr = process.communicate()
    if process.returncode:
        raise RuntimeError(f"benchmark worker failed: {stderr}\n{stdout}")
    result = json.loads(stdout.splitlines()[-1])
    result.update(
        {
            "engine": engine,
            "external_rss_baseline_bytes": baseline_rss,
            "external_rss_peak_bytes": peak_rss,
            "external_rss_delta_bytes": max(0, peak_rss - baseline_rss),
            "external_rss_samples": samples,
            "external_rss_interval_ms": args.rss_interval_ms,
        }
    )
    return result


def run_parent(args) -> int:
    import psutil

    site = Path(args.site).resolve()
    wheel = Path(args.wheel).resolve()
    if not site.is_dir() or not wheel.is_file():
        raise SystemExit("--site must be an installed wheel directory and --wheel must exist")
    wheel_hash = hashlib.sha256(wheel.read_bytes()).hexdigest()
    with zipfile.ZipFile(wheel) as archive:
        extension_member = next(
            (
                name
                for name in archive.namelist()
                if name.startswith("licanius/_native")
                and name.endswith((".so", ".pyd", ".dylib"))
            ),
            None,
        )
        if extension_member is None:
            raise SystemExit("the supplied wheel does not contain licanius._native")
        expected_extension_hash = hashlib.sha256(
            archive.read(extension_member)
        ).hexdigest()
    with tempfile.TemporaryDirectory(prefix="licanius-phase-06-") as temporary:
        input_path = Path(temporary) / "orders.json"
        input_bytes, input_hash = build_payload(
            input_path,
            rows=args.rows,
            bad_every=args.bad_every,
            quantity_text_every=args.quantity_text_every,
            text_heavy=args.text_heavy,
        )
        runs = []
        for repetition in range(args.repetitions):
            engines = (
                ("native", "python_json_rows")
                if repetition % 2 == 0
                else ("python_json_rows", "native")
            )
            for engine in engines:
                result = run_worker(args, site, input_path, engine, psutil)
                if hashlib.sha256(Path(result["extension_file"]).read_bytes()).hexdigest() != expected_extension_hash:
                    raise RuntimeError("installed extension bytes differ from the supplied wheel")
                runs.append({"repetition": repetition, **result})
                print(
                    f"{engine} repeat {repetition + 1}: "
                    f"{result['median_ns'] / 1e9:.3f}s; "
                    f"{result['external_rss_delta_bytes'] / 2**20:.1f} MiB sampled RSS increase",
                    flush=True,
                )

    grouped = {}
    for engine in ("native", "python_json_rows"):
        samples = [run["median_ns"] for run in runs if run["engine"] == engine]
        grouped[engine] = {
            "median_ns": statistics.median(samples),
            "latency_ns": samples,
            "rows_per_second": (
                args.rows / (statistics.median(samples) / 1e9)
                if statistics.median(samples)
                else None
            ),
            "input_bytes_per_second": (
                input_bytes / (statistics.median(samples) / 1e9)
                if statistics.median(samples)
                else None
            ),
        }
    baseline = grouped["python_json_rows"]["median_ns"]
    native = grouped["native"]["median_ns"]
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
        "wheel": str(wheel),
        "wheel_sha256": wheel_hash,
        "python": sys.version,
        "platform": platform.platform(),
        "machine": platform.machine(),
        "processor": platform.processor(),
        "warmups_per_process": args.warmups,
        "repetitions_per_engine": args.repetitions,
        "external_rss_interval_ms": args.rss_interval_ms,
        "medians": grouped,
        "baseline_to_native_ratio": baseline / native if native else None,
        "runs": runs,
        "memory_note": (
            "managed_bytes is native managed workspace. decoded_python_object_bytes and "
            "normalized_python_object_bytes estimate Python object graphs separately; "
            "external RSS delta is sampled process RSS over the worker, including runtime, "
            "input, temporary allocations and any retained output."
        ),
    }
    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(result_document, indent=2) + "\n")
    print(
        f"baseline/native median ratio: "
        f"{result_document['baseline_to_native_ratio']:.3f}"
    )
    print(f"evidence: {output_path}")
    return 0


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site", required=True, help="target directory containing the installed candidate wheel")
    parser.add_argument("--wheel", required=True, help="exact candidate wheel used in the installed site")
    parser.add_argument("--rows", type=int, default=1_000_000)
    parser.add_argument("--bad-every", type=int, default=1_000)
    parser.add_argument("--quantity-text-every", type=int, default=0)
    parser.add_argument("--max-errors", type=int, default=100)
    parser.add_argument("--mode", choices=("strict", "coerce", "output"), default="strict")
    parser.add_argument("--warmups", type=int, default=1)
    parser.add_argument("--repetitions", type=int, default=3)
    parser.add_argument("--rss-interval-ms", type=float, default=0.5)
    parser.add_argument("--text-heavy", action="store_true")
    parser.add_argument("--output", required=True)
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--input", help=argparse.SUPPRESS)
    parser.add_argument("--engine", choices=("native", "python_json_rows"), help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.rows < 0 or args.bad_every < 0 or args.quantity_text_every < 0:
        parser.error("row counts and frequencies must be nonnegative")
    if args.max_errors < 0 or args.warmups < 0 or args.repetitions <= 0:
        parser.error("caps and warmups must be nonnegative; repetitions must be positive")
    if args.rss_interval_ms <= 0:
        parser.error("--rss-interval-ms must be positive")
    if args.worker and (not args.input or not args.engine):
        parser.error("worker mode requires --input and --engine")
    return args


if __name__ == "__main__":
    parsed = parse_args()
    raise SystemExit(
        installed_worker(parsed) if parsed.worker else run_parent(parsed)
    )
