"""Compare published Licanius wheels with text and binary validation peers."""

from __future__ import annotations

try:
    from benchmarks._legacy_routes import legacy
except ImportError:  # Run as a script from the benchmarks directory.
    from _legacy_routes import legacy
import argparse
from collections import Counter
import gc
from importlib.metadata import distributions, version
import json
import os
from pathlib import Path
import platform
import random
import re
import site
from statistics import median
import subprocess
import sys
import time
from typing import Annotated
from uuid import UUID

from run_phase_02 import cpu_model
from run_phase_03 import check_artifact, report_verifier, require, use_verified_installation
from run_phase_05 import token_cases

ROOT = Path(__file__).resolve().parents[1]
BASELINE_MANIFEST = ROOT / "docs/releases/0.5.0-release-manifest.json"
CAP = 100
SEED = 505072
ARROW_ROWS = 1_000_000
PYTHON_ROWS = 100_000
USERNAME = r"[a-z][a-z0-9_]*"
FULL_REGEX = rf"\A{USERNAME}\z"
STATES = ("active", "queued", "closed")
ARROW_COLUMNS = {"mixed": ("text", "raw"), "text": ("username", "state")}
CASES = {
    "mixed": {"licanius": (1, 4), "arrow-compute": (1,), "acero": (1, 4),
              "polars": (1, 4), "pandera": (1, 4)},
    "text": {"licanius": (1, 4), "proofframe": (1, 4), "pandera": (1, 4)},
    "python": {"licanius": (1,), "pydantic": (1,), "msgspec-batch": (1,), "msgspec-rows": (1,)},
}


def arrow_fixture(workload, variant):
    import numpy as np
    import pyarrow as pa

    row = np.arange(ARROW_ROWS, dtype=np.int32)
    bad = row[::100] if variant == "sparse" else row[:0]
    names = ARROW_COLUMNS[workload]
    if workload == "mixed":
        tokens = token_cases("unicode")
        pools = ((*tokens, ""), (b"\x00\xff", b""))
        ids = [row % len(tokens), np.zeros_like(row)]
        ids[0][bad], ids[1][bad] = len(tokens), 1

        def rules(text, raw):
            text_failure = "min_length" if len(text) < 2 else None if "!" in text else "substring_missing"
            return text_failure, None if len(raw) >= 1 else "min_length"

    else:
        pools = (tuple(f"user_{index:04d}" for index in range(1024)) + ("Invalid!",),
                 (*STATES, "unknown"))
        ids = [row % (len(pools[0]) - 1), row % len(STATES)]
        ids[0][bad[::2]], ids[1][bad[1::2]] = len(pools[0]) - 1, len(STATES)

        def rules(username, state):
            return (None if re.fullmatch(USERNAME, username) else "pattern_mismatch",
                    None if state in STATES else "not_in_set")

    failures = []
    for index in bad:
        values = [pool[indices[index]] for pool, indices in zip(pools, ids)]
        failures.extend((int(index), field, code) for field, code in enumerate(rules(*values)) if code)
    require(len(failures) == len(bad) * (2 if workload == "mixed" else 1), "bad fixture oracle")
    source = pa.record_batch([pa.array(pool).take(pa.array(indices)) for pool, indices in zip(pools, ids)],
                             names=names)
    return source, failures


def licanius_adapter(workload, source, failures, workers):
    import licanius as lc

    annotations = {
        "mixed": {"text": Annotated[str, lc.MinLength(2), lc.Contains("!")],
                  "raw": Annotated[bytes, lc.MinLength(1)]},
        "text": {"username": Annotated[str, lc.Pattern(USERNAME, mode="full")],
                 "state": Annotated[str, lc.OneOf(*STATES)]},
        "python": {"username": Annotated[str, lc.MinLength(3), lc.MaxLength(32),
                                         lc.Pattern(USERNAME, mode="full")],
                   "raw": Annotated[bytes, lc.ExactLength(8)]},
    }[workload]
    schema = type("PeerModel", (lc.ValidationModel,), {"__annotations__": annotations}).compile()
    verify = report_verifier(len(source), Counter((f, c) for _, f, c in failures),
                             failures, CAP, list(annotations), True)
    if workload == "python":
        return lambda: legacy(schema).validate_rows(source, max_errors=CAP, summarize=True), verify
    return lambda: legacy(schema).validate_many(source, max_errors=CAP, summarize=True, workers=workers), verify


def arrow_compute(source, failures):
    import pyarrow.compute as pc

    text, raw = source.columns

    def run():
        short = pc.less(pc.utf8_length(text), 2)
        masks = {
            (0, "min_length"): short,
            (0, "substring_missing"): pc.and_not(pc.invert(pc.match_substring(text, "!")), short),
            (1, "min_length"): pc.less(pc.binary_length(raw), 1),
        }
        counts, samples = {}, []
        for (field, code), mask in masks.items():
            count = pc.sum(mask).as_py()
            if count:
                counts[field, code] = count
                samples.extend((row.as_py(), field, code) for row in pc.indices_nonzero(mask).slice(0, CAP))
        return counts, sorted(samples)[:CAP]

    groups = Counter((field, code) for _, field, code in failures)

    def verify(result):
        require(result == (groups, failures[:CAP]), "PyArrow detail or summary mismatch")
        return {"error_count": sum(groups.values()), "samples": len(result[1])}

    return run, verify


def count_verifier(failures, names):
    totals = Counter(field for _, field, _ in failures)
    expected = {name: totals[index] for index, name in enumerate(names)}

    def verify(result):
        require(result == expected, f"peer column counts differ: {result!r} != {expected!r}")
        return {"error_count": sum(result.values()), "column_counts": result}

    return verify


def acero_adapter(source, failures, workers):
    import pyarrow as pa
    from pyarrow import acero, compute as pc

    pa.set_cpu_count(workers)
    pa.set_io_thread_count(1)
    text, raw = pc.field("text"), pc.field("raw")
    bad_text = (pc.utf8_length(text) < 2) | ~pc.match_substring(text, "!")
    bad_raw = pc.binary_length(raw) < 1
    names = source.schema.names
    project = acero.ProjectNodeOptions([bad_text.cast(pa.int64()), bad_raw.cast(pa.int64())], names)
    agg = acero.AggregateNodeOptions([(name, "sum", None, name) for name in names])
    size = 62_500

    def run():
        chunks = [source.slice(start, size) for start in range(0, len(source), size)]
        table = pa.Table.from_batches(chunks, schema=source.schema)
        plan = acero.Declaration.from_sequence([
            acero.Declaration("table_source", acero.TableSourceNodeOptions(table)),
            acero.Declaration("project", project),
            acero.Declaration("aggregate", agg),
        ])
        reduced = plan.to_table(use_threads=workers > 1)
        return {name: reduced[name][0].as_py() for name in names}

    return run, count_verifier(failures, names)


def polars_predicates(workload, pl):
    if workload == "mixed":
        text, raw = pl.col("text"), pl.col("raw")
        return {"text": (text.str.len_chars() >= 2) & text.str.contains("!", literal=True),
                "raw": raw.bin.size() >= 1}
    return {"username": pl.col("username").str.contains(FULL_REGEX),
            "state": pl.col("state").is_in(STATES)}


def polars_adapter(workload, source, failures, workers, engine):
    import polars as pl

    require(pl.thread_pool_size() == workers, "Polars thread pool does not match worker setting")
    predicates = polars_predicates(workload, pl)
    if engine == "polars":
        expressions = [(~expr).sum().alias(name) for name, expr in predicates.items()]

        def run():
            return pl.from_arrow(source, rechunk=False).select(expressions).row(0, named=True)

        return run, count_verifier(failures, list(predicates))

    import pandera.polars as pn
    from pandera.errors import SchemaErrors

    def check_expression(expression):
        def check(data):
            return data.lazyframe.select(expression)

        return pn.Check(check)

    names = source.schema.names
    dtypes = (pl.String, pl.Binary) if workload == "mixed" else (pl.String, pl.String)
    schema = pn.DataFrameSchema({
        name: pn.Column(dtype, check_expression(predicates[name]), nullable=False)
        for name, dtype in zip(names, dtypes)
    }, strict=True, ordered=True)

    def run():
        frame = pl.from_arrow(source, rechunk=False)
        try:
            return True, schema.validate(frame, lazy=True)
        except SchemaErrors as error:
            return False, error.failure_cases

    def verify(result):
        valid, frame = result
        if valid:
            require(not failures and frame.shape == (len(source), len(names)), "Pandera validity mismatch")
            return {"error_count": 0, "samples": 0}
        observed = sorted((row, names.index(name)) for row, name in frame.select("index", "column").iter_rows())
        require(observed == [(row, field) for row, field, _ in failures], "Pandera failure cells differ")
        return {"error_count": len(observed), "samples": len(observed)}

    return run, verify


def proofframe_adapter(source, failures, workers):
    import pyarrow as pa
    import proofframe as pf

    schema = {
        "version": "proofframe.contract.v2",
        "columns": {
            "username": {"type": "utf8", "required": True, "not_null": True, "pattern": FULL_REGEX},
            "state": {"type": "utf8", "required": True, "not_null": True, "allowed": list(STATES)},
        },
    }

    def run():
        return pf.check_partitions(
            [pa.Table.from_batches([source.slice(start, 250_000)]) for start in range(0, len(source), 250_000)],
            schema, threads=workers, max_samples=CAP,
        )

    rules = {"pattern_mismatch": "pattern", "not_in_set": "allowed"}
    expected = [(row, source.schema.names[field], rules[code]) for row, field, code in failures[:CAP]]

    def verify(result):
        require(result["rows"] == len(source) and result["valid"] == (not failures)
                and result["violation_count"] == len(failures) and result["truncated"] == (len(failures) > CAP),
                "ProofFrame report counts or flags differ")
        observed = [(item["row"], item["column"], item["rule"]) for item in result["findings"]]
        require(len(observed) == len(expected), "ProofFrame sample size differs")
        prefix_matches = observed == expected
        if not prefix_matches:
            valid_samples = {(row, source.schema.names[field], rules[code]) for row, field, code in failures}
            require(len(set(observed)) == len(observed) and set(observed) <= valid_samples,
                    "ProofFrame reported a non-failing or duplicate cell")
        return {"error_count": len(failures), "samples": len(observed), "same_ordered_prefix": prefix_matches,
                "first_five_findings": observed[:5]}

    return run, verify


def python_fixture(variant, rows=PYTHON_ROWS, *, distinct=False):
    names = [f"user_{index:04d}" for index in range(1024)]
    source = [{"username": f"u{index:08d}" if distinct else names[index % len(names)],
               "raw": b"\x00\xff" * 4} for index in range(rows)]
    if variant == "sparse":
        for index in range(99, rows, 300):
            source[index]["username"] = "Invalid!"
        for index in range(199, rows, 300):
            source[index]["username"] = "a" * 33
        for index in range(299, rows, 300):
            source[index]["raw"] = b"short"
    elif variant == "dense":
        for row in source:
            row["username"] = "Invalid!"
    elif variant == "late":
        source[-1]["username"] = "Invalid!"
    failures = []
    for index, row in enumerate(source):
        username, raw = row["username"], row["raw"]
        if not 3 <= len(username) <= 32:
            failures.append((index, 0, "min_length" if len(username) < 3 else "max_length"))
        elif not re.fullmatch(USERNAME, username):
            failures.append((index, 0, "pattern_mismatch"))
        if len(raw) != 8:
            failures.append((index, 1, "min_length" if len(raw) < 8 else "max_length"))
    return source, failures


def pydantic_adapter(source, failures):
    from pydantic import Field, StringConstraints

    return pydantic_records_adapter(source, failures, {
        "username": Annotated[str, StringConstraints(min_length=3, max_length=32, pattern=FULL_REGEX)],
        "raw": Annotated[bytes, Field(min_length=8, max_length=8)],
    })


def pydantic_records_adapter(source, failures, annotations):
    from pydantic import TypeAdapter, ValidationError
    from typing_extensions import TypedDict

    row_type = TypedDict("Row", annotations)
    adapter = TypeAdapter(list[row_type])
    indices = {name: index for index, name in enumerate(annotations)}
    codes = {"string_pattern_mismatch": "pattern_mismatch", "string_too_long": "max_length",
             "string_too_short": "min_length", "bytes_too_short": "min_length",
             "bytes_too_long": "max_length", "literal_error": "not_in_set",
             "greater_than_equal": "lower_bound", "less_than_equal": "upper_bound"}

    def run():
        try:
            return adapter.validate_python(source, strict=True)
        except ValidationError as error:
            return error

    def verify(result):
        if isinstance(result, ValidationError):
            observed = [(item["loc"][0], indices[item["loc"][1]], codes[item["type"]])
                        for item in result.errors(include_input=False, include_url=False)]
            require(result.error_count() == len(failures) and observed == failures, "Pydantic errors differ")
            return {"error_count": result.error_count(), "samples": len(observed)}
        require(not failures and result == source, "Pydantic records differ")
        return {"error_count": 0, "output_rows": len(result)}

    return run, verify


def msgspec_adapter(source, failures, engine):
    import msgspec

    row_type = msgspec.defstruct("Row", [
        ("username", Annotated[str, msgspec.Meta(min_length=3, max_length=32, pattern=rf"\A{USERNAME}\Z")]),
        ("raw", Annotated[bytes, msgspec.Meta(min_length=8, max_length=8)]),
    ])

    names = ("username", "raw")
    target = list[row_type]
    if engine == "msgspec-batch":
        def run():
            try:
                return msgspec.convert(source, type=target, strict=True)
            except msgspec.ValidationError as error:
                return error

        def verify(result):
            if isinstance(result, msgspec.ValidationError):
                row, field, _ = failures[0]
                require(f"\x24[{row}].{names[field]}" in str(result), "msgspec's first failure differs")
                return {"first_error_row": row, "first_error_field": names[field]}
            require(not failures and len(result) == len(source)
                    and all((value.username, value.raw) == (row["username"], row["raw"])
                            for value, row in zip(result, source)), "msgspec records differ")
            return {"error_count": 0, "output_rows": len(result)}

        return run, verify

    def run():
        errors = []
        for index, row in enumerate(source):
            try:
                msgspec.convert(row, type=row_type, strict=True)
            except msgspec.ValidationError as error:
                errors.append((index, str(error)))
        return errors

    def verify(result):
        require(len(result) == len(failures)
                and all(row == expected and f"\x24.{names[field]}" in message
                        for (row, message), (expected, field, _) in zip(result, failures)),
                "msgspec row errors differ")
        return {"error_count": len(result), "samples": len(result)}

    return run, verify


FORMAT_CASES = {
    "email": [
        ("user@example.com", True), ("a.b+tag@EXAMPLE.com", True),
        ("élise@example.com", False), ("Name <user@example.com>", False),
        ("a@localhost", False), ("a..b@example.com", False), ("a@example.com.", False),
        ('"a"@example.com', False),
    ],
    "url": [
        ("HTTP://example.com", True), ("https://127.0.0.1:65535/a%20b", True),
        ("http://localhost", True), ("https://[::1]", False), ("https://u:p@example.com", False),
        ("https://éxample.com", False), ("https://example.com/%zz", False), ("//example.com", False),
    ],
    "uuid": [
        ("00000000-0000-0000-0000-000000000000", True),
        ("FFFFFFFF-FFFF-FFFF-FFFF-FFFFFFFFFFFF", True),
        ("123e4567-e89b-12d3-a456-426614174000", True),
        ("123e4567e89b12d3a456426614174000", False),
        ("{123e4567-e89b-12d3-a456-426614174000}", False),
        ("urn:uuid:123e4567-e89b-12d3-a456-426614174000", False), ("bad", False),
    ],
}


def format_matrix():
    import licanius as lc
    from pydantic import EmailStr, HttpUrl, TypeAdapter, ValidationError

    declarations = {"email": (lc.Email(), EmailStr), "url": (lc.Url(), HttpUrl), "uuid": (lc.Uuid(), UUID)}
    result = {}
    for name, inputs in FORMAT_CASES.items():
        rule, annotation = declarations[name]
        schema = type("Format", (lc.ValidationModel,), {
            "__annotations__": {"text": Annotated[str, rule]},
        }).compile()
        adapter = TypeAdapter(annotation)
        cases = []
        for value, expected in inputs:
            valid = legacy(schema).validate_rows([{"text": value}]).valid
            require(valid == expected, f"Licanius format disagrees with documented syntax for {value}")
            try:
                parsed = adapter.validate_python(value)
            except ValidationError:
                parsed = None
            cases.append({"value": value, "licanius_valid": valid, "pydantic_valid": parsed is not None,
                          "pydantic_output": None if parsed is None else str(parsed)})
        result[name] = cases
    return result


def benchmark(workload, variant, engine, workers, warmups, samples):
    source, failures = python_fixture(variant) if workload == "python" else arrow_fixture(workload, variant)
    if engine == "licanius":
        run, verify = licanius_adapter(workload, source, failures, workers)
    elif engine == "arrow-compute":
        run, verify = arrow_compute(source, failures)
    elif engine == "acero":
        run, verify = acero_adapter(source, failures, workers)
    elif engine in ("polars", "pandera"):
        run, verify = polars_adapter(workload, source, failures, workers, engine)
    elif engine == "proofframe":
        run, verify = proofframe_adapter(source, failures, workers)
    elif engine == "pydantic":
        run, verify = pydantic_adapter(source, failures)
    else:
        run, verify = msgspec_adapter(source, failures, engine)

    wall, cpu, observations = [], [], []
    for repeat in range(warmups + samples):
        gc.collect()
        cpu_start = time.process_time_ns()
        start = time.perf_counter_ns()
        result = run()
        elapsed = time.perf_counter_ns() - start
        cpu_elapsed = time.process_time_ns() - cpu_start
        observation = verify(result)
        del result
        if repeat >= warmups:
            wall.append(elapsed)
            cpu.append(cpu_elapsed)
            observations.append(observation)
    require(all(item == observations[0] for item in observations), "observed result changed across calls")
    return {"rows": len(source), "oracle_error_count": len(failures),
            "arrow_buffer_bytes": None if workload == "python" else source.get_total_buffer_size(),
            "wall_ns": wall, "cpu_ns": cpu, "verified": observations[0]}


def verified_release(package_path, wheel_path, manifest_path):
    manifest = json.loads(manifest_path.read_text())
    wheel = check_artifact(package_path, wheel_path)
    require(manifest["files"].get(wheel["filename"]) == wheel["sha256"],
            f"wheel SHA-256 does not match {manifest_path}")
    return {"release_commit": manifest["commit"], "version": manifest["version"], "wheel": wheel}


def measure_case(result, args, workload, variant, engine, threads, name, package_path, round_index):
    key = f"{workload}:{variant}:{name}:{threads}"
    env = dict(os.environ, POLARS_MAX_THREADS=str(threads), PYTHONHASHSEED="0",
               OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1")
    command = [sys.executable, str(Path(__file__).resolve()), "--worker", workload, variant,
               engine, str(threads), "--warmups", str(args.warmups), "--samples", str(args.samples)]
    if engine == "licanius":
        command.extend(("--package-path", str(package_path)))
    measurement = json.loads(subprocess.check_output(command, env=env, timeout=180))
    entry = result["timings"].setdefault(key, {"workload": workload, "variant": variant,
                                              "engine": name, "workers": threads, "runs": []})
    entry["runs"].append(measurement)
    entry["median_ms"] = median(median(run["wall_ns"]) for run in entry["runs"]) / 1_000_000
    print(f"{round_index + 1}/{args.processes} {key} {entry['median_ms']:.3f} ms", flush=True)


def run_matrix(args):
    package_path = (args.site or Path(site.getsitepackages()[0])).resolve()
    release = verified_release(package_path, args.wheel, args.manifest)
    baseline_path = None
    baseline = None
    if args.baseline:
        baseline_wheel, baseline_path = args.baseline
        baseline = verified_release(baseline_path, baseline_wheel, BASELINE_MANIFEST)
    with use_verified_installation(package_path):
        formats = format_matrix()
        packages = dict(sorted((pkg.metadata["Name"], pkg.version) for pkg in distributions()))
        packages["licanius"] = version("licanius")
    require(packages["licanius"] == release["version"], "measured package version differs from the release")
    result = {**release, "cpu": cpu_model(),
              "platform": platform.platform(), "python": platform.python_version(),
              "packages": packages,
              "seed": SEED, "cap": CAP, "processes": args.processes, "warmups": args.warmups,
              "samples_per_process": args.samples, "timings": {}, "formats": formats}
    if baseline:
        result["paired_baseline"] = baseline
    cases = [(workload, variant, engine, threads)
             for workload in args.workloads
             for variant in ("valid", "sparse")
             for engine, worker_counts in CASES[workload].items()
             for threads in worker_counts]
    order = random.Random(SEED)
    for round_index in range(args.processes):
        order.shuffle(cases)
        for workload, variant, engine, threads in cases:
            measurements = [(engine, package_path)]
            if engine == "licanius" and baseline_path is not None:
                measurements.append(("licanius-baseline", baseline_path))
                if round_index % 2:
                    measurements.reverse()
            for name, measured_path in measurements:
                measure_case(result, args, workload, variant, engine, threads, name, measured_path, round_index)
    for entry in result["timings"].values():
        require(all(run["verified"] == entry["runs"][0]["verified"] for run in entry["runs"]),
                "verified result changed across processes")
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheel", type=Path)
    parser.add_argument("--site", type=Path, help="Wheel installation directory, defaulting to the active environment")
    parser.add_argument("--manifest", type=Path, default=BASELINE_MANIFEST, help="Expected release wheel hashes")
    parser.add_argument("--baseline", type=Path, nargs=2, metavar=("WHEEL", "SITE"),
                        help="Alternate the published 0.5.0 wheel with each Licanius timing")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--workloads", nargs="+", choices=CASES, default=list(CASES))
    parser.add_argument("--processes", type=int, default=3)
    parser.add_argument("--warmups", type=int, default=2)
    parser.add_argument("--samples", type=int, default=5)
    parser.add_argument("--worker", nargs=4, metavar=("WORKLOAD", "VARIANT", "ENGINE", "WORKERS"))
    parser.add_argument("--package-path", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.processes < 1 or args.warmups < 0 or args.samples < 1:
        parser.error("invalid repetition counts")
    if args.worker:
        workload, variant, engine, workers = args.worker
        inputs = (workload, variant, engine, int(workers), args.warmups, args.samples)
        if args.package_path is None:
            result = benchmark(*inputs)
        else:
            with use_verified_installation(args.package_path, "records" if workload == "python" else "arrow"):
                result = benchmark(*inputs)
        print(json.dumps(result))
    elif args.wheel is None or args.output is None:
        parser.error("--wheel and --output are required")
    else:
        run_matrix(args)


if __name__ == "__main__":
    main()
