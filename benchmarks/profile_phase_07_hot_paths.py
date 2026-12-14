"""Sample one native Phase 0.7 hot path on macOS."""

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from run_phase_07 import (
    Case,
    check_result,
    prepare,
    write_payload,
)


def profile_worker(workload, engine, rows, duration, payload_path):
    case = Case(workload, rows)
    call, to_row, _, _, _, _ = prepare(case, engine, payload_path)
    check_result(case, engine, call(), to_row, full=True)
    print("ready", flush=True)
    if sys.stdin.readline().strip() != "start":
        raise RuntimeError("sampler did not start the profiling run")
    deadline = time.monotonic() + duration + 2
    while time.monotonic() < deadline:
        call()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--workload",
        choices=("python_scan", "python_output", "json_scan", "json_output"),
        default="python_scan",
    )
    parser.add_argument("--engine", choices=("native_rows", "native_json"))
    parser.add_argument("--rows", type=int, default=100_000)
    parser.add_argument("--duration", type=int, default=10)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--worker", nargs=5, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        profile_worker(
            args.worker[0],
            args.worker[1],
            int(args.worker[2]),
            int(args.worker[3]),
            Path(args.worker[4]),
        )
        return
    if not args.engine or not args.output:
        parser.error("--engine and --output are required")
    if args.workload.startswith("python_") != (args.engine == "native_rows"):
        parser.error("Python workloads require native_rows; JSON workloads require native_json")
    if sys.platform != "darwin":
        parser.error("the native stack sampler requires macOS sample")
    sample = shutil.which("sample")
    if sample is None:
        parser.error("macOS sample was not found")
    if args.rows < 1 or args.duration < 1:
        parser.error("rows and duration must be positive")

    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="licanius-07-profile-") as temp:
        payload_path = Path(temp) / "orders.json"
        write_payload(payload_path, Case(args.workload, args.rows))
        command = [
            sys.executable,
            str(Path(__file__).resolve()),
            "--worker",
            args.workload,
            args.engine,
            str(args.rows),
            str(args.duration),
            str(payload_path),
        ]
        with subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        ) as child:
            if child.stdout.readline().strip() != "ready":
                raise RuntimeError(f"profile worker setup failed ({child.wait()})")
            child.stdin.write("start\n")
            child.stdin.flush()
            result = subprocess.run(
                [
                    sample,
                    str(child.pid),
                    str(args.duration),
                    "1",
                    "-mayDie",
                    "-fullPaths",
                    "-file",
                    str(args.output),
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            if child.wait() != 0:
                raise RuntimeError("profile worker failed during sampling")
            if result.returncode != 0:
                raise RuntimeError(result.stderr.strip() or "macOS sample failed")
    print(
        json.dumps(
            {
                "workload": args.workload,
                "engine": args.engine,
                "rows": args.rows,
                "profile": str(args.output),
            }
        )
    )


if __name__ == "__main__":
    main()
