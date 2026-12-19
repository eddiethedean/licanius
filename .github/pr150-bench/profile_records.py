from pathlib import Path
from time import perf_counter_ns
import json,sys,statistics,decimal
site=Path(sys.argv[2]).resolve()
sys.path.insert(0,str(site))
sys.path.append(str(Path(sys.argv[1]).resolve()/'benchmarks'))
import run_phase_12 as h
import licanius as lc
assert Path(lc.__file__).is_relative_to(site)
out={}
for case,n in (("normalize_unchanged",4096),("normalize_unchanged",65536),("normalize_mixed",4096),("normalize_mixed",65536)):
 model,decl,source,_,method,opts,_,_,expected,output,count=h.prepare(lc,None,'records',case,n,h.WIDE_ARROW_COLUMNS)
 s=model.compile(**decl)
 src=source()
 older=hasattr(s,method)
 if older:
    call=getattr(s,method)
    def owned():
        report, data=call(src)
        return report,[row.copy() for row in data]
    class Row:
        pass
    runs={'public':lambda:call(src),'owned':owned}
 else:
    from licanius_api import _routes as rt,_output as op
    native=[]
    orig=rt._call
    def capture(fn,*args):
        r=orig(fn,*args)
        if args and args[0] is src: native.append((fn,r))
        return r
    rt._call=capture
    try: check=lc.records(src).normalize(s,coerce=True)
    finally:rt._call=orig
    fn,raw=native[-1]
    stage=raw[1]
    output=src if case=="normalize_unchanged" else stage
    expected=[{"qty":3} for _ in src]
    build=op._native_build()
    plan=('struct',(('qty','qty',None),))
    class Row:
        pass
    runs={'public':lambda:lc.records(src).normalize(s,coerce=True),'kernel':lambda:fn(src),
          'detach':lambda:build(output,plan,2**62,0,decimal.Decimal,False,False,src,147)}
    if output is src:
        runs.update(
            split=lambda:build(src,plan,2**62,0,decimal.Decimal,False,False,src,147,Row),
            combined=lambda:build(src,plan,2**62,0,decimal.Decimal,False,False,src,147,list),
            new_dict=lambda:build(src,plan,2**62,0,decimal.Decimal,False,False,src,147,dict),
        )
 if site.name!='trial':
    runs.pop('combined',None)
    runs.pop('new_dict',None)
 runs['copy'] = lambda:[x.copy() for x in src]
 runs['map'] = lambda:list(map(dict.copy,src))
 times={key:[] for key in runs}
 for key,fn0 in runs.items():
    result=fn0() if key!='detach' or output is src else build(output.copy(),plan,2**62,0,decimal.Decimal,False,False,src,147)
    if key in ('public','owned','strict'):
        r,data=result
        assert r.valid and r.rows_examined==n and data==[{"qty":3}]*n
        if older and key=='public': assert (data is src) == (case == 'normalize_unchanged')
        else: assert data is not src and all(a is not b for a,b in zip(src,data))
        del r,data
    del result
 for loop in range(27):
    keys=list(runs)
    off=loop%len(keys)
    for key in keys[off:]+keys[:off]:
        f=runs[key]
        if key=="detach" and output is not src:
            staging=output.copy()
            f=lambda:build(staging,plan,2**62,0,decimal.Decimal,False,False,src,147)
        t=perf_counter_ns()
        r=f()
        ns=perf_counter_ns()-t
        if loop>=7: times[key].append(ns)
        del r
 out[f'{case}.{n}']=times
print(json.dumps(out))
