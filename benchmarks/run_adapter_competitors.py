#!/usr/bin/env python3
"""Compare each Licanius adapter with its closest competitors on one shared workload.

Every engine answers the same question: how many cells in this batch break the
schema? Each run happens in a fresh process with one worker or thread. Input
preparation (record creation, JSON encoding, Arrow and Polars construction,
schema and validator compilation) happens before timing. Every measured result
is checked against an independent count before its timings are kept.

Workload (5 fields): id int >= 1, age int in [18, 120], score float in
[0, 100], name non-empty str, active bool. The sparse scenario breaks one cell
in 1% of rows, rotating over id, age, score and name, so engines that stop at
the first failure inside a record still report the same failed-cell count.
"""

from typing import Annotated

import argparse
import gc
import importlib.metadata as md
import json
import os
import platform
import statistics
import subprocess
import sys
import time
from pathlib import Path

os.environ.setdefault("POLARS_MAX_THREADS", "1")
os.environ.setdefault("RAYON_NUM_THREADS", "1")

ENGINES = {
    "records": ["licanius", "pydantic", "msgspec", "fastjsonschema"],
    "json": ["licanius", "pydantic", "msgspec", "fastjsonschema"],
    "arrow": ["licanius", "pyarrow", "polars", "duckdb", "pandera"],
}
DEFAULT_ROWS = {"records": 100_000, "json": 100_000, "arrow": 1_000_000}
SCENARIOS = ("valid", "sparse")
CAP = 100
PACKAGES = (
    "licanius", "licanius-api", "licanius-records", "licanius-json", "licanius-arrow", "pyarrow",
    "pydantic", "pydantic-core", "msgspec", "fastjsonschema", "polars", "duckdb", "pandera",
)


def make_columns(rows: int, scenario: str):
    ids = list(range(1, rows + 1))
    ages = [18 + (i % 103) for i in range(rows)]
    scores = [float(i % 10_001) / 100.0 for i in range(rows)]
    names = [f"user{i % 997}" for i in range(rows)]
    active = [i % 3 == 0 for i in range(rows)]
    bad = 0
    if scenario == "sparse":
        for k, i in enumerate(range(37, rows, 100)):
            which = k % 4
            if which == 0:
                ids[i] = 0
            elif which == 1:
                ages[i] = 121
            elif which == 2:
                scores[i] = -0.5
            else:
                names[i] = ""
            bad += 1
    return {"id": ids, "age": ages, "score": scores, "name": names, "active": active}, bad


def records(cols):
    keys = list(cols)
    return [dict(zip(keys, values)) for values in zip(*cols.values())]


JSON_SCHEMA = {
    "type": "object",
    "required": ["id", "age", "score", "name", "active"],
    "additionalProperties": False,
    "properties": {
        "id": {"type": "integer", "minimum": 1},
        "age": {"type": "integer", "minimum": 18, "maximum": 120},
        "score": {"type": "number", "minimum": 0, "maximum": 100},
        "name": {"type": "string", "minLength": 1},
        "active": {"type": "boolean"},
    },
}


def licanius_schema():

    import licanius as lc

    class Row(lc.ValidationModel):
        id: Annotated[int, lc.Ge(1)]
        age: Annotated[int, lc.Range(18, 120)]
        score: Annotated[float, lc.Range(0.0, 100.0)]
        name: Annotated[str, lc.MinLength(1)]
        active: bool

    return Row.compile()


def pydantic_adapter():

    from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

    class Row(BaseModel):
        model_config = ConfigDict(strict=True, extra="forbid")
        id: Annotated[int, Field(ge=1)]
        age: Annotated[int, Field(ge=18, le=120)]
        score: Annotated[float, Field(ge=0, le=100)]
        name: Annotated[str, Field(min_length=1)]
        active: bool

    return TypeAdapter(list[Row])


def msgspec_struct():

    import msgspec

    class Row(msgspec.Struct, forbid_unknown_fields=True):
        id: Annotated[int, msgspec.Meta(ge=1)]
        age: Annotated[int, msgspec.Meta(ge=18, le=120)]
        score: Annotated[float, msgspec.Meta(ge=0, le=100)]
        name: Annotated[str, msgspec.Meta(min_length=1)]
        active: bool

    return Row


def per_record(check, error_type):
    def run(rows):
        failed = 0
        for row in rows:
            try:
                check(row)
            except error_type:
                failed += 1
        return failed

    return run


def build(adapter: str, engine: str, rows: int, scenario: str):
    """Return (prepared input, callable returning the failed-cell count, expected count)."""
    cols, bad = make_columns(rows, scenario)

    if adapter == "records":
        data = records(cols)
        if engine == "licanius":
            import licanius as lc
            schema = licanius_schema()
            options = lc.ValidationOptions(max_errors=CAP)
            return data, lambda d: lc.records.read(d).validate(schema, options=options).error_count, bad
        if engine == "pydantic":
            from pydantic import ValidationError

            ta = pydantic_adapter()

            def run(d):
                try:
                    ta.validate_python(d)
                    return 0
                except ValidationError as exc:
                    return exc.error_count()

            return data, run, bad
        if engine == "msgspec":
            import msgspec

            Row = msgspec_struct()
            return data, per_record(lambda r: msgspec.convert(r, Row), msgspec.ValidationError), bad
        if engine == "fastjsonschema":
            import fastjsonschema

            validate = fastjsonschema.compile(JSON_SCHEMA)
            return data, per_record(validate, fastjsonschema.JsonSchemaValueException), bad

    if adapter == "json":
        data = json.dumps(records(cols), separators=(",", ":")).encode()
        if engine == "licanius":
            import licanius as lc
            schema = licanius_schema()
            options = lc.ValidationOptions(max_errors=CAP)
            return data, lambda d: lc.json.read(d).validate(schema, options=options).error_count, bad
        if engine == "pydantic":
            from pydantic import ValidationError

            ta = pydantic_adapter()

            def run(d):
                try:
                    ta.validate_json(d)
                    return 0
                except ValidationError as exc:
                    return exc.error_count()

            return data, run, bad
        if engine == "msgspec":
            import msgspec

            Row = msgspec_struct()
            typed = msgspec.json.Decoder(list[Row])
            raw = msgspec.json.Decoder()
            check = per_record(lambda r: msgspec.convert(r, Row), msgspec.ValidationError)

            # Typed decoding stops at the first failure, so count failures
            # record by record only when the fast typed path rejects the document.
            def run(d):
                try:
                    typed.decode(d)
                    return 0
                except msgspec.ValidationError:
                    return check(raw.decode(d))

            return data, run, bad
        if engine == "fastjsonschema":
            import fastjsonschema
            import orjson

            validate = fastjsonschema.compile(JSON_SCHEMA)
            check = per_record(validate, fastjsonschema.JsonSchemaValueException)
            return data, lambda d: check(orjson.loads(d)), bad

    if adapter == "arrow":
        import pyarrow as pa

        table = pa.table(
            {
                "id": pa.array(cols["id"], pa.int64()),
                "age": pa.array(cols["age"], pa.int64()),
                "score": pa.array(cols["score"], pa.float64()),
                "name": pa.array(cols["name"], pa.string()),
                "active": pa.array(cols["active"], pa.bool_()),
            }
        )
        if engine == "licanius":
            import licanius as lc
            schema = licanius_schema()
            options = lc.ValidationOptions(max_errors=CAP)
            return table, lambda t: lc.arrow.read(t, workers=1).validate(schema, options=options).error_count, bad
        if engine == "pyarrow":
            import pyarrow.compute as pc

            def bad_cells(mask):
                return pc.sum(pc.invert(pc.fill_null(mask, False))).as_py() or 0

            def run(t):
                return (
                    bad_cells(pc.greater_equal(t["id"], 1))
                    + bad_cells(pc.and_(pc.greater_equal(t["age"], 18), pc.less_equal(t["age"], 120)))
                    + bad_cells(pc.and_(pc.greater_equal(t["score"], 0.0), pc.less_equal(t["score"], 100.0)))
                    + bad_cells(pc.greater_equal(pc.utf8_length(t["name"]), 1))
                    + t["active"].null_count
                )

            return table, run, bad
        if engine == "polars":
            import polars as pl

            frame = pl.from_arrow(table)
            c = pl.col
            checks = [
                ~(c("id") >= 1).fill_null(False),
                ~c("age").is_between(18, 120).fill_null(False),
                ~c("score").is_between(0.0, 100.0).fill_null(False),
                ~(c("name").str.len_chars() >= 1).fill_null(False),
                c("active").is_null(),
            ]
            expr = pl.sum_horizontal([e.sum() for e in checks])
            return frame, lambda f: f.select(expr).item(), bad
        if engine == "duckdb":
            import duckdb

            con = duckdb.connect()
            con.execute("SET threads=1")
            con.register("t", table)
            sql = """
                SELECT
                  count(*) FILTER (WHERE id IS NULL OR id < 1)
                + count(*) FILTER (WHERE age IS NULL OR age NOT BETWEEN 18 AND 120)
                + count(*) FILTER (WHERE score IS NULL OR NOT (score BETWEEN 0 AND 100))
                + count(*) FILTER (WHERE name IS NULL OR length(name) < 1)
                + count(*) FILTER (WHERE active IS NULL)
                FROM t
            """
            return table, lambda _t: con.execute(sql).fetchone()[0], bad
        if engine == "pandera":
            import pandera.polars as pa_pl
            import polars as pl

            frame = pl.from_arrow(table)
            schema = pa_pl.DataFrameSchema(
                {
                    "id": pa_pl.Column(pl.Int64, pa_pl.Check.ge(1)),
                    "age": pa_pl.Column(pl.Int64, pa_pl.Check.in_range(18, 120)),
                    "score": pa_pl.Column(pl.Float64, pa_pl.Check.in_range(0.0, 100.0)),
                    "name": pa_pl.Column(pl.String, pa_pl.Check.str_length(min_value=1)),
                    "active": pa_pl.Column(pl.Boolean),
                },
                strict=True,
            )

            def run(f):
                try:
                    schema.validate(f, lazy=True)
                    return 0
                except pa_pl.errors.SchemaErrors as exc:
                    return exc.failure_cases.height

            return frame, run, bad

    raise SystemExit(f"unknown engine {adapter}/{engine}")


def child(args) -> None:
    data, run, expected = build(args.adapter, args.engine, args.rows, args.scenario)
    for _ in range(args.warmups):
        got = run(data)
        if got != expected:
            raise SystemExit(f"{args.adapter}/{args.engine}/{args.scenario}: counted {got}, expected {expected}")
    times = []
    gc.collect()
    gc.disable()
    for _ in range(args.repetitions):
        start = time.perf_counter_ns()
        got = run(data)
        times.append(time.perf_counter_ns() - start)
        if got != expected:
            raise SystemExit(f"{args.adapter}/{args.engine}/{args.scenario}: counted {got}, expected {expected}")
    gc.enable()
    print(json.dumps({"failed_cells": got, "ns": times}))


def versions():
    out = {}
    for name in PACKAGES:
        try:
            out[name] = md.version(name)
        except md.PackageNotFoundError:
            out[name] = None
    return out


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--adapter", choices=list(ENGINES), action="append")
    p.add_argument("--engine", action="append", help="limit to these engines")
    p.add_argument("--rows", type=int, help="override the per-adapter row count")
    p.add_argument("--scenario", choices=SCENARIOS)
    p.add_argument("--processes", type=int, default=3)
    p.add_argument("--warmups", type=int, default=2)
    p.add_argument("--repetitions", type=int, default=5)
    p.add_argument("--output", type=Path, default=Path("benchmarks/results/adapter-competitors.json"))
    p.add_argument("--child", action="store_true", help=argparse.SUPPRESS)
    args = p.parse_args()

    if args.child:
        args.adapter = args.adapter[0]
        args.engine = args.engine[0]
        child(args)
        return

    results = []
    for adapter in args.adapter or list(ENGINES):
        rows = args.rows or DEFAULT_ROWS[adapter]
        for scenario in [args.scenario] if args.scenario else SCENARIOS:
            for engine in ENGINES[adapter]:
                if args.engine and engine not in args.engine:
                    continue
                samples, failed = [], None
                for _ in range(args.processes):
                    cmd = [
                        sys.executable, __file__, "--child", "--adapter", adapter, "--engine", engine,
                        "--rows", str(rows), "--scenario", scenario,
                        "--warmups", str(args.warmups), "--repetitions", str(args.repetitions),
                    ]
                    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
                    if proc.returncode:
                        raise SystemExit(proc.stderr or proc.stdout)
                    out = json.loads(proc.stdout.strip().splitlines()[-1])
                    samples += out["ns"]
                    failed = out["failed_cells"]
                median = statistics.median(samples)
                results.append(
                    {
                        "adapter": adapter, "engine": engine, "scenario": scenario, "rows": rows,
                        "failed_cells": failed, "median_ns": median, "min_ns": min(samples),
                        "max_ns": max(samples), "samples_ns": samples,
                    }
                )
                print(f"{adapter:8} {scenario:6} {engine:15} {median / 1e6:10.3f} ms  failed={failed}", flush=True)

    record = {
        "benchmark": "adapter-competitors",
        "protocol": {
            "processes": args.processes, "warmups": args.warmups, "repetitions": args.repetitions,
            "threads": 1, "max_errors": CAP, "sparse_failure_rate": 0.01,
        },
        "host": {
            "system": platform.system(), "machine": platform.machine(), "processor": platform.processor(),
            "python": platform.python_version(), "cpu_count": os.cpu_count(),
        },
        "versions": versions(),
        "results": results,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(record, indent=2) + "\n")


if __name__ == "__main__":
    main()
