#!/usr/bin/env python3
"""Expanded Phase 0.2.0 comparison: prepared data, separately sampled RSS, matched layouts."""

try:
    from benchmarks._legacy_routes import legacy
except ImportError:  # Run as a script from the benchmarks directory.
    from _legacy_routes import legacy
import argparse
import contextlib
import gc
import importlib.metadata as md
import importlib.util
import zipfile
import hashlib
import json
import os
import platform
import resource
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Annotated

os.environ["GX_ANALYTICS_ENABLED"] = "false"
os.environ["SODA_CORE_TELEMETRY_ENABLED"] = "false"
os.environ["POLARS_MAX_THREADS"] = "1"
os.environ["RAYON_NUM_THREADS"] = "1"
NAMES = ["id", "age", "salary"]
LIMITS = [(1, 10**9), (18, 120), (0.0, 1e9)]
CONTRACT = """dataset: benchmark/main/employee
checks:
  - schema:
      allow_extra_columns: false
      allow_other_column_order: false
columns:
  - name: id
    data_type: bigint
    checks:
      - missing:
      - invalid:
          valid_min: 1
          valid_max: 1000000000
  - name: age
    data_type: smallint
    checks:
      - missing:
      - invalid:
          valid_min: 18
          valid_max: 120
  - name: salary
    data_type: double
    checks:
      - missing:
      - invalid:
          valid_min: 0
          valid_max: 1000000000
"""


def data(method, n=0, bad=False, row=None):
    import numpy as np
    import pyarrow as pa

    wide = method in ("framelaw", "licanius_wide")
    unsigned = method in ("patito", "pandera", "licanius_polars", "polars") or wide
    types = (
        [pa.uint64(), pa.uint64() if wide else pa.uint8(), pa.float64()]
        if unsigned
        else [pa.int64(), pa.int16(), pa.float64()]
    )
    if row is None:
        a = np.arange(1, n + 1, dtype=np.uint64 if unsigned else np.int64)
        # Deterministic varied ages and salaries; the same logical values across backends.
        age = (18 + a % 63).astype(
            (np.uint64 if wide else np.uint8) if unsigned else np.int16
        )
        salary = (25_000 + (a % 175_001)).astype(np.float64)
        arrays = [a, age, salary]
        if bad:
            # Sparse failure workload: exactly 1% of rows, three bad fields per row.
            for column, invalid in zip(arrays, (0, 0, -1.0)):
                column[::100] = invalid
        if method == "gx":
            import pandas as pd

            return pd.DataFrame(dict(zip(NAMES, arrays)), copy=False)
        table = pa.Table.from_arrays(
            [pa.array(v, type=t) for v, t in zip(arrays, types)], names=NAMES
        )
    else:
        if method == "gx":
            import pandas as pd

            if None in row:
                return pd.DataFrame(
                    {
                        k: pd.Series([v], dtype=t)
                        for k, v, t in zip(NAMES, row, ["Int64", "Int16", "Float64"])
                    }
                )
            return pd.DataFrame(
                {
                    k: np.array([v], dtype=t)
                    for k, v, t in zip(NAMES, row, [np.int64, np.int16, np.float64])
                }
            )
        table = pa.Table.from_arrays(
            [pa.array([v], type=t) for v, t in zip(row, types)], names=NAMES
        )
    if unsigned:
        import polars as pl

        return pl.from_arrow(table)
    return table


def prepare(method, workers):
    if method.startswith("licanius"):
        from licanius import (
            ValidationModel,
            UInt64,
            UInt8,
            Int64,
            Int16,
            Float64,
            Range,
        )

        ID = Int64 if method == "licanius_signed" else UInt64
        AGE = (
            Int16
            if method == "licanius_signed"
            else UInt64
            if method == "licanius_wide"
            else UInt8
        )

        class Employee(ValidationModel):
            id: Annotated[ID, Range(1, 10**9)]
            age: Annotated[AGE, Range(18, 120)]
            salary: Annotated[Float64, Range(0.0, 1e9)]

        model = Employee.compile()
        managed = legacy(model).estimate_workspace(mode="arrow", max_errors=100).required_bytes

        def run(x):
            r = legacy(model).validate_many(x, max_errors=100)
            return r.valid, r.error_count, managed

        return run, lambda x: x
    if method in ("pandera", "framelaw"):
        import polars as pl

        dtypes = [
            pl.UInt64,
            pl.UInt64 if method == "framelaw" else pl.UInt8,
            pl.Float64,
        ]
        if method == "pandera":
            import pandera.polars as p

            schema = p.DataFrameSchema(
                {
                    c: p.Column(
                        t, p.Check.in_range(lo, hi), nullable=False, coerce=False
                    )
                    for c, t, (lo, hi) in zip(NAMES, dtypes, LIMITS)
                },
                strict=True,
                ordered=True,
                coerce=False,
            )

            def run(x):
                try:
                    schema.validate(x, lazy=True)
                    return True, None, None
                except (p.errors.SchemaError, p.errors.SchemaErrors):
                    return False, None, None
        else:
            import framelaw as f

            schema = f.Schema(
                {
                    c: f.Column(
                        t, nullable=False, checks=[f.checks.column.between(lo, hi)]
                    )
                    for c, t, (lo, hi) in zip(NAMES, dtypes, LIMITS)
                },
                lazy=True,
            )

            def run(x):
                if x.columns != NAMES or x.dtypes != dtypes:
                    return False, None, None
                result = schema.validate(x, raise_on_error=False)
                return result is None or result.is_valid(), None, None

        return run, lambda x: x
    if method == "patito":
        import polars as pl
        import patito as pt
        from patito.exceptions import DataFrameValidationError

        class Employee(pt.Model):
            id: int = pt.Field(dtype=pl.UInt64, ge=1, le=10**9)
            age: int = pt.Field(dtype=pl.UInt8, ge=18, le=120)
            salary: float = pt.Field(dtype=pl.Float64, ge=0.0, le=1e9)

        def run(x):
            if x.columns != NAMES:
                return False, None, None
            try:
                Employee.validate(
                    x,
                    allow_missing_columns=False,
                    allow_superfluous_columns=False,
                    drop_superfluous_columns=False,
                )
                return True, None, None
            except DataFrameValidationError:
                return False, None, None

        return run, lambda x: x
    if method == "polars":
        import polars as pl

        def run(x):
            if x.columns != NAMES or x.dtypes != [pl.UInt64, pl.UInt8, pl.Float64]:
                return False, None, None
            es = []
            for c, (lo, hi) in zip(NAMES, LIMITS):
                ok = pl.col(c).is_between(lo, hi, closed="both")
                if c == "salary":
                    ok = ok & pl.col(c).is_finite()
                es.append((~ok).fill_null(True).sum().alias(c))
            n = sum(x.select(es).row(0))
            return n == 0, n, None

        return run, lambda x: x
    if method == "gx":
        import great_expectations as gx
        from great_expectations import expectations as gxe

        ctx = gx.get_context(mode="ephemeral")
        bd = (
            ctx.data_sources.add_pandas(name="bench")
            .add_dataframe_asset(name="employee")
            .add_batch_definition_whole_dataframe("all")
        )
        checks = [gxe.ExpectTableColumnsToMatchOrderedList(column_list=NAMES)]
        for c, t, (lo, hi) in zip(NAMES, ["int64", "int16", "float64"], LIMITS):
            checks.extend(
                [
                    gxe.ExpectColumnValuesToBeOfType(column=c, type_=t),
                    gxe.ExpectColumnValuesToNotBeNull(column=c),
                    gxe.ExpectColumnValuesToBeBetween(
                        column=c, min_value=lo, max_value=hi, mostly=1.0
                    ),
                ]
            )
        suite = gx.ExpectationSuite(name="bench", expectations=checks)

        def run(x):
            batch = bd.get_batch(batch_parameters={"dataframe": x})
            r = batch.validate(
                suite,
                result_format={
                    "result_format": "BASIC",
                    "partial_unexpected_count": 100,
                },
            )
            assert len(r.results) == 10
            for item in r.results:
                assert not item.exception_info.get("raised_exception"), (
                    item.exception_info
                )
            c = sum(
                item.result.get("unexpected_count", 0)
                for item in r.results
                if item.expectation_config.type
                in (
                    "expect_column_values_to_not_be_null",
                    "expect_column_values_to_be_between",
                )
            )
            return r.success, c, None

        return run, lambda x: x
    if method == "soda":
        import duckdb
        from soda_core.common.yaml import ContractYamlSource
        from soda_duckdb.common.data_sources.duckdb_data_source import (
            DuckDBDataSourceImpl,
        )
        from soda_core.contracts.contract_verification import (
            ContractVerificationSession,
        )

        def setup(x):
            con = duckdb.connect(":memory:", config={"threads": workers})
            con.register("employee", x)
            return con, DuckDBDataSourceImpl.from_existing_cursor(con, "benchmark")

        def run(x):
            con, ds = x
            r = ContractVerificationSession.execute(
                [ContractYamlSource.from_str(CONTRACT)],
                data_source_impls=[ds],
                soda_cloud_publish_results=False,
            )
            assert not r.has_errors, r.get_errors_str()
            assert len(r.results) == 1 and r.results[0].number_of_checks == 7
            c = sum(
                item.diagnostic_metric_values["missing_count"]
                for item in r.results[0].check_results
                if item.check.type == "missing"
            )
            c += sum(
                item.diagnostic_metric_values["invalid_count"]
                for item in r.results[0].check_results
                if item.check.type == "invalid"
            )
            return r.is_passed, c, None

        return run, setup
    raise ValueError(method)


def smoke(method, workers):
    fn, setup = prepare(method, workers)
    cases = [
        ((1, 18, 0.0), True),
        ((10**9, 120, 1e9), True),
        ((0, 18, 0.0), False),
        ((10**9 + 1, 18, 0.0), False),
        ((1, 17, 0.0), False),
        ((1, 121, 0.0), False),
        ((1, 18, -1.0), False),
        ((1, 18, 1e9 + 1), False),
        ((1, 18, float("nan")), False),
        ((1, 18, float("inf")), False),
        ((None, 18, 0.0), False),
        ((1, None, 0.0), False),
        ((1, 18, None), False),
    ]
    for row, expected in cases:
        x = setup(data(method, row=row))
        try:
            assert fn(x)[0] == expected, (method, row, expected)
        finally:
            if method == "soda":
                x[0].close()
    return len(cases)


def hwm():
    x = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return x if sys.platform == "darwin" else x * 1024


def child(a):
    import psutil

    real = sys.stdout
    with contextlib.redirect_stdout(sys.stderr):
        if a.smoke:
            count = smoke(a.method, a.workers)
            print(
                json.dumps({"method": a.method, "passed": count}), file=real, flush=True
            )
            return
        fn, setup = prepare(a.method, a.workers)
        source = data(a.method, a.rows, a.bad)
        x = setup(source)
        for _ in range(a.warmups):
            assert fn(x)[0] == (not a.bad)
        gc.collect()
        proc = psutil.Process()
        print(
            json.dumps(
                {"baseline_rss_bytes": proc.memory_info().rss, "setup_hwm_bytes": hwm()}
            ),
            file=real,
            flush=True,
        )
        assert sys.stdin.readline()
        times = []
        for _ in range(a.repeats):
            t = time.perf_counter_ns()
            valid, count, managed = fn(x)
            times.append((time.perf_counter_ns() - t) / 1e9)
            assert valid == (not a.bad), (a.method, valid, a.bad)
            if count is not None:
                assert count == (3 * ((a.rows + 99) // 100) if a.bad else 0), (
                    a.method,
                    count,
                )
        print(
            json.dumps(
                dict(
                    seconds=times,
                    valid=valid,
                    error_cells=count,
                    managed_bytes=managed,
                    process_hwm_bytes=hwm(),
                    ending_rss_bytes=proc.memory_info().rss,
                )
            ),
            file=real,
            flush=True,
        )


def one(method, n, bad, w, repeats, warmups):
    import psutil

    cmd = [
        sys.executable,
        __file__,
        "--child",
        "--method",
        method,
        "--rows",
        str(n),
        "--workers",
        str(w),
        "--repeats",
        str(repeats),
        "--warmups",
        str(warmups),
    ] + (["--bad"] if bad else [])
    meta = dict(
        method=method,
        rows=n,
        scenario="sparse_invalid" if bad else "valid",
        workers=w,
        repeats=repeats,
        layout="UInt64/UInt64/Float64"
        if method in ("framelaw", "licanius_wide")
        else "UInt64/UInt8/Float64"
        if method in ("patito", "pandera", "licanius_polars", "polars")
        else "Int64/Int16/Float64",
        input={
            "gx": "pandas (NumPy)",
            "soda": "DuckDB registered Arrow",
            "licanius_signed": "Arrow",
        }.get(method, "Polars"),
    )
    with tempfile.TemporaryFile(mode="w+") as err:
        p = subprocess.Popen(
            cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err, text=True
        )
        try:
            line = p.stdout.readline()
            if not line:
                raise RuntimeError("child exited before input ready")
            ready = json.loads(line)
            peak = ready["baseline_rss_bytes"]
            proc = psutil.Process(p.pid)
            p.stdin.write("go\n")
            p.stdin.close()
            deadline = time.monotonic() + 240
            while p.poll() is None:
                if time.monotonic() > deadline:
                    raise RuntimeError("timeout")
                try:
                    peak = max(peak, proc.memory_info().rss)
                except psutil.NoSuchProcess:
                    break
                time.sleep(0.0005)
            rest = p.stdout.read()
            if p.wait() != 0:
                raise RuntimeError("child failed")
            r = json.loads(rest)
            r.update(ready)
            r["sampled_peak_rss_bytes"] = max(peak, r["ending_rss_bytes"])
            r["sampled_extra_rss_bytes"] = max(
                0, r["sampled_peak_rss_bytes"] - ready["baseline_rss_bytes"]
            )
            r["new_hwm_bytes"] = max(
                0, r["process_hwm_bytes"] - ready["setup_hwm_bytes"]
            )
            r["median_seconds"] = statistics.median(r["seconds"])
            r["rows_per_second"] = n / r["median_seconds"]
            return dict(meta, status="ok", **r)
        except Exception as e:
            if p.poll() is None:
                p.kill()
                p.wait()
            err.seek(0)
            return dict(meta, status="error", error=str(e) + "\n" + err.read()[-8000:])
        finally:
            if p.poll() is None:
                p.kill()
                p.wait()


def verify_wheel(wheel):
    """Reject accidentally benchmarking a different installed Licanius build."""
    spec = importlib.util.find_spec("licanius")
    if spec is None or spec.origin is None:
        raise ValueError("Install the supplied Licanius wheel before benchmarking")
    root = Path(spec.origin).parent.parent
    with zipfile.ZipFile(wheel) as archive:
        files = [
            name
            for name in archive.namelist()
            if name.startswith("licanius/") and not name.endswith("/")
        ]
        if not files or any(
            not (root / name).is_file()
            or archive.read(name) != (root / name).read_bytes()
            for name in files
        ):
            raise ValueError("Installed Licanius files do not match the supplied wheel")
    return hashlib.sha256(wheel.read_bytes()).hexdigest()


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--suite", choices=["polars", "patito", "gx", "soda"])
    ap.add_argument("--out", type=Path)
    ap.add_argument("--wheel", type=Path)
    ap.add_argument("--child", action="store_true")
    ap.add_argument("--smoke", action="store_true")
    ap.add_argument("--method")
    ap.add_argument("--rows", type=int)
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--repeats", type=int, default=5)
    ap.add_argument("--warmups", type=int, default=2)
    ap.add_argument("--processes", type=int, default=3)
    ap.add_argument("--bad", action="store_true")
    a = ap.parse_args()
    if a.child:
        return child(a)
    import psutil

    if not a.suite or not a.wheel or not a.out:
        ap.error("suite, wheel and out required")
    if a.processes < 1 or a.repeats < 1 or a.warmups < 0:
        ap.error("positive processes/repeats and nonnegative warmups required")
    wheel_hash = verify_wheel(a.wheel)
    methods = {
        "polars": ["licanius_polars", "pandera", "licanius_wide", "framelaw"],
        "patito": ["licanius_polars", "patito"],
        "gx": ["licanius_signed", "gx"],
        "soda": ["licanius_signed", "soda"],
    }[a.suite]
    metadata = dict(
        platform=platform.platform(),
        fixture="varied ages and salaries, sequential unique IDs; sparse failures at every 100th row",
        python=platform.python_version(),
        logical_cpus=os.cpu_count(),
        total_ram_bytes=psutil.virtual_memory().total,
        versions={},
        wheel=a.wheel.name,
        wheel_sha256=wheel_hash,
        processes=a.processes,
        warmups=a.warmups,
        repetitions=a.repeats,
        rss_interval_ms=0.5,
    )
    for pkg in [
        "licanius",
        "numpy",
        "pyarrow",
        "polars",
        "pandas",
        "pandera",
        "framelaw",
        "patito",
        "great-expectations",
        "soda-core",
        "soda-duckdb",
        "duckdb",
        "psutil",
    ]:
        try:
            metadata["versions"][pkg] = md.version(pkg)
        except md.PackageNotFoundError:
            pass
    result = dict(metadata=metadata, smoke=[], timing_runs=[], rss_runs=[])

    def save():
        a.out.write_text(json.dumps(result, indent=2) + "\n")

    for m in methods:
        p = subprocess.run(
            [
                sys.executable,
                __file__,
                "--child",
                "--smoke",
                "--method",
                m,
                "--workers",
                "1",
            ],
            capture_output=True,
            text=True,
        )
        if p.returncode:
            raise RuntimeError(p.stderr[-10000:])
        result["smoke"].append(json.loads(p.stdout))
        print("SMOKE", p.stdout.strip(), flush=True)
        save()
    for n, bad in [
        (100_000, False),
        (1_000_000, False),
        (5_000_000, False),
        (1_000_000, True),
    ]:
        for m in methods:
            for idx in range(a.processes):
                r = one(m, n, bad, 1, a.repeats, a.warmups)
                r["process_index"] = idx
                if r["status"] != "ok":
                    raise RuntimeError(r["error"])
                result["timing_runs"].append(r)
                save()
                print(m, n, bad, idx, round(r["median_seconds"] * 1000, 3), flush=True)
            r = one(m, n, bad, 1, 1, 0)
            if r["status"] != "ok":
                raise RuntimeError(r["error"])
            result["rss_runs"].append(r)
            save()
            print(
                m,
                n,
                bad,
                "RSS",
                round(r["sampled_extra_rss_bytes"] / 2**20, 3),
                flush=True,
            )


if __name__ == "__main__":
    main()
