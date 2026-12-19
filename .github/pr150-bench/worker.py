from pathlib import Path
from statistics import median
from time import perf_counter_ns
from resource import getrusage,RUSAGE_SELF
import sys,json,os
base=Path(__file__).resolve().parent
sys.path.insert(0,str(base))
sys.path.insert(0,str(base.parents[1]/'benchmarks'))
sys.path.insert(0,sys.argv[1])
import run_phase_12 as h
import order
import licanius as lc
n=int(sys.argv[2])
model,decl,source,_,method,opts,_,_,expected,output,count=h.prepare(lc,None,'records','normalize_unchanged',n,h.WIDE_ARROW_COLUMNS)
schema=model.compile(**decl)
src=source()
name=sys.argv[3]
legacy=h.legacy(schema,raw=True)
class Row:pass
for _ in range(32):
    d=Row().__dict__
    d['qty']=3
regular={"qty":3}
def measure(call,how):
    def timed():
        t=perf_counter_ns()
        res=call(src)
        elapsed=perf_counter_ns()-t
        if how=="wrapper":
            report,data=h.pair_for(schema,res)
            assert report.valid and report.rows_examined==n
        if how=="public":assert res[0].valid
        return elapsed
    before=getrusage(RUSAGE_SELF)
    data=call(src)
    if how not in ('public','wrapper'):
        assert data==src and data[1] is not data[0] and data[0] is not src[0]
    del data
    samples=[timed() for i in range(56)]
    after=getrusage(RUSAGE_SELF)
    return [round(median(samples[25:])/n,2),round((after.ru_minflt-before.ru_minflt)/57),round(1e6*(after.ru_stime-before.ru_stime)/57),samples]
def run(label):
    if label=="wrapper":return measure(lambda s:legacy.coerce_rows(s,max_errors=100),label)
    if label=="public":return measure(lambda s:lc.records(s).normalize(schema,coerce=True),label)
    key,mode=label.split("-")
    template=d if key=="split" else regular
    mode=int(mode)
    return measure(lambda s:order.bulk(template,n,mode),label)
keys=['wrapper','public','split-0','split-1','split-2','combined-0','combined-1','combined-2']
if name=='reverse': keys.reverse()
data={}
for i in range(2):
    for k in keys:
        data.setdefault(k,[]).append(run(k))
        print(n,name,k,*data[k][-1][:3],flush=True)
    keys.reverse()
Path(sys.argv[4]).write_text(json.dumps(data)+"\n")
