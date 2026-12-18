#!/usr/bin/env python3
"""Benchmark Phase 0.6 validation from one UTF-8 JSON byte payload."""

try:
    from benchmarks._legacy_routes import legacy
except ImportError:  # Run as a script from the benchmarks directory.
    from _legacy_routes import legacy
import argparse
from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import partial
from importlib.metadata import version
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import platform
import random
import re
import statistics
import subprocess
import sys
import tempfile
import time
from typing import Annotated, Any

if __package__:
    from . import run_phase_06 as common
    from .run_phase_06_controls import Case
else:
    import run_phase_06 as common
    from run_phase_06_controls import Case

CAP = 100
MAX_ID = 2**64 - 1
FIELDS = (*common.ORDER_FIELDS, "note")
BASE = ("native", "stdlib-rows", "orjson-rows")
BASELINE_ENGINE = "baseline-native"
TYPED = ("pydantic", "msgspec")
COLUMNAR = ("polars", "pyarrow", "pandera", "proofframe")
@dataclass(frozen=True)
class LayoutCase(Case):
    layout: str = "forward"
    wide: bool = False

    def payload(self, path):
        super().payload(path)
        # The order fixture uses compact rows and has no commas in string values.
        rows = path.read_bytes()[2:-2].split(b"},{")
        rng = random.Random(6001)
        for index, row in enumerate(rows):
            fields = row.split(b",")
            if self.layout == "reversed" or (self.layout == "alternating" and index % 2 == 0):
                fields.reverse()
            elif (
                self.layout == "random"
                or (self.layout == "switch" and index >= self.rows // 2)
                or (self.layout == "ordered-prefix" and index >= 100)
                or (self.layout == "mixed" and self.rows // 3 <= index < 2 * self.rows // 3)
            ):
                rng.shuffle(fields)
            elif self.layout == "escaped":
                fields[0] = fields[0].replace(b'"order_id"', br'"\u006frder_id"')
            elif self.layout in ("unique", "unique-unicode"):
                prefix = "café 📦" if self.layout == "unique-unicode" else "note"
                fields[-1] = f'"note":"{prefix} {index}"'.encode("utf-8")
            if self.wide:
                fields.extend(f'"flag_{number}":true'.encode("ascii") for number in range(24))
            rows[index] = b",".join(fields)
        data = b"[{" + b"},{".join(rows) + b"}]"
        path.write_bytes(data)
        return len(data), sha256(data).hexdigest()


CASES = {
    case.name: case for case in (
        Case("strict-plain", 100_000),
        Case("strict-text", 100_000, text_heavy=True),
        Case("strict-sparse", 100_000, bad_every=500, text_heavy=True),
        Case("strict-late", 100_000, bad_every=100_000, text_heavy=True),
        Case("strict-scale", 500_000, text_heavy=True),
        Case("coercible-sparse-text", 100_000, text_heavy=True, mode="coerce", quantity_text_every=10),
        Case("coercible-all-text", 100_000, text_heavy=True, mode="coerce", quantity_text_every=1),
        Case("output-typed", 100_000, text_heavy=True, mode="output"),
        Case("output-sparse-text", 100_000, text_heavy=True, mode="output", quantity_text_every=10),
        Case("output-all-text", 100_000, text_heavy=True, mode="output", quantity_text_every=1),
        Case("output-late", 100_000, bad_every=100_000, text_heavy=True, mode="output", quantity_text_every=10),
        Case("output-scale", 500_000, text_heavy=True, mode="output", quantity_text_every=10),
    )
}
PATCH_CASES = {
    case.name: case for case in (
        Case("patch-primary", 1_000_000, bad_every=1000),
        Case("patch-empty", 0),
        Case("patch-one", 1),
        LayoutCase("patch-reversed", 100_000, text_heavy=True, layout="reversed"),
        LayoutCase("patch-alternating", 100_000, text_heavy=True, layout="alternating"),
        LayoutCase("patch-random", 100_000, text_heavy=True, layout="random"),
        LayoutCase("patch-ordered-prefix", 100_000, text_heavy=True, layout="ordered-prefix"),
        LayoutCase("patch-switch", 100_000, text_heavy=True, layout="switch"),
        LayoutCase("patch-mixed", 100_000, text_heavy=True, layout="mixed"),
        LayoutCase("patch-escaped", 100_000, text_heavy=True, layout="escaped"),
        LayoutCase("patch-wide", 100_000, text_heavy=True, layout="random", wide=True),
        LayoutCase("patch-output-unique", 100_000, text_heavy=True, layout="unique",
                   mode="output", quantity_text_every=10),
        LayoutCase("patch-output-unique-unicode", 100_000, text_heavy=True, layout="unique-unicode",
                   mode="output", quantity_text_every=10),
        LayoutCase("patch-report-unique", 100_000, text_heavy=True, layout="unique",
                   mode="coerce", quantity_text_every=10),
        LayoutCase("patch-report-unique-unicode", 100_000, text_heavy=True, layout="unique-unicode",
                   mode="coerce", quantity_text_every=10),
    )
}
ALL_CASES = {**CASES, **PATCH_CASES}
VERSIONS = (
    "pydantic", "pydantic-core", "msgspec", "orjson", "polars", "pyarrow",
    "pandera", "proofframe", "psutil", "typing-extensions", "numpy",
)


@dataclass
class Route:
    call: Callable[[], Any]
    verify: Callable[[Any, bool], dict]
    contract: str
    output: Callable[[Any], list | None] = lambda result: None


def names(case):
    return FIELDS if case.text_heavy else common.ORDER_FIELDS


def expected_findings(case):
    if not case.bad_every:
        return []
    return list(range(case.bad_every - 1, case.rows, case.bad_every))


def report_route(engine, case, payload):
    if getattr(case, "wide", False):
        import licanius as lc

        fields = {
            "order_id": lc.UInt64, "quantity": Annotated[lc.UInt16, lc.Ge(1)],
            "expedited": lc.Bool, "note": str,
            **{f"flag_{number}": lc.Bool for number in range(24)},
        }
        model = type("WideOrder", (lc.ValidationModel,), {"__annotations__": fields})
        schema = model.compile()
    else:
        schema = common.compile_schema(case.text_heavy)
    coerce = case.mode != "strict"
    output = case.mode == "output"
    if engine == "native":
        call = legacy(schema).coerce_json if output else partial(legacy(schema).validate_json, coerce=coerce)
        run = partial(call, payload, max_errors=CAP)
    else:
        if engine == "orjson-rows":
            import orjson
            decode = orjson.loads
        else:
            decode = json.loads
        call = legacy(schema).coerce_rows if output else partial(legacy(schema).validate_rows, coerce=coerce)

        def run():
            return call(decode(payload), max_errors=CAP)

    expected = common.expected_result(case)

    def verify(result, full):
        report, rows = result if output else (result, None)
        common.check_report(case, report, expected, check_prefix=True)
        if report.valid != (expected[0] == 0):
            raise AssertionError("validation flag differs from oracle")
        if output:
            if full:
                verify_dict_output(rows, case, expected[0])
            else:
                verify_output_shape(rows, case, expected[0])
        return {"findings": report.error_count, "samples": len(report.errors),
                "managed_bytes": report.managed_bytes}

    return Route(run, verify, "bounded report with canonical dicts" if output else "bounded report",
                 (lambda result: result[1]) if output else (lambda result: None))


def verify_output_shape(rows, case, errors):
    if errors:
        if rows is not None:
            raise AssertionError("invalid input returned rows")
    elif type(rows) is not list or len(rows) != case.rows:
        raise AssertionError("output shape differs from oracle")


def verify_dict_output(rows, case, errors):
    verify_output_shape(rows, case, errors)
    if not errors:
        if any(type(row) is not dict or tuple(row) != names(case) for row in rows):
            raise AssertionError("normalized keys, ordering or row type differ")
        layout = getattr(case, "layout", None)
        if layout in ("unique", "unique-unicode"):
            prefix = "café 📦" if layout == "unique-unicode" else "note"
            for index, row in enumerate(rows):
                if row["note"] != f"{prefix} {index}":
                    raise AssertionError("normalized unique note differs")
            common.verify_output(rows, replace(case, text_heavy=False), errors)
        else:
            common.verify_output(rows, case, errors)
        if case.text_heavy and any(type(row["note"]) is not str for row in rows):
            raise AssertionError("normalized text type differs")


def pydantic_decoder(case):
    import pydantic as pd
    from typing_extensions import TypedDict

    annotations = {
        "order_id": Annotated[int, pd.Field(ge=0, le=MAX_ID)],
        "quantity": Annotated[int, pd.Field(ge=1, le=65535, strict=case.mode == "strict")],
        "expedited": bool,
    }
    if case.text_heavy:
        annotations["note"] = str
    order = TypedDict("Order", annotations)
    order.__pydantic_config__ = pd.ConfigDict(extra="forbid", strict=True)
    return pd.TypeAdapter(list[order]).validate_json, pd.ValidationError


def msgspec_decoder(case):
    import msgspec as ms

    fields = [
        ("order_id", Annotated[int, ms.Meta(ge=0)]),
        ("quantity", Annotated[int, ms.Meta(ge=1, le=65535)]),
        ("expedited", bool),
    ]
    if case.text_heavy:
        fields.append(("note", str))
    order = ms.defstruct("Order", fields, forbid_unknown_fields=True)
    return ms.json.Decoder(type=list[order], strict=case.mode == "strict").decode, ms.ValidationError


def typed_route(engine, case, payload):
    msgspec = engine.startswith("msgspec")
    dict_output = engine == "msgspec-dicts"
    decoder, error_type = msgspec_decoder(case) if msgspec else pydantic_decoder(case)
    expected = expected_findings(case)
    if msgspec:
        from msgspec import to_builtins

    def run():
        try:
            result = decoder(payload)
        except error_type as error:
            return error
        if dict_output:
            if any(row.order_id > MAX_ID for row in result):
                raise ValueError("order_id exceeds UInt64")
            return to_builtins(result)
        return result

    def verify(result, full):
        if expected:
            if not isinstance(result, error_type):
                raise AssertionError("typed decoder accepted an invalid fixture")
            if msgspec:
                suffix = f"`$[{expected[0]}].quantity`"
                if not str(result).endswith(suffix):
                    raise AssertionError(f"unexpected fail-fast location: {result}")
                return {"first_failure_row": expected[0]}
            if result.error_count() != len(expected):
                raise AssertionError("Pydantic error count differs")
            if full and [error["loc"] for error in result.errors(include_input=False)] != [
                (row, "quantity") for row in expected
            ]:
                raise AssertionError("Pydantic locations differ")
            return {"findings": len(expected)}

        verify_output_shape(result, case, 0)
        if full:
            if msgspec and not dict_output:
                verify_dict_output(to_builtins(result), case, 0)
            else:
                verify_dict_output(result, case, 0)
        return {"output_rows": len(result)}

    if msgspec:
        kind = "canonical dicts, fail-fast" if dict_output else "typed structs, fail-fast"
    else:
        kind = "typed dicts or all errors"
    return Route(run, verify, kind,
                 lambda result: result if type(result) is list and (not msgspec or dict_output) else None)


def arrow_loader(case):
    import orjson
    import pyarrow as pa

    pa.set_cpu_count(1)
    dtypes = (pa.uint64(), pa.uint16(), pa.bool_(), pa.string())
    schema = pa.schema([pa.field(name, dtype, nullable=False) for name, dtype in zip(names(case), dtypes)])

    def load(payload):
        return pa.Table.from_pylist(orjson.loads(payload), schema=schema)

    return load


def polars_loader(case):
    import polars as pl

    if pl.thread_pool_size() != 1:
        raise RuntimeError("Polars benchmark expects exactly one worker")
    schema = dict(zip(names(case), (pl.UInt64, pl.UInt16, pl.Boolean, pl.String)))

    def load(payload):
        return pl.read_json(BytesIO(payload), schema=schema)

    return load


def columnar_route(engine, case, payload):
    expected = expected_findings(case)
    if engine in ("polars", "pandera"):
        import polars as pl
        load = polars_loader(case)
        if engine == "polars":
            def run():
                frame = load(payload)
                invalid = pl.any_horizontal(pl.col(*names(case)).is_null()) | (pl.col("quantity") < 1)
                failures = frame.with_row_index().filter(invalid)
                return frame.height, failures.height, failures["index"].head(CAP).to_list()
        else:
            import pandera.polars as pn
            from pandera.errors import SchemaErrors

            dtypes = (pl.UInt64, pl.UInt16, pl.Boolean, pl.String)
            schema = pn.DataFrameSchema({
                name: pn.Column(dtype, pn.Check.ge(1) if name == "quantity" else None)
                for name, dtype in zip(names(case), dtypes)
            }, strict=True, ordered=True)

            def run():
                frame = load(payload)
                try:
                    result = schema.validate(frame, lazy=True)
                except SchemaErrors as error:
                    issues = error.failure_cases
                    return frame.height, issues.height, issues["index"].to_list()
                return result.height, 0, []
    else:
        load = arrow_loader(case)
        if engine == "pyarrow":
            import pyarrow.compute as pc

            def run():
                table = load(payload)
                if table.num_rows == 0:
                    return 0, 0, []
                failed = pc.fill_null(pc.less(table["quantity"], 1), False)
                for name in names(case):
                    if table[name].null_count:
                        failed = pc.or_(failed, pc.is_null(table[name]))
                indices = pc.indices_nonzero(failed)
                return table.num_rows, len(indices), indices.slice(0, CAP).to_pylist()
        else:
            import proofframe as pf

            dtypes = ("uint64", "uint16", "boolean", "utf8")
            contract = {"version": "proofframe.contract.v2", "columns": {
                name: {"type": dtype, "required": True, "not_null": True}
                for name, dtype in zip(names(case), dtypes)
            }}
            contract["columns"]["quantity"]["min"] = 1

            def run():
                result = pf.check_partitions([load(payload)], contract, threads=1, max_samples=CAP)
                return result["rows"], result["violation_count"], [issue["row"] for issue in result["findings"]]

    def verify(result, full):
        rows, count, prefix = result
        wanted = expected if engine == "pandera" else expected[:CAP]
        if rows != case.rows or count != len(expected) or prefix != wanted:
            raise AssertionError(f"{engine} rows or findings differ from the oracle")
        return {"findings": count, "samples": len(prefix)}

    kind = "columnar load and all findings" if engine == "pandera" else "columnar load and capped findings"
    return Route(run, verify, kind)


def build_route(engine, case, payload):
    if engine in BASE:
        return report_route(engine, case, payload)
    if engine in COLUMNAR:
        return columnar_route(engine, case, payload)
    return typed_route(engine, case, payload)


def engines_for(case):
    if getattr(case, "wide", False):
        return BASE
    if case.mode == "strict":
        return BASE + TYPED + COLUMNAR
    if case.mode == "coerce":
        return BASE + TYPED
    return BASE + ("pydantic", "msgspec-dicts")


def compatibility_probes():
    source = b'[{"order_id":9007199254740993,"quantity":3,"expedited":false,"note":"ok"}]'
    return {
        "exact_integer_above_2_to_53": (source, True, True),
        "uint64_max": (source.replace(b"9007199254740993", b"18446744073709551615"), True, True),
        "uint64_overflow": (source.replace(b"9007199254740993", b"18446744073709551616"), False, False),
        "fractional_token_for_integer": (source.replace(b'"quantity":3', b'"quantity":3.0'), False, True),
        "quantity_as_text": (source.replace(b'"quantity":3', b'"quantity":"3"'), False, True),
        "numeric_text_with_leading_zero": (source.replace(b'"quantity":3', b'"quantity":"003"'), False, True),
        "boolean_as_integer": (source.replace(b"false", b"1"), False, True),
        "boolean_as_yes": (source.replace(b"false", b'"yes"'), False, False),
        "extra_field": (source.replace(b'}]', b',"extra":0}]'), False, False),
        "missing_text": (source.replace(b',"note":"ok"', b""), False, False),
        "duplicate_key": (source.replace(b'"quantity":3', b'"quantity":2,"quantity":3'), False, False),
    }


def probe_routes(selected_engines):
    from licanius import LicaniusError

    results = {}
    presets = (("strict", CASES["strict-text"]), ("coerce", CASES["coercible-sparse-text"]),
               ("output", CASES["output-typed"]))
    for mode, preset in presets:
        case = replace(preset, rows=1, quantity_text_every=0)
        probes = {}
        for name, (payload, strict, coerce) in compatibility_probes().items():
            expected = strict if mode == "strict" else coerce
            observed = {}
            for engine in engines_for(case):
                if selected_engines and engine not in selected_engines:
                    continue
                route = build_route(engine, case, payload)
                try:
                    result = route.call()
                except (LicaniusError, ValueError, TypeError, OverflowError) as error:
                    observed[engine] = {"accepted": False, "error": type(error).__name__}
                    continue
                except Exception as error:
                    if engine not in COLUMNAR or type(error).__module__.split(".")[0] not in {
                        "polars", "pyarrow", "proofframe", "pandera",
                    }:
                        raise
                    observed[engine] = {"accepted": False, "error": type(error).__name__}
                    continue
                if engine in BASE:
                    accepted = result[0].valid if mode == "output" else result.valid
                elif engine in COLUMNAR:
                    accepted = result[:2] == (1, 0)
                else:
                    accepted = not isinstance(result, Exception)
                probe = {"accepted": accepted}
                if accepted and mode == "output":
                    row, = route.output(result)
                    probe["order_id"] = row["order_id"]
                observed[engine] = probe
            if "native" in observed and observed["native"]["accepted"] != expected:
                raise AssertionError(f"native {mode} differs from contract on {name}")
            probes[name] = {"phase_contract_accepts": expected, "routes": observed}
        results[mode] = probes
    return results


def process_high_water_bytes():
    if sys.platform not in ("darwin", "linux"):
        return None
    import resource
    factor = 1024 if sys.platform == "linux" else 1
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * factor


def worker(args):
    case = ALL_CASES[args.case[0]]
    payload = args.input.read_bytes()
    route = build_route(args.engine[0], case, payload)
    paths = []
    if args.engine[0] in BASE:
        import licanius
        paths = [licanius.__file__, licanius._native.__file__]
    if args.rss:
        # Load the high-water counter before the parent samples baseline RSS.
        process_high_water_bytes()
    print(json.dumps({"ready": True, "paths": paths}), flush=True)
    if sys.stdin.readline().strip() != "start":
        raise RuntimeError("missing benchmark start signal")
    if args.rss:
        result = route.call()
        high_water = process_high_water_bytes()
        print("sample_complete", flush=True)
        if sys.stdin.readline().strip() != "verify":
            raise RuntimeError("missing RSS verification signal")
        verified = route.verify(result, True)
        output = route.output(result)
        record = {"process_high_water_bytes": high_water,
                  "retained_dict_graph_bytes": common.python_object_graph_bytes(output)
                  if output is not None else None}
    else:
        route.verify(route.call(), True)
        for _ in range(args.warmups):
            route.verify(route.call(), False)
        durations = []
        for _ in range(args.calls):
            started = time.perf_counter_ns()
            result = route.call()
            durations.append(time.perf_counter_ns() - started)
            verified = route.verify(result, False)
            del result
        record = {"timings_ns": durations, "median_ns": statistics.median(durations)}
    print(json.dumps({"contract": route.contract, "verification": verified, **record}), flush=True)


def run_process(args, artifact, case, engine, path, psutil, rss=False):
    command = [
        sys.executable, str(Path(__file__).resolve()), "--input", str(path),
        "--case", case.name, "--engine", engine, "--warmups", str(args.warmups),
        "--calls", str(args.calls),
    ]
    if rss:
        command.append("--rss")
    env = os.environ.copy()
    env["POLARS_MAX_THREADS"] = "1"
    env["PYTHONPATH"] = os.pathsep.join(filter(None, (str(artifact.site), env.get("PYTHONPATH"))))
    with subprocess.Popen(command, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True) as process:
        try:
            line = process.stdout.readline()
            if not line:
                raise RuntimeError(process.stderr.read())
            ready = json.loads(line)
            if ready.get("ready") is not True:
                raise RuntimeError("worker did not report readiness")
            if any(Path(path).resolve() not in artifact.verified_files for path in ready["paths"]):
                raise RuntimeError("worker imported outside the verified wheel")
            memory = common.sample_call_rss(process, psutil, 0.5) if rss else {}
            # Keep the result out of the buffer used to read the readiness line.
            stdout, stderr = process.communicate(None if rss else "start\n")
            if process.returncode:
                raise RuntimeError(f"{case.name} {engine}: {stderr}")
            return {**json.loads(stdout), **memory}
        finally:
            if process.poll() is None:
                process.kill()


def native_fingerprint(artifact):
    paths = [path for path in artifact.verified_files if path.name.startswith("_native.")]
    if len(paths) != 1:
        raise SystemExit(f"expected one verified native extension in {artifact.site}")
    return sha256(paths[0].read_bytes()).hexdigest()


def parent(args):
    import psutil

    artifact = common.installed_wheel(str(args.site), str(args.wheel))
    baseline = (
        common.installed_wheel(str(args.baseline_site), str(args.baseline_wheel))
        if args.baseline_site else None
    )
    variants = {}
    if baseline:
        variants[BASELINE_ENGINE] = (args.baseline_revision, baseline)
    for label, revision, site, wheel in args.variant or ():
        variants[label] = (revision, common.installed_wheel(site, wheel))
    sites = [build.site for _, build in variants.values()] + [artifact.site]
    if len(sites) != len(set(sites)):
        raise SystemExit("paired runs require separate installation directories")
    fingerprints = {"native": native_fingerprint(artifact)}
    fingerprints.update({label: native_fingerprint(build) for label, (_, build) in variants.items()})
    if args.require_distinct_native and len(set(fingerprints.values())) != len(fingerprints):
        raise SystemExit("paired builds contain identical native extensions")
    versions = {name: version(name) for name in VERSIONS}
    os.environ["POLARS_MAX_THREADS"] = "1"
    sys.path.insert(0, str(artifact.site))
    record = {
        "contract_probes": probe_routes(args.engine),
        "native_sha256": fingerprints,
        "wheel": artifact.wheel.name, "wheel_sha256": artifact.wheel_hash,
        "wheel_revision": args.revision, "clock_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "cpu": args.cpu, "platform": platform.platform(), "python": sys.version,
        "ram_bytes": psutil.virtual_memory().total, "dependencies": versions,
        "load_average_before": os.getloadavg() if hasattr(os, "getloadavg") else None,
        "seed": args.seed, "process_rounds": args.rounds, "timed_calls": args.calls,
        "warmups": args.warmups, "rss_interval_ms": 0.5, "cases": {},
    }
    if baseline:
        record["baseline"] = {
            "wheel": baseline.wheel.name, "wheel_sha256": baseline.wheel_hash,
            "wheel_revision": args.baseline_revision,
        }

    if args.variant:
        record["variants"] = {
            label: {"wheel": build.wheel.name, "wheel_sha256": build.wheel_hash,
                    "wheel_revision": revision}
            for label, (revision, build) in variants.items() if label != BASELINE_ENGINE
        }

    def measure(case, engine, path, rss=False):
        if engine in variants:
            return run_process(args, variants[engine][1], case, "native", path, psutil, rss=rss)
        return run_process(args, artifact, case, engine, path, psutil, rss=rss)

    rng = random.Random(args.seed)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="phase06-peers-") as directory:
        path = Path(directory) / "input.json"
        for name in args.case or CASES:
            case = ALL_CASES[name]
            engines = [engine for engine in engines_for(case) if not args.engine or engine in args.engine]
            if "native" in engines:
                engines.extend(variants)
            if not engines:
                continue
            size, digest = case.payload(path)
            samples = {engine: {"timing": []} for engine in engines}
            orders = []
            for round_number in range(args.rounds):
                rng.shuffle(engines)
                orders.append(engines.copy())
                for engine in engines:
                    trial = measure(case, engine, path)
                    samples[engine]["timing"].append(trial)
                    print(f"{name} {engine} round {round_number + 1}: {trial['median_ns'] / 1e6:.3f} ms",
                          flush=True)
            for engine in engines:
                samples[engine]["rss"] = measure(case, engine, path, rss=True)
            record["cases"][name] = {
                "fixture": vars(case), "input_bytes": size, "input_sha256": digest,
                "cap": CAP, "orders": orders, "engines": samples,
            }
            args.output.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site", type=Path)
    parser.add_argument("--wheel", type=Path)
    parser.add_argument("--baseline-site", type=Path)
    parser.add_argument("--baseline-wheel", type=Path)
    parser.add_argument("--baseline-revision", default="unspecified")
    parser.add_argument("--variant", action="append", nargs=4, metavar=("LABEL", "REVISION", "SITE", "WHEEL"),
                        help="interleave another installed native wheel")
    parser.add_argument("--require-distinct-native", action="store_true",
                        help="reject duplicate native extension fingerprints in a comparison")
    parser.add_argument("--revision", default="unspecified")
    parser.add_argument("--cpu", default=platform.processor())
    parser.add_argument("--output", type=Path)
    parser.add_argument("--case", action="append", choices=ALL_CASES)
    parser.add_argument("--engine", action="append", choices=(*BASE, *TYPED, *COLUMNAR, "msgspec-dicts"))
    parser.add_argument("--seed", type=int, default=6001)
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--calls", type=int, default=5)
    parser.add_argument("--warmups", type=int, default=2)
    parser.add_argument("--input", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--rss", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if min(args.rounds, args.calls) < 1 or args.warmups < 0:
        parser.error("rounds and calls must be positive and warmups nonnegative")
    if args.input:
        worker(args)
        return
    if not args.site or not args.wheel or not args.output:
        parser.error("--site, --wheel and --output are required")
    if bool(args.baseline_site) != bool(args.baseline_wheel):
        parser.error("--baseline-site and --baseline-wheel must be supplied together")
    labels = {*BASE, *TYPED, *COLUMNAR, "msgspec-dicts", BASELINE_ENGINE}
    for label, _, _, _ in args.variant or ():
        if label in labels:
            parser.error(f"variant label {label!r} is reserved or already in use")
        labels.add(label)
    parent(args)


if __name__ == "__main__":
    main()
