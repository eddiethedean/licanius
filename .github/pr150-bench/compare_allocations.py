from itertools import permutations
from pathlib import Path
from statistics import median
import json
import platform
import subprocess
import sys

project = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(project / "benchmarks"))
import run_phase_12 as bench

destination = Path(sys.argv[1])
sites = {Path(path).name: Path(path) for path in sys.argv[2:]}
assert "baseline" in sites and "previous" in sites
result = {"platform": platform.platform(), "python": sys.version, "cases": {}}
orders = list(permutations(sites))
orders = [order for i, order in enumerate(orders)
          if len(sites) <= 3 or i % 2 == 0]
for case, sizes in (("normalize_unchanged", (4096, 65536)), ("normalize_mixed", (4096,)),
                    ("valid", (4096,)), ("dense", (4096,))):
    for size in sizes:
        measurements = {site: [] for site in sites}
        result["cases"][f"{case}.{size}"] = measurements
        for order in orders:
            for key in order:
                measurements[key].append(bench.measure(sites[key], "records", case, size, 19))
            destination.write_text(json.dumps(result, indent=2) + "\n")
        old, prev = [list(map(lambda row: median(row["warm_ns"]), measurements[k])) for k in ("baseline","previous")]
        for key, runs in measurements.items():
            values = [median(row["warm_ns"]) for row in runs]
            print(case, size, key, f"{median(values)/1000:.2f} us",
                  f"{median(b/a-1 for a,b in zip(old,values)):+.1%} vs 0.12.2",
                  f"{median(b/a-1 for a,b in zip(prev,values)):+.1%} vs previous", flush=True)
