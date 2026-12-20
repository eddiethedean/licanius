"""Sample worker RSS outside the validation thread and retain the raw results."""
from hashlib import file_digest
import argparse
import json
import os
from pathlib import Path
import platform
from random import Random
import subprocess
import sys
from time import sleep

import psutil

root = Path(__file__).resolve().parent
parser = argparse.ArgumentParser()
parser.add_argument("--baseline", type=Path, required=True)
parser.add_argument("--candidate", type=Path, required=True)
parser.add_argument("--baseline-wheels", type=Path, required=True)
parser.add_argument("--candidate-wheels", type=Path, required=True)
parser.add_argument("--output", type=Path, required=True)
parser.add_argument("--repeat", type=int, default=3)
parser.add_argument("--rows", type=int, default=1_000_000)
parser.add_argument("--routes", nargs="+", default=["records", "json", "arrow"])
parser.add_argument("--modes", nargs="+", default=["sparse", "valid", "dense", "flat"])
parser.add_argument("--seed", type=int, default=13)
args = parser.parse_args()
interpreter = {"baseline": args.baseline, "candidate": args.candidate}
wheelhouse = {"baseline": args.baseline_wheels, "candidate": args.candidate_wheels}
files = {}
for label, directory in wheelhouse.items():
    files[label] = {}
    for wheel in directory.glob("*.whl"):
        with wheel.open("rb") as data:
            files[label][wheel.name] = file_digest(data, "sha256").hexdigest()

def measure(label, route, mode, rows):
    cmd = [str(interpreter[label]), str(root / "nested-orders.py"), route, mode, str(rows)]
    with subprocess.Popen(cmd[:1] + ["-I"] + cmd[1:], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env={**os.environ, "PYTHONHASHSEED": "0"}) as worker:
        ready = worker.stdout.readline()
        if not ready:
            raise RuntimeError(f"did not receive source metadata from {cmd}")
        process = psutil.Process(worker.pid)
        after_input = process.memory_info().rss
        worker.stdin.write("\n")
        worker.stdin.flush()
        peak = after_input
        while worker.poll() is None:
            try:
                peak = max(peak, process.memory_info().rss)
            except psutil.NoSuchProcess:
                break
            sleep(0.003)
        count = json.loads(worker.stdout.read())
        if worker.wait():
            raise RuntimeError(f"worker failed {cmd}")
    return dict(count, **json.loads(ready), input_ready_rss=after_input, sampled_peak_rss=peak)

rng = Random(args.seed)
result = {"platform": platform.platform(), "python": platform.python_version(),
          "artifacts": files, "worker_sha256": file_digest((root / "nested-orders.py").open("rb"), "sha256").hexdigest(),
          "sampling_interval_ms": 3, "seed": args.seed, "paired_load_average_before": [], "pairs": []}
output = args.output
for repetition in range(args.repeat):
    for route in args.routes:
        for mode in args.modes:
            result["paired_load_average_before"].append(os.getloadavg())
            builds = list(interpreter)
            rng.shuffle(builds)
            runs = {label: measure(label, route, mode, args.rows) for label in builds}
            result["pairs"].append(runs)
            output.write_text(json.dumps(result, indent=2) + "\n")
            print(repetition, route, mode, [(label, run["error_count"]) for label, run in runs.items()], flush=True)
