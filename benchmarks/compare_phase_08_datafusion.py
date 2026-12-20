"""Match the Phase 0.8 ledger report with a DataFusion query."""
from __future__ import annotations

import argparse
from datetime import datetime
from decimal import Decimal
import gc
import hashlib
from importlib.metadata import distributions, version
from importlib.util import find_spec
import json
import os
from pathlib import Path
import platform
import random
import selectors
import resource
import subprocess
import sys
import tempfile
from time import monotonic, perf_counter_ns
from typing import Annotated, NamedTuple
from zipfile import BadZipFile

import numpy as np
import psutil
import pyarrow as pa

from benchmark_wheels import (
    require_licanius_installation,
    require_loaded_package,
    snapshot_environment,
    snapshot_licanius,
    snapshot_package,
)

ROWS = 1_000_000
CAP = 100
WARMUPS = 3
CALLS = 9
ROUNDS = 7
RSS_ROUNDS = 3
RSS_STAGE_TIMEOUT = 120
RSS_INTERVAL = 0.001
SEED = 8001
ENGINE_NAMES = ("licanius", "datafusion", "datafusion_prepared")
SCHEMA = pa.schema([("posted", pa.timestamp("ns", "UTC")), ("amount", pa.decimal256(76, 2))])
CODES = {
    "posted": {1: "null_not_allowed", 2: "lower_bound"},
    "amount": {1: "null_not_allowed", 2: "out_of_range", 3: "not_multiple_of"},
}
QUERY = """
WITH numbered AS (
    SELECT ROW_NUMBER() OVER () - CAST(1 AS BIGINT UNSIGNED) AS row_id, posted, amount
    FROM ledger
), checked AS (
    SELECT row_id,
           CASE WHEN posted IS NULL THEN 1
                WHEN posted < $epoch THEN 2 ELSE 0 END AS posted_code,
           CASE WHEN amount IS NULL THEN 1
                WHEN amount < $decimal_min OR amount > $decimal_max THEN 2
                WHEN amount % $step <> $zero THEN 3 ELSE 0 END AS amount_code
    FROM numbered
), failures AS (
    SELECT row_id, posted_code, amount_code
    FROM checked
    WHERE posted_code <> 0 OR amount_code <> 0
)
SELECT row_id, posted_code, amount_code,
       SUM(CAST(posted_code <> 0 AS BIGINT)) OVER () AS posted_failures,
       SUM(CAST(amount_code <> 0 AS BIGINT)) OVER () AS amount_failures
FROM failures
ORDER BY row_id
LIMIT 100
"""


class Report(NamedTuple):
    rows_examined: int
    error_count: int
    valid: bool
    truncated: bool
    errors: tuple


def fixture():
    ticks = np.arange(ROWS, dtype=np.int64)
    ticks[999::1000] = -1
    buffer = pa.allocate_buffer(ROWS * 32)
    writes = memoryview(buffer).cast("B")
    for row in range(ROWS):
        coefficient = 10**70 + 5 * row + (row % 1000 == 999)
        writes[row * 32:(row + 1) * 32] = coefficient.to_bytes(32, sys.byteorder, signed=True)
    batch = pa.RecordBatch.from_arrays([
        pa.Array.from_buffers(SCHEMA[0].type, ROWS, [None, pa.py_buffer(ticks)]),
        pa.Array.from_buffers(SCHEMA[1].type, ROWS, [None, buffer]),
    ], schema=SCHEMA)
    assert batch.nbytes == 40_000_000
    return batch


def oracle():
    failures = range(999, ROWS, 1000)
    details = tuple(
        (row, field_index, field, code, (field,), False, None)
        for row in failures[:CAP // 2]
        for field_index, (field, code) in enumerate(
            (("posted", "lower_bound"), ("amount", "not_multiple_of"))
        )
    )
    total = len(failures) * 2
    return Report(ROWS, total, False, True, details)


def make_licanius(batch):
    import licanius as lc
    import licanius.arrow as lca

    class Ledger(lca.Model):
        posted: Annotated[datetime, lc.Timestamp("ns", timezone="UTC"), lc.Ge(lc.Ticks(0))]
        amount: Annotated[Decimal, lca.Decimal256(76, 2), lc.MultipleOf(lc.Coefficient(5))]

    schema = Ledger.compile()
    stats = {}

    def call():
        import licanius as lc

        report = lc.arrow.read(batch, workers=1).validate(
            schema, options=lc.ValidationOptions(max_errors=CAP, summarize=False)
        )
        assert report.failure_summary is None
        stats.update(
            managed_bytes=report.workspace.managed_bytes,
            capacities=dict(report.workspace.categories),
            requested_workers=report.execution.requested_workers,
            effective_workers=report.execution.effective_workers,
        )
        return Report(report.rows_examined, report.error_count, report.valid, report.truncated, tuple(
            (e.row, e.field_index, e.field, e.code, e.path, e.path_truncated, e.component)
            for e in report.errors
        ))

    return call, stats


def make_datafusion(batch, mode):
    from datafusion import SessionConfig, SessionContext

    ctx = SessionContext(SessionConfig().with_target_partitions(1))
    edge = "9" * 74 + ".99"
    params = dict(
        epoch=pa.scalar(0, type=SCHEMA[0].type),
        step=pa.scalar(Decimal("0.05"), type=SCHEMA[1].type),
        zero=pa.scalar(Decimal("0"), type=SCHEMA[1].type),
        decimal_min=pa.scalar(Decimal("-" + edge), type=SCHEMA[1].type),
        decimal_max=pa.scalar(Decimal(edge), type=SCHEMA[1].type),
    )
    stats = dict(managed_bytes=None, target_partitions=1)

    def plan():
        if not batch.schema.equals(SCHEMA):
            raise ValueError("Ledger schema differs from the expected Arrow fields")
        bound = ctx.from_arrow(batch, name="ledger")
        if not bound.schema().equals(SCHEMA):
            raise ValueError("Ledger schema changed during Arrow import")
        return ctx.sql(QUERY, param_values=params)

    def materialize(query):
        tables = query.collect()
        if not tables or not tables[0].num_rows:
            return Report(len(batch), 0, True, False, ())
        rows = pa.Table.from_batches(tables).to_pydict()
        by_field = (rows["posted_failures"][0], rows["amount_failures"][0])
        assert by_field == (1000, 1000)
        total = sum(by_field)
        details = []
        for row_id, posted, amount in zip(rows["row_id"], rows["posted_code"], rows["amount_code"]):
            for field_index, (field, rule_id) in enumerate((("posted", posted), ("amount", amount))):
                if rule_id:
                    details.append((row_id, field_index, field, CODES[field][rule_id], (field,), False, None))
                    if len(details) == CAP:
                        return Report(len(batch), total, False, total > CAP, tuple(details))
        return Report(len(batch), total, False, total > len(details), tuple(details))

    if mode == "datafusion_prepared":
        query = plan()
        # Explain outside the measured calls. Record the executed operator structure.
        physical_plan = str(query.execution_plan())
        stats["physical_plan"] = physical_plan
        return lambda: materialize(query), stats

    def call():
        try:
            return materialize(plan())
        finally:
            ctx.deregister_table("ledger")

    return call, stats


def os_high_water():
    high_water = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return high_water if sys.platform == "darwin" else high_water * 1024


def report_digest(report):
    return hashlib.sha256(json.dumps(report._asdict(), separators=(",", ":")).encode()).hexdigest()


def worker(engine, rss, package_path):
    if engine == "licanius":

        require_licanius_installation(package_path, "arrow")
    else:
        import datafusion
        from datafusion import _internal

        require_loaded_package(datafusion, _internal, package_path)

    pa.set_cpu_count(1)
    pa.set_io_thread_count(1)
    batch, expected = fixture(), oracle()
    create = make_licanius if engine == "licanius" else (
        lambda batch: make_datafusion(batch, engine)
    )
    call, stats = create(batch)
    gc.collect()

    def measure():
        start = perf_counter_ns()
        report = call()
        elapsed = perf_counter_ns() - start
        return elapsed, report

    def verify(report):
        if report != expected:
            raise AssertionError(f"{engine}: expected {expected!r}, got {report!r}")

    if rss:
        print("READY", flush=True)
        if sys.stdin.readline().strip() != "START":
            raise AssertionError("Missing start signal")
        ns, report = measure()
        high_water = os_high_water()
        print("MEASURED", flush=True)
        if sys.stdin.readline().strip() != "VERIFY":
            raise AssertionError("Missing verification signal")
        verify(report)
        print(json.dumps({"first_call_ns": ns, "hwm_bytes": high_water, "stats": stats}), flush=True)
        return

    warmups, samples = [], []
    for index in range(WARMUPS + CALLS):
        ns, report = measure()
        verify(report)
        (warmups if index < WARMUPS else samples).append(ns)
        del report
    print(json.dumps({"warmups_ns": warmups, "samples_ns": samples, "stats": stats,
                      "verified_report_sha256": report_digest(expected)}))


def run_worker(engine, snapshot, env, *, rss=False):
    command = [sys.executable, __file__, "--worker", engine, "--package-path", str(snapshot)]
    if not rss:
        return json.loads(subprocess.check_output(command, text=True, timeout=120, env=env))
    return run_rss_worker(command + ["--rss"], engine, env)


def run_rss_worker(command, engine, env):
    with subprocess.Popen(
        command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env,
    ) as child:
        try:
            return collect_rss(child, engine)
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()


def collect_rss(child, engine):
    with selectors.DefaultSelector() as selector:
        selector.register(child.stdout, selectors.EVENT_READ)
        pending = bytearray()

        def read_message(stage, sample=None):
            deadline = monotonic() + RSS_STAGE_TIMEOUT
            while (newline := pending.find(b"\n")) < 0:
                remaining = deadline - monotonic()
                if remaining <= 0:
                    raise TimeoutError(f"{engine} timed out waiting for {stage}")
                interval = remaining if sample is None else min(remaining, RSS_INTERVAL)
                if selector.select(interval):
                    # Read only the available pipe bytes. A partial line must not
                    # extend the deadline, including a partial JSON report.
                    chunk = os.read(child.stdout.fileno(), 4096)
                    if not chunk:
                        raise RuntimeError(f"{engine} exited before {stage}")
                    pending.extend(chunk)
                elif sample is not None:
                    sample()
            message = bytes(pending[:newline]).strip()
            del pending[:newline + 1]
            return message

        def expect(token, sample=None):
            stage = token.decode("ascii")
            if read_message(stage, sample) != token:
                raise RuntimeError(f"{engine} sent an unexpected message while waiting for {stage}")

        def send(token):
            child.stdin.write(token + b"\n")
            child.stdin.flush()

        expect(b"READY")
        process = psutil.Process(child.pid)
        baseline = process.memory_info().rss
        samples = [baseline]

        def sample():
            samples.append(process.memory_info().rss)

        send(b"START")
        expect(b"MEASURED", sample)
        sample()
        send(b"VERIFY")
        result = json.loads(read_message("verified report"))
        if child.wait(timeout=RSS_STAGE_TIMEOUT) != 0:
            raise RuntimeError(f"{engine} child failed")

        result.update(baseline_bytes=baseline, sampled_peak_bytes=max(samples),
                      sampled_delta_bytes=max(samples) - baseline, rss_samples=len(samples))
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", choices=ENGINE_NAMES)
    parser.add_argument("--rss", action="store_true")
    parser.add_argument("--package-path", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--licanius-wheel", type=Path)
    parser.add_argument("--datafusion-wheel", type=Path)
    parser.add_argument("--revision")
    parser.add_argument("--cpu-model")
    args = parser.parse_args()
    if args.worker:
        if args.package_path is None:
            parser.error("benchmark workers require a verified installation path")
        worker(args.worker, args.rss, args.package_path)
        return
    if not (args.output and args.licanius_wheel and args.datafusion_wheel and args.revision and args.cpu_model):
        parser.error("provide the output, both wheels, the Licanius revision, and the CPU model")

    with tempfile.TemporaryDirectory(prefix="licanius-datafusion-ledger-") as directory:
        snapshot = Path(directory) / "site"
        artifacts = {}
        for package, wheel in (("licanius", args.licanius_wheel), ("datafusion", args.datafusion_wheel)):
            spec = find_spec(package)
            if spec is None or spec.origin is None:
                parser.error(f"install the supplied {package} wheel before benchmarking")
            try:
                site = Path(spec.origin).parent.parent
                artifact = (snapshot_licanius(sys.executable, wheel, snapshot, site=site)
                            if package == "licanius" else snapshot_package(site, wheel, snapshot, package=package))
            except (OSError, ValueError, BadZipFile) as error:
                parser.error(str(error))
            artifacts[package] = {
                "name": artifact["filename"],
                "sha256": artifact["sha256"],
                "verified_package_files": sum(path.is_file() for path in (snapshot / package).rglob("*")),
            }
        run_comparison(args, snapshot, artifacts)


def run_comparison(args, snapshot, artifacts):
    env = snapshot_environment(snapshot)
    versions = {name: version(name) for name in ("pyarrow", "numpy", "psutil")}
    versions.update({
        dist.metadata["Name"]: dist.version
        for dist in distributions(path=[str(snapshot)])
    })
    evidence = {
        "protocol": "phase-0.8-datafusion-ledger-v1",
        "revision": args.revision,
        "artifacts": artifacts,
        "versions": versions,
        "platform": platform.platform(), "cpu_model": args.cpu_model, "logical_cpus": os.cpu_count(),
        "python": platform.python_version(), "ram_bytes": psutil.virtual_memory().total,
        "load_start": os.getloadavg(),
        "row_count": ROWS, "logical_input_bytes": ROWS * 40, "issue_cap": CAP,
        "report_fields": Report._fields,
        "expected_report": oracle()._asdict(), "expected_report_sha256": report_digest(oracle()),
        "tokio_worker_threads": os.environ.get("TOKIO_WORKER_THREADS"),
        "rss_interval_ms": RSS_INTERVAL * 1000,
        "seed": SEED, "warmups": WARMUPS, "calls_per_process": CALLS,
        "timing_rounds": [], "memory_rounds": [],
    }
    rng = random.Random(SEED)
    for rounds, name, sample_rss in ((ROUNDS, "timing_rounds", False), (RSS_ROUNDS, "memory_rounds", True)):
        for index in range(rounds):
            order = list(ENGINE_NAMES)
            rng.shuffle(order)
            results = {}
            for engine in order:
                results[engine] = run_worker(engine, snapshot, env, rss=sample_rss)
            evidence[name].append({"order": order, "results": results})
            print(f"Completed {name} {index + 1}/{rounds}: {', '.join(order)}", flush=True)
    evidence["load_end"] = os.getloadavg()
    args.output.write_text(json.dumps(evidence, indent=2) + "\n")


if __name__ == "__main__":
    main()
