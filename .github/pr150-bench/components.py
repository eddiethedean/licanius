"""Time allocation and identity checks separately in a diagnostic worker."""
import gc
import json
from pathlib import Path
from resource import getrusage, RUSAGE_SELF
from statistics import median
import sys
from time import perf_counter_ns
from typing import Annotated

sys.path[:0] = [sys.argv[1], sys.argv[2]]
import licanius as lc
import order, record_probe
assert Path(lc.__file__).resolve().is_relative_to(Path(sys.argv[1]).resolve())
class Line(lc.ValidationModel):
    qty: Annotated[lc.Int64,lc.Ge(1)]

class Split: pass
schema=Line.compile()
public=hasattr(schema, "coerce_rows")
stats={}
for n in (65536,4096):
    rows=[{"qty":3} for i in range(n)]
    template={"qty":3}
    if n>=8192:
        for i in range(32):
            template=Split().__dict__
            template["qty"]=3
    def copies():
        output=order.bulk(template,n,1)
        for i,j in enumerate(range(6144,n,12288)) if n>12288 else ():
            output[-i-1],output[j]=output[j],output[-i-1]
        return output
    def verify():
        return record_probe.probe(rows,template,0)
    def original():
        return schema.coerce_rows(rows)
    def revised():
        return lc.records(rows).normalize(schema,coerce=True)
    def sample(fn):
        a=perf_counter_ns()
        result=fn()
        return perf_counter_ns()-a
    for key,fn in [("call",original if public else revised),("copies",copies),("scan",verify),("repeat",original if public else revised)]:
        for _ in range(25):sample(fn)
        start=getrusage(RUSAGE_SELF).ru_minflt
        ns=[sample(fn) for _ in range(31)]
        faults=(getrusage(RUSAGE_SELF).ru_minflt-start)/len(ns)
        stats[f"{n}.{key}"]={"ns":ns,"mean_minor":faults}
        print(n,key,round(median(ns)/n,2),round(faults,1))
    values=copies()
    assert values==rows and len(set(map(id,values)))==n and set(map(id,values)).isdisjoint(map(id,rows))
    values[-1].clear()
    assert values[0]==rows[-1]=={"qty":3}
    del values
Path(sys.argv[3]).write_text(json.dumps(stats)+"\n")
