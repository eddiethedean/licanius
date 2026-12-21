"""Four-way same-host diagnostic, independently checked before timing."""
import json, resource
from pathlib import Path
from statistics import median
import subprocess
import sys
from time import perf_counter_ns
from typing import Annotated

if len(sys.argv) == 2:
    root = Path(sys.argv[1])
    labels = ["baseline", "candidate", "spread", "uniform", "balanced"]
    pairs = []
    for i in range(10):
        order = labels[i%len(labels):] + labels[:i%len(labels)]
        if i >= 5:
            order.reverse()
        pair = {}
        for label in order:
            pair[label] = json.loads(subprocess.check_output([
                sys.executable, "-I", "-S", __file__, str(root/label), label, str(i),
            ]))
        pairs.append(pair)
        (root/"evidence/compare.json").write_text(json.dumps(pairs))
    for case in pairs[0]["baseline"]:
        if "65536" not in case: continue
        print(case, *(round(median(median(p[b][case]) for p in pairs),1) for b in labels))
        if case.startswith("faults"): continue
        print(case, *[round(100*(median(median(p[label][case])/median(p["baseline"][case]) for p in pairs)-1),1)
                      for label in labels[1:]])
    sys.exit()

site, label, iteration = sys.argv[1:]
sys.path.insert(0, site)
import licanius as lc
assert Path(lc.__file__).resolve().is_relative_to(site)
new = label != "baseline"
if new:
    import licanius_records._provider as mod
else:
    import licanius_records as mod
plans = []
original = mod._plan
def capture(*args):
    plans.append(original(*args))
    return plans[-1]
mod._plan = capture

class Pair(lc.ValidationModel):
    left: int
    right: int
class Single(lc.ValidationModel):
    left: int
class Triple(lc.ValidationModel):
    left: int
    right: int
    third: int
class Flags(lc.ValidationModel):
    left: bool
    right: bool
class Maybe(lc.ValidationModel):
    left: int | None
    right: int | None
class Quantity(lc.ValidationModel):
    qty: Annotated[lc.Int64, lc.Ge(1)]

stats = {}
def time_call(name, invoke, warm=25, samples=31):
    for _ in range(warm):
        invoke()
    times = []
    for _ in range(samples):
        start = perf_counter_ns()
        result = invoke()
        times.append(perf_counter_ns()-start)
        del result
    stats[name] = times

cases = ["plain", "predicate", "reverse", "reverse_pred", "triple", "single", "plain_again"]
for name in cases[::1 if int(iteration)%2 == 0 else -1]:
    shape = dict(single=Single, triple=Triple, flags=Flags, nulls=Maybe).get(name, Pair)
    class Row(lc.ValidationModel):
        inner: shape
    n = dict(small=256, large=32768).get(name, 4096)
    cap = 100 if name in ("cap100","predicate","reverse_pred") else 0
    period = 17 if name in ("predicate","reverse_pred") else 0
    if name == "single":
        rows = [{"inner":{"left":1}} for i in range(n)]
    elif name == "triple":
        rows = [{"inner":{"left":1,"right":1,"third":1}} for i in range(n)]
    elif name in ("reverse","reverse_pred"):
        rows = [{"inner":{"right":1,"left":0 if period and (i+1)%period==0 else 1}} for i in range(n)]
    elif name == "flags":
        rows = [{"inner":{"left":True,"right":True}} for i in range(n)]
    elif name == "nulls":
        rows = [{"inner":{"left":None,"right":None}} for i in range(n)]
    elif name == "shared":
        rows = [{"inner":{"left":1,"right":1}}]*n
    else:
        rows = [{"inner":{"left":0 if period and (i+1)%period==0 else 1,"right":1}} for i in range(n)]
    p = lc.RowPredicate("same",lc.Compare(lc.FieldRef("inner","left"),"==",lc.FieldRef("inner","right")))
    schema = Row.compile(predicates=(p,) if name in ("predicate","valid_pred","reverse_pred") else ())
    if new:
        options = lc.ValidationOptions(max_errors=cap)
        def public(): return lc.records.read(rows).validate(schema,options=options)
    else:
        def public(): return schema.validate_rows(rows,max_errors=cap)
    count = n//period if period else 0
    report = public()
    assert report.rows_examined == n and report.error_count == count
    assert [e.row for e in report.errors] == [(i+1)*period-1 for i in range(min(count,cap))]
    native = plans[-1].validate_rows
    def direct(): return native(rows,max_errors=cap)
    assert direct()[2 if new else 1] == count
    time_call(name,public)
    if name in ("plain", "reverse"):
        time_call(name+".native",direct)
    del rows

schema = Quantity.compile()
for n in (4095, 4096, 8191, 8192, 12289, 16383, 16384, 65536):
    rows = [{"qty":3} for _ in range(n)]
    if new:
        def normalize(): return lc.records.read(rows).normalize(schema,coerce=True)
    else:
        def normalize(): return schema.coerce_rows(rows)
    report, data = normalize()
    assert report.rows_examined == n and report.error_count == 0 and not report.errors
    assert data == rows == [{"qty":3}]*n
    if new:
        assert all(a is not b for a,b in zip(rows,data)) and len(set(map(id,data))) == n
    else:
        assert all(a is b for a,b in zip(rows,data))
    del report,data
    # Keep the result alive through the stop timestamp, matching the release controls.
    samples, free_times = [], []
    faults=[]
    for i in range(56):
        before=resource.getrusage(0).ru_minflt
        start = perf_counter_ns()
        result = normalize()
        stop = perf_counter_ns()
        del result
        free = perf_counter_ns()
        faults.append(resource.getrusage(0).ru_minflt-before)
        samples.append(stop-start)
        free_times.append(free-stop)
    stats["faults."+str(n)]=faults[25:]
    stats["normalize."+str(n)] = samples[25:]
    stats["dispose."+str(n)] = free_times[25:]
    if not new:
        def owned():
            report, data = normalize()
            return report, [item.copy() for item in data]
        time_call("owned."+str(n),owned)
    else:
        stats["owned."+str(n)] = samples[25:]
print(json.dumps(stats))
