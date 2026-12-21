"""Time private output discarded at a late change, separate from the uniform case."""
import json, sys, subprocess
from pathlib import Path
from statistics import median as m
from time import perf_counter_ns
from typing import Annotated
if len(sys.argv)==2:
    root=Path(sys.argv[1])
    data=[]
    for i in range(6):
        names=['previous','baseline','candidate']
        names=names[i%3:]+names[:i%3]
        if i>=3: names.reverse()
        data.append({name:json.loads(subprocess.check_output([sys.executable,'-I','-S',__file__,str(root/name),name])) for name in names})
    (root/'evidence/late-change.json').write_text(json.dumps(data))
    for c in data[0]['candidate']:
        print(c,*(round(m(m(x[b][c]) for x in data)/1e3,1) for b in ('baseline','previous','candidate')))
    sys.exit()
sys.path.insert(0,sys.argv[1])
import licanius as lc
class Line(lc.ValidationModel):
    qty: Annotated[lc.Int64,lc.Ge(1)]
schema=Line.compile()
n=65536
source=[{'qty':3} for _ in range(n)]
stats={}
for case,value in [('failure',0),('conversion','4'),('distinct',4),('uniform',3)]:
    source[-1]['qty']=value
    def call():
        if sys.argv[2]=='baseline': return schema.coerce_rows(source)
        return lc.records.read(source).normalize(schema,coerce=True)
    report,data=call()
    assert report.rows_examined==n and report.error_count==int(case=='failure')
    if case=='failure':
        assert data is None and report.errors[0].row==n-1
    else:
        assert data==[{'qty':3}]*(n-1)+[{'qty':int(value)}]
        if sys.argv[2]!='baseline':
            assert len(set(map(id,data)))==n
            data[-1]['qty']=9
    assert source[-1]['qty']==value and source[0]=={'qty':3}
    del report,data
    times=[]
    for _ in range(40):
        t=perf_counter_ns()
        result=call()
        times.append(perf_counter_ns()-t)
        del result
    stats[case]=times[19:]
print(json.dumps(stats))
