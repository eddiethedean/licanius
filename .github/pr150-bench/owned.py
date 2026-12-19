"""Time strict and converting normalization with independent dictionary outputs."""
from itertools import permutations
from pathlib import Path
from statistics import median
from time import perf_counter_ns
from typing import Annotated
import json
import sys
import subprocess


def worker(site, mode, n):
    sys.path.insert(0, site)
    import licanius as lc
    assert Path(lc.__file__).resolve().is_relative_to(Path(site).resolve())

    class Line(lc.ValidationModel):
        qty: Annotated[lc.Int64, lc.Ge(1)]

    schema = Line.compile()
    source = [{"qty": 3 if mode != "vary" else i + 1} for i in range(n)]
    if hasattr(schema, "coerce_rows"):
        assert mode != "strict"
        def call():
            report, rows = schema.coerce_rows(source)
            return report, [row.copy() for row in rows]
    elif mode == "strict":
        def call():
            return lc.records(source).normalize(schema)
    else:
        def call():
            return lc.records(source).normalize(schema, coerce=True)

    def once():
        start = perf_counter_ns()
        report, output = call()
        elapsed = perf_counter_ns() - start
        assert report.valid and report.rows_examined == n and output is not source
        return elapsed, output

    def verify():
        first, rows = once()
        assert rows == source and len(set(map(id, rows))) == n
        assert set(map(id, rows)).isdisjoint(map(id, source))
        rows[0]["qty"] = -1
        assert source[0]["qty"] > 0 and rows[1]["qty"] > 0

    verify()
    samples = [once()[0] for _ in range(25 + 31)]
    verify()
    print(json.dumps(samples[25:]))


if sys.argv[1] == "worker":
    worker(sys.argv[2], sys.argv[3], int(sys.argv[4]))
else:
    target = Path(sys.argv[1])
    sites = dict(zip(("owned_baseline", "previous", "candidate"), sys.argv[2:], strict=True))
    results = {}
    for mode in ("strict", "coerce", "vary"):
        for n in (4096, 65536):
            runs = {key: [] for key in sites if key != "owned_baseline" or mode != "strict"}
            results[f"{mode}.{n}"] = runs
            for order in list(permutations(runs)) * (3 if len(runs) == 2 else 1):
                for key in order:
                    payload = subprocess.check_output([sys.executable, "-I", "-S", __file__,
                                                       "worker", sites[key], mode, str(n)])
                    runs[key].append(json.loads(payload))
                target.write_text(json.dumps(results, indent=2) + "\n")
            ms = {site: list(map(median, series)) for site, series in runs.items()}
            print(mode, n, {site: round(median(samples)/1000, 2) for site, samples in ms.items()},
                  {site: f"{median(c/o-1 for c, o in zip(ms['candidate'], samples)):+.1%}" for site, samples in ms.items() if site != "candidate"}, flush=True)
