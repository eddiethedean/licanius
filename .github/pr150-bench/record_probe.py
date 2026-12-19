from pathlib import Path
import sys
import json
from time import perf_counter_ns
from statistics import median
import gc
from typing import Annotated
import record_probe as native

def shared(count):
    class Row:
        pass
    for _ in range(count):
        row = Row().__dict__
        row["qty"] = 3
    return row

if len(sys.argv) == 3:
    sys.path.insert(0,sys.argv[2])
    import licanius as lc
    class Order(lc.ValidationModel):
        qty: Annotated[lc.Int64, lc.Ge(1)]
    schema = Order.compile()
    assert Path(lc.__file__).is_relative_to(sys.argv[2])
for n in (4096,65536):
    src = [{'qty':3} for _ in range(n)]
    layouts = {'combined':src[0], 'split32':shared(32),'split8':shared(8),'split30':shared(30),'split26':shared(26)}
    if len(sys.argv) == 3:
        if hasattr(schema,"coerce_rows"):
            calls = {'public':lambda:schema.coerce_rows(src),'validate':lambda:schema.validate_rows(src)}
        else:
            calls = {'public':lambda:lc.records(src).normalize(schema,coerce=True),'strict':lambda:lc.records(src).normalize(schema),'validate':lambda:lc.records(src).validate(schema)}
    else:
        calls = {}
    for mode in [0,1,2,3,4,5,6,7,8,9]:
        for layout,ref in layouts.items():
            if mode not in (1,3,5) and layout!="combined": continue
            if mode!=5 and layout not in ("combined","split32"): continue
            calls[f'{mode}-{layout}'] = lambda mode=mode,ref=ref:native.probe(src,ref,mode)
    print(n, {k:sys.getsizeof(v.copy()) for k,v in layouts.items()})
    data={}
    for name,call in calls.items():
        samples=[]
        for iteration in range(32):
            t=perf_counter_ns()
            result = call()
            elapsed=perf_counter_ns()-t
            if isinstance(result,list) and name!='6-combined':
                assert result==src and result[0] is not src[0] and result[0] is not result[1]
            if iteration>=7:
                samples.append(elapsed/n)
            del result
        print(f"{name:16s} {min(samples):.1f} {median(samples):.1f}",flush=True)
        data[name]=samples
    if len(sys.argv)>1:
        Path(f"{sys.argv[1]}-{n}.json").write_text(json.dumps(data))

