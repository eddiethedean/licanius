import importlib.util
import json
from pathlib import Path
from statistics import median
import subprocess
import sys

root = Path(sys.argv[1])
sys.path.insert(0, str(Path("benchmarks").resolve()))
import run_phase_12 as candidate

historical = root / "baseline_worker.py"
historical.write_bytes(subprocess.check_output([
    "git", "show", "aa9d65bdd862c50f0506da38d367f1363db9298b:benchmarks/run_phase_12.py",
]))
spec = importlib.util.spec_from_file_location("baseline", historical)
baseline = importlib.util.module_from_spec(spec)
spec.loader.exec_module(baseline)
builds = ["baseline", "previous", "candidate"]
results = {}
for case in ("valid", "normalize", "sparse"):
    samples = []
    for i in range(12):
        order = builds[i % 3:] + builds[:i % 3]
        if i >= 6:
            order.reverse()
        pair = {}
        for name in order:
            worker = baseline if name == "baseline" else candidate
            pair[name] = worker.measure(root / name, "arrow", case, 1000000 if case == "sparse" else 4096, 31)
        samples.append(pair)
    results[case] = samples
    (root / "evidence" / "arrow-controls.json").write_text(json.dumps(results))
    for name in ("baseline", "previous"):
        change = [100 * (median(pair["candidate"]["warm_ns"]) / median(pair[name]["warm_ns"]) - 1)
                  for pair in samples]
        print("Arrow", case, "vs", name, median(change), sum(x > 15 for x in change))
