"""Benchmark fused CSV scans against the installed DictReader workflow."""

import argparse
import gc
import hashlib
import json
import platform
import statistics
import subprocess
import sys
import time
import zipfile
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory

import licanius as lc
import licanius_api
import licanius_csv_prototype
import typing_extensions
from licanius_csv_prototype import (
    DEFAULT_CHUNK_BYTES,
    DEFAULT_MAX_RECORD_BYTES,
    CsvValidator,
    _native,
)
from licanius_records import _records_native
from workloads import (
    Order,
    comparable_report,
    compare_normalized_rows,
    expected_count,
    normalize_dictreader_file,
    validate_dictreader_file,
    write_fixture,
)

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
VALIDATION_CASES = ("plain-valid", "quoted-sparse", "dense-invalid")
NORMALIZATION_CASES = ("plain-valid", "quoted-valid", "late-invalid")
OPTIONS = lc.ValidationOptions(max_errors=100, summarize=True)
MAX_OUTPUT_BYTES = (
    1024**3
)  # The six-field million-row output exceeds the default 256 MiB.

ARTIFACTS = (
    ("licanius", lc.__file__, "licanius"),
    ("licanius-api", licanius_api.__file__, "licanius_api"),
    ("licanius-records", _records_native.__file__, "licanius_records"),
    ("licanius-csv-prototype", _native.__file__, "licanius_csv_prototype"),
    ("typing-extensions", typing_extensions.__file__, ""),
)


def measure(path, name, count, samples, warmups, process, operation):
    model = Order.compile()
    prototype = CsvValidator(model, coerce=True, options=OPTIONS)
    if operation == "normalize":
        calls = {
            "dictreader": lambda: normalize_dictreader_file(
                path,
                model,
                coerce=True,
                options=OPTIONS,
                max_output_bytes=MAX_OUTPUT_BYTES,
            ),
            "native_csv": lambda: prototype.normalize_file(
                path, max_output_bytes=MAX_OUTPUT_BYTES
            ),
        }
    else:
        calls = {
            "dictreader": lambda: (
                validate_dictreader_file(path, model, coerce=True, options=OPTIONS),
                None,
            ),
            "native_csv": lambda: (prototype.validate_file(path), None),
        }

    reference, expected_rows = calls["dictreader"]()
    expected = comparable_report(reference)
    if reference.rows_examined != count or reference.error_count != expected_count(
        name, count
    ):
        raise AssertionError(
            "the reference did not produce the fixture's expected counts"
        )

    candidate, actual_rows = calls["native_csv"]()
    if comparable_report(candidate) != expected:
        raise AssertionError(f"native CSV report differs on {name}, {count} rows")
    output_bytes = compare_normalized_rows(actual_rows, expected_rows)
    row_count = len(expected_rows) if expected_rows is not None else None
    row_indices = (0, row_count // 2, row_count - 1) if row_count else ()
    row_samples = (
        [expected_rows[index] for index in row_indices]
        if expected_rows is not None
        else None
    )
    del actual_rows, expected_rows

    result = {label: [] for label in calls}
    for index in range(warmups + samples):
        labels = tuple(calls)
        if (process + index) % 2:
            labels = labels[::-1]
        for label in labels:
            gc.collect()
            start = time.perf_counter_ns()
            report, rows = calls[label]()
            elapsed = time.perf_counter_ns() - start
            if comparable_report(report) != expected:
                raise AssertionError(
                    f"timed {operation} changed the report for {label}"
                )
            if rows is not None and len(rows) != row_count:
                raise AssertionError(
                    f"timed {operation} changed the output length for {label}"
                )
            compare_normalized_rows(
                [rows[index] for index in row_indices] if rows is not None else None,
                row_samples,
            )
            del rows
            if index >= warmups:
                result[label].append(elapsed)

    return {
        "source_bytes": path.stat().st_size,
        "error_count": reference.error_count,
        "retained_errors": len(reference.errors),
        "normalized_rows": row_count,
        "accounted_output_bytes": output_bytes,
        "workspace": {
            "dictreader": dict(reference.workspace.categories),
            "native_csv": dict(candidate.workspace.categories),
        },
        "samples_ns": result,
    }


def command(*args):
    return subprocess.check_output(args, cwd=ROOT, text=True).strip()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def artifact_hashes(wheel_dir, artifacts=ARTIFACTS):
    manifest = {}
    for name, path, package in artifacts:
        installed = Path(path)
        wheels = list(wheel_dir.glob(f"{name.replace('-', '_')}-{version(name)}-*.whl"))
        if len(wheels) != 1:
            raise SystemExit(f"expected one matching wheel for {name} in {wheel_dir}")
        wheel = wheels[0]
        member = f"{package}/{installed.name}" if package else installed.name
        installed_hash = digest(installed.read_bytes())
        with zipfile.ZipFile(wheel) as archive:
            if digest(archive.read(member)) != installed_hash:
                raise SystemExit(f"{installed} differs from {wheel.name}")
            if name == "licanius-csv-prototype":
                wrapper = Path(licanius_csv_prototype.__file__).read_bytes()
                if archive.read(f"{package}/__init__.py") != wrapper:
                    raise SystemExit(
                        f"installed prototype wrapper differs from {wheel.name}"
                    )
        manifest[name] = {
            "version": version(name),
            "wheel": wheel.name,
            "sha256": digest(wheel.read_bytes()),
            "installed_entry_sha256": installed_hash,
        }
    return manifest


def source_hashes():
    sources = [
        *sorted(HERE.glob("*.py")),
        *sorted((HERE / "python").rglob("*.py")),
        *sorted((HERE / "src").glob("*.rs")),
        HERE / "Cargo.toml",
        HERE / "Cargo.lock",
        HERE / "pyproject.toml",
    ]
    return {
        str(source.relative_to(ROOT)): digest(source.read_bytes()) for source in sources
    }


def run(args):
    evidence = {
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "repo_head": command("git", "rev-parse", "HEAD"),
        "prototype_source_sha256": source_hashes(),
        "artifacts": artifact_hashes(args.wheel_dir),
        "host": {
            "platform": platform.platform(),
            "python": sys.version,
            "rustc": command("rustc", "--version"),
            "maturin": command("maturin", "--version"),
        },
        "protocol": {
            "operation": args.operation,
            "processes": args.processes,
            "warmups": args.warmups,
            "samples_per_process": args.samples,
            "input": "same generated on-disk UTF-8 CSV for both paths, sequential reads",
            "timing": "file open through report and any returned rows, warmed file cache and model plans, alternating order, gc.collect before each call",
            "fixture": "deterministic six-field orders, header deliberately permuted, CRLF",
            "coerce": True,
            "max_errors": OPTIONS.max_errors,
            "summarize": OPTIONS.summarize,
            "workspace_budget_bytes": OPTIONS.max_workspace_bytes,
            "native_chunk_bytes": DEFAULT_CHUNK_BYTES,
            "native_max_record_bytes": DEFAULT_MAX_RECORD_BYTES,
            "max_output_bytes": MAX_OUTPUT_BYTES
            if args.operation == "normalize"
            else None,
            "oracle": "all report fields and issue messages with measured workspace separate; compare every normalized row before timing and the first, middle and last after each timed call",
        },
        "cases": [],
    }
    cases = NORMALIZATION_CASES if args.operation == "normalize" else VALIDATION_CASES
    for name in args.case or cases:
        for count in args.rows:
            with TemporaryDirectory(prefix="licanius-csv-benchmark-") as directory:
                path = Path(directory) / "orders.csv"
                write_fixture(path, name, count)
                processes = [
                    json.loads(
                        command(
                            sys.executable,
                            str(HERE / "benchmark.py"),
                            "--worker",
                            str(path),
                            name,
                            str(count),
                            str(process),
                            "--operation",
                            args.operation,
                            "--samples",
                            str(args.samples),
                            "--warmups",
                            str(args.warmups),
                        )
                    )
                    for process in range(args.processes)
                ]
            metrics = {
                key: value for key, value in processes[0].items() if key != "samples_ns"
            }
            if any(
                {key: value for key, value in process.items() if key != "samples_ns"}
                != metrics
                for process in processes
            ):
                raise AssertionError("fixture results changed across processes")
            medians = {
                label: statistics.median(
                    statistics.median(process["samples_ns"][label])
                    for process in processes
                )
                / 1e6
                for label in ("dictreader", "native_csv")
            }
            ratio = medians["dictreader"] / medians["native_csv"]
            evidence["cases"].append(
                {
                    "name": name,
                    "rows": count,
                    **metrics,
                    "processes": [process["samples_ns"] for process in processes],
                    "median_ms": medians,
                    "dictreader_over_native": ratio,
                }
            )
            print(
                f"{name:14} {count:>9,} rows  "
                f"{medians['dictreader']:8.3f} → {medians['native_csv']:8.3f} ms  "
                f"{ratio:5.2f}×  {metrics['error_count']:,} findings",
                flush=True,
            )
    args.out.write_text(json.dumps(evidence, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", nargs="+", type=int, default=[100_000, 1_000_000])
    parser.add_argument("--processes", type=int, default=3)
    parser.add_argument("--warmups", type=int, default=2)
    parser.add_argument("--samples", type=int, default=5)
    parser.add_argument(
        "--operation", choices=("validate", "normalize"), default="validate"
    )
    parser.add_argument(
        "--case",
        action="append",
        choices=sorted(set(VALIDATION_CASES + NORMALIZATION_CASES)),
    )
    parser.add_argument("--wheel-dir", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--worker", nargs=4, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        path, name, count, process = args.worker
        print(
            json.dumps(
                measure(
                    Path(path),
                    name,
                    int(count),
                    args.samples,
                    args.warmups,
                    int(process),
                    args.operation,
                )
            )
        )
    else:
        if not args.wheel_dir or not args.out:
            parser.error("--wheel-dir and --out are required")
        if min(*args.rows, args.processes, args.samples) < 1 or args.warmups < 0:
            parser.error(
                "rows, processes and samples must be positive, warmups must be nonnegative"
            )
        run(args)


if __name__ == "__main__":
    main()
