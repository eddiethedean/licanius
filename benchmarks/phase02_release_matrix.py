#!/usr/bin/env python3
"""Extended 0.2 release matrix; deterministic data, fresh processes, exact oracles.

Run with an installed 0.2 wheel and the actually published 0.1 baseline in
separate site directories. The peer matrix remains run_phase_02.py.
"""
from __future__ import annotations

import argparse
import gc
import importlib.metadata
import itertools
import json
import os
import platform
import random
import statistics
import subprocess
import sys
import time
from pathlib import Path
from typing import Annotated

import psutil

from run_phase_02 import (
    build_licanius_model, cpu_model, file_sha256, parent_run,
    prepare_arrow, pyarrow_count, polars_count,
)

WIDTHS = ("UInt8", "UInt16", "UInt32", "UInt64", "Int8", "Int16", "Int32",
          "Int64", "Float32", "Float64", "Bool")
CAPS = (0, 1, 100)
SIZES = (10_000, 1_000_000)
SCENARIOS = {}


def add(group, **case):
    name = group + ":" + ":".join(str(v) for v in case.values())
    SCENARIOS[name] = {"group": group, **case}


for n, pattern, cap in itertools.product((0, 10_000, 100_000, 1_000_000, 5_000_000),
                                         ("valid",), CAPS):
    add("primitive", n=n, pattern=pattern, cap=cap)
for pattern, cap in itertools.product(("dense", "sparse"), CAPS):
    add("primitive", n=1_000_000, pattern=pattern, cap=cap)
for width, n, pattern, cap in itertools.product((1, 3, 11, 16), SIZES,
                                               ("valid", "dense", "sparse"), CAPS):
    add("width", n=n, width=width, pattern=pattern, cap=cap, rules="range")
for n, rules in itertools.product(SIZES, ("range", "eqne", "multiple", "combined")):
    for path in ("arrow", "rows"):
        add("rules", n=n, width=11, pattern="valid", cap=100, rules=rules, path=path)
for n, pattern, source in itertools.product((100_000, 500_000), ("valid", "late", "dense"), ("list", "generator")):
    add("typed", n=n, pattern=pattern, source=source, cap=100)
for width, n, order in itertools.product((1, 4, 11, 16), (1, 10_000, 100_000, 500_000), ("ordered", "shuffled")):
    add("lookup", n=n, width=width, order=order, pattern="valid")
for width, pattern in itertools.product((1, 4, 11, 16), ("missing", "extra", "sparse")):
    add("lookup", n=100_000, width=width, order="shuffled", pattern=pattern)
for n, conversion, tokens, mode in itertools.product((100_000, 500_000), (0, 10, 100),
                                                     ("repeated", "unique"), ("report", "output")):
    if conversion == 0 and tokens == "repeated":
        continue
    add("coercion", n=n, conversion=conversion, tokens=tokens, mode=mode, pattern="valid", cap=100)
for n, pattern, mode, cap in itertools.product((100_000, 500_000), ("late", "dense"),
                                               ("report", "output"), CAPS):
    add("coercion", n=n, conversion=100, tokens="unique", mode=mode, pattern=pattern, cap=cap)
for n, pattern, conversion in itertools.product((100_000, 500_000), ("late", "dense"), (False, True)):
    add("peer-invalid", n=n, pattern=pattern, conversion=conversion, cap=100)
for n, mode in itertools.product((100_000, 1_000_000, 5_000_000), ("strict", "report", "output")):
    add("memory", n=n, mode=mode, cap=100)
for width, kind in itertools.product((1, 4, 11, 16), ("cold", "warm", "clear")):
    add("compile", width=width, kind=kind, n=0)


def prefix_dense(n, names, cap, code="lower_bound"):
    return [(i, name, code) for i in range(min(n, cap)) for name in names][:cap]


def report_check(report, n, count, prefix, capacity):
    assert report.rows_examined == n
    assert report.error_count == count and report.valid == (count == 0)
    assert [(e.row, e.field, e.code) for e in report.errors] == prefix
    assert report.workspace.managed_bytes == capacity
    assert sum(v for _, v in report.workspace.categories) == capacity
    return {"rows_examined": n, "error_count": count, "prefix": prefix,
            "managed_bytes": capacity, "categories": dict(report.workspace.categories)}


def model(li, declarations):
    return type("BenchModel", (li.ValidationModel,), {"__annotations__": declarations})


def wide_declarations(li, width, rules):
    declarations = {}
    for i in range(width):
        name, kind = f"field_{i}", WIDTHS[i % len(WIDTHS)]
        typ = getattr(li, kind)
        one = 2.0 if kind.startswith("Float") else 2
        if kind == "Bool":
            annotation = Annotated[typ, li.Eq(True)]
        else:
            args = {"range": (li.Ge(one), li.Le(one * 4)),
                    "eqne": (li.Eq(one * 2), li.Ne(one * 3)),
                    "multiple": (li.MultipleOf(one),),
                    "combined": (li.Ge(one), li.Le(one * 4), li.Ne(one * 3), li.MultipleOf(one))}[rules]
            annotation = Annotated[typ, *args]
        declarations[name] = annotation
    return declarations


def estimate(schema, reader, cap, li, call, *, coerce=False, output=False):
    e = reader.estimate_workspace(schema, operation="normalize" if output else "validate",
                                  coerce=coerce, options=li.ValidationOptions(max_errors=cap))
    assert sum(v for _, v in e.categories) == e.required_bytes
    try:
        call(e.required_bytes - 1)
    except li.MemoryBudgetError as exc:
        assert exc.required_bytes == e.required_bytes
    else:
        raise AssertionError("one-byte-short budget unexpectedly succeeded")
    return e


def prepare(case, engine, package_path):
    if package_path:
        sys.path.insert(0, package_path)
    import licanius as li

    n, group = case["n"], case["group"]
    cap = case.get("cap", 100)
    metadata = {"case": case, "rows": n, "cap": cap, "version": importlib.metadata.version("licanius"),
                "source": str(li.__file__), "workers": 1}
    if group == "primitive":
        import numpy as np
        import pyarrow as pa
        pa.set_cpu_count(1)
        names = ("employee_id", "age", "salary")
        pattern = case["pattern"]
        if pattern == "sparse":
            ids = np.arange(1, n + 1, dtype=np.uint64)
            ages = np.full(n, 35, dtype=np.uint8)
            salaries = np.full(n, 1000.0)
            mask = np.arange(n) % 997 == 0
            salaries[-1] = -1.0
            mask[-1] = False
            table = pa.table(dict(zip(names, (pa.array(ids), pa.array(ages), pa.array(salaries, mask=mask)))))
        else:
            table = prepare_arrow(n, pattern == "dense")
        count = 3*n if pattern == "dense" else int(pattern == "sparse")
        prefix = prefix_dense(n, names, cap) if pattern == "dense" else ([(n-1, "salary", "lower_bound")][:cap] if count else [])
        if engine in ("pyarrow", "polars"):
            if engine == "pyarrow":
                call = lambda: pyarrow_count(table, nullable_salary=pattern == "sparse")
            else:
                import polars as pl
                frame = pl.from_arrow(table)
                call = lambda: polars_count(frame, nullable_salary=pattern == "sparse")
            def verify(result):
                assert result == count
                return {"error_count": count, "ordered_details": False}
            return call, verify, metadata
        if pattern == "sparse":
            schema = model(li, {"employee_id": Annotated[li.UInt64, li.Range(1, 1_000_000_000)],
                                "age": Annotated[li.UInt8, li.Range(18, 120)],
                                "salary": Annotated[li.Float64, li.Range(0.0, 1e9)] | None}).compile()
        else:
            schema = build_licanius_model(li, with_active=False)
        run = lambda budget: li.arrow.read(table).validate(
            schema, options=li.ValidationOptions(max_errors=cap, max_workspace_bytes=budget)
        )
        e = estimate(schema, li.arrow.read(None), cap, li, run)
        if n in (100_000, 1_000_000, 5_000_000) and cap == 100:
            assert e.required_bytes <= 65536

    elif group in ("width", "rules"):
        import numpy as np
        import pyarrow as pa
        declarations = wide_declarations(li, case["width"], case["rules"])
        names = tuple(declarations)
        kinds = [WIDTHS[i % len(WIDTHS)] for i in range(len(names))]
        pattern = case["pattern"]
        path = case.get("path", "arrow")
        # Dense rows fail every column; sparse rows exercise a later column's earlier
        # coordinate outranking an earlier column's later coordinate.
        value = lambda k: True if k == "Bool" else (4.0 if k.startswith("Float") else 4)
        bad = lambda k: False if k == "Bool" else (0.0 if k.startswith("Float") else 0)
        code = lambda k: "not_equal" if k == "Bool" else "lower_bound"
        failures = {(n-1, 0), (0, len(names)-1)} if pattern == "sparse" else set()
        count = n*len(names) if pattern == "dense" else len(failures)
        prefix = ([(i, names[j], code(k)) for i in range(min(cap, n)) for j, k in enumerate(kinds)][:cap]
                  if pattern == "dense" else [(i,names[j],code(kinds[j])) for i,j in sorted(failures)][:cap])
        if pattern == "sparse":
            declarations = {name: annotation | None for name, annotation in declarations.items()}
        schema = model(li, declarations).compile()
        if path == "arrow":
            columns = {}
            for j, (name, k) in enumerate(zip(names, kinds)):
                dtype = np.bool_ if k == "Bool" else getattr(np, k.lower())
                # Nonzero slice offsets, two chunks, deterministic null payloads.
                a = np.full(n+7, bad(k) if pattern == "dense" else value(k), dtype=dtype)
                mask = np.zeros(n+7, dtype=bool)
                if pattern == "sparse":
                    mask[8::17] = True
                    for i, index in failures:
                        if j == index:
                            a[i+7] = bad(k)
                            mask[i+7] = False
                arr = pa.array(a, mask=mask).slice(7, n)
                columns[name] = pa.chunked_array([arr.slice(0,n//2), arr.slice(n//2)])
            source = pa.table(columns)
            metadata["layout"] = "offset 7, two chunks; sparse uses nullable fields"
            reader = li.arrow.read(None)
            run = lambda budget: li.arrow.read(source).validate(
                schema, options=li.ValidationOptions(max_errors=cap, max_workspace_bytes=budget)
            )
        else:
            row = {name:value(k) for name,k in zip(names,kinds)}
            source = [dict(row) for _ in range(n)]
            reader = li.records.read([])
            run = lambda budget: li.records.read(source).validate(
                schema, options=li.ValidationOptions(max_errors=cap, max_workspace_bytes=budget)
            )
        e = estimate(schema, reader, cap, li, run)

    elif group == "peer-invalid":
        from run_phase_02 import build_peers
        import msgspec
        from pydantic import ValidationError as PydanticError

        coerce = case["conversion"]
        pattern = case["pattern"]
        count = n if pattern == "dense" else 1
        source = []
        for i in range(n):
            row = {"employee_id": i+1, "age": 35, "salary": 1000.0, "active": True}
            if coerce:
                row = {k: str(v).lower() for k, v in row.items()}
            if pattern == "dense" or i == n-1:
                row["age"] = "bad" if coerce else 0
            source.append(row)
        prefix = [(i, "age", "invalid_token" if coerce else "lower_bound")
                  for i in (range(min(n, cap)) if pattern == "dense" else (n-1,))]
        if engine == "current":
            schema = build_licanius_model(li, with_active=True)
            run = lambda budget: li.records.read(source).validate(
                schema, coerce=coerce, options=li.ValidationOptions(max_errors=cap, max_workspace_bytes=budget)
            )
            e = estimate(schema, li.records.read([]), cap, li, run, coerce=coerce)
        else:
            peers = build_peers()
            strictness = "lax" if coerce else "strict"
            if engine == "pydantic-discard":
                validate = peers[f"pydantic_{strictness}_row"].model_validate
                exc = PydanticError
            elif engine == "msgspec-discard":
                validate = lambda row: msgspec.convert(row, type=peers["msgspec_row"], strict=not coerce)
                exc = msgspec.ValidationError
            elif engine == "pydantic-batch":
                def call():
                    try:
                        peers[f"pydantic_{strictness}_adapter"].validate_python(source, strict=not coerce)
                    except PydanticError as exc:
                        return exc.error_count()
                    raise AssertionError("invalid peer workload was accepted")
            elif engine == "msgspec-batch":
                def call():
                    try:
                        msgspec.convert(source, type=peers["msgspec_type"], strict=not coerce)
                    except msgspec.ValidationError:
                        return True
                    raise AssertionError("invalid peer workload was accepted")
            else:
                raise ValueError(engine)
            if engine.endswith("discard"):
                def call():
                    failed = 0
                    for row in source:
                        try:
                            validate(row)
                        except exc:
                            failed += 1
                    return failed
            def verify(result):
                if engine == "msgspec-batch":
                    assert result is True
                    return {"rejected": True, "all_errors_counted": False, "semantic_gap": "fail-fast rejection"}
                assert result == count
                return {"error_count": count, "semantic_gap": "one invalid field per invalid record; no bounded ordered prefix"}
            return call, verify, metadata

    elif group == "lookup":
        names = tuple(f"field_{i}" for i in range(case["width"]))
        schema = model(li, {name: Annotated[li.UInt8, li.Ge(1)] for name in names}).compile()
        order = list(names)
        if case["order"] == "shuffled":
            random.Random(20261201).shuffle(order)
        source = [dict.fromkeys(order, 4) for _ in range(n)]
        pattern = case["pattern"]
        count = int(pattern != "valid")
        prefix = []
        if pattern == "missing":
            source[-1].pop(names[0]); prefix = [(n-1,names[0],"missing_field")]
        elif pattern == "extra":
            source[-1]["extra"] = 4; prefix = [(n-1,"extra","extra_field")]
        elif pattern == "sparse":
            source[-1][names[0]] = 0; prefix = [(n-1,names[0],"lower_bound")]
        run = lambda budget: li.records.read(source).validate(
            schema, options=li.ValidationOptions(max_errors=cap, max_workspace_bytes=budget)
        )
        e = estimate(schema, li.records.read([]), cap, li, run)

    elif group in ("typed", "coercion", "memory"):
        schema = build_licanius_model(li, with_active=True)
        names = ("employee_id", "age", "salary", "active")
        pattern = case.get("pattern","valid")
        mode = case.get("mode","strict")
        coerce, output = mode in ("report","output"), mode == "output"
        conversion = case.get("conversion",100 if coerce else 0)
        repeated = case.get("tokens","repeated") == "repeated"
        canonical = {"employee_id":1,"age":35,"salary":1000.0,"active":True}
        text = {"employee_id":"1","age":"35","salary":"1000.0","active":"true"}
        if group == "memory":
            # Same source strategy at all three sizes and modes. Repeated existing
            # dictionaries isolate the output list/dict allocation from input size.
            source = [text if coerce else canonical] * n
            metadata["source_strategy"] = "prepared list with shared source row"
        else:
            source = []
            for i in range(n):
                row = {"employee_id":1 if repeated and coerce else i+1,"age":35,
                       "salary":1000.0 if repeated or not coerce else 1000.0+i,"active":True}
                if i < n*conversion//100:
                    row = {k:str(v).lower() for k,v in row.items()}
                if pattern == "dense" or (pattern == "late" and i == n-1):
                    row["age"] = "bad" if coerce else 0
                source.append(row)
        count = n if pattern == "dense" else int(pattern == "late")
        code = "invalid_token" if coerce else "lower_bound"
        prefix = ([(i,"age",code) for i in range(min(n,cap))] if pattern == "dense"
                  else [(n-1,"age",code)][:cap] if count else [])
        if output:
            run = lambda budget: li.records.read(source).normalize(
                schema, coerce=True, options=li.ValidationOptions(max_errors=cap, max_workspace_bytes=budget)
            )
        else:
            run = lambda budget: li.records.read(
                (row for row in source) if case.get("source") == "generator" else source
            ).validate(
                schema, coerce=coerce, options=li.ValidationOptions(max_errors=cap, max_workspace_bytes=budget)
            )
        e = estimate(schema, li.records.read([]), cap, li, run, coerce=coerce, output=output)

        def verify(result):
            r, normalized = result if output else (result,None)
            verified = report_check(r,n,count,prefix,e.required_bytes)
            if output:
                if count:
                    assert normalized is None
                elif conversion == 0:
                    assert normalized == source and normalized is not source
                    assert all(a is not b for a, b in zip(normalized, source, strict=True))
                else:
                    assert normalized is not source and normalized[0] is not source[0]
                    for i in {0,n-1,n*conversion//100-1}:
                        assert tuple(map(type,normalized[i].values())) == (int,int,float,bool)
                        assert normalized[i]["age"] == 35
                        assert normalized[i]["employee_id"] == (1 if repeated else i+1)
                        if i >= n*conversion//100:
                            assert normalized[i] is not source[i]
                        else:
                            assert isinstance(source[i]["employee_id"],str)
                verified["output_identity_checked"] = True
            return verified
        return lambda: run(e.required_bytes),verify,{**metadata,"managed_bytes":e.required_bytes,"source_rows":len(source)}

    else:
        declarations = wide_declarations(li,case["width"],"range")
        cls = model(li,declarations)
        cached = cls.compile()
        def call():
            if case["kind"] == "cold":
                return model(li,declarations).compile()
            if case["kind"] == "clear":
                cls.clear_schema_cache()
            return cls.compile()
        def verify(r):
            assert r.fields == tuple(declarations)
            if case["kind"] == "warm":
                assert r is cached
            return {"fields":len(r.fields)}
        return call,verify,metadata

    return lambda: run(e.required_bytes),lambda r: report_check(r,n,count,prefix,e.required_bytes),{**metadata,"managed_bytes":e.required_bytes,"categories":dict(e.categories)}


def worker(args):
    call,verify,metadata = prepare(SCENARIOS[args.scenario],args.engine,args.package_path)
    # Independent expected count and prefix are checked before timing and after each call.
    if args.warmups:
        verify(call())
    for _ in range(args.warmups):
        verify(call())
    gc.collect()
    print(json.dumps({"phase":"ready","scenario":args.scenario,"engine":args.engine,
                      "gc_enabled":gc.isenabled(),**metadata}),flush=True)
    assert sys.stdin.readline().strip() == "START"
    times=[]
    for _ in range(args.repetitions):
        start=time.perf_counter_ns(); result=call(); times.append(time.perf_counter_ns()-start)
        verification=verify(result); del result
    hwm = getattr(psutil.Process().memory_info(), "peak_wset", None)
    try:
        import resource
        hwm = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        if sys.platform != "darwin":
            hwm *= 1024
    except ImportError:
        pass
    print(json.dumps({"phase":"result","timings_ns":times,"median_ns":statistics.median(times),
                      "verification":verification,"rss_hwm_bytes":hwm}),flush=True)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--worker",action="store_true")
    p.add_argument("--scenario",choices=SCENARIOS)
    p.add_argument("--engine",default="current")
    p.add_argument("--package-path")
    p.add_argument("--current-site",type=Path)
    p.add_argument("--current-wheel",type=Path)
    p.add_argument("--v01-site",type=Path)
    p.add_argument("--v01-wheel",type=Path)
    p.add_argument("--processes",type=int,default=3)
    p.add_argument("--warmups",type=int,default=2)
    p.add_argument("--repetitions",type=int,default=5)
    p.add_argument("--rss-interval-ms",type=float,default=0.5)
    p.add_argument("--groups",nargs="+")
    p.add_argument("--output",type=Path)
    a=p.parse_args()
    if a.worker:
        worker(a); return
    if not all((a.current_site,a.current_wheel,a.v01_site,a.v01_wheel,a.output)):
        p.error("candidate and published baseline artifacts/sites and output required")
    env={**os.environ,"POLARS_MAX_THREADS":"1","OMP_NUM_THREADS":"1","OPENBLAS_NUM_THREADS":"1"}
    cases=[]
    for scenario,case in SCENARIOS.items():
        if a.groups and case["group"] not in a.groups:
            continue
        cases.append((scenario,"current",str(a.current_site)))
        if case["group"] == "peer-invalid":
            cases.extend((scenario, engine, str(a.current_site)) for engine in
                         ("pydantic-discard", "pydantic-batch", "msgspec-discard", "msgspec-batch"))
        if case["group"] == "primitive":
            cases.append((scenario,"baseline",str(a.v01_site)))
            if case["cap"] == 0:
                cases.extend((scenario,engine,str(a.current_site)) for engine in ("pyarrow","polars"))
    rng=random.Random(20261201); rng.shuffle(cases)
    result={"source_commit":subprocess.check_output(["git","rev-parse","HEAD"],text=True).strip(),
            "command":[sys.executable,*sys.argv],"host":platform.platform(),"processor":cpu_model(),
            "ram_bytes":psutil.virtual_memory().total,"logical_cpus":psutil.cpu_count(),
            "load_start":os.getloadavg() if hasattr(os,"getloadavg") else None,
            "github_run_id":os.getenv("GITHUB_RUN_ID"),"python":platform.python_version(),
            "dependencies":{n:importlib.metadata.version(n) for n in ("pyarrow","polars","numpy","psutil","pydantic","msgspec")},
            "artifact_sha256":{"current":file_sha256(a.current_wheel),"published_0.1.0":file_sha256(a.v01_wheel)},
            "configuration":{"processes":a.processes,"warmups":a.warmups,"repetitions":a.repetitions,"rss_interval_ms":a.rss_interval_ms,"shuffle_seed":20261201},
            "timing_runs":[],"rss_runs":[]}
    script=Path(__file__).resolve()
    for i,(scenario,engine,site) in enumerate(cases,1):
        for index in range(a.processes):
            record=parent_run(script,scenario,engine,site,index,a.warmups,a.repetitions,a.rss_interval_ms,env)
            result["timing_runs"].append(record)
        if SCENARIOS[scenario]["group"] == "memory" or (SCENARIOS[scenario]["group"]=="primitive" and SCENARIOS[scenario]["cap"]==100 and engine=="current"):
            for index in range(a.processes):
                result["rss_runs"].append(parent_run(script,scenario,engine,site,index,0,1,a.rss_interval_ms,env))
        a.output.parent.mkdir(parents=True,exist_ok=True)
        a.output.write_text(json.dumps(result,indent=2)+"\n")
        print(f"{i}/{len(cases)} {scenario} {engine}",flush=True)
    result["load_end"]=os.getloadavg() if hasattr(os,"getloadavg") else None
    a.output.write_text(json.dumps(result,indent=2)+"\n")


if __name__ == "__main__":
    main()
