"""Compare local Python validators on the same in-memory column lists."""
import argparse
from contextlib import redirect_stdout
from dataclasses import dataclass
from hashlib import file_digest
import json
import os
from pathlib import Path
import platform
import random
import resource
import select
import subprocess
import sys
import time
from typing import Annotated

for name in ("POLARS_MAX_THREADS", "RAYON_NUM_THREADS", "OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS"):
    if "--defaults" in sys.argv:
        os.environ.pop(name, None)
    else:
        os.environ[name] = "1"
os.environ["GX_ANALYTICS_ENABLED"] = "false"
os.environ["SODA_CORE_TELEMETRY_ENABLED"] = "false"
os.environ["DO_NOT_TRACK"] = "1"

FIELDS = ("id", "age", "salary")
LIMITS = ((1, 10**9), (18, 120), (0.0, 1e9))
CAP = 100
FIRST = 4095
STEP = 4096
ROUNDS, WARMUPS, REPEATS = 3, 2, 5
NATIVE = ("columns", "arrow", "records", "numpy", "pandas", "pyarrow", "polars", "duckdb", "datafusion")
FRAMEWORKS = ("pandera-polars", "pandera-pandas", "patito", "framelaw", "gx", "soda", "pointblank")
ROW = ("pydantic", "msgspec", "stdlib")
ENGINES = NATIVE + FRAMEWORKS + ROW
ENV = {"gx": "gx", "soda": "soda", "pointblank": "pointblank"}
ARROW = {"arrow", "pyarrow", "duckdb", "datafusion", "soda"}
SQL = "SELECT " + " + ".join(
    f"count(*) FILTER (WHERE {field} IS NULL OR NOT ({field} BETWEEN {lo} AND {hi}))"
    for field, (lo, hi) in zip(FIELDS, LIMITS)
) + " AS failures FROM employee"

@dataclass(frozen=True)
class Outcome:
    valid: bool
    count: int | None
    prefix: tuple = ()
    managed_bytes: int | None = None

def fixture(n, sparse):
    data = {
        "id": list(range(1, n + 1)),
        "age": [18 + i % 103 for i in range(n)],
        "salary": [float(25000 + i % 175001) for i in range(n)],
    }
    expected = []
    if sparse:
        for index, row in enumerate(range(FIRST, n, STEP)):
            column = index % len(FIELDS)
            field = FIELDS[column]
            data[field][row] = (0, 17, -1.0)[column]
            expected.append((row, field, "lower_bound"))
    return data, tuple(expected)

def column_input(engine, data):
    if engine in {"columns", "stdlib"}:
        return data
    if engine in {"records", "pydantic", "msgspec"}:
        return [{"id": i, "age": a, "salary": s} for i, a, s in zip(data["id"], data["age"], data["salary"])]
    if engine in ARROW:
        import pyarrow as pa
        return pa.table(data, schema=pa.schema([("id", pa.int64()), ("age", pa.int64()), ("salary", pa.float64())]))
    if engine in {"pandas", "pandera-pandas", "gx"}:
        import numpy as np
        import pandas as pd
        arrays = {
            k: np.asarray(data[k], dtype=dtype)
            for k, dtype in zip(FIELDS, (np.int64, np.int64, np.float64))
        }
        return pd.DataFrame(arrays, columns=FIELDS, copy=False)
    if engine == "numpy":
        import numpy as np
        return tuple(np.asarray(data[k], dtype=t) for k, t in zip(FIELDS, (np.int64, np.int64, np.float64)))
    import polars as pl
    return pl.DataFrame(data, schema={"id": pl.Int64, "age": pl.Int64, "salary": pl.Float64})

def setup(engine, cap=0, defaults=False):
    if engine in {"columns", "records", "arrow"}:
        import licanius as lc
        model = lc.compile_schema(tuple(
            lc.RuntimeField(field, getattr(lc, kind)().where(lc.Range(lo, hi)))
            for field, kind, (lo, hi) in zip(FIELDS, ("Int64", "Int64", "Float64"), LIMITS)
        ))
        adapter = getattr(lc, engine)
        options = lc.ValidationOptions(max_errors=cap)
        def run(x):
            r = adapter.read(x).validate(model, options=options)
            return Outcome(r.valid, r.error_count, tuple((e.row, e.field, e.code.value) for e in r.errors), r.workspace.managed_bytes)
        return run, lambda x: x, True, bool(cap)
    if engine == "stdlib":
        def run(x):
            n = sum(
                sum(v is None or not lo <= v <= hi for v in x[field])
                for field, (lo, hi) in zip(FIELDS, LIMITS)
            )
            return Outcome(n == 0, n)
        return run, lambda x: x, True, False
    if engine == "numpy":
        import numpy as np
        def run(x):
            n = sum(int(np.count_nonzero((a < lo) | (a > hi))) for a, (lo, hi) in zip(x[:2], LIMITS[:2]))
            n += int(np.count_nonzero(~((x[2] >= 0.0) & (x[2] <= 1e9))))
            return Outcome(n == 0, n)
        return run, lambda x: x, True, False
    if engine == "pandas":
        def run(x):
            n = sum(int((~x[k].between(lo, hi)).sum()) for k, (lo, hi) in zip(FIELDS, LIMITS))
            return Outcome(n == 0, n)
        return run, lambda x: x, True, False
    if engine == "pyarrow":
        import pyarrow.compute as pc
        def run(x):
            n = 0
            for field, (lo, hi) in zip(FIELDS, LIMITS):
                a = x[field]
                ok = pc.and_(pc.greater_equal(a, lo), pc.less_equal(a, hi))
                n += x.num_rows - pc.sum(pc.fill_null(ok, False)).as_py()
            return Outcome(n == 0, n)
        return run, lambda x: x, True, False
    if engine == "polars":
        import polars as pl
        exprs = [
            (~pl.col(k).is_between(lo, hi)).fill_null(True).sum().alias(k)
            for k, (lo, hi) in zip(FIELDS, LIMITS)
        ]
        def run(x):
            n = sum(x.select(exprs).row(0))
            return Outcome(n == 0, n)
        return run, lambda x: x, True, False
    if engine == "duckdb":
        import duckdb
        con = duckdb.connect(":memory:", config={} if defaults else {"threads": 1})
        def bind(x):
            con.register("employee", x)
            return con
        def run(x):
            (n,) = x.execute(SQL).fetchone()
            return Outcome(n == 0, n)
        return run, bind, True, False
    if engine == "datafusion":
        from datafusion import SessionConfig, SessionContext
        ctx = SessionContext() if defaults else SessionContext(SessionConfig().with_target_partitions(1))
        def bind(x):
            if ctx.table_exist("employee"):
                ctx.deregister_table("employee")
            ctx.register_record_batches("employee", [x.to_batches()])
            return ctx
        def run(x):
            n = x.sql(SQL).collect()[0].column(0)[0].as_py()
            return Outcome(n == 0, n)
        return run, bind, True, False
    if engine in {"pandera-polars", "pandera-pandas"}:
        if engine == "pandera-polars":
            import pandera.polars as p
            import polars as pl
            types = (pl.Int64, pl.Int64, pl.Float64)
        else:
            import pandera.pandas as p
            types = ("int64", "int64", "float64")
        schema = p.DataFrameSchema(
            {k: p.Column(t, p.Check.in_range(lo, hi), nullable=False, coerce=False)
             for k, t, (lo, hi) in zip(FIELDS, types, LIMITS)}, strict=True, ordered=True,
        )
        def run(x):
            try:
                schema.validate(x, lazy=True)
            except (p.errors.SchemaError, p.errors.SchemaErrors):
                return Outcome(False, None)
            return Outcome(True, None)
        return run, lambda x: x, False, False
    if engine == "framelaw":
        import framelaw as f
        import polars as pl
        types = (pl.Int64, pl.Int64, pl.Float64)
        schema = f.Schema({
            k: f.Column(t, nullable=False, checks=[f.checks.column.between(lo, hi)])
            for k, t, (lo, hi) in zip(FIELDS, types, LIMITS)
        }, lazy=True)
        def run(x):
            if tuple(x.columns) != FIELDS or tuple(x.dtypes) != types:
                return Outcome(False, None)
            report = schema.validate(x, raise_on_error=False)
            return Outcome(report is None or report.is_valid(), None)
        return run, lambda x: x, False, False
    if engine == "patito":
        import patito as pt
        import polars as pl
        from patito.exceptions import DataFrameValidationError
        class Employee(pt.Model):
            id: int = pt.Field(dtype=pl.Int64, ge=1, le=10**9)
            age: int = pt.Field(dtype=pl.Int64, ge=18, le=120)
            salary: float = pt.Field(dtype=pl.Float64, ge=0, le=1e9)
        def run(x):
            try:
                Employee.validate(x)
            except DataFrameValidationError:
                return Outcome(False, None)
            return Outcome(True, None)
        return run, lambda x: x, False, False
    if engine == "gx":
        import great_expectations as gx
        from great_expectations import expectations as gxe
        ctx = gx.get_context(mode="ephemeral")
        bd = ctx.data_sources.add_pandas(name="bench").add_dataframe_asset(name="employee").add_batch_definition_whole_dataframe("all")
        checks = [gxe.ExpectTableColumnsToMatchOrderedList(column_list=list(FIELDS))]
        for key, t, (lo, hi) in zip(FIELDS, ("int64", "int64", "float64"), LIMITS):
            checks.extend((gxe.ExpectColumnValuesToBeOfType(column=key, type_=t),
                           gxe.ExpectColumnValuesToNotBeNull(column=key),
                           gxe.ExpectColumnValuesToBeBetween(column=key, min_value=lo, max_value=hi)))
        suite = gx.ExpectationSuite(name="bench", expectations=checks)
        def run(x):
            batch = bd.get_batch(batch_parameters={"dataframe": x})
            r = batch.validate(suite, result_format={"result_format": "BASIC", "partial_unexpected_count": 100})
            assert len(r.results) == 10
            assert all(not item.exception_info.get("raised_exception") for item in r.results)
            n = sum(item.result.get("unexpected_count", 0) for item in r.results
                    if item.expectation_config.type in {"expect_column_values_to_not_be_null", "expect_column_values_to_be_between"})
            return Outcome(r.success, n)
        return run, lambda x: x, True, False
    if engine == "soda":
        import duckdb
        from soda_core.common.yaml import ContractYamlSource
        from soda_core.contracts.contract_verification import ContractVerificationSession
        from soda_duckdb.common.data_sources.duckdb_data_source import DuckDBDataSourceImpl
        contract = "dataset: benchmark/main/employee\nchecks:\n  - schema:\n      allow_extra_columns: false\ncolumns:\n"
        for k, dtype, (lo, hi) in zip(FIELDS, ("bigint", "bigint", "double"), LIMITS):
            contract += f"  - name: {k}\n    data_type: {dtype}\n    checks:\n      - missing:\n      - invalid:\n          valid_min: {lo}\n          valid_max: {hi}\n"
        con = duckdb.connect(":memory:", config={} if defaults else {"threads": 1})
        ds = DuckDBDataSourceImpl.from_existing_cursor(con, "benchmark")
        def bind(x):
            con.register("employee", x)
            return ds
        def run(x):
            r = ContractVerificationSession.execute([ContractYamlSource.from_str(contract)], data_source_impls=[x], soda_cloud_publish_results=False)
            assert not r.has_errors, r.get_errors_str()
            assert len(r.results) == 1 and r.results[0].number_of_checks == 7
            n = sum(item.diagnostic_metric_values[k] for item in r.results[0].check_results
                    for k in ("missing_count", "invalid_count") if k in item.diagnostic_metric_values)
            return Outcome(r.is_passed, n)
        return run, bind, True, False
    if engine == "pointblank":
        import pointblank as pb
        schema = pb.Schema(columns=[("id", "Int64"), ("age", "Int64"), ("salary", "Float64")])
        def run(x):
            report = pb.Validate(data=x).col_schema_match(schema)
            for k, (lo, hi) in zip(FIELDS, LIMITS):
                report = report.col_vals_between(columns=k, left=lo, right=hi)
            report = report.interrogate(collect_extracts=False, collect_tbl_checked=False)
            n = sum(report.n_failed().values())
            return Outcome(report.all_passed(), n)
        return run, lambda x: x, True, False
    if engine == "pydantic":
        from pydantic import BaseModel, ConfigDict, Field, ValidationError
        class Employee(BaseModel):
            model_config = ConfigDict(strict=True, extra="forbid")
            id: int = Field(ge=1, le=10**9)
            age: int = Field(ge=18, le=120)
            salary: float = Field(ge=0, le=1e9, allow_inf_nan=False)
        convert, error = Employee.model_validate, ValidationError
    elif engine == "msgspec":
        import msgspec
        class Employee(msgspec.Struct, forbid_unknown_fields=True):
            id: Annotated[int, msgspec.Meta(ge=1, le=10**9)]
            age: Annotated[int, msgspec.Meta(ge=18, le=120)]
            salary: Annotated[float, msgspec.Meta(ge=0, le=1e9)]
        def convert(x):
            return msgspec.convert(x, Employee, strict=True)
        error = msgspec.ValidationError
    else:
        raise ValueError(engine)
    def run(x):
        n = 0
        for row in x:
            try:
                convert(row)
            except error:
                n += 1
        return Outcome(n == 0, n)
    return run, lambda x: x, True, False


def make_case(n, case):
    data, expected = fixture(n, case == "sparse")
    if case == "mixed":
        errors = []
        for j, i in enumerate(range(12, n, 32)):
            data["id"][i] = 0 if j % 2 else 10**9 + 1
            data["age"][i] = 121 if j % 2 else 17
            data["salary"][i] = -1. if j % 2 else 1e9 + 1.
            errors.extend([(i, "id", "lower_bound" if j % 2 else "upper_bound"),
                           (i, "age", "upper_bound" if j % 2 else "lower_bound"),
                           (i, "salary", "lower_bound" if j % 2 else "upper_bound")])
        expected = tuple(errors)
    return data, expected


def probes(engine, run, bind, has_count, has_prefix):
    # Probe semantic differences without charging preparation or probes to scans.
    cases = [("endpoints", None, None, None)]
    for name, (lo, hi) in zip(FIELDS, LIMITS):
        cases.extend([(f"{name}-below", name, lo-1, "lower_bound"),
                      (f"{name}-above", name, hi+1, "upper_bound"),
                      (f"{name}-null", name, None, "null_not_allowed")])
    for name, x in (("nan", float("nan")), ("positive-inf", float("inf")), ("negative-inf", -float("inf"))):
        cases.append((name, "salary", x, "non_finite"))
    cases += [("bool-id", "id", True, "type_mismatch"), ("integer-salary", "salary", 2, "type_mismatch")]
    results = {}
    for label, field, value, code in cases:
        data = {name: [lo, hi] for name, (lo, hi) in zip(FIELDS, LIMITS)}
        if field:
            data[field][0] = value
        try:
            answer = run(bind(column_input(engine, data)))
            if answer.valid != (field is None):
                result = "accepted invalid input" if field else "rejected endpoints"
            elif has_count and answer.count != int(field is not None):
                result = "different count"
            elif has_prefix and answer.prefix != (((0, field, code),) if field else ()):
                result = "different details"
            else:
                result = "matched"
        except Exception as exc:
            result = "unsupported / " + type(exc).__name__
        results[label] = result
    return results


def thread_settings(engine, defaults):
    values = {"policy": "defaults" if defaults else "one where supported"}
    if "polars" in sys.modules:
        import polars as pl
        values["polars_pool"] = pl.thread_pool_size()
    if "pyarrow" in sys.modules:
        import pyarrow as pa
        values["arrow_pool"] = pa.cpu_count()
    return values


def worker(a):
    import gc
    stdout = sys.stdout
    def send(payload):
        print(json.dumps(payload), file=stdout, flush=True)
    with redirect_stdout(sys.stderr):
        if not a.defaults and a.engine in ARROW:
            import pyarrow as pa
            pa.set_cpu_count(1)
        if a.report:
            from details import detailed_setup
            run, bind, has_count, has_prefix = detailed_setup(a.engine, a.defaults, setup)
        else:
            run, bind, has_count, has_prefix = setup(a.engine, 0, a.defaults)
        results = probes(a.engine, run, bind, has_count, has_prefix)
        assert all(results[k] == "matched" for k in results if k == "endpoints" or k.endswith(("-below", "-above"))), results
        count_rows = a.engine in {"msgspec", "pydantic"}
        tasks = [(1_000_000, "sparse")] if a.defaults else [
            (100_000, "valid"), (100_000, "sparse"), (1_000_000, "valid"),
            (1_000_000, "sparse"), (1_000_000, "mixed")]
        random.Random(157 + a.round).shuffle(tasks)
        for index, (n, case) in enumerate(tasks):
            inputs, expected = make_case(n, case)
            invalid_rows = len({row for row, _, _ in expected})
            expected_count = invalid_rows if count_rows else len(expected)
            def check(out):
                assert out.valid == (len(expected) == 0), (case, out)
                if has_count:
                    assert out.count == expected_count, (case, out.count, expected_count)
                if has_prefix:
                    assert out.prefix == expected[:CAP], (case, out.prefix[:3], expected[:3])
            order = ["prepared", "lists"]
            if (a.round + index) % 2:
                order.reverse()
            for boundary in order:
                gc.collect()
                t = time.perf_counter_ns()
                prepared = bind(column_input(a.engine, inputs)) if boundary == "prepared" else None
                prep = time.perf_counter_ns() - t if boundary == "prepared" else None
                def invoke():
                    if boundary == "prepared":
                        return run(prepared)
                    return run(bind(column_input(a.engine, inputs)))
                for _ in range(WARMUPS):
                    check(invoke())
                send({"ready": boundary})
                sys.stdin.readline()
                samples = []
                for _ in range(REPEATS):
                    start = time.perf_counter_ns()
                    answer = invoke()
                    samples.append(time.perf_counter_ns() - start)
                    check(answer)
                send(dict(engine=a.engine, rows=n, case=case, round=a.round, boundary=boundary,
                          requested="details" if a.report else ("rows" if count_rows else "cells" if has_count else "validity"),
                          samples_ns=samples, prepare_ns=prep, bad_cells=len(expected), bad_rows=invalid_rows,
                          reported=answer.count, verified_prefix=has_prefix, managed_bytes=answer.managed_bytes,
                          threads=thread_settings(a.engine, a.defaults), defaults=a.defaults,
                          process_hwm_bytes=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                          source_container_bytes=sys.getsizeof(inputs)+sum(map(sys.getsizeof,inputs.values())),
                          probes=results))
                del prepared
            del inputs, expected


def collect(args):
    import psutil
    import importlib.metadata
    import hashlib
    root = Path(__file__).resolve().parent
    tasks = []
    available = list(ENGINES) if not args.report else ["columns","records","arrow","numpy","pandas","pyarrow","polars","stdlib"]
    scalable = ["polars","duckdb","datafusion","pandera-polars","patito","framelaw","pointblank","soda","pyarrow","arrow","columns"]
    for i in range(ROUNDS):
        jobs = [(e, False, i) for e in available]
        jobs.extend((e, True, i) for e in scalable if e in available)
        random.Random(157 + i).shuffle(jobs)
        tasks.extend(jobs)
    if args.engines:
        tasks = [t for t in tasks if t[0] in args.engines]
    def digest(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()
    interpreters = {e:args.env_root / e / "bin/python" for e in ("core","soda","gx","pointblank")}
    versions = {e:json.loads(subprocess.check_output([str(p),"-I","-c",
        "import importlib.metadata as m,json; print(json.dumps({d.metadata['Name']:d.version for d in m.distributions()}))"]))
        for e,p in interpreters.items()}
    artifacts = {f.name:digest(f) for f in args.wheels.glob("*.whl")}
    runtime = json.loads(next(args.wheels.glob("licanius_columns*.provenance.json")).read_text())["commit"]
    meta = dict(runtime=runtime, wheels=artifacts, host=platform.platform(), python=platform.python_version(),
                cpu=subprocess.check_output(["sysctl","-n","machdep.cpu.brand_string"],text=True).strip(),
                logical_cpus=os.cpu_count(), physical_ram=psutil.virtual_memory().total, versions=versions, seed=157,
                rounds=ROUNDS, warmups=WARMUPS, repeats=REPEATS, probes_before_timing=True,
                script=digest(Path(__file__)), details=digest(root/"details.py") if args.report else None,
                workers=[], failures=[], runs=[])
    if args.resume and args.out.exists():
        previous=json.loads(args.out.read_text())
        for k in ("runtime","script","details","wheels","versions"):
            assert previous[k] == meta[k]
        meta=previous
        meta["failures"]=[]
    args.log_root.mkdir(parents=True, exist_ok=True)
    for engine, defaults, i in tasks:
        key = [engine,defaults,i]
        if key in meta["workers"]:
            continue
        logpath = args.log_root / f"{engine}-{defaults}-{i}.log"
        command=[str(interpreters[ENV.get(engine,"core")]),"-I",str(Path(__file__).resolve()),"worker",
                 "--engine",engine,"--round",str(i)]
        if defaults:
            command.append("--defaults")
        if args.report:
            command.append("--report")
        batch=[]
        try:
            with logpath.open("w") as log:
                proc = subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=log,bufsize=0)
                try:
                    child=psutil.Process(proc.pid)
                    for _ in range(2 if defaults else 10):
                        assert select.select([proc.stdout],[],[],240)[0], "setup deadline"
                        msg = json.loads(proc.stdout.readline())
                        rss=peak=child.memory_info().rss
                        proc.stdin.write(b"\n")
                        deadline=time.monotonic()+240
                        while not select.select([proc.stdout],[],[],.001)[0]:
                            peak=max(peak,child.memory_info().rss)
                            assert time.monotonic()<deadline
                        run=json.loads(proc.stdout.readline())
                        assert run["boundary"]==msg["ready"]
                        batch.append(dict(**run, rss_baseline=rss, sampled_peak_rss=peak, command=command))
                    assert proc.wait(timeout=15)==0
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait()
            meta["workers"].append(key)
            meta["runs"].extend(batch)
            print("OK",key,len(meta["workers"]),flush=True)
        except Exception as error:
            meta["failures"].append(dict(job=key,error=repr(error),log=logpath.read_text()[-1500:]))
            print("FAILED",key,logpath.read_text()[-500:],flush=True)
        args.out.write_text(json.dumps(meta,indent=2)+"\n")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("mode", choices=["collect","worker"])
    parser.add_argument("--engine")
    parser.add_argument("--engines", nargs="+")
    parser.add_argument("--round", type=int)
    parser.add_argument("--defaults", action="store_true")
    parser.add_argument("--report", action="store_true")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--env-root", type=Path)
    parser.add_argument("--wheels", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--log-root", type=Path)
    args=parser.parse_args()
    (worker if args.mode=="worker" else collect)(args)
