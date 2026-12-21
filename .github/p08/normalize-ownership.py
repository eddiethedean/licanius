"""Compare final-row changes with and without independent legacy output."""
import json
from pathlib import Path
from statistics import median
import subprocess
import sys
from time import perf_counter_ns
from typing import Annotated

if len(sys.argv) == 4:
    envs = dict(baseline=sys.argv[1], candidate=sys.argv[2])
    results = []
    for group in range(12):
        order = ("baseline", "candidate") if group % 2 == 0 else ("candidate", "baseline")
        results.append({
            label: json.loads(subprocess.check_output(
                [envs[label], "-I", __file__, label, str(group)],
            ))
            for label in order
        })
    Path(sys.argv[3]).write_text(json.dumps(results))
    for case in ("uniform", "distinct", "conversion"):
        ratios = [
            [100 * (median(pair["candidate"][case]["owned"]) /
                    median(pair["baseline"][case][mode]) - 1) for pair in results]
            for mode in ("legacy", "owned")
        ]
        print(case, *[round(median(values), 1) for values in ratios])
    sys.exit()

import licanius as lc

baseline = sys.argv[1] == "baseline"
group = int(sys.argv[2])
class Line(lc.ValidationModel):
    qty: Annotated[lc.Int64, lc.Ge(1)]
schema = Line.compile()
rows = 65_536
source = [{"qty": 3} for _ in range(rows)]
stats = {}
for case, final in (("uniform", 3), ("distinct", 4), ("conversion", "4")):
    source[-1]["qty"] = final
    def invoke(copy):
        if not baseline:
            return lc.records.read(source).normalize(schema, coerce=True)
        report, output = schema.coerce_rows(source)
        return report, [row.copy() for row in output] if copy else output

    modes = ("legacy", "owned")[::1 if group % 2 == 0 else -1] if baseline else ("owned",)
    stats[case] = {}
    for mode in modes:
        report, output = invoke(mode == "owned")
        assert report.valid and report.rows_examined == rows and not report.errors
        assert output == [{"qty": 3}] * (rows - 1) + [{"qty": int(final)}]
        if mode == "owned":
            assert len({id(row) for row in output}) == rows
            assert all(a is not b for a, b in zip(source, output, strict=True))
            output[-1]["qty"] = -1
            assert source[-1]["qty"] == final
        del report, output
        times = []
        for index in range(56):
            start = perf_counter_ns()
            result = invoke(mode == "owned")
            stop = perf_counter_ns()
            del result
            if index >= 25:
                times.append(stop - start)
        stats[case][mode] = times
print(json.dumps(stats))
