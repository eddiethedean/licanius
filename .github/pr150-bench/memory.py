import sys,resource,json,os,gc
from time import perf_counter_ns
from statistics import median
from pathlib import Path
from typing import Annotated
base=Path(__file__).resolve().parent
sys.path.insert(0,str(base))
sys.path.insert(0,sys.argv[1])
import licanius as lc
import order
class Line(lc.ValidationModel):
    qty: Annotated[lc.Int64,lc.Ge(1)]
schema=Line.compile()
class Row: pass
for _ in range(32):
    d=Row().__dict__
    d['qty']=3
normal={'qty':3}
def timeit(call,n,count=21):
    results=[]
    for k in range(9+count):
        c1=gc.get_stats()
        before=resource.getrusage(resource.RUSAGE_SELF)
        t=perf_counter_ns()
        rows=call()
        elapsed=perf_counter_ns()-t
        after=resource.getrusage(resource.RUSAGE_SELF)
        c2=gc.get_stats()
        if k==0 and isinstance(rows,list):
            assert rows==src and len(set(map(id,rows)))==n and set(map(id,rows)).isdisjoint(map(id,src))
        t=perf_counter_ns()
        del rows
        dt=perf_counter_ns()-t
        if k>=9: results.append([elapsed,dt,after.ru_minflt-before.ru_minflt,round(1e6*(after.ru_stime-before.ru_stime)),sum(y['collections']-x['collections'] for x,y in zip(c1,c2))])
    return results
all_info={}
for n in (65536,4096,8192,16384,32768,131072):
    src=[{'qty':3} for i in range(n)]
    old=hasattr(schema,'coerce_rows')
    call=(lambda:schema.coerce_rows(src)) if old else (lambda:lc.records(src).normalize(schema,coerce=True))
    calls={"public":call}
    if n in (65536,4096) and not old:
        calls["scan"]=lambda:lc.records(src).validate(schema)
        calls["split"]=lambda:order.fill(src,d,0,1024)
        calls["combined"]=lambda:order.fill(src,normal,0,1024)
        if sys.argv[3]=="full":
            for mode,blocks in [(1,[16,64,256,1024,n]),(2,[32,256,1024]),(3,[1024]),(4,[1024,n]),(5,[1024,n])]:
                for block in blocks:
                    calls[f'{mode}.{block}']=lambda m=mode,k=block:order.fill(src,d,m,k)
            calls["split-again"]=calls["split"]
            calls["public-again"]=call
    for label,fn in calls.items():
        res=timeit(fn,n)
        all_info[f'{n}.{label}']=res
        ns,dt,flt,st,c=map(median,zip(*res))
        print(n, label,round(ns/n,1), round(dt/n,1),flt,st,c,flush=True)
    del src
Path(sys.argv[2]).write_text(json.dumps(all_info)+"\n")
