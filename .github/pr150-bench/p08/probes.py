"""Measure installed 0.13.0 reader behavior for P08."""
import argparse
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, replace
import gc
from importlib.metadata import version
import json
from pathlib import Path
import platform
from statistics import median
import sys
from time import perf_counter_ns
import tracemalloc
from typing import Annotated
import weakref

import psutil

parser = argparse.ArgumentParser()
parser.add_argument("case", choices=["settings", "diagnostics", "json"])
parser.add_argument("--adapter", choices=["records", "json", "arrow"])
parser.add_argument("--out", type=Path, required=True)
args = parser.parse_args()

started = perf_counter_ns()
if args.case == "settings":
    module = __import__(f"licanius_{args.adapter}")
else:
    import licanius as module
import_ns = perf_counter_ns() - started
import licanius_api as lc
from licanius_api import _canonical, _execution, _routes, _settings

assert version("licanius-api") == "0.13.0"
process = psutil.Process()


@contextmanager
def instrument(owner, name, count, inspect=None):
    original = getattr(owner, name)

    def wrapper(*args, **kwargs):
        count[name] += 1
        result = original(*args, **kwargs)
        if inspect is not None:
            inspect(args, result)
        return result

    setattr(owner, name, wrapper)
    try:
        yield
    finally:
        setattr(owner, name, original)


def times(fn, number, repeat=5):
    for _ in range(min(number, 10)):
        fn()
    samples = []
    for _ in range(repeat):
        before = perf_counter_ns()
        for _ in range(number):
            fn()
        samples.append((perf_counter_ns() - before) // number)
    return samples


def memory(fn):
    gc.collect()
    before = process.memory_info().rss
    tracemalloc.start()
    try:
        result = fn()
        retained, peak = tracemalloc.get_traced_memory()
        after = process.memory_info().rss
    finally:
        tracemalloc.stop()
    return result, {"python_traced_retained_bytes": retained, "python_traced_peak_bytes": peak,
                    "rss_before_bytes": before, "rss_after_bytes": after}


class Plan(lc.ValidationModel):
    qty: Annotated[lc.Int64, lc.Ge(1)]


def pack_workspace(report):
    return {"required_or_used": report.managed_bytes, "categories": dict(report.categories)}


def settings():
    adapter = args.adapter
    built_in = getattr(lc, {"records": "RecordsSettings", "json": "JsonSettings", "arrow": "ArrowSettings"}[adapter])
    counts = Counter()

    @dataclass(frozen=True, kw_only=True)
    class Plain:
        qty: int = 1
        ceiling: int = 3

    class Unconstrained(built_in):
        qty: int = 1

    class Constrained(built_in):
        qty: Annotated[int, lc.Ge(1)] = 1
        ceiling: Annotated[int, lc.Ge(1)] = 3

    class Checked(built_in):
        qty: int = 1

        @lc.settings_check
        def check(self):
            counts["callbacks"] += 1
            if self.qty > 3:
                raise ValueError("quantity above ceiling")

    native_batches = []
    def capture(args, _result):
        native_batches.append(sorted(args[1]))

    result = {}
    for cls in (Plain, built_in, Unconstrained, Constrained, Checked):
        initial = {}
        with instrument(_settings, "_native_checker", counts), instrument(_routes, "run_settings_row", counts, capture), instrument(_routes, "_call", counts):
            counts.clear()
            native_batches.clear()
            begin = perf_counter_ns()
            obj = cls()
            initial["observed_first_construct_ns_with_hooks"] = perf_counter_ns() - begin
            cls()
            replace(obj)
            initial["counters_for_three_constructions"] = dict(counts)
            initial["batches"] = list(native_batches)

            if cls is not Plain:
                if adapter == "arrow":
                    import pyarrow as pa
                    source = pa.record_batch([pa.array([1], type=pa.int64())], names=["qty"])
                else:
                    source = b'[{"qty":1}]' if adapter == "json" else [{"qty":1}]
                schema = Plan.compile()
                reader = getattr(lc, adapter)(source)
                reader.settings = obj
                counts.clear()
                for _ in range(3):
                    assert reader.validate(schema).valid
                initial["counters_for_three_reader_passes"] = dict(counts)
                assert counts["callbacks"] == counts["run_settings_row"] == 0

        plan = vars(cls).get("__licanius_settings_plan__")
        if cls is Constrained:
            n = initial["counters_for_three_constructions"]
            assert n["_native_checker"] == 1 and n["run_settings_row"] == n["_call"] == 3, initial
            assert initial["batches"] == [["ceiling", "qty"]] * 3
        if cls in (Plain, Unconstrained, Checked, built_in):
            assert plan is None or plan.native is None
        if cls is Checked:
            assert initial["counters_for_three_constructions"]["callbacks"] == 3
        initial["python_plan_shallow_bytes"] = (0 if plan is None else
            sys.getsizeof(plan) + sys.getsizeof(plan.fields) + sum(map(sys.getsizeof, plan.fields)) + sys.getsizeof(plan.checks))
        if plan is not None and plan.native is not None:
            compiled, _names = plan.native
            initial["instrumented_native_rule_bytes"] = compiled._wire("direct").plans.retained_rule_bytes()
        initial["warm_construct_ns"] = times(cls, 1000)
        initial["warm_replace_ns"] = times(lambda: replace(obj), 1000)
        _, initial["warm_construction_memory"] = memory(cls)
        if cls is not Plain:
            initial["warm_reader_reuse_ns"] = times(lambda: reader.validate(schema), 100)
            def reopen():
                with reader:
                    return reader.validate(schema)
            initial["session_open_validate_close_ns"] = times(reopen, 100)
            with reader:
                initial["warm_open_session_validate_ns"] = times(lambda: reader.validate(schema), 100)
        result[cls.__name__] = initial

    cold = []
    refs = []
    for _ in range(12):
        dynamic = type("ColdSettings", (built_in,), {
            "__annotations__": {"qty": Annotated[int, lc.Ge(1)]}, "qty": 1,
        })
        before = perf_counter_ns()
        dynamic()
        cold.append(perf_counter_ns() - before)
        refs.append(weakref.ref(dynamic))
        del dynamic
    gc.collect()
    assert all(ref() is None for ref in refs), [ref() for ref in refs if ref() is not None]
    return {"results": result, "fresh_constrained_class_ns": cold, "collected_classes": len(refs)}


def diagnostics():
    import pyarrow as pa
    runs = []
    cap_cases = [(0,10), (0,100_000), (1,10), (100,100), (100,100_000), (100_000,10), (100_000,100_000)]
    for adapter in ("records", "json", "arrow"):
        schema = Plan.compile()
        for cap, size in cap_cases:
            source = {"records": lambda: [{"qty":0}] * size,
                      "json": lambda: b'[' + b','.join([b'{"qty":0}'] * size) + b']',
                      "arrow": lambda: pa.record_batch([pa.array([0] * size, type=pa.int64())], names=["qty"])}[adapter]()
            reader = getattr(lc, adapter)(source)
            options = lc.ValidationOptions(max_errors=cap)
            fn = lambda: reader.validate(schema, options=options)
            warm = fn()
            assert warm.error_count == size and len(warm.errors) == min(cap, size)
            assert all(x.row == i and x.path == ("qty",) and x.code.value == "lower_bound" for i,x in enumerate(warm.errors))
            timings = times(fn, 1, 5)
            trace = []
            counts = Counter()
            def raw_record(_args, raw):
                trace.append({"shape": [type(x).__name__ for x in raw],
                              "length": len(raw), "retained_count": len(raw[3]),
                              "issue_type": type(raw[3][0]).__name__ if raw[3] else None,
                              "sample_slot_shallow_bytes": sys.getsizeof(raw[3]),
                              "sample_slots_share_first": sum(x is raw[3][0] for x in raw[3]) if raw[3] else 0})
            # A cold translator is required to count template misses and enum lookups.
            with instrument(_routes, "_call", counts, raw_record), instrument(_execution.Translator, "_issue", counts):
                measured = reader.validate(Plan.compile(), options=options)
            assert measured.error_count == size and len(measured.errors) == min(cap,size)
            _, alloc = memory(fn)
            render = times(lambda: [x.message for x in warm.errors], 1, 3)
            unique = {id(x._shared): x._shared for x in warm.errors}
            descriptions = {id(x._description): x._description for x in warm.errors if x._description is not None}
            retained = sys.getsizeof(warm.errors) + sum(sys.getsizeof(x) for x in warm.errors) + sum(map(sys.getsizeof,unique.values()))
            runs.append(dict(adapter=adapter, cap=cap, failures=size, retained_count=len(warm.errors),
                             workspace=pack_workspace(warm.workspace), python_shallow_retained_bytes=retained,
                             unique_templates=len(unique), unique_descriptions=len(descriptions), counts=dict(counts),
                             scan_and_report_ns=timings, render_messages_ns=render, native_trace=trace, **alloc))

    schema = type("Wide", (lc.ValidationModel,), {
        "__annotations__": {f"f{i}": lc.Int64 for i in range(128)}
    }).compile()
    metadata_source = pa.record_batch([pa.array([], type=pa.string()) for _ in range(128)], names=[f"f{i}" for i in range(128)])
    def wire_compare(reader, model, options):
        wire = []
        with instrument(_routes, "_call", Counter(), lambda _args, data: wire.append(data)):
            expected = reader.validate(model, options=options)
        native, = wire
        assert native[0] == "data" and len(native) == 9
        keys = ("kind", "rows_examined", "error_count", "errors", "managed_bytes",
                "capacities", "effective_workers", "simd_backends", "failure_summary")
        dictionary = dict(zip(keys, native, strict=True))
        build = _execution.prepare_validation_report(
            _execution.Translator(model._binding, "direct"), options.max_errors, 1, options.max_workspace_bytes
        )
        assert build(native) == build(dictionary) == expected
        calls = 1 if len(expected.errors) > 1000 else 100
        return {"tagged_wire_report_ns": times(lambda: build(native), calls),
                "dictionary_wire_report_ns": times(lambda: build(dictionary), calls),
                "retained": len(expected.errors),
                "scope": "Post-native wire validation and public report construction. Native packing is excluded."}

    wire = [
        wire_compare(lc.records(source), Plan.compile(), lc.ValidationOptions(max_errors=cap))
        for source, cap in (([],100), ([{"qty":0}],100), ([{"qty":0}]*10_000,10_000))
    ]
    distinct = []
    for width in (32, 1024, 1200, 8000):
        try:
            model = type("Distinct", (lc.ValidationModel,), {
                "__annotations__": {f"f{i}": Annotated[lc.Int64, lc.Ge(i+1)] for i in range(width)}
            }).compile()
            source = {f"f{i}": 0 for i in range(width)}
            reader = lc.records([source, source])
            computed = reader.estimate_workspace(model, options=lc.ValidationOptions(max_errors=100_000))
            report = reader.validate(model, options=lc.ValidationOptions(max_errors=100_000))
        except (lc.SchemaError, lc.MemoryBudgetError, lc.LimitExceededError) as e:
            distinct.append({"width":width, "admitted":False, "error":type(e).__name__, "message":str(e)})
            continue
        if report.status.value == "unsupported":
            distinct.append({"width":width, "admitted":False, "reason":str(report.unsupported)})
            continue
        assert report.error_count==2*width and len(report.errors)==2*width, report
        assert all(e.row==j//width and e.path==(f"f{j%width}",) and e.code.value=="lower_bound"
                   for j,e in enumerate(report.errors))
        distinct.append({"width":width, "admitted": True, "findings": report.error_count,
                         "checked_estimate": computed.required_bytes,
                         "workspace":pack_workspace(report.workspace),
                         "unique_templates": len({id(e._shared) for e in report.errors}),
                         "unique_descriptions":len({id(e._description) for e in report.errors if e._description is not None})})

    metadata = []
    for cap in (0,1,100,100_000):
        reader = lc.arrow(metadata_source)
        opts = lc.ValidationOptions(max_errors=cap)
        raw = []
        def capture(_args, data):
            if type(data) is dict:
                members = {k: type(v).__name__ for k,v in data.items()}
                sample = next((type(v[0]).__name__ for v in data.values() if isinstance(v,(tuple,list)) and v and type(v[0]) is dict),None)
            else:
                members = [type(item).__name__ for item in data] if isinstance(data,tuple) else type(data).__name__
                sample = None
            raw.append({"type":type(data).__name__,"slots":members,"nested_dict_sample":sample})
        counts=Counter()
        fn = lambda: reader.check_schema(schema, metadata_source.schema, options=opts)
        with instrument(_routes, "_call", counts, capture):
            report = fn()
        assert report.error_count == 128 and len(report.errors) == min(cap,128)
        assert all(e.code.value == "physical_type" for e in report.errors)
        _, m = memory(fn)
        metadata.append(dict(cap=cap, failures=report.error_count, retained=len(report.errors),
                             scan_ns=times(fn,5), native_payload=raw, workspace=pack_workspace(report.workspace), **m))
    return {"field_reports":runs,"metadata":metadata,"distinct":distinct,"comparable_data_wire":wire, "native_description_control":
            "Checked the exact wheels for shared description attachment. Generic-vs-shared timing requires a build that actually attaches descriptions."}


def json_paths():
    class Child(lc.ValidationModel):
        qty: Annotated[lc.Int64, lc.Ge(1)]

    class Embedded(lc.ValidationModel):
        payload: Child
        tail: Annotated[lc.Int64, lc.Ge(1)]

    class Aliased(lc.ValidationModel):
        samples: Annotated[list[Child], lc.Alias("primary", accept=("alternate",))]
        tail: Annotated[lc.Int64, lc.Ge(1)]

    class Ordered(lc.ValidationModel):
        items: list[Child]
        tail: Annotated[lc.Int64, lc.Ge(1)]

    def observation(reader, schema, cap, operation="validate", coerce=False):
        counts = Counter()
        seen = []
        def log_call(args, _result):
            source = args[1]
            seen.append({"input_type":type(source).__name__,"input_bytes":len(source) if type(source) is bytes else None})
        estimate = reader.estimate_workspace(schema, operation=operation, coerce=coerce, options=lc.ValidationOptions(max_errors=cap))
        with instrument(_routes, "_call", counts, log_call), instrument(_routes, "_scan_json_limits", counts), instrument(_routes, "loads_exact", counts), instrument(_canonical, "decode_embedded", counts), instrument(_canonical._json, "loads", counts):
            result = getattr(reader, operation)(schema, coerce=coerce, options=lc.ValidationOptions(max_errors=cap, max_workspace_bytes=estimate.required_bytes))
            report, output = result if operation == "normalize" else (result,None)
        try:
            getattr(reader, operation)(schema, coerce=coerce, options=lc.ValidationOptions(max_errors=cap,max_workspace_bytes=estimate.required_bytes-1))
        except lc.MemoryBudgetError as error:
            assert error.required_bytes == estimate.required_bytes
        else:
            raise AssertionError("accepted one-byte-short workspace")
        findings = [(e.row, list(e.path), e.code.value) for e in report.errors]
        return report, output, dict(cap=cap, operation=operation, coerce=coerce, counts=dict(counts), native_calls=seen,
                                    workspace=pack_workspace(report.workspace), estimate_bytes=estimate.required_bytes,
                                    findings=findings, total=report.error_count)

    embedded=[]
    src=[{"payload": '{"qty": 4}',"tail":1} for _ in range(1000)]
    for mode in ("validate","normalize"):
        for convert in (False,True):
            rdr=lc.records(src, formats={"payload":_canonical.JsonFormat()})
            report, output, raw=observation(rdr,Embedded.compile(),100,mode,convert)
            assert report.valid and raw["counts"]["decode_embedded"]==raw["counts"]["loads"]==len(src)
            if mode=="normalize":
                assert output[0]=={"payload":{"qty":4},"tail":1}
                output[0]["payload"]["qty"]=0
                assert output[1]["payload"]["qty"]==4 and src[0]["payload"]=='{"qty": 4}'
                raw["output_objects_shallow_bytes"]=sys.getsizeof(output)+sum(sys.getsizeof(x)+sys.getsizeof(x["payload"]) for x in output)
            embedded.append(raw)

    conflict=[]
    row={"primary":[{"qty":0}]*200,"alternate":[{"qty":0}],"tail":0}
    data=json.dumps([row]*5,separators=(",",":")).encode()
    for cap in (0,1,3,100):
        rdr=lc.json(data)
        report, _, raw=observation(rdr,Aliased.compile(),cap)
        expected=[item for index in range(5) for item in (
            (index,["samples"],"duplicate_field"),(index,["tail"],"lower_bound"))]
        assert raw["findings"]==expected[:cap] and report.error_count==len(expected), raw
        conflict.append(raw)

    direct = []
    for label, data in (
        ("ordered", b'[{"items":[{"qty":1}],"tail":1}]'),
        ("out_of_order", b'[{"tail":1,"items":[{"qty":1}]}]'),
    ):
        for op, coerce in (("validate",False),("normalize",False),("normalize",True)):
            rep, _, raw=observation(lc.json(data),Ordered.compile(),100,op,coerce)
            assert rep.valid
            raw["order"]=label
            direct.append(raw)
    budgets = []
    for rows in (100, 1_000, 10_000):
        for name, source, app, model in (
            ("embedded", src[:1]*rows, lambda values: lc.records(values, formats={"payload":_canonical.JsonFormat()}), Embedded),
            ("aliases", b'[' + b','.join([b'{"alternate":[{"qty":1}],"tail":1}'] * rows) + b']', lc.json, Aliased),
            ("direct", b'[' + b','.join([b'{"items":[{"qty":1}],"tail":1}'] * rows) + b']', lc.json, Ordered),
        ):
            compiled = model.compile()
            reader = app(source)
            options = lc.ValidationOptions(max_errors=0)
            before = reader.validate(compiled, options=options)
            assert before.valid and before.rows_examined == rows
            def call():
                return reader.validate(compiled, options=options)
            report, alloc = memory(call)
            assert report.valid and report.workspace.managed_bytes == before.workspace.managed_bytes
            budgets.append(dict(case=name, rows=rows, logical_input_len=len(source), workspace=pack_workspace(report.workspace), **alloc))
    return {"embedded":embedded, "late_alias_conflict":conflict, "direct_nested":direct, "growth":budgets,
            "native_span_replay": "Requires native trace. Python hooks count only calls across the boundary."}


evidence = {"environment":{"platform":platform.platform(),"machine":platform.machine(),
                           "python":sys.version,"adapter_import_ns":import_ns},
            "candidate":"9147d39f67316d1a89201725ba66c1339511200c"}
if args.case == "settings":
    evidence["result"] = settings()
elif args.case == "diagnostics":
    evidence["result"] = diagnostics()
else:
    evidence["result"] = json_paths()
args.out.write_text(json.dumps(evidence, indent=2) + "\n")
