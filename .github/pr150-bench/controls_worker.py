"""Compare the historical harness with direct calls on the same fixtures."""
from contextlib import nullcontext
import json,sys,statistics
from pathlib import Path
from time import perf_counter_ns
site=Path(sys.argv[2]).resolve()
sys.path.insert(0,str(site))
sys.path.append(str(Path(sys.argv[1]).resolve()/'benchmarks'))
import run_phase_12 as h
import importlib.util
spec=importlib.util.spec_from_file_location('frozen_legacy',Path(__file__).with_name('archived_routes.py'))
frozen=importlib.util.module_from_spec(spec)
sys.modules[spec.name]=frozen
spec.loader.exec_module(frozen)
import licanius as lc,pyarrow as pa
assert Path(lc.__file__).is_relative_to(site)
out={}
for route in ('records', 'json', 'arrow'):
    for case in (('empty', 'single', 'valid', 'dense') if route == 'arrow' else ('empty', 'single')):
        model,decl,source,_,method,opts,_,_,expected,output,n=h.prepare(lc,pa,route,case,4096,h.WIDE_ARROW_COLUMNS)
        assert not opts and not output
        schema=model.compile(**decl)
        src=source()
        if hasattr(schema,method):
            call=getattr(schema,method)
            reader=nullcontext()
            variants={'fresh':lambda:call(src)}
        else:
            factory=getattr(lc,route)
            reader=factory(src)
            historical=getattr(frozen.legacy(schema,raw=True),method)
            updated=getattr(h.legacy(schema,raw=True),method)
            variants={
          'fresh':lambda:factory(src).validate(schema),
          'options':lambda:factory(src).validate(schema,options=lc.ValidationOptions(max_errors=100,max_workspace_bytes=64*1024**2,summarize=False)),
          'wrapper':lambda:updated(src,max_errors=100,**opts),
          'original':lambda:historical(src,max_errors=100,**opts),
          'open':lambda:reader.validate(schema),
        }
        def check(r):
            assert r.rows_examined==n and r.error_count==len(expected)
            assert [(e.row,e.code) for e in r.errors]==expected[:100]
        data={k:[] for k in variants}
        with reader:
            for f in variants.values():
                for _ in range(25): check(f())
            for i in range(15):
                order=list(variants)
                offset=i%len(order)
                order=order[offset:]+order[:offset]
                for key in order:
                    f=variants[key]
                    elapsed=0
                    for j in range(150):
                        t=perf_counter_ns()
                        result=f()
                        elapsed+=perf_counter_ns()-t
                        if j==149: check(result)
                        del result
                    data[key].append(elapsed/150)
        out[route+'.'+case]=data
print(json.dumps(out))
