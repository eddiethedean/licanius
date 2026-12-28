"""Run from the candidate npm project with Arrow JS and installed Python, numpy, psutil and PyArrow.

Pass the previous Python interpreter and previous npm project as arguments.
Each fixture is built once. A separate parent samples RSS after two warmups.
"""
import json
import os
from pathlib import Path
import resource
import select
import subprocess
import sys
import tempfile
import time
from typing import Annotated

import licanius as lc
import licanius.arrow as arrow
import numpy as np
import pyarrow as pa

Positive = Annotated[lc.Int32, lc.Gt(0)]
CONTROLS = ("list", "struct", "scalar", "convert")


def fixture(kind, n):
    i = np.arange(n, dtype=np.int32)
    ones = np.ones(n, dtype=np.int32)
    if kind.startswith("map"):
        width = int(kind.split("-")[1])
        offsets = np.arange(0, n + 1, width, dtype=np.int32)
        values = pa.MapArray.from_arrays(offsets, pa.array(i), pa.array(ones))
        policy = arrow.MapOptions(unique_keys=kind.endswith("on"))
        return Annotated[arrow.Map[lc.Int32, Positive], policy], values, n
    if kind in ("dense", "dense-skew", "sparse", "sparse-skew"):
        dense = kind.startswith("dense")
        union = arrow.DenseUnion if dense else arrow.SparseUnion
        typ = union[Annotated[Positive, arrow.Variant(0, "a")],
                    Annotated[Positive, arrow.Variant(1, "b")]]
        tags = (i % (100 if kind.endswith("skew") else 2) == 0).astype(np.int8)
        ids = pa.array(tags)
        if dense:
            offsets = np.where(tags, tags.cumsum(), (1 - tags).cumsum()) - 1
            children = [pa.array(ones[tags == tag]) for tag in (0, 1)]
            values = pa.UnionArray.from_dense(ids, pa.array(offsets, pa.int32()), children, ["a", "b"])
        else:
            values = pa.UnionArray.from_sparse(ids, [pa.array(ones), pa.array(ones.copy())], ["a", "b"])
        return typ, values, n if dense else 2 * n
    if kind == "struct":
        class Item(arrow.Model):
            qty: Positive
        return Item, pa.StructArray.from_arrays([pa.array(ones)], ["qty"]), n
    if kind in ("scalar", "convert"):
        typ = Positive if kind == "convert" else Annotated[arrow.Utf8View, lc.MinLength(1)]
        return typ, pa.array(["123"] * n, pa.string_view()), n
    if kind in ("list", "large", "fixed", "contiguous", "reversed"):
        child = pa.array(np.ones(2*n, dtype=np.int32))
        if kind == "fixed":
            return Annotated[list[Positive], arrow.FixedSizeList(2)], pa.FixedSizeListArray.from_arrays(child, 2), len(child)
        if kind in ("contiguous", "reversed"):
            starts = 2 * (i if kind == "contiguous" else i[::-1])
            return arrow.ListView[Positive], pa.ListViewArray.from_arrays(starts, ones*2, child), len(child)
        layout, array = (list, pa.ListArray) if kind == "list" else (arrow.LargeList, pa.LargeListArray)
        return layout[Positive], array.from_arrays(np.arange(n+1)*2, child), len(child)
    large = kind == "largeview"
    layout, array = (arrow.LargeListView, pa.LargeListViewArray) if large else (arrow.ListView, pa.ListViewArray)
    starts = i % 2
    sizes = ones * 2
    child = [2, 0, 3, 4, 5]
    mask = None
    if kind == "repeated":
        starts = ones * 0
    if kind in ("sparse-errors", "last", "masked"):
        starts = np.where(i % 1000 == 0 if kind == "sparse-errors" else i == n-1, 0, 2)
        if kind == "masked":
            mask = pa.array(i == n-1)
    if kind == "empty":
        sizes *= 0
    if kind == "padded":
        child += [3] * n
    if kind == "valid":
        child[1] = 1
    typ = layout[Positive]
    return typ if mask is None else typ | None, array.from_arrays(
        starts, sizes, pa.array(child, pa.int32()), mask=mask), len(child)


def prepare(folder, kind, rows):
    batches = []
    slots = 0
    for start in range(0, rows, 50000):
        typ, array, count = fixture("valid" if kind == "last" and rows-start > 50000 else kind, min(rows-start, 50000))
        batches.append(pa.record_batch({"x": array}))
        slots += count
    model = type("Order", (arrow.Model,), {"__annotations__": {"x": typ}})
    (folder / "model").write_bytes(lc.export_contract(model.compile()))
    with pa.ipc.new_stream(str(folder / "data"), batches[0].schema) as writer:
        for batch in batches:
            writer.write_batch(batch)
    # Map sweeps hold entry count constant while changing the parent count.
    rows = sum(batch.num_rows for batch in batches)
    errors = {"last": 1, "sparse-errors": rows//1000}.get(kind, 0)
    if kind in ("view", "largeview", "repeated", "padded"):
        errors = rows
    expected = []
    for j in range(min(errors, 100)):
        row = rows-1 if kind == "last" else j*1000 if kind == "sparse-errors" else j
        index = 1 - row % 2 if kind in ("view", "largeview", "padded") else 1
        expected.append([row, ["x", index], "lower_bound"])
    (folder / "expected").write_text(json.dumps([rows, errors, expected, kind == "convert"]))
    ipc_slots = None
    if isinstance(array, (pa.ListViewArray, pa.LargeListViewArray)):
        ipc_slots = sum(len(b.column(0).values) for b in pa.ipc.open_stream(str(folder / "data")))
    if kind.startswith("map-") or kind in ("dense", "dense-skew", "sparse", "sparse-skew"):
        visits = slots if kind.startswith("map-") else rows
    elif kind in ("struct", "scalar", "convert", "empty"):
        visits = 0
    else:
        visits = 2 * (rows - len(batches) if kind == "masked" else rows)
    return dict(rows=rows, errors=errors, visits=visits, physical=slots, ipc_child=ipc_slots,
                table_bytes=sum(b.get_total_buffer_size() for b in batches), ipc_bytes=(folder / "data").stat().st_size)


def worker(folder):
    rows, errors, expected, convert = json.loads((folder / "expected").read_text())
    model = lc.load_contract((folder / "model").read_bytes())
    table = pa.ipc.open_stream(str(folder / "data")).read_all()
    timings = []
    for i in range(7):
        if i == 2:
            print("ready", flush=True)
            input()
        t = time.perf_counter_ns()
        report = arrow.read(table, workers=1, text_sources={"x": arrow.Utf8View} if convert else None).validate(
            model, coerce=convert)
        timings.append(time.perf_counter_ns()-t)
        assert (report.rows_examined, report.error_count) == (rows, errors)
        assert [[e.row, list(e.path), e.code] for e in report.errors] == expected
    print(json.dumps(dict(ns=timings, managed=report.workspace.managed_bytes,
                          maxrss=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)))


NODE = """
const {loadContract} = require('licanius'), fs=require('node:fs'), assert=require('node:assert/strict');
const read = name => fs.readFileSync(process.argv[1]+'/'+name);
const [rows,errors,expected,convert]=JSON.parse(read('expected'));
const model=loadContract(read('model')), data=read('data'), ns=[];
const arrow=process.argv[2]==='table' ? require('apache-arrow') : null;
const table=arrow && arrow.tableFromIPC(data);
const serialization=[];
const opts=convert ? {workers:1,coerce:true,textSources:{x:'Utf8View'}} : {workers:1};
let r;
for(let i=0;i<7;i++){
  if(i===2){console.log('ready');fs.readSync(0,Buffer.alloc(1),0,1,null);}
  const start=process.hrtime.bigint();
  r=table ? model.validateTable(table,opts) : model.validateIpc(data,opts);
  ns.push(Number(process.hrtime.bigint()-start));
  assert.equal(r.rowsExamined,BigInt(rows)); assert.equal(r.errorCount,BigInt(errors));
  assert.deepEqual(r.errors.map(e=>[Number(e.row),e.path,e.code]),expected);
}
if(table){
  for(let i=0;i<7;i++){
    const start=process.hrtime.bigint();
    const output=arrow.tableToIPC(table,'stream');
    serialization.push(Number(process.hrtime.bigint()-start));
    assert.equal(model.validateIpc(output,opts).errorCount,BigInt(errors));
  }
}
console.log(JSON.stringify({ns,serialization,managed:r.managedBytes,copied:r.copiedIpcBytes,maxrss:process.resourceUsage().maxRSS*1024}));
"""


def measure(cmd, cwd):
    import psutil
    with subprocess.Popen(cmd, cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as p:
        assert p.stdout.readline().strip() == b"ready"
        process = psutil.Process(p.pid)
        base = peak = process.memory_info().rss
        p.stdin.write(b"\n")
        p.stdin.flush()
        while not select.select([p.stdout], [], [], .001)[0]:
            peak = max(peak, process.memory_info().rss)
        result = json.loads(p.stdout.readline())
        assert p.wait() == 0
    return dict(result, baseline=base, peak=peak)


def main(folder, previous, project):
    cases = [(kind, 100000) for kind in (*CONTROLS, "large", "fixed", "contiguous", "reversed",
             "largeview", "empty", "repeated", "valid", "masked", "sparse-errors", "last", "padded",
             "map-4-on", "map-4-off", "map-100-on", "map-100-off",
             "dense", "sparse", "dense-skew", "sparse-skew")]
    for kind, rows in [("view", n) for n in (50001, 100000, 1000000, 5000000)] + cases:
        info = prepare(folder, kind, rows)
        routes = ["python", "node"]
        if kind in ("fixed", "large", "dense", "sparse", "map-4-on"):
            routes.append("table")
        for route in routes:
            for rep in range(3):
                versions = [("candidate", sys.executable, os.getcwd())]
                if kind in CONTROLS:
                    versions.append(("previous", previous, project))
                for version, py, cwd in versions[::1 if rep % 2 == 0 else -1]:
                    cmd = [py, "-I", os.path.abspath(__file__), str(folder)] if route == "python" else [
                        "node", "-e", NODE, str(folder), route]
                    print(json.dumps(dict(case=kind, route=route, version=version, rep=rep,
                                          **info, **measure(cmd, cwd))), flush=True)


if __name__ == "__main__":
    if len(sys.argv) == 2:
        worker(Path(sys.argv[1]))
    else:
        with tempfile.TemporaryDirectory() as name:
            main(Path(name), *sys.argv[1:])
