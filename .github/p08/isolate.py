import json,sys,subprocess,time
from pathlib import Path
from statistics import median
if len(sys.argv)==2:
    root=Path(sys.argv[1])
    pairs=[]
    for i in range(8):
        pair={}
        for side in ['baseline','candidate'][::1 if i%2==0 else -1]:
            pair[side]=json.loads(subprocess.check_output([sys.executable,'-I','-S',__file__,str(root/side),side]))
        pairs.append(pair)
        (root/'evidence/isolate.json').write_text(json.dumps(pairs))
    for case in pairs[0]['baseline']:
        print(case,median(median(p['candidate'][case])/median(p['baseline'][case]) for p in pairs))
    sys.exit()
sys.path.insert(0,sys.argv[1])
import licanius as lc
new=sys.argv[2]=='candidate'
if new:
    import licanius_records._provider as mod
else:
    import licanius_records as mod
plans=[]
original=mod._plan
def capture(*args):
    plans.append(original(*args))
    return plans[-1]
mod._plan=capture
class Inner(lc.ValidationModel):
    left:int
    right:int
class Row(lc.ValidationModel):
    inner:Inner
p=lc.RowPredicate("same",lc.Compare(lc.FieldRef("inner","left"),"==",lc.FieldRef("inner","right")))
stats={}
for name,n,period,cap,pred in [
    ('original',4096,17,100,True),('zero',4096,17,0,True),('valid',4096,0,0,True),
    ('plain',4096,0,0,False),('small',256,17,100,True),('large',32768,17,100,True),
    ('dense',4096,1,100,True),('empty',0,0,100,True)]:
    rows=[{'inner':{'left':0 if period and i%period==period-1 else 1,'right':1}} for i in range(n)]
    Row.clear_schema_cache()
    schema=Row.compile(predicates=(p,) if pred else ())
    if new:
        options=lc.ValidationOptions(max_errors=cap)
        def public(): return lc.records.read(rows).validate(schema,options=options)
    else:
        def public(): return schema.validate_rows(rows,max_errors=cap)
    count=n//period if period else 0
    report=public()
    assert report.error_count==count and [e.row for e in report.errors]==[(i+1)*period-1 for i in range(min(count,cap))]
    native=plans[-1].validate_rows
    def direct():return native(rows,max_errors=cap)
    assert direct()[2 if new else 1]==count, str(direct())[:160]
    for mode,fn in [('public',public),('native',direct)]:
        for _ in range(7):fn()
        samples=[]
        for _ in range(15):
            start=time.perf_counter_ns()
            fn()
            samples.append(time.perf_counter_ns()-start)
        stats[name+'.'+mode]=samples
print(json.dumps(stats))
