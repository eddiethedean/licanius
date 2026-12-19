"""Classify allocation overhead in the real benchmark worker."""
import sys, json, os, gc
from itertools import permutations
from statistics import median
from resource import getrusage,RUSAGE_SELF
from pathlib import Path
from time import perf_counter_ns
base=Path(__file__).resolve().parent
sys.path.insert(0,str(base.parents[1]/'benchmarks'))
sys.path.insert(0,sys.argv[1])
import run_phase_12 as h
import licanius as lc
n=int(os.environ.get("ROWS","65536"))
model,decl,source,_,method,opts,_,_,expected,output,count=h.prepare(lc,None,'records','normalize_unchanged',n,h.WIDE_ARROW_COLUMNS)
schema=model.compile(**decl)
src=source()
compat=h.legacy(schema,raw=True)
def public(s):
    return lc.records(s).normalize(schema,coerce=True)
def wrapper(s):
    return compat.coerce_rows(s,max_errors=100)
label=sys.argv[2]
choice=sys.argv[3]
def time_call():
    call=wrapper if label=='wrapper' else public
    def timed():
        start=perf_counter_ns()
        res=call(src)
        elapsed=perf_counter_ns()-start
        if label=='wrapper':
            report,values=h.pair_for(schema,res)
        else:
            report,values=res
        assert report.valid and report.rows_examined==n and type(values) is list and len(values)==n
        return elapsed
    res=call(src)
    assert res[1]==src and res[1][0] is not res[1][-1] and res[1][0] is not src[0]
    del res
    resident=lambda:int(Path("/proc/self/statm").read_text().split()[1])*4
    low=resident()
    warm=[timed() for i in range(25)]
    before=getrusage(RUSAGE_SELF)
    samples=[timed() for i in range(31)]
    after=getrusage(RUSAGE_SELF)
    return {"low":low,"end":resident(),"ns":samples,"minor":(after.ru_minflt-before.ru_minflt)/31,"system_us":1e6*(after.ru_stime-before.ru_stime)/31}
r=time_call()
print(choice,label,round(median(r['ns'])/1000),round(r['minor']),round(r["system_us"]),r["end"]-r["low"],flush=True)
Path(sys.argv[4]).write_text(json.dumps(r)+"\n")
