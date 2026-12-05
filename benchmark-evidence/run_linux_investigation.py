"""Run the same Python rows against published, current, and ablation wheels."""

import argparse
from collections import Counter
from importlib.metadata import version
import json
import os
from pathlib import Path
import platform
import random
import shlex
import sys
from typing import Annotated

ROOT = Path.cwd()
sys.path.insert(0, str(ROOT / "benchmarks"))
from run_phase_02 import build_licanius_model, command_version, cpu_model, make_rows, parent_run
from run_phase_03 import FIELDS, arrow_input, check_artifact, report_verifier, require, worker
from run_phase_04 import prepare as prepare_rows


CASES = (
    "rows:100000:valid:100/1/rows/0",
    "rows:100000:valid+iterable:100/1/rows/0",
    "rows:100000:valid+runtime:100/1/rows/0",
    "rows:100000:valid+shuffled:100/1/rows/0",
    "rows:100000:valid+runtime-shuffled:100/1/rows/0",
    "rows:100000:mixed:100/1/rows/1",
    "rows:100000:coerce:100/1/rows/0",
)


AVAILABLE = (
    "arrow:5000000:valid:0/1/flat/0",
    "arrow:1000000:valid:100/1/flat/0",
    "rows:100000:mixed:100/1/rows/0",
    "rows:100000:valid:100/1/rows/1",
    "rows:1000:mixed:100/1/rows/1",
    "column:employee_id",
    "column:age",
    "column:salary",
    "mask:transition",
    "mask:transition-4",
    "mask:nullable",
    "arrow:1000000:nullable:100/4/flat/1",
    "arrow:1000000:nullable:100/1/flat/1",
    "arrow:1000000:nullable:100/2/flat/1",
    "arrow:1000000:nullable:100/4/flat/0",
    "arrow:1000000:nullable:0/4/flat/1",
    "arrow:1000000:clustered:100/4/flat/1",
    "arrow:1000000:alternating:100/4/flat/1",
    "arrow:5000000:valid:100/4/flat/0",
    "arrow:5000000:valid:100/1/flat/0",
    "ree:ree-mixed:20000000:100/1/encoded/0",
    "arrow:10000:valid:100/1/flat/0",
    *CASES,
    "rows:100000:mixed+runtime-shuffled:100/1/rows/1",
    "rows:100000:coerce:100/1/rows/1",
    "rows:100000:valid+runtime-shuffled:100/1/rows/1",
    "rows:100000:valid+iterable:100/1/rows/1",
    *(f"rows:100000:{pattern}:{cap}/1/rows/1" for pattern in ("valid", "mixed") for cap in (0, 1, 100)),
    *(f"coercion:{percent}:{output}" for percent in (0, 10, 100) for output in ("report", "output")),
    *(f"wide:{layout}" for layout in ("reused", "runtime", "runtime-shuffled")),
    *(f"control:{kind}" for kind in ("text", "pattern", "binary", "membership")),
)


def prepare(scenario, engine):
    import licanius as lc

    if scenario.startswith("column:"):
        import pyarrow as pa

        name = scenario.split(":")[1]
        n, cap = 5_000_000, 100
        data, _, _, _ = arrow_input(n, "valid", cap)
        rule = {
            "employee_id": Annotated[lc.UInt64, lc.Ge(1), lc.Le(1_000_000_000)],
            "age": Annotated[lc.UInt8, lc.Ge(18), lc.Le(120)],
            "salary": Annotated[lc.Float64, lc.Ge(0.0), lc.Le(1e9)],
        }[name]
        schema = type("Fixture", (lc.ValidationModel,), {"__annotations__": {name: rule}}).compile()
        batch = pa.record_batch([pa.array(data[FIELDS.index(name)])], names=[name])
        return (
            lambda: schema.validate_many(batch, max_errors=cap, workers=1),
            report_verifier(n, {}, [], cap, (name,), False),
            {"rows": n, "max_errors": cap, "requested_workers": 1, "summarize": False,
             "layout": "one prepared Arrow column"},
            None,
        )

    if scenario.startswith("mask:"):
        import numpy as np
        import pyarrow as pa

        kind = scenario.split(":")[1]
        n = 1_000_000
        names = ("employee_id", "age", "salary")
        salary = Annotated[lc.Float64, lc.Ge(0.0), lc.Le(1e9)]
        age_type = lc.UInt64 if kind == "transition-4" else lc.UInt8
        age_dtype = np.uint64 if kind == "transition-4" else np.uint8
        transition = kind.startswith("transition")
        declarations = {
            "employee_id": Annotated[lc.UInt64, lc.Ge(1), lc.Le(1_000_000_000)],
            "age": Annotated[age_type, lc.Ge(18), lc.Le(120)],
            "salary": salary | None if kind == "nullable" else salary,
        }
        schema = type("Row", (lc.ValidationModel,), {"__annotations__": declarations}).compile()
        mask = np.zeros(n, dtype=np.bool_)
        if transition:
            mask[::2] = True
            for start in range(0, n, n // 4):
                mask[start:start + 1024] = False
                mask[start] = True
        else:
            mask[::997] = True
        mask[-1] = False
        values = np.full(n, 35, dtype=np.float64)
        values[mask] = -10.0
        values[-1] = -1.0
        batch = pa.record_batch([
            pa.array(np.full(n, 1, dtype=np.uint64)),
            pa.array(np.full(n, 35, dtype=age_dtype)),
            pa.array(values, mask=mask),
        ], names=names)
        groups = {(2, "lower_bound"): 1}
        prefix = [(n - 1, 2, "lower_bound")]
        if transition:
            nulls = np.flatnonzero(mask)
            groups[2, "null_not_allowed"] = len(nulls)
            prefix = [(int(index), 2, "null_not_allowed") for index in nulls[:100]]
        verify_report = report_verifier(n, groups, prefix, 100, names, True)

        def verify(report):
            result = verify_report(report)
            if kind in ("nullable", "transition-4"):
                require(result["effective_workers"] == 4, "fixture must use four workers")
            return result
        return (
            lambda: schema.validate_many(batch, workers=4, max_errors=100, summarize=True),
            verify,
            {"rows": n, "max_errors": 100, "requested_workers": 4, "summarize": True,
             "layout": "prepared Arrow batches"},
            None,
        )

    if scenario.startswith(("arrow:", "ree:")):
        call, verify_report, metadata, executor = prepare_rows(scenario, engine)

        def verify(report):
            result = verify_report(report)
            if scenario in ("arrow:1000000:nullable:100", "arrow:5000000:valid:100"):
                requested = int(engine.split("/")[1])
                require(result["effective_workers"] == requested, "fixture must use its requested workers")
            return result

        return call, verify, metadata, executor

    if scenario.startswith("rows:"):
        _, _, pattern, cap = scenario.split(":")
        cap = int(cap)
        summarize = engine.endswith("/1")
        mode = "rows_coerce" if pattern == "coerce" else "rows"
        schema = build_licanius_model(lc, with_active=True)
        call, verify, metadata, executor = prepare_rows(scenario, engine)
    else:
        n = 100_000
        cap, summarize, mode, executor = 100, False, "rows", None
        metadata = {"rows": n, "max_errors": cap, "requested_workers": 1, "summarize": summarize,
                    "layout": "prepared Python dictionaries"}
        kind, detail, *tail = scenario.split(":")
        if kind == "coercion":
            percent = int(detail)
            output = tail[0] == "output"
            mode = "rows_output" if output else "rows_coerce"
            schema = build_licanius_model(lc, with_active=True)
            data = make_rows(n, percent)
            names = ("employee_id", "age", "salary", "active")
            verify_report = report_verifier(n, {}, [], cap, names, summarize)
            if output:
                call = lambda: schema.coerce_rows(data, max_errors=cap)

                def verify(result):
                    report, normalized = result
                    require(normalized is not None and len(normalized) == n,
                            "normalized output differs from fixture oracle")
                    require((normalized is data) == (percent == 0), "invalid normalized list identity")
                    for i in (0, n // 2, n - 1):
                        expected = {"employee_id": i + 1, "age": 35, "salary": 1000.0, "active": True}
                        require(normalized[i] == expected, "normalized record differs from fixture oracle")
                        require((normalized[i] is data[i]) == (i >= n * percent // 100),
                                "invalid normalized row identity")
                    return verify_report(report)
            else:
                call = lambda: schema.validate_rows(data, coerce=True, max_errors=cap)
                verify = verify_report
        else:
            if kind == "wide":
                names = tuple(f"field_{i}" for i in range(16))
                order = list(names)
                if detail == "runtime-shuffled":
                    random.Random(871).shuffle(order)
                if detail.startswith("runtime"):
                    data = [{(" " + key)[1:]: 25 for key in order} for _ in range(n)]
                else:
                    row = dict.fromkeys(order, 25)
                    data = [row.copy() for _ in range(n)]
                annotation = Annotated[lc.UInt8, lc.Ge(1), lc.Le(60)]
            else:
                names = ("first", "second", "third", "fourth")
                annotation, value = {
                    "text": (str, "good"),
                    "pattern": (Annotated[str, lc.Pattern("good", mode="full")], "good"),
                    "binary": (Annotated[bytes, lc.MinLength(1)], b"good"),
                    "membership": (Annotated[lc.UInt8, lc.OneOf(1, 2, 3)], 2),
                }[detail]
                row = dict.fromkeys(names, value)
                data = [row.copy() for _ in range(n)]
            schema = type("RowBenchmark", (lc.ValidationModel,), {
                "__annotations__": dict.fromkeys(names, annotation),
            }).compile()
            call = lambda: schema.validate_rows(data, max_errors=cap)
            verify = report_verifier(n, {}, [], cap, names, summarize)
    estimate = schema.estimate_workspace(mode=mode, max_errors=cap, summarize=summarize)
    return call, verify, {
        **metadata,
        "workspace_estimate_bytes": estimate.required_bytes,
        "workspace_estimate_categories": dict(estimate.categories),
    }, executor

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", action="store_true")
    for option in ("scenario", "engine", "package-path"):
        parser.add_argument(f"--{option}")
    parser.add_argument("--build", nargs=4, action="append", metavar=("NAME", "COMMIT", "WHEEL", "SITE"))
    parser.add_argument("--case", action="append", choices=sorted(AVAILABLE))
    parser.add_argument("--seed", type=int, default=501005)
    parser.add_argument("--warmups", type=int, default=3)
    parser.add_argument("--repetitions", type=int, default=9)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.worker:
        worker(args, prepare_case=prepare, verify_every_call=True)
        return
    if not args.build or args.output is None:
        parser.error("specify installed builds and an output path")

    sites, artifacts = {}, {}
    for name, source, wheel, site in args.build:
        require(name not in sites and "/" not in name, "build names must be distinct and contain no slashes")
        sites[name] = str(Path(site).resolve())
        artifacts[name] = {"source_commit": source, **check_artifact(Path(site), Path(wheel))}
    manifest = json.loads((ROOT / "docs/releases/0.4.0-release-manifest.json").read_text())
    if "published" in artifacts:
        published = artifacts["published"]
        require(manifest["files"].get(published["filename"]) == published["sha256"],
                "published wheel must match the 0.4.0 release manifest")
    require(len({artifact["sha256"] for artifact in artifacts.values()}) == len(artifacts),
            "artifact wheel hashes must differ")

    cases = list(dict.fromkeys(args.case or AVAILABLE))
    rng = random.Random(args.seed)
    orders = {}
    for case in cases:
        case_orders = []
        for _ in range(3):
            order = rng.sample(list(sites), len(sites))
            case_orders.extend((order, list(reversed(order))))
        rng.shuffle(case_orders)
        orders[case] = case_orders
    evidence = dict(
        artifacts=artifacts, seed=args.seed, warmups=args.warmups, repetitions=args.repetitions,
        process_rounds=6, cpu=cpu_model(), platform=platform.platform(), python=platform.python_version(),
        command=shlex.join([sys.executable, *sys.argv]),
        runner_commit=command_version(["git", "rev-parse", "HEAD"]),
        rustc=command_version(["rustc", "-Vv"]),
        dependencies={name: version(name) for name in ("numpy", "pyarrow", "psutil")}, runs=[],
    )
    env = {**os.environ, "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1"}
    for index in range(6):
        rng.shuffle(cases)
        for case in cases:
            scenario, layout = case.split("/", maxsplit=1) if "/" in case else (case, "1/rows/0")
            results = []
            for label in orders[case][index]:
                engine = f"{label}/{layout}"
                record = parent_run(Path(__file__).resolve(), scenario, engine, sites[label], index,
                                    args.warmups, args.repetitions, 0.5, env)
                results.append({"fixture": case, **record})
            measured = [r for r in results
                        if r["engine"].split("/", 1)[0] not in {"published", "local04"}]
            for run in measured[1:]:
                reference = measured[0]
                require(run["verification"]["capacities"] == reference["verification"]["capacities"]
                        and run.get("workspace_estimate_bytes") == reference.get("workspace_estimate_bytes")
                        and run.get("workspace_estimate_categories") == reference.get("workspace_estimate_categories"),
                        f"workspace differs across 0.5 builds on {case}")
            evidence["runs"].extend(results)
            args.output.write_text(json.dumps(evidence, separators=(",", ":")) + "\n")
            print(index + 1, case, {r["engine"].split("/", 1)[0]: r["median_ns"] for r in results}, flush=True)


if __name__ == "__main__":
    main()
