"""Local P08 supplemental benchmark on installed wheels."""
from array import array
from importlib.metadata import version, distributions
import json
from pathlib import Path
import sys
from time import perf_counter_ns
from typing import Annotated

started = perf_counter_ns()
import licanius as lc
import_ns = perf_counter_ns() - started

route, mode, count = sys.argv[1:]
count = int(count)
assert Path(lc.__file__).resolve().is_relative_to(Path(sys.prefix))
candidate = version("licanius") == "0.13.0"
cap = 100
bad = range(4095, count, 4096) if mode in ("sparse", "flat") else range(count) if mode == "dense" else range(0)

class Product(lc.ValidationModel):
    quantity: Annotated[lc.Int64, lc.Ge(1)]

class Order(lc.ValidationModel):
    products: list[Product]

prepared = perf_counter_ns()
if mode == "flat":
    ok_row = {"quantity": 1}
    bad_row = {"quantity": 0}
else:
    items = [{"quantity": 1} for _ in range(4)]
    ok_row = {"products": items}
    bad_row = {"products": [{"quantity": 0}, *items[1:]]}
if route == "records":
    source = [ok_row.copy() for _ in range(count)]
    for i in bad:
        source[i] = bad_row.copy()
    source_bytes = sys.getsizeof(source) + sum(sys.getsizeof(row) for row in source)
    source_bytes += sum(sys.getsizeof(x) for x in (ok_row, bad_row))
    if mode != "flat":
        source_bytes += sum(sys.getsizeof(x["products"]) for x in (ok_row, bad_row))
        source_bytes += sum(sys.getsizeof(x) for x in (*items, bad_row["products"][0]))
elif route == "json":
    good = json.dumps(ok_row, separators=(",", ":")).encode()
    invalid = json.dumps(bad_row, separators=(",", ":")).encode()
    tokens = [good] * count
    for i in bad:
        tokens[i] = invalid
    source = b"[" + b",".join(tokens) + b"]"
    del tokens
    source_bytes = sys.getsizeof(source)
else:
    import pyarrow as pa
    width = 1 if mode == "flat" else 4
    values = array("q", (1,)) * (width * count)
    for i in bad:
        values[i * width] = 0
    quantity = pa.array(values, type=pa.int64())
    del values
    if mode == "flat":
        field, column = "quantity", quantity
    else:
        field = "products"
        structs = pa.StructArray.from_arrays([quantity], names=["quantity"])
        offsets = pa.array(array("i", range(0, 4 * count + 1, 4)), type=pa.int32())
        column = pa.ListArray.from_arrays(offsets, structs)
    source = pa.record_batch([column], names=[field])
    source_bytes = source.nbytes
prepare_ns = perf_counter_ns() - prepared
print(json.dumps({"source_bytes": source_bytes, "prepare_ns": prepare_ns}), flush=True)
sys.stdin.readline()
started = perf_counter_ns()
schema = (Product if mode == "flat" else Order).compile()
compile_ns = perf_counter_ns() - started
if candidate:
    read = getattr(lc, route).read
    reader = read(source)
    def run(budget=None, settings_cap=cap, use_open=False):
        options = lc.ValidationOptions(max_errors=settings_cap, **({"max_workspace_bytes": budget} if budget is not None else {}))
        return (reader if use_open else read(source)).validate(schema, options=options)
    required = reader.estimate_workspace(schema, options=lc.ValidationOptions(max_errors=cap)).required_bytes
else:
    method, estimate_mode = {"records": ("validate_rows", "rows"), "json": ("validate_json", "json"),
                             "arrow": ("validate_many", "arrow")}[route]
    operation = getattr(schema, method)
    def run(budget=None, settings_cap=cap, use_open=False):
        return operation(source, max_errors=settings_cap, **({"memory_budget": budget} if budget is not None else {}))
    required = schema.estimate_workspace(mode=estimate_mode, max_errors=cap).required_bytes

path = ("quantity",) if mode == "flat" else ("products", 0, "quantity")
expected = [(i, "lower_bound", path) for i in bad[:cap]]

def check(report, details=cap):
    assert report.rows_examined == count and report.error_count == len(bad), (report, count, len(bad))
    assert report.valid == (not bad) and report.truncated == (len(bad) > details)
    observed = [(issue.row, str(issue.code), issue.path or ("quantity",)) for issue in report.errors]
    assert observed == expected[:details], (observed[:2], expected[:2], len(observed))

def timed(use_open=False):
    t = perf_counter_ns()
    report = run(use_open=use_open)
    elapsed = perf_counter_ns() - t
    check(report)
    return elapsed, report

first, report = timed()
for _ in range(25): timed()
warm = [timed()[0] for _ in range(31)]
session = []
if candidate:
    with reader:
        session = [timed(use_open=True)[0] for _ in range(3)]
check(run(required))
check(run(settings_cap=0), 0)
try:
    run(required - 1)
except lc.MemoryBudgetError as error:
    assert error.required_bytes == required
else:
    raise AssertionError("one byte short was accepted")

workspace = report.workspace.managed_bytes if candidate else report.managed_bytes
assert workspace == required
quantities = {
    "release": version("licanius"),
    "route": route, "shape": mode, "rows": count,
    "import_ns": import_ns, "compile_ns": compile_ns, "first_ns": first,
    "warm_ns": warm, "opened_warm_ns": session,
    "managed_bytes": workspace,
    "error_count": report.error_count, "prefix": expected,
    "versions": {dist.metadata["Name"]: dist.version for dist in distributions() if dist.metadata["Name"].lower().startswith("licanius") or dist.metadata["Name"].lower() in {"numpy", "pyarrow", "typing-extensions"}},
    "limits": ["exact_fit", "one_byte_short", "cap_zero"],
    "module": str(Path(lc.__file__).relative_to(sys.prefix)),
}
print(json.dumps(quantities), flush=True)
