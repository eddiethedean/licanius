"""Check retained sizes separately from latency. RSS is sampled at boundaries."""
from pathlib import Path
import json, resource, subprocess, sys
from typing import Annotated

if len(sys.argv) == 2:
    root = Path(sys.argv[1])
    results = {}
    for build in ('previous','candidate'):
        results[build] = [json.loads(subprocess.check_output([
            sys.executable, '-I', '-S', __file__, str(root/build), str(n)
        ])) for n in (16383,16384,32768,65536,65537,131072)]
    print(json.dumps(results))
    (root/'evidence/output_cost.json').write_text(json.dumps(results))
    sys.exit()

site, count = sys.argv[1:]
sys.path.insert(0, site)
import licanius as lc
assert Path(lc.__file__).resolve().is_relative_to(site)
class Line(lc.ValidationModel):
    qty: Annotated[lc.Int64, lc.Ge(1)]
def rss():
    return int(Path('/proc/self/statm').read_text().split()[1]) * __import__('os').sysconf('SC_PAGE_SIZE')
n=int(count)
source=[{'qty':3} for i in range(n)]
reader=lc.records.read(source)
schema=Line.compile()
workspace=reader.estimate_workspace(schema,operation='normalize',coerce=True).required_bytes
limit=64+155*n
warm=lc.records.read(source[:5]).normalize(schema,coerce=True)
before=rss()
report,data=reader.normalize(schema,coerce=True,max_output_bytes=limit)
after=rss()
assert report.valid and report.rows_examined==n and report.workspace.managed_bytes==workspace
out_bytes=sys.getsizeof(data)+sum(map(sys.getsizeof,data))
in_bytes=sys.getsizeof(source)+sum(map(sys.getsizeof,source))
assert data==source and all(type(r) is dict for r in data)
assert len(set(map(id,data)))==n and all(a is not b for a,b in zip(data,source,strict=True))
if "EPYC 7763" in Path('/proc/cpuinfo').read_text() and site.endswith('candidate'):
    if n<=65536:
        assert all(sys.getsizeof(item)==sys.getsizeof(source[0]) for item in data)
    else:
        assert sys.getsizeof(data[-1])<sys.getsizeof(source[0])
data[-1]['new']=True
assert 'new' not in source[-1] and 'new' not in data[0]
del data
released=rss()
try:
    reader.normalize(schema,coerce=True,max_output_bytes=limit-1)
except lc.LimitExceededError:
    pass
else:
    raise AssertionError
print(json.dumps(dict(rows=n,workspace=workspace,input_containers=in_bytes,output_containers=out_bytes,output_charge=limit,
                      rss_before=before,rss_retained=after,rss_released=released)))
