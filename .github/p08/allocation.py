"""Compare retained output, disposal, and combined latency on fresh processes."""
import json
from pathlib import Path
from statistics import median
import subprocess
import sys
from time import perf_counter_ns
from typing import Annotated

if len(sys.argv) == 2:
    root = Path(sys.argv[1])
    builds = ['baseline', 'candidate', 'small_shared', 'ordinary', 'no_swaps']
    pairs = []
    for i in range(10):
        order = builds[i % 5:] + builds[:i % 5]
        if i >= 5:
            order.reverse()
        pair = {build: json.loads(subprocess.check_output([
            sys.executable, '-I', '-S', __file__, str(root / build), build, str(i),
        ])) for build in order}
        pairs.append(pair)
        (root / 'evidence' / 'allocation.json').write_text(json.dumps(pairs))
    for case in pairs[0]['candidate']:
        print(case, *(round(100 * (median(median(p[b][case])/median(p['candidate'][case]) for p in pairs) - 1), 1)
                      for b in builds if b != 'candidate'))
    sys.exit()

site, build, index = sys.argv[1:]
sys.path.insert(0, site)
import licanius as lc
assert Path(lc.__file__).resolve().is_relative_to(site)

class Row(lc.ValidationModel):
    qty: Annotated[lc.Int64, lc.Ge(1)]

schema = Row.compile()
samples = {}
for count in (1024, 4096, 8191, 8192, 16384, 65536)[::1 if int(index) % 2 == 0 else -1]:
    rows = [{'qty': 3} for _ in range(count)]
    if build == 'baseline':
        def normalize():
            return schema.coerce_rows(rows)
    else:
        def normalize():
            return lc.records.read(rows).normalize(schema, coerce=True)
    report, data = normalize()
    assert report.rows_examined == count and report.error_count == 0
    assert data == rows == [{'qty': 3}] * count
    if build != 'baseline':
        assert len(set(map(id, data))) == count
        assert all(o is not r for o, r in zip(data, rows))
        data[-1]['qty'] = 7
        assert rows[-1]['qty'] == data[0]['qty'] == 3
    del report, data
    retained, disposal, combined = [], [], []
    for _ in range(56):
        start = perf_counter_ns()
        result = normalize()
        stop = perf_counter_ns()
        del result
        free = perf_counter_ns()
        retained.append(stop - start)
        disposal.append(free - stop)
        combined.append(free - start)
    for label, elapsed in [('retained', retained), ('disposal', disposal), ('combined', combined)]:
        samples[f'{count}.{label}'] = elapsed[25:]
print(json.dumps(samples))
