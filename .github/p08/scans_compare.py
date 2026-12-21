"""Compare retained output, disposal, and combined latency on fresh processes."""
import json, resource, gc
from pathlib import Path
from statistics import median
import subprocess
import sys
from time import perf_counter_ns
from typing import Annotated

if len(sys.argv) == 2:
    root = Path(sys.argv[1])
    builds = ['baseline', 'candidate', 'slots', 'unroll', 'profile']
    pairs = []
    for i in range(10):
        order = builds[i % 5:] + builds[:i % 5]
        if i >= 5:
            order.reverse()
        pair = {build: json.loads(subprocess.check_output([
            sys.executable, '-I', '-S', __file__, str(root / build), build, str(i),
        ], stderr=(root/'evidence'/f'profile-{i}.txt').open('w') if build=='profile' else None)) for build in order}
        pairs.append(pair)
        (root / 'evidence' / 'allocation.json').write_text(json.dumps(pairs))
    for case in pairs[0]['candidate']:
        print(case, *(round(median(median(p[b][case]) for p in pairs),1) for b in builds))
        if case.endswith('faults'): continue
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
for count in (16384, 65536, 98304)[::1 if int(index) % 2 == 0 else -1]:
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
    samples[f"{count}.bytes"]=[sys.getsizeof(data[count//3])]*31
    del report, data
    retained, disposal, combined = [], [], []
    faults = []
    for _ in range(56):
        before = resource.getrusage(0).ru_minflt
        start = perf_counter_ns()
        result = normalize()
        stop = perf_counter_ns()
        del result
        free = perf_counter_ns()
        faults.append(resource.getrusage(0).ru_minflt-before)
        retained.append(stop - start)
        disposal.append(free - stop)
        combined.append(free - start)
    for label, elapsed in [('retained', retained), ('disposal', disposal), ('combined', combined)]:
        samples[f'{count}.{label}'] = elapsed[25:]
    samples[f'{count}.faults']=faults[25:]
    validate = (lambda: schema.validate_rows(rows)) if build=='baseline' else (lambda: lc.records.read(rows).validate(schema))
    assert validate().error_count==0
    times=[]
    for _ in range(56):
        start=perf_counter_ns()
        result=validate()
        times.append(perf_counter_ns()-start)
    samples[f'{count}.validate']=times[25:]
print(json.dumps(samples))
