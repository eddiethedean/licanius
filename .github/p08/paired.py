"""Pair installed workers while keeping the published baseline runner unchanged."""
import importlib.util
import json
from pathlib import Path
import statistics
import subprocess
import sys

root = Path(sys.argv[1])
sys.path.insert(0, str(Path("benchmarks").resolve()))
import run_phase_12 as candidate

candidate.__name__ = "candidate"
historical = root / "baseline_worker.py"
historical.write_bytes(subprocess.check_output([
    "git", "show", "aa9d65bdd862c50f0506da38d367f1363db9298b:benchmarks/run_phase_12.py",
]))
spec = importlib.util.spec_from_file_location("baseline", historical)
baseline = importlib.util.module_from_spec(spec)
spec.loader.exec_module(baseline)
workers = [baseline, candidate]
evidence = root / "evidence"
raw = {}
for module in workers:
    label = module.__name__
    raw[label] = dict(wheels=module.wheel_inventory(root / (label + "-wheels"), root / label), cases={})
for route in candidate.FORMATS:
    cases = [(case, 4096, 7) for case in candidate.CONTROLS if case != "ordered" or route == "arrow"]
    cases.append(("sparse", 1_000_000, 7))
    if route == "arrow":
        cases.append(("wide_arrow_text", 0, 7))
    cases += [("sparse", count, 0) for count in (100_000, 1_000_000, 5_000_000)]
    for case, rows, samples in cases:
        key = f"{route}.{case}.{rows}.{samples}"
        for pair in range(5 if samples else 1):
            for module in workers[::1 if pair % 2 == 0 else -1]:
                label = module.__name__
                run = module.measure(root / label, route, case, rows, samples)
                raw[label]["cases"].setdefault(key, []).append(run)
                (evidence / (label + ".json")).write_text(json.dumps(raw[label]))
        if samples:
            old, new = [statistics.median(t for r in raw[m.__name__]["cases"][key] for t in r["warm_ns"])
                        for m in workers]
            print(key, round(100 * (new / old - 1), 2), flush=True)
