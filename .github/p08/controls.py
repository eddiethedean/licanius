"""Isolated controls for names, output ownership, dispatch and cap zero."""
import json
from pathlib import Path
from statistics import median
import subprocess
import sys
from time import perf_counter_ns
from typing import Annotated


def worker(site, route, case, rows):
    sys.path.insert(0, site)
    import licanius as lc

    baseline = Path(site).name == "baseline"
    assert Path(lc.__file__).resolve().is_relative_to(site)
    if case == "alias":
        alias = lc.Column if baseline else lc.Alias

        class Model(lc.ValidationModel):
            quantity: Annotated[lc.Int64, lc.Ge(1), alias("qty")]
    else:
        class Model(lc.ValidationModel):
            qty: Annotated[lc.Int64, lc.Ge(1)]
    schema = Model.compile()
    output = case.startswith("normalize")
    value = 0 if case == "dense" else 3
    source = [{"qty": value} for _ in range(rows)]
    if case == "normalize_mixed":
        for row in source[:-1]:
            row["qty"] = str(value)
    if route == "arrow":
        import pyarrow as pa
        source = pa.record_batch([pa.array([value] * rows, type=pa.int64())], names=["qty"])
    if route == "json":
        source = json.dumps(source, separators=(",", ":")).encode()
    result = {}
    for cap in (None, 100, 0):
        if baseline:
            call = getattr(schema, "coerce_rows" if output else {
                "arrow": "validate_many", "json": "validate_json", "records": "validate_rows",
            }[route])
            options = {} if cap is None else {"max_errors": cap}
            calls = {"fresh": lambda: call(source, **options)}
        else:
            factory = getattr(lc, route).read
            reader = factory(source)
            reader.__enter__()
            options = {} if cap is None else {"options": lc.ValidationOptions(max_errors=cap)}
            if output:
                calls = {"fresh": lambda: factory(source).normalize(schema, coerce=True, **options),
                         "open": lambda: reader.normalize(schema, coerce=True, **options)}
            else:
                calls = {"fresh": lambda: factory(source).validate(schema, **options),
                         "open": lambda: reader.validate(schema, **options)}
        for label, invoke in calls.items():
            timings = []
            for i in range(56):
                start = perf_counter_ns()
                response = invoke()
                timings.append(perf_counter_ns() - start)
                report, data = response if output else (response, None)
                assert report.rows_examined == rows and report.error_count == (rows if value == 0 else 0)
                assert len(report.errors) == min(100 if cap is None else cap, report.error_count)
                if output and not i:
                    assert data == [{"qty": 3}] * rows
                    if not baseline:
                        assert all(a is not b for a, b in zip(data, source, strict=True))
                del report, data, response
            result[f"{label}.{cap}"] = timings[25:]
        if not baseline:
            reader.__exit__(None, None, None)
    print(json.dumps(result))


if len(sys.argv) > 2:
    worker(*sys.argv[1:4], int(sys.argv[4]))
else:
    root = Path(sys.argv[1])
    tests = [(route, case, n) for route in ("arrow", "json", "records")
             for case, n in (("empty", 0), ("single", 1))]
    tests.extend(("arrow", case, 4096) for case in ("valid", "dense"))
    tests.extend((route, case, rows) for rows in (4096, 65536) for route, case in (
        ("json", "alias"), ("records", "alias"), ("records", "normalize_mixed"), ("records", "normalize_unchanged")))
    results = {}
    for route, case, rows in tests:
        key = f"{route}.{case}.{rows}"
        pairs = results[key] = []
        for i in range(5):
            pair = {}
            for label in ("baseline", "candidate")[::1 if i % 2 == 0 else -1]:
                pair[label] = json.loads(subprocess.check_output([
                    sys.executable, "-I", "-S", __file__, str(root / label), route, case, str(rows),
                ]))
            pairs.append(pair)
        print(key, median(median(p["candidate"]["fresh.100"]) / median(p["baseline"]["fresh.100"]) for p in pairs), flush=True)
        (root / "evidence" / "controls.json").write_text(json.dumps(results))
